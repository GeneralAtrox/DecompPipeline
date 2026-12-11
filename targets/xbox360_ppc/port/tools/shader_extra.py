"""shader_extra.py: the shader converter's later features, kept out of shader_convert.py for its size cap: loops on the loop constants the
compiler baked into the container, memory export from vertex shaders with the texture fetches those shaders make, the hash of the microcode that
names a shader in shaders.json and in the shader table, and the shaders.json report with the --verify corpus check built on it.

Memory export (Xenia ucode.h and xenos.h xe_gpu_memexport_stream_t, BSD-3-Clause, facts only; see data/NOTICE-xenia.txt): a shader writes the
stream constant plus an index to eA (export 32) and data to eM0..eM4 (33..37); at the end of the export block each eM written goes to memory at
the stream's base + (index + k) * element size, packed in the stream's format and byte order. The shader records the address and value of each written word in a UAV.
The runtime reads back those records in draw order and applies them to guest physical memory.

Nearest existing: targets/xbox360_ppc/port/tools/shader_convert.py - the converter, which calls these; it sits at its 800-line size cap.
"""
import json
import struct

from shader_decode import MADE, Unsupported, alu_fields, fetch_fields

DIMS = ("1d", "2d", "3d")
TEX_DECL = {"1d": "Texture1D", "2d": "Texture2D", "3d": "Texture3D"}
SIZE = {"1d": "xb_tsz1(tex%d)", "2d": "xb_tsz(tex%d)", "3d": "xb_tsz3(tex%d)"}
SIZE_FN = {"xb_tsz1(": "float xb_tsz1(Texture1D t) { uint w; t.GetDimensions(w); return (float)w; }",
           "xb_tsz3(": "float3 xb_tsz3(Texture3D t) { uint w, h, d; t.GetDimensions(w, h, d); return float3(w, h, d); }"}
MX_FLUSH = "    xb_mx_flush(xb_eA, xb_eM0, xb_eM1, xb_eM2, xb_eM3, xb_eM4, xb_mxw); xb_mxw = 0u;"
# Formats written (ColorFormat): 6 8_8_8_8, 7 2_10_10_10, 25 16_16, 26 16_16_16_16, 31 16_16_FLOAT, 32 16_16_16_16_FLOAT, 36 32_FLOAT,
# 37 32_32_FLOAT, 38 32_32_32_32_FLOAT; any other writes nothing, as Xenia. Number format (s.z bits 16..18): 0 unsigned fraction, 1 signed
# fraction, 2 unsigned integer, 3 signed integer. Byte order (s.z bits 0..2): 1 8in16, 2 8in32, 3 16in32, 4 8in64, 5 8in128.
MX_FN = r"""RWByteAddressBuffer xb_mx : register(u4);
void xb_mx_record(uint at, uint v)
{
    uint bytes, i;
    xb_mx.GetDimensions(bytes);
    xb_mx.InterlockedAdd(0u, 1u, i);
    if (i < (bytes - 8u) / 8u) xb_mx.Store2(8u + 8u * i, uint2(at & 0x1FFFFFFCu, v));
}
uint xb_mx_sw(uint v, uint e)
{
    if (e == 1u) return ((v & 0x00FF00FFu) << 8) | ((v >> 8) & 0x00FF00FFu);
    if (e == 2u || e >= 4u) return (v << 24) | ((v & 0xFF00u) << 8) | ((v >> 8) & 0xFF00u) | (v >> 24);
    if (e == 3u) return (v << 16) | (v >> 16);
    return v;
}
uint xb_mx_c(float v, uint nf, uint b)
{
    uint m = (1u << b) - 1u;
    if (nf == 1u) return (uint)(int)round(clamp(v, -1.0, 1.0) * (float)(m >> 1)) & m;
    if (nf == 2u) return (uint)v & m;
    if (nf == 3u) return (uint)(int)v & m;
    return (uint)round(saturate(v) * (float)m) & m;
}
void xb_mx_w(uint at, uint4 d, uint n, uint e)
{
    [unroll] for (uint k = 0u; k < 4u; k++)
        if (k < n) {
            uint j = (e == 4u && n >= 2u) ? (k ^ 1u) : (e == 5u && n == 4u) ? (k ^ 3u) : k;
            xb_mx_record(at + 4u * j, xb_mx_sw(d[k], e));
        }
}
void xb_mx_put(float4 ea, float4 v, uint k)
{
    uint4 s = asuint(ea);
    uint e = s.z & 7u, f = (s.z >> 8) & 63u, nf = (s.z >> 16) & 7u, i = (s.y & 0x7FFFFFu) + k, at = (s.x & 0x3FFFFFFFu) << 2;
    if (((s.z >> 19) & 1u) != 0u && (f == 6u || f == 7u || f == 26u || f == 32u || f == 38u)) v = v.zyxw;
    if (f == 6u) xb_mx_w(at + 4u * i, uint4(xb_mx_c(v.x, nf, 8u) | (xb_mx_c(v.y, nf, 8u) << 8) | (xb_mx_c(v.z, nf, 8u) << 16) | (xb_mx_c(v.w, nf, 8u) << 24), 0, 0, 0), 1u, e);
    else if (f == 7u) xb_mx_w(at + 4u * i, uint4(xb_mx_c(v.x, nf, 10u) | (xb_mx_c(v.y, nf, 10u) << 10) | (xb_mx_c(v.z, nf, 10u) << 20) | (xb_mx_c(v.w, nf, 2u) << 30), 0, 0, 0), 1u, e);
    else if (f == 25u) xb_mx_w(at + 4u * i, uint4(xb_mx_c(v.x, nf, 16u) | (xb_mx_c(v.y, nf, 16u) << 16), 0, 0, 0), 1u, e);
    else if (f == 26u) xb_mx_w(at + 8u * i, uint4(xb_mx_c(v.x, nf, 16u) | (xb_mx_c(v.y, nf, 16u) << 16), xb_mx_c(v.z, nf, 16u) | (xb_mx_c(v.w, nf, 16u) << 16), 0, 0), 2u, e);
    else if (f == 31u) xb_mx_w(at + 4u * i, uint4(f32tof16(v.x) | (f32tof16(v.y) << 16), 0, 0, 0), 1u, e);
    else if (f == 32u) xb_mx_w(at + 8u * i, uint4(f32tof16(v.x) | (f32tof16(v.y) << 16), f32tof16(v.z) | (f32tof16(v.w) << 16), 0, 0), 2u, e);
    else if (f == 36u) xb_mx_w(at + 4u * i, asuint(v), 1u, e);
    else if (f == 37u) xb_mx_w(at + 8u * i, asuint(v), 2u, e);
    else if (f == 38u) xb_mx_w(at + 16u * i, asuint(v), 4u, e);
}
void xb_mx_flush(float4 ea, float4 m0, float4 m1, float4 m2, float4 m3, float4 m4, uint w)
{
    if ((w & 1u) != 0u) xb_mx_put(ea, m0, 0u);
    if ((w & 2u) != 0u) xb_mx_put(ea, m1, 1u);
    if ((w & 4u) != 0u) xb_mx_put(ea, m2, 2u);
    if ((w & 8u) != 0u) xb_mx_put(ea, m3, 3u);
    if ((w & 16u) != 0u) xb_mx_put(ea, m4, 4u);
}"""


def literal_registers(c, values):
    """Later containers can upload several disjoint ranges from the prefix, including low constants."""
    data = c["container"]
    fallback = dict(enumerate(values, 256 - len(values)))
    if not values or data[:3] != b"\x10\x2a\x11":
        return fallback
    at = struct.unpack_from(">I", data, 20)[0]
    if not at or at + 24 > len(data):
        return fallback
    size = struct.unpack_from(">I", data, at + 16)[0]
    if size < 20 or size % 8 != 4 or at + size + 4 > len(data):
        return fallback
    found, pos = {}, 0
    for offset in range(at + 20, at + size + 1, 8):
        reg, words = struct.unpack_from(">HH", data, offset)
        reg -= 256 if c["kind"] == "ps" else 0
        count = words // 4
        if words % 4 or reg < 0 or reg + count > 256 or pos + count > len(values):
            return fallback
        found.update(enumerate(values[pos:pos + count], reg))
        pos += count
    return found if pos == len(values) else fallback


def float4(v):
    return "float4(%s)" % ", ".join(repr(float(x)) for x in v)


def alu_helpers(text):
    out = []
    dot, mad = "xb_dot(" in text, "xb_mad(" in text
    if dot or mad:
        # Xenos keeps the tiny products the host flushes. Lanes where either source is 0 are 0 first (the zero rule), then the sum
        # runs with the products and the addend scaled by 2^24 and is scaled back: power-of-two scaling rounds exactly as the
        # unscaled sum, and products that would be subnormal stay alive until the sum. Only a sum that overflows when scaled (or
        # an infinite or NaN source) takes the unscaled sum, which is then the same value the console gives.
        out.append("""
static const float xb_scale = 16777216.0;
static const float xb_unscale = 5.960464477539063e-8;""")
    if dot:
        out.append("""
float xb_dot(float4 a, float4 b, float c) {
    float result = dot(a, b) + c;
    [branch] if (!(abs(result) >= 6.310887241768095e-30)) {
        float4 sa = b == 0 ? 0.0 : a, sb = a == 0 ? 0.0 : b;
        precise float wide = dot(sa, sb * xb_scale) + c * xb_scale;
        result = abs(wide) <= 3.402823466e+38 ? wide * xb_unscale : dot(sa, sb) + c;
    }
    return result;
}""")
    if mad:
        out.append("""
float4 xb_mad(float4 a, float4 b, float4 c) {
    float4 sa = b == 0 ? 0.0 : a, sb = a == 0 ? 0.0 : b;
    precise float4 wide = sa * (sb * xb_scale) + c * xb_scale;
    precise float4 p = sa * sb;
    return abs(wide) <= 3.402823466e+38 ? wide * xb_unscale : p + c;
}""")
    if "xb_cos(" in text:
        # Near pi/2, the host sincos loses relative accuracy in the small cosine.
        # Reduce using the two parts of pi/2 before evaluating sin(d) around zero.
        out.append("""
float xb_cos(float a) {
    precise float d = (1.5707963705062866 - abs(a)) - 4.371139000186242e-8;
    return abs(d) < 0.015625 ? d * (1.0 - d * d / 6.0) : cos(a);
}""")
    return out


def relative_const(literals):
    cases = " ".join("case %d: return %s;" % (k, float4(v)) for k, v in literals.items())
    overlay = "switch (n) { %s } " % cases if cases else ""
    return "float4 xb_crel(int n) { %sreturn (n >= 0 && n < 256) ? c[n] : float4(0, 0, 0, 0); }" % overlay


def vertex_entry(memexport, patch):
    if memexport:
        return ["cbuffer ExportDraw : register(b3) { uint xb_first_vertex; uint xb_indexed; };",
                "Buffer<uint> xb_export_indices : register(t18);",
                "VSOut main(VSIn v, uint xb_vid : SV_VertexID)"]
    if patch:
        return ["#ifdef XB_PATCH_DOMAIN", "VSOut xb_evaluate(VSIn v, float3 xb_domain_r0, float3 xb_domain_r1)",
                "#else", "VSOut main(VSIn v)", "#endif"]
    return ["VSOut main(VSIn v)"]


def vertex_register0(memexport, patch):
    if memexport:
        return ["    r0.x = float((xb_indexed ? xb_export_indices[xb_vid] : xb_first_vertex + xb_vid) & 0xFFFFFFu);"]
    if patch:
        return ["#ifdef XB_PATCH_DOMAIN", "    r0.xyz = xb_domain_r0;", "#endif"]
    return []


TRIANGLE_REGISTER1 = ["#ifdef XB_PATCH_DOMAIN", "    r1.xyz = xb_domain_r1;", "#endif"]


def patch_domain(sh):
    """Recognize the fetch prologues that index quad patches or triangle control points."""
    if sh.uses_mx or not sh.vfetch or sh.c["addr"] < MADE or sh.c["container"][:3] != b"\x10\x2a\x11":
        return None
    domain = None
    written = [0, 0]
    for kind, words, _ in sh.steps:
        if kind == "alu":
            a = alu_fields(words)
            if not a["export"]:
                for unit in ("v", "s"):
                    if a[unit + "dest"] < 2:
                        written[a[unit + "dest"]] |= a[unit + "mask"]
        if kind == "fetch":
            f = fetch_fields(words)
            if f["op"] == 0:
                src, lane = f["src"], f["src_swz"]
                if f["src_am"] or src > 1 or lane > (2 if src else 0) or written[src] & (1 << lane):
                    return None
                uses = "tri" if src else "quad"
                if domain and domain != uses:
                    return None
                domain = uses
            if f["op"] in (0, 1) and f["dst"] < 2:
                for lane in range(4):
                    if (f["dst_swz"] >> (3 * lane)) & 7 != 7:
                        written[f["dst"]] |= 1 << lane
    return domain


def domain_entry(sh, domain):
    if not domain:
        return []
    quad = domain == "quad"
    axes = "float2" if quad else "float3"
    factors = "float edge[4] : SV_TessFactor; float inside[2] : SV_InsideTessFactor;" if quad else (
        "float edge[3] : SV_TessFactor; float inside : SV_InsideTessFactor;")
    evaluate = ("xb_evaluate(v, float3(float((xb_patch_first + row) & 0xFFFFFFu), uv), 0)" if quad else
                "xb_evaluate(v, uv.zyx, xb_patch_rows[row * xb_patch_stride + 1u].xyz)")
    return [
        "#ifdef XB_PATCH_DOMAIN",
        "struct PatchPoint { uint row : PATCH_ROW; };",
        "struct PatchFactors { " + factors + " };",
        "cbuffer PatchDraw : register(b3) { uint xb_patch_stride; uint xb_patch_first; };",
        "Buffer<float4> xb_patch_rows : register(t17);",
        '[domain("%s")]' % domain,
        "VSOut main(PatchFactors factors, %s uv : SV_DomainLocation, const OutputPatch<PatchPoint, 1> patch)" % axes,
        "{",
        "    VSIn v;",
        "    uint row = patch[0].row;",
        *("    v.a%d = xb_patch_rows[row * xb_patch_stride + %du];" % (k, k + (1 if quad else 2)) for k in range(len(sh.vfetch))),
        "    return " + evaluate + ";",
        "}",
        "#endif",
    ]


def ucode_hash(c):
    """FNV-1a (32-bit) over the container's microcode as it is stored (big-endian dwords): the same for the same program wherever it was found."""
    h = 2166136261
    for b in c["ucode"]:
        h = ((h ^ b) * 16777619) & 0xFFFFFFFF
    return h


def loop_constants(container):
    """{loop id: value} the compiler baked into a later XDK's container (magic 102a11xx). The block at header word 5 has 8 words, then records of a
    word T RRR NNNN and NNNN values, (the block's word 4 - 0x14) bytes in all; RRR is 0x320 plus 4 bytes a loop constant. Too Human's two loop
    shaders: f33fd2a7 (loops 30 and 31 at 0x398, both 5: its 5 x 5 KernelFilter) and ff8ef8dd (loop 31 at 0x39c, 6). A loop constant is a count
    (bits 0..7), the loop index's start (8..15) and step (16..23)."""
    if container[:3] != b"\x10\x2a\x11" or len(container) < 24:
        return {}
    at = struct.unpack(">I", container[20:24])[0]
    if not at or at + 0x20 > len(container):
        return {}
    o = at + 0x20
    end = o + struct.unpack(">I", container[at + 16:at + 20])[0] - 0x14
    if end > len(container):
        return {}
    out = {}
    while o + 4 <= end:
        h = struct.unpack(">I", container[o:o + 4])[0]
        n, reg = h & 0xFFFF, (h >> 16) & 0xFFF
        if o + 4 + 4 * n > end or reg < 0x320 or reg % 4:
            return {}
        for k in range(n):
            out[(reg - 0x320) // 4 + k] = struct.unpack(">I", container[o + 4 + 4 * k:o + 8 + 4 * k])[0]
        o += 4 + 4 * n
    return out


def loop_lines(sh, d, stack, written):
    """The HLSL for a LOOP_START (a for loop of the loop constant's count) or LOOP_END (a predicated break, then the loop's end). Refused: a loop the
    container has no constant for, one whose index starts or steps (the converter reads aL-relative registers as aL = 0), ends that do not pair."""
    if d["op"] == 7:
        value = sh.loops.get(d["loop_id"])
        if value is None:
            raise Unsupported("loop constant %d not in the container" % d["loop_id"])
        if (value >> 8) & 0xFFFF:
            raise Unsupported("loop with a start or step (aL)")
        if d["repeat"] or d["target"] <= d["idx"]:
            raise Unsupported("loop start form")
        stack.append((d["loop_id"], d["idx"], d["target"], value & 0xFF, set(written)))
        n = len(stack)
        return ["    [loop] for (int xb_l%d = 0; xb_l%d < %d; xb_l%d++) {" % (n, n, value & 0xFF, n)]
    if not stack:
        raise Unsupported("loop end with no start")
    lid, start, after, count, snap = stack.pop()
    if lid != d["loop_id"] or d["target"] != start + 1 or after != d["idx"] + 1:
        raise Unsupported("loop end that does not close its loop start")
    if not count:   # never runs: its writes may not have happened
        written.intersection_update(snap)
    out = []
    if d["pred_break"]:
        sh.uses_p0 = True
        out.append("    if (%sp0) break;" % ("" if d["cond"] else "!"))
    return out + ["    }"]


def vs_fetch(sh, f, comp):
    """A later XDK's texture fetch in a vertex shader, sampled at level 0 from tex<n> of the fetch's dimension (coordinates in texels when the fetch is
    unnormalised, with its texel offset): (expression, coordinate components read). shader_convert refuses it unless the shader exports memory."""
    if f["dim"] == 3:
        raise Unsupported("vertex cube fetch")
    dim = DIMS[f["dim"]]
    if sh.tex_kind.setdefault(f["const"], dim) != dim:
        raise Unsupported("one fetch constant sampled with two dimensions")
    sh.vs_fetch = True
    n = f["dim"] + 1
    cs = [(f["src_swz"] >> (2 * i)) & 3 for i in range(n)]
    v = "r%d.%s" % (f["src"], "".join(comp[c] for c in cs))
    off = [o * 0.5 for o in f["off"][:n]]
    o = ("float%s(%s)" % ("" if n == 1 else n, ", ".join(repr(x) for x in off))) if any(off) else ""
    size = SIZE[dim] % f["const"]
    if f["denorm"]:
        coord = "(%s%s) / %s" % (v, " + " + o if o else "", size)
    else:
        coord = "(%s + %s / %s)" % (v, o, size) if o else v
    return "tex%d.SampleLevel(smp%d, %s, 0.0)" % (f["const"], f["const"], coord), cs


def dst_parts(f, written, comp):
    """A fetch's destination writes from t, by its destination swizzle (7 keeps a lane), noted in `written`."""
    parts = []
    for i in range(4):
        sw = (f["dst_swz"] >> (3 * i)) & 7
        if sw == 7:
            continue
        val = {0: "t.x", 1: "t.y", 2: "t.z", 3: "t.w", 4: "0.0", 5: "1.0"}.get(sw)
        if val is None:
            raise Unsupported("texture fetch destination swizzle %d" % sw)
        parts.append("r%d.%s = %s;" % (f["dst"], comp[i], val))
        written.add((f["dst"], i))
    return " ".join(parts)


def vs_decls(sh, text):
    """A vertex shader's declarations for its later-XDK texture fetches and memory export."""
    out = []
    if sh.vs_fetch:
        for s in sh.samplers:
            out += ["%s tex%d : register(t%d);" % (TEX_DECL[sh.tex_kind[s]], s, s), "SamplerState smp%d : register(s%d);" % (s, s)]
    out += [fn for key, fn in SIZE_FN.items() if key in text]
    if sh.uses_mx:
        out.append(MX_FN)
    return out


def vertex_misc_fields(mask):
    """Vertex export 63 carries point size in X and a primitive cull flag in Z."""
    fields = []
    if mask & 1:
        fields.append("    float point_size : XB_POINT_SIZE;")
    if mask & 4:
        fields.append("    float cull : SV_CullDistance;")
    return fields


def gs_rect(shader):
    """The geometry shader that turns the three vertices of a rectangle list into a quad: the fourth corner is
    the two ends of the longest edge minus the third corner, in every output the vertex shader writes (the platform derives it after the vertex shader)."""
    outs = sorted(i for i in shader.outs if i != "pos")
    st = (["struct VSOut {", "    float4 pos : SV_Position;"] + ["    float4 i%d : TEXCOORD%d;" % (i, i) for i in outs]
          + vertex_misc_fields(shader.vertex_misc) + ["};"])
    fields = ["pos"] + ["i%d" % i for i in outs]
    # The game gives the corners in either order: top left, top right, bottom left (82093a98) or top left, top right, bottom right (8209e9c0). The right angle is opposite the longest edge
    body = ["[maxvertexcount(4)] void main(triangle VSOut v[3], inout TriangleStream<VSOut> s)", "{", "    VSOut d;",
            "    float2 p0 = v[0].pos.xy / v[0].pos.w, p1 = v[1].pos.xy / v[1].pos.w, p2 = v[2].pos.xy / v[2].pos.w;",
            "    float l01 = dot(p0 - p1, p0 - p1), l12 = dot(p1 - p2, p1 - p2), l20 = dot(p2 - p0, p2 - p0);",
            "    int j = 0, a = 1, b = 2;",
            "    if (l20 >= l01 && l20 >= l12) { j = 1; a = 0; b = 2; }",
            "    else if (l01 >= l12) { j = 2; a = 0; b = 1; }"]
    body += ["    d.%s = v[a].%s + v[b].%s - v[j].%s;" % (f, f, f, f) for f in fields]
    if shader.vertex_misc & 4:
        body += ["    if (v[0].cull < 0 && v[1].cull < 0 && v[2].cull < 0) return;", "    d.cull = 0;"]
    if shader.vertex_misc & 1:
        body.append("    d.point_size = v[j].point_size;")
    body += ["    s.Append(v[j]); s.Append(v[a]); s.Append(v[b]); s.Append(d);", "}"]
    return "\n".join(st + body) + "\n"


SAMPLE_TEXTURE_16 = """// The host's decoded 2D textures have one level. Sample the extra texture with its own draw-time address and filter settings.
float xb_address16(float uv, uint mode) {
    if (mode == 1u) return frac(uv);
    if (mode == 2u) return 1.0 - abs(frac(uv * 0.5) * 2.0 - 1.0);
    if (mode == 5u) return saturate(abs(uv));
    return clamp(uv, -1.0, 2.0);
}
int xb_texel16(int i, int size, uint mode) {
    if (mode == 1u) return (i + size) % size;
    if (mode == 4u) return i;
    return clamp(i, 0, size - 1);
}
float4 xb_load16(int2 at, int2 size) {
    at = int2(xb_texel16(at.x, size.x, xb_sampler16.x), xb_texel16(at.y, size.y, xb_sampler16.y));
    if (any(at < 0) || any(at >= size)) return (float)xb_sampler16.w;
    return tex16.Load(int3(at, 0));
}
float4 xb_sample16(float2 uv) {
    uint w, h;
    tex16.GetDimensions(w, h);
    if (w == 0u || h == 0u) return 0.0;
    int2 size = int2(w, h);
    float2 at = float2(xb_address16(uv.x, xb_sampler16.x), xb_address16(uv.y, xb_sampler16.y)) * size;
    if (xb_sampler16.z == 0u) return xb_load16(int2(floor(at)), size);
    at -= 0.5;
    int2 i = int2(floor(at));
    float2 f = frac(at);
    return lerp(lerp(xb_load16(i, size), xb_load16(i + int2(1, 0), size), f.x),
                lerp(xb_load16(i + int2(0, 1), size), xb_load16(i + int2(1, 1), size), f.x), f.y);
}"""


def report(found, bc, gs_rect, path):
    """shaders.json: one row a container (address, kind, ucode_hash, the converter's refusal or null, whether its texts compiled, memory export,
    colour and other outputs, loops), for xb_frame_audit.py and the --verify check."""
    rows = []
    for c, sh, text, why in found:
        row = {"addr": "%08x" % c["addr"], "kind": c["kind"], "ucode_hash": "%08x" % ucode_hash(c), "why": why, "bytecode": None,
               "memexport": bool(sh and sh.uses_mx), "outputs": sorted(str(i) for i in sh.outs) if sh else [], "loops": len(sh.loops) if sh else 0}
        if text is not None and bc is not None:
            wants = [(text, "ps_5_0" if c["kind"] == "ps" else "vs_5_0")] + ([(gs_rect(sh), "gs_5_0")] if c["kind"] == "vs" else [])
            row["bytecode"] = all(w in bc.code for w in wants)
        rows.append(row)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(rows, f, indent=0)
    return rows


def verify(c_table, image, base, blobs, cache, path):
    """--verify: every container of the image and the blob folders converted and compiled (c_table with a bytecode cache), shaders.json written to
    `path`, the counts printed. True when nothing was refused and every text compiled."""
    c_table(image, base, blobs, code=cache, report=path)
    rows = json.loads(open(path, encoding="utf-8").read())
    why, failed = {}, [r["addr"] for r in rows if r["bytecode"] is False]
    for r in rows:
        if r["why"]:
            why.setdefault(r["why"], []).append(r["addr"])
    mrt = sum(1 for r in rows if r["kind"] == "ps" and set(r["outputs"]) & {"1", "2", "3"})
    print("%d shaders: %d converted, %d refused, %d texts failed to compile; %d export memory, %d write render targets 1..3, %d loop" % (
        len(rows), len(rows) - sum(map(len, why.values())), sum(map(len, why.values())), len(failed),
        sum(r["memexport"] for r in rows), mrt, sum(1 for r in rows if r["loops"])))
    for w, addrs in sorted(why.items()):
        print("  refused (%s): %d, %s" % (w, len(addrs), " ".join(addrs[:8])))
    if failed:
        print("  compile failed: %s" % " ".join(failed[:16]))
    return not why and not failed
