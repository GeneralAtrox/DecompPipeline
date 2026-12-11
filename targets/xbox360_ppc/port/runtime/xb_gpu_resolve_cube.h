/* Resolved cube storage and its Texture2D face views. D3D11 exposes a single cube slice as a
 * Texture2DArray SRV, which cannot serve a guest Texture2D fetch. Resolve into a matching
 * Texture2D and copy its updated region to the cube subresource; both see the same texels. */
enum { CUBE_FACES = 6, CUBE_LEVELS = D3D11_REQ_MIP_LEVELS };
typedef struct {
    XbHostTex cube, faces[CUBE_FACES][CUBE_LEVELS];
    unsigned levels;
} XbResolvedCube;

static XbResolvedCube *resolve_cube(u32 key)
{
    return (XbResolvedCube *)xb_host_object(key, sizeof(XbResolvedCube));
}

XbHostTex *xb_gpu_resolved_cube(u32 key)
{
    XbHostTex *cube = &resolve_cube(key)->cube;
    return cube->srv ? cube : 0;
}

XbHostTex *xb_gpu_resolved_face(u32 key, unsigned face, unsigned level)
{
    XbResolvedCube *r = resolve_cube(key);
    if (face >= CUBE_FACES || level >= r->levels) return 0;
    return r->faces[face][level].srv ? &r->faces[face][level] : 0;
}

static void release_cube_texture(XbHostTex *tex)
{
    if (tex->srv) ID3D11ShaderResourceView_Release(tex->srv);
    if (tex->rtv) ID3D11RenderTargetView_Release(tex->rtv);
    if (tex->tex) ID3D11Texture2D_Release(tex->tex);
    memset(tex, 0, sizeof *tex);
}

static void make_resolved_cube(XbResolvedCube *r, D3D11_TEXTURE2D_DESC d, unsigned levels)
{
    XbHostTex *cube = &r->cube;
    D3D11_SHADER_RESOURCE_VIEW_DESC view = {0};
    HRESULT hr;
    unsigned face, level;
    if (cube->tex) {
        release_cube_texture(cube);
        for (face = 0; face < CUBE_FACES; face++)
            for (level = 0; level < r->levels; level++) release_cube_texture(&r->faces[face][level]);
    }
    d.MipLevels = levels;
    d.ArraySize = CUBE_FACES;
    d.BindFlags = D3D11_BIND_SHADER_RESOURCE;
    d.MiscFlags = D3D11_RESOURCE_MISC_TEXTURECUBE;
    hr = ID3D11Device_CreateTexture2D(s_dev, &d, 0, &cube->tex);
    if (FAILED(hr)) gpu_fail("CreateTexture2D (resolved cube)", hr);
    view.Format = d.Format;
    view.ViewDimension = D3D11_SRV_DIMENSION_TEXTURECUBE;
    view.TextureCube.MipLevels = levels;
    hr = ID3D11Device_CreateShaderResourceView(s_dev, (ID3D11Resource *)cube->tex, &view, &cube->srv);
    if (FAILED(hr)) gpu_fail("CreateShaderResourceView (resolved cube)", hr);
    cube->w = cube->h = d.Width;
    cube->format = (int)d.Format;
    cube->cube = 1;
    r->levels = levels;
}

static void make_resolved_face(XbHostTex *tex, D3D11_TEXTURE2D_DESC d, unsigned size)
{
    HRESULT hr;
    d.Width = d.Height = size;
    hr = ID3D11Device_CreateTexture2D(s_dev, &d, 0, &tex->tex);
    if (FAILED(hr)) gpu_fail("CreateTexture2D (resolved face)", hr);
    hr = ID3D11Device_CreateShaderResourceView(s_dev, (ID3D11Resource *)tex->tex, 0, &tex->srv);
    if (FAILED(hr)) gpu_fail("CreateShaderResourceView (resolved face)", hr);
    hr = ID3D11Device_CreateRenderTargetView(s_dev, (ID3D11Resource *)tex->tex, 0, &tex->rtv);
    if (FAILED(hr)) gpu_fail("CreateRenderTargetView (resolved face)", hr);
    tex->w = tex->h = size;
    tex->format = (int)d.Format;
}

int xb_gpu_resolve_cube(XbHostTex *src, XbHostTex *base, int bias, u32 guest, XbResolveMode mode,
                        unsigned face, unsigned level, unsigned levels, u32 rect, u32 point)
{
    XbResolvedCube *r;
    XbHostTex *view;
    D3D11_TEXTURE2D_DESC d;
    D3D11_BOX box = {0, 0, 0, 0, 0, 1};
    unsigned size, mip_count = 0;
    UINT x, y;
    if (face >= CUBE_FACES || level >= levels || !base || !base->tex || base->depth) return 0;
    ID3D11Texture2D_GetDesc(base->tex, &d);
    if (d.Width != d.Height || d.SampleDesc.Count != 1) return 0;
    for (size = d.Width; size && mip_count < levels; size >>= 1) mip_count++;
    if (level >= mip_count) return 0;
    size = d.Width >> level;
    x = point ? resolve_coord(point, size) : 0;
    y = point ? resolve_coord(point + 4, size) : 0;
    box.left = rect ? resolve_coord(rect, src->w) : 0;
    box.top = rect ? resolve_coord(rect + 4, src->h) : 0;
    box.right = rect ? resolve_coord(rect + 8, src->w) : src->w;
    box.bottom = rect ? resolve_coord(rect + 12, src->h) : src->h;
    if (box.right > box.left + size - x) box.right = box.left + size - x;
    if (box.bottom > box.top + size - y) box.bottom = box.top + size - y;
    if (box.right <= box.left || box.bottom <= box.top) return 0;

    r = resolve_cube(guest);
    if (!r->cube.tex || r->cube.w != d.Width || r->cube.format != (int)d.Format || r->levels != mip_count)
        make_resolved_cube(r, d, mip_count);
    view = &r->faces[face][level];
    if (!view->tex) make_resolved_face(view, d, size);
    resolve_region(src, view, bias, guest, mode, &box, x, y, 0);
    box.right = x + box.right - box.left;
    box.bottom = y + box.bottom - box.top;
    box.left = x;
    box.top = y;
    /* D3D11CalcSubresource is a C++ inline in the SDK. */
    ID3D11DeviceContext_CopySubresourceRegion(s_ctx, (ID3D11Resource *)r->cube.tex,
        level + face * mip_count, x, y, 0, (ID3D11Resource *)view->tex, 0, &box);
    return 1;
}
