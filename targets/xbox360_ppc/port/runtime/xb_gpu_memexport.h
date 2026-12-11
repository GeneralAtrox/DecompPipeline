/* A vertex export draw logs packed physical writes in u4, after the four colour targets.
 * Read the log back before returning to the guest or issuing another draw that can read it. */
static ID3D11Buffer *s_mx_log, *s_mx_read;
static ID3D11UnorderedAccessView *s_mx_uav;
static unsigned s_mx_capacity, s_mx_first;
static const u32 *s_mx_indices;
static DrawSrv s_mx_index_srv;

void xb_gpu_memexport_indices(u32 first, const u32 *indices)
{
    s_mx_first = first;
    s_mx_indices = indices;
}

static void memexport_bind_indices(const u32 *remap, unsigned nverts, unsigned nrows)
{
    ID3D11ShaderResourceView *view = 0;
    const u32 draw[4] = {s_mx_first, s_mx_indices != 0, 0, 0};
    ID3D11Buffer *cb = draw_words(draw);
    ID3D11DeviceContext_VSSetConstantBuffers(s_ctx, 3, 1, &cb);
    if (s_mx_indices) {
        const u32 *indices = s_mx_indices;
        u32 *by_row = 0;
        if (remap) {
            by_row = malloc((size_t)nrows * sizeof *by_row);
            if (!by_row) xb_stop("d3d_memexport", "cannot map export indices to host vertices", nrows);
            for (unsigned i = 0; i < nverts; ++i) by_row[remap[i]] = indices[i];
            indices = by_row;
        }
        view = draw_srv_upload(&s_mx_index_srv, DXGI_FORMAT_R32_UINT, 4, nrows, indices);
        free(by_row);
    }
    ID3D11DeviceContext_VSSetShaderResources(s_ctx, 18, 1, &view);
}

static void memexport_room(unsigned nverts)
{
    D3D11_BUFFER_DESC d = {0};
    D3D11_UNORDERED_ACCESS_VIEW_DESC v = {0};
    unsigned capacity = 1024;
    const unsigned limit = 1u << 24;
    u64 wanted = (u64)nverts * 32u;
    if (wanted > limit) wanted = limit;
    if (s_mx_capacity && wanted <= s_mx_capacity) return;
    while (capacity < wanted) capacity *= 2;
    if (s_mx_uav) ID3D11UnorderedAccessView_Release(s_mx_uav);
    if (s_mx_log) ID3D11Buffer_Release(s_mx_log);
    if (s_mx_read) ID3D11Buffer_Release(s_mx_read);
    d.ByteWidth = (capacity + 1u) * 8u;
    d.BindFlags = D3D11_BIND_UNORDERED_ACCESS;
    d.MiscFlags = D3D11_RESOURCE_MISC_BUFFER_ALLOW_RAW_VIEWS;
    v.Format = DXGI_FORMAT_R32_TYPELESS;
    v.ViewDimension = D3D11_UAV_DIMENSION_BUFFER;
    v.Buffer.NumElements = d.ByteWidth / 4u;
    v.Buffer.Flags = D3D11_BUFFER_UAV_FLAG_RAW;
    if (FAILED(ID3D11Device_CreateBuffer(s_dev, &d, 0, &s_mx_log)) ||
        FAILED(ID3D11Device_CreateUnorderedAccessView(s_dev, (ID3D11Resource *)s_mx_log, &v, &s_mx_uav)))
        xb_stop("d3d_memexport", "cannot create the export UAV", s_vs_addr);
    d.Usage = D3D11_USAGE_STAGING;
    d.BindFlags = d.MiscFlags = 0;
    d.CPUAccessFlags = D3D11_CPU_ACCESS_READ;
    if (FAILED(ID3D11Device_CreateBuffer(s_dev, &d, 0, &s_mx_read)))
        xb_stop("d3d_memexport", "cannot create the export readback buffer", s_vs_addr);
    s_mx_capacity = capacity;
}

static void memexport_draw(int sf, GeometrySpan ib, unsigned nverts, const u32 *remap, unsigned nrows)
{
    static unsigned reported;
    D3D11_MAPPED_SUBRESOURCE m;
    D3D11_BOX counter = {0, 0, 0, 4, 1, 1};
    const u32 zero = 0;
    ID3D11UnorderedAccessView *none = 0;
    if (!s_sf.vs || ID3D11Device_GetFeatureLevel(s_dev) < D3D_FEATURE_LEVEL_11_1)
        xb_stop("d3d_memexport", "vertex UAV writes require D3D feature level 11.1", s_vs_addr);
    memexport_room(nverts);
    memexport_bind_indices(remap, nverts, nrows);
    ID3D11DeviceContext_UpdateSubresource(s_ctx, (ID3D11Resource *)s_mx_log, 0, &counter, &zero, 0, 0);
    ID3D11DeviceContext_OMSetRenderTargetsAndUnorderedAccessViews(s_ctx, D3D11_KEEP_RENDER_TARGETS_AND_DEPTH_STENCIL,
                                                                0, 0, 4, 1, &s_mx_uav, 0);
    draw_issue(sf, 0, ib, nverts);
    ID3D11DeviceContext_OMSetRenderTargetsAndUnorderedAccessViews(s_ctx, D3D11_KEEP_RENDER_TARGETS_AND_DEPTH_STENCIL,
                                                                0, 0, 4, 1, &none, 0);
    ID3D11DeviceContext_CopyResource(s_ctx, (ID3D11Resource *)s_mx_read, (ID3D11Resource *)s_mx_log);
    if (FAILED(ID3D11DeviceContext_Map(s_ctx, (ID3D11Resource *)s_mx_read, 0, D3D11_MAP_READ, 0, &m)))
        xb_stop("d3d_memexport", "cannot read back the export log", s_vs_addr);
    const u32 *words = m.pData;
    const unsigned count = words[0];
    if (count > s_mx_capacity) xb_stop("d3d_memexport", "the export log overflowed", s_vs_addr);
    for (unsigned i = 0; i < count; ++i) {
        u32 at = words[2 + 2 * i] | 0x20000000u;
        if (!xb_mem_readable(at, 4)) xb_stop("d3d_memexport", "export to uncommitted guest physical memory", at);
    }
    for (unsigned i = 0; i < count; ++i)
        wr32r(words[2 + 2 * i] | 0x20000000u, words[3 + 2 * i]);
    if (count && reported++ < 4)
        port_log("d3d memexport: shader %08x wrote %u guest words from %u vertices, first physical address %08x\n",
                 s_vs_addr, count, nverts, words[2]);
    ID3D11DeviceContext_Unmap(s_ctx, (ID3D11Resource *)s_mx_read, 0);
}
