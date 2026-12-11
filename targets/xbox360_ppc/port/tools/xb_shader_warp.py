"""Runs a shader_convert.py HLSL text on the Direct3D 11 WARP software device, headless (no window, no swap chain): the text is
wrapped in a compute shader that feeds each invocation's inputs from a constant buffer and writes its outputs to a buffer, with
every texture replaced by one that returns xb_shader_ref.TEXEL and discard by a kill flag. For xb_shader_oracle.py.

Nearest existing: targets/xbox360_ppc/port/tools/shader_bytecode.py - it compiles the same texts at build time and keeps the
bytecode; nothing there runs them. port/tools/gpu_unit_d3d11.c (Card G1) is a C harness for whole draws, not a Python one.
"""
import ctypes as ct
import re

import numpy as np

SLOTS = 18   # outputs per invocation: pixel c0..c3, depth, kill (slot 17); vertex pos, i0..i15, kill
MAX_N = 64   # invocations per run: 16 input float4 each in one 4096-float4 constant buffer
FAKE = """struct XbFakeSmp { uint d; };
struct XbFakeTex {
    uint d;
    float4 Sample(XbFakeSmp s, float2 u) { return float4(0.25, 0.5, 0.75, 1.0); }
    float4 Sample(XbFakeSmp s, float3 u) { return float4(0.25, 0.5, 0.75, 1.0); }
    float4 SampleBias(XbFakeSmp s, float2 u, float l) { return float4(0.25, 0.5, 0.75, 1.0); }
    float4 SampleBias(XbFakeSmp s, float3 u, float l) { return float4(0.25, 0.5, 0.75, 1.0); }
    float4 SampleLevel(XbFakeSmp s, float2 u, float l) { return float4(0.25, 0.5, 0.75, 1.0); }
    float4 SampleLevel(XbFakeSmp s, float3 u, float l) { return float4(0.25, 0.5, 0.75, 1.0); }
    float4 Load(int3 at) { return float4(0.25, 0.5, 0.75, 1.0); }
    void GetDimensions(out uint w, out uint h) { w = 1; h = 1; }
    void GetDimensions(out uint w, out uint h, out uint d) { w = 1; h = 1; d = 1; }
};
static uint xb_killed = 0u;
"""

# Use an explicit 2x2 pixel-quad gradient in compute, where implicit derivatives do not exist.
SAMPLED = """Texture2D<float4> xb_resource : register(t0);
SamplerState xb_sampler : register(s0);
struct XbFakeSmp { uint d; };
struct XbFakeTex {
    uint d;
    float4 Sample(XbFakeSmp s, float2 uv) {
        return xb_resource.SampleGrad(xb_sampler, uv, float2(0.5, 0), float2(0, 0.5));
    }
    float4 SampleBias(XbFakeSmp s, float2 uv, float bias) {
        float d = 0.5 * exp2(bias);
        return xb_resource.SampleGrad(xb_sampler, uv, float2(d, 0), float2(0, d));
    }
    float4 SampleLevel(XbFakeSmp s, float2 uv, float lod) {
        return xb_resource.SampleLevel(xb_sampler, uv, lod);
    }
};
static uint xb_killed = 0u;
"""


class TextureDesc(ct.Structure):
    _fields_ = [(n, ct.c_uint) for n in ("width", "height", "mips", "array", "fmt", "samples", "quality",
                                         "usage", "bind", "cpu", "misc")]


class SamplerDesc(ct.Structure):
    _fields_ = [(n, ct.c_uint) for n in ("filter", "u", "v", "w")] + [
        ("bias", ct.c_float), ("anisotropy", ct.c_uint), ("compare", ct.c_uint),
        ("border", ct.c_float * 4), ("min_lod", ct.c_float), ("max_lod", ct.c_float)]


class BufferDesc(ct.Structure):
    _fields_ = [(n, ct.c_uint) for n in ("width", "usage", "bind", "cpu", "misc", "stride")]


class InitData(ct.Structure):
    _fields_ = [("mem", ct.c_void_p), ("pitch", ct.c_uint), ("slice", ct.c_uint)]


class UavDesc(ct.Structure):
    _fields_ = [(n, ct.c_uint) for n in ("fmt", "dim", "first", "count", "flags")]


class Mapped(ct.Structure):
    _fields_ = [("data", ct.c_void_p), ("row", ct.c_uint), ("depth", ct.c_uint)]


def com(obj, index, *args, res=ct.c_long):
    """Calls method `index` of a COM object's vtable with ctypes-typed args."""
    vt = ct.cast(obj, ct.POINTER(ct.POINTER(ct.c_void_p))).contents
    return ct.WINFUNCTYPE(res, ct.c_void_p, *[type(a) if isinstance(a, ct._SimpleCData) else ct.c_void_p for a in args])(vt[index])(
        obj, *args)


def release(*objs):
    for o in objs:
        if o and o.value:
            com(o, 2, res=ct.c_ulong)


def harness(sh, text, sampled=False):
    """The compute shader around one converted text (sh: the Shader after hlsl())."""
    t = re.sub(r"\b(?:Texture1D|Texture2D|Texture3D|TextureCube) (tex\d+) : register\(t\d+\);", r"static XbFakeTex \1;", text)
    t = re.sub(r"\bSamplerState (smp\d+) : register\(s\d+\);", r"static XbFakeSmp \1;", t)
    t = re.sub(r"\b(?:Texture1D|Texture2D|Texture3D|TextureCube)\b", "XbFakeTex", t)
    t = re.sub(r"\bmain\(", "xb_main(", t.replace("discard;", "xb_killed = 1u;"))
    body = ["    uint t = id.x, o = t * %du; xb_killed = 0u;" % SLOTS]
    if sh.kind == "ps":
        body.append("    PSIn p = (PSIn)0;")
        body += ["    p.i%d = xb_in[t * 16u + %du];" % (i, i) for i in range(sh.n_interp_in)]
        mrt = [i for i in (1, 2, 3) if i in sh.outs]
        if "depth" in sh.outs or mrt:
            body.append("    PSOut r = xb_main(p); xb_out[o] = r.c;")
            body += ["    xb_out[o + %du] = r.c%d;" % (i, i) for i in range(1, max(mrt, default=0) + 1)]
            if "depth" in sh.outs:
                body.append("    xb_out[o + 4u] = float4(r.d, 0, 0, 0);")
        else:
            body.append("    xb_out[o] = xb_main(p);")
    else:
        body.append("    VSIn v;")
        body += ["    v.a%d = xb_in[t * 16u + %du];" % (k, k) for k in range(len(sh.vfetch))]
        body.append("    VSOut r = xb_main(v%s); xb_out[o] = r.pos;" % (", t" if sh.uses_mx else ""))
        body += ["    xb_out[o + %du] = r.i%d;" % (1 + i, i) for i in sorted(i for i in sh.outs if i != "pos")]
    body.append("    xb_out[o + %du] = float4((float)xb_killed, 0, 0, 0);" % (SLOTS - 1))
    return ((SAMPLED if sampled else FAKE) + t + "\ncbuffer XbIn : register(b4) { float4 xb_in[%d]; };\nRWStructuredBuffer<float4> xb_out : register(u0);\n"
            "[numthreads(1, 1, 1)]\nvoid main(uint3 id : SV_DispatchThreadID)\n{\n%s\n}\n" % (MAX_N * 16, "\n".join(body)))


class Warp:
    """One WARP device for many runs."""

    def __init__(self):
        self.dev, self.ctx, level = ct.c_void_p(), ct.c_void_p(), ct.c_uint()
        hr = ct.WinDLL("d3d11.dll").D3D11CreateDevice(None, 5, None, 0, None, 0, 7, ct.byref(self.dev), ct.byref(level), ct.byref(self.ctx))
        if hr & 0xFFFFFFFF:
            raise OSError("D3D11CreateDevice(WARP) failed: %08x" % (hr & 0xFFFFFFFF))
        self.d3dc = ct.WinDLL("d3dcompiler_47.dll")

    def blob(self, b):
        ptr, size = com(b, 3, res=ct.c_void_p), com(b, 4, res=ct.c_size_t)
        data = ct.string_at(ptr, size)
        release(b)
        return data

    def compile(self, src):
        """(bytecode, None) or (None, the compiler's message)."""
        code, err, s = ct.c_void_p(), ct.c_void_p(), src.encode()
        hr = self.d3dc.D3DCompile(s, len(s), b"oracle", None, None, b"main", b"cs_5_0", 0, 0, ct.byref(code), ct.byref(err))
        msg = self.blob(err).decode("latin1", "replace") if err.value else ""
        if hr & 0xFFFFFFFF or not code.value:
            release(code)
            return None, msg
        return self.blob(code), None

    def buffer(self, data=None, size=0, usage=0, bind=4, cpu=0, misc=0, stride=0):
        b, raw = ct.c_void_p(), None
        desc = BufferDesc(size or len(data), usage, bind, cpu, misc, stride)
        if data is not None:
            raw = ct.create_string_buffer(bytes(data), len(data))
        init = InitData(ct.cast(raw, ct.c_void_p), 0, 0) if raw is not None else None
        hr = com(self.dev, 3, ct.byref(desc), ct.byref(init) if init else ct.c_void_p(), ct.byref(b))
        if hr & 0xFFFFFFFF:
            raise OSError("CreateBuffer failed: %08x" % (hr & 0xFFFFFFFF))
        return b

    def texture(self, levels, fmt=28):
        """Build a point/clamp sampler and a 2D resource from RGBA8 or RGBA32F mip levels."""
        tex, view, sampler = ct.c_void_p(), ct.c_void_p(), ct.c_void_p()
        h, w = levels[0].shape[:2]
        desc = TextureDesc(w, h, len(levels), 1, fmt, 1, 0, 1, 8, 0, 0)
        rgba = [np.ascontiguousarray(level, dtype=np.float32 if fmt == 2 else np.uint8) for level in levels]
        init = (InitData * len(rgba))(*(InitData(a.ctypes.data, a.strides[0], 0) for a in rgba))
        sd = SamplerDesc(0, 3, 3, 3, 0, 1, 1, (ct.c_float * 4)(), 0.0, 32.0)
        try:
            for method, args in ((5, (ct.byref(desc), init, ct.byref(tex))),
                                 (7, (tex, ct.c_void_p(), ct.byref(view))),
                                 (23, (ct.byref(sd), ct.byref(sampler)))):
                hr = com(self.dev, method, *args)
                if hr < 0:
                    raise OSError("D3D11 texture setup method %d failed: %08x" % (method, hr & 0xFFFFFFFF))
        except BaseException:
            release(view, sampler)
            raise
        finally:
            release(tex)
        return view, sampler

    def run(self, code, consts, kit, inputs, texture=None, mx_bytes=0):
        """Dispatches len(inputs) invocations: consts 256x4 float32 (bound as b0 and b1), kit bytes (b2), inputs Nx16x4 float32.
        Returns an N x SLOTS x 4 float32 array; with mx_bytes, (that array, the memory-export log): a zeroed raw buffer of mx_bytes
        bound at u4 as xb_mx (shader_extra.MX_FN: a record count, then (address, dword) pairs from byte 8)."""
        n = len(inputs)
        assert 0 < n <= MAX_N and len(kit) % 16 == 0
        feed = np.zeros((MAX_N * 16, 4), np.float32)
        feed[:n * 16] = np.asarray(inputs, np.float32).reshape(-1, 4)
        cs, uav, mx_uav, objs = ct.c_void_p(), ct.c_void_p(), ct.c_void_p(), []
        try:
            hr = com(self.dev, 18, ct.c_char_p(code), ct.c_size_t(len(code)), ct.c_void_p(), ct.byref(cs))
            if hr & 0xFFFFFFFF:
                raise OSError("CreateComputeShader failed: %08x" % (hr & 0xFFFFFFFF))
            cbuf = self.buffer(np.asarray(consts, np.float32).astype("<f4").tobytes())
            kbuf, ibuf = self.buffer(kit), self.buffer(feed.astype("<f4").tobytes())
            size = n * SLOTS * 16
            out = self.buffer(size=size, bind=0x80, misc=0x40, stride=16)
            stage = self.buffer(size=size, usage=3, bind=0, cpu=0x20000, misc=0x40, stride=16)
            objs = [cbuf, kbuf, ibuf, out, stage]
            desc = UavDesc(0, 1, 0, n * SLOTS, 0)
            if com(self.dev, 8, out, ct.byref(desc), ct.byref(uav)) & 0xFFFFFFFF:
                raise OSError("CreateUnorderedAccessView failed")
            uavs = (ct.c_void_p * 5)(uav.value, None, None, None, None)
            if mx_bytes:
                mx = self.buffer(bytes(mx_bytes), bind=0x80, misc=0x20)
                mx_stage = self.buffer(size=mx_bytes, usage=3, bind=0, cpu=0x20000)
                objs += [mx, mx_stage]
                if com(self.dev, 8, mx, ct.byref(UavDesc(39, 1, 0, mx_bytes // 4, 1)), ct.byref(mx_uav)) & 0xFFFFFFFF:
                    raise OSError("CreateUnorderedAccessView (export log) failed")
                uavs[4] = mx_uav.value
            cbs = (ct.c_void_p * 5)(cbuf.value, cbuf.value, kbuf.value, None, ibuf.value)
            com(self.ctx, 69, cs, ct.c_void_p(), ct.c_uint(0), res=None)
            com(self.ctx, 71, ct.c_uint(0), ct.c_uint(5), cbs, res=None)
            com(self.ctx, 68, ct.c_uint(0), ct.c_uint(5), uavs, ct.c_void_p(), res=None)
            if texture:
                view, sampler = texture
                com(self.ctx, 67, ct.c_uint(0), ct.c_uint(1), ct.byref(view), res=None)
                com(self.ctx, 70, ct.c_uint(0), ct.c_uint(1), ct.byref(sampler), res=None)
            com(self.ctx, 41, ct.c_uint(n), ct.c_uint(1), ct.c_uint(1), res=None)
            com(self.ctx, 47, stage, out, res=None)
            mapped = Mapped()
            if com(self.ctx, 14, stage, ct.c_uint(0), ct.c_uint(1), ct.c_uint(0), ct.byref(mapped)) & 0xFFFFFFFF:
                raise OSError("Map failed")
            got = np.frombuffer(ct.string_at(mapped.data, size), "<f4").astype(np.float32).reshape(n, SLOTS, 4)
            com(self.ctx, 15, stage, ct.c_uint(0), res=None)
            com(self.ctx, 68, ct.c_uint(0), ct.c_uint(5), (ct.c_void_p * 5)(), ct.c_void_p(), res=None)
            if not mx_bytes:
                return got
            com(self.ctx, 47, mx_stage, mx, res=None)
            if com(self.ctx, 14, mx_stage, ct.c_uint(0), ct.c_uint(1), ct.c_uint(0), ct.byref(mapped)) & 0xFFFFFFFF:
                raise OSError("Map (export log) failed")
            log = np.frombuffer(ct.string_at(mapped.data, mx_bytes), "<u4").copy()
            com(self.ctx, 15, mx_stage, ct.c_uint(0), res=None)
            return got, log
        finally:
            if texture:
                com(self.ctx, 67, ct.c_uint(0), ct.c_uint(1), ct.byref(ct.c_void_p()), res=None)
                com(self.ctx, 70, ct.c_uint(0), ct.c_uint(1), ct.byref(ct.c_void_p()), res=None)
            release(uav, mx_uav, cs, *objs)
