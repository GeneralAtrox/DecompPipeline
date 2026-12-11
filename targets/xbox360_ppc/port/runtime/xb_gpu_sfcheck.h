/* xb_gpu_draw.h, XB_SET_FILTER_CHECK: the filter against the context (one translation unit with xb_gpu.c; here for the 400-line cap) */

/* XB_SET_FILTER_CHECK=N: every Nth draw (1: each), what the context holds against what the filter believes it holds; disagreements counted by kind
 * and logged every 100 frames (none is the proof). A shader resource the runtime left unbound because it is a bound target agrees: the old path's
 * call left it unbound the same way */
static unsigned sf_check_every(void)
{
    static int n = -1;
    if (n < 0) { const char *e = getenv("XB_SET_FILTER_CHECK"); n = e ? atoi(e) : 0; if (n < 0) n = 0; }
    return (unsigned)n;
}

static int sf_is_target(ID3D11ShaderResourceView *v, ID3D11RenderTargetView *const *rtv, ID3D11DepthStencilView *dsv)
{
    ID3D11Resource *r = 0, *t;
    unsigned i;
    int hit = 0;
    if (!v) return 0;
    ID3D11View_GetResource((ID3D11View *)v, &r);
    for (i = 0; i < 5 && !hit; i++) {
        ID3D11View *w = i < 4 ? (ID3D11View *)rtv[i] : (ID3D11View *)dsv;
        if (!w) continue;
        t = 0;
        ID3D11View_GetResource(w, &t);
        hit = t && t == r;
        if (t) ID3D11Resource_Release(t);
    }
    if (r) ID3D11Resource_Release(r);
    return hit;
}

static LONG64 s_sfc_n, s_sfc_draws, s_sfc_bad[8];

static void sf_check(ID3D11Buffer *ixb)
{
    static const char *const what[8] = {"targets", "viewport", "samplers", "shader resources", "raster, blend or depth state", "input (layout, vertices, indices, topology)", "shaders", "constant buffers"};
    static unsigned said_frame = ~0u, said_n;
    ID3D11RenderTargetView *rtv[4] = {0, 0, 0, 0};
    ID3D11DepthStencilView *dsv = 0;
    D3D11_VIEWPORT vp;
    UINT nvp = 1, mask = 0, ref = 0, st = 0, off = 0, vf[3] = {0, 0, 0}, vn[3], pf[3] = {0, 0, 0}, pn[3];
    ID3D11SamplerState *sm[16];
    ID3D11ShaderResourceView *srv[XB_TEX_SLOTS];
    ID3D11RasterizerState *rs = 0;
    ID3D11BlendState *bs = 0;
    ID3D11DepthStencilState *ds = 0;
    ID3D11InputLayout *il = 0;
    ID3D11Buffer *vb = 0, *ib = 0, *vcb[3] = {0, 0, 0}, *pcb[3] = {0, 0, 0};
    DXGI_FORMAT ifmt;
    UINT ioff = 0;
    D3D11_PRIMITIVE_TOPOLOGY topo;
    ID3D11VertexShader *vs = 0;
    ID3D11GeometryShader *gs = 0;
    ID3D11PixelShader *ps = 0;
    float bf[4];
    unsigned i, bad[8] = {0, 0, 0, 0, 0, 0, 0, 0};
    memset(&vp, 0, sizeof vp);
    ID3D11DeviceContext_OMGetRenderTargets(s_ctx, 4, rtv, &dsv);
    for (i = 0; i < 4; i++) bad[0] |= rtv[i] != s_sf.rtv[i];
    bad[0] |= dsv != s_sf.dsv;
    ID3D11DeviceContext_RSGetViewports(s_ctx, &nvp, &vp);
    bad[1] = nvp != 1 || memcmp(&vp, &s_sf.vp, sizeof vp) != 0;
    ID3D11DeviceContext_PSGetSamplers(s_ctx, 0, 16, sm);
    ID3D11DeviceContext_PSGetShaderResources(s_ctx, 0, XB_TEX_SLOTS, srv);
    for (i = 0; i < 16; i++) bad[2] |= sm[i] != s_sf.sm[i];
    for (i = 0; i < XB_TEX_SLOTS; i++) {
        if (srv[i] != s_sf.srv[i]) bad[3] |= !(srv[i] == 0 && sf_is_target(s_sf.srv[i], rtv, dsv));
    }
    ID3D11DeviceContext_RSGetState(s_ctx, &rs);
    ID3D11DeviceContext_OMGetBlendState(s_ctx, &bs, bf, &mask);
    ID3D11DeviceContext_OMGetDepthStencilState(s_ctx, &ds, &ref);
    bad[4] = rs != s_sf.rs || bs != s_sf.bs || memcmp(bf, s_sf.bf, sizeof bf) != 0 || mask != 0xFFFFFFFFu || ds != s_sf.ds || ref != s_sf.sref;
    ID3D11DeviceContext_IAGetInputLayout(s_ctx, &il);
    ID3D11DeviceContext_IAGetVertexBuffers(s_ctx, 0, 1, &vb, &st, &off);
    ID3D11DeviceContext_IAGetIndexBuffer(s_ctx, &ib, &ifmt, &ioff);
    ID3D11DeviceContext_IAGetPrimitiveTopology(s_ctx, &topo);
    bad[5] = il != s_sf.il || vb != s_sf.vb || st != s_sf.vstride || off != s_sf.voffset || topo != s_sf.topo || (ixb && (ib != ixb || ifmt != DXGI_FORMAT_R32_UINT || ioff != s_sf.ioffset));
    ID3D11DeviceContext_VSGetShader(s_ctx, &vs, 0, 0);
    ID3D11DeviceContext_GSGetShader(s_ctx, &gs, 0, 0);
    ID3D11DeviceContext_PSGetShader(s_ctx, &ps, 0, 0);
    bad[6] = vs != s_sf.vs || gs != s_sf.gs || ps != s_sf.ps;
    if (s_ctx1) {
        ID3D11DeviceContext1_VSGetConstantBuffers1(s_ctx1, 0, 3, vcb, vf, vn);
        ID3D11DeviceContext1_PSGetConstantBuffers1(s_ctx1, 0, 3, pcb, pf, pn);
    } else {
        ID3D11DeviceContext_VSGetConstantBuffers(s_ctx, 0, 3, vcb);
        ID3D11DeviceContext_PSGetConstantBuffers(s_ctx, 0, 3, pcb);
    }
    bad[7] = vcb[0] != s_sf.vcb[0] || vcb[2] != s_sf.vcb[2] || pcb[1] != s_sf.pcb[1] || pcb[2] != s_sf.pcb[2]
             || (s_ring && (vf[0] != s_sf.vfirst[0] || vf[2] != s_sf.vfirst[2] || pf[1] != s_sf.pfirst[1] || pf[2] != s_sf.pfirst[2]));
    for (i = 0; i < 4; i++)
        if (rtv[i]) ID3D11RenderTargetView_Release(rtv[i]);
    if (dsv) ID3D11DepthStencilView_Release(dsv);
    for (i = 0; i < 16; i++) if (sm[i]) ID3D11SamplerState_Release(sm[i]);
    for (i = 0; i < XB_TEX_SLOTS; i++) {
        if (srv[i]) ID3D11ShaderResourceView_Release(srv[i]);
    }
    if (rs) ID3D11RasterizerState_Release(rs);
    if (bs) ID3D11BlendState_Release(bs);
    if (ds) ID3D11DepthStencilState_Release(ds);
    if (il) ID3D11InputLayout_Release(il);
    if (vb) ID3D11Buffer_Release(vb);
    if (ib) ID3D11Buffer_Release(ib);
    for (i = 0; i < 3; i++) {
        if (vcb[i]) ID3D11Buffer_Release(vcb[i]);
        if (pcb[i]) ID3D11Buffer_Release(pcb[i]);
    }
    if (vs) ID3D11VertexShader_Release(vs);
    if (gs) ID3D11GeometryShader_Release(gs);
    if (ps) ID3D11PixelShader_Release(ps);
    s_sfc_draws++;
    for (i = 0; i < 8; i++)
        if (bad[i]) {
            s_sfc_bad[i]++;
            if (said_n < 8) said_n++, port_log("set filter check (XB_SET_FILTER_CHECK): frame %u, checked draw %lld: the context's %s differ from what the filter kept\n", xb_frame_number(), s_sfc_draws, what[i]);
        }
    if (xb_frame_number() % 100u == 0u && said_frame != xb_frame_number()) {
        said_frame = xb_frame_number();
        port_log("set filter check (XB_SET_FILTER_CHECK) at frame %u: %lld draws checked; differing: targets %lld, viewport %lld, samplers %lld, resources %lld, raster/blend/depth %lld, input %lld, shaders %lld, constant buffers %lld\n",
                 said_frame, s_sfc_draws, s_sfc_bad[0], s_sfc_bad[1], s_sfc_bad[2], s_sfc_bad[3], s_sfc_bad[4], s_sfc_bad[5], s_sfc_bad[6], s_sfc_bad[7]);
    }
}
