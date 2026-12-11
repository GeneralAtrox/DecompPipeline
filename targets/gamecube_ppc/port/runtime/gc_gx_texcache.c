/* The textures the draws sample, as Direct3D 11 shader resources: each map's BP registers (maps 0..3 at 0x80.., 4..7 at
 * 0xa0..: MODE0 +0x00, IMAGE0 +0x08 (size, format), IMAGE3 +0x14 (address / 32), TLUT +0x18) name a texture in guest
 * memory, decoded once (gc_gx_tex.c) and kept by address, format, size and palette. A kept texture is checked against
 * memory (a hash of its bytes and its palette's) the first time it is used in a frame, and after BP 0x66 says texture
 * memory changed. Only the top level is decoded (no mipmaps).
 *
 * An EFB copy to a texture (gc_gx_d3d.c) is kept by its destination address as a GPU copy of the EFB's rectangle: a
 * later draw naming that address samples it, until the guest bytes there change (the game loaded something else): its
 * first 64 bytes are checked at every use, and the whole of what the copy would have written (its size in the copy's
 * format) once a frame, so art loaded over a copy whose first tiles are blank, as the copy's old bytes were, is seen. A
 * copy's tile rows are BP 0x4D's stride apart. Flipper writes a copy into memory; here the bytes under it are kept at
 * copy time, and the copy is written back (efb_writeback, in its format's tiles by gx_efb_encode) only into the
 * 32-byte tiles the game has not stored to since (dirty: every store and device write into a page under a kept copy
 * marks its tiles, gx_tex_efb_dirty; a store of the bytes already there is still the game's), when memory under it is read as a texture: the game replaced some of
 * its tiles, a texture of another size names its address, or a new copy or eviction covers it. Then memory holds what
 * the hardware's would (the copy's tiles and the game's own) and is decoded as any texture. A texture inside a copy at
 * another address is read from memory as it was (as with Dolphin's copies kept as textures only). Its
 * copy format (BP 0x52) is kept as a view the TEV shader applies when it samples the copy (gx_tex_views): an R8 copy
 * read as I8 is its red in every channel, an intensity copy (BP 0x52 bits 15 and 16) its luma, as the hardware's converted
 * bytes would be; the EFB's format when copied (BP 0x43) is kept too: without alpha the copy's alpha is 255, RGBA6 and
 * RGB565 keep their precision (gx_tex_prec). An indexed texture checked this frame is checked again when a TLUT load
 * changed TMEM (gx_tlut_gen), so a palette replaced mid-frame is never sampled stale.
 *
 * Nearest existing: targets/xbox360_ppc/port/runtime/xb_d3d_tex.h (the Xbox 360's texture cache, by fetch constant). */
#include <windows.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "gc_gx.h"
#include "base.h"
#include "present.h"
#include "gc_gx_fcap.h"

#ifdef GC_REPLAY_TESTS
#define GX_PLANT(n) (gx_replay_plant == (n)) /* plant 6: a copy written back over the game's own tiles */
#else
#define GX_PLANT(n) 0
#endif
#define SLOTS 4096u
#define EFB_SLOTS 64u
typedef struct Tex {
    u32 addr, fmt, w, h, tlut, used, tgen;
    u32 checked; /* the frame (and invalidation) it was last checked in */
    u64 hash, phash; /* image and palette bytes */
    ID3D11Texture2D *tex;
    ID3D11ShaderResourceView *srv;
} Tex;
typedef struct EfbTex {
    u32 addr, w, h, view; /* view: copy_view, and bits 4..5 the EFB's format (gx_tex_prec) */
    u32 real; /* the copy's texture format (BP 0x52 bits 3..6 decoded) */
    u64 sig; /* the guest bytes at addr when copied: the first 64 */
    u64 full; /* and the whole footprint, n bytes (0: not known, a copy restored from a pack) */
    u32 n, checked; /* checked: the frame full was last compared in */
    u32 seg, row, rows, half, gen; /* a tile row's bytes, the stride between rows (0: not known), rows, scaled down */
    u32 ctl;  /* BP 0x52 */
    u8 *dirty; /* a bit per 32-byte tile of its rows the game stored to since; NULL: not known (a pack's) */
    u32 pg0, pg1; /* the MEM1 pages it is counted on in gc_efb_pages (pg1 0: none) */
    ID3D11Texture2D *tex;
    ID3D11ShaderResourceView *srv;
} EfbTex;

static Tex s_tex[SLOTS];
static EfbTex s_efb[EFB_SLOTS];
u16 gc_efb_pages[GC_MEM1_SIZE >> 12];
static u32 s_frame = 1, s_efb_stale, s_efb_written;
static u32 s_count, s_epoch = 1, s_decodes, s_rehash, s_bad_fmt, s_bad_mem, s_efb_used, s_efb_made, s_flushes;
static ID3D11SamplerState *s_samp[256];
static u8 *s_rgba;
u32 gx_tex_views, gx_tex_prec;

/* BP 0x52's copy format (bits 3..6, the real format t / 2 + (t & 1) * 8; bit 15 intensity) as a view of the colour copy:
 * 0 as copied, 1 R, 2 G, 3 B, 4 A in every channel, 5 R with A, 6 luma, 7 luma with A, 8 G with R as alpha, 9 B with G */
static u32 copy_view(u32 ctl)
{
    static const u8 k_color[16] = {1, 1, 5, 5, 0, 0, 0, 4, 1, 2, 3, 8, 9, 0, 0, 0};
    u32 t = ctl >> 3 & 15u, real = t / 2u + (t & 1u) * 8u;
    static const u8 k_prec[8] = {1, 2, 3, 1, 1, 1, 1, 1}; /* BP 0x43: RGB8, RGBA6, RGB565, Z24, ... */
    u32 prec = (u32)k_prec[g_gx.bp[0x43] & 7u] << 4;
    if ((ctl >> 15 & 1u) && (ctl >> 16 & 1u)) return prec | (real == 2u || real == 3u ? 7u : 6u); /* IA4, IA8; I4, I8 */
    return prec | k_color[real];
}

static u64 hash(const u8 *p, u32 n)
{
    u64 h = 0xCBF29CE484222325ull, w;
    u32 i = 0;
    for (; i + 8u <= n; i += 8u) {
        memcpy(&w, p + i, 8);
        h = (h ^ w) * 0x100000001B3ull;
        h ^= h >> 29;
    }
    for (; i < n; i++) h = (h ^ p[i]) * 0x100000001B3ull;
    return h;
}

static void release(ID3D11Texture2D **t, ID3D11ShaderResourceView **s)
{
    if (*s) ID3D11ShaderResourceView_Release(*s);
    if (*t) ID3D11Texture2D_Release(*t);
    *s = NULL, *t = NULL;
}

static void flush(void)
{
    for (u32 i = 0; i < SLOTS; i++) release(&s_tex[i].tex, &s_tex[i].srv);
    memset(s_tex, 0, sizeof s_tex);
    s_count = 0;
    s_flushes++;
}

void gx_tex_invalidate(void) { s_epoch++; }
void gx_tex_new_frame(void) { s_epoch++, s_frame++; }

static int make_usage(ID3D11Texture2D **t, ID3D11ShaderResourceView **s, u32 w, u32 h, const u8 *rgba, int rw)
{
    D3D11_TEXTURE2D_DESC d;
    D3D11_SUBRESOURCE_DATA sd;
    memset(&d, 0, sizeof d);
    d.Width = w, d.Height = h, d.MipLevels = 1, d.ArraySize = 1, d.Format = DXGI_FORMAT_R8G8B8A8_UNORM;
    d.SampleDesc.Count = 1, d.Usage = rgba && !rw ? D3D11_USAGE_IMMUTABLE : D3D11_USAGE_DEFAULT;
    d.BindFlags = D3D11_BIND_SHADER_RESOURCE;
    sd.pSysMem = rgba, sd.SysMemPitch = 4u * w, sd.SysMemSlicePitch = 0;
    if (FAILED(ID3D11Device_CreateTexture2D(g_gfx.dev, &d, rgba ? &sd : NULL, t))) return 0;
    if (FAILED(ID3D11Device_CreateShaderResourceView(g_gfx.dev, (ID3D11Resource *)*t, NULL, s))) {
        ID3D11Texture2D_Release(*t), *t = NULL;
        return 0;
    }
    return 1;
}

static int make(ID3D11Texture2D **t, ID3D11ShaderResourceView **s, u32 w, u32 h, const u8 *rgba)
{
    return make_usage(t, s, w, h, rgba, 0);
}

/* A sampler for MODE0's low byte: wrap s (bits 0..1), wrap t (2..3), magnification linear (4), minification linear (7) */
static ID3D11SamplerState *sampler(u32 mode0)
{
    static const D3D11_TEXTURE_ADDRESS_MODE wrap[4] = {D3D11_TEXTURE_ADDRESS_CLAMP, D3D11_TEXTURE_ADDRESS_WRAP,
                                                       D3D11_TEXTURE_ADDRESS_MIRROR, D3D11_TEXTURE_ADDRESS_WRAP};
    u32 k = mode0 & 0xFFu;
    if (!s_samp[k]) {
        D3D11_SAMPLER_DESC d;
        int mag = k >> 4 & 1u, min = k >> 7 & 1u;
        memset(&d, 0, sizeof d);
        d.Filter = mag ? (min ? D3D11_FILTER_MIN_MAG_MIP_LINEAR : D3D11_FILTER_MIN_POINT_MAG_LINEAR_MIP_POINT)
                       : (min ? D3D11_FILTER_MIN_LINEAR_MAG_MIP_POINT : D3D11_FILTER_MIN_MAG_MIP_POINT);
        d.AddressU = wrap[k & 3u], d.AddressV = wrap[k >> 2 & 3u], d.AddressW = D3D11_TEXTURE_ADDRESS_CLAMP;
        d.MaxLOD = D3D11_FLOAT32_MAX, d.ComparisonFunc = D3D11_COMPARISON_NEVER;
        ID3D11Device_CreateSamplerState(g_gfx.dev, &d, &s_samp[k]);
    }
    return s_samp[k];
}

static EfbTex *efb_find(u32 addr)
{
    for (u32 i = 0; i < EFB_SLOTS; i++)
        if (s_efb[i].srv && s_efb[i].addr == addr) return &s_efb[i];
    return NULL;
}

static u64 efb_sig(u32 addr)
{
    const u8 *p = gx_mem(addr, 64);
    return p ? hash(p, 64) : 0;
}

/* The tile rows a copy of w x h writes in its format (BP 0x52 bits 3..6; 4, 8, 16 or 32 bits a texel, in that size's
 * tiles), BP 0x4D's stride apart (in 32-byte lines) */
static void efb_layout(EfbTex *e, u32 ctl, u32 w, u32 h)
{
    static const u8 k_tile_fmt[16] = {0, 1, 1, 3, 3, 3, 6, 1, 1, 1, 1, 3, 3, 1, 1, 1}; /* as I4, I8, IA8 or RGBA8 */
    u32 t = ctl >> 3 & 15u, real = t / 2u + (t & 1u) * 8u, f = k_tile_fmt[real], stride = (g_gx.bp[0x4D] & 0x3FFu) << 5;
    e->half = ctl >> 9 & 1u;
    if (e->half) w = (w + 1u) / 2u, h = (h + 1u) / 2u;
    e->seg = gx_tex_bytes(f, w, 1u), e->n = gx_tex_bytes(f, w, h), e->rows = e->seg ? e->n / e->seg : 0;
    e->row = stride >= e->seg ? stride : e->seg;
}

/* The copy's own bytes in guest memory: its tile rows, each seg bytes, row apart */
static u64 efb_full(const EfbTex *e)
{
    u64 h = 0;
    for (u32 r = 0; r < e->rows; r++) {
        const u8 *p = gx_mem(e->addr + r * e->row, e->seg);
        if (!p) return 0;
        h = h * 0x9E3779B97F4A7C15ull ^ hash(p, e->seg);
    }
    return h;
}

static u32 efb_end(const EfbTex *e) { return e->addr + (e->rows ? (e->rows - 1u) * e->row + e->seg : 64u); }

static void efb_untrack(EfbTex *e)
{
    for (u32 p = e->pg0; p < e->pg1; p++) gc_efb_pages[p]--;
    free(e->dirty);
    e->dirty = NULL, e->pg0 = e->pg1 = 0;
}

/* The copy written into guest memory in its format (gx_efb_encode), in the 32-byte tiles still as they were when it was
 * copied (the game's own writes since are kept), then dropped: memory is the texture from now on */
static void efb_writeback(EfbTex *e, const char *why)
{
    u8 *px = e->dirty && e->tex ? gx_read_pixels(e->tex, 0, 0, e->w, e->h) : NULL, *enc = px ? (u8 *)calloc(e->rows, e->seg) : NULL;
    if (enc) {
        gx_efb_encode(enc, e->seg, e->rows, px, e->w, e->h, e->ctl, e->view);
        for (u32 r = 0; r < e->rows; r++) {
            u8 *m = gc_ram(e->addr + r * e->row, e->seg);
            for (u32 b = 0; m && b + 32u <= e->seg; b += 32u)
                if (!(e->dirty[(r * e->seg + b) >> 8] >> ((r * e->seg + b) >> 5 & 7u) & 1u) || GX_PLANT(6)) memcpy(m + b, enc + r * e->seg + b, 32);
        }
        if (s_efb_written++ < 64u) port_log("gx: EFB copy at %08x (%ux%u) written back to memory in frame %u (%s)%c", e->addr, e->w, e->h, gc_gx_frames(), why, 10);
        gx_tex_invalidate();
    }
    free(px), free(enc);
    efb_untrack(e);
    release(&e->tex, &e->srv);
}

/* Every kept copy (but keep) whose tile rows meet [lo, hi) written back */
static void efb_writeback_range(u32 lo, u32 hi, const EfbTex *keep, const char *why)
{
    for (u32 i = 0; i < EFB_SLOTS; i++)
        if (&s_efb[i] != keep && s_efb[i].srv && s_efb[i].dirty && s_efb[i].addr < hi && lo < efb_end(&s_efb[i])) efb_writeback(&s_efb[i], why);
}

/* A new copy: none of its tiles the game's yet, its pages counted so stores there find it */
static void efb_track(EfbTex *e)
{
    u32 end = efb_end(e);
    efb_untrack(e);
    if (!e->rows || e->seg < 32u || !gc_ram(e->addr, 1) || end - 1u >= GC_MEM1_SIZE) return;
    e->dirty = (u8 *)calloc(((size_t)e->rows * e->seg / 32u + 7u) / 8u, 1);
    if (!e->dirty) return;
    e->pg0 = e->addr >> 12, e->pg1 = ((end - 1u) >> 12) + 1u;
    for (u32 p = e->pg0; p < e->pg1; p++) gc_efb_pages[p]++;
}

void gx_tex_efb_dirty(u32 a, u32 n)
{
    for (u32 i = 0; i < EFB_SLOTS; i++) {
        EfbTex *e = &s_efb[i];
        if (!e->dirty || a + n <= e->addr || efb_end(e) <= a) continue;
        for (u32 p = a < e->addr ? e->addr : a; p < a + n; p = (p | 31u) + 1u) {
            u32 r = (p - e->addr) / e->row, b = (p - e->addr) % e->row, t = (r * e->seg + b) >> 5;
            if (r < e->rows && b < e->seg) e->dirty[t >> 3] |= (u8)(1u << (t & 7u));
        }
    }
}

void gx_tex_efb_copy(u32 addr, u32 ctl, void *efb_tex, u32 x, u32 y, u32 w, u32 h)
{
    EfbTex *e = efb_find(addr), probe;
    D3D11_BOX box = {x, y, 0, x + w, y + h, 1};
    if (!w || !h || !g_gfx.dev) return;
    memset(&probe, 0, sizeof probe);
    probe.addr = addr;
    efb_layout(&probe, ctl, w, h); /* what it covers; older copies under it are written first, as they were */
    efb_writeback_range(addr, efb_end(&probe), e && e->n == probe.n && e->row == probe.row ? e : NULL, "a new copy over it");
    if (!e) {
        for (u32 i = 0; i < EFB_SLOTS && !e; i++)
            if (!s_efb[i].srv) e = &s_efb[i];
        if (!e && (e = &s_efb[addr / 32u % EFB_SLOTS])->srv) efb_writeback(e, "evicted"); /* full: one goes */
    }
    if (e->srv && (e->w != w || e->h != h)) release(&e->tex, &e->srv);
    if (!e->srv && !make(&e->tex, &e->srv, w, h, NULL)) return;
    e->addr = addr, e->w = w, e->h = h, e->sig = efb_sig(addr), e->view = copy_view(ctl);
    e->real = (ctl >> 3 & 15u) / 2u + (ctl >> 3 & 1u) * 8u;
    efb_layout(e, ctl, w, h);
    e->ctl = ctl, e->full = efb_full(e), e->checked = s_frame, e->gen++;
    efb_track(e);
    if (gx_trace_on()) port_log("gx: EFB copy %ux%u ctl %06x to %08x in frame %u%c", w, h, ctl, addr, gc_gx_frames(), 10);
    ID3D11DeviceContext_CopySubresourceRegion(g_gfx.ctx, (ID3D11Resource *)e->tex, 0, 0, 0, 0, (ID3D11Resource *)efb_tex, 0, &box);
    s_efb_made++;
}

static u32 map_reg(u32 map, u32 off) { return g_gx.bp[(map < 4u ? 0x80u + map : 0xA0u + map - 4u) + off]; }

ID3D11ShaderResourceView *gx_tex_bind(u32 map, ID3D11SamplerState **samp)
{
    u32 img0 = map_reg(map, 0x08), addr = (map_reg(map, 0x14) & 0xFFFFFFu) << 5, tl = map_reg(map, 0x18);
    u32 w = (img0 & 0x3FFu) + 1u, h = (img0 >> 10 & 0x3FFu) + 1u, fmt = img0 >> 20 & 15u;
    u32 n = gx_tex_bytes(fmt, w, h), pal = fmt == 8u || fmt == 9u || fmt == 10u, tkey = pal ? tl & 0xFFFu : 0u, slot;
    u32 plen = fmt == 8u ? 32u : fmt == 9u ? 512u : 0x8000u, gen = gx_tlut_gen();
    const u8 *src = gx_mem(addr, n), *tlut = pal ? gx_tmem((tl & 0x3FFu) << 9) : NULL;
    EfbTex *e = efb_find(addr);
    Tex *t;
    u64 hs, hp;
    *samp = sampler(map_reg(map, 0));
    if (e) {
        int same = e->sig == efb_sig(addr);
        if (same && e->n && e->checked != s_frame) {
            e->checked = s_frame;
            same = e->full == efb_full(e);
        }
        if (same && (e->half || !e->dirty || (w == e->w && h == e->h))) {
            s_efb_used++;
            gx_tex_views |= (e->view & 15u) << (4u * map);
            gx_tex_prec |= (e->view >> 4 & 3u) << (2u * map);
            return e->srv;
        }
        s_efb_stale += !same; /* the game wrote over some of it, or reads it at another size: memory holds both */
        efb_writeback(e, same ? "read at another size" : "the game wrote over part of it");
    }
    if (!n) return s_bad_fmt++, NULL;
    if (!src) return s_bad_mem++, NULL;
    if (s_count > SLOTS * 3u / 4u) flush();
    slot = (addr >> 5 ^ fmt * 0x9E37u ^ w * 31u ^ h * 131u ^ tkey * 7u) & (SLOTS - 1u);
    for (;; slot = (slot + 1u) & (SLOTS - 1u)) {
        t = &s_tex[slot];
        if (!t->used || (t->addr == addr && t->fmt == fmt && t->w == w && t->h == h && t->tlut == tkey)) break;
    }
    if (t->used && t->checked == s_epoch) {
        if (!pal || t->tgen == gen) return t->srv;
        t->tgen = gen;
        if (hash(tlut, plen) * 31u == t->phash) return t->srv; /* this texture's palette did not change */
    }
    hp = pal ? hash(tlut, plen) * 31u : 0u;
    hs = hash(src, n) ^ hp;
    if (t->used) {
        t->checked = s_epoch, t->tgen = gen, t->phash = hp;
        if (t->hash == hs) return t->srv;
        release(&t->tex, &t->srv);
        s_rehash++;
    } else s_count++;
    if (!s_rgba && (s_rgba = (u8 *)malloc(1024u * 1024u * 4u)) == NULL) return NULL;
    t->used = 1, t->addr = addr, t->fmt = fmt, t->w = w, t->h = h, t->tlut = tkey, t->hash = hs, t->checked = s_epoch;
    t->tgen = gen, t->phash = hp;
    gx_tex_decode(s_rgba, src, fmt, w, h, tlut, tl >> 10 & 3u);
    s_decodes++;
    if (!make(&t->tex, &t->srv, w, h, s_rgba)) return NULL;
    return t->srv;
}

void gx_tex_digest(u32 map, char hex[65])
{
    u32 img = map_reg(map, 8), addr = map_reg(map, 0x14) << 5, tl = map_reg(map, 0x18);
    u32 fmt = img >> 20 & 15u, n = gx_tex_bytes(fmt, (img & 1023u) + 1u, (img >> 10 & 1023u) + 1u);
    EfbTex *e = efb_find(addr);
    const u8 *src = gc_ram(addr, n);
    u8 *owned = NULL;
    if (e) {
        src = owned = gx_read_pixels(e->tex, 0, 0, e->w, e->h);
        n = e->w * e->h * 4u;
    } else if (src && fmt >= 8u && fmt <= 10u) {
        u32 pal = fmt == 8u ? 32u : fmt == 9u ? 512u : 32768u;
        owned = malloc(n + pal);
        if (owned) {
            memcpy(owned, src, n);
            memcpy(owned + n, gx_tmem((tl & 0x3FFu) << 9), pal);
            src = owned;
            n += pal;
        } else gx_fcap_ok = 0;
    }
    if (!gx_sha256(src ? src : (const u8 *)"", src ? n : 0, hex)) {
        gx_fcap_ok = 0;
        strcpy_s(hex, 65, "0000000000000000000000000000000000000000000000000000000000000000");
    }
    free(owned);
}

void gx_tex_pack_save(void)
{
    for (u32 i = 0; i < EFB_SLOTS; i++) {
        EfbTex *e = &s_efb[i];
        u32 header[] = {e->addr, e->w, e->h, e->view, (u32)e->sig, (u32)(e->sig >> 32), i};
        if (e->tex) gx_pack_surface(GX_PACK_EFB_TEXTURE, e->tex, header, _countof(header));
    }
}

int gx_tex_pack_load(const u8 *data, u32 size)
{
    u32 header[7];
    EfbTex *e;
    if (size < sizeof header) return 0;
    memcpy(header, data, sizeof header);
    if (!header[1] || !header[2] || header[1] > GX_EFB_W || header[2] > GX_EFB_H ||
        size - sizeof header != header[1] * header[2] * 4u || (header[3] & 15u) > 9u || header[3] > 0x3Fu) return 0;
    if (header[6] >= EFB_SLOTS || s_efb[header[6]].tex) return 0;
    e = &s_efb[header[6]];
    s_efb_made++;
    e->addr = header[0], e->w = header[1], e->h = header[2], e->view = header[3];
    e->sig = (u64)header[5] << 32 | header[4], e->n = 0, e->full = 0, e->row = 0, e->rows = 0, e->dirty = NULL, e->pg0 = e->pg1 = 0;
    return make(&e->tex, &e->srv, e->w, e->h, data + sizeof header);
}

void gx_tex_report(void)
{
    port_log("gx textures: %u decoded (%u again after a change), %u kept, %u flushes; %u EFB copies kept, %u draws sampled one, %u found overwritten, %u written back; "
             "%u unknown formats, %u outside memory; %u TLUT loads\n",
             s_decodes, s_rehash, s_count, s_flushes, s_efb_made, s_efb_used, s_efb_stale, s_efb_written, s_bad_fmt, s_bad_mem, gx_tlut_loads());
}
