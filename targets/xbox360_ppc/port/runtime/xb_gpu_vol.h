/* A 3D texture's host copy (xb_d3d_tex3d.h): one Texture3D, filled with xb_gpu_upload (its depth pitch a slice). Its tex stays 0, so
 * the read-backs that take a 2D texture pass it by. A key that already holds a 2D texture gives 0 */
XbHostTex *xb_gpu_tex_volume(u64 key, unsigned w, unsigned h, unsigned d)
{
    XbHostTex *t;
    D3D11_TEXTURE3D_DESC desc;
    gpu_init();
    t = (XbHostTex *)xb_host_object(key, sizeof *t);
    if (t->vol) return t->w == w && t->h == h && t->vd == d ? t : 0;
    if (t->tex) return 0;
    memset(&desc, 0, sizeof desc);
    desc.Width = w, desc.Height = h, desc.Depth = d;
    desc.MipLevels = 1;
    desc.Format = key & XB_FETCH_SIGNED ? DXGI_FORMAT_R32G32B32A32_FLOAT : DXGI_FORMAT_R8G8B8A8_UNORM;
    desc.Usage = D3D11_USAGE_DEFAULT;
    desc.BindFlags = D3D11_BIND_SHADER_RESOURCE;
    if (FAILED(ID3D11Device_CreateTexture3D(s_dev, &desc, 0, &t->vol))) return 0;
    if (FAILED(ID3D11Device_CreateShaderResourceView(s_dev, (ID3D11Resource *)t->vol, 0, &t->srv))) t->srv = 0;
    t->w = w, t->h = h, t->vd = d;
    return t;
}
