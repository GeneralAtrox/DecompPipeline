/* XF for one vertex, on the host's CPU: the position matrix (XF memory at its row, per vertex or from MATRIXINDEX_A
 * 0x1018), the projection (0x1020..0x1025, 0x1026 perspective or orthographic), the two colour channels (channel
 * control 0x100e..0x1011, material 0x100c/d, ambient 0x100a/b, lights from 0x0600) and the texture coordinate
 * generators (0x1040 + n, the texture matrix rows, the dual-texture post matrices from 0x0500 when 0x1012 is on).
 *
 * GX's projection puts depth in [-w, 0] (near to far); Direct3D's is [0, w], so w is added to z. The viewport
 * (0x101a..0x101f) is the device side's (gc_gx_d3d.c).
 *
 * Nearest existing: none in the kits (the Xbox 360's vertex shaders run on the GPU as the game wrote them). */
#include <math.h>
#include <string.h>
#include "gc_gx_fcap.h"

f32 gx_xf_f(u32 addr)
{
    union { u32 w; f32 f; } v;
    v.w = addr < sizeof g_gx.xf / sizeof g_gx.xf[0] ? g_gx.xf[addr] : 0u;
    return v.f;
}

static f32 row4(u32 at, const f32 *v) { return gx_xf_f(at) * v[0] + gx_xf_f(at + 1) * v[1] + gx_xf_f(at + 2) * v[2] + gx_xf_f(at + 3) * v[3]; }
static f32 row3(u32 at, const f32 *v) { return gx_xf_f(at) * v[0] + gx_xf_f(at + 1) * v[1] + gx_xf_f(at + 2) * v[2]; }
static u32 chan(u32 rgba, u32 i) { return rgba >> (24u - 8u * i) & 0xFFu; }
static f32 dot3(const f32 *a, const f32 *b) { return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]; }

/* The light record has RGBA at word 3, then cosine and distance coefficients, position and direction. */
static f32 light_factor(u32 at, u32 ctrl, const f32 *pos, const f32 *normal)
{
    u32 diffuse = ctrl >> 7 & 3u, attenuation = ctrl >> 9 & 3u;
    f32 l[3], distance2, distance, lambert, factor = 1.0f;
    if (!diffuse && !(attenuation & 1u)) return 1.0f;

    for (u32 i = 0; i < 3; i++) l[i] = gx_xf_f(at + 10u + i) - pos[i];
    distance2 = dot3(l, l);
    distance = sqrtf(distance2);
    if (distance > 0.0f)
        for (u32 i = 0; i < 3; i++) l[i] /= distance;
    else if (!(attenuation & 1u))
        memcpy(l, normal, sizeof l);
    lambert = dot3(l, normal);

    if (attenuation & 1u) {
        f32 direction[3], cos_poly[3], dist_poly[3], dist_coeff[3], angle, numerator, denominator;
        for (u32 i = 0; i < 3; i++) {
            direction[i] = gx_xf_f(at + 13u + i);
            dist_coeff[i] = gx_xf_f(at + 7u + i);
        }
        if (attenuation == 1u) { /* specular: position supplies the incidence vector, direction the half vector */
            angle = lambert >= 0.0f ? fmaxf(0.0f, dot3(direction, normal)) : 0.0f;
            dist_poly[1] = angle;
            dist_poly[2] = angle * angle;
            if (diffuse) {
                f32 len = sqrtf(dot3(dist_coeff, dist_coeff));
                if (len > 0.0f)
                    for (u32 i = 0; i < 3; i++) dist_coeff[i] /= len;
            }
        } else { /* point/spot: angular falloff and a separate distance polynomial */
            angle = fmaxf(0.0f, dot3(l, direction));
            dist_poly[1] = distance;
            dist_poly[2] = distance2;
        }
        cos_poly[0] = dist_poly[0] = 1.0f;
        cos_poly[1] = angle;
        cos_poly[2] = angle * angle;
        numerator = fmaxf(0.0f, row3(at + 4u, cos_poly));
        denominator = dot3(dist_coeff, dist_poly);
        factor = denominator != 0.0f ? numerator / denominator : (numerator > 0.0f ? 1.0f : 0.0f);
    }
    if (diffuse == 1u) factor *= lambert;
    else if (diffuse == 2u) factor *= fmaxf(0.0f, lambert);
    return factor;
}

/* RGB and alpha each select their own ambient, material and light mask. */
static void channel(const GxIn *in, u32 c, const f32 *pos, const f32 *n, u8 *out)
{
    static const u8 white[4] = {255, 255, 255, 255};
    u32 colors = in->has >> 1 & 3u;
    const u8 *vertex = white;
    if (colors == 3u || (colors == 1u && c == 0u)) vertex = in->col[c];
    else if (colors == 2u && c == 0u) vertex = in->col[1];
    for (u32 part = 0; part < 2; part++) {
        u32 ctrl = g_gx.xf[0x100Eu + c + 2u * part], first = part ? 3u : 0u, end = part ? 4u : 3u;
        u32 mat = g_gx.xf[0x100Cu + c], amb = g_gx.xf[0x100Au + c];
        u32 mask = (ctrl >> 2 & 15u) | (ctrl >> 7 & 0xF0u);
        f32 lit[4];
        for (u32 i = first; i < end; i++) out[i] = (u8)((ctrl & 1u) ? vertex[i] : chan(mat, i));
#ifdef GC_REPLAY_TESTS
        if (gx_replay_plant == 3) continue;
#endif
        if (!(ctrl & 2u)) continue;
        for (u32 i = first; i < end; i++) lit[i] = (f32)((ctrl & 64u) ? vertex[i] : chan(amb, i));
        for (u32 l = 0; mask; l++, mask >>= 1) {
            u32 at = 0x600u + 16u * l;
            f32 factor;
            if (!(mask & 1u)) continue;
            factor = light_factor(at, ctrl, pos, n);
            for (u32 i = first; i < end; i++) lit[i] += (f32)chan(g_gx.xf[at + 3u], i) * factor;
        }
        for (u32 i = first; i < end; i++) {
            u32 weight = !(lit[i] > 0.0f) ? 0u : lit[i] >= 255.0f ? 255u : (u32)lit[i];
            out[i] = (u8)((out[i] * (weight + (weight >> 7))) >> 8);
        }
    }
}

/* Emboss (type 1): the source generator's coordinates moved by the light's direction in the vertex's tangent space,
 * (dot(L, T), dot(L, B), 0): L the unit vector from the view-space position to the light (bits 15..17), T and B the
 * vertex's NBT second and third vectors through the normal matrix (nm) */
static void emboss(const GxIn *in, const GxVtx *out, u32 info, const f32 *pos, u32 nm, f32 *uv)
{
    u32 at = 0x600u + 16u * (info >> 15 & 7u);
    f32 l[3], t[3], b[3], len;
    memcpy(uv, out->uv[info >> 12 & 7u], sizeof out->uv[0]);
    if (!(in->has & 8u)) return;
    for (u32 i = 0; i < 3; i++) l[i] = gx_xf_f(at + 10u + i) - pos[i];
    len = sqrtf(dot3(l, l));
    if (len > 0.0f)
        for (u32 i = 0; i < 3; i++) l[i] /= len;
    for (u32 r = 0; r < 3; r++) t[r] = row3(nm + 3u * r, in->nbt[0]), b[r] = row3(nm + 3u * r, in->nbt[1]);
    uv[0] += dot3(l, t), uv[1] += dot3(l, b);
}

/* A dual-texture post matrix row: rows wrap within XF's 64-row bank at 0x500 */
static f32 post_row(u32 row, const f32 *w) { return row4(0x500u + (row & 63u) * 4u, w); }

/* Texture coordinate generator t into uv; pos the view-space position, nm the normal matrix */
static void texgen(const GxIn *in, const GxVtx *out, u32 t, u32 type, f32 *uv, const f32 *pos, u32 nm)
{
    u32 info = g_gx.xf[0x1040u + t], proj = info >> 1 & 1u, abc1 = info >> 2 & 1u, src = info >> 7 & 31u;
    u32 m = in->texmtx[t] * 4u;
    f32 v[4] = {0.0f, 0.0f, 1.0f, 1.0f}, s, tt, q = 1.0f;
    if (type == 1) {
        emboss(in, out, info, pos, nm, uv);
        return;
    }
    if (type == 2 || type == 3) { /* lit colour 0 or 1's red and green */
        uv[0] = out->col[type - 2][0] / 255.0f, uv[1] = out->col[type - 2][1] / 255.0f, uv[2] = 1.0f;
        return;
    }
    if (src == 0) memcpy(v, in->pos, 3 * sizeof(f32));
    else if (src == 1) memcpy(v, in->nrm, 3 * sizeof(f32));
    else if ((src == 3 || src == 4) && (in->has & 8u)) memcpy(v, in->nbt[src - 3], 3 * sizeof(f32)); /* binormal, tangent */
    else if (src == 2) v[0] = in->col[0][0] / 255.0f, v[1] = in->col[0][1] / 255.0f, v[2] = in->col[0][2] / 255.0f;
    else if (src >= 5 && src <= 12) v[0] = in->tex[src - 5][0], v[1] = in->tex[src - 5][1];
    if (!abc1) v[2] = 1.0f;
    s = row4(m, v), tt = row4(m + 4, v);
    if (proj) q = row4(m + 8, v);
    if (g_gx.xf[0x1012] & 1u) { /* dual texture: the post matrix (rows from 0x500) */
        u32 post = g_gx.xf[0x1050u + t], pm = post & 63u;
        f32 w[4] = {s, tt, q, 1.0f};
        if (post >> 8 & 1u) { /* normalise first */
            f32 len = sqrtf(s * s + tt * tt + q * q);
            if (len > 0.0f) w[0] /= len, w[1] /= len, w[2] /= len;
        }
        s = post_row(pm, w), tt = post_row(pm + 1u, w), q = post_row(pm + 2u, w);
    }
    if (q == 0.0f) {
        s = fminf(1.0f, fmaxf(-1.0f, s * 0.5f));
        tt = fminf(1.0f, fmaxf(-1.0f, tt * 0.5f));
    }
    uv[0] = s, uv[1] = tt, uv[2] = q;
}

void gx_xf_vertex(const GxIn *in, GxVtx *o)
{
    u32 m = in->pnmtx * 4u, ntex = g_gx.xf[0x103F] & 15u, nm = 0x400u + (in->pnmtx & 31u) * 3u;
    u32 nchan = g_gx.xf[0x1009] & 3u;
    f32 p[4] = {in->pos[0], in->pos[1], in->pos[2], 1.0f}, v[3], n[3], k[6];
    for (int r = 0; r < 3; r++) v[r] = row4(m + 4u * (u32)r, p);
    for (int i = 0; i < 6; i++) k[i] = gx_xf_f(0x1020u + (u32)i);
    if (g_gx.xf[0x1026] == 0) { /* perspective */
        o->pos[0] = k[0] * v[0] + k[1] * v[2], o->pos[1] = k[2] * v[1] + k[3] * v[2];
        o->pos[2] = k[4] * v[2] + k[5], o->pos[3] = -v[2];
    } else {
        o->pos[0] = k[0] * v[0] + k[1], o->pos[1] = k[2] * v[1] + k[3], o->pos[2] = k[4] * v[2] + k[5], o->pos[3] = 1.0f;
    }
    o->pos[2] += o->pos[3];
    for (int r = 0; r < 3; r++) n[r] = row3(nm + 3u * (u32)r, in->nrm);
    {
        f32 len = sqrtf(n[0] * n[0] + n[1] * n[1] + n[2] * n[2]);
        if (len > 0.0f) n[0] /= len, n[1] /= len, n[2] /= len;
    }
    for (u32 c = 0; c < nchan && c < 2; c++) channel(in, c, v, n, o->col[c]);
    memset(o->uv, 0, sizeof o->uv);
    for (u32 t = 0; t < ntex && t < 8; t++) {
        u32 type = g_gx.xf[0x1040u + t] >> 4 & 7u;
        if ((type == 2u || type == 3u) && type - 2u >= nchan) channel(in, type - 2u, v, n, o->col[type - 2u]);
        texgen(in, o, t, type, o->uv[t], v, nm);
    }
    for (u32 c = nchan; c < 2; c++) memset(o->col[c], 0, sizeof o->col[c]);
}

/* Flipper rasterizes screen positions in 12.4 fixed point: a vertex in front of the eye is moved onto that 1/16 pixel
 * grid. Two meshes that meet then share one edge; with float positions Skies' cloud backdrop halves (built from
 * different matrices) met 1/500 pixel apart across column 320's pixel centres, the top-left rule gave that column to
 * neither and the background showed through as a dark line. */
void gx_xf_snap(GxVtx *v, f32 x0, f32 y0, f32 width, f32 height)
{
    f32 w = v->pos[3], hw = width * 0.5f, hh = height * 0.5f, x, y;
    if (!(w > 0.0f) || !(hw > 0.0f) || !(hh > 0.0f)) return;
    x = x0 + (v->pos[0] / w + 1.0f) * hw, y = y0 + (1.0f - v->pos[1] / w) * hh;
    if (!(fabsf(x) < 8192.0f) || !(fabsf(y) < 8192.0f)) return; /* off the grid's range: left to clipping */
    x = floorf(x * 16.0f + 0.5f) * 0.0625f, y = floorf(y * 16.0f + 0.5f) * 0.0625f;
    v->pos[0] = ((x - x0) / hw - 1.0f) * w, v->pos[1] = (1.0f - (y - y0) / hh) * w;
}
