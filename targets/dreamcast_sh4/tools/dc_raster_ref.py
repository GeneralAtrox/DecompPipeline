"""Rasterize a game's CLX2 scene for the reference: mip-mapped and VQ textures, bilinear filtering and sprites.

Nearest existing: port/pvr/tools/clx2_raster.py - the synthetic reference, point-sampled unmipped textures only and
one Python loop per autosorted fragment (minutes on a real frame). Its edge, shading and blend rules are reused here;
the texture fetch, mip choice and autosort resolve are wider. Rules: Dev.Box System Architecture §3.4 (TSP).

Mip offsets (bytes after the texture address, level of side 2**k): twiddled 16-bit 6 + 2 * (4**k - 1) / 3; VQ index
bytes after the 2 KB code book 0 for 1x1, else 1 + (4**(k - 1) - 1) / 3. A level is chosen per pixel from the
screen-space UV derivatives, scaled by the TSP's D adjust (4 = 1.0), rounded to the nearest level.
"""

import numpy as np

from clx2_raster import expand, fragments, morton
from dc_ta_ref import (
    FOG_TABLE, FOG_TABLE2, FOG_VERTEX, PCW_OFFSET, PCW_TEXTURE, Unsupported, argb, batches, visible_triangles,
)

FORMATS = ("1555", "565", "4444", "YUV422", "bump map", "4-bit palette", "8-bit palette", "reserved")
WIDTH, HEIGHT = 640, 480


def _address(coord, side, tsp, axis):
    if tsp & (1 << (15 + axis)):  # clamp: bit 16 U, bit 15 V
        return np.clip(coord, 0, side - 1)
    if tsp & (1 << (17 + axis)):  # flip: bit 18 U, bit 17 V
        phase = coord % (2 * side)
        return np.minimum(phase, 2 * side - 1 - phase)
    return coord % side


def _level_offset(k, vq):
    if vq:
        return 0 if k == 0 else 1 + (4 ** (k - 1) - 1) // 3
    return 6 + 2 * (4 ** k - 1) // 3


def fetch(pack, tcw, x, y, w, h, level):
    """RGBA texels of one level at integer coordinates already wrapped into it."""
    fmt, addr, mip, vq = (tcw >> 27) & 7, (tcw & 0x1fffff) << 3, tcw >> 31, tcw & (1 << 30)
    memory = np.frombuffer(pack.vram, dtype=np.uint8)
    byte = lambda at: memory[at % len(memory)].astype(np.int64)  # noqa: E731
    lw, lh = max(w >> level, 1), max(h >> level, 1)
    if fmt in (5, 6):
        if mip or vq:
            raise Unsupported(f"mip-mapped or VQ {FORMATS[fmt]} texture")
        idx, bank = morton(x, y, lw, lh), (tcw >> 21) & 63
        if fmt == 5:
            index = bank * 16 + ((byte(addr + idx // 2) >> (4 * (idx % 2))) & 15)
        else:
            index = (bank & 48) * 16 + byte(addr + idx)
        return expand(np.asarray(pack.palette)[index], pack.palette_format)
    if fmt > 2:
        raise Unsupported(f"{FORMATS[fmt]} texture")
    k = lw.bit_length() - 1
    if vq:
        index = addr + 2048 + (_level_offset(k, True) if mip else 0)
        block = byte(index + morton(x // 2, y // 2, max(lw // 2, 1), max(lh // 2, 1)))
        at = addr + 8 * block + 2 * (2 * (x % 2) + (y % 2))
    elif tcw & (1 << 26):
        if mip or tcw & (1 << 25):
            raise Unsupported("stride or mip-mapped non-twiddled texture")
        at = addr + 2 * (y * lw + x)
    else:
        at = addr + (_level_offset(k, False) if mip else 0) + 2 * morton(x, y, lw, lh)
    return expand(byte(at) | (byte(at + 1) << 8), fmt)


def sample(pack, tsp, tcw, uv, lod):
    """Point or bilinear texels at normalized UVs, from the mip level lod rounds to."""
    w, h = 8 << ((tsp >> 3) & 7), 8 << (tsp & 7)
    if tcw >> 31:
        h = w  # mip-mapped textures are square: the V size is not used
    mode = (tsp >> 13) & 3
    if mode > 1:
        raise Unsupported("trilinear filtering")
    levels = w.bit_length() if tcw >> 31 else 1
    with np.errstate(invalid="ignore"):
        level = np.clip(np.nan_to_num(np.floor(lod + .5), nan=0.), 0, levels - 1).astype(int)
    out = np.empty((len(uv), 4))
    for lv in map(int, np.unique(level)):
        pick = level == lv
        lw, lh = max(w >> lv, 1), max(h >> lv, 1)
        s = uv[pick] * (lw, lh)
        wrap = lambda c: (_address(c[:, 0], lw, tsp, 1), _address(c[:, 1], lh, tsp, 0))  # noqa: E731
        if mode == 0:
            out[pick] = fetch(pack, tcw, *wrap(np.floor(s).astype(np.int64)), w, h, lv)
            continue
        s = s - .5
        corner = np.floor(s).astype(np.int64)
        f = s - corner
        acc = 0
        for dx, dy in ((0, 0), (1, 0), (0, 1), (1, 1)):
            weight = (f[:, 0] if dx else 1 - f[:, 0]) * (f[:, 1] if dy else 1 - f[:, 1])
            acc = acc + weight[:, None] * fetch(pack, tcw, *wrap(corner + (dx, dy)), w, h, lv)
        out[pick] = acc
    return out


def _edge(a, b, x, y):
    return (b[0] - a[0]) * (y - a[1]) - (b[1] - a[1]) * (x - a[0])


def _uv_at(xyz, uv, x, y):
    p, q, r = xyz[:, :2]
    e = np.stack([_edge(q, r, x, y), _edge(r, p, x, y), _edge(p, q, x, y)], axis=-1) * xyz[:, 2]
    with np.errstate(invalid="ignore", divide="ignore"):
        return (e / e.sum(axis=1, keepdims=True)) @ uv


def _lod(verts, x, y, tsp):
    xyz = np.array([v[0][:3] for v in verts])
    uv = np.array([v[0][3:] for v in verts])
    size = np.array([8 << ((tsp >> 3) & 7), 8 << (tsp & 7)])
    at = _uv_at(xyz, uv, x + .5, y + .5)
    ddx, ddy = ((_uv_at(xyz, uv, x + .5 + dx, y + .5 + dy) - at) * size for dx, dy in ((1, 0), (0, 1)))
    rho = np.maximum(np.hypot(*ddx.T), np.hypot(*ddy.T))
    adjust = (tsp >> 8) & 15
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.log2(rho) + (np.log2(adjust / 4) if adjust else 0.)


def blend(src, dst, tsp):
    """Blend with per-fragment (or one) TSP source and destination factors."""
    tsp = np.broadcast_to(np.asarray(tsp, dtype=np.int64), (len(src),))
    rows = np.arange(len(src))

    def factor(codes, other):
        one = np.ones_like(src)
        options = np.stack([0 * one, one, other, 1 - other, one * src[:, 3:4], 1 - one * src[:, 3:4],
                            one * dst[:, 3:4], 1 - one * dst[:, 3:4]])
        return options[codes, rows]

    return np.clip(src * factor(tsp >> 29, dst) + dst * factor((tsp >> 26) & 7, src), 0, 1)


def _quantize(color):
    return np.rint(color * 255) / 255


def fog_lookup(pack, invw):
    """Use the exponent and four mantissa bits to select a coefficient pair."""
    exponent = ((pack.fog_density & 255) ^ 128) - 128
    mantissa = ((pack.fog_density >> 8) & 255) / 128
    scaled = np.clip(invw * np.ldexp(mantissa, exponent), 1., 255.9999)
    fraction, power = np.frexp(scaled)
    position = fraction * 32 - 16
    index = position.astype(int)
    entry = np.asarray(pack.fog_table)[(power - 1) * 16 + index]
    weight = position - index
    return ((entry >> 8) * (1 - weight) + (entry & 255) * weight) / 255


def shade(pack, pcw, tsp, base, offset, tex, invw):
    """Apply TSP shading, additive RGB offset and fog before saturation and alpha test."""
    color = base.copy()
    if not tsp & (1 << 20):
        color[:, 3] = 1
    if tex is not None:
        alpha = np.ones_like(tex[:, 3]) if tsp & (1 << 19) else tex[:, 3]
        mode = (tsp >> 6) & 3
        if mode == 0:
            color[:, :3], color[:, 3] = tex[:, :3], alpha
        elif mode == 2:
            color[:, :3] += (tex[:, :3] - color[:, :3]) * alpha[:, None]
        else:
            color[:, :3] *= tex[:, :3]
            color[:, 3] = alpha if mode == 1 else color[:, 3] * alpha
        if pcw & PCW_OFFSET:
            color[:, :3] += offset[:, :3]
    fog = (tsp >> 22) & 3
    if fog in (FOG_TABLE, FOG_TABLE2) or (fog == FOG_VERTEX and pcw & PCW_OFFSET):
        # DCTA v1 captures FOG_COL_RAM. WARP also uses it for vertex fog.
        fog_rgb = argb(pack.fog_color)[:3]
        coefficient = offset[:, 3] if fog == FOG_VERTEX else fog_lookup(pack, invw)
        if fog == FOG_TABLE2:
            color[:, :3], color[:, 3] = fog_rgb, coefficient
        else:
            color[:, :3] += (fog_rgb - color[:, :3]) * coefficient[:, None]
    return np.clip(color, 0, 1)


def depth_mode(list_id, autosort, isp):
    return 6 if autosort or list_id == 4 else isp >> 29


def draw(pack, tri, list_id, autosort, depth, image, pending):
    (pcw, isp, tsp, tcw), verts, clip = tri
    xy = np.array([v[0][:2] for v in verts])
    if not np.isfinite(xy).all() or (xy.max(axis=0) < clip[:2]).any() or (xy.min(axis=0) > np.add(clip[2:], 1)).any():
        return  # wholly off the clip rectangle (e.g. a list-start dummy sprite at x -1.5..-0.5)
    hit = fragments(verts, isp, clip)
    if hit is None:
        return
    y, x, z, weights, uv = hit
    z0 = depth[y, x]
    mode = depth_mode(list_id, autosort, isp)
    keep = (np.zeros(z.shape, dtype=bool), z < z0, z == z0, z <= z0,
            z > z0, z != z0, z >= z0, np.ones(z.shape, dtype=bool))[mode]
    y, x, z, weights = y[keep], x[keep], z[keep], weights[keep]
    if not len(y):
        return
    base, offset = (np.array([v[i] for v in verts]) for i in (1, 2))
    if not pcw & 2:  # flat shading takes the triangle's last vertex
        base[:], offset[:] = base[-1], offset[-1]
    tex = sample(pack, tsp, tcw, weights @ uv, _lod(verts, x, y, tsp)) if pcw & PCW_TEXTURE else None
    color = shade(pack, pcw, tsp, weights @ base, weights @ offset, tex, z)
    if list_id == 4:  # PT_ALPHA_REF 0xff: only fully opaque shaded pixels pass
        keep = color[:, 3] >= 1
        y, x, z, color = y[keep], x[keep], z[keep], color[keep]
        color[:, 3] = 1
    if autosort:
        pending.append((y, x, z, _quantize(color), np.full(len(y), tsp, dtype=np.int64)))
    elif list_id == 2:
        image[y, x] = _quantize(blend(color, image[y, x], tsp))
    else:
        image[y, x] = _quantize(color)
        if list_id == 4 or not isp & (1 << 26):
            depth[y, x] = z


def resolve(pending, image):
    """Blend autosorted fragments back to front per pixel (equal depths in submission order)."""
    if not pending:
        return
    y, x, z, color, tsp = (np.concatenate(part) for part in zip(*pending))
    pixel = y * WIDTH + x
    order = np.lexsort((np.arange(len(z)), z, pixel))
    first = np.searchsorted(pixel[order], pixel[order], side="left")
    rank = np.arange(len(order)) - first
    for layer in range(int(rank.max(initial=-1)) + 1):
        at = order[rank == layer]
        image[y[at], x[at]] = blend(color[at], image[y[at], x[at]], tsp[at])


def rasterize(pack, *, capture=None):
    faces = [(0.,) * 4] * 2
    scene = []
    for autosort, clear, lists in pack.passes:
        if lists[1] or lists[3]:
            raise Unsupported(f"modifier volume list {1 if lists[1] else 3}")
        decoded = {}
        for list_id in (0, 2, 4):
            decoded[list_id] = [(state, clip, list(visible_triangles(verts, state[1])))
                                for state, clip, verts in batches(lists[list_id], list_id, faces)]
        scene.append((autosort, clear, decoded))
    if capture is not None:
        capture.prepare(scene)
    image = np.zeros((HEIGHT, WIDTH, 4))
    x0, y0, x1, y1 = pack.clip
    image[y0:y1 + 1, x0:x1 + 1] = argb(pack.bg_argb | 0xff000000)
    depth = np.empty((HEIGHT, WIDTH))
    for i, (autosort, clear, lists) in enumerate(scene):
        if i == 0 or clear:
            depth.fill(pack.bg_z)
            if capture is not None:
                capture.clear_depth(i)
        pending = []
        for list_id in (0, 4, 2):
            sort = bool(autosort and list_id == 2)
            for state, clip, verts in lists[list_id]:
                clip = (max(x0, clip[0]), max(y0, clip[1]), min(x1, clip[2]), min(y1, clip[3]))
                mode = depth_mode(list_id, sort, state[1])
                if capture is not None and not capture.batch(i, list_id, state, clip, verts, sort, mode):
                    continue
                if mode and clip[0] <= clip[2] and clip[1] <= clip[3]:
                    for tri in verts:
                        draw(pack, (state, tri, clip), list_id, sort, depth, image, pending)
        resolve(pending, image)
    return np.rint(image * 255).astype(np.uint8)
