"""Evaluate documented Flipper TEV, PE, and XF operations in NumPy.

Nearest existing: gc_gx_tev.c - implements the candidate's HLSL pipeline.
"""
import struct

import numpy as np


def tev_combine(word, a, b, c, d, compare_pair=None):
    """TEV regular add/subtract and packed compare in byte units."""
    a, b, c, d = (np.asarray(x, dtype=np.int64) for x in (a, b, c, d))
    a, b, c = (x & 255 for x in (a, b, c))
    bias, sub, scale = word >> 16 & 3, word >> 18 & 1, word >> 20 & 3
    limits = (0, 255) if word & (1 << 19) else (-1024, 1023)
    if bias == 3:
        x, y = compare_pair if compare_pair is not None and scale != 3 else (a, b)
        x, y = np.asarray(x) & 255, np.asarray(y) & 255
        if scale < 3 and x.ndim and x.shape[-1] == 3:
            weights = 256 ** np.arange(scale + 1)
            x = (x[..., :scale + 1] @ weights)[..., None]
            y = (y[..., :scale + 1] @ weights)[..., None]
            if d.ndim < x.ndim:
                x, y = x[..., 0], y[..., 0]
        return np.clip(d + c * (x == y if sub else x > y), *limits)
    factor = c + (c >> 7)
    lerp = (a << 8) + (b - a) * factor
    acc = (d + (0, 128, -128)[bias]) << 8
    if scale == 3:
        value = (acc + (-lerp if sub else lerp)) >> 9
    else:
        # Subtract rounds the unsigned interpolation before changing its sign.
        term = ((lerp << scale) + (127 if sub else 128)) >> 8
        value = ((acc << scale) >> 8) + (-term if sub else term)
    return np.clip(value, *limits)


def _pair(regs, index):
    ra, bg = regs[2 * index:2 * index + 2]
    values = np.array([ra, bg >> 12, bg, ra >> 12]) & 2047
    return (values ^ 1024) - 1024


def _konstant(sel, regs, alpha=False):
    if sel < 8:
        return (255, 223, 191, 159, 128, 96, 64, 32)[sel]
    if sel >= 16:
        return regs[(sel - 16) % 4][(sel - 16) // 4]
    if not alpha and sel >= 12:
        return regs[sel - 12][:3]
    return 0


def _swap(sample, bp, table):
    rg, ba = bp[0xF6 + 2 * table:0xF8 + 2 * table]
    return sample[..., [rg & 3, rg >> 2 & 3, ba & 3, ba >> 2 & 3]]


def tev(bp, raster, textures=None, colors=(0,) * 8, constants=(0,) * 8):
    """Run one to sixteen TEV stages on supplied RGBA8 textures and raster colors."""
    ras = np.asarray(raster, dtype=np.int64)
    white = np.full_like(ras[0], 255)
    zero = np.zeros_like(white)
    regs = [np.broadcast_to(_pair(colors, i), white.shape).copy() for i in range(4)]
    konst = [_pair(constants, i) for i in range(4)]
    for stage in range((bp[0] >> 10 & 15) + 1):
        cw, aw = bp[0xC0 + 2 * stage:0xC2 + 2 * stage]
        order = bp[0x28 + stage // 2] >> (12 * (stage % 2))
        select = bp[0xF6 + stage // 2] >> (10 * (stage % 2))
        channel = order >> 7 & 7
        r = _swap(ras[channel] if channel < len(ras) else zero, bp, aw & 3)
        t = _swap(np.asarray(textures[order & 7]) if textures is not None else white, bp, aw >> 2 & 3) if order & 64 else white
        k = np.broadcast_to(_konstant(select >> 4 & 31, konst), (3,))
        ka = _konstant(select >> 9 & 31, konst, alpha=True)
        rgb_inputs = [item for reg in regs for item in (reg[..., :3], reg[..., 3:4])]
        rgb_inputs += [t[..., :3], t[..., 3:4], r[..., :3], r[..., 3:4], 255, 128, k, 0]
        alpha_inputs = [reg[..., 3] for reg in regs] + [t[..., 3], r[..., 3], ka, 0]
        rgb = [np.broadcast_to(rgb_inputs[cw >> shift & 15], white.shape[:-1] + (3,)) for shift in (12, 8, 4, 0)]
        alpha = [np.broadcast_to(alpha_inputs[aw >> shift & 7], white.shape[:-1]) for shift in (13, 10, 7, 4)]
        color_out = tev_combine(cw, *rgb)
        alpha_out = tev_combine(aw, *alpha, compare_pair=rgb[:2])
        regs[cw >> 22 & 3][..., :3] = color_out
        regs[aw >> 22 & 3][..., 3] = alpha_out
    result = np.concatenate((regs[cw >> 22 & 3][..., :3], regs[aw >> 22 & 3][..., 3:4]), axis=-1)
    return (result & 255).astype(np.uint8)


def alpha_visible(alpha, control):
    def test(sel, ref):
        return (False, alpha < ref, alpha == ref, alpha <= ref, alpha > ref, alpha != ref, alpha >= ref, True)[sel]
    a = test(control >> 16 & 7, control & 255)
    b = test(control >> 19 & 7, control >> 8 & 255)
    return (a & b, a | b, a ^ b, a == b)[control >> 22 & 3]


def z24(depth):
    """A depth in 0..1 as the 24-bit Z buffer holds it."""
    return int(round(min(max(depth, 0.0), 1.0) * 0xFFFFFF))


def depth_stage(control, early, z, zbuf, alpha_pass):
    """BP 0x40 on a 24-bit Z buffer, updated in place; returns the fragments that reach the blender.

    Early Z (BP 0x43 bit 6) tests and writes before the alpha test, so a fragment the alpha test discards still
    writes depth; late Z writes only fragments that pass both."""
    alpha_pass = np.broadcast_to(alpha_pass, zbuf.shape)
    if not control & 1:
        return alpha_pass
    z = np.full(zbuf.shape, z, dtype=np.int64)
    zb = zbuf.astype(np.int64)
    passed = (z < z, z < zb, z == zb, z <= zb, z > zb, z != zb, z >= zb, z == z)[control >> 1 & 7]
    if control & 16:
        zbuf[passed if early else passed & alpha_pass] = z[0, 0]
    return passed & alpha_pass


def rgba8_tiles(rgba):
    """RGBA8 texels in GX's 4x4 tiles, row by row: each tile's AR pairs, then its GB pairs (32 bytes each)."""
    rgba = np.asarray(rgba, dtype=np.uint8)
    out = bytearray()
    for ty in range(0, rgba.shape[0], 4):
        for tx in range(0, rgba.shape[1], 4):
            tile = rgba[ty:ty + 4, tx:tx + 4].reshape(16, 4)
            out += tile[:, [3, 0]].tobytes() + tile[:, [1, 2]].tobytes()
    return bytes(out)


def rgba8_texels(raw, w, h):
    """Decode w x h RGBA8 texels from GX tiles."""
    out = np.zeros((h, w, 4), dtype=np.uint8)
    at = 0
    for ty in range(0, h, 4):
        for tx in range(0, w, 4):
            ar = np.frombuffer(raw[at:at + 32], np.uint8).reshape(4, 4, 2)
            gb = np.frombuffer(raw[at + 32:at + 64], np.uint8).reshape(4, 4, 2)
            out[ty:ty + 4, tx:tx + 4] = np.stack((ar[..., 1], gb[..., 0], gb[..., 1], ar[..., 0]), axis=-1)
            at += 64
    return out


def efb_writeback(memory, snap, copy):
    """An EFB copy's bytes written into memory only in the 32-byte tiles the game has not written since the copy."""
    out = bytearray(memory)
    for at in range(0, len(copy), 32):
        if memory[at:at + 32] == snap[at:at + 32]:
            out[at:at + 32] = copy[at:at + 32]
    return bytes(out)


def pixel_engine(src, dst, mode, keep_alpha, constant_alpha=None):
    """Composite RGBA8 fragments using BP 0x41 and the EFB's alpha capability.

    constant_alpha: BP 0x42's destination alpha (bit 8 on), written in place of the blended alpha."""
    src, dst = (np.asarray(x, dtype=np.uint8) for x in (src, dst))
    if mode & 1:
        s, d = (x.astype(np.int32) for x in (src, dst))
        if mode & 0x800:
            result = d - s
        else:
            sa = s[..., 3:4]
            da = d[..., 3:4] if keep_alpha else 255
            common = (sa, 255 - sa, da, 255 - da)
            sf = (0, 255, d, 255 - d, *common)[mode >> 8 & 7]
            df = (0, 255, s, 255 - s, *common)[mode >> 5 & 7]
            result = (s * sf + d * df + 127) // 255
        result = np.clip(result, 0, 255).astype(np.uint8)
    elif mode & 2:
        # Truth table in GX enum order. All operations are on stored bytes.
        s, d = src, dst
        result = (np.zeros_like(s), s & d, s & ~d, s, ~s & d, d, s ^ d, s | d,
                  ~(s | d), ~(s ^ d), ~d, s | ~d, ~s, ~s | d, ~(s & d), np.full_like(s, 255))[mode >> 12 & 15]
    else:
        result = src
    result = np.broadcast_to(result, dst.shape).copy()
    if not mode & 8:
        result[..., :3] = dst[..., :3]
    if not (keep_alpha and mode & 16):
        result[..., 3] = dst[..., 3]
    elif constant_alpha is not None and mode & 3 != 2:
        result[..., 3] = constant_alpha
    return result


def culled(gen_mode, screen_triangle):
    """GX clockwise front faces in framebuffer coordinates (positive y down)."""
    a, b, c = np.asarray(screen_triangle, dtype=float)
    edge, other = b - a, c - a
    area = edge[0] * other[1] - edge[1] * other[0]
    return area == 0 or bool((gen_mode >> 14 & 3) & (2 if area > 0 else 1))


def lighting(control, material, ambient, vertex, normal, lights):
    """XF unattenuated directional lights with independent RGB/alpha controls."""
    source = np.asarray(vertex if control & 1 else material, dtype=np.int64)
    if not control & 2:
        return source
    total = np.array(vertex if control & 64 else ambient, dtype=float)
    mask = (control >> 2 & 15) | (control >> 7 & 240)
    diffuse = control >> 7 & 3
    normal = np.asarray(normal, dtype=float)
    for i, (direction, rgba) in enumerate(lights):
        if mask & (1 << i):
            incidence = np.dot(normal, direction) if diffuse else 1.0
            if diffuse == 2:
                incidence = max(0.0, incidence)
            total += np.asarray(rgba) * incidence
    weight = total.clip(0, 255).astype(np.int64)
    return (source * (weight + (weight >> 7))) >> 8


def copy_rgba(efb, rect, size):
    """Bilinear copy with sample centers clamped to the requested EFB rectangle."""
    x, y, w, h = rect
    ow, oh = size
    if min(w, h, ow, oh) <= 0 or x < 0 or y < 0 or x + w > efb.shape[1] or y + h > efb.shape[0]:
        raise ValueError("EFB rectangle or output size is invalid")
    s = x + np.clip((np.arange(ow) + 0.5) * w / ow - 0.5, 0, w - 1)
    t = y + np.clip((np.arange(oh) + 0.5) * h / oh - 0.5, 0, h - 1)
    sx, ty = s.astype(int), t.astype(int)
    sx1, ty1 = np.minimum(sx + 1, x + w - 1), np.minimum(ty + 1, y + h - 1)
    fs, ft = (s - sx)[None, :, None], (t - ty)[:, None, None]
    top = efb[ty[:, None], sx] * (1 - fs) + efb[ty[:, None], sx1] * fs
    bottom = efb[ty1[:, None], sx] * (1 - fs) + efb[ty1[:, None], sx1] * fs
    return np.rint(top * (1 - ft) + bottom * ft).astype(np.uint8)


def texgen(source, matrix, *, stq=False, abc1=False, post=None, normalize=False):
    """Evaluate regular XF texture matrices and return homogeneous S, T, Q."""
    source = np.array(source, dtype=float, copy=True)
    if not abc1:
        source[..., 2] = 1
    matrix = np.asarray(matrix).reshape(-1, 4)
    coord = source @ matrix[:, :3].T + matrix[:, 3]
    if not stq:
        coord = np.concatenate((coord[..., :2], np.ones_like(coord[..., :1])), axis=-1)
    if post is not None:
        if normalize:
            length = np.linalg.norm(coord, axis=-1, keepdims=True)
            coord = np.divide(coord, length, out=coord, where=length != 0)
        post = np.asarray(post).reshape(3, 4)
        coord = coord @ post[:, :3].T + post[:, 3]
    coord[..., :2] = np.where(coord[..., 2:] == 0, np.clip(coord[..., :2] / 2, -1, 1), coord[..., :2])
    return coord


def fog(rgba, bp, depth24):
    """Apply BP fog parameters A, B magnitude, B shift, C/projection, and RGB."""
    a_word, b, shift, control, color = bp[0xEE:0xF3]
    mode = control >> 21
    if not mode:
        return rgba

    def float20(word):
        return struct.unpack(">f", struct.pack(">I", (word & 0xFFFFF) << 12))[0]

    a, c = float20(a_word), float20(control)
    if control & (1 << 20):
        ze = a * (depth24 / 0xFFFFFF)
    else:
        with np.errstate(divide="ignore", invalid="ignore"):
            ze = np.divide(a * 0xFFFFFF, b - (depth24 >> (shift & 31)))
    f = np.clip(np.nan_to_num(ze - c), 0, 1)
    if mode in (6, 7):
        f = 1 - f
    if mode in (5, 7):
        f *= f
    if mode >= 4:
        f = np.exp2(-8 * f)
    if mode in (4, 5):
        f = 1 - f
    k = np.asarray(f * 256, dtype=np.int64)[..., None]
    out = rgba.copy()
    rgb = [(color >> n) & 255 for n in (16, 8, 0)]
    out[..., :3] = (rgba[..., :3] * (256 - k) + np.asarray(rgb) * k) >> 8
    return out
