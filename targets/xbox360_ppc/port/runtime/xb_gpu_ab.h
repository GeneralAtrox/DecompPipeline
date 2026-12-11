/* XB_DRAW_AB=N (a proof, off by default): about one draw in N is drawn twice on the same input, and the two pictures compared pixel for pixel.
 * Too Human has no fixed-clock replay, so two runs never draw the same frame; this compares inside one run instead. For a chosen draw every bound
 * render target and the depth/stencil texture are copied aside; the draw is made by the play path (draw_bind(0, ...): the constant ring and the
 * state filter as switched, with the filter's history of the draws before it); what it made is copied aside and the targets put back; then the
 * old path (draw_bind(1, ...): every state set again, constants in their own buffers by discard maps) makes the same draw, and each target is read
 * back beside the play path's. The old path's picture stays, so a difference never carries into later draws. Every byte of every bound target and
 * of depth and stencil is compared; none differing over the run is the proof. XB_DRAW_AB_DIR=folder: the first differing draw's target 0 (or the
 * target that differs) is written as old.bmp and new.bmp there, once. Logged every 100 frames: draws compared, draws and pixels that differ.
 * What it does not see: anything a cut changes above gpu_draw (constants, indices, state rows), which their own _CHECK switches compare, and
 * anything other than the targets (no draw here writes another resource). One thread draws at a time, as everywhere in gpu_draw. */

typedef struct { ID3D11Texture2D *keep, *made, *sa, *sb; D3D11_TEXTURE2D_DESC d; } AbSlot;
static AbSlot s_ab[5];
static LONG64 s_ab_draws, s_ab_bad, s_ab_px, s_ab_fail;
static unsigned long long s_ab_n;

static unsigned ab_every(void)
{
    static int n = -1;
    if (n < 0) { const char *e = getenv("XB_DRAW_AB"); n = e ? atoi(e) : 0; if (n < 0) n = 0; }
    return (unsigned)n;
}

/* About one draw in N, by a hash of the draw's number so the choice does not beat with a frame's draw order */
static int ab_pick(void)
{
    unsigned e = ab_every();
    if (!e) return 0;
    s_ab_n++;
    return e == 1 || (unsigned)((s_ab_n * 0x9E3779B97F4A7C15ull) >> 40) % e == 0;
}

static unsigned ab_bpp(DXGI_FORMAT f)   /* bytes a pixel, 0 when not known (then whole rows are compared) */
{
    switch (f) {
    case DXGI_FORMAT_R32G32B32A32_FLOAT: case DXGI_FORMAT_R32G32B32A32_TYPELESS: return 16;
    case DXGI_FORMAT_R16G16B16A16_FLOAT: case DXGI_FORMAT_R16G16B16A16_TYPELESS: case DXGI_FORMAT_R16G16B16A16_UNORM: case DXGI_FORMAT_R32G32_FLOAT: return 8;
    case DXGI_FORMAT_R8G8B8A8_UNORM: case DXGI_FORMAT_R8G8B8A8_TYPELESS: case DXGI_FORMAT_B8G8R8A8_UNORM: case DXGI_FORMAT_R10G10B10A2_UNORM:
    case DXGI_FORMAT_R11G11B10_FLOAT: case DXGI_FORMAT_R24G8_TYPELESS: case DXGI_FORMAT_R32_FLOAT: case DXGI_FORMAT_R16G16_FLOAT:
    case DXGI_FORMAT_R16G16_UNORM: case DXGI_FORMAT_R32_TYPELESS: return 4;
    case DXGI_FORMAT_R16_FLOAT: case DXGI_FORMAT_R16_UNORM: case DXGI_FORMAT_R8G8_UNORM: return 2;
    case DXGI_FORMAT_R8_UNORM: return 1;
    default: return 0;
    }
}

static ID3D11Texture2D *ab_make(const D3D11_TEXTURE2D_DESC *src, int staging)
{
    D3D11_TEXTURE2D_DESC d = *src;
    ID3D11Texture2D *t = 0;
    d.Usage = staging ? D3D11_USAGE_STAGING : D3D11_USAGE_DEFAULT;
    d.BindFlags = 0;
    d.CPUAccessFlags = staging ? D3D11_CPU_ACCESS_READ : 0;
    d.MiscFlags = 0;
    if (FAILED(ID3D11Device_CreateTexture2D(s_dev, &d, 0, &t))) t = 0;
    return t;
}

static void ab_release(AbSlot *s)
{
    if (s->keep) ID3D11Texture2D_Release(s->keep);
    if (s->made) ID3D11Texture2D_Release(s->made);
    if (s->sa) ID3D11Texture2D_Release(s->sa);
    if (s->sb) ID3D11Texture2D_Release(s->sb);
    memset(s, 0, sizeof *s);
}

/* The slot's copies, made again when the target's shape or format changes. 1 if ready */
static int ab_slot(AbSlot *s, ID3D11Texture2D *t)
{
    D3D11_TEXTURE2D_DESC d;
    ID3D11Texture2D_GetDesc(t, &d);
    if (s->keep && s->d.Width == d.Width && s->d.Height == d.Height && s->d.Format == d.Format && s->d.MipLevels == d.MipLevels && s->d.ArraySize == d.ArraySize)
        return 1;
    ab_release(s);
    if (d.SampleDesc.Count != 1) return 0;
    s->d = d;
    s->keep = ab_make(&d, 0), s->made = ab_make(&d, 0), s->sa = ab_make(&d, 1), s->sb = ab_make(&d, 1);
    if (s->keep && s->made && s->sa && s->sb) return 1;
    ab_release(s);
    return 0;
}

/* Pixels of a (the old path's) and b (the play path's) that differ, every subresource; *fx, *fy the first */
static LONG64 ab_compare(AbSlot *s, ID3D11Texture2D *a, unsigned *fx, unsigned *fy)
{
    D3D11_MAPPED_SUBRESOURCE ma, mb;
    unsigned sub, nsub = s->d.MipLevels * s->d.ArraySize, bpp = ab_bpp(s->d.Format), x, y;
    LONG64 bad = 0;
    ID3D11DeviceContext_CopyResource(s_ctx, (ID3D11Resource *)s->sa, (ID3D11Resource *)a);
    ID3D11DeviceContext_CopyResource(s_ctx, (ID3D11Resource *)s->sb, (ID3D11Resource *)s->made);
    for (sub = 0; sub < nsub; sub++) {
        unsigned w = s->d.Width >> (sub % s->d.MipLevels), h = s->d.Height >> (sub % s->d.MipLevels);
        if (!w) w = 1;
        if (!h) h = 1;
        if (FAILED(ID3D11DeviceContext_Map(s_ctx, (ID3D11Resource *)s->sa, sub, D3D11_MAP_READ, 0, &ma))) return -1;
        if (FAILED(ID3D11DeviceContext_Map(s_ctx, (ID3D11Resource *)s->sb, sub, D3D11_MAP_READ, 0, &mb))) {
            ID3D11DeviceContext_Unmap(s_ctx, (ID3D11Resource *)s->sa, sub);
            return -1;
        }
        for (y = 0; y < h; y++) {
            const unsigned char *pa = (const unsigned char *)ma.pData + (size_t)y * ma.RowPitch, *pb = (const unsigned char *)mb.pData + (size_t)y * mb.RowPitch;
            unsigned row = bpp ? w * bpp : ma.RowPitch;
            if (!memcmp(pa, pb, row)) continue;
            if (!bpp) { if (!bad) *fx = 0, *fy = y; bad++; continue; }
            for (x = 0; x < w; x++)
                if (memcmp(pa + (size_t)x * bpp, pb + (size_t)x * bpp, bpp)) {
                    if (!bad) *fx = x, *fy = y;
                    bad++;
                }
        }
        ID3D11DeviceContext_Unmap(s_ctx, (ID3D11Resource *)s->sb, sub);
        ID3D11DeviceContext_Unmap(s_ctx, (ID3D11Resource *)s->sa, sub);
    }
    return bad;
}

static int dump_tex(ID3D11Texture2D *tex, const char *path);

/* The chosen draw, both ways (see the top). sf: draw_bind(0, ...)'s answer, the play path's states already bound */
static void ab_issue(int sf, HostShader *vs, HostShader *ps, const XbShader *psd, GeometrySpan vb, unsigned stride, unsigned prim, GeometrySpan ib, unsigned nverts)
{
    static unsigned said_frame = ~0u, said_bad;
    static int dumped;
    ID3D11RenderTargetView *rtv[4] = {0, 0, 0, 0};
    ID3D11DepthStencilView *dsv = 0;
    ID3D11Texture2D *res[5] = {0, 0, 0, 0, 0};
    unsigned i, n = 0, fx = 0, fy = 0;
    int ok = 1, bad_draw = 0;
    ID3D11DeviceContext_OMGetRenderTargets(s_ctx, 4, rtv, &dsv);
    for (i = 0; i < 5; i++) {
        ID3D11View *v = i < 4 ? (ID3D11View *)rtv[i] : (ID3D11View *)dsv;
        ID3D11Resource *r = 0;
        if (!v) continue;
        ID3D11View_GetResource(v, &r);
        res[i] = (ID3D11Texture2D *)r;   /* every target here is a 2D texture (xb_gpu.c) */
        if (res[i] && !ab_slot(&s_ab[i], res[i])) ok = 0;
        n += res[i] != 0;
    }
    if (ok && n) {
        for (i = 0; i < 5; i++)
            if (res[i]) ID3D11DeviceContext_CopyResource(s_ctx, (ID3D11Resource *)s_ab[i].keep, (ID3D11Resource *)res[i]);
        draw_issue(sf, 0, ib, nverts);   /* the play path */
        for (i = 0; i < 5; i++)
            if (res[i]) {
                ID3D11DeviceContext_CopyResource(s_ctx, (ID3D11Resource *)s_ab[i].made, (ID3D11Resource *)res[i]);
                ID3D11DeviceContext_CopyResource(s_ctx, (ID3D11Resource *)res[i], (ID3D11Resource *)s_ab[i].keep);
            }
        draw_bind(1, vs, ps, psd, vb, stride, prim);   /* the old path, from the same targets */
        draw_issue(0, 1, ib, nverts);
        for (i = 0; i < 5; i++) {
            LONG64 b;
            if (!res[i]) continue;
            b = ab_compare(&s_ab[i], res[i], &fx, &fy);
            if (b < 0) { s_ab_fail++; continue; }
            if (!b) continue;
            bad_draw = 1, s_ab_px += b;
            if (said_bad++ < 12)
                port_log("draw ab (XB_DRAW_AB): frame %u draw %u: %s %u (%ux%u format %u) differs at %lld pixels, the first %u,%u; vs %08x ps %08x prim %u verts %u%s\n",
                         xb_frame_number(), s_draws, i < 4 ? "target" : "depth/stencil", i < 4 ? i : 0, s_ab[i].d.Width, s_ab[i].d.Height, (unsigned)s_ab[i].d.Format,
                         b, fx, fy, s_vs_addr, s_ps_addr, prim, nverts, ib.buffer ? " indexed" : "");
            if (!dumped && i < 4 && getenv("XB_DRAW_AB_DIR")) {
                char p[600];
                dumped = 1;
                port_create_directory(getenv("XB_DRAW_AB_DIR"), NULL);
                sprintf_s(p, sizeof p, "%s\\old.bmp", getenv("XB_DRAW_AB_DIR")), dump_tex(res[i], p);
                sprintf_s(p, sizeof p, "%s\\new.bmp", getenv("XB_DRAW_AB_DIR")), dump_tex(s_ab[i].made, p);
            }
        }
        s_ab_draws++, s_ab_bad += bad_draw;
    } else {
        s_ab_fail += n != 0;
        draw_issue(sf, 0, ib, nverts);
    }
    for (i = 0; i < 5; i++)
        if (res[i]) ID3D11Texture2D_Release(res[i]);
    for (i = 0; i < 4; i++)
        if (rtv[i]) ID3D11RenderTargetView_Release(rtv[i]);
    if (dsv) ID3D11DepthStencilView_Release(dsv);
    if (xb_frame_number() % 100u == 0u && said_frame != xb_frame_number()) {
        said_frame = xb_frame_number();
        port_log("draw ab (XB_DRAW_AB) at frame %u: %lld draws compared (all their targets and depth/stencil), %lld differ, %lld pixels differ; %lld not compared\n",
                 said_frame, s_ab_draws, s_ab_bad, s_ab_px, s_ab_fail);
    }
}
