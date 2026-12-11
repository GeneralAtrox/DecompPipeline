/* The VDP2 picture finished on the GPU, with the GPU's VDP1 (sat_v1g.c): the CPU composes the scroll planes at the
 * Saturn's resolution without the sprite layer (sat_vdp2.c), and hands per dot the colour without a sprite, the top
 * plane's colour and its priorities, colour calculation and offset (sat_v2g_stk). sat_gpu_hlsl.c's ps_comp, at the
 * VDP1 target's size, reads the VDP1 word at its own pixel, decodes it as spr_dot does and puts it where top() and
 * blend() would have: in front of the top plane at its priority or more (blended with it if the sprite's colour
 * calculation is on), between the top two, or not at all. The picture is posted to the presenter as a texture
 * (base/present_cpu.c) and read back for shots; a run with no window at scale 1 reads it back into sat_frame each
 * picture, so checks, dumps and hashes see the same picture as the CPU's. The compose's constants, colour memory and the
 * CPU's VDP1 framebuffer are uploaded only when they differ from what the GPU holds.
 *
 * With --vdp2 gpu the planes are composed on the GPU too (sat_v2p.c) and this file's compose pass places the sprite over
 * them, from the GPU's VDP1 target or from the CPU's framebuffer at 1x.
 *
 * Nearest existing: sat_vdp2.c's rows() (the same placing of the sprite among the planes, on the CPU at 1x) and
 * base/present_cpu.c (posts a CPU picture; this posts the GPU's). */
#include <stdlib.h>
#include <string.h>
#include "sat.h"
#include "sat_sys.h"
#include "sat_vdp.h"
#include "sat_gpu.h"
#include "present_cpu.h"
#include "sat_hooks.h"

u32 sat_v2g_stk[SAT_MAX_W * SAT_MAX_H * 4];

typedef struct { int cmap[4], cm1[4], cm2[4], pr0[4], pr1[4], ra0[4], ra1[4], ofa[4], ofb[4], cm3[4]; } Konst;
static int g_ready, g_cur, g_held_ok, g_v1ox, g_rb, g_hook_seen, g_logged; /* g_rb: the picture was read back into sat_frame */
static u32 g_declined[3], g_hook_vb, g_hook_cpu, g_hook_missed, g_probe[SAT_MAX_W * SAT_MAX_H];
static ID3D11ShaderResourceView *g_v1;
static ID3D11VertexShader *g_vs;
static ID3D11PixelShader *g_ps;
static ID3D11Buffer *g_kb, *g_cram;
static ID3D11ShaderResourceView *g_cram_srv, *g_stk_srv;
static ID3D11Texture2D *g_stk, *g_pic, *g_held, *g_stage;
static ID3D11RenderTargetView *g_pic_rtv;
static u32 g_pw, g_ph, g_hw, g_hh, g_sw_, g_sh_, g_ww, g_h; /* the picture's, the held one's and the staging texture's size */
static u32 *g_shot;
static ID3D11Texture2D *g_sfb, *g_pwith;       /* the CPU's VDP1 framebuffer (16-bit words); Clearer text's picture with the lettering */
static ID3D11ShaderResourceView *g_sfb_srv;
static ID3D11RenderTargetView *g_with_rtv;
static u32 g_wiw, g_wih;
static Konst g_ksh;                            /* what the GPU holds: the constants, colour memory, the CPU's VDP1 framebuffer */
static u32 g_csh[2048], g_fsh_k, g_drew_vb, g_late_shown;
static u8 g_fsh[0x80000];
static int g_kok, g_cok, g_fok, g_drew;
static u32 g_text_shown;

static int make(void)
{
    D3D11_BUFFER_DESC b;
    D3D11_TEXTURE2D_DESC t;
    D3D11_SHADER_RESOURCE_VIEW_DESC v;
    if (g_ready) return g_ready > 0;
    if (sat_gpu_pending()) return 0;
    g_ready = -1;
    if (!(g_vs = sat_gpu_vs("vs_comp")) || !(g_ps = sat_gpu_ps("ps_comp"))) return 0;
    memset(&b, 0, sizeof b);
    b.ByteWidth = sizeof(Konst), b.Usage = D3D11_USAGE_DEFAULT, b.BindFlags = D3D11_BIND_CONSTANT_BUFFER;
    if (FAILED(ID3D11Device_CreateBuffer(g_gfx.dev, &b, NULL, &g_kb))) return 0;
    b.ByteWidth = 2048u * 4u, b.BindFlags = D3D11_BIND_SHADER_RESOURCE;
    if (FAILED(ID3D11Device_CreateBuffer(g_gfx.dev, &b, NULL, &g_cram))) return 0;
    memset(&v, 0, sizeof v);
    v.Format = DXGI_FORMAT_R32_UINT, v.ViewDimension = D3D11_SRV_DIMENSION_BUFFER, v.Buffer.NumElements = 2048u;
    if (FAILED(ID3D11Device_CreateShaderResourceView(g_gfx.dev, (ID3D11Resource *)g_cram, &v, &g_cram_srv))) return 0;
    memset(&t, 0, sizeof t);
    t.Width = SAT_MAX_W, t.Height = SAT_MAX_H, t.MipLevels = t.ArraySize = 1, t.Format = DXGI_FORMAT_R32G32B32A32_UINT, t.SampleDesc.Count = 1;
    t.Usage = D3D11_USAGE_DEFAULT, t.BindFlags = D3D11_BIND_SHADER_RESOURCE;
    if (FAILED(ID3D11Device_CreateTexture2D(g_gfx.dev, &t, NULL, &g_stk)) ||
        FAILED(ID3D11Device_CreateShaderResourceView(g_gfx.dev, (ID3D11Resource *)g_stk, NULL, &g_stk_srv))) return 0;
    t.Format = DXGI_FORMAT_R16_UINT;
    if (FAILED(ID3D11Device_CreateTexture2D(g_gfx.dev, &t, NULL, &g_sfb)) ||
        FAILED(ID3D11Device_CreateShaderResourceView(g_gfx.dev, (ID3D11Resource *)g_sfb, NULL, &g_sfb_srv))) return 0;
    g_ready = 1;
    return 1;
}

/* a picture texture of w x h (RGBA8), made again when the size changes */
static int pic_tex(ID3D11Texture2D **tex, u32 *tw, u32 *th, u32 w, u32 h, UINT bind, int staging)
{
    D3D11_TEXTURE2D_DESC t;
    if (*tex && *tw == w && *th == h) return 1;
    if (*tex) ID3D11Texture2D_Release(*tex);
    *tex = NULL, *tw = *th = 0;
    memset(&t, 0, sizeof t);
    t.Width = w, t.Height = h, t.MipLevels = t.ArraySize = 1, t.Format = DXGI_FORMAT_R8G8B8A8_UNORM, t.SampleDesc.Count = 1;
    t.Usage = staging ? D3D11_USAGE_STAGING : D3D11_USAGE_DEFAULT, t.BindFlags = bind, t.CPUAccessFlags = staging ? D3D11_CPU_ACCESS_READ : 0;
    if (FAILED(ID3D11Device_CreateTexture2D(g_gfx.dev, &t, NULL, tex))) return 0;
    *tw = w, *th = h;
    return 2;
}

int sat_v2g_begin(const u8 *shown_fb, u32 w)
{
    int ok = 0, p = 0;
    g_cur = g_rb = 0;
    g_v1 = w > 512u && !sat_v1g_replay ? NULL : sat_v1g_shown(shown_fb, &g_v1ox);
    if ((!g_v1 && !sat_v2p_wanted()) || !g_gfx.dev) return 0;
    gfx_lock();
    if (sat_v2p_wanted()) sat_v2p_hold(), p = sat_v2p_begin(w, make()); /* --vdp2 gpu: the planes too */
    if (!p && g_v1 && (!sat_v1g_replay || !sat_v2p_wanted())) ok = make();
    gfx_unlock();
    return p ? p : ok;
}

int sat_v2g_v1(void) { return g_v1 != NULL; }
int sat_v2g_readback(void) { return g_rb; }
ID3D11Texture2D *sat_v2g_pic(u32 *w, u32 *h) { *w = g_pw, *h = g_ph; return g_pic; }
int sat_v2g_drew(void) { return g_drew && sat_vblank_count() - g_drew_vb < 8u; }

/* a picture texture read back into px (w x h, 0x00RRGGBB) */
static int read_tex(ID3D11Texture2D *src, u32 w, u32 h, u32 *px)
{
    D3D11_MAPPED_SUBRESOURCE m;
    if (!pic_tex(&g_stage, &g_sw_, &g_sh_, w, h, 0, 1)) return 0;
    ID3D11DeviceContext_CopyResource(g_gfx.ctx, (ID3D11Resource *)g_stage, (ID3D11Resource *)src);
    if (FAILED(ID3D11DeviceContext_Map(g_gfx.ctx, (ID3D11Resource *)g_stage, 0, D3D11_MAP_READ, 0, &m))) return 0;
    for (u32 y = 0; y < h; y++) {
        const u8 *s = (const u8 *)m.pData + (size_t)y * m.RowPitch;
        for (u32 x = 0; x < w; x++) px[y * w + x] = (u32)s[x * 4] << 16 | (u32)s[x * 4 + 1] << 8 | s[x * 4 + 2];
    }
    ID3D11DeviceContext_Unmap(g_gfx.ctx, (ID3D11Resource *)g_stage, 0);
    return 1;
}

void sat_v2g_consts(const SatV2gFrame *f, int soft)
{
    ID3D11DeviceContext *cx = g_gfx.ctx;
    Konst k;
    u32 cram[2048];
    memset(&k, 0, sizeof k);
    for (int i = 0; i < 2048; i++) cram[i] = f->cram[i] | (u32)f->msb[i] << 24; /* the MSB in the top byte */
    k.cmap[0] = soft ? 1 : sat_gpu_map.nx, k.cmap[1] = soft ? 1 : sat_gpu_map.dx, k.cmap[2] = soft ? 1 : sat_gpu_map.ny, k.cmap[3] = soft ? 1 : sat_gpu_map.dy;
    k.cm1[0] = g_v1ox - (int)f->ox, k.cm1[1] = (int)f->spctl, k.cm1[2] = (int)f->ccctl, k.cm1[3] = (int)f->craoff;
    k.cm2[0] = (int)((f->clofen >> 6) & 1u), k.cm2[1] = (int)((f->clofsl >> 6) & 1u), k.cm2[2] = (int)f->cram_mask;
    int hires = f->w > 512u, bytes = sat_replay_v1_bytes(), interlace = sat_replay_v1_interlace();
    k.cm2[3] = 1 | (sat_v1g_replay ? 256 : 0) | (sat_v1g_plant() == 3 ? 2 : 0) | (soft ? 4 : 0) | (hires && !bytes ? 8 : 0)
               | (bytes ? 16 : 0) | (hires ? 32 : 0) | (interlace ? 64 | (sat_replay_v1_parity() << 7) : 0);
    k.cm3[0] = (int)f->ssh, k.cm3[1] = (int)f->sox, k.cm3[2] = (int)(f->smask >> 1), k.cm3[3] = (int)f->ox;
    for (int i = 0; i < 4; i++) k.pr0[i] = f->prio[i], k.pr1[i] = f->prio[i + 4], k.ra0[i] = f->ratio[i], k.ra1[i] = f->ratio[i + 4];
    for (int i = 0; i < 3; i++) k.ofa[i] = f->off[0][i], k.ofb[i] = f->off[1][i];
    if (!g_kok || sat_v2p_sync() || memcmp(&k, &g_ksh, sizeof k))
        ID3D11DeviceContext_UpdateSubresource(cx, (ID3D11Resource *)g_kb, 0, NULL, &k, 0, 0), g_ksh = k, g_kok = 1;
    if (!g_cok || sat_v2p_sync() || memcmp(cram, g_csh, sizeof cram))
        ID3D11DeviceContext_UpdateSubresource(cx, (ID3D11Resource *)g_cram, 0, NULL, cram, 0, 0), memcpy(g_csh, cram, sizeof cram), g_cok = 1;
    ID3D11DeviceContext_PSSetConstantBuffers(cx, 1, 1, &g_kb);
    ID3D11DeviceContext_PSSetShaderResources(cx, 5, 1, &g_cram_srv);
}

int sat_v2g_comp(const SatV2gFrame *f, ID3D11ShaderResourceView *stk, const u8 *soft_fb, int which, u32 *out)
{
    ID3D11DeviceContext *cx = g_gfx.ctx;
    ID3D11Texture2D **pt = which == 1 ? &g_pwith : &g_pic;
    ID3D11RenderTargetView **rt = which == 1 ? &g_with_rtv : &g_pic_rtv;
    u32 *tw = which == 1 ? &g_wiw : &g_pw, *th = which == 1 ? &g_wih : &g_ph;
    u32 W = soft_fb ? f->ww : (u32)sat_gpu_lox((int)f->ww), H = soft_fb ? f->h : (u32)sat_gpu_loy((int)f->h);
    ID3D11ShaderResourceView *srv[3] = {stk, soft_fb ? NULL : g_v1, g_cram_srv}, *none[3] = {NULL, NULL, NULL};
    D3D11_VIEWPORT vp;
    int made, rd = 0;
    gfx_lock();
    if (!(made = pic_tex(pt, tw, th, W, H, D3D11_BIND_RENDER_TARGET | D3D11_BIND_SHADER_RESOURCE, 0))) {
        gfx_unlock();
        return 0;
    }
    if (made == 2 && *rt) ID3D11RenderTargetView_Release(*rt), *rt = NULL;
    if (!*rt && FAILED(ID3D11Device_CreateRenderTargetView(g_gfx.dev, (ID3D11Resource *)*pt, NULL, rt))) {
        *rt = NULL;
        gfx_unlock();
        return 0;
    }
    if (soft_fb) { /* the CPU's framebuffer as 16-bit words, 1 << ssh to a row */
        D3D11_BOX b = {0, 0, 0, 1u << f->ssh, ((f->smask + 1u) / 2u) >> f->ssh, 1};
        u32 n = f->smask + 1u > sizeof g_fsh ? (u32)sizeof g_fsh : f->smask + 1u;
        if (!g_fok || sat_v2p_sync() || g_fsh_k != f->ssh || memcmp(g_fsh, soft_fb, n))
            ID3D11DeviceContext_UpdateSubresource(cx, (ID3D11Resource *)g_sfb, 0, &b, soft_fb, 2u << f->ssh, 0), memcpy(g_fsh, soft_fb, n), g_fsh_k = f->ssh, g_fok = 1;
    }
    sat_v2g_consts(f, soft_fb != NULL);
    vp.TopLeftX = vp.TopLeftY = 0, vp.Width = (FLOAT)W, vp.Height = (FLOAT)H, vp.MinDepth = 0, vp.MaxDepth = 1;
    ID3D11DeviceContext_OMSetRenderTargets(cx, 1, rt, NULL);
    ID3D11DeviceContext_RSSetViewports(cx, 1, &vp);
    ID3D11DeviceContext_RSSetState(cx, NULL);
    ID3D11DeviceContext_OMSetBlendState(cx, NULL, NULL, 0xffffffffu);
    ID3D11DeviceContext_IASetInputLayout(cx, NULL);
    ID3D11DeviceContext_IASetPrimitiveTopology(cx, D3D11_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
    ID3D11DeviceContext_VSSetShader(cx, g_vs, NULL, 0);
    ID3D11DeviceContext_PSSetShader(cx, g_ps, NULL, 0);
    ID3D11DeviceContext_PSSetShaderResources(cx, 3, 3, srv);
    ID3D11DeviceContext_PSSetShaderResources(cx, 12, 1, soft_fb ? &g_sfb_srv : none);
    ID3D11DeviceContext_Draw(cx, 3, 0);
    ID3D11DeviceContext_PSSetShaderResources(cx, 3, 3, none);
    ID3D11DeviceContext_PSSetShaderResources(cx, 12, 1, none);
    ID3D11DeviceContext_OMSetRenderTargets(cx, 0, NULL, NULL);
    if (which != 1) g_cur = which == 0, g_ww = f->ww, g_h = f->h;
    if (out && W == f->ww && H == f->h) rd = read_tex(*pt, W, H, out);
    if (which == 0) g_rb = rd;
    gfx_unlock();
    return rd;
}

void sat_v2g_end(const SatV2gFrame *f)
{
    D3D11_BOX box = {0, 0, 0, f->ww, f->h, 1};
    gfx_lock();
    ID3D11DeviceContext_UpdateSubresource(g_gfx.ctx, (ID3D11Resource *)g_stk, 0, &box, sat_v2g_stk, f->ww * 16u, 0);
    sat_v2g_comp(f, g_stk_srv, NULL, 0, sat_video_headless() ? sat_frame : NULL); /* a check at scale 1: the picture is sat_frame */
    gfx_unlock();
}

int sat_v2g_post(int current, u32 w, u32 h, u32 vb, u32 sw)
{
    if (current ? !g_cur : !g_held_ok) return 0;
    cpu_present_post_gpu(current ? g_pic : g_held, current ? g_pw : g_hw, current ? g_ph : g_hh, w, h, vb, sw);
    return 1;
}

void sat_v2g_hold(void)
{
    g_held_ok = 0;
    if (!g_cur) return;
    gfx_lock();
    if (pic_tex(&g_held, &g_hw, &g_hh, g_pw, g_ph, D3D11_BIND_SHADER_RESOURCE, 0)) {
        ID3D11DeviceContext_CopyResource(g_gfx.ctx, (ID3D11Resource *)g_held, (ID3D11Resource *)g_pic);
        g_held_ok = 1;
    }
    gfx_unlock();
}

void sat_v2g_shot(const u32 **px, u32 *w, u32 *h)
{
    *px = sat_frame, *w = sat_frame_w, *h = sat_frame_h;
    if (!g_cur) return;
    free(g_shot);
    g_shot = (u32 *)malloc((size_t)g_pw * g_ph * 4u);
    if (!g_shot) return;
    gfx_lock();
    read_tex(g_pic, g_pw, g_ph, g_shot);
    gfx_unlock();
    *px = g_shot, *w = g_pw, *h = g_ph;
}

/* Why a list stays on the CPU, asked by sat_v1g_draw before each list (the CPU composes a picture only over a list the CPU
 * drew, so the choice is made there and sat_v2g_begin then declines the picture): 1 Clearer text is on (its picture with
 * the lettering, sat_text.c), 2 the menu panel the presenter draws (sat_panel.c), 4 the game's frame hook drew over one of
 * the last 8 blanks' pictures (sat_hooks.h frame). 0: the GPU. */
int sat_v2g_declines(void)
{
    int r = (sat_text_wanted() ? 1 : 0) | (sat_panel_on ? 2 : 0) | (g_hook_seen && sat_vblank_count() - g_hook_vb < 8u ? 4 : 0);
    for (int i = 0; i < 3; i++) g_declined[i] += (u32)(r >> i) & 1u;
    if (r & ~g_logged)
        port_log("vdp2 gpu: from vertical blank %u the CPU draws lists and composes pictures while %s\n", sat_vblank_count(),
                 r & ~g_logged & 1 ? "Clearer text is on" : r & ~g_logged & 2 ? "the menu panel is on" : "the game's frame hook draws");
    g_logged |= r;
    return r;
}

/* sat_vdp2.c, after each compose: the game's frame hook over sat_frame. With --vdp1 gpu its drawing is watched: a hook that
 * drew keeps the next lists on the CPU (above). Over a GPU picture read back whole (no window, scale 1) sat_frame with its
 * drawing is the picture, so the CPU's is shown; at other scales the GPU's goes without it until the CPU's lists show.
 * With the planes on the GPU too, sat_frame may be the last picture's (read a blank late, sat_v2p.c): a hook that drew over
 * it is shown so once (the last picture under this one's drawing; the hook is not called twice, as it keeps state), and
 * the next 8 pictures are read back at once, so the hook draws over its own picture again. */
void sat_v2g_frame(int gpu, u32 ww, u32 h, u32 ox)
{
    size_t n = (size_t)ww * h * 4u;
    if (gpu & 2) { /* the planes on the GPU (sat_v2p.c): sat_frame as read back, after the hook and Clearer text's stand-ins */
        int tc;
        sat_game_frame(sat_frame, ww, h, ox);
        tc = sat_v2p_text_cpu(); /* Clearer text's stand-ins: sat_frame is this picture (read at once) with them */
        if (g_cur && sat_v2p_changed((u32)n)) {
            int late = !g_rb && !tc && sat_v2p_late();
            g_drew = 1, g_drew_vb = sat_vblank_count();
            if (g_rb || tc || late) g_cur = 0, g_late_shown += (u32)late; /* the CPU's sat_frame, with their drawing, is the picture shown */
            else g_hook_seen = 1, g_hook_vb = sat_vblank_count(), g_hook_missed++;
        } else if (g_cur && tc) g_cur = 0, g_text_shown++;
        return;
    }
    if (!sat_v1g_wanted() || !SAT_G(frame)) {
        sat_game_frame(sat_frame, ww, h, ox);
        return;
    }
    memcpy(g_probe, sat_frame, n);
    sat_game_frame(sat_frame, ww, h, ox);
    if (!memcmp(g_probe, sat_frame, n)) return;
    g_hook_seen = 1, g_hook_vb = sat_vblank_count();
    if (gpu && g_cur && g_rb) g_cur = 0, g_hook_cpu++;
    else if (gpu && g_cur) g_hook_missed++;
}

void sat_v2g_report(void)
{
    port_log("vdp2 gpu: lists kept on the CPU for Clearer text %u, the menu panel %u, the frame hook %u; the hook drew over %u GPU "
             "pictures read back (shown as the CPU's) and %u not (shown without it); %u pictures shown over the last one (read a blank late); %u with Clearer text's stand-ins shown as the CPU's\n",
             g_declined[0], g_declined[1], g_declined[2], g_hook_cpu, g_hook_missed, g_late_shown, g_text_shown);
}
