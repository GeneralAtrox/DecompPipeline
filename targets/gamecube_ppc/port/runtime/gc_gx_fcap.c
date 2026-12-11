/* Normalized GX frame records and synchronized EFB/XFB readback.
 * Nearest existing: gc_gx_shot.c - reads a finished XFB without GX state or intermediate targets. */
#include <windows.h>
#include <float.h>
#include <math.h>
#include <stdlib.h>
#include <string.h>
#include "gc_gx_fcap.h"

static u32 s_pass;
static int s_final;
int gx_fcap_ok = 1;

static const char *truth(int value) { return value ? "true" : "false"; }
static const char *const k_cmp[] = {"never", "less", "equal", "lequal", "greater", "nequal", "gequal", "always"};

void gx_fcap_begin(void) { s_pass = 0; s_final = 0; gx_fcap_ok = 1; }

void gx_fcap_skip(u32 prim, u32 count, const char *reason, int expected)
{
    fcap_rec("\"k\":\"skip\",\"pass_id\":%u,\"prim\":%u,\"vtx_count\":%u,\"reason\":\"%s\",\"expected\":%s",
             s_pass, prim, count, reason, truth(expected));
}

void gx_fcap_clear(int all)
{
    u32 ar = g_gx.bp[0x4F], gb = g_gx.bp[0x50];
    fcap_rec("\"k\":\"clear\",\"pass_id\":%u,\"color\":[%u,%u,%u,%u],\"depth24\":%u,\"color_write\":%s,\"depth_write\":%s",
             s_pass, ar & 255u, gb >> 8 & 255u, gb & 255u, ar >> 8 & 255u, g_gx.bp[0x51],
             truth(all || (g_gx.bp[0x41] & 24u)), truth(all || (g_gx.bp[0x40] & 16u)));
}

static u64 words_hash(u64 hash, const u32 *words, u32 n)
{
    for (u32 i = 0; i < n; i++) hash = (hash ^ words[i]) * 0x100000001B3ull;
    return hash;
}

static int uses_indirect(void)
{
    u32 count = (g_gx.bp[0] >> 10 & 15u) + 1u;
    for (u32 i = 0; i < count; i++)
        if (g_gx.bp[0x10u + i] & 0x1FFFFFu) return 1;
    return 0;
}

static const char *unhandled(int indirect, int ztex, int fog_range)
{
    static char json[96];
    if (!(indirect || ztex || fog_range)) return "";
    snprintf(json, sizeof json, ",\"gx_unhandled\":[%s%s%s]", indirect ? "\"indirect TEV\"" : "",
             ztex ? (indirect ? ",\"Z-texture\"" : "\"Z-texture\"") : "",
             fog_range ? (indirect || ztex ? ",\"fog range\"" : "\"fog range\"") : "");
    return json;
}

static u64 program_hash(int indirect, int ztex, int fog_range)
{
    u32 cb[GX_TEV_CB_WORDS];
    gx_tev_constants(cb);
    u64 hash = words_hash(0xCBF29CE484222325ull, cb, 82);
    if (g_gx.bp[0xF1] >> 21) hash = words_hash(hash, g_gx.bp + 0xEE, 5);
    if (fog_range) hash = words_hash(hash, g_gx.bp + 0xE8, 6);
    if (indirect) {
        hash = words_hash(hash, g_gx.bp + 0x06, 26);
        hash = words_hash(hash, g_gx.bp + 0x25, 3);
        hash = (hash ^ (g_gx.bp[0] >> 16 & 7u)) * 0x100000001B3ull;
    }
    if (ztex) hash = words_hash(hash, g_gx.bp + 0xF4, 2);
    return words_hash(hash, g_gx.xf, _countof(g_gx.xf));
}

static double finite_or_zero(double x) { return isfinite(x) ? x : 0; }

static u32 bbox(const GxVtx *v, u32 n, const D3D11_VIEWPORT *vp, double b[4])
{
    u32 bad = 0;
    int any = 0;
    for (u32 i = 0; i < n; i++) {
        const f32 *p = v[i].pos;
        int invalid = !isfinite(p[0]) || !isfinite(p[1]) || !isfinite(p[2]) || !isfinite(p[3]);
        double x, y;
        for (u32 t = 0; t < 8; t++) invalid |= !isfinite(v[i].uv[t][0]) || !isfinite(v[i].uv[t][1]) || !isfinite(v[i].uv[t][2]);
        bad += (u32)invalid;
        if (invalid || p[3] <= 0) continue;
        x = vp->TopLeftX + (1.0 + (double)p[0] / p[3]) * vp->Width * 0.5;
        y = vp->TopLeftY + (1.0 - (double)p[1] / p[3]) * vp->Height * 0.5;
        if (!isfinite(x) || !isfinite(y)) { bad++; continue; }
        if (!any) b[0] = b[2] = x, b[1] = b[3] = y;
        else b[0] = fmin(b[0], x), b[1] = fmin(b[1], y), b[2] = fmax(b[2], x), b[3] = fmax(b[3], y);
        any = 1;
    }
    return bad;
}

static void textures(char *json, size_t cap)
{
    static const char *const fmt[16] = {"i4","i8","ia4","ia8","rgb565","rgb5a3","rgba8","unknown",
                                        "c4","c8","c14x2","unknown","unknown","unknown","cmpr","unknown"};
    static const char *const wrap[] = {"clamp", "repeat", "mirror", "repeat"};
    u32 seen = 0, stages = (g_gx.bp[0] >> 10 & 15u) + 1u;
    size_t at = 0;
    *json = 0;
    for (u32 i = 0; i < stages; i++) {
        u32 order = g_gx.bp[0x28u + i / 2u] >> (i % 2u * 12u), map = order & 7u;
        u32 reg = map < 4u ? 0x80u + map : 0x9Cu + map;
        u32 mode = g_gx.bp[reg], img = g_gx.bp[reg + 8], f = img >> 20 & 15u;
        u32 w = (img & 1023u) + 1u, h = (img >> 10 & 1023u) + 1u;
        char sha[65];
        int n;
        if (!(order & 64u) || (seen & (1u << map))) continue;
        gx_tex_digest(map, sha);
        n = snprintf(json + at, cap - at, "%s{\"slot\":%u,\"fmt\":\"%s\",\"w\":%u,\"h\":%u,\"mips\":1,"
                     "\"wrap\":[\"%s\",\"%s\"],\"filter\":\"%s/%s\",\"sha256\":\"%s\"}",
                     at ? "," : "", map, fmt[f], w, h, wrap[mode & 3u], wrap[mode >> 2 & 3u],
                     mode & 128u ? "linear" : "point", mode & 16u ? "linear" : "point", sha);
        if (n < 0 || (size_t)n >= cap - at) { json[at] = 0; gx_fcap_ok = 0; return; }
        at += (size_t)n;
        seen |= 1u << map;
    }
}

void gx_fcap_draw(u32 prim, u32 count, const GxVtx *v, const D3D11_VIEWPORT *vp, const D3D11_RECT *sc)
{
    static const char *const cull[] = {"none", "back", "front"};
    static const char *const logic[] = {"clear","and","and_reverse","copy","and_inverted","noop","xor","or",
                                        "nor","equiv","invert","or_reverse","copy_inverted","or_inverted","nand","set"};
    static const char *const factors[] = {"zero","one","color","inv_color","src_alpha","inv_src_alpha","dst_alpha","inv_dst_alpha"};
    u32 bm = g_gx.bp[0x41], z = g_gx.bp[0x40], a = g_gx.bp[0xF3], c = g_gx.bp[0] >> 14 & 3u;
    unsigned sf = bm >> 8 & 7u, df = bm >> 5 & 7u, alpha = (g_gx.bp[0x43] & 7u) == 1u;
    const char *op = (bm & 0x801u) == 0x801u ? "reverse_subtract" : "add";
    const char *lo = (bm & 3u) == 2u ? logic[bm >> 12 & 15u] : "disabled";
    double b[4] = {0};
    u32 bad = bbox(v, count, vp, b);
    int indirect = uses_indirect(), ztex = (g_gx.bp[0xF5] >> 2 & 3u) != 0;
    int fog_range = (g_gx.bp[0xF1] >> 21) && (g_gx.bp[0xE8] & 1024u);
    char tex[2300];
    textures(tex, sizeof tex);
    fcap_rec("\"k\":\"draw\",\"pass_id\":%u,\"prim\":%u,\"vtx_count\":%u,\"target\":{\"w\":%u,\"h\":%u,\"fmt\":\"rgba8\"},"
             "\"viewport\":[%.9g,%.9g,%.9g,%.9g,%.9g,%.9g],\"scissor\":[%ld,%ld,%ld,%ld],"
             "\"blend\":{\"enable\":%s,\"write_mask\":%u,\"src_rgb\":\"%s\",\"dst_rgb\":\"%s\",\"op_rgb\":\"%s\","
             "\"src_a\":\"%s\",\"dst_a\":\"%s\",\"op_a\":\"%s\",\"logic_op\":\"%s\"},"
             "\"depth\":{\"enable\":%s,\"write\":%s,\"func\":\"%s\",\"bias\":0},"
             "\"alpha_test\":{\"enable\":%s,\"func\":\"%s:%u:%s:%u\",\"ref\":%u},\"cull\":\"%s\","
             "\"prog_hash\":\"%016llx\",\"textures\":[%s],\"bbox_px\":[%.9g,%.9g,%.9g,%.9g],\"nan_inf\":%u%s",
             s_pass, prim, count, GX_EFB_W, GX_EFB_H, finite_or_zero(vp->TopLeftX), finite_or_zero(vp->TopLeftY),
             finite_or_zero(vp->Width), finite_or_zero(vp->Height), finite_or_zero(vp->MinDepth), finite_or_zero(vp->MaxDepth),
             sc->left, sc->top, sc->right, sc->bottom, truth(bm & 1u), (bm & 8u ? 7u : 0u) | (alpha && bm & 16u ? 8u : 0u),
             factors[sf], factors[df], op, factors[sf], factors[df], op, lo, truth(z & 1u), truth(z & 16u), k_cmp[z >> 1 & 7u],
             truth((a >> 16) != 63u), k_cmp[a >> 16 & 7u], a >> 8 & 255u, k_cmp[a >> 19 & 7u], a >> 22 & 3u,
             a & 255u, cull[c], (unsigned long long)program_hash(indirect, ztex, fog_range), tex, b[0], b[1], b[2], b[3], bad,
             unhandled(indirect, ztex, fog_range));
}

u8 *gx_read_pixels(ID3D11Texture2D *texture, u32 x, u32 y, u32 w, u32 h)
{
    D3D11_TEXTURE2D_DESC d;
    D3D11_MAPPED_SUBRESOURCE m;
    D3D11_BOX box = {x, y, 0, x + w, y + h, 1};
    ID3D11Texture2D *stage;
    u8 *px = NULL;
    if (!texture || !w || !h) return NULL;
    ID3D11Texture2D_GetDesc(texture, &d);
    if (box.right > d.Width || box.bottom > d.Height) return NULL;
    if (d.Format == DXGI_FORMAT_R8G8B8A8_TYPELESS) d.Format = DXGI_FORMAT_R8G8B8A8_UNORM;
    /* Depth-stencil resources can only be copied whole. */
    if (d.Format != DXGI_FORMAT_D24_UNORM_S8_UINT) d.Width = w, d.Height = h;
    d.Usage = D3D11_USAGE_STAGING, d.BindFlags = 0, d.CPUAccessFlags = D3D11_CPU_ACCESS_READ, d.MiscFlags = 0;
    d.MipLevels = 1;
    gfx_lock();
    if (SUCCEEDED(ID3D11Device_CreateTexture2D(g_gfx.dev, &d, NULL, &stage))) {
        int depth = d.Format == DXGI_FORMAT_D24_UNORM_S8_UINT;
        ID3D11DeviceContext_CopySubresourceRegion(g_gfx.ctx, (ID3D11Resource *)stage, 0, 0, 0, 0,
                                                 (ID3D11Resource *)texture, 0, depth ? NULL : &box);
        if (SUCCEEDED(ID3D11DeviceContext_Map(g_gfx.ctx, (ID3D11Resource *)stage, 0, D3D11_MAP_READ, 0, &m))) {
            const u8 *src = (const u8 *)m.pData + (depth ? (size_t)y * m.RowPitch + 4u * x : 0u);
            px = malloc((size_t)w * h * 4u);
            if (px) for (u32 row = 0; row < h; row++)
                memcpy(px + (size_t)row * w * 4u, src + (size_t)row * m.RowPitch, w * 4u);
            ID3D11DeviceContext_Unmap(g_gfx.ctx, (ID3D11Resource *)stage, 0);
        }
        ID3D11Texture2D_Release(stage);
    }
    gfx_unlock();
    return px;
}

void gx_fcap_copy(ID3D11Texture2D *texture, u32 x, u32 y, u32 w, u32 h, const char *kind)
{
    char name[32];
    u8 *px = gx_read_pixels(texture, x, y, w, h);
    u32 min = 255u, max = 0, zero = 0, n = w * h * 4u;
    u64 sum = 0;
    int xfb = !strcmp(kind, "xfb");
    if (!px) { gx_fcap_ok = 0; return; }
    if (!strcmp(kind, "depth")) for (u32 i = 0; i < n; i += 4u) {
        px[i] = px[i + 1] = px[i + 2] = px[i + 2];
        px[i + 3] = 255;
    }
    for (u32 i = 0; i < n; i++) {
        if (px[i] < min) min = px[i];
        if (px[i] > max) max = px[i];
        sum += px[i], zero += px[i] == 0;
    }
    sprintf_s(name, sizeof name, "pass_%03u", s_pass);
    gx_fcap_ok &= fcap_png(name, w, h, px, w * 4u);
    if (xfb) { s_final = fcap_final_rgba(w, h, px, w * 4u); gx_fcap_ok &= s_final; }
    fcap_rec("\"k\":\"copy\",\"pass_id\":%u,\"kind\":\"%s\",\"dst_png\":\"%s.png\","
             "\"stats\":{\"min\":%.9g,\"max\":%.9g,\"mean\":%.9g,\"pct_zero\":%.9g,\"pct_over_1\":0,\"nan_inf\":0}",
             s_pass, kind, name, min / 255.0, max / 255.0, (double)sum / (255.0 * n), 100.0 * zero / n);
    if (!xfb) s_pass++;
    free(px);
}

void gx_fcap_xfb(u32 x, u32 y, u32 w, u32 h)
{
    static const u32 rect[4] = {0, 0, 640, 480};
    D3D11_TEXTURE2D_DESC d = {0};
    ID3D11Texture2D *tex = NULL;
    ID3D11RenderTargetView *rt = NULL;
    if (!g_gxd.ready) { gx_fcap_ok = 0; return; }
    if (g_gfx.frame && g_gfx.frame_w == 640u && g_gfx.frame_h == 480u &&
        g_gfx.draw_w == 640u && g_gfx.draw_h == 480u && g_gfx.wide_k == 1.0f && g_gfx.tall_k == 1.0f) {
        gx_fcap_copy(g_gfx.frame, 0, 0, 640, 480, "xfb");
        fcap_rec("\"k\":\"present\",\"pass_id\":%u", s_pass++);
        return;
    }
    d.Width = rect[2], d.Height = rect[3], d.MipLevels = 1, d.ArraySize = 1, d.SampleDesc.Count = 1;
    d.Format = DXGI_FORMAT_R8G8B8A8_UNORM, d.BindFlags = D3D11_BIND_RENDER_TARGET;
    if (SUCCEEDED(ID3D11Device_CreateTexture2D(g_gfx.dev, &d, NULL, &tex)) &&
        SUCCEEDED(ID3D11Device_CreateRenderTargetView(g_gfx.dev, (ID3D11Resource *)tex, NULL, &rt))) {
        gx_efb_blit_target(x, y, w, h, rt, rect);
        gx_fcap_copy(tex, 0, 0, rect[2], rect[3], "xfb");
        ID3D11RenderTargetView_Release(rt);
    } else gx_fcap_ok = 0;
    if (tex) ID3D11Texture2D_Release(tex);
    fcap_rec("\"k\":\"present\",\"pass_id\":%u", s_pass++);
}

int gx_fcap_has_final(void) { return s_final; }

void gx_fcap_prefix(void)
{
    static const u32 rect[4] = {0, 0, 640, 480};
    gx_efb_blit_target(0, 0, GX_EFB_W, 480, g_gfx.draw_rtv, rect);
    gx_fcap_xfb(0, 0, GX_EFB_W, 480);
}

/* The CPU's EFB window (0xc8000000, GXPeekARGB / GXPeekZ): bits 2..11 x, 12..21 y, 22..23 0 colour, 1 depth. Colour
 * reads as A8R8G8B8, depth as its 24 bits. The pixel is read back from the draws so far. */
u32 gc_gx_efb_peek(u32 a)
{
    u32 x = a >> 2 & 0x3FFu, y = a >> 12 & 0x3FFu, z = (a >> 22 & 3u) == 1u, v = 0;
    u8 *px;
    if (x >= GX_EFB_W || y >= GX_EFB_H) return 0;
    px = gx_read_pixels(z ? g_gxd.depth : g_gxd.efb, x, y, 1, 1);
    if (!px) return 0;
    v = z ? ((u32)px[0] | (u32)px[1] << 8 | (u32)px[2] << 16) : (u32)px[3] << 24 | (u32)px[0] << 16 | (u32)px[1] << 8 | px[2];
    free(px);
    return v;
}
