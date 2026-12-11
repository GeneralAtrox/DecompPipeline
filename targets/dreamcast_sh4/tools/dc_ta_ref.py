"""Decode a game's TA lists into polygons, sprites and user tile clips.

Nearest existing: port/pvr/tools/clx2_raster.py strips() - takes only the synthetic subset (packed-colour polygon
strips without sprites, user clip or 16-bit UVs). port/pvr/ta_parse.c is the GPU path under test, so the reference
decodes the parameters itself, from Dreamcast/Dev.Box System Architecture §3.4 (TA parameter formats).

A sprite (parameter type 5) is a quad: the vertex parameter gives A, B, C with x, y, z (and A, B, C with 16-bit
U/V) but D with x, y only. D's z, u and v lie on the plane through A, B and C, as the CLX2 interpolates it (the
same plane port/tools/ta_digest.py masks D against). Its colours are the global parameter's packed base and offset.
"""

import struct

import numpy as np

PARAM = struct.Struct("<8I")
DOUBLE_PARAM = struct.Struct("<16I")
END, USER_CLIP, OBJECT_LIST, POLYGON, SPRITE, VERTEX = 0, 1, 2, 4, 5, 7
PCW_EOS, PCW_TEXTURE, PCW_OFFSET, PCW_UV16 = 1 << 28, 8, 4, 1
PACKED, FLOAT, INTENSITY, INTENSITY_PREVIOUS = range(4)
FOG_TABLE, FOG_VERTEX, FOG_DISABLE, FOG_TABLE2 = range(4)
DEPTH_TOP = float(np.float32(1e18))


class Unsupported(ValueError):
    """A TA or texture mode outside the reference, named so a run can say exactly what it hit."""


def argb(value):
    return np.array([(value >> shift) & 255 for shift in (16, 8, 0, 24)]) / 255


def uv16(word):
    """A 16-bit U/V pair: each half is the top of an IEEE single."""
    return struct.unpack("<2f", struct.pack("<2I", word & 0xffff0000, (word << 16) & 0xffffffff))


def sprite_d(a, b, c, dx, dy):
    """D's z, u, v on the plane through A, B and C, solved in screen x, y as the sprite's two edge vectors."""
    ab, ac = np.subtract(b, a), np.subtract(c, a)
    det = ab[0] * ac[1] - ab[1] * ac[0]
    if det == 0:
        return (dx, dy, *a[2:])
    px, py = dx - a[0], dy - a[1]
    k1, k2 = (px * ac[1] - py * ac[0]) / det, (ab[0] * py - ab[1] * px) / det
    return (dx, dy, *(a[i] + k1 * ab[i] + k2 * ac[i] for i in (2, 3, 4)))


def _check_polygon(pcw, tsp, list_id):
    if list_id in (1, 3):
        raise Unsupported(f"modifier volume list {list_id}")
    if pcw & (1 << 6):
        raise Unsupported("two-volume polygon")
    if tsp & 0x03000000:
        raise Unsupported("secondary accumulation buffer")


def _clip(pcw, tiles, screen):
    mode = (pcw >> 16) & 3
    if mode in (0, 1):  # 1 is reserved and behaves as disabled
        return screen
    if mode == 3:
        raise Unsupported("user clip outside mode")
    x0, y0, x1, y1 = (word & mask for word, mask in zip(tiles, (63, 15, 63, 15)))
    return (max(screen[0], x0 * 32), max(screen[1], y0 * 32), min(screen[2], x1 * 32 + 31), min(screen[3], y1 * 32 + 31))


def _floats(data, at, count):
    return struct.unpack_from(f"<{count}f", data, at)


def _rgba(values, intensity=1.):
    a, r, g, b = np.asarray(values, dtype=np.float32)
    with np.errstate(over="ignore", invalid="ignore"):
        rgba = np.array([r, g, b, a], dtype=np.float32) * np.array([intensity] * 3 + [1.], dtype=np.float32)
    rgba = np.clip(np.nan_to_num(rgba), 0, 1)
    return np.floor(rgba * 255 + .5).astype(np.float64) / 255


def _vertex(data, at, words, pcw, faces):
    f = _floats(data, at, 8)
    textured = bool(pcw & PCW_TEXTURE)
    uv = (uv16(words[4]) if pcw & PCW_UV16 else f[4:6]) if textured else (0., 0.)
    colour = (pcw >> 4) & 3
    offset = argb(0)
    size = PARAM.size
    if colour == PACKED:
        base = argb(words[6])
        if textured:
            offset = argb(words[7])
    elif colour == FLOAT:
        if textured:
            base = _rgba(_floats(data, at + 32, 4))
            offset = _rgba(_floats(data, at + 48, 4))
            size = DOUBLE_PARAM.size
        else:
            base = _rgba(f[4:8])
    else:
        base = _rgba(faces[0], f[6])
        if textured:
            offset = _rgba(faces[1], f[7])
    return ((*f[1:4], *uv), base, offset), size


def batches(data, list_id, faces):
    """Yield (raw header, clip, triangles) for each batch of a TA list, including empty batches."""
    state, sprite, strip, tiles = None, None, [], (0, 0, 19, 14)
    batch, key = None, None
    at = 0
    while at < len(data):
        words = PARAM.unpack_from(data, at)
        tag, pcw = words[0] >> 29, words[0]
        size = PARAM.size
        if tag == END:
            state, strip = None, []
        elif tag == USER_CLIP:
            tiles = words[4:8]
        elif tag in (POLYGON, SPRITE):
            _check_polygon(pcw, words[2], list_id)
            state, strip = words[:4], []
            clip = _clip(pcw, tiles, (0, 0, 639, 479))
            sprite = (argb(words[4]), argb(words[5])) if tag == SPRITE else None
            if tag == POLYGON and (pcw >> 4) & 3 == INTENSITY:
                if pcw & PCW_OFFSET:
                    faces[:] = [_floats(data, at + 32, 4), _floats(data, at + 48, 4)]
                    size = DOUBLE_PARAM.size
                else:
                    faces[0] = _floats(data, at + 16, 4)
            # The TA supplies texture, offset, Gouraud and UV16 from the PCW.
            isp = (words[1] & ~0x03c00000) | ((pcw & 14) << 22) | ((pcw & 1) << 22)
            # PCW texture/offset/Gouraud bits occupy ISP bits 25/24/23.
            new_key = (isp, *words[2:4], pcw & 0x80, clip)
            if new_key != key:
                if batch is not None:
                    yield batch
                batch, key = (state, clip, []), new_key
        elif tag == VERTEX and state and sprite:
            w = DOUBLE_PARAM.unpack_from(data, at)
            f = _floats(data, at, 16)
            uvs = [uv16(w[i]) if state[0] & PCW_TEXTURE else (0., 0.) for i in (13, 14, 15)]
            a, b, c = ((*f[k:k + 3], *uv) for k, uv in zip((1, 4, 7), uvs))
            d =sprite_d(a, b, c, f[10], f[11])
            quad = [(v, *sprite) for v in (a, b, c, d)]
            batch[2].extend(((quad[0], quad[1], quad[2]), (quad[0], quad[2], quad[3])))
            size = DOUBLE_PARAM.size
        elif tag == VERTEX and state:
            vertex, size = _vertex(data, at, words, state[0], faces)
            strip.append(vertex)
            if len(strip) >= 3:
                j = len(strip) - 3
                batch[2].append((strip[j + (j % 2)], strip[j + 1 - (j % 2)], strip[j + 2]))
            if pcw & PCW_EOS:
                strip = []
        elif tag == VERTEX:
            raise ValueError("vertex parameter before a global parameter")
        else:
            raise Unsupported(f"TA parameter type {tag}")
        at += size
    if batch is not None:
        yield batch


def visible_triangles(verts, isp):
    """Filter rejected triangles before draw submission and clamp the supported inverse depth."""
    cull = (isp >> 27) & 3
    for tri in verts:
        a, b, c = (v[0] for v in tri)
        area = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
        if (cull == 2 and area < 0) or (cull == 3 and area > 0):
            continue
        if all(0 < v[0][2] < 3e38 for v in tri):
            yield tuple(((p[0], p[1], min(p[2], DEPTH_TOP), *p[3:]), base, off) for p, base, off in tri)


def triangles(data, list_id, screen):
    """Yield (state, vertices, clip) per triangle."""
    for state, clip, verts in batches(data, list_id, [(0.,) * 4] * 2):
        clip = (max(screen[0], clip[0]), max(screen[1], clip[1]),
                min(screen[2], clip[2]), min(screen[3], clip[3]))
        for tri in verts:
            yield state, tri, clip
