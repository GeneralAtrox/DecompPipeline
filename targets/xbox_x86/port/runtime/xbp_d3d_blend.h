/* Colour and alpha blend translation, private to xbp_d3d_gpu.c. */
enum { BLEND_COLOR = (0x34C - 0x300) / 4 };

static int constant_color(u32 v) { return v == 0x8001u || v == 0x8002u; }
static int constant_alpha(u32 v) { return v == 0x8003u || v == 0x8004u; }

static void blend_factor(float f[4])
{
    u32 color = g_xd.simple[BLEND_COLOR], src = g_xd.simple[0x11], dst = g_xd.simple[0x12];
    f[3] = (color >> 24) / 255.0f;
    if (!(constant_color(src) || constant_color(dst)) && (constant_alpha(src) || constant_alpha(dst))) {
        f[0] = f[1] = f[2] = f[3];
    } else {
        f[0] = (color >> 16 & 255u) / 255.0f;
        f[1] = (color >> 8 & 255u) / 255.0f;
        f[2] = (color & 255u) / 255.0f;
    }
}

static D3D11_BLEND blend_rgb(u32 factor, u32 other)
{
    /* Mixed constant colour and alpha need two independent RGB factors. */
    if (constant_alpha(factor) && constant_color(other))
        return factor == 0x8003u ? D3D11_BLEND_SRC1_ALPHA : D3D11_BLEND_INV_SRC1_ALPHA;
    return blend_of(factor);
}

/* D3D11 rejects colour factors in the alpha fields. NV2A uses the
 * corresponding alpha component of the same factor. */
static D3D11_BLEND blend_alpha(D3D11_BLEND factor)
{
    switch (factor) {
    case D3D11_BLEND_SRC_COLOR: return D3D11_BLEND_SRC_ALPHA;
    case D3D11_BLEND_INV_SRC_COLOR: return D3D11_BLEND_INV_SRC_ALPHA;
    case D3D11_BLEND_DEST_COLOR: return D3D11_BLEND_DEST_ALPHA;
    case D3D11_BLEND_INV_DEST_COLOR: return D3D11_BLEND_INV_DEST_ALPHA;
    case D3D11_BLEND_SRC_ALPHA_SAT: return D3D11_BLEND_ONE;
    default: return factor;
    }
}

static ID3D11BlendState *blend_state(void)
{
    u32 on = g_xd.simple[1] & 1u, src = g_xd.simple[0x11], dst = g_xd.simple[0x12], op = g_xd.simple[0x14], mask = g_xd.simple[0x16];
    D3D11_BLEND src_rgb = blend_rgb(src, dst), dst_rgb = blend_rgb(dst, src);
    u32 write = ((mask >> 16) & 1u) | ((mask >> 8) & 1u) << 1 | (mask & 1u) << 2 | ((mask >> 24) & 1u) << 3;
    u32 key = on | (u32)src_rgb << 1 | (u32)dst_rgb << 6 | (op & 0xFu) << 11 | write << 15;
    int i = slot(s_bkey, (void **)s_bs, key);
    D3D11_BLEND_DESC d;
    if (i >= 0) return s_bs[i];
    i = -i - 1;
    if (s_bs[i]) ID3D11BlendState_Release(s_bs[i]), s_bs[i] = NULL;
    memset(&d, 0, sizeof d);
    d.RenderTarget[0].BlendEnable = on != 0;
    d.RenderTarget[0].SrcBlend = src_rgb;
    d.RenderTarget[0].SrcBlendAlpha = blend_alpha(src_rgb);
    d.RenderTarget[0].DestBlend = dst_rgb;
    d.RenderTarget[0].DestBlendAlpha = blend_alpha(dst_rgb);
    d.RenderTarget[0].BlendOp = d.RenderTarget[0].BlendOpAlpha = op == 0x800Au ? D3D11_BLEND_OP_SUBTRACT : op == 0x800Bu ?
        D3D11_BLEND_OP_REV_SUBTRACT : op == 0x8007u ? D3D11_BLEND_OP_MIN : op == 0x8008u ? D3D11_BLEND_OP_MAX : D3D11_BLEND_OP_ADD;
    d.RenderTarget[0].RenderTargetWriteMask = (UINT8)write;
    ID3D11Device_CreateBlendState(g_gfx.dev, &d, &s_bs[i]);
    return s_bs[i];
}

