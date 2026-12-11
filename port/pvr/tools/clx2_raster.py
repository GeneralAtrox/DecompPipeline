"""Rasterize a synthetic CLX2 scene using the Dev.Box Architecture TSP/ISP rules.

Nearest existing: port/pvr/pvr.hlsl - the GPU implementation being checked by this independent reference.
"""

from collections import defaultdict
import struct

import numpy as np


PARAM = struct.Struct("<8I")
XYZUV = struct.Struct("<5f")


def argb(value):
    return np.array([(value >> shift) & 255 for shift in (16, 8, 0, 24)]) / 255


def strips(data):
    state, vertices = None, []
    for at in range(0, len(data), PARAM.size):
        pcw, isp, tsp, tcw, _, _, base, offset = PARAM.unpack_from(data, at)
        tag = pcw >> 29
        if tag == 0:
            state, vertices = None, []
        elif tag == 4:
            if pcw & 0x300f1 or tsp & 0x6000 or (tsp >> 22) & 3 != 2 or tsp & 0x03000000:
                raise ValueError("reference requires packed colour, point sampling, no tile clip, fog or secondary buffer")
            state, vertices = (pcw, isp, tsp, tcw), []
        elif tag == 7 and state:
            xyzuv = XYZUV.unpack_from(data, at + 4)
            vertices.append((xyzuv, argb(base), argb(offset)))
            if pcw & (1 << 28):
                yield state, vertices
                vertices = []
        else:
            raise ValueError(f"unsupported TA parameter {tag}")


def morton(x, y, width, height):
    side = min(width, height)
    index = (x // side + y // side) * side**2
    for bit in range(side.bit_length() - 1):
        index += ((x >> bit) & 1) << (2 * bit + 1)
        index += ((y >> bit) & 1) << (2 * bit)
    return index


def expand(value, fmt):
    # Expand low-bit colour to eight bits by replicating the high bits.
    layout = (((10, 5), (5, 5), (0, 5), (15, 1)), ((11, 5), (5, 6), (0, 5), (0, 0)),
              ((8, 4), (4, 4), (0, 4), (12, 4)), ((16, 8), (8, 8), (0, 8), (24, 8)))[fmt]
    channels = []
    for shift, bits in layout:
        k = (value >> shift) & ((1 << bits) - 1)
        channels.append({0: 255, 1: k * 255, 4: k * 17, 5: (k << 3) | (k >> 2),
                         6: (k << 2) | (k >> 4), 8: k}[bits])
    return np.stack(np.broadcast_arrays(*channels), axis=-1) / 255


def texel(pack, tsp, tcw, uv):
    fmt, addr = (tcw >> 27) & 7, (tcw & 0x1fffff) << 3
    w, h = 8 << ((tsp >> 3) & 7), 8 << (tsp & 7)
    x, y = np.floor(uv * (w, h)).astype(np.int64).T
    for coord, side, axis in ((x, w, 1), (y, h, 0)):
        if tsp & (1 << (15 + axis)):
            np.clip(coord, 0, side - 1, out=coord)
        elif tsp & (1 << (17 + axis)):
            phase = coord % (2 * side)
            coord[:] = np.minimum(phase, 2 * side - 1 - phase)
        else:
            coord %= side
    if tcw >> 31 or fmt not in (0, 1, 2, 5, 6):
        raise ValueError("reference supports unmipped direct and palette textures")
    memory = np.frombuffer(pack.vram, dtype=np.uint8)
    byte = lambda at: memory[at % len(memory)].astype(np.int64)
    if fmt in (5, 6):
        idx = morton(x, y, w, h)
        bank = (tcw >> 21) & 63
        if fmt == 5:
            index = bank * 16 + ((byte(addr + idx // 2) >> (4 * (idx % 2))) & 15)
        else:
            index = (bank & 48) * 16 + byte(addr + idx)
        return expand(np.asarray(pack.palette)[index], pack.palette_format)
    if tcw & (1 << 30):
        block = byte(addr + 2048 + morton(x // 2, y // 2, w // 2, h // 2))
        at = addr + 8 * block + 2 * (2 * (x % 2) + (y % 2))
    else:
        idx = y * w + x if tcw & (1 << 26) else morton(x, y, w, h)
        at = addr + 2 * idx
    return expand(byte(at) | (byte(at + 1) << 8), fmt)


def shade(base, offset, tex, tsp):
    base = base.copy()
    if not tsp & (1 << 20):
        base[:, 3] = 1
    if tex is None:
        return base
    if tsp & (1 << 19):
        tex[:, 3] = 1
    mode = (tsp >> 6) & 3
    a = tex[:, 3:4]
    rgb = (tex[:, :3], tex[:, :3] * base[:, :3],
           base[:, :3] * (1 - a) + tex[:, :3] * a, tex[:, :3] * base[:, :3])[mode]
    alpha = (a, a, base[:, 3:4], a * base[:, 3:4])[mode]
    return np.clip(np.column_stack((rgb + offset[:, :3], alpha)), 0, 1)


def blend(src, dst, tsp):
    def factor(code, other):
        return (0, 1, other, 1 - other, src[..., 3:4], 1 - src[..., 3:4],
                dst[..., 3:4], 1 - dst[..., 3:4])[code]

    return np.clip(src * factor(tsp >> 29, dst) + dst * factor((tsp >> 26) & 7, src), 0, 1)


def fragments(verts, isp, clip):
    xyz = np.array([vertex[0] for vertex in verts])
    p, q, r = xyz[:, :2]
    edge = lambda a, b, x, y: (b[0] - a[0]) * (y - a[1]) - (b[1] - a[1]) * (x - a[0])
    area = edge(p, q, *r)
    cull = (isp >> 27) & 3
    if area == 0 or (cull == 2 and area < 0) or (cull == 3 and area > 0):
        return None
    x0, y0 = np.maximum(np.floor(xyz[:, :2].min(axis=0)).astype(int), clip[:2])
    x1, y1 = np.minimum(np.ceil(xyz[:, :2].max(axis=0)).astype(int), np.array(clip[2:]) + 1)
    y, x = np.mgrid[y0:y1, x0:x1]
    edges, inside = [], np.ones(x.shape, dtype=bool)
    for a, b in ((q, r), (r, p), (p, q)):
        e = edge(a, b, x + .5, y + .5) / area
        dx, dy = (b - a) * np.sign(area)
        inside &= (e > 0) | ((e == 0) & ((dy < 0) | ((dy == 0) & (dx > 0))))
        edges.append(e)
    weights = np.stack(edges, axis=-1)[inside] * xyz[:, 2]
    z = weights.sum(axis=1)
    return y[inside], x[inside], z, weights / z[:, None], xyz[:, 3:]


def _quantize(color):
    return np.rint(color * 255) / 255


def _draw_triangle(pack, verts, state, list_id, autosort, depth, image, pending):
    pcw, isp, tsp, tcw = state
    hit = fragments(verts, isp, pack.clip)
    if hit is None:
        return
    y, x, z, weights, uv = hit
    z0 = depth[y, x]
    mode = 6 if autosort or list_id == 4 else isp >> 29
    keep = (np.zeros(z.shape, dtype=bool), z < z0, z == z0, z <= z0,
            z > z0, z != z0, z >= z0, np.ones(z.shape, dtype=bool))[mode]
    y, x, z, weights = y[keep], x[keep], z[keep], weights[keep]
    if not len(y):
        return
    base, offset = (np.array([v[i] for v in verts]) for i in (1, 2))
    if not pcw & 2:  # Flat shading takes the strip triangle's last vertex.
        base[:], offset[:] = base[-1], offset[-1]
    tex = texel(pack, tsp, tcw, weights @ uv) if pcw & 8 else None
    color = shade(weights @ base, weights @ offset if pcw & 4 else np.zeros((len(y), 4)), tex, tsp)
    if list_id == 4:
        if tex is None:
            raise ValueError("punch-through reference needs a texture")
        mask = tex[:, 3] >= 1
        y, x, z, color = y[mask], x[mask], z[mask], color[mask]
        color[:, 3] = 1
    if autosort:
        for row, col, invw, rgba in zip(y, x, z, _quantize(color), strict=True):
            pending[row, col].append((invw, rgba, tsp))
    elif list_id == 2:
        image[y, x] = _quantize(blend(color, image[y, x], tsp))
    else:
        image[y, x] = _quantize(color)
        if list_id == 4 or not isp & (1 << 26):
            depth[y, x] = z


def rasterize(pack):
    image = np.zeros((480, 640, 4))
    x0, y0, x1, y1 = pack.clip
    image[y0:y1+1, x0:x1+1] = argb(pack.bg_argb | 0xff000000)
    depth = np.empty((480, 640))
    for i, (autosort, clear, lists) in enumerate(pack.passes):
        if i == 0 or clear:
            depth.fill(pack.bg_z)
        if any(lists[j] for j in (1, 3)):
            raise ValueError("modifier volumes are outside the synthetic reference subset")
        pending = defaultdict(list)
        for list_id in (0, 4, 2):
            for state, vertices in strips(lists[list_id]):
                for j in range(len(vertices) - 2):
                    verts = [vertices[j + (j % 2)], vertices[j + 1 - (j % 2)], vertices[j + 2]]
                    _draw_triangle(pack, verts, state, list_id, autosort and list_id == 2, depth, image, pending)
        for (y, x), layers in pending.items():
            for _, color, tsp in sorted(layers, key=lambda layer: layer[0]):
                image[y, x] = blend(color, image[y, x], tsp)
    return np.rint(image * 255).astype(np.uint8)
