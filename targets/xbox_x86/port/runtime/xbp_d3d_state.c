/* D3D8's state (xbp_d3d.h): render, texture-stage and transform state kept for the draws; stream, index, texture and
 * shader bindings; the frame's end (D3DDevice_Swap: the vertical-blank callback, the picture shown, the tick's end);
 * the device's capabilities. A state the draws do not use yet is taken and dropped.
 *
 * Nearest existing: targets/gamecube_ppc/port/runtime/gc_gx_state.c (the GameCube's state, from its FIFO registers). */
#include <windows.h>
#include <string.h>
#include "xbp_d3d.h"
#include "base.h"
#include "host.h"

#define SIMPLE(m) g_xd.simple[((m) - 0x300u) / 4u]

extern const u32 xbp_d3d_vblank_offset;
extern const u32 xbp_d3d_tss_slot;

/* Inline XDK setters write into guest RAM while public setters are cut
 * into the host runtime. Pull deferred texture state at draw boundaries. */
void xbp_d3d_tss_sync(void)
{
    if (!g_xd.tss_guest) return;
    const u8 *table = xbp_ram(g_xd.tss_guest, sizeof g_xd.tss);
    if (!table) return;
    for (u32 stage = 0; stage < 4u; stage++) {
        u32 states[32];
        memcpy(states, table + stage * sizeof states, sizeof states);
        if (!states[12] || states[12] > 26u) continue;
        for (u32 state = 0; state < 32u; state++) {
            if (g_xd.tss[stage][state] == states[state]) continue;
            g_xd.tss[stage][state] = states[state];
            XBP_MARK(g_xd.tss[stage][state]);
        }
    }
}

static void set_tss(u32 stage, u32 index, u32 value)
{
    g_xd.tss[stage][index] = value;
    XBP_MARK(g_xd.tss[stage][index]);
    if (g_xd.tss_guest) wr32(g_xd.tss_guest + (stage * 32u + index) * 4u, value);
}

static u32 vblank_event(void)
{
    return g_xd.device && xbp_d3d_vblank_offset ? g_xd.device + xbp_d3d_vblank_offset : 0;
}

void xbp_d3d_state_init(void)
{
    u32 event = vblank_event();
    g_xd.tss_guest = xbp_d3d_tss_slot;
    if (event) {
        wr32(event, 0x00040000u); /* notification event, four dwords */
        wr32(event + 4u, 0);
        wr32(event + 8u, event + 8u);
        wr32(event + 12u, event + 8u);
    }
    for (u32 i = 0; i < 10u; i++) {
        memset(g_xd.xf[i], 0, sizeof g_xd.xf[i]);
        g_xd.xf[i][0] = g_xd.xf[i][5] = g_xd.xf[i][10] = g_xd.xf[i][15] = 1.0f;
    }
    g_xd.fog.mode = 0x2601u;
    g_xd.fog.params[0] = 2.0f;
    SIMPLE(0x354u) = 0x203u, SIMPLE(0x33Cu) = 0x207u, SIMPLE(0x344u) = 1u, SIMPLE(0x348u) = 0;
    SIMPLE(0x35Cu) = 1u, SIMPLE(0x358u) = 0x01010101u, SIMPLE(0x350u) = 0x8006u;
    g_xd.cull = 0x901u, g_xd.front = 0x900u, g_xd.zenable = 1u, g_xd.fill = 0x1B02u, g_xd.tfactor = 0xFFFFFFFFu;
    g_xd.vp[2] = (f32x)g_xd.bb_w, g_xd.vp[3] = (f32x)g_xd.bb_h, g_xd.vp[5] = 1.0f;
    g_xd.tss[0][12] = 4u, g_xd.tss[0][14] = 2u, g_xd.tss[0][15] = 1u, g_xd.tss[0][16] = 2u, g_xd.tss[0][18] = 2u;
    g_xd.tss[0][19] = 1u;
    for (u32 s = 1; s < 4u; s++) {
        g_xd.tss[s][12] = g_xd.tss[s][16] = 1u;
        g_xd.tss[s][XBP_TSS_TEXCOORD] = s;
    }
}

static int fog_method(u32 method, u32 value)
{
    u32 *state;
    f32x *parameter;
    switch (method) {
    case 0x029Cu: state = &g_xd.fog.mode; break;
    case 0x02A0u: state = &g_xd.fog.gen; break;
    case 0x02A4u: state = &g_xd.fog.enable; break;
    case 0x02A8u: state = &g_xd.fog.color; break;
    default:
        if (method >= 0x09C0u && method <= 0x09C8u)
            parameter = &g_xd.fog.params[(method - 0x09C0u) / 4u];
        else if (method >= 0x09D0u && method <= 0x09DCu)
            parameter = &g_xd.fog.plane[(method - 0x09D0u) / 4u];
        else return 0;
        memcpy(parameter, &value, sizeof value);
        XBP_MARK(*parameter);
        return 1;
    }
    *state = value;
    XBP_MARK(*state);
    return 1;
}

int xbp_d3d_simple_state(u32 method, u32 value)
{
    if (method < 0x300u || method >= 0x300u + 4u * 0x60u) return fog_method(method, value);
    SIMPLE(method) = value;
    XBP_MARK(SIMPLE(method));
    return 1;
}

/* D3DDevice_SetRenderState_Simple: fastcall, ecx the NV2A method (push-buffer encoded), edx the value */
static int h_simple(XbCpu *c, u32 *r)
{
    xbp_d3d_simple_state(c->ecx & 0x1FFCu, c->edx);
    *r = 0;
    return 1;
}

typedef struct RsEnt {
    const char *name;
    u32 *field;
} RsEnt;

static int one_value(const char *name, XbCpu *c, u32 *r)
{
    static const RsEnt rs[] = {
        {"D3DDevice_SetRenderState_CullMode", &g_xd.cull}, {"D3DDevice_SetRenderState_FrontFace", &g_xd.front},
        {"D3DDevice_SetRenderState_ZEnable", &g_xd.zenable}, {"D3DDevice_SetRenderState_FillMode", &g_xd.fill},
        {"D3DDevice_SetRenderState_TextureFactor", &g_xd.tfactor}, {"D3DDevice_SetRenderState_StencilEnable", &g_xd.stencil},
        {NULL, NULL}};
    if (strncmp(name, "D3DDevice_SetRenderState_", 25) && strncmp(name, "D3DDevice_SetTextureState_", 26)) return -1;
    for (const RsEnt *e = rs; e->name; e++)
        if (!strcmp(e->name, name)) {
            *e->field = D3A(0);
            XBP_MARK(*e->field);
        }
    if (!strcmp(name, "D3DDevice_SetTextureState_TexCoordIndex"))
        set_tss(D3A(0) & 3u, XBP_TSS_TEXCOORD, D3A(1));
    if (!strcmp(name, "D3DDevice_SetTextureState_BumpEnv")) {
        u32 state = D3A(1);
        if (state >= 22u && state <= 27u) set_tss(D3A(0) & 3u, state, D3A(2));
    }
    if (!strcmp(name, "D3DDevice_SetRenderState_FogColor")) {
        u32 argb = D3A(0);
        fog_method(0x02A8u, (argb & 0xFF00FF00u) | ((argb >> 16) & 255u) | ((argb & 255u) << 16));
    }
    if (!strcmp(name, "D3DDevice_SetRenderState_FogEnable")) fog_method(0x02A4u, D3A(0));
    *r = 0;
    return 1;
}

static int h_tss(XbCpu *c, u32 *r)
{
    set_tss(D3A(0) & 3u, D3A(1) & 31u, D3A(2));
    return *r = 0, 1;
}

static int h_set_transform(XbCpu *c, u32 *r)
{
    const u8 *m = xbp_ram(D3A(1), 64u);
    if (D3A(0) < 10u && m) {
        memcpy(g_xd.xf[D3A(0)], m, 64u);
        XBP_MARK(g_xd.xf[D3A(0)]);
    }
    *r = 0;
    return 1;
}

static int h_get_transform(XbCpu *c, u32 *r)
{
    u8 *m = xbp_ram(D3A(1), 64u);
    if (D3A(0) < 10u && m) memcpy(m, g_xd.xf[D3A(0)], 64u);
    *r = 0;
    return 1;
}

/* D3DVIEWPORT8: X Y Width Height (DWORD) MinZ MaxZ (float) */
static int h_viewport(XbCpu *c, u32 *r)
{
    u32 p = D3A(0);
    for (u32 k = 0; k < 4u; k++) g_xd.vp[k] = (f32x)rd32(p + 4u * k);
    for (u32 k = 4; k < 6u; k++) {
        u32 b = rd32(p + 4u * k);
        memcpy(&g_xd.vp[k], &b, 4);
    }
    XBP_MARK(g_xd.vp);
    *r = 0;
    return 1;
}

static int h_get_viewport(XbCpu *c, u32 *r)
{
    u32 p = D3A(0);
    u8 *out = xbp_ram(p, 24u);
    if (!p || !out) return *r = 0x8876086Cu, 1;
    for (u32 k = 0; k < 4u; k++) wr32(p + 4u * k, (u32)g_xd.vp[k]);
    memcpy(out + 16u, g_xd.vp + 4u, 8u);
    return *r = 0, 1;
}

/* D3DDevice_GetViewportOffsetAndScale(pOffset, pScale): D3DVECTOR4s, depth in the 24-bit buffer's units */
static int h_vp_offset_scale(XbCpu *c, u32 *r)
{
    f32x o[4] = {g_xd.vp[0] + g_xd.vp[2] * 0.5f, g_xd.vp[1] + g_xd.vp[3] * 0.5f, g_xd.vp[4] * 16777215.0f, 0};
    f32x s[4] = {g_xd.vp[2] * 0.5f, -g_xd.vp[3] * 0.5f, (g_xd.vp[5] - g_xd.vp[4]) * 16777215.0f, 1.0f};
    u8 *po = xbp_ram(D3A(0), 16u), *ps = xbp_ram(D3A(1), 16u);
    if (po) memcpy(po, o, 16u);
    if (ps) memcpy(ps, s, 16u);
    *r = 0;
    return 1;
}

static int h_texture(XbCpu *c, u32 *r)
{
    u32 stage = D3A(0) & 3u;
    g_xd.tex[stage] = D3A(1);
    XBP_MARK(g_xd.tex[stage]);
    return *r = 0, 1;
}
static int h_palette(XbCpu *c, u32 *r)
{
    u32 stage = D3A(0) & 3u;
    g_xd.pal[stage] = D3A(1);
    XBP_MARK(g_xd.pal[stage]);
    return *r = 0, 1;
}
static int h_stream(XbCpu *c, u32 *r)
{
    u32 stream = D3A(0) & 15u;
    g_xd.stream[stream] = D3A(1);
    g_xd.stride[stream] = D3A(2);
    XBP_MARK(g_xd.stream[stream]);
    XBP_MARK(g_xd.stride[stream]);
    return *r = 0, 1;
}
extern const u32 xbp_d3d_index_data_slot;

void xbp_d3d_sync_indices(void)
{
    if (xbp_d3d_index_data_slot)
        wr32(xbp_d3d_index_data_slot, g_xd.ib ? rd32(g_xd.ib + 4u) : 0u);
}

static int h_indices(XbCpu *c, u32 *r)
{
    g_xd.ib = D3A(0), g_xd.base_vertex = D3A(1);
    XBP_MARK(g_xd.ib);
    XBP_MARK(g_xd.base_vertex);
    xbp_d3d_sync_indices();
    *r = 0;
    return 1;
}
static int h_vshader(XbCpu *c, u32 *r)
{
    g_xd.vshader = D3A(0);
    XBP_MARK(g_xd.vshader);
    return *r = 0, 1;
}
static int h_get_vshader(XbCpu *c, u32 *r) { wr32(D3A(0), g_xd.vshader); return *r = 0, 1; }

static int h_constant_mode(XbCpu *c, u32 *r)
{
    g_xd.constant_mode = D3A(0);
    XBP_MARK(g_xd.constant_mode);
    return *r = 0, 1;
}
static int h_vbcb(XbCpu *c, u32 *r) { g_xd.vbcb = D3A(0); *r = 0; return 1; }

/* D3DDevice_SetRenderTarget(pRenderTarget, pNewZStencil): NULL keeps that one */
static int h_render_target(XbCpu *c, u32 *r)
{
    if (D3A(0)) g_xd.rt = D3A(0);
    g_xd.zs = D3A(1);
    *r = 0;
    return 1;
}

/* Vertical blanks at 60 Hz of the real clock (or one per call on the fixed clock): each one passed is told to the title's
 * callback (D3DVBLANKDATA: VBlank, Swap, Flags); wait: block until the next one, as BlockUntilVerticalBlank does */
static u64 s_vb_next;
static u32 s_vblanks;

static void vblank_one(XbCpu *c)
{
    u32 event = vblank_event();
    if (event) wr32(event + 4u, 1);
    s_vblanks++;
    if (!g_xd.vbcb) return;
    if (!g_xd.vbdata) g_xd.vbdata = xbp_d3d_object(16u);
    wr32(g_xd.vbdata, s_vblanks), wr32(g_xd.vbdata + 4u, g_xd.frames), wr32(g_xd.vbdata + 8u, 0);
    xbp_guest_call(c, g_xd.vbcb, 1, &g_xd.vbdata);
}

static void vblanks(XbCpu *c, int wait, u64 deadline)
{
    u64 now = xbp_now_ms() * 3u, step = 50u; /* thirds of a millisecond: 60 Hz is 50 */
    if (host_fixed_clock()) {
        if (wait) vblank_one(c);
        return;
    }
    if (!s_vb_next) s_vb_next = now + step;
    if (wait && now < s_vb_next) { /* the console's wait for its display: the other threads run meanwhile */
        u64 next = (s_vb_next + 2u) / 3u;
        xbp_thread_yield(XBP_Y_DELAY, deadline && deadline < next ? deadline : next, 0);
        now = xbp_now_ms() * 3u;
    }
    for (u32 n = 0; now >= s_vb_next && n < 8u; n++) {
        s_vb_next += step;
        vblank_one(c);
    }
    if (now >= s_vb_next) s_vb_next = now + step; /* far behind (a load): no burst of callbacks */
}

void xbp_interrupts(XbCpu *c, u32 esp)
{
    u32 saved = c->esp;
    if (!g_xd.device || host_fixed_clock()) return;
    c->esp = esp; /* the callback runs below the interrupted code's live stack */
    vblanks(c, 0, 0);
    c->esp = saved;
}

int xbp_d3d_wait_vblank(XbCpu *c, u32 body, u64 deadline)
{
    if (!body || body != vblank_event()) return 0;
    vblanks(c, 1, deadline);
    return 1;
}

static int h_vblank_wait(XbCpu *c, u32 *r) { vblanks(c, 1, 0); *r = 0; return 1; }

/* D3DDevice_Swap(Flags): the frame ends */
static int h_swap(XbCpu *c, u32 *r)
{
    g_xd.frames++;
    vblanks(c, 0, 0);
    xbp_gpu_present();
    xbp_shot_frame(g_xd.frames);
    if (g_xd.frames <= 3u || g_xd.frames % 600u == 0) port_log("d3d frame %u: %u draws so far\n", g_xd.frames, g_xd.draws);
    xbp_tick_end();
    *r = g_xd.frames;
    return 1;
}

/* D3DDevice_GetDeviceCaps(pCaps): a D3DCAPS8 with every capability bit set and the console's limits */
static int h_caps(XbCpu *c, u32 *r)
{
    u32 p = D3A(0);
    f32x f = 64.0f;
    u32 fb;
    for (u32 k = 0; k < 0xD4u; k += 4u) wr32(p + k, 0xFFFFFFFFu);
    memcpy(&fb, &f, 4);
    wr32(p, 1u), wr32(p + 4u, 0), wr32(p + 0x58u, 4096u), wr32(p + 0x5Cu, 4096u), wr32(p + 0x60u, 512u);
    wr32(p + 0x64u, 8192u), wr32(p + 0x68u, 4096u), wr32(p + 0x6Cu, 8u), wr32(p + 0x84u, 0), wr32(p + 0x94u, 4u);
    wr32(p + 0x98u, 4u), wr32(p + 0xA0u, 8u), wr32(p + 0xA4u, 4u), wr32(p + 0xA8u, 4u), wr32(p + 0xACu, 0);
    wr32(p + 0xB0u, fb), wr32(p + 0xB4u, 0xFFFFFu), wr32(p + 0xB8u, 0xFFFFu), wr32(p + 0xBCu, 16u), wr32(p + 0xC0u, 255u);
    wr32(p + 0xC4u, 0xFFFE0101u), wr32(p + 0xC8u, 192u), wr32(p + 0xCCu, 0xFFFF0101u), wr32(p + 0xD0u, 0x3F800000u);
    *r = 0;
    return 1;
}

static int h_ok(XbCpu *c, u32 *r) { (void)c; *r = 0; return 1; }

typedef struct StEnt {
    const char *name;
    int (*h)(XbCpu *c, u32 *r);
} StEnt;

static const StEnt ST[] = {
    {"D3DDevice_SetRenderState_Simple", h_simple}, {"D3DDevice_SetTextureStageStateNotInline", h_tss},
    {"D3DDevice_SetTextureStageState", h_tss},
    {"D3DDevice_SetRenderStateNotInline", h_ok}, {"D3DDevice_SetTransform", h_set_transform},
    {"D3DDevice_GetTransform", h_get_transform}, {"D3DDevice_SetViewport", h_viewport}, {"D3DDevice_GetViewport", h_get_viewport},
    {"D3DDevice_GetViewportOffsetAndScale", h_vp_offset_scale}, {"D3DDevice_SetTexture", h_texture},
    {"D3DDevice_SetPalette", h_palette}, {"D3DDevice_SetStreamSource", h_stream}, {"D3DDevice_SetIndices", h_indices},
    {"D3DDevice_SetVertexShader", h_vshader}, {"D3DDevice_GetVertexShader", h_get_vshader},
    {"D3DDevice_SetVerticalBlankCallback", h_vbcb},
    {"D3DDevice_SetRenderTarget", h_render_target},
    {"D3DDevice_Swap", h_swap}, {"D3DDevice_BlockUntilVerticalBlank", h_vblank_wait}, {"D3DDevice_GetDeviceCaps", h_caps},
    {"D3DDevice_SetScissors", h_ok},
    {"D3DDevice_SetMaterial", h_ok}, {"D3DDevice_SetLight", h_ok}, {"D3DDevice_LightEnable", h_ok},
    {"D3DDevice_SetGammaRamp", h_ok}, {"D3DDevice_SetFlickerFilter", h_ok}, {"D3DDevice_SetSoftDisplayFilter", h_ok},
    {"D3DDevice_SetScreenSpaceOffset", h_ok}, {"D3DDevice_SetShaderConstantMode", h_constant_mode},
    {"D3DDevice_Reset", h_ok},
    {NULL, NULL}};

int xbp_d3d_state_call(const char *name, XbCpu *c, u32 *ret)
{
    int done;
    for (const StEnt *e = ST; e->name; e++)
        if (!strcmp(e->name, name)) return e->h(c, ret);
    if ((done = one_value(name, c, ret)) >= 0) return done;
    return xbp_d3d_draw_call(name, c, ret);
}
