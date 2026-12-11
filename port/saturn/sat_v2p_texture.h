/* Texture allocation and readback helpers for the VDP2 GPU passes.
 * Nearest existing: sat_v2p.c, where these helpers previously lived. */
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
