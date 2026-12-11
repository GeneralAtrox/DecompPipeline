"""The clean-room reference's pixel work (methods of xbp_gpu_ref.Ref): NV2A textures decoded from guest memory
(swizzled through the hardware's Morton order, linear ones read by pitch and addressed in texels, unless the caller asks
for normalised coordinates), bilinear sampling, the D3D8 texture-stage colour and alpha operations, and a triangle
rasteriser with depth, alpha test, blending and the colour write mask.

Nearest existing: targets/xbox_x86/port/runtime/xbp_d3d_gpu.c - the kit's pixel work on Direct3D 11, the code under test.
"""

import struct

import numpy as np

import xbp_gpu_combiner

LINEAR = {0x10: 0x02, 0x11: 0x05, 0x12: 0x06, 0x1C: 0x03, 0x1D: 0x04, 0x1E: 0x07, 0x2E: 0x2A}
BPP = {2: 2, 3: 2, 4: 2, 5: 2, 6: 4, 7: 4, 0x0B: 1, 0x28: 2, 0x2A: 4}
TEXTURE_MODES = {0, 1, 4, 6, 7, 9, 0x11}


def surface_shape(ref, obj):
    fmt, size = ref.rd32(obj + 12), ref.rd32(obj + 16)
    return ((size >> 12 & 0xFFF) + 1, (size & 0xFFF) + 1) if size else (1 << (fmt >> 24 & 15), 1 << (fmt >> 20 & 15))


def surface_key(ref, obj):
    # Surface-level headers and their parent texture share the same backing bytes.
    return (ref.rd32(obj + 4) & 0x03FFFFFF or obj, surface_shape(ref, obj))


def color_surface(ref, obj, create=False):
    if obj == ref.backbuffer:
        return ref.back_color
    if ref.rd32(obj) >> 16 & 7 != 5:
        return None
    key = surface_key(ref, obj)
    if create and key not in ref.targets:
        ref.targets[key] = np.zeros((*key[1], 4), np.float32)
    return ref.targets.get(key)


def bind_target(ref):
    color = color_surface(ref, ref.rt, create=True)
    if color is None:
        return False
    ref.color = color
    ref.h, ref.w = color.shape[:2]
    if not ref.zs:
        ref.depth = ref.back_depth if not ref.backbuffer and not ref.rt else None
    else:
        key = surface_key(ref, ref.zs)
        if key not in ref.depth_surfaces:
            ref.depth_surfaces[key] = np.ones(key[1], np.float32)
        depth = ref.depth_surfaces[key]
        ref.depth = depth if depth.shape[0] >= ref.h and depth.shape[1] >= ref.w else None
    return True


def copy_rects(ref, source, rects, count, dest, points):
    src = color_surface(ref, source)
    if src is None or not dest or source == dest:
        return False
    h, w = src.shape[:2]
    dh, dw = ref.back_color.shape[:2] if dest == ref.backbuffer else surface_shape(ref, dest)
    regions = []
    for i in range(count if rects else 1):
        l, t, r, b = struct.unpack("<4I", ref.rd(rects + i * 16, 16)) if rects else (0, 0, w, h)
        x, y = struct.unpack("<2I", ref.rd(points + i * 8, 8)) if points else (l, t)
        if not (l < r <= w and t < b <= h and x + r - l <= dw and y + b - t <= dh):
            return False
        regions.append((l, t, r, b, x, y))
    dst = color_surface(ref, dest, create=True) if regions else None
    if dst is None or dst is src:
        return False
    for l, t, r, b, x, y in regions:
        dst[y:y + b - t, x:x + r - l] = src[t:b, l:r]
    return True


def _cmp(n, a, b):
    return (np.zeros_like(a, bool), a < b, a == b, a <= b, a > b, a != b, a >= b, np.ones_like(a, bool))[n & 7]


def swizzle_index(w, h):
    """The texel index of (y, x): the bits of x and y interleaved from the lowest, x first, while each side has bits left."""
    xs, ys, bit, xb, yb = np.zeros(w, np.int64), np.zeros(h, np.int64), 0, 0, 0
    while (1 << xb) < w or (1 << yb) < h:
        if (1 << xb) < w:
            xs |= ((np.arange(w) >> xb) & 1) << bit
            xb, bit = xb + 1, bit + 1
        if (1 << yb) < h:
            ys |= ((np.arange(h) >> yb) & 1) << bit
            yb, bit = yb + 1, bit + 1
    return ys[:, None] | xs[None, :]


def dxt_block(raw, code):
    """One four-by-four DXT block as RGBA8."""
    c0, c1, selectors = struct.unpack("<HHI", raw[-8:])
    ends = np.array([[(c >> 11) * 255 // 31, (c >> 5 & 63) * 255 // 63,
                      (c & 31) * 255 // 31, 255] for c in (c0, c1)])
    a, b = ends
    if code == 0x0C and c0 <= c1:
        palette = np.vstack((ends, (a + b) // 2, np.zeros(4, dtype=int)))
    else:
        palette = np.vstack((ends, (2 * a + b) // 3, (a + 2 * b) // 3))
    pixels = palette[(selectors >> (2 * np.arange(16))) & 3]
    if code == 0x0E:
        bits = int.from_bytes(raw[:8], "little")
        pixels[:, 3] = [17 * (bits >> (4 * i) & 15) for i in range(16)]
    elif code == 0x0F:
        a, b = raw[:2]
        steps = 7 if a > b else 5
        alpha = [a, b] + [((steps - i) * a + i * b) // steps for i in range(1, steps)]
        if steps == 5:
            alpha += [0, 255]
        bits = int.from_bytes(raw[2:8], "little")
        pixels[:, 3] = [alpha[bits >> (3 * i) & 7] for i in range(16)]
    return pixels.reshape(4, 4, 4)


def texture(self, s):
    """Stage s's texture as ((h, w, 4) float RGBA, linear?) or None."""
    res = self.tex[s]
    if not res:
        return None
    data, fmtw, sizew = self.rd32(res + 4) & 0x03FFFFFF, self.rd32(res + 12), self.rd32(res + 16)
    code = (fmtw >> 8) & 0xFF
    key = surface_key(self, res)
    if key in self.targets and (self.rt == self.backbuffer or key != surface_key(self, self.rt)):
        return self.targets[key], code in LINEAR
    if key in self.depth_surfaces and code in (0x2A, 0x2E):
        d = self.depth_surfaces[key]
        return np.stack((d, np.ones_like(d), np.zeros_like(d), np.zeros_like(d)), -1), code in LINEAR
    if code in (0x0C, 0x0E, 0x0F):
        w, h = 1 << ((fmtw >> 20) & 0xF), 1 << ((fmtw >> 24) & 0xF)
        pitch = 8 if code == 0x0C else 16
        pixels = np.empty(((h + 3) // 4 * 4, (w + 3) // 4 * 4, 4), np.uint8)
        for y in range(0, h, 4):
            for x in range(0, w, 4):
                pixels[y:y + 4, x:x + 4] = dxt_block(self.rd(data, pitch), code)
                data += pitch
        return pixels[:h, :w].astype(np.float32) / 255, False
    linear, base = code in LINEAR, LINEAR.get(code, code)
    bpp = BPP.get(base, 0)
    if not bpp:
        return None
    if linear:
        w, h, pitch = (sizew & 0xFFF) + 1, ((sizew >> 12) & 0xFFF) + 1, ((sizew >> 24) + 1) * 64
        raw = np.frombuffer(self.rd(data, pitch * h), np.uint8).reshape(h, pitch)[:, :w * bpp]
    else:
        w, h = 1 << ((fmtw >> 20) & 0xF), 1 << ((fmtw >> 24) & 0xF)
        raw = np.frombuffer(self.rd(data, w * h * bpp), np.uint8).reshape(-1, bpp)[swizzle_index(w, h)].reshape(h, w * bpp)
    if base == 0x0B:
        palette = self.pal[s]
        if not palette:
            return None
        colors = np.frombuffer(self.rd(self.rd32(palette + 4), 1024), "<u4")[raw]
        rgba = [(colors >> shift & 255) / 255.0 for shift in (16, 8, 0, 24)]
        return np.stack(rgba, -1).astype(np.float32), linear
    v = np.ascontiguousarray(raw).view("<u4" if bpp == 4 else "<u2").reshape(h, w).astype(np.int64)
    one = np.ones((h, w))
    if base == 0x28:
        rgba = [np.zeros_like(v), (v >> 8) / 255.0, (v & 255) / 255.0, one]
    elif base == 0x2A:
        rgba = [(v >> 8) / 16777215.0, one, np.zeros_like(v), np.zeros_like(v)]
    elif bpp == 4:
        rgba = [v >> 16 & 255, v >> 8 & 255, v & 255, (v >> 24) if base == 6 else one * 255]
        rgba = [c / 255.0 for c in rgba]
    elif base == 5:
        rgba = [(v >> 11) / 31.0, (v >> 5 & 63) / 63.0, (v & 31) / 31.0, one]
    elif base in (2, 3):
        rgba = [(v >> 10 & 31) / 31.0, (v >> 5 & 31) / 31.0, (v & 31) / 31.0, (v >> 15).astype(float) if base == 2 else one]
    else:
        rgba = [(v >> 8 & 15) / 15.0, (v >> 4 & 15) / 15.0, (v & 15) / 15.0, (v >> 12) / 15.0]
    return np.stack(rgba, -1).astype(np.float32), linear


def _address(i, n, mode):
    if mode == 2:
        i = np.mod(i, 2 * n)
        return np.where(i >= n, 2 * n - 1 - i, i)
    return np.clip(i, 0, n - 1) if mode in (3, 4, 5) else np.mod(i, n)


def sample(self, s, uv):
    if s not in self.texture_cache:
        self.texture_cache[s] = self.texture(s)
    got = self.texture_cache[s]
    if got is None:
        return np.ones((len(uv), 4), np.float32)
    t, linear = got
    h, w = t.shape[:2]
    if linear and not self.linear_normalized:
        fu, fv = uv[:, 0] - 0.5, uv[:, 1] - 0.5
    else:
        fu, fv = uv[:, 0] * w - 0.5, uv[:, 1] * h - 0.5
    x0, y0 = np.floor(fu).astype(np.int64), np.floor(fv).astype(np.int64)
    ax, ay = (fu - x0)[:, None], (fv - y0)[:, None]
    xa, xb = _address(x0, w, self.tss[s][0]), _address(x0 + 1, w, self.tss[s][0])
    ya, yb = _address(y0, h, self.tss[s][1]), _address(y0 + 1, h, self.tss[s][1])
    return (t[ya, xa] * (1 - ax) * (1 - ay) + t[ya, xb] * ax * (1 - ay) + t[yb, xa] * (1 - ax) * ay + t[yb, xb] * ax * ay)


def _arg(a, cur, dif, tex, tf):
    v = (dif, cur, tex, tf)[a & 3] if (a & 0xF) < 4 else np.zeros_like(cur)
    if a & 0x20:
        v = np.repeat(v[:, 3:4], 4, 1)
    return 1.0 - v if a & 0x10 else v


def _op(op, a, b):
    table = {2: a, 3: b, 4: a * b, 5: 2 * a * b, 6: 4 * a * b, 7: a + b, 8: a + b - 0.5, 9: 2 * (a + b - 0.5), 10: a - b,
             11: a + b - a * b}
    return np.clip(table.get(op, a * b), 0, 1)


def fog_factor(self, coord):
    mode, _, enabled, _, bias, scale, *_ = self.fog
    if not enabled:
        return np.ones_like(coord)
    x = coord * scale
    if mode in (0x800, 0x802):
        factor = bias + np.exp2(np.minimum(16 * x, 128)) - 1.5
    elif mode in (0x801, 0x803):
        factor = bias + np.exp2(-32 * x * x) - 1.5
    else:
        factor = bias + x - 1
    return np.clip(np.abs(factor) if 0x802 <= mode <= 0x804 else factor, 0, 1)


def _signed_byte(component):
    byte = component * 255
    return np.maximum(-1, np.where(byte >= 128, byte - 256, byte) / 127)


def _dot_map(rgb, mode):
    byte = rgb * 255
    if mode == 1:
        return (byte - 128) / 127
    if mode == 2:
        return np.where(byte >= 128, byte - 255.5, byte + 0.5) / 127.5
    return _signed_byte(rgb) if mode == 3 else rgb


def _program(self, words, dif, spec, coords, fog):
    textures = []
    dots = {}
    for stage in range(4):
        mode = words[54] >> (5 * stage) & 31
        uv = coords[:, stage]
        dep = (words[56] >> (8 + 4 * stage)) & 15 if stage >= 2 else 0
        if mode in (0, 0x11):
            pixels = np.zeros_like(dif)
            if mode == 0:
                pixels[:, 3] = 1
        elif mode == 1:
            q = np.where(uv[:, 3:4] == 0, 1, uv[:, 3:4])
            pixels = self.sample(stage, uv[:, :2] / q)
        elif mode == 4:
            pixels = np.clip(uv, 0, 1)
        if mode in (0x11, 9):
            mapping = (words[55] >> (4 * (stage - 1))) & 15
            dots[stage] = np.sum(uv[:, :3] * _dot_map(textures[dep][:, :3], mapping), axis=1)
            if mode == 9:
                pixels = self.sample(stage, np.column_stack((dots[stage - 1], dots[stage])))
        elif mode in (6, 7):
            prev = textures[dep]
            m00, m01, m11, m10, scale, offset = struct.unpack("<6f", struct.pack("<6I", *self.tss[stage][22:28]))
            bump = _signed_byte(prev[:, [2, 1]]) @ np.array(((m00, m01), (m10, m11)))
            pixels = self.sample(stage, uv[:, :2] + bump)
            if mode == 7:
                pixels[:, :3] *= (prev[:, 0] * scale + offset)[:, None]
        textures.append(pixels)
    return xbp_gpu_combiner.evaluate(words, dif, spec, fog, textures, argb)


def unsupported_texture_mode(words):
    modes = tuple(words[54] >> (5 * i) & 31 for i in range(4))
    for stage, mode in enumerate(modes):
        if mode not in TEXTURE_MODES:
            return mode
        if mode in (6, 7, 9, 0x11):
            dep = (words[56] >> (8 + 4 * stage)) & 15 if stage >= 2 else 0
            if dep >= stage:
                return mode
        if mode in (9, 0x11):
            if ((words[55] >> (4 * (stage - 1))) & 15) > 3 or (mode == 9 and modes[stage - 1] != 0x11):
                return mode
    return None


def combine(self, dif, spec, attrs):
    """Execute the bound register combiners or the active fixed-function texture stages."""
    coords = attrs[:, :16].reshape(-1, 4, 4)
    fog = np.empty_like(dif)
    fog[:, :3] = argb(self.fog[3])[[2, 1, 0]]
    fog[:, 3] = attrs[:, 16]
    if self.combiner:
        return _program(self, self.combiner, dif, spec, coords, fog)
    cur = dif
    tf = np.broadcast_to(argb(self.tfactor), dif.shape)
    for s in range(4):
        st = self.tss[s]
        if st[12] <= 1:
            break
        tex = self.sample(s, coords[:, s, :2])
        rgb = _op(st[12], _arg(st[14], cur, dif, tex, tf), _arg(st[15], cur, dif, tex, tf))
        alpha = cur[:, 3:4] if st[16] == 1 else _op(st[16], _arg(st[18], cur, dif, tex, tf), _arg(st[19], cur, dif, tex, tf))[:, 3:4]
        cur = np.concatenate([rgb[:, :3], alpha], 1)
    cur = cur.copy()
    cur[:, :3] = fog[:, :3] * (1 - fog[:, 3:4]) + cur[:, :3] * fog[:, 3:4]
    return cur


def argb(word):
    return np.array([word >> shift & 255 for shift in (16, 8, 0, 24)], np.float32) / 255.0


def _factor(code, src, dst, constant):
    if 0x8001 <= code <= 0x8004:
        factor = constant if code < 0x8003 else constant[3]
        return 1 - factor if code in (0x8002, 0x8004) else factor
    one = np.ones_like(src)
    sat = np.minimum(src[:, 3:4], 1 - dst[:, 3:4]) * one
    sat[:, 3] = 1
    return {0: 0 * one, 1: one, 0x300: src, 0x301: 1 - src, 0x302: src[:, 3:4] * one, 0x303: (1 - src[:, 3:4]) * one,
            0x304: dst[:, 3:4] * one, 0x305: (1 - dst[:, 3:4]) * one, 0x306: dst, 0x307: 1 - dst, 0x308: sat}.get(code, one)


def raster(self, idx, sx, sy, sz, iw, col, uv):
    if not all(np.isfinite(a[idx]).all() for a in (sx, sy, sz, iw, col, uv)):
        return
    X, Y = sx[idx].astype(np.float64), sy[idx].astype(np.float64)
    area = (X[1] - X[0]) * (Y[2] - Y[0]) - (X[2] - X[0]) * (Y[1] - Y[0])
    if not np.isfinite(area) or area == 0 or (self.cull == 0x900 and area > 0) or (self.cull == 0x901 and area < 0):
        return
    x0, x1 = max(int(np.floor(X.min())), 0), min(int(np.ceil(X.max())), self.w)
    y0, y1 = max(int(np.floor(Y.min())), 0), min(int(np.ceil(Y.max())), self.h)
    if not self.pretransformed():
        # Clip-space vertices can project outside the viewport. Window-space vertices cover the full target.
        left, top, width, height = self.vp[:4]
        x0, x1 = max(x0, int(np.ceil(left - .5))), min(x1, int(np.ceil(left + width - .5)))
        y0, y1 = max(y0, int(np.ceil(top - .5))), min(y1, int(np.ceil(top + height - .5)))
    if x0 >= x1 or y0 >= y1:
        return
    py, px = np.mgrid[y0:y1, x0:x1] + 0.5
    b0 = ((X[1] - px) * (Y[2] - py) - (X[2] - px) * (Y[1] - py)) / area
    b1 = ((X[2] - px) * (Y[0] - py) - (X[0] - px) * (Y[2] - py)) / area
    b = np.stack([b0, b1, ((X[0] - px) * (Y[1] - py) - (X[1] - px) * (Y[0] - py)) / area], -1)  # each edge exact
    inside = np.ones(b0.shape, bool)
    for i in range(3):  # a centre on an edge is drawn only for a top or left edge (Direct3D's fill rule)
        p, q = (i + 1) % 3, (i + 2) % 3
        if Y[p] == Y[q]:
            top_left = Y[i] > Y[p]
        else:
            top_left = X[i] > X[p] + (Y[i] - Y[p]) * (X[q] - X[p]) / (Y[q] - Y[p])
        inside &= (b[..., i] > 0) | ((b[..., i] == 0) & top_left)
    ys, xs, b = (py[inside] - 0.5).astype(int), (px[inside] - 0.5).astype(int), b[inside]
    if not len(b):
        return
    z = b @ sz[idx].astype(np.float64)
    pw = b * iw[idx]
    total = pw.sum(1, keepdims=True)
    near, far = (0.0, 1.0) if self.pretransformed() else self.vp[4:6]
    valid = (total[:, 0] > 0) & (z >= near) & (z <= far)
    if not valid.any():
        return
    ys, xs, z, pw = ys[valid], xs[valid], z[valid], pw[valid] / total[valid]
    dif, spec = (pw @ col[idx, k].astype(np.float64) for k in range(2))
    src = self.combine(dif, spec, pw @ uv[idx])
    depth_enabled = self.zenable and self.depth is not None
    keep = _cmp(self.simple[0x15], z, self.depth[ys, xs]) if depth_enabled else np.ones(len(z), bool)
    if self.simple[0] & 1:
        keep &= _cmp(self.simple[0xF], src[:, 3], (self.simple[0x10] & 255) / 255.0)
    ys, xs, src, z = ys[keep], xs[keep], src[keep], z[keep]
    dst = self.color[ys, xs]
    out = src
    if self.simple[1] & 1:
        constant = argb(self.simple[0x13])
        s = src * _factor(self.simple[0x11], src, dst, constant)
        d = dst * _factor(self.simple[0x12], src, dst, constant)
        out = {0x800A: s - d, 0x800B: d - s, 0x8007: np.minimum(src, dst), 0x8008: np.maximum(src, dst)}.get(self.simple[0x14], s + d)
    m = self.simple[0x16]
    mask = np.array([m >> 16 & 1, m >> 8 & 1, m & 1, m >> 24 & 1], bool)
    self.color[ys, xs] = np.where(mask, np.round(np.clip(out, 0, 1) * 255) / 255, dst)
    if depth_enabled and self.simple[0x17]:
        self.depth[ys, xs] = z
