/* NV2A vertex shaders consume declared attributes from the title's streams.
 * The interpreter runs paired MAC and ILU operations. The XDK's viewport
 * instructions use c[-38] and c[-37]; for programs using those reserved
 * constants, the host applies the viewport after interpreting the program. */
#include <windows.h>
#include <math.h>
#include <stdlib.h>
#include <string.h>
#include "xbp_d3d.h"
#include "base.h"
#include "xbp_d3d_vsh_index.h"

#define HANDLE0 XBP_VSH_HANDLE0
#define F(w, bit, n) ((ins[w] >> (bit)) & ((1u << (n)) - 1u))

XbpVsh *g_xbp_vsh[VSH_MAX]; /* xbp_d3d.h: the GPU pack writes them, the replay restores them */
u32 g_xbp_nvsh;
f32x g_xbp_vc[192][4];
static XbpHv *s_out;
static u32 s_out_cap;

static XbpVsh *find(u32 h)
{
    u32 i = (h - HANDLE0) / 2u;
    return (h & 1u) && h >= HANDLE0 && i < g_xbp_nvsh ? g_xbp_vsh[i] : NULL;
}

int xbp_vsh_known(u32 h) { return find(h) != NULL; }

u32 xbp_vsh_type_bytes(u32 t)
{
    u32 fmt = t & 0xFu, n = t >> 4;
    if (t == 0x72u) return 12u;
    return fmt == 2u ? 4u * n : fmt == 0u || fmt == 6u ? 4u : fmt == 5u || fmt == 1u ? 2u * n : fmt == 4u ? n : 0;
}

static void parse_decl(XbpVsh *s, u32 d)
{
    u32 stream = 0, off = 0;
    for (u32 k = 0; d && k < 256u; k++) {
        u32 t = rd32(d + 4u * k), kind = t >> 29;
        if (t == 0xFFFFFFFFu) break;
        if (kind == 1u) stream = t & 0xFu, off = 0;
        else if (kind == 2u && (t & 0x10000000u)) off += (t & 0x08000000u) ? (t >> 16) & 0xFFu : 4u * ((t >> 16) & 0xFu);
        else if (kind == 2u) {
            XbpVshIn *in = &s->in[t & 0xFu];
            in->used = 1, in->stream = stream, in->offset = off, in->type = (t >> 16) & 0xFFu;
            off += xbp_vsh_type_bytes(in->type);
        } else if (kind == 4u) k += 4u * ((t >> 25) & 0xFu);
        else if (kind == 5u) k += (t >> 24) & 0xFu;
    }
}

/* D3DDevice_CreateVertexShader(pDeclaration, pFunction, pHandle, Usage) */
static int h_create(XbCpu *c, u32 *r)
{
    XbpVsh *s = g_xbp_nvsh < VSH_MAX ? (XbpVsh *)calloc(1, sizeof *s) : NULL;
    u32 fn = D3A(1);
    *r = 0;
    if (!s) return wr32(D3A(2), 0), *r = 0x8007000Eu, 1;
    parse_decl(s, D3A(0));
    if (fn && (rd32(fn) & 0xFFFFu) == 0x2078u) {
        s->n = rd32(fn) >> 16;
        if (s->n > INSN_MAX) s->n = INSN_MAX;
        for (u32 i = 0; i < s->n; i++)
            for (u32 w = 0; w < 4u; w++) s->code[i][w] = rd32(fn + 4u + 16u * i + 4u * w);
        for (u32 i = 0; i < s->n; i++) {
            const u32 *ins = s->code[i];
            u32 cx = F(1, 13, 8), uses_c = F(2, 26, 2) == 3u || F(2, 11, 2) == 3u || F(3, 28, 2) == 3u;
            s->std |= uses_c && (cx == 58u || cx == 59u);
        }
    }
    g_xbp_vsh[g_xbp_nvsh] = s;
    wr32(D3A(2), HANDLE0 + 2u * g_xbp_nvsh++);
    return 1;
}

void xbp_vsh_fetch(u32 type, const u8 *p, f32x *o)
{
    u32 fmt = type & 0xFu, n = type >> 4;
    o[0] = o[1] = o[2] = 0, o[3] = 1;
    if (type == 0x72u) memcpy(o, p, 8), memcpy(&o[3], p + 8, 4);
    else if (fmt == 2u) memcpy(o, p, 4u * (n > 4u ? 4u : n));
    else if (fmt == 0u) o[0] = p[2] / 255.0f, o[1] = p[1] / 255.0f, o[2] = p[0] / 255.0f, o[3] = p[3] / 255.0f;
    else if (fmt == 5u || fmt == 1u)
        for (u32 k = 0; k < n && k < 4u; k++) {
            s16 v;
            memcpy(&v, p + 2u * k, 2);
            o[k] = fmt == 5u ? (f32x)v : (f32x)v / 32767.0f;
        }
    else if (fmt == 4u)
        for (u32 k = 0; k < n && k < 4u; k++) o[k] = p[k] / 255.0f;
    else if (fmt == 6u) {
        u32 v;
        memcpy(&v, p, 4);
        o[0] = (f32x)((s32)(v << 21) >> 21) / 1023.0f, o[1] = (f32x)((s32)(v << 10) >> 21) / 1023.0f;
        o[2] = (f32x)((s32)v >> 22) / 511.0f;
    }
}

/* XbpVshIn a (0), b (1) or c (2) of an instruction: a temporary, the vertex register or a constant, swizzled, negated */
static void src(const u32 *ins, u32 which, f32x r[16][4], f32x v[16][4], s32 a0, int viewport, f32x *o)
{
    static const f32x zero[4] = {0, 0, 0, 0};
    static const f32x one[4] = {1, 1, 1, 1};
    u32 neg, sw, reg, mux;
    const f32x *s;
    if (which == 0) neg = F(1, 8, 1), sw = F(1, 0, 8), reg = F(2, 28, 4), mux = F(2, 26, 2);
    else if (which == 1u) neg = F(2, 25, 1), sw = F(2, 17, 8), reg = F(2, 13, 4), mux = F(2, 11, 2);
    else neg = F(2, 10, 1), sw = F(2, 2, 8), reg = F(2, 0, 2) << 2 | F(3, 30, 2), mux = F(3, 28, 2);
    if (mux == 1u) s = r[reg];
    else if (mux == 2u) s = v[F(1, 9, 4)];
    else if (mux == 3u) {
        s32 ci = (s32)F(1, 13, 8) + (F(3, 1, 1) ? a0 : 0);
        if (viewport && (ci == 58 || ci == 59)) s = ci == 58 ? one : zero;
        else s = ci >= 0 && ci < 192 ? g_xbp_vc[ci] : zero;
    } else s = zero;
    for (u32 k = 0; k < 4u; k++) {
        f32x x = s[(sw >> (6u - 2u * k)) & 3u];
        o[k] = neg ? -x : x;
    }
}

static void put(f32x *d, const f32x *s, u32 mask)
{
    for (u32 k = 0; k < 4u; k++)
        if (mask & (8u >> k)) d[k] = s[k];
}

static void mac(u32 op, const f32x *a, const f32x *b, const f32x *c, f32x *m, s32 *a0)
{
    f32x d;
    for (u32 k = 0; k < 4u; k++) {
        switch (op) {
        case 1: m[k] = a[k]; break;
        case 2: m[k] = a[k] * b[k]; break;
        case 3: m[k] = a[k] + c[k]; break;
        case 4: m[k] = a[k] * b[k] + c[k]; break;
        case 9: m[k] = a[k] < b[k] ? a[k] : b[k]; break;
        case 10: m[k] = a[k] > b[k] ? a[k] : b[k]; break;
        case 11: m[k] = a[k] < b[k] ? 1.0f : 0.0f; break;
        case 12: m[k] = a[k] >= b[k] ? 1.0f : 0.0f; break;
        default: break;
        }
    }
    if (op >= 5u && op <= 7u) {
        d = a[0] * b[0] + a[1] * b[1] + a[2] * b[2] + (op == 7u ? a[3] * b[3] : op == 6u ? b[3] : 0);
        m[0] = m[1] = m[2] = m[3] = d;
    } else if (op == 8u) m[0] = 1, m[1] = a[1] * b[1], m[2] = a[2], m[3] = b[3];
    else if (op == 13u) *a0 = (s32)floorf(a[0]);
}

static void ilu(u32 op, const f32x *c, f32x *l)
{
    f32x x = c[0], e;
    switch (op) {
    case 1: memcpy(l, c, 16); return;
    case 2: x = 1.0f / x; break;
    case 3:
        x = 1.0f / x;
        if (x > 0) x = x < 5.42101e-20f ? 5.42101e-20f : x > 1.884467e19f ? 1.884467e19f : x;
        else x = x > -5.42101e-20f ? -5.42101e-20f : x < -1.884467e19f ? -1.884467e19f : x;
        break;
    case 4: x = 1.0f / sqrtf(fabsf(x)); break;
    case 5: e = floorf(x), l[0] = powf(2.0f, e), l[1] = x - e, l[2] = powf(2.0f, x), l[3] = 1; return;
    case 6:
        x = fabsf(x), e = x > 0 ? floorf(log2f(x)) : -INFINITY;
        l[0] = e, l[1] = x > 0 ? x / powf(2.0f, e) : 0, l[2] = x > 0 ? log2f(x) : -INFINITY, l[3] = 1;
        return;
    case 7:
        l[0] = 1, l[1] = c[0] > 0 ? c[0] : 0, l[3] = 1;
        e = c[3] < -128.0f ? -128.0f : c[3] > 128.0f ? 128.0f : c[3];
        l[2] = c[0] > 0 ? powf(c[1] > 0 ? c[1] : 0, e) : 0;
        return;
    default: return;
    }
    l[0] = l[1] = l[2] = l[3] = x;
}
static void run(const XbpVsh *s, f32x v[16][4], f32x out[13][4], int viewport)
{
    f32x r[16][4], a[4], b[4], c[4], m[4], l[4];
    s32 a0 = 0;
    memset(r, 0, sizeof r);
    for (u32 i = 0; i < s->n; i++) {
        const u32 *ins = s->code[i];
        u32 mo = F(1, 21, 4), io = F(1, 25, 3), mm = F(3, 24, 4), rr = F(3, 20, 4), im = F(3, 16, 4), om = F(3, 12, 4);
        src(ins, 0, r, v, a0, viewport, a);
        src(ins, 1, r, v, a0, viewport, b);
        src(ins, 2, r, v, a0, viewport, c);
        memset(m, 0, sizeof m), memset(l, 0, sizeof l);
        if (mo) mac(mo, a, b, c, m, &a0);
        if (io) ilu(io, c, l);
        if (mo && mo != 13u && mm) put(r[rr], m, mm);
        if (io && im) put(r[mo ? 1u : rr], l, im);
        if (om) {
            u32 at = F(3, 3, 8);
            const f32x *val = F(3, 2, 1) ? l : m;
            if (!F(3, 11, 1)) {
                if (at < 192u) put(g_xbp_vc[at], val, om);
            } else if (at < 13u) {
                put(out[at], val, om);
                if (at == 0) put(r[12], val, om); /* oPos and r12 are one register */
            }
        }
        if (F(3, 0, 1)) break;
    }
}
static u32 pack(const f32x *f)
{
    static const u32 shift[4] = {16u, 8u, 0u, 24u};
    u32 v = 0;
    for (u32 k = 0; k < 4u; k++) {
        f32x x = f[k] < 0 ? 0 : f[k] > 1 ? 1 : f[k];
        v |= (u32)(x * 255.0f + 0.5f) << shift[k];
    }
    return v;
}
static void place(f32x out[13][4], XbpHv *o, u32 stage, int programmed, int viewport)
{
    f32x *p = out[0], w = p[3];
    if (programmed && viewport) {
        if (w == 0) w = 1.0f;
        o->p[0] = p[0] * w, o->p[1] = p[1] * w, o->p[2] = p[2] * w, o->p[3] = w;
    } else if (programmed) {
        f32x bw = (f32x)(g_xd.bb_w ? g_xd.bb_w : 640u), bh = (f32x)(g_xd.bb_h ? g_xd.bb_h : 480u);
        if (w == 0) w = 1.0f;
        o->p[0] = (p[0] / bw * 2.0f - 1.0f) * w, o->p[1] = (1.0f - p[1] / bh * 2.0f) * w;
        o->p[2] = p[2] / 16777215.0f * w, o->p[3] = w;
    } else memcpy(o->p, p, sizeof o->p);
    const f32x *uv = out[9u + stage];
    o->c = pack(out[3]), o->uv[0] = uv[0], o->uv[1] = uv[1];
    o->tex1_q = out[10][3];
    for (u32 s = 1; s < 4u; s++) memcpy(o->uv_extra[s - 1u], out[9u + s], sizeof o->uv_extra[0]);
    o->specular = pack(out[4]);
    o->fog = out[5][0];
}
void xbp_vsh_push_vertex(const XbpVsh *program, f32x v[16][4], const f32x *matrix, int composite, XbpHv *out)
{
    f32x outputs[13][4] = {{0}};
    u32 stage = xbp_ps_composite_stage(g_xd.pshader);
    outputs[3][0] = outputs[3][1] = outputs[3][2] = outputs[3][3] = 1.0f;
    outputs[10][3] = 1.0f;
    if (program) run(program, v, outputs, 0);
    else {
        f32x *position = outputs[0];
        for (u32 row = 0; row < 4u; row++) {
            u32 start = composite ? row * 4u : row, step = composite ? 1u : 4u;
            for (u32 col = 0; col < 4u; col++) position[row] += v[0][col] * matrix[start + col * step];
        }
        if (composite && position[3] != 0)
            for (u32 k = 0; k < 3u; k++) position[k] = position[k] / position[3] + g_xbp_vc[59][k];
        memcpy(outputs[3], v[3], sizeof outputs[3]);
        memcpy(outputs[4], v[4], sizeof outputs[4]);
        for (u32 s = 0; s < 4u; s++) memcpy(outputs[9u + s], v[9u + s], sizeof outputs[9]);
        outputs[5][0] = xbp_fog_coordinate(v[0], v[4][3], v[5][0]);
    }
    place(outputs, out, stage, program || composite, 0);
}

/* XBP_TRACE_DRAWS=n: the first n program draws in the log (debugging runs) */
static void trace(const XbpVsh *s, u32 prim, u32 n, u32 count)
{
    static int left = -1;
    char v[16] = {0};
    if (left < 0) left = GetEnvironmentVariableA("XBP_TRACE_DRAWS", v, sizeof v) ? atoi(v) : 0;
    if (left <= 0) return;
    left--;
    port_log("vsh draw: shader %08x (%u insns, %s), prim %u, %u vertices, %u drawn, tex0 %08x (fmt %08x)\n", g_xd.vshader, s->n,
             s->std ? "viewport step" : "screen space", prim, n, count, g_xd.tex[0], g_xd.tex[0] ? rd32(g_xd.tex[0] + 12u) : 0);
    for (u32 i = 0; i < n && i < 4u; i++)
        port_log("  v%u: pos %g %g %g %g colour %08x uv %g %g\n", i, s_out[i].p[0], s_out[i].p[1], s_out[i].p[2], s_out[i].p[3],
                 s_out[i].c, s_out[i].uv[0], s_out[i].uv[1]);
    for (u32 i = 0; i < 4u; i++)
        port_log("  c%u: %g %g %g %g\n", i, g_xbp_vc[i][0], g_xbp_vc[i][1], g_xbp_vc[i][2], g_xbp_vc[i][3]);
    for (u32 i = 0; i < s->n; i++)
        port_log("  insn %u: %08x %08x %08x %08x\n", i, s->code[i][0], s->code[i][1], s->code[i][2], s->code[i][3]);
    for (u32 k = 0; k < 16u; k++)
        if (s->in[k].used) port_log("  v%u from stream %u +%u type %02x\n", k, s->in[k].stream, s->in[k].offset, s->in[k].type);
}

/* n vertices from `first` of the streams (or of `up`, stream 0's data, at up_stride), drawn as prim */
void xbp_vsh_draw(u32 prim, u32 first, u32 n, const u8 *up, u32 up_stride, const u16 *idx, u32 count)
{
    const XbpVsh *s = find(g_xd.vshader);
    const u8 *base[16] = {0};
    u32 stride[16] = {0};
    u32 stage, vertices;
    int viewport;
    f32x v[16][4], out[13][4], wvp[16];
    if (!s || !n) return;
    vertices = idx ? remap_vertices(idx, count, n) : n;
    if (!vertices) return;
    if (vertices > s_out_cap) {
        free(s_out);
        s_out_cap = vertices + 1024u;
        if (!(s_out = (XbpHv *)malloc(sizeof *s_out * s_out_cap))) {
            s_out_cap = 0;
            return;
        }
    }
    for (u32 k = 0; k < 16u; k++) {
        u32 st = s->in[k].stream, vb = g_xd.stream[st];
        if (!s->in[k].used) continue;
        if (up) {
            stride[k] = up_stride;
            if (!st && s->in[k].offset + xbp_vsh_type_bytes(s->in[k].type) <= up_stride) base[k] = up;
        } else if (vb) {
            u64 offset, size;
            stride[k] = g_xd.stride[st];
            offset = (rd32(vb + 4u) & XBP_RAM_MASK) + (u64)first * stride[k];
            size = (u64)(n - 1u) * stride[k] + s->in[k].offset + xbp_vsh_type_bytes(s->in[k].type);
            if (offset < XBP_RAM_SIZE && size <= XBP_RAM_SIZE - offset)
                base[k] = xbp_ram(XBP_KSEG | (u32)offset, (u32)size);
        }
    }
    viewport = s->std && !(g_xd.constant_mode & 0x10u);
    if (!s->n) xbp_d3d_wvp(wvp);
    stage = xbp_ps_composite_stage(g_xd.pshader);
    for (u32 i = 0; i < vertices; i++) {
        u32 vertex = idx ? s_input_vertex[i] : i;
        memset(out, 0, sizeof out);
        out[3][0] = out[3][1] = out[3][2] = out[3][3] = 1.0f;
        out[10][3] = 1.0f;
        for (u32 k = 0; k < 16u; k++) {
            v[k][0] = v[k][1] = v[k][2] = 0, v[k][3] = 1;
            if (base[k]) xbp_vsh_fetch(s->in[k].type, base[k] + (size_t)vertex * stride[k] + s->in[k].offset, v[k]);
        }
        if (s->n) run(s, v, out, viewport);
        else {
            for (u32 k = 0; k < 4u; k++) out[0][k] = v[0][0] * wvp[k] + v[0][1] * wvp[4u + k] + v[0][2] * wvp[8u + k] + wvp[12u + k];
            memcpy(out[3], v[3], 16), memcpy(out[4], v[4], 16);
            for (u32 tex = 0; tex < 4u; tex++) memcpy(out[9u + tex], v[9u + tex], sizeof out[9]);
            out[5][0] = xbp_fog_coordinate(v[0], v[4][3], v[5][0]);
        }
        place(out, &s_out[i], stage, s->n != 0, viewport);
    }
    trace(s, prim, vertices, count);
    xbp_d3d_submit(prim, s_out, vertices, idx ? s_draw_indices : NULL, count, s->n && !viewport);
}

/* reg: the constant's slot 0..191 (the API's register + 96, which the title's inline wrappers add) */
static void set_consts(s32 reg, u32 src, u32 n)
{
    static u32 told;
    if (told < 40u && GetEnvironmentVariableA("XBP_TRACE_DRAWS", NULL, 0)) {
        u32 w0 = rd32(src), w1 = rd32(src + 4u);
        f32x f0, f1;
        memcpy(&f0, &w0, 4), memcpy(&f1, &w1, 4);
        told++, port_log("vsh constants %d x%u: %g %g ...\n", reg, n, f0, f1);
    }
    for (u32 i = 0; i < n; i++) {
        s32 at = reg + (s32)i;
        if (at >= 0 && at < 192) {
            xbp_block_mark_constant((u32)at);
            for (u32 k = 0; k < 4u; k++) {
                u32 w = rd32(src + 16u * i + 4u * k);
                memcpy(&g_xbp_vc[at][k], &w, 4);
            }
        }
    }
}

static int h_c1(XbCpu *c, u32 *r) { set_consts((s32)c->ecx, c->edx, 1); *r = 0; return 1; }
static int h_c4(XbCpu *c, u32 *r) { set_consts((s32)c->ecx, c->edx, 4); *r = 0; return 1; }
static int h_cn_fast(XbCpu *c, u32 *r) { set_consts((s32)c->ecx, c->edx, D3A(0) / 4u); *r = 0; return 1; }
static int h_cn(XbCpu *c, u32 *r) { set_consts((s32)D3A(0) + 96, D3A(1), D3A(2)); *r = 0; return 1; }
static int h_select(XbCpu *c, u32 *r) { if (D3A(0)) g_xd.vshader = D3A(0); *r = 0; return 1; }
static int h_nothing(XbCpu *c, u32 *r) { (void)c; *r = 0; return 1; }

/* D3DDevice_GetVertexShaderConstant(slot, pConstantData, ConstantCount) */
static int h_get(XbCpu *c, u32 *r)
{
    for (u32 i = 0; i < D3A(2); i++) {
        s32 at = (s32)D3A(0) + (s32)i;
        for (u32 k = 0; k < 4u; k++) {
            u32 w = 0;
            if (at >= 0 && at < 192) memcpy(&w, &g_xbp_vc[at][k], 4);
            wr32(D3A(1) + 16u * i + 4u * k, w);
        }
    }
    *r = 0;
    return 1;
}

typedef struct VshEnt {
    const char *name;
    int (*h)(XbCpu *c, u32 *r);
} VshEnt;

static const VshEnt VSH[] = {
    {"D3DDevice_CreateVertexShader", h_create}, {"D3DDevice_SetVertexShaderConstant1", h_c1},
    {"D3DDevice_SetVertexShaderConstant4", h_c4}, {"D3DDevice_SetVertexShaderConstantNotInlineFast", h_cn_fast},
    {"D3DDevice_SetVertexShaderConstantNotInline", h_cn_fast}, {"D3DDevice::SetVertexShaderConstant", h_cn},
    {"D3DDevice_SetVertexShaderConstant", h_cn}, {"D3DDevice_GetVertexShaderConstant", h_get},
    {"D3DDevice_SelectVertexShader", h_select}, {"D3DDevice_LoadVertexShader", h_nothing}, {NULL, NULL}};

int xbp_d3d_vsh_call(const char *name, XbCpu *c, u32 *ret)
{
    for (const VshEnt *e = VSH; e->name; e++)
        if (!strcmp(e->name, name)) return e->h(c, ret);
    return -1;
}
