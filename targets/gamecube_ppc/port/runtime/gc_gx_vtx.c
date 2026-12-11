/* A draw's vertices read as CP's descriptor says: the vertex descriptor (CP 0x50 VCD_LO, 0x60 VCD_HI) gives each
 * attribute absent, direct, or an 8- or 16-bit index into its array (CP 0xa0 + n base, 0xb0 + n stride); the attribute
 * table the draw names (CP 0x70/0x80/0x90 + vat, VAT A/B/C) gives its components, format and fixed-point shift. The
 * stream's order is the hardware's: matrix indices, position, normal, colour 0, colour 1, texture coordinates 0..7.
 * Indexed attributes are read big-endian from guest memory.
 *
 * Nearest existing: gc_gx_state.c's gx_vertex_size walks the same layout for sizes only. */
#include <string.h>
#include "gc_gx_fcap.h"

static u32 be16(const u8 *p) { return (u32)p[0] << 8 | p[1]; }
static u32 be32(const u8 *p) { return (u32)p[0] << 24 | (u32)p[1] << 16 | (u32)p[2] << 8 | p[3]; }
static u32 comp_size(u32 fmt) { return fmt <= 1u ? 1u : fmt <= 3u ? 2u : 4u; }

/* One component: u8, s8, u16, s16 (each scaled by 2^-shift) or f32 */
static f32 comp(const u8 *p, u32 fmt, f32 scale)
{
    union { u32 w; f32 f; } v;
    switch (fmt) {
    case 0: return p[0] * scale;
    case 1: return (s8)p[0] * scale;
    case 2: return (f32)be16(p) * scale;
    case 3: return (s16)be16(p) * scale;
    default: v.w = be32(p); return v.f;
    }
}

/* The bytes of one attribute: in the stream (mode 1), or at an index into array arr (2: 8-bit, 3: 16-bit). NULL if the
 * index points outside memory. */
static const u8 *attr_ptr(u32 mode, const u8 **cur, u32 arr, u32 size)
{
    const u8 *p = *cur;
    u32 idx;
    if (mode == 1) {
        *cur += size;
        return p;
    }
    idx = mode == 2 ? p[0] : be16(p);
    *cur += mode == 2 ? 1 : 2;
    return gx_mem(g_gx.cp[0xA0u + arr] + idx * g_gx.cp[0xB0u + arr], size);
}

static u32 color_size(u32 fmt)
{
    static const u32 k[8] = {2, 3, 4, 2, 3, 4, 4, 4};
    return k[fmt & 7u];
}

/* A colour in one of the six formats into RGBA */
static void color(const u8 *p, u32 fmt, u8 *o)
{
    u32 v;
    switch (fmt) {
    case 0: /* RGB565 */
        v = be16(p);
        o[0] = (u8)((v >> 11 & 31u) << 3 | (v >> 13 & 7u)), o[1] = (u8)((v >> 5 & 63u) << 2 | (v >> 9 & 3u));
        o[2] = (u8)((v & 31u) << 3 | (v >> 2 & 7u)), o[3] = 255;
        break;
    case 1: case 2: /* RGB888, RGB888x */
        o[0] = p[0], o[1] = p[1], o[2] = p[2], o[3] = 255;
        break;
    case 3: /* RGBA4444 */
        v = be16(p);
        o[0] = (u8)((v >> 12 & 15u) * 17u), o[1] = (u8)((v >> 8 & 15u) * 17u), o[2] = (u8)((v >> 4 & 15u) * 17u);
        o[3] = (u8)((v & 15u) * 17u);
        break;
    case 4: /* RGBA6666 */
        v = (u32)p[0] << 16 | (u32)p[1] << 8 | p[2];
        for (int i = 0; i < 4; i++) {
            u32 c = v >> (18 - 6 * i) & 63u;
            o[i] = (u8)(c << 2 | c >> 4);
        }
        break;
    default: /* RGBA8888 */
        o[0] = p[0], o[1] = p[1], o[2] = p[2], o[3] = p[3];
        break;
    }
}

/* Each texture coordinate's VAT word (0 A, 1 B, 2 C) and bit positions of its element count, format and shift */
static const struct { u8 which, cnt, fmt, frac; } k_tex[8] = {{0, 21, 22, 25}, {1, 0, 1, 4}, {1, 9, 10, 13}, {1, 18, 19, 22},
                                                             {1, 27, 28, 0}, {2, 5, 6, 9}, {2, 14, 15, 18}, {2, 23, 24, 27}};

/* Normals are fixed point with a sign bit's worth less range unsigned: U8 / 128, S8 / 64, U16 / 32768, S16 / 16384 */
static const f32 k_nscale[4] = {0.0078125f, 0.015625f, 0.000030517578125f, 0.00006103515625f};

void gx_vtx_decode(u32 vat, u32 count, const u8 *data, GxIn *in)
{
    u32 lo = g_gx.cp[0x50], hi = g_gx.cp[0x60], va[3], mia = g_gx.xf[0x1018], mib = g_gx.xf[0x1019];
    u32 pfmt, pcnt, nfmt, nmode = lo >> 11 & 3u, nbt, n3;
    f32 pscale, tscale[8], nscale;
    const u8 *cur = data;
    va[0] = g_gx.cp[0x70 + (vat & 7u)], va[1] = g_gx.cp[0x80 + (vat & 7u)], va[2] = g_gx.cp[0x90 + (vat & 7u)];
    pfmt = va[0] >> 1 & 7u, pcnt = va[0] & 1u ? 3u : 2u;
    pscale = 1.0f / (f32)(1u << (va[0] >> 4 & 31u));
    nfmt = va[0] >> 10 & 7u, nbt = va[0] >> 9 & 1u, n3 = va[0] >> 31;
    nscale = nfmt < 4u ? k_nscale[nfmt] : 1.0f;
    for (u32 t = 0; t < 8; t++) tscale[t] = 1.0f / (f32)(1u << (va[k_tex[t].which] >> k_tex[t].frac & 31u));
    for (u32 v = 0; v < count; v++) {
        GxIn *o = &in[v];
        const u8 *p;
        memset(o, 0, sizeof *o);
        o->pnmtx = (u8)(mia & 63u);
        for (u32 t = 0; t < 8; t++) o->texmtx[t] = (u8)((t < 4 ? mia >> (6 + 6 * t) : mib >> (6 * (t - 4))) & 63u);
        if (lo & 1u) o->pnmtx = *cur++ & 63u;
        for (u32 t = 0; t < 8; t++)
            if (lo >> (1 + t) & 1u) o->texmtx[t] = *cur++ & 63u;
        if (lo >> 9 & 3u) { /* position */
            u32 cs = comp_size(pfmt);
            if ((p = attr_ptr(lo >> 9 & 3u, &cur, 0, pcnt * cs)) != NULL)
                for (u32 i = 0; i < pcnt; i++) o->pos[i] = comp(p + i * cs, pfmt, pscale);
        }
        if (nmode) { /* normal: with binormal and tangent nine components, by one index or (n3) one index each */
            u32 cs = comp_size(nfmt), n = nbt ? 3u : 1u;
            const u8 *vec[3] = {NULL, NULL, NULL};
            if (nmode == 1 || !(nbt && n3)) {
                if ((p = attr_ptr(nmode, &cur, 1, 3u * n * cs)) != NULL)
                    for (u32 k = 0; k < n; k++) vec[k] = p + 3u * k * cs;
            } else
                for (u32 k = 0; k < 3; k++) /* the k-th vector of the k-th index's element */
                    if ((p = attr_ptr(nmode, &cur, 1, 3u * (k + 1u) * cs)) != NULL) vec[k] = p + 3u * k * cs;
            if (vec[0]) {
                for (u32 i = 0; i < 3; i++) o->nrm[i] = comp(vec[0] + i * cs, nfmt, nscale);
                o->has |= 1u;
            }
            if (vec[1] && vec[2]) {
                for (u32 k = 0; k < 2; k++)
                    for (u32 i = 0; i < 3; i++) o->nbt[k][i] = comp(vec[k + 1] + i * cs, nfmt, nscale);
                o->has |= 8u;
            }
        }
        for (u32 c = 0; c < 2; c++) {
            u32 mode = lo >> (13 + 2 * c) & 3u, fmt = va[0] >> (14 + 4 * c) & 7u;
            if (!mode) continue;
            if ((p = attr_ptr(mode, &cur, 2 + c, color_size(fmt))) != NULL) {
                color(p, fmt, o->col[c]);
                o->has |= (u8)(2u << c);
            }
        }
        for (u32 t = 0; t < 8; t++) {
            u32 mode = hi >> (2 * t) & 3u, w = va[k_tex[t].which], fmt = w >> k_tex[t].fmt & 7u, n = (w >> k_tex[t].cnt & 1u) + 1u;
            u32 cs = comp_size(fmt);
            if (!mode) continue;
            if ((p = attr_ptr(mode, &cur, 4 + t, n * cs)) != NULL) {
                for (u32 i = 0; i < n; i++) o->tex[t][i] = comp(p + i * cs, fmt, tscale[t]);
                o->has_tex |= (u8)(1u << t);
            }
        }
    }
}
