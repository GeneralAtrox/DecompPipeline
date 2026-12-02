/* xb_gpu_draw.h's gpu_draw, the part that sends a draw's constants and binds its states, then issues it (one translation unit with xb_gpu.c; here
 * for the 400-line cap). draw_bind(0, ...) is the play path, with XB_CB_RING and XB_SET_FILTER as they are set. draw_bind(1, ...) is the old path,
 * whatever the switches say: every state set again, both float constant buffers and the kit's registers mapped with a discard and filled whole,
 * bound with the plain calls. XB_DRAW_AB (xb_gpu_ab.h) draws a chosen draw both ways and compares the pictures. */

/* The kit's registers (b2) for this draw: 48 bytes used, 256 kept so a ring block is whole */
static void kit_regs(u32 kb[64])
{
    float *k = (float *)kb;
    u32 *g = kb + 8;
    unsigned i;
    memset(kb, 0, 64 * sizeof(u32));
    /* render state 304 off (the library writes 0x400 where on is 0x43f to the viewport control): the vertices are the game's pixels, whose centres are
     * at whole numbers. Render states 96 alpha test, 100 reference, 104 comparison; 7 is always */
    k[0] = 2.0f / (float)s_game_w;
    k[1] = 2.0f / (float)s_game_h;
    k[2] = xb_rs(304) ? 0.0f : 1.0f;
    k[3] = zflip_vs_on() ? 1.0f : 0.0f;   /* xb_vte.w: z = w - z, the console's depth for an upside-down range (zflip_vs_on) */
    k[4] = (float)xb_rs(100);
    k[5] = dev_words_on() ? ((s_dw[1] & 8u) ? (float)(s_dw[1] & 7u) : 7.0f) : xb_rs(96) ? (float)xb_rs(104) : 7.0f;
    /* xb_at.z: the converted pixel shader's colour times 2^(render target 0's exponent bias) with XB_COGBOX_RT_BIAS=1 (COGBox's rule,
     * xb_xenos_colour.h; shader_convert.py's epilogue), else exactly 1 */
    k[6] = xb_cogbox_rt_bias() ? xenos_exp_bias_factor(s_target_bias[0]) : 1.0f;
    k[7] = target_clamp_mode();
    /* xb_gam: each bound decoded texture's gamma channels (xb_xenos_gamma.h), slots 0..7 in .x and 8..15 in .y, 4 bits a slot; .z XB_SHADER_KILL */
    g[2] = shader_kill_on() ? 1u : 0u;
    for (i = 0; i < 16; i++)
        if (s_tex[i]) g[i >> 3] |= (xb_tex_gamma[i] & 15u) << ((i & 7u) * 4u);
}

/* A buffer mapped with a discard and filled: the old path's upload */
static int cb_fill(ID3D11Buffer *b, const void *p, unsigned n)
{
    D3D11_MAPPED_SUBRESOURCE m;
    if (FAILED(ID3D11DeviceContext_Map(s_ctx, (ID3D11Resource *)b, 0, D3D11_MAP_WRITE_DISCARD, 0, &m))) return 0;
    memcpy(m.pData, p, n);
    ID3D11DeviceContext_Unmap(s_ctx, (ID3D11Resource *)b, 0);
    return 1;
}

/* Sends the draw's constants and binds every state it draws with. legacy: the old path (see the top). Returns sf, whether the filter skipped
 * states this draw (draw_issue's index buffer follows it) */
static int draw_bind(int legacy, HostShader *vs, HostShader *ps, const XbShader *psd, ID3D11Buffer *vb, unsigned stride, unsigned prim)
{
    ID3D11ShaderResourceView *srv[16];
    D3D11_PRIMITIVE_TOPOLOGY topo;
    float bf[4] = {0, 0, 0, 0};
    unsigned i;
    int sf, ring = s_ring && !legacy;
    u32 kb[64];

    if (legacy) {   /* the old path: all 512 registers and the kit's 48 bytes into their own buffers, every state bound again */
        xb_gpu_filter_reset();
        for (i = 0; i < 2; i++) cb_fill(s_cb[i], s_const[i], 256u * 16u);
    } else {
        ring_room(2u * 256u * 16u + 256u);   /* XB_CB_RING: this draw's blocks fit before any is written */
        for (i = 0; i < 2; i++) {
            if (gpu_const_fast() && !InterlockedExchange(&s_const_dirty[i], 0)) {   /* unchanged since its last upload: the buffer holds it */
                if (gpu_const_check()) {
                    s_const_skips++;
                    if (memcmp(s_const_sent[i], s_const[i], 256 * 16) && !s_const_skips_bad++)
                        port_log("const check (XB_CONST_CHECK): a skipped upload of constant buffer %u would have sent other bytes\n", i);
                    if (s_const_skips % 100000 == 0) port_log("const check (XB_CONST_CHECK): %lld uploads skipped, %lld would have sent other bytes\n", s_const_skips, s_const_skips_bad);
                }
                continue;
            }
            if (ring) {   /* XB_CB_RING */
                UINT at = ring_put(s_const[i], 256u * 16u);
                if (at == ~0u) s_const_dirty[i] = 1;
                else {
                    s_cb_first[i] = at / 16u;
                    if (gpu_const_check()) memcpy(s_const_sent[i], s_const[i], 256 * 16);
                }
            } else if (cb_fill(s_cb[i], s_const[i], 256u * 16u)) {
                if (gpu_const_check()) memcpy(s_const_sent[i], s_const[i], 256 * 16);
            } else
                s_const_dirty[i] = 1;   /* not sent: again at the next draw */
        }
    }
    bind_targets();
    sf = !legacy && set_filter_on() && s_sf.valid;   /* XB_SET_FILTER: what the context holds is known (bind_targets clears it when the targets change) */
    kit_regs(kb);   /* the kit's registers (b2); XB_SET_FILTER: sent only when they changed */
    if (legacy) cb_fill(s_kit_cb, kb, 48);
    else if (!set_filter_on() || !s_kit_have || memcmp(kb, s_kit_last, sizeof s_kit_last)) {
        if (ring) {
            UINT at = ring_put(kb, 256u);
            if (at != ~0u) s_kit_first = at / 16u, memcpy(s_kit_last, kb, sizeof s_kit_last), s_kit_have = 1;
        } else if (cb_fill(s_kit_cb, kb, 48))
            memcpy(s_kit_last, kb, sizeof s_kit_last), s_kit_have = 1;
    }
    if (ring) {
        bind_cb(sf, 0, 0, s_ring, s_cb_first[0], 256u);
        bind_cb(sf, 1, 1, s_ring, s_cb_first[1], 256u);
        bind_cb(sf, 0, 2, s_ring, s_kit_first, 16u);
        bind_cb(sf, 1, 2, s_ring, s_kit_first, 16u);
    } else {
        bind_cb(sf, 0, 0, s_cb[0], 0, 0);
        bind_cb(sf, 1, 1, s_cb[1], 0, 0);
        bind_cb(sf, 0, 2, s_kit_cb, 0, 0);
        bind_cb(sf, 1, 2, s_kit_cb, 0, 0);
    }
    {
        ID3D11SamplerState *sm[16];
        for (i = 0; i < 16; i++) sm[i] = s_tex[i] ? sampler_for_draw(i) : s_sampler;
        if (!sf || memcmp(sm, s_sf.sm, sizeof sm)) ID3D11DeviceContext_PSSetSamplers(s_ctx, 0, 16, sm), memcpy(s_sf.sm, sm, sizeof sm);
    }
    for (i = 0; i < 16; i++) srv[i] = s_tex[i] ? s_tex[i]->srv : 0;
    if (!sf || memcmp(srv, s_sf.srv, sizeof srv)) ID3D11DeviceContext_PSSetShaderResources(s_ctx, 0, 16, srv), memcpy(s_sf.srv, srv, sizeof srv);
    {
        ID3D11RasterizerState *r = raster_for_draw();
        ID3D11BlendState *bl;
        ID3D11DepthStencilState *dss;
        UINT sref;
        if (!sf || r != s_sf.rs) ID3D11DeviceContext_RSSetState(s_ctx, r), s_sf.rs = r;
        if (xb_rs(60)) blend_factor(bf);
        bl = !psd ? no_colour_blend() : s_flat_ps ? 0 : blend_for_draw();
        if (!sf || bl != s_sf.bs || memcmp(bf, s_sf.bf, sizeof bf)) ID3D11DeviceContext_OMSetBlendState(s_ctx, bl, bf, 0xFFFFFFFF), s_sf.bs = bl, memcpy(s_sf.bf, bf, sizeof bf);
        dss = depth_for_draw();
        sref = xb_rs(132) & 255u;   /* render state 132: the stencil reference */
        if (!sf || dss != s_sf.ds || sref != s_sf.sref) ID3D11DeviceContext_OMSetDepthStencilState(s_ctx, dss, sref), s_sf.ds = dss, s_sf.sref = sref;
    }
    if (!sf || vs->layout != s_sf.il) ID3D11DeviceContext_IASetInputLayout(s_ctx, vs->layout), s_sf.il = vs->layout;
    {
        UINT st = stride, off = 0;
        if (!sf || vb != s_sf.vb || st != s_sf.vstride) ID3D11DeviceContext_IASetVertexBuffers(s_ctx, 0, 1, &vb, &st, &off), s_sf.vb = vb, s_sf.vstride = st;
    }
    topo = prim == 6 ? D3D11_PRIMITIVE_TOPOLOGY_TRIANGLESTRIP : D3D11_PRIMITIVE_TOPOLOGY_TRIANGLELIST;
    if (!sf || topo != s_sf.topo) ID3D11DeviceContext_IASetPrimitiveTopology(s_ctx, topo), s_sf.topo = topo;
    {
        ID3D11GeometryShader *g = prim == 8 ? vs->gs : 0;
        ID3D11PixelShader *p = !ps ? 0 : s_flat_ps ? s_flat_ps : ps->ps;
        if (!sf || vs->vs != s_sf.vs) ID3D11DeviceContext_VSSetShader(s_ctx, vs->vs, 0, 0), s_sf.vs = vs->vs;
        if (!sf || g != s_sf.gs) ID3D11DeviceContext_GSSetShader(s_ctx, g, 0, 0), s_sf.gs = g;
        if (!sf || p != s_sf.ps) ID3D11DeviceContext_PSSetShader(s_ctx, p, 0, 0), s_sf.ps = p;
    }
    /* After the old path the filter holds what it bound, so the next draw's filter starts from the context as it is */
    if (set_filter_on()) s_sf.valid = 1;
    return sf;
}

/* The draw itself: its index buffer (unless the filter knows it is bound), the filter's check, the call */
static void draw_issue(int sf, int legacy, ID3D11Buffer *ixb, unsigned nverts)
{
    if (ixb && (!sf || ixb != s_sf.ib)) ID3D11DeviceContext_IASetIndexBuffer(s_ctx, ixb, DXGI_FORMAT_R32_UINT, 0), s_sf.ib = ixb;
    if (!legacy && set_filter_on() && sf_check_every() && ++s_sfc_n % sf_check_every() == 0) sf_check(ixb);   /* XB_SET_FILTER_CHECK */
    if (ixb)
        ID3D11DeviceContext_DrawIndexed(s_ctx, nverts, 0, 0);
    else
        ID3D11DeviceContext_Draw(s_ctx, nverts, 0);
}
