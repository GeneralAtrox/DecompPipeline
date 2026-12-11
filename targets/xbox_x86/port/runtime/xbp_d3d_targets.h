/* Host surfaces and their texture aliases, private to xbp_d3d_gpu.c. */
typedef struct HostTarget {
    u32 surface, texture;
    ID3D11RenderTargetView *rtv;
    ID3D11ShaderResourceView *srv;
} HostTarget;
static HostTarget s_targets[32];

static HostTarget *offscreen(u32 surface)
{
    XbpTexInfo info;
    D3D11_TEXTURE2D_DESC d = {0};
    ID3D11Texture2D *tex;
    HostTarget *t = NULL;
    if (!surface) return NULL;
    for (u32 i = 0; i < 32u; ++i) {
        if (s_targets[i].surface == surface) return &s_targets[i];
        if (!s_targets[i].surface) { t = &s_targets[i]; break; }
    }
    if (!t || !xbp_tex_info(surface, &info) || xbp_res_type(surface) != XR_SURF) return NULL;
    d.Width = info.w, d.Height = info.h, d.MipLevels = 1, d.ArraySize = 1, d.SampleDesc.Count = 1;
    d.Format = DXGI_FORMAT_R8G8B8A8_UNORM, d.BindFlags = D3D11_BIND_RENDER_TARGET | D3D11_BIND_SHADER_RESOURCE;
    if (FAILED(ID3D11Device_CreateTexture2D(g_gfx.dev, &d, NULL, &tex))) return NULL;
    if (SUCCEEDED(ID3D11Device_CreateRenderTargetView(g_gfx.dev, (ID3D11Resource *)tex, NULL, &t->rtv))) {
        if (SUCCEEDED(ID3D11Device_CreateShaderResourceView(g_gfx.dev, (ID3D11Resource *)tex, NULL, &t->srv))) {
            t->surface = surface, t->texture = rd32(surface + 20u);
            port_log("d3d: offscreen target %08x texture %08x (%ux%u)\n", surface, t->texture, info.w, info.h);
        } else {
            ID3D11RenderTargetView_Release(t->rtv);
            t->rtv = NULL;
        }
    }
    ID3D11Texture2D_Release(tex);
    return t->surface ? t : NULL;
}

static ID3D11ShaderResourceView *offscreen_srv(u32 tex)
{
    if (!tex) return NULL;
    for (u32 i = 0; i < 32u && s_targets[i].surface; ++i)
        if (s_targets[i].texture == tex && s_targets[i].surface != g_xd.rt) return s_targets[i].srv;
    return NULL;
}

static ID3D11RenderTargetView *render_target(void)
{
    HostTarget *target;
    if (g_xd.rt == g_xd.backbuffer) return s_rtv;
    target = offscreen(g_xd.rt);
    return target ? target->rtv : NULL;
}

static ID3D11DepthStencilView *depth_target(void)
{
    XbpTexInfo t;
    if (!g_xd.zs) return NULL;
    if (g_xd.rt == g_xd.backbuffer) return s_dsv;
    return xbp_tex_info(g_xd.rt, &t) && t.w == s_w && t.h == s_h ? s_dsv : NULL;
}

static ID3D11Resource *target_resource(u32 surface, int create)
{
    ID3D11Resource *res = NULL;
    if (surface == g_xd.backbuffer) {
        if (s_rt) ID3D11Texture2D_AddRef(s_rt), res = (ID3D11Resource *)s_rt;
        return res;
    }
    if (create) (void)offscreen(surface);
    for (u32 i = 0; i < 32u && s_targets[i].surface; i++)
        if (s_targets[i].surface == surface) ID3D11RenderTargetView_GetResource(s_targets[i].rtv, &res);
    return res;
}

typedef struct CopyRegion {
    D3D11_BOX box;
    u32 x, y;
} CopyRegion;

static CopyRegion copy_region(u32 rect, u32 point, const XbpTexInfo *from)
{
    CopyRegion region = {{0, 0, 0, from->w, from->h, 1}, 0, 0};
    if (rect) {
        region.box.left = rd32(rect);
        region.box.top = rd32(rect + 4u);
        region.box.right = rd32(rect + 8u);
        region.box.bottom = rd32(rect + 12u);
    }
    region.x = point ? rd32(point) : region.box.left;
    region.y = point ? rd32(point + 4u) : region.box.top;
    return region;
}

/* Copy between rendered colour surfaces, including a back-buffer copy used as a texture. */
int xbp_gpu_copy_rects(u32 source, u32 rects, u32 count, u32 dest, u32 points)
{
    ID3D11Resource *src, *dst;
    ID3D11ShaderResourceView *none[4] = {NULL};
    XbpTexInfo from, to;
    if (!s_ok || !source || !dest || source == dest || !xbp_tex_info(source, &from) || !xbp_tex_info(dest, &to)) return 0;
    if (!rects) count = 1;
    if (!count || count > XBP_RAM_SIZE / 16u || (rects && !xbp_ram(rects, count * 16u)) ||
        (points && !xbp_ram(points, count * 8u))) return 0;
    for (u32 i = 0; i < count; i++) {
        CopyRegion r = copy_region(rects ? rects + i * 16u : 0, points ? points + i * 8u : 0, &from);
        const D3D11_BOX *b = &r.box;
        if (b->left >= b->right || b->top >= b->bottom || b->right > from.w || b->bottom > from.h ||
            r.x > to.w || r.y > to.h || b->right - b->left > to.w - r.x || b->bottom - b->top > to.h - r.y) return 0;
    }
    gfx_lock();
    src = target_resource(source, 0);
    dst = src ? target_resource(dest, 1) : NULL;
    if (src && dst) {
        ID3D11DeviceContext_PSSetShaderResources(g_gfx.ctx, 0, 4, none);
        ID3D11DeviceContext_OMSetRenderTargets(g_gfx.ctx, 0, NULL, NULL);
        s_bound_rtv = NULL, s_bound_dsv = NULL;
        memset(s_bound_srv, 0, sizeof s_bound_srv);
        for (u32 i = 0; i < count; i++) {
            CopyRegion r = copy_region(rects ? rects + i * 16u : 0, points ? points + i * 8u : 0, &from);
            ID3D11DeviceContext_CopySubresourceRegion(g_gfx.ctx, dst, 0, r.x, r.y, 0, src, 0, &r.box);
        }
    }
    int good = src && dst;
    if (dst) ID3D11Resource_Release(dst);
    if (src) ID3D11Resource_Release(src);
    gfx_unlock();
    return good;
}
