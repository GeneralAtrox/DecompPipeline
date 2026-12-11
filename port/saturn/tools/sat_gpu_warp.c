/* sat_gpu_warp.c: what the kit's GPU renderer (sat_v1g.c, sat_v1g_rec.c, sat_v2g.c, sat_v2p.c, sat_gpu_hlsl.c) takes from
 * the base and the rest of the kit, for sat_gpu_replay.exe --gpu: a Direct3D 11 device on WARP (Windows' software
 * rasteriser: no window, no swap chain, the same dots on every machine), the base's device state g_gfx with it, the lock
 * (one thread), the presenter's post (nothing is shown), and the kit's switches as a run with no window has them (Clearer
 * text and the menu panel off, the picture read back into sat_frame). With no --gpu no device is made and the kit's
 * GPU files decline every list and picture, so the CPU renderer draws as before.
 *
 * Nearest existing: port/base/present_device.c's gfx_make_device - it makes the device with the window's swap chain and
 * the base's options (a game run); this makes the bare device a headless replay needs, with no window or presenter. */
#include <windows.h>
#include <string.h>
#include "sat.h"
#include "sat_sys.h"
#include "sat_vdp.h"
#include "sat_gpu.h"
#include "sat_gpu_warp.h"

GfxState g_gfx;
int sat_gpu_warp_hw; /* --hw: the machine's own GPU (still no window), to tell a WARP fault from the kit's */
static int g_on;     /* --gpu: the device was made */

int sat_gpu_warp_open(void)
{
    static const D3D_FEATURE_LEVEL want = D3D_FEATURE_LEVEL_11_0;
    D3D_FEATURE_LEVEL got;
    if (g_gfx.dev) return 1;
    if (FAILED(D3D11CreateDevice(NULL, sat_gpu_warp_hw ? D3D_DRIVER_TYPE_HARDWARE : D3D_DRIVER_TYPE_WARP, NULL, 0, &want, 1, D3D11_SDK_VERSION, &g_gfx.dev, &got, &g_gfx.ctx)))
        return g_gfx.dev = NULL, g_gfx.ctx = NULL, 0;
    g_gfx.headless = 1, g_gfx.warp = !sat_gpu_warp_hw, g_on = 1;
    return 1;
}

/* the kit's GPU switches as a game run takes them (sat_v1g_option), then the shaders compiled before the first list (a play
 * run's warm-up draws on the CPU until they are; a replay waits for them, at most 2 minutes) */
int sat_gpu_warp_arm(int nopt, const char *const *opt)
{
    if (!sat_gpu_warp_open()) return 0;
    sat_v1g_option("--vdp1", "gpu"), sat_v1g_option("--vdp1-scale", "1"), sat_v1g_option("--vdp2", "gpu"), sat_v1g_option("--vdp2-sync", "1");
    for (int i = 0; i + 1 < nopt; i += 2) sat_v1g_option(opt[i], opt[i + 1]); /* --vdp1-plant N, --vdp2 soft, --vdp2-plant N */
    for (int i = 0; sat_gpu_pending() && i < 120000; i++) Sleep(1);
    return !sat_gpu_pending();
}

/* the GPU's VDP1 target for framebuffer fb read back into it (the chip's big-endian words), 1 if the GPU drew the list */
int sat_gpu_warp_v1_back(u8 *fb)
{
    int ox = 0;
    ID3D11ShaderResourceView *srv = sat_v1g_shown(fb, &ox);
    ID3D11Resource *res = NULL;
    ID3D11Texture2D *st = NULL;
    D3D11_TEXTURE2D_DESC t;
    D3D11_MAPPED_SUBRESOURCE m;
    int ok = 0;
    if (!srv || ox) return 0;
    ID3D11ShaderResourceView_GetResource(srv, &res);
    ID3D11Texture2D_GetDesc((ID3D11Texture2D *)res, &t);
    t.BindFlags = 0, t.Usage = D3D11_USAGE_STAGING, t.CPUAccessFlags = D3D11_CPU_ACCESS_READ, t.MiscFlags = 0;
    if (SUCCEEDED(ID3D11Device_CreateTexture2D(g_gfx.dev, &t, NULL, &st))) {
        ID3D11DeviceContext_CopyResource(g_gfx.ctx, (ID3D11Resource *)st, res);
        if (SUCCEEDED(ID3D11DeviceContext_Map(g_gfx.ctx, (ID3D11Resource *)st, 0, D3D11_MAP_READ, 0, &m))) {
            const u32 interlace = (u32)sat_replay_v1_interlace(), bytes = (u32)sat_replay_v1_bytes();
            const u32 parity = interlace ? (u32)sat_replay_v1_parity() : 0u;
            for (u32 y = 0; y < 256u; y++) {
                const u16 *row = (const u16 *)((const u8 *)m.pData + ((y << interlace) + parity) * m.RowPitch);
                for (u32 x = 0; x < t.Width; x++) {
                    u8 *dot = fb + y * 1024u + x * (2u - bytes);
                    if (bytes) dot[0] = (u8)row[x];
                    else dot[0] = (u8)(row[x] >> 8), dot[1] = (u8)row[x];
                }
            }
            ID3D11DeviceContext_Unmap(g_gfx.ctx, (ID3D11Resource *)st, 0);
            ok = 1;
        }
        ID3D11Texture2D_Release(st);
    }
    ID3D11Resource_Release(res);
    return ok;
}

/* the base: one thread holds the device, nothing is presented, the screen is the frame (sat_v1g.c's scale Screen is not asked) */
void gfx_lock(void) {}
void gfx_unlock(void) {}
void gfx_screen_rect(u32 w, u32 h, f32 wide_k, f32 tall_k, u32 r[4]) { (void)wide_k, (void)tall_k, r[0] = r[1] = 0, r[2] = w, r[3] = h; }
void cpu_present_post_gpu(void *texture, unsigned tw, unsigned th, unsigned w, unsigned h, u32 vb, unsigned sw)
{
    (void)texture, (void)tw, (void)th, (void)w, (void)h, (void)vb, (void)sw;
}

/* the kit's switches as a run with no window has them */
int sat_video_headless(void) { return 1; }
int sat_text_wanted(void) { return 0; }
int sat_panel_on;
int sat_wide_ox;
const u32 *sat_text_v2_names(u32 *gen) { static u32 none[4096 * 3]; *gen = 0; return none; }
int sat_gpu_warp_on(void) { return g_on; }
