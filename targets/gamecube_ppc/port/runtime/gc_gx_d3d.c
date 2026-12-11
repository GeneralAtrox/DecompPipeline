/* The host's side of GX draws, on the base's Direct3D 11 device (port/base/present.h owns the device, the swap chain
 * and the window). Each draw's vertices are read (gc_gx_vtx.c) and put through XF on the CPU (gc_gx_xf.c), its
 * primitives turned into a triangle list in a ring vertex buffer, and drawn into the EFB (gc_gx_dev.h) with:
 *   - the viewport from XF 0x101a..0x101f less the scissor offset (BP 0x59), the scissor box (BP 0x20/0x21),
 *     face culling from GEN_MODE (BP 0x00);
 *   - the depth mode (BP 0x40), the blend mode (BP 0x41, destination alpha only when PE's format has it, BP 0x43),
 *     logic ops (all three in gc_gx_logic.c); BP 0x43 bit 6 (Z before texturing) draws with an early-depth shader, so
 *     a fragment the alpha test rejects still writes depth, as Flipper's does;
 *   - the TEV shader (gc_gx_tev.c) with each enabled stage's texture map bound (gc_gx_texcache.c).
 * Not done: lines and points, fog range adjustment, indirect textures, the bounding box, z-textures.
 *
 * Nearest existing: targets/xbox360_ppc/port/runtime/xb_gpu.c (Xbox 360 draws onto the same base device). */
#define COBJMACROS
#include <windows.h>
struct ID3D10Effect;
#include <d3dcompiler.h>
#include <math.h>
#include <string.h>
#include "gc_gx_fcap.h"
#include "base.h"

#define RING_BYTES (16u << 20)
#define MAX_VTX 65536u

GxDev g_gxd;
static ID3D11VertexShader *s_vs;
static ID3D11PixelShader *s_ps, *s_ps_early;
static ID3D11InputLayout *s_il;
static ID3D11Buffer *s_vb, *s_cb;
static ID3D11RasterizerState *s_rs[3];
static ID3D11ShaderResourceView *s_white;
static ID3D11SamplerState *s_white_samp;
static u32 s_ring_at, s_draws[8], s_skipped, s_frame_draws, s_triangles, s_vertices;
static u64 s_vertex_bytes;
static GxIn s_in[MAX_VTX];
static GxVtx s_out[MAX_VTX];

#ifdef GC_GPU_REPLAY
#include "gx_tev_vs.h"
#include "gx_tev_ps.h"
#include "gx_tev_early.h"
#include "gx_tev_logic.h"
#include "gx_tev_logic_early.h"
#endif

ID3D10Blob *gx_compile_tev(const char *entry, const char *profile)
{
#ifdef GC_GPU_REPLAY
    /* Each entry point by its exact name: an early-Z entry run as its late-Z twin would not write depth for a fragment
     * the alpha test discards (gc_replay_build.py compiles all five) */
    static const struct { const char *entry; const void *bytes; size_t size; } k_code[] = {
        {"vs_main", gx_tev_vs, sizeof gx_tev_vs}, {"ps_main", gx_tev_ps, sizeof gx_tev_ps},
        {"ps_early", gx_tev_early, sizeof gx_tev_early}, {"ps_logic", gx_tev_logic, sizeof gx_tev_logic},
        {"ps_logic_early", gx_tev_logic_early, sizeof gx_tev_logic_early}};
    ID3D10Blob *code = NULL;
    u32 i = 0;
    (void)profile;
    while (i < _countof(k_code) && strcmp(entry, k_code[i].entry)) i++;
    if (i == _countof(k_code)) {
        port_log("gx: the replay has no compiled TEV entry point %s\n", entry);
        return NULL;
    }
#ifdef GC_REPLAY_TESTS
    if (gx_replay_plant == 5 && (i == 2u || i == 4u)) i--; /* plant: early-Z entries aliased to late-Z */
#endif
    if (SUCCEEDED(D3DCreateBlob(k_code[i].size, &code))) memcpy(ID3D10Blob_GetBufferPointer(code), k_code[i].bytes, k_code[i].size);
    return code;
#else
    ID3D10Blob *code = NULL, *err = NULL;
    HRESULT hr = D3DCompile(gx_tev_hlsl, strlen(gx_tev_hlsl), "gx_tev", NULL, NULL, entry, profile, D3DCOMPILE_OPTIMIZATION_LEVEL3, 0,
                            &code, &err);
    if (FAILED(hr)) port_log("gx: the TEV shader's %s does not compile: %s\n", entry, err ? (const char *)ID3D10Blob_GetBufferPointer(err) : "?");
    if (err) ID3D10Blob_Release(err);
    return SUCCEEDED(hr) ? code : NULL;
#endif
}
static const char k_blit[] =
    "cbuffer B : register(b0) { float4 rect; };\n"
    "Texture2D t : register(t0); SamplerState s : register(s0);\n"
    "struct VO { float4 pos : SV_Position; float2 uv : TEXCOORD0; };\n"
    "VO vs_main(uint id : SV_VertexID) { VO o; float2 p = float2((id << 1) & 2, id & 2);\n"
    "  o.pos = float4(p * float2(2, -2) + float2(-1, 1), 0, 1); o.uv = rect.xy + p * rect.zw; return o; }\n"
    "float4 ps_main(VO i) : SV_Target { float2 d; t.GetDimensions(d.x, d.y); float2 h = 0.5 / d;\n"
    "  return float4(t.Sample(s, clamp(i.uv, rect.xy + h, rect.xy + rect.zw - h)).rgb, 1); }\n";
/* (the copy's rectangle is filtered only from its own texels: scaled to a larger frame, its last row would otherwise
 * blend with the EFB's row below it, a dark line under the logos at 2560x1600) */
static int make_buffer(UINT bytes, UINT bind, ID3D11Buffer **b)
{
    D3D11_BUFFER_DESC d;
    memset(&d, 0, sizeof d);
    d.ByteWidth = bytes, d.Usage = D3D11_USAGE_DYNAMIC, d.BindFlags = bind, d.CPUAccessFlags = D3D11_CPU_ACCESS_WRITE;
    return SUCCEEDED(ID3D11Device_CreateBuffer(g_gfx.dev, &d, NULL, b));
}

static int make_targets(void)
{
    D3D11_TEXTURE2D_DESC d = {0};
    D3D11_RENDER_TARGET_VIEW_DESC r = {DXGI_FORMAT_R8G8B8A8_UNORM, D3D11_RTV_DIMENSION_TEXTURE2D, {{0}}};
    D3D11_SHADER_RESOURCE_VIEW_DESC s = {DXGI_FORMAT_R8G8B8A8_UNORM, D3D11_SRV_DIMENSION_TEXTURE2D, {{0, 1}}};
    d.Width = GX_EFB_W, d.Height = GX_EFB_H, d.MipLevels = 1, d.ArraySize = 1, d.SampleDesc.Count = 1, d.Usage = D3D11_USAGE_DEFAULT;
    d.Format = DXGI_FORMAT_R8G8B8A8_TYPELESS, d.BindFlags = D3D11_BIND_RENDER_TARGET | D3D11_BIND_SHADER_RESOURCE;
    if (FAILED(ID3D11Device_CreateTexture2D(g_gfx.dev, &d, NULL, &g_gxd.efb)) ||
        FAILED(ID3D11Device_CreateRenderTargetView(g_gfx.dev, (ID3D11Resource *)g_gxd.efb, &r, &g_gxd.efb_rtv)) ||
        FAILED(ID3D11Device_CreateShaderResourceView(g_gfx.dev, (ID3D11Resource *)g_gxd.efb, &s, &g_gxd.efb_srv)))
        return 0;
    d.Format = DXGI_FORMAT_D24_UNORM_S8_UINT, d.BindFlags = D3D11_BIND_DEPTH_STENCIL;
    return SUCCEEDED(ID3D11Device_CreateTexture2D(g_gfx.dev, &d, NULL, &g_gxd.depth)) &&
           SUCCEEDED(ID3D11Device_CreateDepthStencilView(g_gfx.dev, (ID3D11Resource *)g_gxd.depth, NULL, &g_gxd.dsv));
}

static int make_white(void)
{
    static const u32 white = 0xFFFFFFFFu;
    D3D11_TEXTURE2D_DESC d;
    D3D11_SUBRESOURCE_DATA sd = {&white, 4, 0};
    D3D11_SAMPLER_DESC sm;
    ID3D11Texture2D *t;
    memset(&d, 0, sizeof d);
    d.Width = d.Height = d.MipLevels = d.ArraySize = d.SampleDesc.Count = 1;
    d.Format = DXGI_FORMAT_R8G8B8A8_UNORM, d.Usage = D3D11_USAGE_IMMUTABLE, d.BindFlags = D3D11_BIND_SHADER_RESOURCE;
    if (FAILED(ID3D11Device_CreateTexture2D(g_gfx.dev, &d, &sd, &t))) return 0;
    ID3D11Device_CreateShaderResourceView(g_gfx.dev, (ID3D11Resource *)t, NULL, &s_white);
    ID3D11Texture2D_Release(t);
    memset(&sm, 0, sizeof sm);
    sm.Filter = D3D11_FILTER_MIN_MAG_MIP_LINEAR, sm.MaxLOD = D3D11_FLOAT32_MAX;
    sm.AddressU = sm.AddressV = sm.AddressW = D3D11_TEXTURE_ADDRESS_CLAMP;
    ID3D11Device_CreateSamplerState(g_gfx.dev, &sm, &s_white_samp);
    g_gxd.blit_samp = s_white_samp, g_gxd.white = s_white;
    return s_white && s_white_samp;
}

int gx_dev_ready(void)
{
    static const D3D11_CULL_MODE cull[] = {D3D11_CULL_NONE, D3D11_CULL_BACK, D3D11_CULL_FRONT};
    static const D3D11_INPUT_ELEMENT_DESC il[] = {
        {"POSITION", 0, DXGI_FORMAT_R32G32B32A32_FLOAT, 0, 0, D3D11_INPUT_PER_VERTEX_DATA, 0},
        {"COLOR", 0, DXGI_FORMAT_R8G8B8A8_UNORM, 0, 16, D3D11_INPUT_PER_VERTEX_DATA, 0},
        {"COLOR", 1, DXGI_FORMAT_R8G8B8A8_UNORM, 0, 20, D3D11_INPUT_PER_VERTEX_DATA, 0},
        {"TEXCOORD", 0, DXGI_FORMAT_R32G32B32_FLOAT, 0, 24, D3D11_INPUT_PER_VERTEX_DATA, 0},
        {"TEXCOORD", 1, DXGI_FORMAT_R32G32B32_FLOAT, 0, 36, D3D11_INPUT_PER_VERTEX_DATA, 0},
        {"TEXCOORD", 2, DXGI_FORMAT_R32G32B32_FLOAT, 0, 48, D3D11_INPUT_PER_VERTEX_DATA, 0},
        {"TEXCOORD", 3, DXGI_FORMAT_R32G32B32_FLOAT, 0, 60, D3D11_INPUT_PER_VERTEX_DATA, 0},
        {"TEXCOORD", 4, DXGI_FORMAT_R32G32B32_FLOAT, 0, 72, D3D11_INPUT_PER_VERTEX_DATA, 0},
        {"TEXCOORD", 5, DXGI_FORMAT_R32G32B32_FLOAT, 0, 84, D3D11_INPUT_PER_VERTEX_DATA, 0},
        {"TEXCOORD", 6, DXGI_FORMAT_R32G32B32_FLOAT, 0, 96, D3D11_INPUT_PER_VERTEX_DATA, 0},
        {"TEXCOORD", 7, DXGI_FORMAT_R32G32B32_FLOAT, 0, 108, D3D11_INPUT_PER_VERTEX_DATA, 0}};
    D3D11_RASTERIZER_DESC rd;
    ID3D10Blob *vs, *ps, *pse;
    if (g_gxd.ready || g_gxd.failed || !g_gfx.dev) return g_gxd.ready;
    g_gxd.failed = 1;
    if ((vs = gx_compile_tev("vs_main", "vs_5_0")) == NULL) return 0;
    if ((ps = gx_compile_tev("ps_main", "ps_5_0")) == NULL) return ID3D10Blob_Release(vs), 0;
    if ((pse = gx_compile_tev("ps_early", "ps_5_0")) == NULL) return ID3D10Blob_Release(vs), ID3D10Blob_Release(ps), 0;
    int ok = SUCCEEDED(ID3D11Device_CreateVertexShader(g_gfx.dev, ID3D10Blob_GetBufferPointer(vs), ID3D10Blob_GetBufferSize(vs), NULL, &s_vs)) &&
         SUCCEEDED(ID3D11Device_CreatePixelShader(g_gfx.dev, ID3D10Blob_GetBufferPointer(ps), ID3D10Blob_GetBufferSize(ps), NULL, &s_ps)) &&
         SUCCEEDED(ID3D11Device_CreatePixelShader(g_gfx.dev, ID3D10Blob_GetBufferPointer(pse), ID3D10Blob_GetBufferSize(pse), NULL, &s_ps_early)) &&
         SUCCEEDED(ID3D11Device_CreateInputLayout(g_gfx.dev, il, _countof(il), ID3D10Blob_GetBufferPointer(vs), ID3D10Blob_GetBufferSize(vs), &s_il));
    ID3D10Blob_Release(vs), ID3D10Blob_Release(ps), ID3D10Blob_Release(pse);
    memset(&rd, 0, sizeof rd);
    rd.FillMode = D3D11_FILL_SOLID, rd.DepthClipEnable = TRUE, rd.ScissorEnable = TRUE;
    for (u32 i = 0; ok && i < sizeof cull / sizeof cull[0]; i++) {
        rd.CullMode = cull[i];
        ok = SUCCEEDED(ID3D11Device_CreateRasterizerState(g_gfx.dev, &rd, &s_rs[i]));
    }
    ok = ok && make_buffer(RING_BYTES, D3D11_BIND_VERTEX_BUFFER, &s_vb) &&
         make_buffer(GX_TEV_CB_WORDS * 4u, D3D11_BIND_CONSTANT_BUFFER, &s_cb) && make_buffer(16, D3D11_BIND_CONSTANT_BUFFER, &g_gxd.blit_cb) &&
         make_targets() && make_white() && gfx_shaders(k_blit, "gx_blit", &g_gxd.blit_vs, &g_gxd.blit_ps);
    if (!ok) {
        port_log("gx: the device side could not be set up; draws are counted only\n");
        return 0;
    }
    gx_logic_init();
    g_gxd.failed = 0, g_gxd.ready = 1;
    gx_efb_clear(1);
    port_log("gx: drawing on Direct3D 11 into a %ux%u EFB\n", GX_EFB_W, GX_EFB_H);
    return 1;
}

/* The viewport and scissor box in EFB pixels; flip: the viewport's own mirroring, done on the vertices */
static void view(D3D11_VIEWPORT *vp, D3D11_RECT *sc, int *flip_x, int *flip_y)
{
    f32 wd = gx_xf_f(0x101A), ht = gx_xf_f(0x101B), zr = gx_xf_f(0x101C), xo = gx_xf_f(0x101D), yo = gx_xf_f(0x101E), fz = gx_xf_f(0x101F);
    u32 so = g_gx.bp[0x59];
#ifdef GC_REPLAY_TESTS
    if (gx_replay_plant == 9) so = 0; /* plant: the scissor offset ignored */
#endif
    u32 ox = so ? (so & 0x3FFu) * 2u : 342u, oy = so ? (so >> 10 & 0x3FFu) * 2u : 342u, a = g_gx.bp[0x20], b = g_gx.bp[0x21];
    f32 lo = (fz - zr) / 16777215.0f, hi = fz / 16777215.0f;
    *flip_x = wd < 0.0f, *flip_y = ht > 0.0f;
    vp->Width = 2.0f * fabsf(wd), vp->Height = 2.0f * fabsf(ht);
    vp->TopLeftX = xo - fabsf(wd) - (f32)ox, vp->TopLeftY = yo - fabsf(ht) - (f32)oy;
    vp->MinDepth = lo < 0.0f ? 0.0f : lo > 1.0f ? 1.0f : lo, vp->MaxDepth = hi < 0.0f ? 0.0f : hi > 1.0f ? 1.0f : hi;
    if (vp->MinDepth > vp->MaxDepth) vp->MinDepth = vp->MaxDepth;
    sc->left = (LONG)(a >> 12 & 0x7FFu) - (LONG)ox, sc->top = (LONG)(a & 0x7FFu) - (LONG)oy;
    sc->right = (LONG)(b >> 12 & 0x7FFu) - (LONG)ox + 1, sc->bottom = (LONG)(b & 0x7FFu) - (LONG)oy + 1;
    if (sc->left < 0) sc->left = 0;
    if (sc->top < 0) sc->top = 0;
}

/* The draw's primitives as a triangle list of vertex numbers into idx; their count */
static u32 triangles(u32 prim, u32 n, u32 *idx)
{
    u32 k = 0;
    if (prim == GX_DRAW_QUADS || prim == GX_DRAW_QUADS2)
        for (u32 i = 0; i + 3 < n; i += 4) idx[k++] = i, idx[k++] = i + 1, idx[k++] = i + 2, idx[k++] = i, idx[k++] = i + 2, idx[k++] = i + 3;
    else if (prim == GX_DRAW_TRIANGLES)
        for (u32 i = 0; i + 2 < n; i += 3) idx[k++] = i, idx[k++] = i + 1, idx[k++] = i + 2;
    else if (prim == GX_DRAW_TRISTRIP)
        for (u32 i = 0; i + 2 < n; i++) idx[k++] = i & 1u ? i + 1 : i, idx[k++] = i & 1u ? i : i + 1, idx[k++] = i + 2;
    else if (prim == GX_DRAW_TRIFAN)
        for (u32 i = 1; i + 1 < n; i++) idx[k++] = 0, idx[k++] = i, idx[k++] = i + 1;
    return k;
}

static void bind(u32 cull)
{
    ID3D11DeviceContext *c = g_gfx.ctx;
    ID3D11RenderTargetView *rt = gx_logic_rtv && gx_logic_on(g_gx.bp[0x41]) ? gx_logic_rtv : g_gxd.efb_rtv;
    ID3D11BlendState *blend;
    float factor[4];
    int early = g_gx.bp[0x43] >> 6 & 1u;
    ID3D11ShaderResourceView *srv[8];
    ID3D11SamplerState *smp[8];
    D3D11_MAPPED_SUBRESOURCE m;
    UINT stride = sizeof(GxVtx), off = 0;
    u32 stages = (g_gx.bp[0x00] >> 10 & 15u) + 1u, done = 0;
    for (u32 i = 0; i < 8; i++) srv[i] = s_white, smp[i] = s_white_samp;
    gx_tex_views = gx_tex_prec = 0;
    for (u32 s = 0; s < stages; s++) {
        u32 tr = g_gx.bp[0x28u + s / 2u] >> (s & 1u ? 12 : 0), map = tr & 7u;
        ID3D11ShaderResourceView *v;
        if (!(tr >> 6 & 1u) || (done >> map & 1u)) continue;
        done |= 1u << map;
        if ((v = gx_tex_bind(map, &smp[map])) != NULL) srv[map] = v;
        if (!smp[map]) smp[map] = s_white_samp;
    }
    if (SUCCEEDED(ID3D11DeviceContext_Map(c, (ID3D11Resource *)s_cb, 0, D3D11_MAP_WRITE_DISCARD, 0, &m))) {
        gx_tev_constants((u32 *)m.pData);
        ID3D11DeviceContext_Unmap(c, (ID3D11Resource *)s_cb, 0);
    }
    ID3D11DeviceContext_OMSetRenderTargets(c, 1, &rt, g_gxd.dsv);
    blend = gx_blend_state(factor);
    ID3D11DeviceContext_OMSetBlendState(c, blend, factor, 0xFFFFFFFFu);
    ID3D11DeviceContext_OMSetDepthStencilState(c, gx_depth_state(), 0);
#ifdef GC_REPLAY_TESTS
    if (gx_replay_plant == 2) cull = 0;
#endif
    ID3D11DeviceContext_RSSetState(c, s_rs[cull]);
    ID3D11DeviceContext_IASetInputLayout(c, s_il);
    ID3D11DeviceContext_IASetPrimitiveTopology(c, D3D11_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
    ID3D11DeviceContext_IASetVertexBuffers(c, 0, 1, &s_vb, &stride, &off);
    ID3D11DeviceContext_VSSetShader(c, s_vs, NULL, 0);
    ID3D11DeviceContext_PSSetShader(c, rt == gx_logic_rtv ? (early && gx_logic_ps_early ? gx_logic_ps_early : gx_logic_ps) : early ? s_ps_early : s_ps,
                                    NULL, 0);
    ID3D11DeviceContext_PSSetConstantBuffers(c, 0, 1, &s_cb);
    ID3D11DeviceContext_PSSetShaderResources(c, 0, 8, srv);
    ID3D11DeviceContext_PSSetSamplers(c, 0, 8, smp);
}

void gx_draw(u32 prim, u32 vat, u32 count, const u8 *data, u32 bytes)
{
    static u32 idx[MAX_VTX * 3u];
    D3D11_VIEWPORT vp;
    D3D11_RECT sc;
    D3D11_MAPPED_SUBRESOURCE m;
    u32 n, need, cull = g_gx.bp[0x00] >> 14 & 3u;
    int fx, fy;
    s_draws[(prim >> 3) & 7u]++;
    s_vertices += count;
    s_vertex_bytes += bytes;
    s_frame_draws++;
    if (cull == 3u && prim <= GX_DRAW_TRIFAN) {
        if (g_fcap_on) gx_fcap_skip(prim, count, "both faces culled", 1);
        return;
    }
    if (!gx_dev_ready() || count > MAX_VTX) {
        if (g_fcap_on) gx_fcap_skip(prim, count, "draw unavailable", 0);
        s_skipped++;
        return;
    }
    if (!(n = triangles(prim, count, idx))) {
        if (g_fcap_on) gx_fcap_skip(prim, count, prim > GX_DRAW_TRIFAN ? "unhandled GX primitive" : "incomplete primitive",
                                    prim <= GX_DRAW_TRIFAN);
        s_skipped++;
        return;
    }
    need = n * (u32)sizeof(GxVtx);
    if (need > RING_BYTES) {
        if (g_fcap_on) gx_fcap_skip(prim, count, "vertex buffer overflow", 0);
        s_skipped++;
        return;
    }
    gx_vtx_decode(vat, count, data, s_in);
    view(&vp, &sc, &fx, &fy);
    for (u32 i = 0; i < count; i++) {
        gx_xf_vertex(&s_in[i], &s_out[i]);
        if (fx) s_out[i].pos[0] = -s_out[i].pos[0];
        if (fy) s_out[i].pos[1] = -s_out[i].pos[1];
    }
    if (gx_trace_on()) gx_trace_data = data, gx_trace_draw(prim, vat, count, s_in, s_out);
    gfx_lock();
    if (s_ring_at + need > RING_BYTES) s_ring_at = 0;
    if (SUCCEEDED(ID3D11DeviceContext_Map(g_gfx.ctx, (ID3D11Resource *)s_vb, 0, s_ring_at ? D3D11_MAP_WRITE_NO_OVERWRITE : D3D11_MAP_WRITE_DISCARD, 0, &m))) {
        GxVtx *o = (GxVtx *)((u8 *)m.pData + s_ring_at);
        for (u32 i = 0; i < n; i++) {
            GxVtx v = s_out[idx[i]]; /* snapped for the rasterizer only: the draw's records keep XF's positions */
            gx_xf_snap(&v, vp.TopLeftX, vp.TopLeftY, vp.Width, vp.Height);
            o[i] = v;
        }
        ID3D11DeviceContext_Unmap(g_gfx.ctx, (ID3D11Resource *)s_vb, 0);
        bind(cull);
        if (g_fcap_on) gx_fcap_draw(prim, count, s_out, &vp, &sc);
        ID3D11DeviceContext_RSSetViewports(g_gfx.ctx, 1, &vp);
        ID3D11DeviceContext_RSSetScissorRects(g_gfx.ctx, 1, &sc);
        ID3D11DeviceContext_Draw(g_gfx.ctx, n, s_ring_at / (u32)sizeof(GxVtx));
        s_ring_at += need;
        s_triangles += n / 3u;
    } else if (g_fcap_on) gx_fcap_skip(prim, count, "vertex buffer map failed", 0);
    gfx_unlock();
}

u32 gx_frame_draws(int reset)
{
    u32 n = s_frame_draws;
    if (reset) s_frame_draws = 0;
    return n;
}

void gx_d3d_report(void)
{
    static const char *const prim[8] = {"quads", "quads2", "triangles", "tristrip", "trifan", "lines", "linestrip", "points"};
    char line[400];
    int n = sprintf_s(line, sizeof line, "gx draws: %u vertices, %llu vertex bytes, %u triangles drawn, %u draws not drawn;", s_vertices,
                      (unsigned long long)s_vertex_bytes, s_triangles, s_skipped);
    for (unsigned i = 0; i < 8; i++)
        if (s_draws[i]) n += sprintf_s(line + n, sizeof line - n, " %s %u", prim[i], s_draws[i]);
    port_log("%s\n", line);
    gx_efb_report();
    gx_tex_report();
}
