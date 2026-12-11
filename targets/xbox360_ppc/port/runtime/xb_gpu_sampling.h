/* Draw-time sampler selection and shader discard settings. */
/* XB_SHADER_KILL (on by default since 2026-11-15; =0 the old picture, every pixel drawn, as an answer key): the converted pixel shaders' kill
 * instructions (shader_convert.py KILL_VEC, KILL_SCA) discard when the kit constant xb_gam.z is 1. Too Human's leaves (f9c3df8d) are cut out by one */
static int shader_kill_on(void)
{
    static int on = -1;
    if (on < 0) {
        const char *e = getenv("XB_SHADER_KILL");
        on = !(e && e[0] == '0' && !e[1]);
        port_log("d3d pixel shader kills %s (XB_SHADER_KILL=0 draws every pixel)\n", on ? "on" : "off");
    }
    return on;
}

/* XB_FETCH_CLAMP (on by default; XB_FETCH_CLAMP=0 is the old path below, kept as the answer key): a texture bound from the fetch constant takes its
 * address modes from that constant, as the GPU does: word 0 clamp x/y/z (bits 10..18) and word 5 border colour (bits 0..1). Too Human writes its fetch
 * constants straight into the device, so its sampler states stay at wrap while the constant says clamp: the intro's post pass fea9caac then wraps its
 * 256x1 lookup at u 0.9997 into texel 0 and draws black. Xenos clamp 0 wrap, 1 mirror, 2 clamp to the last texel, 3 mirror once, 4 clamp half way (to
 * clamp), 5 mirror once half way (to mirror once), 6 border, 7 mirror once to the border (to border: D3D11 has no mirror once with a border). Border colour
 * 0 transparent black, 1 white, 2 and 3 (the two YCbCr blacks) to transparent black. The filter still comes from the sampler states */
static int fetch_clamp_on(void)
{
    static int on = -1;
    if (on < 0) {
        const char *e = getenv("XB_FETCH_CLAMP");
        on = !(e && e[0] == '0' && !e[1]);
        port_log("d3d sampler address modes from the fetch constant %s (XB_FETCH_CLAMP=0 takes them from the sampler states)\n", on ? "on" : "off");
    }
    return on;
}

/* The sampler a slot's states ask for: sampler states 0 and 4 address (0 wrap, 1 mirror, 2 clamp), 16 and 20 mag and min filter (0 point, 1 linear);
 * with XB_FETCH_CLAMP on, a slot bound from the fetch constant takes its address modes from the constant instead (above) */
static ID3D11SamplerState *sampler_for_draw(unsigned slot)
{
    static ID3D11SamplerState *cache[3][3][2];
    u32 u = xb_ss(slot, 0), v = xb_ss(slot, 4), lin = xb_ss(slot, 16) || xb_ss(slot, 20);
    static const D3D11_TEXTURE_ADDRESS_MODE am[3] = {D3D11_TEXTURE_ADDRESS_WRAP, D3D11_TEXTURE_ADDRESS_MIRROR, D3D11_TEXTURE_ADDRESS_CLAMP};
    if (xb_slot_fetch_w05[slot][2] && fetch_clamp_on()) {
        static ID3D11SamplerState *fc[5][5][5][4][2];
        static const D3D11_TEXTURE_ADDRESS_MODE mode[5] = {D3D11_TEXTURE_ADDRESS_WRAP, D3D11_TEXTURE_ADDRESS_MIRROR, D3D11_TEXTURE_ADDRESS_CLAMP,
                                                           D3D11_TEXTURE_ADDRESS_MIRROR_ONCE, D3D11_TEXTURE_ADDRESS_BORDER};
        static const unsigned xenos[8] = {0, 1, 2, 3, 2, 3, 4, 4};   /* Xenos clamp value to the index in mode[] */
        u32 w0 = xb_slot_fetch_w05[slot][0];
        unsigned a = xenos[(w0 >> 10) & 7u], b = xenos[(w0 >> 13) & 7u], c = xenos[(w0 >> 16) & 7u];
        unsigned bc = a == 4 || b == 4 || c == 4 ? xb_slot_fetch_w05[slot][1] & 3u : 0;   /* the border colour keys the cache only when a border is sampled */
        if (!fc[a][b][c][bc][lin]) {
            D3D11_SAMPLER_DESC d;
            float one = bc == 1 ? 1.0f : 0.0f;
            memset(&d, 0, sizeof d);
            d.Filter = lin ? D3D11_FILTER_MIN_MAG_MIP_LINEAR : D3D11_FILTER_MIN_MAG_MIP_POINT;
            d.AddressU = mode[a];
            d.AddressV = mode[b];
            d.AddressW = mode[c];
            d.BorderColor[0] = d.BorderColor[1] = d.BorderColor[2] = d.BorderColor[3] = one;
            d.MaxLOD = D3D11_FLOAT32_MAX;
            ID3D11Device_CreateSamplerState(s_dev, &d, &fc[a][b][c][bc][lin]);
        }
        return fc[a][b][c][bc][lin];
    }
    if (u > 2 || v > 2) xb_stop("d3d_state", "a texture address mode the host has no case for", u << 8 | v);
    if (!cache[u][v][lin]) {
        D3D11_SAMPLER_DESC d;
        memset(&d, 0, sizeof d);
        d.Filter = lin ? D3D11_FILTER_MIN_MAG_MIP_LINEAR : D3D11_FILTER_MIN_MAG_MIP_POINT;
        d.AddressU = am[u];
        d.AddressV = am[v];
        d.AddressW = D3D11_TEXTURE_ADDRESS_CLAMP;
        d.MaxLOD = D3D11_FLOAT32_MAX;
        ID3D11Device_CreateSamplerState(s_dev, &d, &cache[u][v][lin]);
    }
    return cache[u][v][lin];
}
