"""A clean-room NV2A / D3D8 reference for the Xbox GPU oracle: a pack's calls (xbp_gpu_oracle.read_pack) run against its
own D3D8 state, fixed-function or VP1.1 vertices (xbp_gpu_vp.py), NV2A textures (swizzled and linear formats, linear ones
addressed in texels as the hardware does), the texture-stage combiners, then a NumPy rasteriser: pixel centres at +0.5,
perspective-correct attributes, bilinear sampling, depth, alpha test, blending and the colour write mask, into an 8-bit
RGBA target.

Nearest existing: targets/xbox_x86/port/runtime/xbp_d3d_*.c - the kit's D3D8 on Direct3D 11, the code under test.
"""

import struct
import zlib
from pathlib import Path

import numpy as np

import xbp_gpu_combiner
import xbp_gpu_oracle
import xbp_gpu_raster
import xbp_gpu_records
import xbp_gpu_vp


def _f32(w):
    return struct.unpack("<f", struct.pack("<I", w & 0xFFFFFFFF))[0]


class Ref:
    def __init__(self, mem, linear_normalized=False, records=None):
        self.mem, self.linear_normalized = mem, linear_normalized
        self.simple = [0] * 0x60
        self.tss = [[0] * 32 for _ in range(4)]
        self.xf = [np.eye(4, dtype=np.float32) for _ in range(10)]
        self.tex, self.stream, self.stride, self.vsh, self.consts = [0] * 4, [0] * 16, [0] * 16, {}, np.zeros((192, 4), np.float32)
        self.shader, self.base_vertex, self.cull, self.zenable, self.tfactor, self.draws = 0, 0, 0x901, 1, 0xFFFFFFFF, 0
        self.pal = [0] * 4
        self.pixel_shader = self.constant_mode = self.tss_guest = 0
        self.ps_constants = {}
        self.fog = [0x2601, 0, 0, 0, 2.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]
        self.records = records
        self.texture_cache = {}
        self.backbuffer = self.rt = self.zs = 0
        self.targets, self.depth_surfaces = {}, {}
        self.max_draw = None
        self.size(640, 480)

    def size(self, w, h):
        self.w, self.h = w, h
        self.color, self.depth = np.zeros((h, w, 4), np.float32), np.ones((h, w), np.float32)
        self.color[..., 3] = 1
        self.back_color, self.back_depth = self.color, self.depth
        self.vp = [0.0, 0.0, float(w), float(h), 0.0, 1.0]

    def restore(self, head):
        """Decode the little-endian XbpD3d and XbpVsh snapshot layouts from gpu_pack_v1."""
        data, size = head["state"], head["xd_size"]
        self.size(head["width"], head["height"])
        if size:
            # A suffix was added as the runtime gained pixel shaders, fog and deferred texture state.
            if size not in (1820, 1824, 1828, 1872, 1876, 1912):
                raise ValueError(f"unknown XbpD3d snapshot size {size}")
            state = data[:size].ljust(1912, b"\0")
            words = struct.unpack("<478I", state)
            self.backbuffer, self.rt, self.zs = words[2], words[4], words[5]
            if words[6:8] != (self.w, self.h):
                self.size(*words[6:8])
            self.tex, self.pal = list(words[8:12]), list(words[12:16])
            self.stream, self.stride = list(words[16:32]), list(words[32:48])
            self.base_vertex, self.shader = words[49:51]
            self.xf = np.frombuffer(state, "<f4", 160, 204).reshape(10, 4, 4).copy()
            self.vp = list(struct.unpack_from("<6f", state, 844))
            self.simple = list(words[217:313])
            self.cull, _, self.zenable, _, self.tfactor = words[313:318]
            self.tss = [list(words[i:i + 32]) for i in range(321, 449, 32)]
            if size <= 1828:
                for stage in self.tss:
                    stage[28] = stage[23]
            self.pixel_shader, self.constant_mode = words[455:457]
            if size >= 1872:
                self.fog = list(struct.unpack_from("<4I7f", state, 1828))
            self.tss_guest = words[468]
            self.ps_constants = {i: words[469 + i] for i in range(8) if words[477] & (1 << i)}
        count = head["vsh_count"]
        if count == 0xFFFFFFFF:
            return
        if count > 512 or len(data) != size + 3072 + count * 2440:
            raise ValueError("invalid XbpVsh snapshot")
        self.consts = np.frombuffer(data, "<f4", 192 * 4, size).reshape(192, 4).copy()
        for i in range(count):
            at = size + 3072 + i * 2440
            n, viewport = struct.unpack_from("<2I", data, at)
            if n > 136:
                raise ValueError(f"invalid XbpVsh instruction count {n}")
            code = np.frombuffer(data, "<u4", n * 4, at + 8).reshape(n, 4) if n else None
            inputs = struct.iter_unpack("<4I", data[at + 2184:at + 2440])
            decl = {reg: (stream, offset, kind) for reg, (used, stream, offset, kind) in enumerate(inputs) if used}
            self.vsh[0x10001 + 2 * i] = decl, code, bool(viewport)

    def rd(self, a, n):
        a &= 0x03FFFFFF
        return bytes(self.mem[a:a + n])

    def rd32(self, a):
        return struct.unpack("<I", self.rd(a, 4))[0]

    def ps_definition(self):
        handle = self.pixel_shader
        if handle and self.rd32(handle + 8) == handle + 12:
            return self.rd(handle + 12, 240)
        return b""

    def simple_state(self, method, value):
        if 0x300 <= method < 0x480:
            self.simple[(method - 0x300) // 4] = value
        elif method in (0x29C, 0x2A0, 0x2A4, 0x2A8):
            self.fog[(method - 0x29C) // 4] = value
        elif 0x9C0 <= method <= 0x9C8:
            self.fog[4 + (method - 0x9C0) // 4] = _f32(value)
        elif 0x9D0 <= method <= 0x9DC:
            self.fog[7 + (method - 0x9D0) // 4] = _f32(value)

    def set_tss(self, stage, state, value):
        self.tss[stage][state] = value
        if self.tss_guest:
            at = (self.tss_guest & 0x03FFFFFF) + (stage * 32 + state) * 4
            struct.pack_into("<I", self.mem, at, value)

    def call(self, name, ecx, edx, a):
        n = name.replace("D3DDevice_", "")
        if name == "Direct3D_CreateDevice":
            self.size(*(struct.unpack("<2I", self.rd(a[4], 8)) if a[4] else (640, 480)))
            s = self.simple
            s[0x15], s[0xF], s[0x11], s[0x12], s[0x14], s[0x16], s[0x17] = 0x203, 0x207, 1, 0, 0x8006, 0x01010101, 1
            self.tss[0][12:20] = [4, 0, 2, 1, 2, 0, 2, 1]
            for i, t in enumerate(self.tss[1:], 1):
                t[12] = t[16] = 1
                t[28] = i
            xbp_gpu_records.record(self.records, "clear", flags=0xF3, color="0xff000000", z=1, stencil=0, applied=True)
        elif n == "Clear":
            argb, z = a[3], _f32(a[4])
            applied = xbp_gpu_raster.bind_target(self)
            if applied and a[2] & 0xF0:
                self.color[:] = xbp_gpu_raster.argb(argb)
            if applied and self.depth is not None and a[2] & 1:
                self.depth[:] = min(max(z, 0.0), 1.0)
            xbp_gpu_records.record(self.records, "clear", flags=a[2], color=f"0x{argb:08x}",
                                   z=z if np.isfinite(z) else 0.0, stencil=a[5], applied=applied)
        elif n == "SetRenderState_Simple":
            self.simple_state(ecx & 0x1FFC, edx)
        elif n in ("SetRenderState_CullMode", "SetRenderState_ZEnable", "SetRenderState_TextureFactor"):
            setattr(self, {"SetRenderState_CullMode": "cull", "SetRenderState_ZEnable": "zenable"}.get(n, "tfactor"), a[0])
        elif n == "SetRenderState_FogColor":
            argb = a[0]
            self.fog[3] = (argb & 0xFF00FF00) | (argb >> 16 & 255) | (argb & 255) << 16
        elif n == "SetRenderState_FogEnable":
            self.fog[2] = a[0]
        elif n in ("SetTextureStageState", "SetTextureStageStateNotInline"):
            self.set_tss(a[0] & 3, a[1] & 31, a[2])
        elif n == "SetTextureState_TexCoordIndex":
            self.set_tss(a[0] & 3, 28, a[1])
        elif n == "SetTextureState_BumpEnv" and 22 <= a[1] <= 27:
            self.set_tss(a[0] & 3, a[1], a[2])
        elif n == "SetRenderTarget":
            self.rt, self.zs = a[0] or self.rt, a[1]
        elif n == "CopyRects":
            if not xbp_gpu_raster.copy_rects(self, *a[:5]):
                xbp_gpu_records.record(self.records, "skip", reason="CopyRects with unavailable surfaces or invalid bounds",
                                       expected=False, call=name)
        elif n == "SetTransform" and a[0] < 10:
            self.xf[a[0]] = np.frombuffer(self.rd(a[1], 64), "<f4").reshape(4, 4)
        elif n == "SetViewport":
            v = struct.unpack("<4I2f", self.rd(a[0], 24))
            self.vp = [float(x) for x in v]
        elif n == "SetPalette":
            self.pal[a[0] & 3] = a[1]
        elif n == "SetPixelShader" and (not a[0] or self.rd32(a[0] + 8) == a[0] + 12):
            self.pixel_shader = a[0]
        elif n == "SetPixelShaderConstant" and a[0] < 8 and a[2] <= 8 - a[0]:
            for i, rgba in enumerate(struct.iter_unpack("<4f", self.rd(a[1], a[2] * 16)), a[0]):
                self.ps_constants[i] = sum(int(min(1, max(0, c)) * 255 + .5) << s for c, s in zip(rgba, (16, 8, 0, 24)))
        elif n == "SetTexture":
            self.tex[a[0] & 3] = a[1]
        elif n == "SetStreamSource":
            self.stream[a[0] & 15], self.stride[a[0] & 15] = a[1], a[2]
        elif n == "SetIndices":
            self.base_vertex = a[1]
        elif n == "SetVertexShader":
            self.shader = a[0]
        elif n == "SelectVertexShader" and a[0]:
            self.shader = a[0]
        elif n == "CreateVertexShader":
            hdr = self.rd32(a[1]) if a[1] else 0
            code = np.frombuffer(self.rd(a[1] + 4, 16 * (hdr >> 16)), "<u4").reshape(-1, 4) if hdr & 0xFFFF == 0x2078 else None
            handle = 0x00010001 + 2 * len(self.vsh)
            viewport = code is not None and xbp_gpu_vp.uses_viewport(code)
            self.vsh[handle] = xbp_gpu_vp.parse_decl(self.rd32, a[0]) if a[0] else {}, code, viewport
            self.mem[a[2] & 0x03FFFFFF:(a[2] & 0x03FFFFFF) + 4] = struct.pack("<I", handle)
        elif n == "SetShaderConstantMode":
            self.constant_mode = a[0]
        elif n.startswith("SetVertexShaderConstant") or n == "D3DDevice::SetVertexShaderConstant":
            fast = {"SetVertexShaderConstant1": 1, "SetVertexShaderConstant4": 4}.get(n, a[0] // 4 if "NotInline" in n else None)
            reg, src, cnt = (ecx, edx, fast) if fast is not None else (a[0] + 96, a[1], a[2])
            for i in range(cnt):
                if 0 <= reg + i < 192:
                    self.consts[reg + i] = np.frombuffer(self.rd(src + 16 * i, 16), "<f4")
        elif n in ("DrawVerticesUP", "DrawVertices", "DrawIndexedVertices", "DrawIndexedVerticesUP"):
            self.draw(n, a)
        elif n in ("RunPushBuffer", "KickPushBuffer", "End"):
            xbp_gpu_records.record(self.records, "skip", reason=f"{name} needs additional reference state", expected=False, call=name)
        elif name.startswith("D3D8@"):
            xbp_gpu_records.record(self.records, "skip", reason=f"{name} is not modelled", expected=False, call=name)
        elif n in ("SetScissors", "SetRenderStateNotInline", "SetMaterial", "SetLight",
                   "LightEnable", "SetGammaRamp", "SetFlickerFilter", "SetSoftDisplayFilter", "SetScreenSpaceOffset"):
            xbp_gpu_records.record(self.records, "skip", reason=f"{name} is taken and not applied", expected=True, call=name)

    def vertices(self, first, count, up=None, up_stride=0):
        """(N, 16, 4) inputs: a program's declared registers, or the FVF as v0 position, v3 diffuse, v9 texture 0."""
        regs = np.zeros((count, 16, 4), np.float32)
        regs[:, :, 3] = 1.0
        if self.shader & 1:
            decl = self.vsh[self.shader][0]
        else:
            f, off, decl = self.shader, 0, {}
            pos = f & 0xE
            decl[0] = (0, 0, 0x42 if pos == 4 else 0x32)
            off = 16 if pos == 4 else 12 + (4 * ((pos - 4) // 2) if pos >= 6 else 0)
            off += 12 * bool(f & 0x10) + 4 * bool(f & 0x20)
            if f & 0x40:
                decl[3], off = (0, off, 0x40), off + 4
            if f & 0x80:
                decl[4], off = (0, off, 0x40), off + 4
            for i in range(min((f >> 8) & 0xF, 4)):
                size = (2, 3, 4, 1)[(f >> (16 + 2 * i)) & 3]
                decl[9 + i], off = (0, off, size << 4 | 2), off + size * 4
            regs[:, 3] = 1.0
            regs[:, 4] = 0.0
        for reg, (st, off, typ) in decl.items():
            stride = up_stride if up is not None else self.stride[st]
            if (up is not None and (st or off + xbp_gpu_vp.type_size(typ) > stride)) or (up is None and not self.stream[st]):
                continue
            base = up if up is not None else (self.rd32(self.stream[st] + 4) & 0x03FFFFFF) + first * stride
            for i in range(count):
                regs[i, reg] = xbp_gpu_vp.fetch(typ, self.rd(base + i * stride + off, 16))
        return regs

    def draw(self, n, a):
        if self.shader & 1 and self.shader not in self.vsh:
            xbp_gpu_records.record(self.records, "skip", reason="a vertex shader program the reference does not know", expected=False)
            return
        if self.tss_guest:
            for stage, values in enumerate(struct.iter_unpack("<32I", self.rd(self.tss_guest, 512))):
                if 0 < values[12] <= 26:
                    self.tss[stage] = list(values)
        if n == "DrawVerticesUP":
            prim, count, regs = a[0], a[1], self.vertices(0, a[1], a[2], a[3])
            order = np.arange(count)
        elif n == "DrawVertices":
            prim, count, regs, order = a[0], a[2], self.vertices(a[1], a[2]), np.arange(a[2])
        else:
            if not a[1]:
                return
            order = np.frombuffer(self.rd(a[2], 2 * a[1]), "<u2").astype(np.int64)
            prim, count = a[0], a[1]
            vertices = int(order.max()) + 1
            regs = self.vertices(0, vertices, a[3], a[4]) if n == "DrawIndexedVerticesUP" else self.vertices(self.base_vertex, vertices)
        tris = _triangles(prim, len(order))
        if not tris:
            if prim in (1, 2, 3, 4):
                xbp_gpu_records.record(self.records, "skip", reason="point or line rasterization", expected=False)
            return
        if self.max_draw is not None and self.draws >= self.max_draw:
            xbp_gpu_records.record(self.records, "skip", reason="past --max-draw", expected=True)
            return
        self.draws += 1
        self.texture_cache.clear()
        definition = self.ps_definition()
        self.combiner = xbp_gpu_combiner.bound_words(definition, self.ps_constants) if definition else None
        if self.combiner:
            mode = xbp_gpu_raster.unsupported_texture_mode(self.combiner)
            if mode is not None:
                xbp_gpu_records.record(self.records, "skip", reason=f"unsupported NV2A texture mode 0x{mode:02x}", expected=False)
                return
        if not xbp_gpu_raster.bind_target(self):
            xbp_gpu_records.record(self.records, "skip", reason="unavailable render target", expected=False)
            return
        with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
            sx, sy, sz, iw, col, uv = self.transform(regs)
        if self.records is not None:
            used = np.unique(order) if n in ("DrawIndexedVertices", "DrawIndexedVerticesUP") else slice(None)
            xbp_gpu_records.draw(self, 3 * len(tris), sx[used], sy[used], sz[used], iw[used], uv[used])
        for t in tris:
            self.raster(order[list(t)], sx, sy, sz, iw, col, uv)

    def pretransformed(self):
        if self.shader & 1:
            _, code, viewport = self.vsh[self.shader]
            return code is not None and (not viewport or bool(self.constant_mode & 0x10))
        return self.shader & 0xE == 4

    def transform(self, regs):
        x, y, z, w = (regs[:, 0, k] for k in range(4))
        X, Y, W, H, z0, z1 = self.vp
        if self.shader & 1 and self.vsh[self.shader][1] is not None:
            _, code, standard = self.vsh[self.shader]
            viewport = standard and not self.constant_mode & 0x10
            out = xbp_gpu_vp.run(code, regs, self.consts, viewport)
            p = out[:, 0]
            col = np.floor(np.clip(out[:, 3:5], 0, 1) * 255 + .5) / 255
            attrs = np.column_stack((out[:, 9:13].reshape(-1, 16), xbp_gpu_raster.fog_factor(self, out[:, 5, 0])))
            ww = np.where(p[:, 3] != 0, p[:, 3], 1.0)
            if viewport:
                return X + (p[:, 0] + 1) * .5 * W, Y + (1 - p[:, 1]) * .5 * H, z0 + p[:, 2] * (z1 - z0), 1 / ww, col, attrs
            return p[:, 0], p[:, 1], p[:, 2] / 16777215.0, 1.0 / ww, col, attrs
        col = regs[:, 3:5]
        coords = np.zeros((len(regs), 4, 4), np.float32)
        coords[:, :, 3] = 1
        for i, state in enumerate(self.tss):
            if (coord := state[28] & 0xFFFF) < 4:
                coords[:, i] = regs[:, 9 + coord]
        attrs = np.column_stack((coords.reshape(-1, 16), xbp_gpu_raster.fog_factor(self, col[:, 1, 3])))
        if not self.shader & 1 and self.shader & 0xE == 4:
            return x, y, z / 16777215.0, w, col, attrs
        m = self.xf[6] @ self.xf[0] @ self.xf[1]
        c = np.stack([x, y, z, np.ones_like(x)], 1) @ m
        return (X + (c[:, 0] / c[:, 3] + 1) * 0.5 * W, Y + (1 - c[:, 1] / c[:, 3]) * 0.5 * H,
                z0 + c[:, 2] / c[:, 3] * (z1 - z0), 1.0 / c[:, 3], col, attrs)

    raster, texture, sample, combine = (xbp_gpu_raster.raster, xbp_gpu_raster.texture, xbp_gpu_raster.sample,
                                        xbp_gpu_raster.combine)


def _triangles(prim, n):
    if prim == 5:
        return [(i, i + 1, i + 2) for i in range(0, n - 2, 3)]
    if prim == 6:
        return [(i, i + 1, i + 2) if i % 2 == 0 else (i + 1, i, i + 2) for i in range(n - 2)]
    if prim in (7, 10):
        return [(0, i, i + 1) for i in range(1, n - 1)]
    if prim == 8:
        return [t for i in range(0, n - 3, 4) for t in ((i, i + 1, i + 2), (i, i + 2, i + 3))]
    if prim == 9:
        return [t for i in range(0, n - 3, 2) for t in ((i, i + 1, i + 2), (i + 1, i + 3, i + 2))]
    return []


def render_pack(pack, max_draw=None, linear_normalized=False, records=None):
    """The pack's final picture as (h, w, 4) uint8 RGBA, alpha shown as opaque (as the replay writes it)."""
    manifest, head, calls, mem = xbp_gpu_oracle.read_pack(pack)
    ref = Ref(mem, linear_normalized, records)
    ref.restore(head)
    ref.max_draw = max_draw
    missing = xbp_gpu_oracle.missing_pixel_constants(manifest, head, calls)
    for i, (name, ecx, edx, args, patches) in enumerate(calls):
        for addr, data in patches:
            mem[addr:addr + len(data)] = data
        if i == missing:
            xbp_gpu_records.record(records, "skip", reason="uncaptured pixel shader constants", expected=False, call=name)
        ref.call(name, ecx, edx, args)
    img = (np.clip(ref.back_color, 0, 1) * 255 + 0.5).astype(np.uint8)
    img[..., 3] = 255
    xbp_gpu_records.present(records, head["frame"], img)
    return img


def write_png(path, rgba):
    h, w = rgba.shape[:2]
    raw = b"".join(b"\0" + rgba[y].tobytes() for y in range(h))
    chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))  # noqa: E731
    Path(path).write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">2I5B", w, h, 8, 6, 0, 0, 0)) +
                           chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def read_png(path):
    """An 8-bit RGBA PNG as (h, w, 4) uint8 (all five row filters)."""
    data, at, idat = Path(path).read_bytes(), 8, b""
    while at < len(data):
        n, kind = struct.unpack(">I4s", data[at:at + 8])
        if kind == b"IHDR":
            w, h = struct.unpack(">2I", data[at + 8:at + 16])
        idat += data[at + 8:at + 8 + n] if kind == b"IDAT" else b""
        at += 12 + n
    raw, out, prev = zlib.decompress(idat), np.zeros((h, w * 4), np.uint8), np.zeros(w * 4, np.int64)
    for y in range(h):
        f, row = raw[y * (w * 4 + 1)], np.frombuffer(raw, np.uint8, w * 4, y * (w * 4 + 1) + 1).astype(np.int64)
        if f == 0:
            cur = row
        elif f == 2:
            cur = (row + prev) & 255
        elif f == 1:
            cur = np.cumsum(row.reshape(w, 4), 0).reshape(-1) & 255
        else:
            cur = np.zeros(w * 4, np.int64)
            for x in range(w * 4):
                a, c, b = (cur[x - 4] if x >= 4 else 0), (prev[x - 4] if x >= 4 else 0), prev[x]
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pred = (a + b) // 2 if f == 3 else a if pa <= pb and pa <= pc else b if pb <= pc else c
                cur[x] = (row[x] + pred) & 255
        out[y], prev = cur, cur
    return out.reshape(h, w, 4)
