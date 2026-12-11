/* The pixel engine's output-merger state from BP: the blend mode (BP 0x41; destination alpha only when PE's format has it,
 * BP 0x43; BP 0x42's constant destination alpha), the depth mode (BP 0x40), and logic ops: the EFB's UINT view for native
 * output-merger logic operations where the device has them, else blend-factor approximations (k_logic).
 * Nearest existing: gc_gx_d3d.c binds these for each draw. */
#include "gc_gx_fcap.h"
#include <d3d11_1.h>

static ID3D11Device1 *s_logic_device;
static ID3D11BlendState *s_blend[1u << 18];
static ID3D11DepthStencilState *s_depth[32];
ID3D11RenderTargetView *gx_logic_rtv;
ID3D11PixelShader *gx_logic_ps, *gx_logic_ps_early;

static ID3D11PixelShader *logic_shader(ID3D11Device *dev, const char *entry)
{
    ID3D11PixelShader *ps = NULL;
    ID3D10Blob *code = gx_compile_tev(entry, "ps_5_0");
    if (!code) return NULL;
    if (FAILED(ID3D11Device_CreatePixelShader(dev, ID3D10Blob_GetBufferPointer(code), ID3D10Blob_GetBufferSize(code), NULL, &ps))) ps = NULL;
    ID3D10Blob_Release(code);
    return ps;
}

void gx_logic_init(void)
{
    D3D11_FEATURE_DATA_FORMAT_SUPPORT2 support = {DXGI_FORMAT_R8G8B8A8_UINT, 0};
    D3D11_RENDER_TARGET_VIEW_DESC r = {DXGI_FORMAT_R8G8B8A8_UINT, D3D11_RTV_DIMENSION_TEXTURE2D, {{0}}};
    ID3D11Device *dev = g_gfx.dev;
    if (FAILED(ID3D11Device_CheckFeatureSupport(dev, D3D11_FEATURE_FORMAT_SUPPORT2, &support, sizeof support)) ||
        !(support.OutFormatSupport2 & D3D11_FORMAT_SUPPORT2_OUTPUT_MERGER_LOGIC_OP) ||
        FAILED(ID3D11Device_QueryInterface(dev, &IID_ID3D11Device1, (void **)&s_logic_device))) return;
    if ((gx_logic_ps = logic_shader(dev, "ps_logic")) == NULL) return;
    gx_logic_ps_early = logic_shader(dev, "ps_logic_early");
    ID3D11Device_CreateRenderTargetView(dev, (ID3D11Resource *)g_gxd.efb, &r, &gx_logic_rtv);
}

ID3D11BlendState *gx_bitwise_blend(u32 op, UINT8 mask)
{
    static const D3D11_LOGIC_OP ops[] = {D3D11_LOGIC_OP_CLEAR, D3D11_LOGIC_OP_AND, D3D11_LOGIC_OP_AND_REVERSE,
        D3D11_LOGIC_OP_COPY, D3D11_LOGIC_OP_AND_INVERTED, D3D11_LOGIC_OP_NOOP, D3D11_LOGIC_OP_XOR, D3D11_LOGIC_OP_OR,
        D3D11_LOGIC_OP_NOR, D3D11_LOGIC_OP_EQUIV, D3D11_LOGIC_OP_INVERT, D3D11_LOGIC_OP_OR_REVERSE,
        D3D11_LOGIC_OP_COPY_INVERTED, D3D11_LOGIC_OP_OR_INVERTED, D3D11_LOGIC_OP_NAND, D3D11_LOGIC_OP_SET};
    D3D11_BLEND_DESC1 d = {0};
    ID3D11BlendState1 *state = NULL;
    d.RenderTarget[0].LogicOpEnable = TRUE;
    d.RenderTarget[0].LogicOp = ops[op];
    d.RenderTarget[0].RenderTargetWriteMask = mask;
    ID3D11Device1_CreateBlendState1(s_logic_device, &d, &state);
    return (ID3D11BlendState *)state;
}

/* On devices without native logic ops, approximate BP 0x41 using color blend factors. */
static const struct { u8 src, dst, mode; } k_logic[16] = {
    {D3D11_BLEND_ZERO, D3D11_BLEND_ZERO, 0},                     /* clear */
    {D3D11_BLEND_DEST_COLOR, D3D11_BLEND_ZERO, 0},               /* and: s d */
    {D3D11_BLEND_INV_DEST_COLOR, D3D11_BLEND_ZERO, 0},           /* and-reverse: s ~d */
    {D3D11_BLEND_ONE, D3D11_BLEND_ZERO, 0},                      /* copy */
    {D3D11_BLEND_ZERO, D3D11_BLEND_INV_SRC_COLOR, 0},            /* and-inverted: ~s d */
    {D3D11_BLEND_ZERO, D3D11_BLEND_ONE, 0},                      /* noop */
    {D3D11_BLEND_INV_DEST_COLOR, D3D11_BLEND_INV_SRC_COLOR, 0},  /* xor */
    {D3D11_BLEND_INV_DEST_COLOR, D3D11_BLEND_ONE, 0},            /* or: s ~d + d */
    {D3D11_BLEND_INV_DEST_COLOR, D3D11_BLEND_ZERO, 1},           /* nor: ~s ~d */
    {D3D11_BLEND_INV_DEST_COLOR, D3D11_BLEND_INV_SRC_COLOR, 1},  /* equiv: ~s xor d */
    {D3D11_BLEND_INV_DEST_COLOR, D3D11_BLEND_ZERO, 2},           /* invert: ~d */
    {D3D11_BLEND_ONE, D3D11_BLEND_ZERO, 0},                      /* or-reverse: s | ~d */
    {D3D11_BLEND_ONE, D3D11_BLEND_ZERO, 1},                      /* copy-inverted */
    {D3D11_BLEND_INV_DEST_COLOR, D3D11_BLEND_ONE, 1},            /* or-inverted: ~s | d */
    {D3D11_BLEND_ONE, D3D11_BLEND_ZERO, 1},                      /* nand: ~(s d) */
    {D3D11_BLEND_ONE, D3D11_BLEND_ZERO, 2}};                     /* set */

int gx_logic_on(u32 bm)
{
#ifdef GC_REPLAY_TESTS
    if (gx_replay_plant == 1) return 0;
#endif
    return (bm & 3u) == 2u;
}

u32 gx_logic_mode(void)
{
    u32 bm = g_gx.bp[0x41];
    return !gx_logic_rtv && gx_logic_on(bm) ? k_logic[bm >> 12 & 15u].mode : 0u;
}

/* BP 0x41's blend mode as a blend state; factor: the blend factor it uses. Without alpha in the EFB (BP 0x43's format not
 * RGBA6_Z24) destination alpha reads as 1. BP 0x42 bit 8 with alpha written: the EFB keeps bits 0..7's constant alpha (at
 * the format's 6 bits) after the alpha test, while colour still blends with the TEV's own alpha (the shader's second
 * output, dual-source blended: a blend factor on the alpha channel would scale the constant by the TEV's alpha). */
u32 gx_dst_alpha(void)
{
    u32 bm = g_gx.bp[0x41], k = g_gx.bp[0x42] >> 2 & 63u;
    if ((g_gx.bp[0x43] & 7u) != 1u || !(bm >> 4 & 1u) || !(g_gx.bp[0x42] >> 8 & 1u) || gx_logic_on(bm)) return 0;
    return 0x100u | k << 2 | k >> 4;
}

static D3D11_BLEND src1(D3D11_BLEND b)
{
    return b == D3D11_BLEND_SRC_ALPHA ? D3D11_BLEND_SRC1_ALPHA : b == D3D11_BLEND_INV_SRC_ALPHA ? D3D11_BLEND_INV_SRC1_ALPHA : b;
}

ID3D11BlendState *gx_blend_state(float factor[4])
{
    static const D3D11_BLEND src_k[8] = {D3D11_BLEND_ZERO, D3D11_BLEND_ONE, D3D11_BLEND_DEST_COLOR, D3D11_BLEND_INV_DEST_COLOR,
                                         D3D11_BLEND_SRC_ALPHA, D3D11_BLEND_INV_SRC_ALPHA, D3D11_BLEND_DEST_ALPHA, D3D11_BLEND_INV_DEST_ALPHA};
    static const D3D11_BLEND dst_k[8] = {D3D11_BLEND_ZERO, D3D11_BLEND_ONE, D3D11_BLEND_SRC_COLOR, D3D11_BLEND_INV_SRC_COLOR,
                                         D3D11_BLEND_SRC_ALPHA, D3D11_BLEND_INV_SRC_ALPHA, D3D11_BLEND_DEST_ALPHA, D3D11_BLEND_INV_DEST_ALPHA};
    u32 bm = g_gx.bp[0x41] & 0xFFFFu, alpha = (g_gx.bp[0x43] & 7u) == 1u, k = g_gx.bp[0x42] >> 2 & 63u;
    u32 dst = gx_dst_alpha() != 0u, key = bm | alpha << 16 | dst << 17;
    factor[0] = factor[1] = factor[2] = 0.0f, factor[3] = (f32)(k << 2 | k >> 4) / 255.0f;
    if (!s_blend[key]) {
        D3D11_BLEND_DESC d;
        D3D11_RENDER_TARGET_BLEND_DESC *t = &d.RenderTarget[0];
        u32 sf = bm >> 8 & 7u, df = bm >> 5 & 7u;
        memset(&d, 0, sizeof d);
        int color = bm >> 3 & 1u;
        t->BlendEnable = bm & 1u; /* the subtract bit (11) counts only with blending on */
        t->SrcBlend = src_k[sf], t->DestBlend = dst_k[df], t->BlendOp = D3D11_BLEND_OP_ADD;
#ifdef GC_REPLAY_TESTS
        if (!alpha && gx_replay_plant != 7) { /* plant 7: destination alpha read from a format without it */
#else
        if (!alpha) { /* no alpha in the EFB: it reads as 1 (Skies' logo fades draw with 1 - dst alpha, dst alpha) */
#endif
            if (sf >= 6) t->SrcBlend = sf == 6 ? D3D11_BLEND_ONE : D3D11_BLEND_ZERO;
            if (df >= 6) t->DestBlend = df == 6 ? D3D11_BLEND_ONE : D3D11_BLEND_ZERO;
        }
        if (bm & 1u && bm >> 11 & 1u) t->SrcBlend = t->DestBlend = D3D11_BLEND_ONE, t->BlendOp = D3D11_BLEND_OP_REV_SUBTRACT;
        if (gx_logic_on(bm)) t->BlendEnable = TRUE, t->SrcBlend = k_logic[bm >> 12 & 15u].src, t->DestBlend = k_logic[bm >> 12 & 15u].dst;
        t->SrcBlendAlpha = t->SrcBlend == D3D11_BLEND_DEST_COLOR ? D3D11_BLEND_DEST_ALPHA : t->SrcBlend == D3D11_BLEND_INV_DEST_COLOR ? D3D11_BLEND_INV_DEST_ALPHA : t->SrcBlend;
        t->DestBlendAlpha = t->DestBlend == D3D11_BLEND_SRC_COLOR ? D3D11_BLEND_SRC_ALPHA : t->DestBlend == D3D11_BLEND_INV_SRC_COLOR ? D3D11_BLEND_INV_SRC_ALPHA : t->DestBlend;
        t->BlendOpAlpha = t->BlendOp;
        if (dst) { /* the shader writes the constant as alpha; colour blends with the TEV's alpha, its second output */
            if (!t->BlendEnable) t->SrcBlend = D3D11_BLEND_ONE, t->DestBlend = D3D11_BLEND_ZERO, t->BlendOp = D3D11_BLEND_OP_ADD;
            t->SrcBlend = src1(t->SrcBlend), t->DestBlend = src1(t->DestBlend);
            t->BlendEnable = TRUE, t->SrcBlendAlpha = D3D11_BLEND_ONE, t->DestBlendAlpha = D3D11_BLEND_ZERO;
            t->BlendOpAlpha = D3D11_BLEND_OP_ADD;
        }
        t->RenderTargetWriteMask = (UINT8)((color ? D3D11_COLOR_WRITE_ENABLE_RED | D3D11_COLOR_WRITE_ENABLE_GREEN | D3D11_COLOR_WRITE_ENABLE_BLUE : 0) |
                                           (alpha && (bm >> 4 & 1u) ? D3D11_COLOR_WRITE_ENABLE_ALPHA : 0));
        if (gx_logic_rtv && gx_logic_on(bm)) s_blend[key] = gx_bitwise_blend(bm >> 12 & 15u, t->RenderTargetWriteMask);
        else ID3D11Device_CreateBlendState(g_gfx.dev, &d, &s_blend[key]);
    }
    return s_blend[key];
}

/* BP 0x40: test on (bit 0), function (1..3: never .. always, Direct3D's order), update (4) */
ID3D11DepthStencilState *gx_depth_state(void)
{
    u32 z = g_gx.bp[0x40] & 31u;
    if (!s_depth[z]) {
        D3D11_DEPTH_STENCIL_DESC d;
        memset(&d, 0, sizeof d);
        d.DepthEnable = z & 1u;
        d.DepthWriteMask = z >> 4 & 1u ? D3D11_DEPTH_WRITE_MASK_ALL : D3D11_DEPTH_WRITE_MASK_ZERO;
        d.DepthFunc = (D3D11_COMPARISON_FUNC)((z >> 1 & 7u) + 1u);
        ID3D11Device_CreateDepthStencilState(g_gfx.dev, &d, &s_depth[z]);
    }
    return s_depth[z];
}

