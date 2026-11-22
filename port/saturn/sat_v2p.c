/* VDP2's scroll planes composed on the GPU (--vdp2 gpu|soft|check, game.json "vdp2"). sat_gpu_hlsl.c's ps_v2, one pixel
 * per dot at the Saturn's resolution, fills the stack ps_comp reads (sat_v2g.c) as sat_vdp2.c's rows() fills it on the
 * CPU: NBG0..NBG3 and RBG0, cell and bitmap planes, 1- and 2-word names, every colour mode, scroll and zoom, line scroll,
 * windows, special priority and colour calculation, colour offset, the back screen, a widened picture. Per line the CPU
 * still makes what is cheap or 64-bit (the windows' dots, line scroll, the back screen's colour, RBG0's map dots from
 * sat_vdp2_rot.c); per picture it uploads VDP2 VRAM, the planes' registers and Clearer text's map and names
 * (sat_text_v2.c). ps_comp then places the sprite: from the GPU's VDP1 target (sat_v1g.c) or, with --vdp1 soft or a list
 * the CPU drew, from the CPU's framebuffer at 1x. The picture is read back into sat_frame (at 1x; else the planes without the sprite)
 * at once only when a reader wants this picture: --vdp2 check, Clearer text's lettering over sprites the GPU drew, the
 * hook drew lately (sat_v2g_drew), --vdp2-sync 1. Clearer text reads its items' dots made by the CPU (sat_vdp2.c's
 * part()); where one stands in, this picture is read then (sat_v2p_standins) and shown as the CPU's. Otherwise the picture is copied to a staging texture and comes into sat_frame a
 * blank late, with no wait on the GPU (pacing, the frame hook's probe, black pictures for widescreen's log), and
 * sat_frame_now() reads this one when asked (black and still pictures while a load or black screen lasts, a kit screen's
 * board, a capture). VRAM goes up by the 4 KB pages that changed since the last picture, the other inputs only when they
 * changed. Where the hook or Clearer text's stand-ins change sat_frame, the CPU's sat_frame is shown.
 * --vdp2 check, Clearer text: a second pass with the lettering left in, the sprite from the framebuffer
 * with it (at the lettering's dots; elsewhere the one shown, as rows() does), gives sat_text_with to compare. The CPU composes instead: a high-resolution picture, the menu panel's blanks (sat_panel.c),
 * and until the shaders are compiled (--vdp2 check waits for them). Not filled on the GPU: sat_v2_hist (a test aid).
 * --vdp2 check composes both ways and compares the stacks and pictures (the CPU's is shown); --vdp2-plant 1|2|3 plants a
 * fault in ps_v2 (a plane's priority, a colour calculation ratio, window 0's start) for the check to catch.
 *
 * Nearest existing: sat_v2g.c (the sprite placed on the GPU over the CPU's planes) - its compose pass is used here as it
 * is; the planes' inputs, the check and the switch are kept apart so that file keeps one job. */
#include <stdlib.h>
#include <string.h>
#include "sat.h"
#include "sat_sys.h"
#include "sat_vdp.h"
#include "sat_game.h"
#include "sat_gpu.h"
#include "bands.h"
#include "sat_hooks.h"

typedef char sat_v2p_plane_words[sizeof(SatPlane) == 45 * 4 ? 1 : -1];  /* ps_v2 reads a plane as 45 words */
typedef struct { u32 back, xs[2], xw[2], scx[5], scy[5], zx[5], act; } Ln; /* and a line as 21: act bit n plane n, bit 8 the sprite */
typedef struct { int g[4], r[4], a[4], b[4], f[4]; } VKonst;             /* its cbuffer V */
enum { TL = 520, PG = 4096 };                                            /* the text buffer: the items' planes, then the names; a VRAM page */

#ifdef SAT_VDP2_GPU
static int g_mode = 1; /* game.json "vdp2": "gpu" */
#else
static int g_mode; /* --vdp2: 0 soft, 1 gpu, 2 check */
#endif
static int g_plant, g_ready;
static u32 g_pics, g_decl[3], g_logged, g_cpu_shown, g_chk, g_bad, g_bad_kind[3], g_bad_dots;
static Ln g_ln[SAT_MAX_H];
static u32 g_rotd[SAT_MAX_W * SAT_MAX_H], g_tl[TL + 4096 * 3], g_rbk[SAT_MAX_W * SAT_MAX_H];
static u16 g_mix[0x40000]; /* Clearer text's sprite for the picture with the lettering, as rows() takes it */
static u32 g_cstk[SAT_MAX_W * SAT_MAX_H * 4], g_cpic[SAT_MAX_W * SAT_MAX_H], g_cwith[SAT_MAX_W * SAT_MAX_H]; /* check: the GPU's */
static VKonst g_k;
static ID3D11Buffer *g_ram, *g_plb, *g_lnb, *g_tb, *g_vk;
static ID3D11ShaderResourceView *g_srv[6], *g_stk_v; /* t6..t11: VRAM, planes, lines, RBG0's dots, Clearer text's map, names */
static ID3D11Texture2D *g_rot, *g_tmap, *g_stk, *g_s0, *g_st16, *g_st4;
static ID3D11RenderTargetView *g_rtv[2]; /* the stack; the colour without a sprite (sat_frame at other scales) */
static ID3D11VertexShader *g_vs;
static ID3D11PixelShader *g_ps;
/* what the GPU holds (g_ok: VRAM, planes, lines, RBG0's dots, the pass's constants); the staging copies of the last pictures */
static u8 g_vsh[0x80000], g_plsh[5 * sizeof(SatPlane)];
static Ln g_lnsh[SAT_MAX_H];
static u32 g_rotsh[SAT_MAX_W * SAT_MAX_H], g_rotk, g_lat_w[2], g_lat_h[2], g_lat_i, g_now_w, g_now_h, g_n_now, g_n_late, g_n_asked;
static VKonst g_vksh;
static int g_ok[5], g_sync, g_lat_ok[2], g_lazy, g_lazy1, g_rbk_ok;
static unsigned long long g_vup, g_up;
static ID3D11Texture2D *g_lat[2], *g_now_src;
static u32 g_why[8], g_fw, g_fh; /* read at once: 0 sync, 1 check, 2 lettering over the GPU's sprites, 3 the hook, 7 a new size; asked: 4 black or loading, 5 stand-ins, 6 others */
static int g_tcpu;

int sat_v2p_option(const char *a, const char *v)
{
    if (!strcmp(a, "--vdp2")) g_mode = !strcmp(v, "check") ? 2 : !strcmp(v, "gpu") ? 1 : 0;
    else if (!strcmp(a, "--vdp2-plant")) g_plant = atoi(v);
    else if (!strcmp(a, "--vdp2-sync")) g_sync = !strcmp(v, "1") || !strcmp(v, "on");
    else return 0;
    return 2;
}

int sat_v2p_wanted(void) { return g_mode != 0; }
int sat_v2p_sync(void) { return g_sync; }

/* a raw buffer of n bytes (a constant buffer when v is NULL) */
static int raw(u32 n, ID3D11Buffer **b, ID3D11ShaderResourceView **v)
{
    D3D11_BUFFER_DESC d;
    D3D11_SHADER_RESOURCE_VIEW_DESC s;
    memset(&d, 0, sizeof d), memset(&s, 0, sizeof s);
    d.ByteWidth = n, d.Usage = D3D11_USAGE_DEFAULT, d.BindFlags = v ? D3D11_BIND_SHADER_RESOURCE : D3D11_BIND_CONSTANT_BUFFER;
    d.MiscFlags = v ? D3D11_RESOURCE_MISC_BUFFER_ALLOW_RAW_VIEWS : 0;
    if (FAILED(ID3D11Device_CreateBuffer(g_gfx.dev, &d, NULL, b))) return 0;
    s.Format = DXGI_FORMAT_R32_TYPELESS, s.ViewDimension = D3D11_SRV_DIMENSION_BUFFEREX, s.BufferEx.NumElements = n / 4u, s.BufferEx.Flags = D3D11_BUFFEREX_SRV_FLAG_RAW;
    return !v || SUCCEEDED(ID3D11Device_CreateShaderResourceView(g_gfx.dev, (ID3D11Resource *)*b, &s, v));
}

/* a texture of the largest picture; bind 0: a staging one to read back */
static int tex(DXGI_FORMAT f, UINT bind, ID3D11Texture2D **t, ID3D11ShaderResourceView **v, ID3D11RenderTargetView **r)
{
    D3D11_TEXTURE2D_DESC d;
    memset(&d, 0, sizeof d);
    d.Width = SAT_MAX_W, d.Height = SAT_MAX_H, d.MipLevels = d.ArraySize = 1, d.Format = f, d.SampleDesc.Count = 1;
    d.Usage = bind ? D3D11_USAGE_DEFAULT : D3D11_USAGE_STAGING, d.BindFlags = bind, d.CPUAccessFlags = bind ? 0 : D3D11_CPU_ACCESS_READ;
    if (FAILED(ID3D11Device_CreateTexture2D(g_gfx.dev, &d, NULL, t))) return 0;
    if (v && FAILED(ID3D11Device_CreateShaderResourceView(g_gfx.dev, (ID3D11Resource *)*t, NULL, v))) return 0;
    return !r || SUCCEEDED(ID3D11Device_CreateRenderTargetView(g_gfx.dev, (ID3D11Resource *)*t, NULL, r));
}

static int make(void)
{
    const UINT S = D3D11_BIND_SHADER_RESOURCE, T = D3D11_BIND_RENDER_TARGET;
    if (g_ready) return g_ready > 0;
    if (sat_gpu_pending()) return 0;
    g_ready = -1;
    if (!(g_vs = sat_gpu_vs("vs_comp")) || !(g_ps = sat_gpu_ps("ps_v2"))) return 0;
    if (!raw(0x80000u, &g_ram, &g_srv[0]) || !raw(5u * (u32)sizeof(SatPlane), &g_plb, &g_srv[1]) || !raw((u32)sizeof g_ln, &g_lnb, &g_srv[2]) ||
        !raw((u32)sizeof g_tl, &g_tb, &g_srv[5]) || !raw((u32)sizeof(VKonst), &g_vk, NULL)) return 0;
    if (!tex(DXGI_FORMAT_R32_UINT, S, &g_rot, &g_srv[3], NULL) || !tex(DXGI_FORMAT_R16_UINT, S, &g_tmap, &g_srv[4], NULL) ||
        !tex(DXGI_FORMAT_R32G32B32A32_UINT, S | T, &g_stk, &g_stk_v, &g_rtv[0]) || !tex(DXGI_FORMAT_R8G8B8A8_UNORM, T, &g_s0, NULL, &g_rtv[1]) ||
        !tex(DXGI_FORMAT_R32G32B32A32_UINT, 0, &g_st16, NULL, NULL) || !tex(DXGI_FORMAT_R8G8B8A8_UNORM, 0, &g_st4, NULL, NULL) ||
        !tex(DXGI_FORMAT_R8G8B8A8_UNORM, 0, &g_lat[0], NULL, NULL) || !tex(DXGI_FORMAT_R8G8B8A8_UNORM, 0, &g_lat[1], NULL, NULL)) return 0;
    g_ready = 1;
    return 1;
}

void sat_v2p_hold(void)
{
    for (int i = 0; g_mode == 2 && sat_gpu_pending() && i < 120000; i++) Sleep(1);
}

int sat_v2p_begin(u32 w, int ready)
{
    static const char *const why_s[3] = {"of high resolution", "while the menu panel shows", "until the shaders are compiled"};
    int why = w > 512u ? 0 : sat_panel_frame() ? 1 : !ready || !make() ? 2 : -1;
    if (why < 0) return g_mode == 2 ? 6 : 2;
    g_decl[why]++;
    if (!(g_logged >> why & 1u)) g_logged |= 1u << why, port_log("vdp2 planes: from vertical blank %u the CPU composes pictures %s\n", sat_vblank_count(), why_s[why]);
    return 0;
}

static u32 R(u32 o) { return ((u32)sat_v2_reg[o] << 8) | sat_v2_reg[o + 1]; }
static u32 vw(u32 a) { return ((u32)sat_v2_vram[a & 0x7ffffu] << 8) | sat_v2_vram[(a + 1u) & 0x7ffffu]; }

/* the lines of one band (bands.h), as rows() makes them: the windows and line scroll, the back screen's colour, the planes
 * that can show (a window hiding one along the whole line drops it; RBG0 with no map dot on it) and RBG0's map dots */
static void lines(void *ctx, unsigned band, unsigned bands)
{
    const SatV2gFrame *f = (const SatV2gFrame *)ctx;
    const SatPlane *pl = (const SatPlane *)f->pl;
    u32 rx[SAT_MAX_W], ry[SAT_MAX_W], x0 = 0u - f->ox, bk = ((R(0xac) & 7u) << 16 | R(0xae)) * 2u, y1 = f->h * (band + 1u) / bands;
    u8 ok[SAT_MAX_W];
    SatRotLine rot;
    rot.line = 0xffffffffu;
    for (u32 y = f->h * band / bands; y < y1; y++) {
        Ln *l = &g_ln[y];
        SatWinLine wl;
        int each;
        sat_win_line(&wl, y, pl);
        l->back = sat_rgb555(vw(bk + (f->bklines ? y * 2u : 0u)));
        memcpy(l->xs, wl.xs, sizeof l->xs), memcpy(l->xw, wl.xw, sizeof l->xw);
        memcpy(l->scx, wl.scx, sizeof l->scx), memcpy(l->scy, wl.scy, sizeof l->scy), memcpy(l->zx, wl.zx, sizeof l->zx);
        l->act = (sat_layer_mask & 1u) && !sat_win_span(&wl, 0, x0, f->ww, &each) ? 0x100u : 0u;
        for (int i = 0; i < f->nact; i++) {
            int n = f->act[i];
            if (sat_win_span(&wl, n + 1, x0, f->ww, &each)) continue;
            if (n == 4) {
                u32 *o = g_rotd + y * f->ww;
                if (!sat_rbg0_row(&rot, y, x0, f->ww, rx, ry, ok)) continue;
                for (u32 x = 0; x < f->ww; x++) o[x] = ok[x] ? (rx[x] & 0x3fffu) | (ry[x] & 0x3fffu) << 14 | 0x80000000u : 0u; /* later masks are 0xfff at most */
            }
            l->act |= 1u << n;
        }
    }
}

/* a staging texture's w x h region into out: 4 words a dot (the stack) or 0x00RRGGBB from RGBA8 */
static void rd_map(ID3D11Texture2D *st, u32 w, u32 h, int words, u32 *out)
{
    D3D11_MAPPED_SUBRESOURCE m;
    if (FAILED(ID3D11DeviceContext_Map(g_gfx.ctx, (ID3D11Resource *)st, 0, D3D11_MAP_READ, 0, &m))) return;
    for (u32 y = 0; y < h; y++) {
        const u8 *s = (const u8 *)m.pData + (size_t)y * m.RowPitch;
        if (words == 4) memcpy(out + (size_t)y * w * 4u, s, (size_t)w * 16u);
        else
            for (u32 x = 0; x < w; x++) out[y * w + x] = (u32)s[x * 4] << 16 | (u32)s[x * 4 + 1] << 8 | s[x * 4 + 2];
    }
    ID3D11DeviceContext_Unmap(g_gfx.ctx, (ID3D11Resource *)st, 0);
}

/* a w x h region read back now (the GPU's work up to here is waited for) */
static void rd(ID3D11Texture2D *src, ID3D11Texture2D *st, u32 w, u32 h, int words, u32 *out)
{
    D3D11_BOX b = {0, 0, 0, w, h, 1};
    ID3D11DeviceContext_CopySubresourceRegion(g_gfx.ctx, (ID3D11Resource *)st, 0, 0, 0, 0, (ID3D11Resource *)src, 0, &b);
    rd_map(st, w, h, words, out);
}

/* an input buffer updated only when it differs from what the GPU holds (sh), or always with --vdp2-sync 1 */
static void up(ID3D11Buffer *b, const void *p, u32 n, void *sh, int *ok)
{
    if (*ok && !g_sync && !memcmp(sh, p, n)) return;
    ID3D11DeviceContext_UpdateSubresource(g_gfx.ctx, (ID3D11Resource *)b, 0, NULL, p, 0, 0);
    memcpy(sh, p, n), *ok = 1, g_up += n;
}

/* VDP2 VRAM: the runs of 4 KB pages that differ from what the GPU holds (whatever wrote them: the game, a DMA, an
 * in-between frame's swap, a save state's load) */
static void vram(void)
{
    int all = !g_ok[0] || g_sync;
    for (u32 a = 0, b; a < 0x80000u; a = b) {
        D3D11_BOX x = {0, 0, 0, 0, 1, 1};
        if (!all && !memcmp(g_vsh + a, sat_v2_vram + a, PG)) {
            b = a + PG;
            continue;
        }
        for (b = a + PG; b < 0x80000u && (all || memcmp(g_vsh + b, sat_v2_vram + b, PG)); b += PG) {}
        x.left = a, x.right = b;
        ID3D11DeviceContext_UpdateSubresource(g_gfx.ctx, (ID3D11Resource *)g_ram, 0, &x, sat_v2_vram + a, 0, 0);
        memcpy(g_vsh + a, sat_v2_vram + a, b - a), g_vup += b - a;
    }
    g_ok[0] = 1;
}

static void now_read(void)
{
    gfx_lock();
    rd(g_now_src, g_st4, g_now_w, g_now_h, 1, sat_frame);
    gfx_unlock();
    g_lazy = 0;
}

/* no reader wants this picture now: sat_frame gets the last one's from its staging copy (made a blank ago, so the GPU is
 * done with it) when it was this size, else this one's now; this one is copied for the next blank */
static void late(const SatV2gFrame *f)
{
    u32 pw, ph, i = g_lat_i ^ 1u;
    ID3D11Texture2D *pic = sat_v2g_pic(&pw, &ph);
    D3D11_BOX b = {0, 0, 0, f->ww, f->h, 1};
    g_lazy1 = pic && pw == f->ww && ph == f->h, g_now_src = g_lazy1 ? pic : g_s0, g_now_w = f->ww, g_now_h = f->h, g_lazy = 1;
    if (g_lat_ok[g_lat_i] && g_lat_w[g_lat_i] == f->ww && g_lat_h[g_lat_i] == f->h) rd_map(g_lat[g_lat_i], f->ww, f->h, 1, sat_frame), g_n_late++;
    else now_read(), g_n_now++, g_why[7]++;
    ID3D11DeviceContext_CopySubresourceRegion(g_gfx.ctx, (ID3D11Resource *)g_lat[i], 0, 0, 0, 0, (ID3D11Resource *)g_now_src, 0, &b);
    ID3D11DeviceContext_Flush(g_gfx.ctx); /* the GPU starts on it now, not at the next wait */
    g_lat_ok[i] = 1, g_lat_w[i] = f->ww, g_lat_h[i] = f->h, g_lat_i = i;
}

int sat_frame_now_for(int why)
{
    if (!g_lazy) return 1;
    now_read(), g_n_asked++, g_why[why & 7]++;
    return g_lazy1;
}

int sat_frame_now(void) { return sat_frame_now_for(6); }

/* ps_v2 over the picture into the stack; remove: Clearer text's lettering left out (the picture shown) */
static void pass(const SatV2gFrame *f, int remove)
{
    ID3D11DeviceContext *cx = g_gfx.ctx;
    ID3D11ShaderResourceView *none[6] = {NULL, NULL, NULL, NULL, NULL, NULL};
    D3D11_VIEWPORT vp;
    g_k.f[0] = remove && f->v2on ? 3 : 0;
    up(g_vk, &g_k, (u32)sizeof g_k, &g_vksh, &g_ok[4]);
    vp.TopLeftX = vp.TopLeftY = 0, vp.Width = (FLOAT)f->ww, vp.Height = (FLOAT)f->h, vp.MinDepth = 0, vp.MaxDepth = 1;
    ID3D11DeviceContext_PSSetShaderResources(cx, 3, 1, none); /* the stack is the target now */
    ID3D11DeviceContext_OMSetRenderTargets(cx, 2, g_rtv, NULL);
    ID3D11DeviceContext_RSSetViewports(cx, 1, &vp);
    ID3D11DeviceContext_RSSetState(cx, NULL);
    ID3D11DeviceContext_OMSetBlendState(cx, NULL, NULL, 0xffffffffu);
    ID3D11DeviceContext_IASetInputLayout(cx, NULL);
    ID3D11DeviceContext_IASetPrimitiveTopology(cx, D3D11_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
    ID3D11DeviceContext_VSSetShader(cx, g_vs, NULL, 0);
    ID3D11DeviceContext_PSSetShader(cx, g_ps, NULL, 0);
    ID3D11DeviceContext_PSSetConstantBuffers(cx, 2, 1, &g_vk);
    ID3D11DeviceContext_PSSetShaderResources(cx, 6, 6, g_srv);
    ID3D11DeviceContext_Draw(cx, 3, 0);
    ID3D11DeviceContext_PSSetShaderResources(cx, 6, 6, none);
    ID3D11DeviceContext_OMSetRenderTargets(cx, 0, NULL, NULL);
}

static const char *lname(u32 id)
{
    static const char *const s[8] = {"the back screen", "the sprite", "NBG0", "NBG1", "NBG2", "NBG3", "RBG0", "?"};
    return s[id & 7u];
}

/* --vdp2 check: the GPU's stack, picture and picture with the lettering against the CPU's; the first 4 pictures that
 * differ are logged with their first dot, its layers and the top plane's registers */
static void compare(const SatV2gFrame *f, int v1, int with)
{
    u32 n = f->ww * f->h, dots = 0, first = 0, kind = 0;
    g_chk++;
    for (u32 i = 0; i < n; i++) {
        u32 k = (u32)(memcmp(g_cstk + i * 4u, sat_v2g_stk + i * 4u, 16) != 0) | (u32)(!v1 && g_cpic[i] != sat_frame[i]) << 1 | (u32)(with && g_cwith[i] != sat_text_with[i]) << 2;
        if (k && !dots++) first = i;
        kind |= k;
    }
    if (!dots) return;
    for (int b = 0; b < 3; b++) g_bad_kind[b] += kind >> b & 1u;
    g_bad_dots += dots;
    if (g_bad++ < 4) {
        u32 x = first % f->ww, y = first / f->ww;
        const u32 *c = sat_v2g_stk + first * 4u, *g = g_cstk + first * 4u;
        int top = (int)(c[3] & 7u) - 2;
        port_log("vdp2 check: picture %u (vertical blank %u) differs at %u dots (stack %u picture %u with-lettering %u), the first at %u,%u: CPU %08x %08x %08x %08x picture %06x, "
                 "GPU %08x %08x %08x %08x picture %06x; with the lettering CPU %06x GPU %06x; top %s, second %s; windows %x+%x %x+%x\n",
                 g_chk, sat_vblank_count(), dots, kind & 1u, kind >> 1 & 1u, kind >> 2, x, y, c[0], c[1], c[2], c[3], sat_frame[first], g[0], g[1], g[2], g[3],
                 v1 ? 0u : g_cpic[first], with ? sat_text_with[first] : 0u, with ? g_cwith[first] : 0u, lname(c[3]), lname(c[3] >> 3), g_ln[y].xs[0], g_ln[y].xw[0], g_ln[y].xs[1], g_ln[y].xw[1]);
        if (top >= 0 && top < 5) {
            const SatPlane *p = (const SatPlane *)f->pl + top;
            port_log("vdp2 check: %s: bitmap %d colours %d cell %d names %d-word priority %d (special %d) calculation %d ratio %d (special %d) scroll %x,%x zoom %x, "
                     "this line %x,%x,%x, map %x\n", lname(c[3]), p->bitmap, p->cc, p->charpx, p->pn1w ? 1 : 2, p->prio, p->sfpr, p->ccen, p->ccratio, p->sfcc,
                     p->scx, p->scy, p->zx, g_ln[y].scx[top], g_ln[y].scy[top], g_ln[y].zx[top], p->map[0]);
        }
    }
}

void sat_v2p_draw(const SatV2gFrame *f, int how)
{
    ID3D11DeviceContext *cx = g_gfx.ctx;
    D3D11_BOX box = {0, 0, 0, f->ww, f->h, 1};
    int check = (how & 4) != 0, v1 = sat_v2g_v1(), lett = f->tmask || f->v2on, with = lett && !v1 && check, rbg = 0, rb;
    /* a reader wants this picture in sat_frame at once (Clearer text reads its dots from the CPU, unless the GPU drew the sprites) */
    int why = g_sync ? 0 : check ? 1 : lett && v1 ? 2 : sat_v2g_drew() ? 3 : -1, now = why >= 0;
    if (now) g_why[why]++;
    g_tcpu = 0, g_fw = f->ww, g_fh = f->h;
    SatWinLine wl;
    for (int i = 0; i < f->nact; i++) rbg |= f->act[i] == 4;
    bands_run(lines, (void *)f);
    sat_win_line(&wl, 0, (const SatPlane *)f->pl); /* the windows' tables (the same on every line) */
    memset(&g_k, 0, sizeof g_k);
    g_k.g[0] = (int)f->ww, g_k.g[1] = (int)f->h, g_k.g[2] = (int)f->ox, g_k.g[3] = g_plant;
    g_k.r[0] = (int)f->ccctl, g_k.r[1] = (int)f->clofen, g_k.r[2] = (int)f->clofsl;
    for (int i = 0; i < f->nact; i++) {
        if (i < 4) g_k.a[i] = f->act[i];
        else g_k.b[0] = f->act[i];
    }
    g_k.b[1] = f->nact;
    for (int l = 0; l < 6; l++) {
        for (int m = 0; m < 4; m++) g_k.b[2] |= (wl.tab[l][m] ? 1 : 0) << (l * 4 + m);
        g_k.b[3] |= (wl.on[l] ? 1 : 0) << l;
    }
    g_k.f[1] = (int)sat_text_v2_bm;
    if (f->v2on) {
        u32 gen;
        const u32 *nm = sat_text_v2_names(&gen);
        g_k.r[3] = (int)gen;
        for (int i = 0; i <= SAT_V2_ITEMS; i++) g_tl[i] = sat_text_v2_layer[i];
        memcpy(g_tl + TL, nm, 4096u * 12u);
    }
    gfx_lock();
    vram();
    up(g_plb, f->pl, 5u * (u32)sizeof(SatPlane), g_plsh, &g_ok[1]);
    up(g_lnb, g_ln, (u32)sizeof g_ln, g_lnsh, &g_ok[2]);
    if (rbg && (g_sync || !g_ok[3] || g_rotk != (f->ww << 16 | f->h) || memcmp(g_rotsh, g_rotd, (size_t)f->ww * f->h * 4u))) {
        ID3D11DeviceContext_UpdateSubresource(cx, (ID3D11Resource *)g_rot, 0, &box, g_rotd, f->ww * 4u, 0);
        memcpy(g_rotsh, g_rotd, (size_t)f->ww * f->h * 4u), g_ok[3] = 1, g_rotk = f->ww << 16 | f->h, g_up += f->ww * f->h * 4u;
    }
    if (f->v2on) {
        ID3D11DeviceContext_UpdateSubresource(cx, (ID3D11Resource *)g_tmap, 0, &box, sat_text_v2_map, f->ww * 2u, 0);
        ID3D11DeviceContext_UpdateSubresource(cx, (ID3D11Resource *)g_tb, 0, NULL, g_tl, 0, 0);
    }
    sat_v2g_consts(f, !v1);
    pass(f, 1);
    if (check) rd(g_stk, g_st16, f->ww, f->h, 4, g_cstk);
    rb = sat_v2g_comp(f, g_stk_v, v1 ? NULL : f->fb, check && !v1 ? 2 : 0, check && !v1 ? g_cpic : now ? sat_frame : NULL);
    if (!rb && !check && now) rd(g_s0, g_st4, f->ww, f->h, 1, sat_frame); /* a picture at the VDP1 target's size: sat_frame without the sprite, as sat_v2g.c's */
    g_lazy = 0;
    if (!now) late(f);
    else g_lat_ok[0] = g_lat_ok[1] = 0, g_n_now++;
    if (with) {
        sat_v2g_consts(f, !v1); /* the colours again (t5): the compose unbinds them */
        pass(f, 0);
        const u8 *src = f->src;
        if (f->tmask && f->src && f->src != f->fb) { /* the lettering's dots from the framebuffer with it, the rest as shown (rows()' tw) */
            const u16 *a = (const u16 *)f->fb, *b = (const u16 *)f->src;
            for (u32 i = 0, n = (f->smask + 1u) / 2u; i < n && i < 0x40000u; i++) g_mix[i] = f->tmask[i] ? b[i] : a[i];
            src = (const u8 *)g_mix;
        }
        sat_v2g_comp(f, g_stk_v, src, 1, check ? g_cwith : sat_text_with);
    }
    gfx_unlock();
    g_pics++;
    if (check) compare(f, v1, with);
    g_rbk_ok = (!check || v1) && (SAT_G(frame) || f->tmask || f->v2on); /* something may draw over sat_frame */
    if (g_rbk_ok) memcpy(g_rbk, sat_frame, (size_t)f->ww * f->h * 4u);
}

int sat_v2p_changed(u32 bytes)
{
    if (!g_rbk_ok || !memcmp(g_rbk, sat_frame, bytes)) return 0;
    g_cpu_shown++;
    return 1;
}

int sat_v2p_late(void)
{
    int r = g_lazy && g_lazy1;
    g_lazy = 0; /* sat_frame, drawn over, is the picture shown now */
    return r;
}

void sat_v2p_standins(const u32 *pos, const u32 *col, u32 n)
{
    if (g_lazy) now_read(), g_n_asked++, g_why[5]++;
    for (u32 i = 0; i < n; i++) sat_frame[pos[i]] = col[i];
    g_tcpu = 1;
    if (g_rbk_ok) memcpy(g_rbk, sat_frame, (size_t)g_fw * g_fh * 4u); /* the stand-ins are not the hook's drawing */
}

int sat_v2p_text_cpu(void) { return g_tcpu; }

void sat_v2p_report(void)
{
    if (!g_mode) return;
    port_log("vdp2 planes: read back at once for --vdp2-sync %u, a check %u, lettering over the GPU's sprites %u, the frame hook drawing lately %u, "
             "a new size %u; asked for while black or loading %u, for Clearer text's stand-ins %u, by others (a kit screen, a capture, a shot) %u\n",
             g_why[0], g_why[1], g_why[2], g_why[3], g_why[7], g_why[4], g_why[5], g_why[6]);
    sat_v2_part_report();
    port_log("vdp2 planes: sat_frame read back at once for %u pictures, a blank late for %u, when asked for %u%s; uploaded a picture: VRAM %.1f KB, "
             "the rest %.1f KB\n", g_n_now, g_n_late, g_n_asked, g_sync ? " (--vdp2-sync 1)" : "", g_pics ? (double)g_vup / 1024.0 / g_pics : 0.0,
             g_pics ? (double)g_up / 1024.0 / g_pics : 0.0);
    port_log("vdp2 planes: %u pictures composed on the GPU, %u shown as the CPU's (the game's frame hook or Clearer text's stand-ins drew over "
             "them); the CPU composed %u of high resolution, %u while the menu panel showed, %u before the shaders were compiled\n",
             g_pics, g_cpu_shown, g_decl[0], g_decl[1], g_decl[2]);
    if (g_mode == 2)
        port_log("vdp2 check: %u pictures compared, %u differ (the stack in %u, the picture in %u, the picture with the lettering in %u), %u dots%s\n", g_chk,
                 g_bad, g_bad_kind[0], g_bad_kind[1], g_bad_kind[2], g_bad_dots, g_plant ? ", with a planted fault" : "");
}
