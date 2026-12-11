/* D3D8's draw calls (xbp_d3d.h): DrawVertices, DrawIndexedVertices, DrawVerticesUP and Begin/SetVertexData/End. Under
 * a fixed-function vertex shader (an FVF code) each vertex is read from stream 0 by its FVF layout and put in clip
 * space here - XYZ through World x View x Projection, XYZRHW from the back buffer's pixels (z in the depth buffer's
 * units, as the console takes it) - and the primitive becomes a host list of points, lines or triangles. Under a vertex
 * shader program xbp_d3d_vsh.c runs the program per vertex and hands its vertices back (xbp_d3d_submit).
 *
 * Nearest existing: targets/gamecube_ppc/port/runtime/gc_gx_vtx.c (the GameCube's vertex formats, on its own FIFO). */
#include <windows.h>
#include <math.h>
#include <stdlib.h>
#include <string.h>
#include "xbp_d3d.h"
#include "base.h"
#include "frame_capture.h"

typedef struct Layout {
    u32 stride, pos_n, rhw, diff, spec, tex, tex_count, tex_sizes; /* diff, tex: byte offsets, or ~0u for none */
} Layout;

static const u32 sizes[4] = {2u, 3u, 4u, 1u};

static int fvf_layout(u32 fvf, u32 stride, Layout *l)
{
    u32 pos = fvf & 0x00Eu, off, tc = (fvf >> 8) & 0xFu;
    memset(l, 0, sizeof *l);
    l->diff = l->spec = l->tex = ~0u;
    if (tc > 4u) return 0;
    if (pos == 0x004u) l->pos_n = 4, l->rhw = 1, off = 16;
    else if (pos == 0x002u) l->pos_n = 3, off = 12;
    else if (pos >= 0x006u && pos <= 0x00Cu) l->pos_n = 3, off = 12u + 4u * ((pos - 0x004u) / 2u);
    else return 0;
    if (fvf & 0x010u) off += 12u; /* normal */
    if (fvf & 0x020u) off += 4u;  /* point size */
    if (fvf & 0x040u) l->diff = off, off += 4u;
    if (fvf & 0x080u) l->spec = off, off += 4u;
    if (tc) l->tex = off;
    l->tex_count = tc;
    l->tex_sizes = fvf >> 16;
    for (u32 i = 0; i < tc; i++) off += 4u * sizes[(fvf >> (16u + 2u * i)) & 3u];
    l->stride = stride ? stride : off;
    return 1;
}

static void mat_mul(const f32x *a, const f32x *b, f32x *o)
{
    for (u32 r = 0; r < 4u; r++)
        for (u32 k = 0; k < 4u; k++)
            o[r * 4u + k] = a[r * 4u] * b[k] + a[r * 4u + 1u] * b[4u + k] + a[r * 4u + 2u] * b[8u + k] + a[r * 4u + 3u] * b[12u + k];
}

f32x xbp_fog_coordinate(const f32x *pos, f32x spec_alpha, f32x fog_coord)
{
    f32x world_view[16], eye[3];
    if (!g_xd.fog.enable) return 0.0f;
    if (!g_xd.fog.gen) return spec_alpha;
    if (g_xd.fog.gen == 6u) return fog_coord;
    mat_mul(g_xd.xf[6], g_xd.xf[0], world_view);
    for (u32 k = 0; k < 3u; k++)
        eye[k] = pos[0] * world_view[k] + pos[1] * world_view[4u + k] +
                 pos[2] * world_view[8u + k] + pos[3] * world_view[12u + k];
    if (g_xd.fog.gen == 1u) return sqrtf(eye[0] * eye[0] + eye[1] * eye[1] + eye[2] * eye[2]);
    f32x d = eye[0] * g_xd.fog.plane[0] + eye[1] * g_xd.fog.plane[1] +
             eye[2] * g_xd.fog.plane[2] + g_xd.fog.plane[3];
    return g_xd.fog.gen == 3u ? fabsf(d) : d;
}

static void xform(const Layout *l, const u8 *v, const f32x *m, XbpHv *o)
{
    f32x p[4] = {0, 0, 0, 1};
    memcpy(p, v, 4u * l->pos_n);
    if (l->rhw) {
        u32 width, height;
        xbp_target_size(&width, &height);
        f32x w = p[3] != 0 ? 1.0f / p[3] : 1.0f, bw = (f32x)width, bh = (f32x)height;
        o->p[0] = (p[0] / bw * 2.0f - 1.0f) * w, o->p[1] = (1.0f - p[1] / bh * 2.0f) * w;
        o->p[2] = p[2] / 16777215.0f * w, o->p[3] = w;
    } else {
        for (u32 k = 0; k < 4u; k++) o->p[k] = p[0] * m[k] + p[1] * m[4u + k] + p[2] * m[8u + k] + m[12u + k];
    }
    if (l->diff != ~0u) memcpy(&o->c, v + l->diff, 4);
    else o->c = 0xFFFFFFFFu;
    o->specular = 0;
    if (l->spec != ~0u) memcpy(&o->specular, v + l->spec, 4);
    f32x spec_alpha = (f32x)(o->specular >> 24) / 255.0f;
    o->fog = l->rhw ? spec_alpha : xbp_fog_coordinate(p, spec_alpha, 0.0f);
    o->uv[0] = o->uv[1] = 0;
    memset(o->uv_extra, 0, sizeof o->uv_extra);
    memset(o->tex_z, 0, sizeof o->tex_z);
    for (u32 s = 0; s < 4u; s++) o->tex_q[s] = 1.0f;
    if (l->tex_count) {
        f32x coords[4][4] = {{0,0,0,1}, {0,0,0,1}, {0,0,0,1}, {0,0,0,1}};
        u32 off = l->tex;
        for (u32 k = 0; k < l->tex_count; k++) {
            u32 n = sizes[(l->tex_sizes >> (2u * k)) & 3u];
            memcpy(coords[k], v + off, n * 4u);
            off += n * 4u;
        }
        for (u32 s = 0; s < 4u; s++) {
            u32 coord = g_xd.tss[s][XBP_TSS_TEXCOORD] & 0xFFFFu;
            f32x *dst = s ? o->uv_extra[s - 1u] : o->uv;
            if (coord < 4u) {
                memcpy(dst, coords[coord], 2u * sizeof(f32x));
                o->tex_z[s] = coords[coord][2], o->tex_q[s] = coords[coord][3];
            }
        }
    }
}

/* The primitive's vertex order as a host list: out[k] indexes 0..n-1; the count written */
static u32 build(u32 prim, u32 n, u32 *out, int *topo)
{
    u32 k = 0;
    *topo = prim <= 1u ? XG_POINTS : prim <= 4u ? XG_LINES : XG_TRIS;
    switch (prim) {
    case 1: case 2: case 5:
        if (prim == 2u) n &= ~1u;
        if (prim == 5u) n -= n % 3u;
        for (u32 i = 0; i < n; i++) out[k++] = i;
        break;
    case 3: case 4:
        for (u32 i = 0; i + 1u < n; i++) out[k++] = i, out[k++] = i + 1u;
        if (prim == 3u && n > 2u) out[k++] = n - 1u, out[k++] = 0;
        break;
    case 6:
        for (u32 i = 0; i + 2u < n; i++) {
            out[k++] = (i & 1u) ? i + 1u : i, out[k++] = (i & 1u) ? i : i + 1u, out[k++] = i + 2u;
        }
        break;
    case 7: case 10:
        for (u32 i = 1; i + 1u < n; i++) out[k++] = 0, out[k++] = i, out[k++] = i + 1u;
        break;
    case 8:
        for (u32 i = 0; i + 3u < n; i += 4u) {
            out[k++] = i, out[k++] = i + 1u, out[k++] = i + 2u, out[k++] = i, out[k++] = i + 2u, out[k++] = i + 3u;
        }
        break;
    case 9:
        for (u32 i = 0; i + 3u < n; i += 2u) {
            out[k++] = i, out[k++] = i + 1u, out[k++] = i + 2u, out[k++] = i + 1u, out[k++] = i + 3u, out[k++] = i + 2u;
        }
        break;
    default: break;
    }
    return k;
}

static XbpHv *s_hv;
static u32 *s_order, s_hv_cap, s_order_cap;

static int room(u32 nv, u32 ni)
{
    if (nv > s_hv_cap) {
        free(s_hv);
        s_hv_cap = nv + 1024u;
        if (!(s_hv = (XbpHv *)malloc(sizeof *s_hv * s_hv_cap))) return s_hv_cap = 0, 0;
    }
    if (ni > s_order_cap) {
        free(s_order);
        s_order_cap = ni + 4096u;
        if (!(s_order = (u32 *)malloc(4u * s_order_cap))) return s_order_cap = 0, 0;
    }
    return 1;
}

void xbp_d3d_wvp(f32x *o)
{
    f32x vp[16];
    mat_mul(g_xd.xf[6], g_xd.xf[0], vp), mat_mul(vp, g_xd.xf[1], o);
}

/* hv[0..nv) made by a vertex program; idx: count u16 indices into them, or NULL for them in order; pre: the program
 * wrote screen positions (no viewport step), which take the whole back buffer, not the D3D viewport again */
void xbp_d3d_submit(u32 prim, const XbpHv *hv, u32 nv, const u16 *idx, u32 count, int pre)
{
    u32 ni;
    int topo;
    if (!count || !room(0, count * 3u + 6u)) return;
    ni = build(prim, count, s_order, &topo);
    if (idx)
        for (u32 k = 0; k < ni; k++) s_order[k] = idx[s_order[k]] < nv ? idx[s_order[k]] : 0;
    g_xd.draws++;
    xbp_gpu_draw(topo, hv, nv, s_order, ni, pre);
}

static int program(void) { return (g_xd.vshader & 1u) != 0; }

static int not_drawn(u32 *count, const char *why)
{
    (*count)++;
    if (g_fcap_on) xbp_fcap_skip(why, 0);
    return 0;
}

static int can_draw(void)
{
    xbp_d3d_tss_sync();
    if (program() && !xbp_vsh_known(g_xd.vshader)) return not_drawn(&g_xd.skipped_vs, "a vertex shader program the kit does not know");
    return xbp_gpu_ready();
}

/* n vertices at src (stride from the layout), drawn as prim; idx: u16 indices into them (ni of them), or NULL */
static void draw(u32 prim, const u8 *src, u32 nsrc, const Layout *l, const u16 *idx, u32 count)
{
    f32x wvp[16];
    u32 lo = 0, hi = nsrc, ni;
    int topo;
    if (!src || !count || !room(nsrc ? nsrc : count, count * 3u + 6u)) return;
    if (idx) {
        lo = 0xFFFFu, hi = 0;
        for (u32 i = 0; i < count; i++) lo = idx[i] < lo ? idx[i] : lo, hi = idx[i] > hi ? idx[i] : hi;
        hi++;
        if (!room(hi - lo, count * 3u + 6u)) return;
    }
    if (!l->rhw) xbp_d3d_wvp(wvp);
    for (u32 i = lo; i < hi; i++) xform(l, src + (size_t)i * l->stride, wvp, &s_hv[i - lo]);
    ni = build(prim, count, s_order, &topo);
    if (idx)
        for (u32 k = 0; k < ni; k++) s_order[k] = idx[s_order[k]] - lo;
    g_xd.draws++;
    xbp_gpu_draw(topo, s_hv, hi - lo, s_order, ni, l->rhw != 0);
}

static const u8 *stream0(u32 first, u32 n, Layout *l)
{
    u32 vb = g_xd.stream[0];
    if (!vb || !fvf_layout(g_xd.vshader, g_xd.stride[0], l)) return NULL;
    return xbp_ram(XBP_KSEG | ((rd32(vb + 4u) & XBP_RAM_MASK) + first * l->stride), n * l->stride);
}

/* D3DDevice_DrawVertices(PrimitiveType, StartVertex, VertexCount) */
static int h_draw(XbCpu *c, u32 *r)
{
    Layout l;
    const u8 *src;
    *r = 0;
    if (!can_draw()) return 1;
    if (program()) return xbp_vsh_draw(D3A(0), D3A(1), D3A(2), NULL, 0, NULL, D3A(2)), 1;
    src = stream0(D3A(1), D3A(2), &l);
    draw(D3A(0), src, D3A(2), &l, NULL, D3A(2));
    return 1;
}

/* D3DDevice_DrawIndexedVertices(PrimitiveType, VertexCount, pIndexData): stream 0 from the base vertex SetIndices gave */
static int h_draw_indexed(XbCpu *c, u32 *r)
{
    Layout l;
    u32 count = D3A(1);
    const u16 *idx;
    const u8 *src;
    u32 hi = 0;
    *r = 0;
    if (!count || !can_draw()) return 1;
    idx = count <= XBP_RAM_SIZE / 2u ? (const u16 *)xbp_ram(D3A(2), count * 2u) : NULL;
    if (!idx) {
        if (g_fcap_on) xbp_fcap_skip("indexed draw has no readable index data", 0);
        return 1;
    }
    for (u32 i = 0; i < count; i++) hi = idx[i] > hi ? idx[i] : hi;
    if (program()) return xbp_vsh_draw(D3A(0), g_xd.base_vertex, hi + 1u, NULL, 0, idx, count), 1;
    src = stream0(g_xd.base_vertex, hi + 1u, &l);
    draw(D3A(0), src, hi + 1u, &l, idx, count);
    return 1;
}

/* D3DDevice_DrawVerticesUP(PrimitiveType, VertexCount, pVertexStreamZeroData, VertexStreamZeroStride) */
static int h_draw_up(XbCpu *c, u32 *r)
{
    Layout l;
    *r = 0;
    if (!can_draw()) return 1;
    if (program()) return xbp_vsh_draw(D3A(0), 0, D3A(1), xbp_ram(D3A(2), D3A(1) * D3A(3)), D3A(3), NULL, D3A(1)), 1;
    if (!fvf_layout(g_xd.vshader, D3A(3), &l)) return 1;
    draw(D3A(0), xbp_ram(D3A(2), D3A(1) * l.stride), D3A(1), &l, NULL, D3A(1));
    return 1;
}

/* DrawIndexedVerticesUP: 16-bit indices into the caller's vertex array. */
static int h_draw_indexed_up(XbCpu *c, u32 *r)
{
    Layout l;
    u32 count = D3A(1), stride = D3A(4), vertices = 0;
    const u16 *idx;
    const u8 *src;
    *r = 0;
    if (!count || count > XBP_RAM_SIZE / 2u || !can_draw()) return 1;
    idx = (const u16 *)xbp_ram(D3A(2), count * 2u);
    if (!idx) return 1;
    for (u32 i = 0; i < count; i++)
        if (idx[i] >= vertices) vertices = idx[i] + 1u;
    if (!program()) {
        if (!fvf_layout(g_xd.vshader, stride, &l)) return 1;
        stride = l.stride;
    }
    if (!stride || stride > XBP_RAM_SIZE / vertices) return 1;
    src = xbp_ram(D3A(3), vertices * stride);
    if (!src) return 1;
    if (program()) xbp_vsh_draw(D3A(0), 0, vertices, src, stride, idx, count);
    else draw(D3A(0), src, vertices, &l, idx, count);
    return 1;
}

/* Begin(PrimitiveType) .. SetVertexData2f/4f(Register, ...) .. End(): the vertices made here, drawn at End */
typedef struct ImV {
    f32x p[4];
    u32 c;
    f32x t[2];
} ImV;
static ImV s_im[4096], s_cur;
static u32 s_im_n, s_im_prim;

static int h_begin(XbCpu *c, u32 *r) { s_im_prim = D3A(0), s_im_n = 0, s_cur.c = 0xFFFFFFFFu, *r = 0; return 1; }

static u32 pack(const f32x *f)
{
    u32 v = 0;
    static const u32 shift[4] = {16u, 8u, 0u, 24u};
    for (u32 k = 0; k < 4u; k++) {
        f32x x = f[k] < 0 ? 0 : f[k] > 1 ? 1 : f[k];
        v |= (u32)(x * 255.0f + 0.5f) << shift[k];
    }
    return v;
}

static void vdata(u32 reg, const f32x *f)
{
    if (reg == 3u) s_cur.c = pack(f);
    else if (reg == 9u) s_cur.t[0] = f[0], s_cur.t[1] = f[1];
    else if (reg == 0 || reg == 0xFFFFFFFFu) {
        memcpy(s_cur.p, f, sizeof s_cur.p);
        if (s_im_n < 4096u) s_im[s_im_n++] = s_cur;
    }
}

static int h_vdata4f(XbCpu *c, u32 *r)
{
    f32x f[4];
    for (u32 k = 0; k < 4u; k++) {
        u32 b = D3A(1u + k);
        memcpy(&f[k], &b, 4);
    }
    vdata(D3A(0), f);
    *r = 0;
    return 1;
}

static int h_vdata2f(XbCpu *c, u32 *r)
{
    f32x f[4] = {0, 0, 0, 1};
    u32 a = D3A(1), b = D3A(2);
    memcpy(&f[0], &a, 4), memcpy(&f[1], &b, 4);
    vdata(D3A(0), f);
    *r = 0;
    return 1;
}

static int h_end(XbCpu *c, u32 *r)
{
    Layout l;
    (void)c;
    *r = 0;
    if (s_im_n && can_draw() && fvf_layout(g_xd.vshader, 0, &l)) {
        u32 rhw = l.rhw;
        memset(&l, 0, sizeof l);
        l.stride = sizeof(ImV), l.pos_n = rhw ? 4u : 3u, l.rhw = rhw, l.diff = 16u, l.spec = ~0u, l.tex = 20u, l.tex_count = 1u;
        draw(s_im_prim, (const u8 *)s_im, s_im_n, &l, NULL, s_im_n);
    }
    s_im_n = 0, s_cur.c = 0xFFFFFFFFu;
    return 1;
}

typedef struct DrawEnt {
    const char *name;
    int (*h)(XbCpu *c, u32 *r);
} DrawEnt;

static const DrawEnt DRAW[] = {
    {"D3DDevice_DrawVertices", h_draw}, {"D3DDevice_DrawIndexedVertices", h_draw_indexed}, {"D3DDevice_DrawVerticesUP", h_draw_up},
    {"D3DDevice_DrawIndexedVerticesUP", h_draw_indexed_up},
    {"D3DDevice_Begin", h_begin}, {"D3DDevice_End", h_end}, {"D3DDevice_SetVertexData4f", h_vdata4f},
    {"D3DDevice_SetVertexData2f", h_vdata2f}, {NULL, NULL}};

int xbp_d3d_draw_call(const char *name, XbCpu *c, u32 *ret)
{
    for (const DrawEnt *e = DRAW; e->name; e++)
        if (!strcmp(e->name, name)) return e->h(c, ret);
    return xbp_d3d_vsh_call(name, c, ret);
}
