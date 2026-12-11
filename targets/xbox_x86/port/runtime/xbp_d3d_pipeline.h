/* Compile the programmable shader only on demand. Fixed-function and the
 * two-stage sprite program use the small shader in the usual path. */
#define XBP_DRAW_SHADER k_main
#include "xbp_d3d_shader.h"
#undef XBP_DRAW_SHADER
#define XBP_DRAW_SHADER k_program
#define XBP_DRAW_PROGRAM
#include "xbp_d3d_shader.h"
#undef XBP_DRAW_PROGRAM
#undef XBP_DRAW_SHADER

static const char k_blit[] =
    "Texture2D t0 : register(t0); SamplerState s0 : register(s0);\n"
    "struct P { float4 p : SV_Position; float2 uv : TEXCOORD0; };\n"
    "P vs_main(uint id : SV_VertexID) { P o; o.uv = float2((id << 1) & 2, id & 2); o.p = float4(o.uv * float2(2, -2) + float2(-1, 1), 0, 1); return o; }\n"
    "float4 ps_main(P i) : SV_Target { return float4(t0.Sample(s0, i.uv).rgb, 1); }\n";

static ID3D11PixelShader *draw_shader(const u32 *program)
{
    static ID3D11PixelShader *compiled;
    static int tried;
    if (!program || xbp_ps_premultiplied(g_xd.pshader)) return s_ps;
    if (!tried) {
        ID3D11VertexShader *vs = NULL;
        tried = 1;
        (void)gfx_shaders(k_program, "xbp_program", &vs, &compiled);
        if (vs) ID3D11VertexShader_Release(vs);
    }
    return compiled;
}
