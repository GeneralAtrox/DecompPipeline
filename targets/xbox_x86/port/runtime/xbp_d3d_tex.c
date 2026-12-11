/* D3D8's textures on the host (xbp_d3d.h): a texture's level 0 decoded from guest memory into a host texture, found
 * again by its Data, Format and Size words and its bytes' hash (checked once a frame, so a texture the title rewrites
 * is decoded again). Swizzled formats are read through the NV2A's Morton order, DXT1/3/5 go up as BC1/2/3, palette
 * textures through the stage's palette. A format not decoded here draws untextured (counted).
 *
 * Nearest existing: targets/gamecube_ppc/port/runtime/gc_gx_texcache.c (the GameCube's texture cache, its formats). */
#include <windows.h>
#include <stdlib.h>
#include <string.h>
#include "xbp_d3d.h"
#include "present.h"

#define TEX_CACHE 2048u

typedef struct TexEnt {
    u32 data, fmt, size, pal, frame;
    u64 hash;
    ID3D11Texture2D *tex;
    ID3D11ShaderResourceView *srv;
} TexEnt;

static TexEnt s_cache[TEX_CACHE];
static u32 s_sx[4096], s_sy[4096], s_decoded;
static u8 *s_rgba;
static size_t s_rgba_cap;

void xbp_tex_new_frame(void) {}

u32 xbp_tex_bytes(const XbpTexInfo *t)
{
    if (t->dxt) return ((t->w + 3u) / 4u) * ((t->h + 3u) / 4u) * (t->dxt == 1 ? 8u : 16u);
    return t->swizzled ? t->w * t->h * t->bpp / 8u : t->pitch * t->h;
}

static u64 hash_bytes(const u8 *p, size_t n, u64 h)
{
    size_t i = 0;
    for (; i + 8u <= n; i += 8u) {
        u64 v;
        memcpy(&v, p + i, 8);
        h = (h ^ v) * 0x100000001B3ull;
    }
    for (; i < n; i++) h = (h ^ p[i]) * 0x100000001B3ull;
    return h;
}

static u32 cache_index(u32 data, u32 format, u32 size, u32 palette)
{
    u32 key = data ^ (format * 0x9E3779B1u) ^ (size * 0x85EBCA77u) ^ (palette * 0xC2B2AE3Du);
    key ^= key >> 16;
    key *= 0x7FEB352Du;
    key ^= key >> 15;
    return key % TEX_CACHE;
}

/* The NV2A's swizzle: x and y bits interleaved, x first, the larger side's bits on top */
static void swizzle_tables(u32 w, u32 h)
{
    u32 mx = 0, my = 0, bit = 1, mb = 1;
    for (int done = 0; !done; bit <<= 1) {
        done = 1;
        if (bit < w) mx |= mb, mb <<= 1, done = 0;
        if (bit < h) my |= mb, mb <<= 1, done = 0;
    }
    for (u32 v = 0; v < w; v++) {
        u32 o = 0, k = v;
        for (u32 m = 1; m && k; m <<= 1)
            if (mx & m) o |= (k & 1u) ? m : 0, k >>= 1;
        s_sx[v] = o;
    }
    for (u32 v = 0; v < h; v++) {
        u32 o = 0, k = v;
        for (u32 m = 1; m && k; m <<= 1)
            if (my & m) o |= (k & 1u) ? m : 0, k >>= 1;
        s_sy[v] = o;
    }
}

static u32 expand(u32 v, u32 bits) { return bits >= 8u ? v : (v << (8u - bits)) | (v >> (2u * bits - 8u)); }

#include "xbp_d3d_bc.h"

static void decode_blocks(const XbpTexInfo *t, const u8 *src, u8 *out)
{
    u32 bytes = t->dxt == 1u ? 8u : 16u, pitch = t->w * 4u;
    for (u32 y = 0; y < t->h; y += 4u) {
        for (u32 x = 0; x < t->w; x += 4u, src += bytes) {
            u32 w = t->w - x, h = t->h - y;
            bc_block(src, t->dxt, out + y * pitch + x * 4u, pitch, w < 4u ? w : 4u, h < 4u ? h : 4u);
        }
    }
}

/* One texel as ARGB; ok cleared for a format not decoded */
static u32 texel(u32 code, const u8 *p, const u32 *pal, int *ok)
{
    u32 v = p[0], a, r, g, b;
    switch (code) {
    case 0x00: case 0x13: return 0xFF000000u | v * 0x010101u;
    case 0x01: case 0x1B: return v * 0x01010101u;
    case 0x19: case 0x1F: return v << 24 | 0xFFFFFFu;
    case 0x0B: return pal ? pal[v] : 0xFFFFFFFFu;
    default: break;
    }
    if (code == 0x06 || code == 0x12 || code == 0x07 || code == 0x1E || code == 0x3A || code == 0x3F || code == 0x3B ||
        code == 0x40 || code == 0x3C || code == 0x41) {
        memcpy(&v, p, 4);
        if (code == 0x07 || code == 0x1E) return v | 0xFF000000u;
        if (code == 0x3A || code == 0x3F) return (v & 0xFF00FF00u) | (v >> 16 & 255u) | (v & 255u) << 16;
        if (code == 0x3B || code == 0x40) return (v & 255u) << 24 | (v >> 8 & 255u) << 16 | (v >> 16 & 255u) << 8 | v >> 24;
        if (code == 0x3C || code == 0x41) return (v & 255u) << 24 | v >> 8;
        return v;
    }
    v = (u32)p[0] | (u32)p[1] << 8;
    switch (code) {
    case 0x28: return 0xFF000000u | v;
    case 0x1A: case 0x20: return (v >> 8) << 24 | (v & 255u) * 0x010101u;
    case 0x02: case 0x10: case 0x03: case 0x1C:
        a = (code == 0x02 || code == 0x10) ? ((v >> 15) ? 255u : 0) : 255u;
        r = expand(v >> 10 & 31u, 5), g = expand(v >> 5 & 31u, 5), b = expand(v & 31u, 5);
        return a << 24 | r << 16 | g << 8 | b;
    case 0x04: case 0x1D:
        return (v >> 12) * 0x11u << 24 | (v >> 8 & 15u) * 0x11u << 16 | (v >> 4 & 15u) * 0x11u << 8 | (v & 15u) * 0x11u;
    case 0x05: case 0x11:
        return 0xFF000000u | expand(v >> 11, 5) << 16 | expand(v >> 5 & 63u, 6) << 8 | expand(v & 31u, 5);
    default: *ok = 0; return 0xFFFFFFFFu;
    }
}

static ID3D11ShaderResourceView *upload(TexEnt *e, const XbpTexInfo *t, const u8 *src, const u32 *pal)
{
    D3D11_TEXTURE2D_DESC d;
    D3D11_SUBRESOURCE_DATA sd;
    size_t need = (size_t)t->w * t->h * 4u;
    int ok = 1;
    memset(&d, 0, sizeof d);
    d.Width = t->w, d.Height = t->h, d.MipLevels = 1, d.ArraySize = 1, d.SampleDesc.Count = 1, d.Usage = D3D11_USAGE_IMMUTABLE;
    d.BindFlags = D3D11_BIND_SHADER_RESOURCE;
    if (t->dxt && !(t->w & 3u) && !(t->h & 3u)) {
        d.Format = t->dxt == 1 ? DXGI_FORMAT_BC1_UNORM : t->dxt == 3 ? DXGI_FORMAT_BC2_UNORM : DXGI_FORMAT_BC3_UNORM;
        sd.pSysMem = src, sd.SysMemPitch = (t->w / 4u) * (t->dxt == 1u ? 8u : 16u), sd.SysMemSlicePitch = 0;
    } else if ((t->fmt == 0x12u || t->fmt == 0x1Eu) && t->pitch >= t->w * 4u) {
        d.Format = t->fmt == 0x12u ? DXGI_FORMAT_B8G8R8A8_UNORM : DXGI_FORMAT_B8G8R8X8_UNORM;
        sd.pSysMem = src, sd.SysMemPitch = t->pitch, sd.SysMemSlicePitch = 0;
    } else {
        u32 bpp = t->bpp / 8u;
        if (need > s_rgba_cap) {
            free(s_rgba);
            if (!(s_rgba = (u8 *)malloc(need))) return s_rgba_cap = 0, NULL;
            s_rgba_cap = need;
        }
        if (t->dxt) decode_blocks(t, src, s_rgba);
        if (t->swizzled) swizzle_tables(t->w, t->h);
        for (u32 y = 0; !t->dxt && y < t->h && ok; y++) {
            for (u32 x = 0; x < t->w && ok; x++) {
                const u8 *p = src + (t->swizzled ? (size_t)(s_sx[x] | s_sy[y]) * bpp : (size_t)y * t->pitch + (size_t)x * bpp);
                u32 v = texel(t->fmt, p, pal, &ok);
                u8 *o = s_rgba + ((size_t)y * t->w + x) * 4u;
                o[0] = (u8)(v >> 16), o[1] = (u8)(v >> 8), o[2] = (u8)v, o[3] = (u8)(v >> 24);
            }
        }
        if (!ok) return NULL;
        d.Format = DXGI_FORMAT_R8G8B8A8_UNORM;
        sd.pSysMem = s_rgba, sd.SysMemPitch = t->w * 4u, sd.SysMemSlicePitch = 0;
    }
    if (FAILED(ID3D11Device_CreateTexture2D(g_gfx.dev, &d, &sd, &e->tex))) return NULL;
    if (FAILED(ID3D11Device_CreateShaderResourceView(g_gfx.dev, (ID3D11Resource *)e->tex, NULL, &e->srv))) {
        ID3D11Texture2D_Release(e->tex);
        return NULL;
    }
    s_decoded++;
    return e->srv;
}

void *xbp_tex_srv(u32 res, u32 stage)
{
    XbpTexInfo t;
    TexEnt *e = NULL, *victim = NULL, replacement;
    const u8 *src;
    const u32 *pal = NULL;
    u32 fmtw, sizew, pal_data = 0, bytes, k;
    u64 h;
    if (!res || !xbp_tex_info(res, &t) || t.cube || t.w > 4096u || t.h > 4096u ||
        (!t.swizzled && !t.dxt && t.pitch < t.w * (t.bpp / 8u))) {
        if (res) g_xd.skipped_fmt++;
        return NULL;
    }
    if (!t.data && (res == g_xd.backbuffer || res == g_xd.depth)) return NULL;
    fmtw = rd32(res + 12u), sizew = rd32(res + 16u);
    bytes = xbp_tex_bytes(&t);
    if (!(src = xbp_ram(XBP_KSEG | t.data, bytes))) return NULL;
    if (t.fmt == 0x0B && g_xd.pal[stage & 3u]) {
        pal_data = rd32(g_xd.pal[stage & 3u] + 4u) & XBP_RAM_MASK;
        pal = (const u32 *)xbp_ram(XBP_KSEG | pal_data, 1024u);
    }
    k = cache_index(t.data, fmtw, sizew, pal_data);
    for (u32 i = 0; i < 16u; i++, k = (k + 1u) % TEX_CACHE) {
        TexEnt *c = &s_cache[k];
        if (c->srv && c->data == t.data && c->fmt == fmtw && c->size == sizew && c->pal == pal_data) { e = c; break; }
        if (!c->srv) { victim = c; break; }
        if (!victim || (g_xd.frames - c->frame) > (g_xd.frames - victim->frame)) victim = c;
    }
    if (e && e->frame == g_xd.frames) return e->srv;
    h = hash_bytes(src, bytes, 0xCBF29CE484222325ull);
    if (pal) h = hash_bytes((const u8 *)pal, 1024u, h);
    if (e && e->hash == h) return e->frame = g_xd.frames, e->srv;
    replacement = (TexEnt){t.data, fmtw, sizew, pal_data, g_xd.frames, h, NULL, NULL};
    if (!upload(&replacement, &t, src, pal)) {
        g_xd.skipped_fmt++;
        return NULL;
    }
    if (!e) e = victim;
    if (e->srv) ID3D11ShaderResourceView_Release(e->srv);
    if (e->tex) ID3D11Texture2D_Release(e->tex);
    *e = replacement;
    return e->srv;
}
