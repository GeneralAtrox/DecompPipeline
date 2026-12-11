/* GameCube texture formats into RGBA8, and TMEM's palettes. Every format is stored in tiles (blocks) of 32 bytes, left to
 * right then top to bottom, each tile's texels row by row: I4 and C4 8x8, I8, IA4 and C8 8x4, IA8, RGB565, RGB5A3 and
 * C14X2 4x4, RGBA8 4x4 in 64 bytes (alpha-red pairs, then green-blue), CMPR 8x8 as four DXT1-like 4x4 parts with
 * big-endian colours. Palettes (C4, C8, C14X2) are loaded into TMEM by BP 0x64/0x65 and named per map by its SETTLUT
 * register: entries of 16 bits in IA8, RGB565 or RGB5A3.
 *
 * Nearest existing: targets/xbox360_ppc/port/runtime/xb_format.h (the Xbox 360's formats, a different set and tiling). */
#include <string.h>
#include "gc_gx_fcap.h"

static u8 s_tmem[GX_TMEM_SIZE];
static u32 s_tlut_loads, s_tlut_gen = 1;

static u32 be16(const u8 *p) { return (u32)p[0] << 8 | p[1]; }

void gx_tmem_bp(u32 reg, u32 val)
{
    if (reg == 0x65u) { /* load: count of 32-byte lines (bits 10..20) to TMEM offset (bits 0..9) x 512 from BP 0x64's address */
        u32 src = (g_gx.bp[0x64] & 0x1FFFFFu) << 5 & 0x1FFFFFFu, dst = (val & 0x3FFu) << 9, n = (val >> 10 & 0x7FFu) * 32u;
        const u8 *p;
        if (dst + n > GX_TMEM_SIZE) n = GX_TMEM_SIZE - dst;
        if ((p = gx_mem(src, n)) != NULL && memcmp(s_tmem + dst, p, n)) { /* changed bytes: indexed textures look again */
            memcpy(s_tmem + dst, p, n);
            s_tlut_gen++;
        }
        s_tlut_loads++;
    }
}

const u8 *gx_tmem(u32 offset) { return s_tmem + (offset & (GX_TMEM_SIZE - 1u) & ~1u); }

static const struct { u8 bw, bh, bits; } k_fmt[16] = {
    {8, 8, 4}, {8, 4, 8}, {8, 4, 8}, {4, 4, 16}, {4, 4, 16}, {4, 4, 16}, {4, 4, 32}, {0, 0, 0},
    {8, 8, 4}, {8, 4, 8}, {4, 4, 16}, {0, 0, 0}, {0, 0, 0}, {0, 0, 0}, {8, 8, 4}, {0, 0, 0}};

u32 gx_tex_bytes(u32 fmt, u32 w, u32 h)
{
    u32 bw = k_fmt[fmt & 15u].bw, bh = k_fmt[fmt & 15u].bh;
    if (!bw) return 0;
    return ((w + bw - 1u) / bw) * ((h + bh - 1u) / bh) * (fmt == 6u ? 64u : 32u);
}

static void put(u8 *o, u32 r, u32 g, u32 b, u32 a) { o[0] = (u8)r, o[1] = (u8)g, o[2] = (u8)b, o[3] = (u8)a; }

/* 5-, 6- and 3-bit channels widened by bit replication, as the texture unit does */
static u32 x5(u32 v) { v &= 31u; return v << 3 | v >> 2; }
static u32 x6(u32 v) { v &= 63u; return v << 2 | v >> 4; }
static u32 x3(u32 v) { v &= 7u; return v << 5 | v << 2 | v >> 1; }

/* A 16-bit value in RGB565 (0), RGB5A3 (1) or IA8 (2: alpha high, intensity low) */
static void c16(u8 *o, u32 v, u32 kind)
{
    if (kind == 0) put(o, x5(v >> 11), x6(v >> 5), x5(v), 255);
    else if (kind == 1) {
        if (v & 0x8000u) put(o, x5(v >> 10), x5(v >> 5), x5(v), 255);
        else put(o, (v >> 8 & 15u) * 17u, (v >> 4 & 15u) * 17u, (v & 15u) * 17u, x3(v >> 12));
    } else put(o, v & 0xFFu, v & 0xFFu, v & 0xFFu, v >> 8);
}

/* A palette entry: SETTLUT's format 0 IA8, 1 RGB565, 2 RGB5A3 */
static void pal(u8 *o, const u8 *tlut, u32 idx, u32 tf)
{
    static const u32 kind[4] = {2, 0, 1, 1};
    c16(o, tlut ? be16(tlut + 2u * (idx & 0x3FFFu)) : 0u, kind[tf & 3u]);
}

/* One texel of a 4-, 8- or 16-bit format from its value */
static void texel(u8 *o, u32 fmt, u32 v, const u8 *tlut, u32 tf)
{
    u32 i;
    switch (fmt) {
    case 0: i = v * 17u; put(o, i, i, i, i); break;
    case 1: put(o, v, v, v, v); break;
    case 2: i = (v & 15u) * 17u; put(o, i, i, i, (v >> 4) * 17u); break;
    case 3: c16(o, v, 2); break;
    case 4: c16(o, v, 0); break;
    case 5: c16(o, v, 1); break;
    default: pal(o, tlut, v, tf); break; /* C4, C8, C14X2 */
    }
}

/* CMPR: one 4x4 part (8 bytes) at texel (x0, y0) */
static void cmpr_part(u8 *rgba, const u8 *p, u32 x0, u32 y0, u32 w, u32 h)
{
    u8 c[4][4];
    u32 a = be16(p), b = be16(p + 2);
    c16(c[0], a, 0), c16(c[1], b, 0);
    for (int k = 0; k < 3; k++) {
        if (a > b) {
            c[2][k] = (u8)((5u * c[0][k] + 3u * c[1][k]) >> 3); /* GX's 5:3 weights, not DXT1's thirds */
            c[3][k] = (u8)((3u * c[0][k] + 5u * c[1][k]) >> 3);
        } else {
            c[2][k] = (u8)((c[0][k] + c[1][k]) / 2u);
            c[3][k] = c[2][k];
        }
    }
    c[2][3] = 255, c[3][3] = (u8)(a > b ? 255 : 0);
    for (u32 y = 0; y < 4; y++)
        for (u32 x = 0; x < 4; x++) {
            u32 tx = x0 + x, ty = y0 + y, sel = p[4 + y] >> (6 - 2 * x) & 3u;
            if (tx < w && ty < h) memcpy(rgba + 4u * (ty * w + tx), c[sel], 4);
        }
}

int gx_tex_decode(u8 *rgba, const u8 *src, u32 fmt, u32 w, u32 h, const u8 *tlut, u32 tlut_fmt)
{
    u32 bw = k_fmt[fmt & 15u].bw, bh = k_fmt[fmt & 15u].bh, bits = k_fmt[fmt & 15u].bits;
    const u8 *p = src;
    if (!bw) return 0;
    for (u32 by = 0; by < h; by += bh)
        for (u32 bx = 0; bx < w; bx += bw) {
            if (fmt == 14u) { /* CMPR: four parts, top-left, top-right, bottom-left, bottom-right */
                for (u32 k = 0; k < 4; k++) cmpr_part(rgba, p + 8u * k, bx + (k & 1u) * 4u, by + (k >> 1) * 4u, w, h);
                p += 32;
                continue;
            }
            for (u32 i = 0; i < bw * bh; i++) {
                u32 tx = bx + i % bw, ty = by + i / bw, v;
                u8 *o = rgba + 4u * (ty * w + tx);
                if (bits == 32) { /* RGBA8: alpha-red pairs, then green-blue pairs 32 bytes on */
                    if (tx < w && ty < h) put(o, p[2 * i + 1], p[32 + 2 * i], p[33 + 2 * i], p[2 * i]);
                    continue;
                }
                v = bits == 4 ? (u32)(p[i / 2] >> ((i & 1u) ? 0 : 4) & 15u) : bits == 8 ? p[i] : be16(p + 2 * i);
                if (tx < w && ty < h) texel(o, fmt, v, tlut, tlut_fmt);
            }
            p += bits == 32 ? 64 : 32;
        }
    return 1;
}

void gx_tmem_load(u32 offset, const u8 *data, u32 size)
{
    memcpy(s_tmem + offset, data, size);
    s_tlut_gen++;
    gx_tex_invalidate();
}

u32 gx_tlut_loads(void) { return s_tlut_loads; }
u32 gx_tlut_gen(void) { return s_tlut_gen; }
