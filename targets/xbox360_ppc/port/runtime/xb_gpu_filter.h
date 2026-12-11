/* xb_gpu.c, the host context's state filter and the binding of the targets (one translation unit with it, for its device; here for the 400-line cap) */

/* XB_SET_FILTER (on by default; =0 every draw sets every state, as before): what gpu_draw last set on the host context is kept, and a state is set
 * only when the draw's differs. Each draw set about 15 states (16 samplers and 16 shader resources each time) and mapped the kit's registers; most
 * were the draw before's (gpu_draw and the driver under it, about 15 ms of a 63 ms gameplay frame on MAGNUS, 2026-11-15). The context holds a
 * reference to each bound object, so a pointer the filter kept is the object still bound. Anything else that sets states (the depth
 * rectangles, showing the frame, a device reset) clears the filter, and so does bind_targets when the targets change: the runtime unbinds a
 * shader resource that becomes a target. A resolve restores the outputs, viewport and blend, then marks the draw state dirty. XB_SET_FILTER_CHECK=N compares the filter with the context every Nth draw (xb_gpu_draw.h sf_check) */
typedef struct {
    int valid, tgt_valid, blend_valid;
    ID3D11RenderTargetView *rtv[4];
    ID3D11DepthStencilView *dsv;
    D3D11_VIEWPORT vp;
    ID3D11SamplerState *sm[16];
    ID3D11ShaderResourceView *srv[XB_TEX_SLOTS];
    ID3D11RasterizerState *rs;
    ID3D11BlendState *bs;
    float bf[4];
    ID3D11DepthStencilState *ds;
    UINT sref, vstride, voffset, ioffset, vfirst[3], pfirst[3];
    ID3D11InputLayout *il;
    ID3D11Buffer *vb, *ib, *vcb[3], *pcb[3];
    D3D11_PRIMITIVE_TOPOLOGY topo;
    ID3D11VertexShader *vs;
    ID3D11GeometryShader *gs;
    ID3D11PixelShader *ps;
} SetFilter;
static SetFilter s_sf;

static int set_filter_on(void)
{
    static int on = -1;
    if (on < 0) { const char *e = getenv("XB_SET_FILTER"); on = !(e && e[0] == '0'); }
    return on;
}

void xb_gpu_filter_reset(void) { memset(&s_sf, 0, sizeof s_sf); }

static void bind_targets(void)
{
    ID3D11RenderTargetView *rtv[4] = {0, 0, 0, 0};
    D3D11_VIEWPORT vp;
    XbHostTex *dt = depth_tex();
    unsigned i;
    int same;
    for (i = 0; i < 4; i++) rtv[i] = s_target[i] ? s_target[i]->rtv : 0;
    same = set_filter_on() && s_sf.tgt_valid && !memcmp(rtv, s_sf.rtv, sizeof rtv) && (dt ? dt->dsv : 0) == s_sf.dsv;
    if (!same) {
        ID3D11DeviceContext_OMSetRenderTargets(s_ctx, 4, rtv, dt ? dt->dsv : 0);
        s_sf.valid = 0;   /* XB_SET_FILTER: a resource now a target is no longer bound to be read; every draw state is set again */
        memcpy(s_sf.rtv, rtv, sizeof rtv), s_sf.dsv = dt ? dt->dsv : 0, s_sf.tgt_valid = 1;
    }
    {
        static int said;
        if (!said++) port_log("d3d viewport %g %g %g %g, scale %g\n", (double)s_vp.x, (double)s_vp.y, (double)s_vp.w, (double)s_vp.h, (double)s_scale);
    }
    vp.TopLeftX = s_vp.x * s_scale;
    vp.TopLeftY = s_vp.y * s_scale;
    vp.Width = s_vp.w * s_scale;
    vp.Height = s_vp.h * s_scale;
    vp.MinDepth = s_vp.zmin;
    vp.MaxDepth = s_vp.zmax;
    /* Too Human sets its viewports with the depth range 1..0. The host refuses a viewport whose least depth is above its greatest and keeps the one before it, so
     * every such draw went into whatever viewport the last frame shown, resolve or depth clear had left: the whole target, 1280x720, until the window was made
     * larger, and then the frame's 2560x1440, which drew the top-left quarter at twice the size (the maximise zoom, 2026-11-09; read back at the draws
     * 2026-11-11). The range those left was always 0..1, which the mirrored z comparisons (xb_gpu_draw.h) stand on, so that is the range given here.
     * XB_VP_VALID=0 is the behaviour before */
    if (vp.MinDepth > vp.MaxDepth) {
        static int valid = -1;
        if (valid < 0) { const char *e = getenv("XB_VP_VALID"); valid = !(e && e[0] == '0'); }
        if (valid) vp.MinDepth = 0, vp.MaxDepth = 1;
    }
    if (!same || memcmp(&vp, &s_sf.vp, sizeof vp)) ID3D11DeviceContext_RSSetViewports(s_ctx, 1, &vp), s_sf.vp = vp;
    if (s_resize_trace > 0) {   /* XB_RESIZE_AT's trace: each change of what is bound */
        static unsigned tw, th;
        static float vw, vh;
        unsigned w0 = s_target[0] ? s_target[0]->w : 0, h0 = s_target[0] ? s_target[0]->h : 0;
        if (w0 != tw || h0 != th || vp.Width != vw || vp.Height != vh) {
            tw = w0, th = h0, vw = vp.Width, vh = vp.Height, s_resize_trace--;
            port_log("resize trace: target %ux%u, viewport %g %g %gx%g (game %gx%g), scale %g, frame %u\n", w0, h0, (double)vp.TopLeftX, (double)vp.TopLeftY, (double)vw, (double)vh, (double)s_vp.w, (double)s_vp.h, (double)s_scale, s_frames);
        }
    }
    {   /* XB_VP_LOG=n, a diagnostic: after n binds, each change of the host target's size, the viewport or the thread, for 600 lines */
        static long seen, left = 600;
        static unsigned lw, lh, lvw, lvh;
        static DWORD lt;
        static const char *e;
        static volatile long e_read;   /* read once: getenv each bind cost 1 ms a gameplay frame */
        if (!e_read) e = getenv("XB_VP_LOG"), e_read = 1;
        unsigned tw = s_target[0] ? s_target[0]->w : 0, th = s_target[0] ? s_target[0]->h : 0;
        if (e && seen++ >= atol(e) && left > 0 && (tw != lw || th != lh || (unsigned)vp.Width != lvw || (unsigned)vp.Height != lvh || GetCurrentThreadId() != lt)) {
            left--;
            lw = tw, lh = th, lvw = (unsigned)vp.Width, lvh = (unsigned)vp.Height, lt = GetCurrentThreadId();
            port_log("vp bind %ld: host target %ux%u, viewport %ux%u (game %gx%g), thread %lu\n", seen, tw, th, lvw, lvh, (double)s_vp.w, (double)s_vp.h, (unsigned long)lt);
        }
    }
}
