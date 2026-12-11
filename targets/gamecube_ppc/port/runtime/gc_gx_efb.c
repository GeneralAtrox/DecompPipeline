/* EFB copies (BP 0x52, its rectangle from BP 0x49 top-left and 0x4a size, its destination BP 0x4b x 32):
 *   - to the XFB (bit 14): the rectangle is the frame. It is drawn, scaled, into the base's frame target over the 640x480
 *     screen (bars black), shown (present_show), saved when asked (gc_gx_shot.c), and the frame's work ends (gc_tick_end);
 *   - to a texture: the rectangle is kept as a GPU texture at the destination address (gc_gx_texcache.c), at the EFB's
 *     own size whatever the copy's scale, its format a view applied when it is sampled (depth copies are colour copies);
 *     when memory under it is read as a texture it is written there in its format's tiles (gx_efb_encode), as Flipper does.
 * Either clears the EFB after when bit 11 is set, as Flipper does only inside the copy's source rectangle: colour if BP
 * 0x41 lets colour be written, alpha if it lets alpha be written and PE's format has alpha (BP 0x43 RGBA6), depth if BP
 * 0x40 lets it, to BP 0x4f/0x50's colour (alpha and red, green and blue) at the format's precision and BP 0x51's depth.
 *
 * Nearest existing: targets/xbox360_ppc/port/runtime/xb_gpu_resolve.h (the Xbox 360's EDRAM resolves). */
#include <windows.h>
#include <string.h>
#include "gc_gx_fcap.h"
#include "base.h"
#include "host.h"

static u32 s_xfb, s_tex_copies, s_clears;
static ID3D11BlendState *s_clear_blend[4];
static ID3D11DepthStencilState *s_clear_depth[2];

void gx_efb_clear(int all)
{
    u32 ar = g_gx.bp[0x4F], gb = g_gx.bp[0x50];
    float col[4] = {(f32)(ar & 0xFFu) / 255.0f, (f32)(gb >> 8 & 0xFFu) / 255.0f, (f32)(gb & 0xFFu) / 255.0f, (f32)(ar >> 8 & 0xFFu) / 255.0f};
    if (!g_gxd.ready) return;
    gfx_lock();
    if (all || (g_gx.bp[0x41] >> 3 & 1u) || (g_gx.bp[0x41] >> 4 & 1u)) ID3D11DeviceContext_ClearRenderTargetView(g_gfx.ctx, g_gxd.efb_rtv, col);
    if (all || (g_gx.bp[0x40] >> 4 & 1u))
        ID3D11DeviceContext_ClearDepthStencilView(g_gfx.ctx, g_gxd.dsv, D3D11_CLEAR_DEPTH, (f32)(g_gx.bp[0x51] & 0xFFFFFFu) / 16777215.0f, 0);
    gfx_unlock();
    s_clears++;
    if (g_fcap_on) gx_fcap_clear(all);
}

/* A clear channel at the EFB format's precision: bits of it kept, widened by replication */
static f32 clear_channel(u32 v, u32 bits) { u32 k = v >> (8u - bits); return (f32)(k << (8u - bits) | k >> (2u * bits - 8u)) / 255.0f; }

/* The output-merger states of a clear: the blend factor written to the channels in mask (1 RGB, 2 alpha); depth z */
static void clear_states(u32 mask, u32 z)
{
    if (!s_clear_blend[mask]) {
        D3D11_BLEND_DESC d;
        D3D11_RENDER_TARGET_BLEND_DESC *t = &d.RenderTarget[0];
        memset(&d, 0, sizeof d);
        t->BlendEnable = TRUE, t->SrcBlend = t->SrcBlendAlpha = D3D11_BLEND_BLEND_FACTOR;
        t->DestBlend = t->DestBlendAlpha = D3D11_BLEND_ZERO, t->BlendOp = t->BlendOpAlpha = D3D11_BLEND_OP_ADD;
        t->RenderTargetWriteMask = (UINT8)((mask & 1u ? D3D11_COLOR_WRITE_ENABLE_RED | D3D11_COLOR_WRITE_ENABLE_GREEN |
                                                        D3D11_COLOR_WRITE_ENABLE_BLUE : 0) | (mask & 2u ? D3D11_COLOR_WRITE_ENABLE_ALPHA : 0));
        ID3D11Device_CreateBlendState(g_gfx.dev, &d, &s_clear_blend[mask]);
    }
    if (!s_clear_depth[z]) {
        D3D11_DEPTH_STENCIL_DESC d;
        memset(&d, 0, sizeof d);
        d.DepthEnable = TRUE, d.DepthFunc = D3D11_COMPARISON_ALWAYS;
        d.DepthWriteMask = z ? D3D11_DEPTH_WRITE_MASK_ALL : D3D11_DEPTH_WRITE_MASK_ZERO;
        ID3D11Device_CreateDepthStencilState(g_gfx.dev, &d, &s_clear_depth[z]);
    }
}

/* BP 0x52 bit 11's clear of the copy's rectangle: a triangle over it (the blit's shaders sampling white, scaled by the
 * clear colour as the blend factor) at the clear depth, so the masks and the rectangle hold */
static void clear_rect(u32 x, u32 y, u32 w, u32 h)
{
    u32 ar = g_gx.bp[0x4F], gb = g_gx.bp[0x50], fmt = g_gx.bp[0x43] & 7u, rb = fmt == 1u ? 6u : fmt == 2u ? 5u : 8u;
    u32 mask = (g_gx.bp[0x41] >> 3 & 1u) | (fmt == 1u && (g_gx.bp[0x41] >> 4 & 1u) ? 2u : 0u), z = g_gx.bp[0x40] >> 4 & 1u;
    float col[4] = {clear_channel(ar & 255u, rb), clear_channel(gb >> 8 & 255u, fmt == 2u ? 6u : rb), clear_channel(gb & 255u, rb),
                    clear_channel(ar >> 8 & 255u, fmt == 1u ? 6u : 8u)};
    ID3D11DeviceContext *c = g_gfx.ctx;
    ID3D11ShaderResourceView *none = NULL;
    D3D11_VIEWPORT vp;
    s_clears++;
    if (g_fcap_on) gx_fcap_clear(0);
    if (!g_gxd.ready || !w || !h || (!mask && !z)) return;
    vp.TopLeftX = (f32)x, vp.TopLeftY = (f32)y, vp.Width = (f32)w, vp.Height = (f32)h;
    vp.MinDepth = vp.MaxDepth = (f32)(g_gx.bp[0x51] & 0xFFFFFFu) / 16777215.0f;
    gfx_lock();
    clear_states(mask, z);
    ID3D11DeviceContext_OMSetRenderTargets(c, 1, &g_gxd.efb_rtv, g_gxd.dsv);
    ID3D11DeviceContext_OMSetBlendState(c, s_clear_blend[mask], col, 0xFFFFFFFFu);
    ID3D11DeviceContext_OMSetDepthStencilState(c, s_clear_depth[z], 0);
    ID3D11DeviceContext_RSSetState(c, NULL);
    ID3D11DeviceContext_RSSetViewports(c, 1, &vp);
    ID3D11DeviceContext_IASetInputLayout(c, NULL);
    ID3D11DeviceContext_IASetPrimitiveTopology(c, D3D11_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
    ID3D11DeviceContext_VSSetShader(c, g_gxd.blit_vs, NULL, 0);
    ID3D11DeviceContext_VSSetConstantBuffers(c, 0, 1, &g_gxd.blit_cb);
    ID3D11DeviceContext_PSSetShader(c, g_gxd.blit_ps, NULL, 0);
    ID3D11DeviceContext_PSSetConstantBuffers(c, 0, 1, &g_gxd.blit_cb);
    ID3D11DeviceContext_PSSetShaderResources(c, 0, 1, &g_gxd.white);
    ID3D11DeviceContext_PSSetSamplers(c, 0, 1, &g_gxd.blit_samp);
    ID3D11DeviceContext_Draw(c, 3, 0);
    ID3D11DeviceContext_PSSetShaderResources(c, 0, 1, &none);
    gfx_unlock();
}

/* Blit the EFB's rectangle into a presentation or capture target. */
void gx_efb_blit_target(u32 x, u32 y, u32 w, u32 h, ID3D11RenderTargetView *target, const u32 r[4])
{
    static const float black[4] = {0, 0, 0, 1};
    ID3D11DeviceContext *c = g_gfx.ctx;
    ID3D11ShaderResourceView *none = NULL;
    D3D11_MAPPED_SUBRESOURCE m;
    D3D11_VIEWPORT vp;
    if (!target) return;
    gfx_lock();
    if (SUCCEEDED(ID3D11DeviceContext_Map(c, (ID3D11Resource *)g_gxd.blit_cb, 0, D3D11_MAP_WRITE_DISCARD, 0, &m))) {
        f32 *f = (f32 *)m.pData;
        f[0] = (f32)x / GX_EFB_W, f[1] = (f32)y / GX_EFB_H, f[2] = (f32)w / GX_EFB_W, f[3] = (f32)h / GX_EFB_H;
        ID3D11DeviceContext_Unmap(c, (ID3D11Resource *)g_gxd.blit_cb, 0);
    }
    ID3D11DeviceContext_ClearRenderTargetView(c, target, black);
    vp.TopLeftX = (f32)r[0], vp.TopLeftY = (f32)r[1], vp.Width = (f32)r[2], vp.Height = (f32)r[3], vp.MinDepth = 0, vp.MaxDepth = 1;
    ID3D11DeviceContext_OMSetRenderTargets(c, 1, &target, NULL);
    ID3D11DeviceContext_OMSetBlendState(c, NULL, NULL, 0xFFFFFFFFu);
    ID3D11DeviceContext_OMSetDepthStencilState(c, NULL, 0);
    ID3D11DeviceContext_RSSetState(c, NULL);
    ID3D11DeviceContext_RSSetViewports(c, 1, &vp);
    ID3D11DeviceContext_IASetInputLayout(c, NULL);
    ID3D11DeviceContext_IASetPrimitiveTopology(c, D3D11_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
    ID3D11DeviceContext_VSSetShader(c, g_gxd.blit_vs, NULL, 0);
    ID3D11DeviceContext_VSSetConstantBuffers(c, 0, 1, &g_gxd.blit_cb);
    ID3D11DeviceContext_PSSetShader(c, g_gxd.blit_ps, NULL, 0);
    ID3D11DeviceContext_PSSetConstantBuffers(c, 0, 1, &g_gxd.blit_cb); /* the rectangle the pixel shader clamps to */
    ID3D11DeviceContext_PSSetShaderResources(c, 0, 1, &g_gxd.efb_srv);
    ID3D11DeviceContext_PSSetSamplers(c, 0, 1, &g_gxd.blit_samp);
    ID3D11DeviceContext_Draw(c, 3, 0);
    ID3D11DeviceContext_PSSetShaderResources(c, 0, 1, &none);
    if (target == g_gfx.draw_rtv) gfx_resolve();
    gfx_unlock();
}

/* One copied texel as the copy writes it to memory: at the EFB's precision (no alpha: 255; RGBA6; RGB565), then in the
 * copy's format (RGB565; RGB5A3, opaque as RGB555 from alpha 224, else RGB4A3) */
static u32 widen(u32 v, u32 bits) /* the top bits of v back to 8 by replication, as the texture unit widens them */
{
    u32 r = 0;
    v >>= 8u - bits;
    for (int at = 8 - (int)bits;; at -= (int)bits) {
        r |= at >= 0 ? v << at : v >> -at;
        if (at <= 0) break;
    }
    return r & 255u;
}

static void efb_texel(u8 *o, const u8 *s, u32 view, u32 real)
{
    static const u8 k_prec[4][4] = {{8, 8, 8, 8}, {8, 8, 8, 0}, {6, 6, 6, 6}, {5, 6, 5, 0}}; /* 0: alpha reads 255 */
    u32 p = view >> 4 & 3u, b[3] = {k_prec[p][0], k_prec[p][1], k_prec[p][2]}, a = k_prec[p][3] ? widen(s[3], k_prec[p][3]) : 255u;
    if (real == 4u) b[0] = b[0] < 5u ? b[0] : 5u, b[1] = b[1] < 6u ? b[1] : 6u, b[2] = b[2] < 5u ? b[2] : 5u, a = 255;
    if (real == 5u) {
        u32 m = a >= 224u ? 5u : 4u;
        for (u32 i = 0; i < 3; i++) b[i] = b[i] < m ? b[i] : m;
        a = m == 5u ? 255u : widen(a, 3);
    }
    for (u32 i = 0; i < 3; i++) o[i] = (u8)widen(s[i], b[i]);
    o[3] = (u8)a;
}

static void put16(u8 *o, u32 v) { o[0] = (u8)(v >> 8), o[1] = (u8)v; }

/* A colour copy as Flipper's copy unit writes it to memory (BP 0x52: format bits 3..6, box-filter halving bit 9, intensity
 * bits 15 and 16): rgba (w x h, as the EFB held it) at the EFB's precision (efb_texel), halved by a 2x2 box, in the
 * format's tiles (8x8 at 4 bits, 8x4 at 8, 4x4 at 16 and 32, RGBA8 as AR then GB halves): rows tile rows of seg bytes */
void gx_efb_encode(u8 *out, u32 seg, u32 rows, const u8 *rgba, u32 w, u32 h, u32 ctl, u32 view)
{
    static const u8 k_bits[16] = {4, 8, 8, 16, 16, 16, 32, 8, 8, 8, 8, 16, 16, 8, 8, 8};
    u32 t = ctl >> 3 & 15u, real = t / 2u + (t & 1u) * 8u, bits = k_bits[real], half = ctl >> 9 & 1u;
    u32 luma = (ctl >> 15 & 1u) && (ctl >> 16 & 1u), tw = bits <= 8u ? 8u : 4u, th = bits == 4u ? 8u : 4u, tb = bits == 32u ? 64u : 32u;
    u32 ow = half ? (w + 1u) / 2u : w, oh = half ? (h + 1u) / 2u : h;
    for (u32 y = 0; y < oh; y++)
        for (u32 x = 0; x < ow; x++) {
            u32 s[4] = {0, 0, 0, 0}, k = 0, at = y / th * seg + x / tw * tb, i = y % th * tw + x % tw, v, a;
            u8 p[4], c[4], *o = out + at;
            if (at + tb > seg * rows) continue;
            for (u32 sy = y << half; sy <= (y << half) + half && sy < h; sy++)
                for (u32 sx = x << half; sx <= (x << half) + half && sx < w; sx++, k++)
                    for (u32 j = 0; j < 4; j++) s[j] += rgba[4u * (sy * w + sx) + j];
            for (u32 j = 0; j < 4; j++) p[j] = (u8)(k ? s[j] / k : 0u);
            efb_texel(c, p, view, real);
            a = c[3];
            v = luma ? (66u * c[0] + 129u * c[1] + 25u * c[2] + 4224u) >> 8 : real == 9u ? c[1] : real == 10u ? c[2] : real == 7u ? a : c[0];
            v = v > 255u ? 255u : v;
            switch (real) {
            case 0: o[i / 2u] = (u8)(o[i / 2u] | (v >> 4) << (i & 1u ? 0 : 4)); break;
            case 2: o[i] = (u8)((a >> 4) << 4 | v >> 4); break;
            case 3: o[2u * i] = (u8)a, o[2u * i + 1u] = (u8)v; break;
            case 4: put16(o + 2u * i, (u32)(c[0] >> 3) << 11 | (u32)(c[1] >> 2) << 5 | (u32)(c[2] >> 3)); break;
            case 5:
                put16(o + 2u * i, a == 255u ? 0x8000u | (u32)(c[0] >> 3) << 10 | (u32)(c[1] >> 3) << 5 | (u32)(c[2] >> 3)
                                            : (a >> 5) << 12 | (u32)(c[0] >> 4) << 8 | (u32)(c[1] >> 4) << 4 | (u32)(c[2] >> 4));
                break;
            case 6: o[2u * i] = (u8)a, o[2u * i + 1u] = c[0], o[32u + 2u * i] = c[1], o[32u + 2u * i + 1u] = c[2]; break;
            case 11: o[2u * i] = c[0], o[2u * i + 1u] = c[1]; break;
            case 12: o[2u * i] = c[1], o[2u * i + 1u] = c[2]; break;
            default: o[i] = (u8)v; break;
            }
        }
}

void gx_efb_copy(u32 ctl)
{
    u32 tl = g_gx.bp[0x49], sz = g_gx.bp[0x4A], x = tl & 0x3FFu, y = tl >> 10 & 0x3FFu;
    u32 w = (sz & 0x3FFu) + 1u, h = (sz >> 10 & 0x3FFu) + 1u, dst = (g_gx.bp[0x4B] & 0xFFFFFFu) << 5, frame_draws;
    static int verbose = -1; /* GC_GX_FRAMES=1: every frame's line (debugging runs) */
    int ready = gx_dev_ready();
    if (verbose < 0) verbose = GetEnvironmentVariableA("GC_GX_FRAMES", NULL, 0) > 0;
    if (x >= GX_EFB_W) x = 0;
    if (y >= GX_EFB_H) y = 0;
    if (x + w > GX_EFB_W) w = GX_EFB_W - x;
    if (y + h > GX_EFB_H) h = GX_EFB_H - y;
    gx_trace_copy(ctl, dst);
    if (!(ctl >> 14 & 1u)) {
        s_tex_copies++;
        if (ready) {
            gfx_lock();
            gx_tex_efb_copy(dst, ctl, g_gxd.efb, x, y, w, h);
            gfx_unlock();
        }
        if (g_fcap_on) {
            int depth = (g_gx.bp[0x43] & 7u) == 3u;
            gx_fcap_copy(depth ? g_gxd.depth : g_gxd.efb, x, y, w, h, depth ? "depth" : "color");
        }
        if (ctl >> 11 & 1u) clear_rect(x, y, w, h);
        return;
    }
    s_xfb++;
    if (ready) {
        u32 rect[4];
        gfx_screen_rect(g_gfx.draw_w, g_gfx.draw_h, g_gfx.wide_k, g_gfx.tall_k, rect);
        gx_efb_blit_target(x, y, w, h, g_gfx.draw_rtv, rect);
        gx_shot_frame(s_xfb);
    }
    if (gfx_window_pending() && !gfx_open_window()) gc_stop("d3d_host", "the base's window did not open", 0);
    if (g_fcap_on) gx_fcap_xfb(x, y, w, h);
    if (g_gfx.dev) present_show();
    if (ctl >> 11 & 1u) clear_rect(x, y, w, h);
    frame_draws = gx_frame_draws(1);
    if (s_xfb <= 3u || s_xfb % 600u == 0 || verbose) port_log("gx frame %u: %u draws, EFB %ux%u at %u,%u\n", s_xfb, frame_draws, w, h, x, y);
    gx_tex_new_frame();
    gc_tick_end();
}

u32 gc_gx_frames(void) { return s_xfb; }

void gx_efb_report(void) { port_log("gx EFB: %u frames (copies to the XFB), %u copies to textures, %u clears\n", s_xfb, s_tex_copies, s_clears); }
