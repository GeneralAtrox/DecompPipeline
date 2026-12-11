/* Draws a scene into the frame target, in the PowerVR's order per pass: the background (a clear to the plane's
 * colour and depth), opaque, punch-through, the opaque modifier volumes (pvr_modvol.c), translucent, and its
 * modifier volumes (pvr_modvol.c, on the autosort fragments).
 * Translucent polygons are sorted per pixel in a pass with autosort (pvr_oit.c), else drawn in submission order
 * (then the translucent modifier volumes are a to-do).
 *
 * One vertex buffer and one per-batch state buffer are uploaded per scene; each batch is one draw with its
 * texture, sampler, blend, depth state and scissor. */
#include "pvr_pipeline.h"
#include "pvr_fcap.h"
#include "platform.h"
#include "prof.h"
#include "play_stats.h"
#include <d3d11_1.h> /* ClearView, for a clear within the global clip */

#define DEPTH_NEVER 0u
#define STENCIL_SHADOW 0x80u

static PvrScene g_scenes[PVR_SLOTS], *g_sc = g_scenes; /* a scene per slot of the frame (pvr_blend_hold.c) */
static int g_failed, g_gpu_blend;
static ID3D11ShaderResourceView **g_kept; /* a blended slot's own textures */

/* Fills the frame with the background colour; with a global clip smaller than the screen only inside it, so the rest
 * keeps what earlier scenes drew there, as the hardware's frame buffer does (split-screen views drawn on alternate
 * frames). In a wider or taller frame a scene that draws nothing past the screen (a menu's 2D art) has the border
 * colour around it (the plane there was hidden by the art); a scene drawing nothing fills the frame (a grey box). */
int g_pvr_framed; /* the scene drawn last left the bars around the screen to the border colour (gfx.h) */
static void clear_background(const f32 bg[4])
{
    ID3D11DeviceContext1 *c1;
    D3D11_RECT r;
    u32 x0 = g_pvr_drawn->clip[0], y0 = g_pvr_drawn->clip[1], x1 = g_pvr_drawn->clip[2] + 1u, y1 = g_pvr_drawn->clip[3] + 1u;
    int full = x0 == 0u && x1 >= 640u, fully = y0 == 0u && y1 >= 480u;
    int framed = g_pvr_framed = full && fully && !g_sc->beyond && g_sc->nvtx && (port_widescreen() > 1.0f || port_tallscreen() > 1.0f);
    if ((full && fully && !framed) ||
        FAILED(ID3D11DeviceContext_QueryInterface(g_gfx.ctx, &IID_ID3D11DeviceContext1, (void **)&c1))) {
        ID3D11DeviceContext_ClearRenderTargetView(g_gfx.ctx, g_gfx.draw_rtv, bg);
        return;
    }
    if (framed) {
        f32 border[4];
        pvr_argb_float(gfx_border() | 0xff000000u, border);
        ID3D11DeviceContext_ClearRenderTargetView(g_gfx.ctx, g_gfx.draw_rtv, border);
        full = fully = 0;
    }
    r.left = pvr_draw_x(x0, full);
    r.right = pvr_draw_x(x1 < 640u ? x1 : 640u, full);
    r.top = pvr_draw_y(y0, fully);
    r.bottom = pvr_draw_y(y1 < 480u ? y1 : 480u, fully);
    pvr_frame_share_clip(&r);
    ID3D11DeviceContext1_ClearView(c1, (ID3D11View *)g_gfx.draw_rtv, bg, &r, 1);
    ID3D11DeviceContext1_Release(c1);
}

static void draw_list(u32 pass, u32 list, int autosort)
{
    const PvrScene *s = g_sc;
    if (g_pvr_fcap_scene) pvr_capture_list(pass, list);
    for (u32 i = s->range[pass][list][0]; i < s->range[pass][list][1]; i++) {
        const PvrBatch *b = &s->batch[i];
        ID3D11SamplerState *smp;
        u64 t;
        u32 mode = pvr_depth_mode(list, b->isp, autosort);
        if (!b->count || mode == DEPTH_NEVER) {
            if (g_pvr_fcap_scene) pvr_capture_skip(b->count ? "depth never" : "empty or culled TA batch", 1);
            continue;
        }
        t = perf_timer_begin();
        smp = pvr_sampler_state(b->tsp, b->uv_out, pvr_tex_pack_mode(g_pvr_batch_srvs[i]));
        ID3D11DeviceContext_PSSetShaderResources(g_gfx.ctx, 0, 1, &g_pvr_batch_srvs[i]);
        ID3D11DeviceContext_PSSetSamplers(g_gfx.ctx, 0, 1, &smp);
        ID3D11DeviceContext_OMSetBlendState(g_gfx.ctx, pvr_blend_state(list, b->tsp), NULL, 0xffffffffu);
        ID3D11DeviceContext_OMSetDepthStencilState(
            g_gfx.ctx, pvr_depth_state(list, b->isp, g_pvr_debug & PVR_DBG_NODEPTH ? 7u : mode),
            b->flags & PVR_BF_SHADOW ? STENCIL_SHADOW : 0u);
        pvr_scissor(b);
        perf_timer_end(PVR_T_STATES, t);
        if (g_pvr_fcap_scene && !pvr_capture_draw(s, b, g_pvr_batch_srvs[i] != NULL, autosort)) continue;
        t = perf_timer_begin();
        ID3D11DeviceContext_Draw(g_gfx.ctx, b->count, b->first);
        perf_timer_end(PVR_T_DRAW, t);
    }
}

static void draw_translucent(const PvrPass *pass, u32 p)
{
    const u32 *r = g_sc->range[p][PVRX_LIST_TRANSLUCENT];
    if (pass->autosort && r[1] > r[0] && pvr_oit_begin(g_pvr_dsv)) {
        u64 t;
        draw_list(p, PVRX_LIST_TRANSLUCENT, 1);
        t = perf_timer_begin();
        if (g_pvr_fcap_scene) pvr_capture_list(p, PVRX_LIST_TRANS_MOD);
        if (pvr_modvol_trans_needed(g_sc, p)) pvr_modvol_trans_draw(g_sc, p);
        pvr_oit_resolve();
        perf_timer_end(PVR_T_PASSES, t);
        pvr_bind_pipeline(g_gpu_blend);
    } else {
        if (g_pvr_fcap_scene) pvr_capture_list(p, PVRX_LIST_TRANS_MOD);
        if (pvr_modvol_trans_needed(g_sc, p)) pvr_todo("pvr: translucent modifier volumes without autosort");
        draw_list(p, PVRX_LIST_TRANSLUCENT, pass->autosort);
    }
}

static int draw_scene(const PvrPass *passes, int reuse)
{
    ID3D11DeviceContext *cx = g_gfx.ctx;
    f32 bg[4], scale;
    u64 t;
    if (!pvr_upload_scene(g_sc, reuse, g_kept, &scale)) return 0;
    pvr_argb_float(g_pvr_drawn->bg_argb[0] | 0xff000000u, bg);
    t = perf_timer_begin();
    if (!g_pvr_keep) {
        clear_background(bg);
        if (g_pvr_fcap_scene) pvr_capture_clear("background", 0, bg, 0.0f);
    }
    perf_timer_end(PVR_T_CLEAR, t);
    pvr_bind_pipeline(g_gpu_blend);
    for (u32 p = 0; p < g_sc->passes; p++) {
        t = perf_timer_begin();
        if (p == 0 || passes[p].z_clear) {
            f32 depth = g_pvr_drawn->bg_xyz[0][2] * scale;
            if (depth > 1.0f) depth = 1.0f;
            ID3D11DeviceContext_ClearDepthStencilView(cx, g_pvr_dsv, D3D11_CLEAR_DEPTH | D3D11_CLEAR_STENCIL, depth, 0);
            if (g_pvr_fcap_scene) pvr_capture_clear("depth_stencil", p, NULL, depth);
        }
        perf_timer_end(PVR_T_CLEAR, t);
        draw_list(p, PVRX_LIST_OPAQUE, 0);
        draw_list(p, PVRX_LIST_PUNCH, 0);
        if (g_sc->range[p][PVRX_LIST_OPAQUE_MOD][1] > g_sc->range[p][PVRX_LIST_OPAQUE_MOD][0]) {
            t = perf_timer_begin();
            if (g_pvr_fcap_scene) pvr_capture_list(p, PVRX_LIST_OPAQUE_MOD);
            pvr_modvol_draw(g_sc, p, g_pvr_frame_cb);
            perf_timer_end(PVR_T_PASSES, t);
            pvr_bind_pipeline(g_gpu_blend);
        }
        draw_translucent(&passes[p], p);
    }
    ID3D11DeviceContext_OMSetRenderTargets(cx, 0, NULL, NULL);
    return 1;
}

const PvrState *g_pvr_drawn = &g_pvr;
int pvr_render(const PvrPass *passes, u32 count)
{
    port_vram_sync(); /* what guest code stored into texture memory since the last render */
    u64 pt = prof_begin(PROF_D3D);
    int early = !g_fcap_on && !g_pvr_capture_request && pvr_slot_alone() &&
        pvr_blend_early_parse(g_scenes, passes, count); /* --interp-early: parsed, paired */
    u64 lt = perf_timer_begin();
    gfx_lock();
    perf_timer_end(PVR_T_LOCK, lt);
    pvr_slot_begin(), g_sc = &g_scenes[pvr_slot()]; /* a split screen's view: its own slot */
    port_extra_thread_hold(); /* no in-between frame until this one has been counted (--present-thread) */
    play_stats_draw(1);
    pvr_hold_reset(), pvr_take_keep();
    if (!early && extra_scene()) pvr_blend_keep(g_sc); /* the scene before this one (--interp-scene) */
    if (g_pvr_capture_request) fcap_poll_frame(g_gfx.frames);
    if (g_fcap_on || g_pvr_pack_pending) pvr_capture_scene(passes, count);
    early ? pvr_blend_early_take(g_sc) : ta_parse(g_sc, passes, count);
    if (!g_gfx.frame_rtv) {
        g_pvr_fcap_scene = 0;
        prof_end(pt);
        play_stats_draw(0);
        gfx_unlock();
        return 0;
    }
    prof_gpu_begin();
    if (!g_failed && !draw_scene(passes, 0)) {
        port_log("pvr: the Direct3D pipeline could not be set up; frames stay the background colour\n");
        g_failed = 1;
    }
    if (g_failed) gfx_clear(g_pvr.bg_argb[0]);
    else gfx_resolve();
    if (extra_scene() && !g_failed) pvr_retain(g_pvr_batch_srvs, g_sc->nbatch, passes, count);
    if (g_pvr_fcap_scene) {
        if (!(g_pvr_capture_ok = pvr_capture_present())) pvr_capture_skip("frame readback failed", 0);
        g_pvr_fcap_scene = 0;
    }
    pvr_keep_frame(), pvr_frame_bars();
    prof_gpu_end();
    prof_end(pt);
    play_stats_draw(0);
    if (!pvr_slot_partial()) port_extra_thread_rendered();
    gfx_unlock();
    return !g_failed;
}

/* One slot of an in-between frame: its scene blended (pvr_blend.c), with the textures and registers it was drawn with
 * (the game may be writing g_pvr: --present-thread). Of several, each puts its batch states up again, blended by the CPU */
static int draw_slot(u32 slot, f32 alpha, int multi)
{
    PvrScene *s = g_sc = &g_scenes[slot];
    PvrVtx *own = s->vtx;
    ID3D11ShaderResourceView **srv = g_pvr_batch_srvs, **kept;
    const PvrPass *passes;
    const PvrVtx *mixed;
    f32 top = s->max_z;
    u32 n;
    int ok;
    g_pvr_drawn = pvr_retained(slot, &kept, &n, &passes, &g_pvr_keep);
    if (n != s->nbatch) return 0;
    *(multi ? &g_kept : &g_pvr_batch_srvs) = kept;
    g_gpu_blend = !multi && pvr_blend_gpu_ready(s, alpha); /* --interp-gpu */
    mixed = g_gpu_blend ? NULL : pvr_blend_vertices(s, alpha, NULL);
    if (mixed) s->vtx = (PvrVtx *)mixed;
    for (u32 i = 0; mixed && i < s->nvtx; i++) /* a vertex the tick before had nearer (a floor the eye was over): */
        if (mixed[i].z > s->max_z && mixed[i].z <= top * 4.0f) s->max_z = mixed[i].z; /* in the depth range, not clipped */
    ok = draw_scene(passes, multi ? 3 : g_gpu_blend ? 2 : 1);
    s->vtx = own, s->max_z = top, g_pvr_batch_srvs = srv, g_kept = NULL, g_gpu_blend = 0;
    return ok;
}

/* An in-between frame (--interp-scene): every slot of the frame drawn last, each blended */
int pvr_blend_draw(f32 alpha)
{
    PvrScene *cur = g_sc;
    u32 slots = pvr_slots();
    int keep = g_pvr_keep, ok = 1;
    u64 pt;
    if (!g_gfx.frame_rtv || g_failed || slots > PVR_SLOTS) return 0;
    pt = prof_begin(PROF_D3D);
    pvr_hold_begin();
    for (u32 i = 0; ok && i < slots; i++) ok = draw_slot(i, alpha, slots > 1u);
    g_sc = cur, g_pvr_drawn = &g_pvr, g_pvr_keep = keep;
    prof_end(pt);
    if (ok) { gfx_resolve(); if (g_pvr_framed && gfx_edges_on()) gfx_carry_edges(); }
    if (ok) gfx_capture_extra(), gfx_show();
    return ok != 0;
}

/* Whether an in-between frame can be drawn now: the frame is whole, there is an old scene (of several slots, each blends
 * by its parts), its first render cleared the frame, and no movie overlay (drawn when a frame is counted) is on. */
int pvr_blend_ready(void)
{
    u32 n = pvr_slots();
    int ok = !g_failed && !pvr_slot_partial() && n <= PVR_SLOTS && pvr_blend_have() && !gfx_movie_on();
    for (u32 i = 0; ok && n > 1u && i < n; i++) ok = g_scenes[i].has_from;
    return ok && (n > 1u ? !pvr_slot_keeps(0u) : !g_pvr_keep);
}
