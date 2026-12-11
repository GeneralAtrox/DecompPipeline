static ID3D11PixelShader *resolve_clamp_shader(void)
{
    static ID3D11PixelShader *ps;
    if (!ps) {
        const char *src =
            "Texture2D t : register(t0); cbuffer Scale : register(b3) { float4 k; float4 region; };"
            "float4 main(float4 p : SV_Position) : SV_Target {"
            " float4 c = t.Load(int3(p.xy + region.xy, 0));"
            " if (k.y > 0) c = float4(clamp(c.rgb, 0, k.y), saturate(c.a));"
            " return saturate(c * k.x); }";
        ID3DBlob *code = compile(src, "ps_5_0", "clamped resolve");
        HRESULT hr = ID3D11Device_CreatePixelShader(s_dev, ID3D10Blob_GetBufferPointer(code),
                                                   ID3D10Blob_GetBufferSize(code), 0, &ps);
        ID3D10Blob_Release(code);
        if (FAILED(hr)) gpu_fail("clamped resolve ps", hr);
    }
    return ps;
}

/* A resolve needs a fullscreen draw, but ordinary draws bind their own
 * shaders, input and raster state. Leave those bindings dirty for the next
 * draw. Preserve outputs and viewport (including a rejected guest viewport's
 * previous value), and blend because present can consume it before a draw. */
static void resolve_blit(XbHostTex *src, XbHostTex *dst, const D3D11_VIEWPORT *viewport, const float k[8], ID3D11PixelShader *ps)
{
    ID3D11RenderTargetView *targets[4];
    ID3D11DepthStencilView *depth;
    ID3D11BlendState *blend = s_sf.bs;
    float factor[4];
    UINT mask = 0xffffffffu, nvp = D3D11_VIEWPORT_AND_SCISSORRECT_OBJECT_COUNT_PER_PIPELINE;
    D3D11_VIEWPORT previous[D3D11_VIEWPORT_AND_SCISSORRECT_OBJECT_COUNT_PER_PIPELINE];
    ID3D11ShaderResourceView *none = 0;
    int get_targets = !s_sf.tgt_valid, get_blend = !s_sf.blend_valid;
    unsigned i;

    if (get_targets) ID3D11DeviceContext_OMGetRenderTargets(s_ctx, 4, targets, &depth);
    else memcpy(targets, s_sf.rtv, sizeof targets), depth = s_sf.dsv;
    if (get_blend) ID3D11DeviceContext_OMGetBlendState(s_ctx, &blend, factor, &mask);
    else memcpy(factor, s_sf.bf, sizeof factor);
    if (s_sf.tgt_valid && s_sf.vp.MinDepth <= s_sf.vp.MaxDepth &&
        s_sf.vp.Width <= D3D11_VIEWPORT_BOUNDS_MAX && s_sf.vp.Height <= D3D11_VIEWPORT_BOUNDS_MAX) {
        previous[0] = s_sf.vp;
        nvp = 1;
    } else ID3D11DeviceContext_RSGetViewports(s_ctx, &nvp, previous);

    if (!cb_fill(s_scale_cb, k, 8 * sizeof *k))
        xb_stop("d3d_resolve", "could not map resolve constants", 0);
    ID3D11DeviceContext_OMSetRenderTargets(s_ctx, 1, &dst->rtv, 0);
    ID3D11DeviceContext_RSSetViewports(s_ctx, 1, viewport);
    ID3D11DeviceContext_RSSetState(s_ctx, s_raster);
    ID3D11DeviceContext_OMSetBlendState(s_ctx, 0, 0, 0xffffffffu);
    ID3D11DeviceContext_OMSetDepthStencilState(s_ctx, s_depth_off, 0);
    ID3D11DeviceContext_PSSetShaderResources(s_ctx, 0, 1, &src->srv);
    ID3D11DeviceContext_PSSetConstantBuffers(s_ctx, 3, 1, &s_scale_cb);
    ID3D11DeviceContext_IASetPrimitiveTopology(s_ctx, D3D11_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
    ID3D11DeviceContext_IASetInputLayout(s_ctx, 0);
    ID3D11DeviceContext_VSSetShader(s_ctx, s_blit_vs, 0, 0);
    ID3D11DeviceContext_GSSetShader(s_ctx, 0, 0, 0);
    ID3D11DeviceContext_PSSetShader(s_ctx, ps, 0, 0);
    ID3D11DeviceContext_Draw(s_ctx, 3, 0);
    ID3D11DeviceContext_PSSetShaderResources(s_ctx, 0, 1, &none);

    ID3D11DeviceContext_OMSetRenderTargets(s_ctx, 4, targets, depth);
    ID3D11DeviceContext_RSSetViewports(s_ctx, nvp, previous);
    ID3D11DeviceContext_OMSetBlendState(s_ctx, blend, factor, mask);
    s_sf.valid = 0;
    if (get_targets) {
        for (i = 0; i < 4; i++)
            if (targets[i]) ID3D11RenderTargetView_Release(targets[i]);
        if (depth) ID3D11DepthStencilView_Release(depth);
    }
    if (get_blend && blend) ID3D11BlendState_Release(blend);
}

static int s_box_fmt = -1;   /* xb_gpu_resolve_box's destination guest format, for fcap_resolve */

/* Blit between host textures, using the overlap when the guest target was rounded up to tiles. */
static void resolve_region(XbHostTex *src, XbHostTex *dst, int bias, u32 guest, XbResolveMode mode,
                           const D3D11_BOX *box, UINT x, UINT y, unsigned alias_half)
{
    int clamp = (mode & XB_RESOLVE_CLAMP) != 0, unorm8 = (mode & XB_RESOLVE_UNORM8) != 0;
    if (!src->depth && src->format == dst->format && !clamp && !unorm8 && (!bias || getenv("XB_RESOLVE_UNSCALED"))) {
        ID3D11DeviceContext_CopySubresourceRegion(s_ctx, (ID3D11Resource *)dst->tex, 0, x, y, 0, (ID3D11Resource *)src->tex, 0, box);
    } else if (src != dst) {
        const char *flip = src->depth ? getenv("XB_DEPTH_RESOLVE_FLIP") : 0;
        float k[8] = {
            xenos_exp_bias_factor(bias), xb_cogbox_7e3() ? XENOS_7E3_MAX : 0.0f,
            (float)(src->depth && (flip ? flip[0] == '1' : src->zconv)), (float)unorm8,
            (float)box->left - x, (float)box->top - y, alias_half * s_scale, (float)src->w,
        };
        D3D11_VIEWPORT viewport = {(FLOAT)x, (FLOAT)y, (FLOAT)(box->right - box->left), (FLOAT)(box->bottom - box->top), 0, 1};
        static int said_7e3;
        if (!dst->rtv || !src->srv) xb_stop("d3d_resolve", "a scaled resolve between host textures without the views it needs", (u32)bias);
        if (k[1] > 0 && !said_7e3++) port_log("d3d resolve (XB_COGBOX_7E3=1): the source clamped to the 7e3 range 0..%g before the exponent bias %d\n", k[1], bias);
        resolve_blit(src, dst, &viewport, k, src->depth ? s_zcopy_ps : clamp ? resolve_clamp_shader() : s_scale_ps);
    } else {
        static int said_self;
        if (!said_self++) port_log("d3d resolve of a target into itself with exponent bias %d: left unscaled\n", bias);
    }
    if (g_fcap_on) fcap_resolve(src, dst, bias, guest, mode, box, x, y);
}

static void resolve_overlap(XbHostTex *src, XbHostTex *dst, int bias, u32 guest, XbResolveMode mode, unsigned alias_half)
{
    D3D11_BOX box = {0, 0, 0, 0, 0, 1};
    static int said;
    gpu_init();
    if (!src || !dst || !src->tex || !dst->tex) xb_stop("d3d_resolve", "a resolve with a missing host surface", 0);
    box.right = src->w < dst->w ? src->w : dst->w;
    box.bottom = src->h < dst->h ? src->h : dst->h;
    if ((src->w != dst->w || src->h != dst->h) && !said++) port_log("d3d resolve %ux%u into %ux%u\n", src->w, src->h, dst->w, dst->h);
    resolve_region(src, dst, bias, guest, mode, &box, 0, 0, alias_half);
}

void xb_gpu_resolve(XbHostTex *src, XbHostTex *dst, int bias, u32 guest, XbResolveMode mode)
{
    resolve_overlap(src, dst, bias, guest, mode, 0);
}

/* A colour resolve of a source box to a destination point in host pixels (xb_gpu_replay_dv.c's boxed resolves); guest_fmt is the
 * destination's guest format, which the capture's picture of it (fcap_resolve_image) needs and the replay has no guest texture to read */
void xb_gpu_resolve_box(XbHostTex *src, XbHostTex *dst, int bias, XbResolveMode mode, const unsigned box[4], unsigned x, unsigned y, int guest_fmt)
{
    D3D11_BOX b = {box[0], box[1], 0, box[2], box[3], 1};
    gpu_init();
    if (!src || !dst || !src->tex || !dst->tex) xb_stop("d3d_resolve", "a resolve with a missing host surface", 0);
    if (b.right > src->w) b.right = src->w;
    if (b.bottom > src->h) b.bottom = src->h;
    if (x >= dst->w || y >= dst->h) return;
    if (b.right > b.left + dst->w - x) b.right = b.left + dst->w - x;
    if (b.bottom > b.top + dst->h - y) b.bottom = b.top + dst->h - y;
    s_box_fmt = guest_fmt;
    if (b.right > b.left && b.bottom > b.top) resolve_region(src, dst, bias, 0, mode, &b, x, y, 0);
    s_box_fmt = -1;
}

void xb_gpu_resolve_depth(XbHostTex *src, XbHostTex *dst, u32 guest, unsigned alias_half)
{
    resolve_overlap(src, dst, 0, guest, XB_RESOLVE_DEFAULT, alias_half);
}

static UINT resolve_coord(u32 address, UINT limit)
{
    int coord = (int)rd32(address);
    float scaled = coord * s_scale + 0.5f;
    return scaled <= 0 ? 0 : scaled >= limit ? limit : (UINT)scaled;
}

void xb_gpu_resolve_rect(XbHostTex *src, XbHostTex *dst, int bias, u32 guest, XbResolveMode mode, u32 rect, u32 point)
{
    gpu_init();
    if (!src || !dst || !src->tex || !dst->tex) xb_stop("d3d_resolve", "a resolve with a missing host surface", guest);
    UINT x = point ? resolve_coord(point, dst->w) : 0;
    UINT y = point ? resolve_coord(point + 4, dst->h) : 0;
    D3D11_BOX box = {0, 0, 0, src->w, src->h, 1};
    if (rect) {
        box.left = resolve_coord(rect, src->w);
        box.top = resolve_coord(rect + 4, src->h);
        box.right = resolve_coord(rect + 8, src->w);
        box.bottom = resolve_coord(rect + 12, src->h);
    }
    if (box.right > box.left + dst->w - x) box.right = box.left + dst->w - x;
    if (box.bottom > box.top + dst->h - y) box.bottom = box.top + dst->h - y;
    if (box.right > box.left && box.bottom > box.top) resolve_region(src, dst, bias, guest, mode, &box, x, y, 0);
}

#include "xb_gpu_resolve_cube.h"
