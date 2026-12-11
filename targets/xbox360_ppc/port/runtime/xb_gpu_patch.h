/* One host control point carries a row of factors and guest attributes.
 * Adaptive quad factors follow the guest's perimeter order, starting at V=0. */
static DrawSrv s_patch_rows;
static ID3D11VertexShader *s_patch_vs;
static ID3D11HullShader *s_quad_hs, *s_triangle_hs;

static const char patch_vs[] =
    "struct PatchInput { uint row : PATCH_ROW; float4 edges : PATCH_EDGES; };\n"
    "cbuffer PatchDraw : register(b3) { uint row_stride; };\n"
    "Buffer<float4> rows : register(t17);\n"
    "PatchInput main(uint id : SV_VertexID) { PatchInput p; p.row = id; p.edges = rows[id * row_stride]; return p; }\n";

static const char adaptive_quad_hs[] =
    "struct PatchInput { uint row : PATCH_ROW; float4 edges : PATCH_EDGES; };\n"
    "struct PatchPoint { uint row : PATCH_ROW; };\n"
    "struct PatchFactors { float edge[4] : SV_TessFactor; float inside[2] : SV_InsideTessFactor; };\n"
    "PatchFactors factors(InputPatch<PatchInput, 1> p) {\n"
    "    float4 e = p[0].edges.wxyz;\n"
    "    PatchFactors f; f.edge[0] = e.x; f.edge[1] = e.y; f.edge[2] = e.z; f.edge[3] = e.w;\n"
    "    f.inside[0] = min(e.y, e.w); f.inside[1] = min(e.x, e.z); return f;\n"
    "}\n"
    "[domain(\"quad\")] [partitioning(\"fractional_even\")] [outputtopology(\"triangle_cw\")]\n"
    "[outputcontrolpoints(1)] [patchconstantfunc(\"factors\")]\n"
    "PatchPoint main(InputPatch<PatchInput, 1> p, uint id : SV_OutputControlPointID) {\n"
    "    PatchPoint o; o.row = p[id].row; return o;\n"
    "}\n";

static const char continuous_triangle_hs[] =
    "struct PatchInput { uint row : PATCH_ROW; float4 edges : PATCH_EDGES; };\n"
    "struct PatchPoint { uint row : PATCH_ROW; };\n"
    "struct PatchFactors { float edge[3] : SV_TessFactor; float inside : SV_InsideTessFactor; };\n"
    "PatchFactors factors(InputPatch<PatchInput, 1> p) {\n"
    "    PatchFactors f; f.edge[0] = f.edge[1] = f.edge[2] = f.inside = p[0].edges.x; return f;\n"
    "}\n"
    "[domain(\"tri\")] [partitioning(\"fractional_even\")] [outputtopology(\"triangle_cw\")]\n"
    "[outputcontrolpoints(1)] [patchconstantfunc(\"factors\")]\n"
    "PatchPoint main(InputPatch<PatchInput, 1> p, uint id : SV_OutputControlPointID) {\n"
    "    PatchPoint o; o.row = p[id].row; return o;\n"
    "}\n";

static ID3D11HullShader *patch_shaders(int quad)
{
    ID3DBlob *code;
    HRESULT hr;
    if (!s_patch_vs) {
        code = compile(patch_vs, "vs_5_0", "patch vertex shader");
        hr = ID3D11Device_CreateVertexShader(s_dev, ID3D10Blob_GetBufferPointer(code), ID3D10Blob_GetBufferSize(code), 0, &s_patch_vs);
        ID3D10Blob_Release(code);
        if (FAILED(hr)) gpu_fail("create patch vertex shader", hr);
    }
    ID3D11HullShader **hs = quad ? &s_quad_hs : &s_triangle_hs;
    if (!*hs) {
        code = compile(quad ? adaptive_quad_hs : continuous_triangle_hs, "hs_5_0", "patch hull shader");
        hr = ID3D11Device_CreateHullShader(s_dev, ID3D10Blob_GetBufferPointer(code), ID3D10Blob_GetBufferSize(code), 0, hs);
        ID3D10Blob_Release(code);
        if (FAILED(hr)) gpu_fail("create patch hull shader", hr);
    }
    return *hs;
}

static ID3D11DomainShader *patch_domain_shader(HostShader *h, const XbShader *s, int quad)
{
    static const char define[] = "#define XB_PATCH_DOMAIN 1\n";
    if (!s->hlsl || !strstr(s->hlsl, quad ? "[domain(\"quad\")]" : "[domain(\"tri\")]"))
        xb_stop("d3d_tess", "domain program does not match the patch fetches", s->addr);
    if (h->patch_ds) return h->patch_ds;
    size_t n = strlen(s->hlsl) + sizeof define;
    char *src = malloc(n);
    if (!src) xb_stop("d3d_tess", "cannot allocate the quad domain source", s->addr);
    memcpy(src, define, sizeof define - 1);
    strcpy_s(src + sizeof define - 1, n - sizeof define + 1, s->hlsl);
    ID3DBlob *code = compile(src, "ds_5_0", "patch domain shader");
    free(src);
    HRESULT hr = ID3D11Device_CreateDomainShader(s_dev, ID3D10Blob_GetBufferPointer(code), ID3D10Blob_GetBufferSize(code), 0, &h->patch_ds);
    ID3D10Blob_Release(code);
    if (FAILED(hr)) gpu_fail("create patch domain shader", hr);
    return h->patch_ds;
}

static void patch_constants(void)
{
    if (s_ring) {
        const UINT vs_size = 256u, kit_size = 16u;
        ID3D11DeviceContext1_DSSetConstantBuffers1(s_ctx1, 0, 1, &s_ring, &s_cb_first[0], &vs_size);
        ID3D11DeviceContext1_DSSetConstantBuffers1(s_ctx1, 2, 1, &s_ring, &s_kit_first, &kit_size);
    } else {
        ID3D11DeviceContext_DSSetConstantBuffers(s_ctx, 0, 1, &s_cb[0]);
        ID3D11DeviceContext_DSSetConstantBuffers(s_ctx, 2, 1, &s_kit_cb);
    }
}

void xb_gpu_draw_patches(unsigned prim, unsigned first, unsigned count, unsigned stride, const float *rows)
{
    const XbShader *vsd = xb_shader_find(s_vs_addr), *psd = xb_shader_find(s_ps_addr);
    if (!vsd || (s_ps_addr && (!psd || !psd->hlsl)))
        xb_stop("d3d_tess", "draw has an unconverted shader", vsd ? s_ps_addr : s_vs_addr);
    gpu_init();
    int quad = prim == 18;
    ID3D11HullShader *hs = patch_shaders(quad);
    HostShader *vs = shader_for(vsd), *ps = psd ? shader_for(psd) : 0;
    ID3D11DomainShader *ds = patch_domain_shader(vs, vsd, quad);
    HostShader input = {0};
    input.vs = s_patch_vs;
    input.vertex_texture = vs->vertex_texture;
    GeometrySpan empty = {0};
    draw_bind(0, &input, ps, psd, empty, 0, prim);
    ID3D11ShaderResourceView *rows_view = draw_srv_upload(&s_patch_rows, DXGI_FORMAT_R32G32B32A32_FLOAT, 16, count * stride, rows);
    const u32 draw[4] = {stride, first, 0, 0};
    ID3D11Buffer *cb = draw_words(draw);
    patch_constants();
    ID3D11DeviceContext_VSSetConstantBuffers(s_ctx, 3, 1, &cb);
    ID3D11DeviceContext_DSSetConstantBuffers(s_ctx, 3, 1, &cb);
    ID3D11DeviceContext_VSSetShaderResources(s_ctx, 17, 1, &rows_view);
    ID3D11DeviceContext_DSSetShaderResources(s_ctx, 17, 1, &rows_view);
    ID3D11DeviceContext_HSSetShader(s_ctx, hs, 0, 0);
    ID3D11DeviceContext_DSSetShader(s_ctx, ds, 0, 0);
    xb_fcap_draw(prim, count, stride - (quad ? 1u : 2u), 0);
    ID3D11DeviceContext_Draw(s_ctx, count, 0);
    ID3D11DeviceContext_HSSetShader(s_ctx, 0, 0, 0);
    ID3D11DeviceContext_DSSetShader(s_ctx, 0, 0, 0);
    ID3D11ShaderResourceView *none[18] = {0};
    ID3D11DeviceContext_VSSetShaderResources(s_ctx, 17, 1, none);
    ID3D11DeviceContext_DSSetShaderResources(s_ctx, 0, 18, none);
    fcap_draw_after();
    draw_colour_written(psd);
    ++s_draws;
}
