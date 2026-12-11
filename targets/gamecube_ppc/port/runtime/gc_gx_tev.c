/* TEV as one generic pixel shader: the stages' BP words go in a constant buffer as the game wrote them (colour and alpha
 * combiners 0xc0 + 2n / 0xc1 + 2n, orders 0x28.., konstant selects and swap tables 0xf6.., the colour registers and
 * konstant colours 0xe0..0xe7, GEN_MODE's stage count, alpha compare 0xf3) and the shader decodes them per pixel: inputs,
 * the lerp, bias, scale, subtract, compare modes, clamps, swap tables, then the alpha test, then a logic op's inverse or ones. Fog uses BP 0xee..0xf2. The combiner operates in integer byte units.
 * A coordinate is scaled by its setup-unit size (BP 0x30 + 2n / 0x31 + 2n, low 16 bits + 1) over the sampled map's size
 * (IMAGE0), as GX scales texel coordinates; an EFB copy is read at its EFB's precision (no alpha: 255), its intensity
 * formats with the hardware's integer luma.
 *
 * Nearest existing: targets/xbox360_ppc/port/runtime/xb_gpu.c compiles its blit shaders the same way (D3DCompile); the
 * Xbox 360's draw shaders are the game's own, so there is no generic one there. */
#include "gc_gx.h"
#ifdef GC_REPLAY_TESTS
extern int gx_replay_plant;
#endif

const char gx_tev_hlsl[] =
    "cbuffer Tev : register(b0) { uint4 w[27]; };\n"
    "struct Varyings { float4 c0 : COLOR0; float4 c1 : COLOR1;\n"
    "                float3 t0 : TEXCOORD0; float3 t1 : TEXCOORD1; float3 t2 : TEXCOORD2; float3 t3 : TEXCOORD3;\n"
    "                float3 t4 : TEXCOORD4; float3 t5 : TEXCOORD5; float3 t6 : TEXCOORD6; float3 t7 : TEXCOORD7; };\n"
    "struct Vertex { float4 pos : POSITION; Varyings v; };\n"
    "struct VO { float4 pos : SV_Position; Varyings v; };\n"
    "VO vs_main(Vertex v) { VO o; o.pos = v.pos; o.v = v.v; return o; }\n"
    "float2 project(float3 stq) { return stq.z == 0 ? stq.xy : stq.xy / stq.z; }\n"
    "Texture2D t0 : register(t0); Texture2D t1 : register(t1); Texture2D t2 : register(t2); Texture2D t3 : register(t3);\n"
    "Texture2D t4 : register(t4); Texture2D t5 : register(t5); Texture2D t6 : register(t6); Texture2D t7 : register(t7);\n"
    "SamplerState s0 : register(s0); SamplerState s1 : register(s1); SamplerState s2 : register(s2);\n"
    "SamplerState s3 : register(s3); SamplerState s4 : register(s4); SamplerState s5 : register(s5);\n"
    "SamplerState s6 : register(s6); SamplerState s7 : register(s7);\n"
    "uint W(uint i) { uint4 v = w[i >> 2]; uint c = i & 3; return c == 0 ? v.x : c == 1 ? v.y : c == 2 ? v.z : v.w; }\n"
    "float4 samp(uint m, float2 uv, float2 dx, float2 dy) {\n"
    "  switch (m) {\n"
    "  case 0: return t0.SampleGrad(s0, uv, dx, dy); case 1: return t1.SampleGrad(s1, uv, dx, dy);\n"
    "  case 2: return t2.SampleGrad(s2, uv, dx, dy); case 3: return t3.SampleGrad(s3, uv, dx, dy);\n"
    "  case 4: return t4.SampleGrad(s4, uv, dx, dy); case 5: return t5.SampleGrad(s5, uv, dx, dy);\n"
    "  case 6: return t6.SampleGrad(s6, uv, dx, dy); default: return t7.SampleGrad(s7, uv, dx, dy); } }\n"
    "float pick(float4 v, uint k) { return k == 0 ? v.r : k == 1 ? v.g : k == 2 ? v.b : v.a; }\n"
    "float4 view(float4 v, uint m) { uint k = (W(82) >> (4 * m)) & 15, p = (W(89) >> (2 * m)) & 3;\n" /* gc_gx_texcache.c */
    "  if (k == 0 && p == 0) return v;\n"
    "  uint4 c = (uint4)round(saturate(v) * 255);\n"
    "  if (p == 2) c = ((c >> 2) << 2) | (c >> 6);\n"
    "  else if (p == 3) { c.rb = ((c.rb >> 3) << 3) | (c.rb >> 5); c.g = ((c.g >> 2) << 2) | (c.g >> 6); }\n"
    "  if (p == 1 || p == 3) c.a = 255;\n"
    "  v = c / 255.0; float y = ((66 * c.r + 129 * c.g + 25 * c.b + 4224) >> 8) / 255.0;\n"
    "  switch (k) { case 1: return v.rrrr; case 2: return v.gggg; case 3: return v.bbbb; case 4: return v.aaaa;\n"
    "  case 5: return float4(v.rrr, v.a); case 6: return float4(y, y, y, y); case 7: return float4(y, y, y, v.a);\n"
    "  case 8: return float4(v.ggg, v.r); case 9: return float4(v.bbb, v.g); default: return v; } }\n"
    "float2 su(uint m, uint co) { uint s = W(92 + co), im = W(100 + m);\n"
    "  return s == 0 ? float2(1, 1) : float2((s & 0xFFFF) + 1, (s >> 16) + 1) / float2((im & 1023) + 1, ((im >> 10) & 1023) + 1); }\n"
    "float4 swp(float4 v, uint t) { uint a = W(40 + 2 * t), b = W(41 + 2 * t);\n"
    "  return float4(pick(v, a & 3), pick(v, (a >> 2) & 3), pick(v, b & 3), pick(v, (b >> 2) & 3)); }\n"
    "int4 reg(uint base, uint k) { return int4(asint(W(base + 4 * k)), asint(W(base + 4 * k + 1)),\n"
    "  asint(W(base + 4 * k + 2)), asint(W(base + 4 * k + 3))); }\n"
    "int konstc(uint s, uint ch) {\n"
    "  if (s < 8) return (s < 4 ? 255 : 256) - int(s) * 32;\n"
    "  if (s < 12) return 0;\n"
    "  if (s < 16) return ch == 3 ? 0 : reg(64, s - 12)[ch];\n"
    "  return reg(64, (s - 16) & 3)[(s - 16) >> 2]; }\n"
    "int3 cin(uint i, int4 r[4], int4 tx, int4 rs, int4 kk) {\n"
    "  if (i < 8) { uint k = i >> 1; int4 v = k == 0 ? r[0] : k == 1 ? r[1] : k == 2 ? r[2] : r[3]; return (i & 1) ? v.aaa : v.rgb; }\n"
    "  switch (i) { case 8: return tx.rgb; case 9: return tx.aaa; case 10: return rs.rgb; case 11: return rs.aaa;\n"
    "  case 12: return 255; case 13: return 128; case 14: return kk.rgb; default: return 0; } }\n"
    "int ain(uint i, int4 r[4], int4 tx, int4 rs, int4 kk) {\n"
    "  switch (i) { case 0: return r[0].a; case 1: return r[1].a; case 2: return r[2].a; case 3: return r[3].a;\n"
    "  case 4: return tx.a; case 5: return rs.a; case 6: return kk.a; default: return 0; } }\n"
    "int3 compare_term(uint scale, bool eq, int3 a, int3 b, int3 c) {\n"
    "  a &= 255; b &= 255;\n"
    "  if (scale != 3) {\n"
    "    int3 weights = int3(1, scale >= 1 ? 256 : 0, scale >= 2 ? 65536 : 0);\n"
    "    a = a.x * weights.x + a.y * weights.y + a.z * weights.z;\n"
    "    b = b.x * weights.x + b.y * weights.y + b.z * weights.z;\n"
    "  }\n"
    "  return c * int3(eq ? a == b : a > b); }\n"
    "int3 comb(uint w, int3 a, int3 b, int3 c, int3 d, int3 compare_a, int3 compare_b) {\n"
    "  uint bias = (w >> 16) & 3, sc = (w >> 20) & 3;\n"
    "  bool sub = ((w >> 18) & 1) != 0;\n"
    "  int3 r;\n"
    "  c &= 255;\n"
    "  if (bias == 3) {\n"
    "    r = d + compare_term(sc, sub, compare_a, compare_b, c);\n"
    "  } else {\n"
    "    a &= 255; b &= 255;\n"
    "    int3 term = (a << 8) + (b - a) * (c + (c >> 7));\n"
    "    d += bias == 1 ? 128 : bias == 2 ? -128 : 0;\n"
    "    if (sc == 3) r = ((d << 8) + (sub ? -term : term)) >> 9;\n"
    "    else {\n"
    "      term = ((term << sc) + (sub ? 127 : 128)) >> 8;\n"
    "      r = (d << sc) + (sub ? -term : term);\n"
    "    }\n"
    "  }\n"
    "  return ((w >> 19) & 1) ? clamp(r, 0, 255) : clamp(r, -1024, 1023); }\n"
    "bool atest(uint f, uint a, uint r) {\n"
    "  switch (f) { case 0: return false; case 1: return a < r; case 2: return a == r; case 3: return a <= r;\n"
    "  case 4: return a > r; case 5: return a != r; case 6: return a >= r; default: return true; } }\n"
    "int3 fog_color(int3 rgb, float depth) {\n"
    "  uint cf = W(87), mode = cf >> 21;\n"
    "  if (mode == 0) return rgb;\n"
    "  float a = asfloat((W(84) & 0xFFFFF) << 12), c = asfloat((cf & 0xFFFFF) << 12);\n"
    "  uint z24 = (uint)round(saturate(depth) * 16777215.0);\n"
    "  float z = (cf & 0x100000) ? a * depth :\n"
    "    a * 16777215.0 / float(int(W(85)) - int(z24 >> (W(86) & 31)));\n"
    "  float f = saturate(z - c);\n"
    "  if (mode >= 6) f = 1 - f;\n"
    "  if (mode == 5 || mode == 7) f *= f;\n"
    "  if (mode >= 4) f = exp2(-8 * f);\n"
    "  if (mode == 4 || mode == 5) f = 1 - f;\n"
    "  int k = (int)(256 * f);\n"
    "  uint col = W(88);\n"
    "  int3 fog = int3((col >> 16) & 255, (col >> 8) & 255, col & 255);\n"
    "  return (rgb * (256 - k) + fog * k) >> 8; }\n"
    "float4 shade(VO i) {\n"
    "  float2 uv[8] = { project(i.v.t0), project(i.v.t1), project(i.v.t2), project(i.v.t3),\n"
    "                   project(i.v.t4), project(i.v.t5), project(i.v.t6), project(i.v.t7) };\n"
    "  float2 dx[8], dy[8]; int4 r[4]; uint n = W(80), cd = 0, ad = 0, s;\n"
    "  [unroll] for (s = 0; s < 8; s++) { dx[s] = ddx(uv[s]); dy[s] = ddy(uv[s]); }\n"
    "  [unroll] for (s = 0; s < 4; s++) r[s] = reg(48, s);\n"
    "  [loop] for (s = 0; s < n; s++) {\n"
    "    uint tr = (W(32 + (s >> 1)) >> ((s & 1) * 12)) & 0xFFF, cw = W(s), aw = W(16 + s);\n"
    "    uint ks = W(40 + (s >> 1)) >> ((s & 1) * 10), kc = (ks >> 4) & 31, ka = (ks >> 9) & 31, co = (tr >> 3) & 7, ch = (tr >> 7) & 7;\n"
    "    float2 sk = su(tr & 7, co);\n"
    "    float4 tex = ((tr >> 6) & 1) ? swp(view(samp(tr & 7, uv[co] * sk, dx[co] * sk, dy[co] * sk), tr & 7), (aw >> 2) & 3) : 1;\n"
    "    float4 ras = swp(ch == 0 ? i.v.c0 : ch == 1 ? i.v.c1 : float4(0, 0, 0, 0), aw & 3);\n"
    "    int4 tx = (int4)round(saturate(tex) * 255), rs = (int4)round(saturate(ras) * 255);\n"
    "    int4 kk = int4(konstc(kc, 0), konstc(kc, 1), konstc(kc, 2), konstc(ka, 3));\n"
    "    int3 ca = cin((cw >> 12) & 15, r, tx, rs, kk), cb = cin((cw >> 8) & 15, r, tx, rs, kk);\n"
    "    int3 c = comb(cw, ca, cb, cin((cw >> 4) & 15, r, tx, rs, kk), cin(cw & 15, r, tx, rs, kk), ca, cb);\n"
    "    int aa = ain((aw >> 13) & 7, r, tx, rs, kk), ab = ain((aw >> 10) & 7, r, tx, rs, kk);\n"
    "    int a = comb(aw, aa, ab, ain((aw >> 7) & 7, r, tx, rs, kk), ain((aw >> 4) & 7, r, tx, rs, kk),\n"
    "                 ((aw >> 20) & 3) == 3 ? aa.xxx : ca, ((aw >> 20) & 3) == 3 ? ab.xxx : cb).x;\n"
    "    cd = (cw >> 22) & 3; ad = (aw >> 22) & 3;\n"
    "    [unroll] for (uint k = 0; k < 4; k++) { if (k == cd) r[k].rgb = c; if (k == ad) r[k].a = a; } }\n"
    "  int4 result = int4(r[cd].rgb, r[ad].a) & 255;\n"
    "  uint ac = W(81), ia = result.a;\n"
    "  bool p0 = atest((ac >> 16) & 7, ia, ac & 255), p1 = atest((ac >> 19) & 7, ia, (ac >> 8) & 255), ok;\n"
    "  uint lg = (ac >> 22) & 3; ok = lg == 0 ? (p0 && p1) : lg == 1 ? (p0 || p1) : lg == 2 ? (p0 != p1) : (p0 == p1);\n"
    "  if (!ok) discard;\n"
    "  float4 o = float4(fog_color(result.rgb, i.pos.z), result.a) / 255.0;\n"
    "  uint lm = W(83); if (lm == 1) o = 1 - o; else if (lm == 2) o = 1;\n" /* a logic op's source (gc_gx_d3d.c) */
    "  return o; }\n"
    /* target 1: the TEV's alpha, dual-source blended when BP 0x42 writes a constant alpha (W(90), gx_dst_alpha) */
    /* (written out in each entry: fxc fails with an internal unbound-variable error when a helper takes shade()'s value) */
    "void ps_main(VO i, out float4 c0 : SV_Target0, out float4 c1 : SV_Target1) {\n"
    "  float4 v = shade(i); c1 = v.wwww; c0 = v; if (W(90) != 0) c0.w = (W(90) & 255) / 255.0; }\n"
    "[earlydepthstencil] void ps_early(VO i, out float4 c0 : SV_Target0, out float4 c1 : SV_Target1) {\n"
    "  float4 v = shade(i); c1 = v.wwww; c0 = v; if (W(90) != 0) c0.w = (W(90) & 255) / 255.0; }\n"
    "uint4 ps_logic(VO i) : SV_Target { return (uint4)round(255.0 * shade(i)); }\n"
    "[earlydepthstencil] uint4 ps_logic_early(VO i) : SV_Target { return (uint4)round(255.0 * shade(i)); }\n";

/* An 11-bit signed field */
static u32 s11(u32 v) { return (u32)((s32)(v << 21) >> 21); }

/* Colour register pair k (BP 0xe0 + 2k: red 0..10, alpha 12..22; 0xe1 + 2k: blue 0..10, green 12..22) as R, G, B, A */
static void pair(u32 *o, const u32 *regs, u32 k)
{
    u32 ra = regs[2 * k], bg = regs[2 * k + 1];
    o[0] = s11(ra), o[1] = s11(bg >> 12), o[2] = s11(bg), o[3] = s11(ra >> 12);
}

void gx_tev_constants(u32 *cb)
{
    for (u32 s = 0; s < 16; s++) cb[s] = g_gx.bp[0xC0u + 2u * s], cb[16 + s] = g_gx.bp[0xC1u + 2u * s];
    for (u32 i = 0; i < 8; i++) cb[32 + i] = g_gx.bp[0x28u + i], cb[40 + i] = g_gx.bp[0xF6u + i];
    for (u32 k = 0; k < 4; k++) pair(cb + 48 + 4 * k, g_gx.tev_reg, k), pair(cb + 64 + 4 * k, g_gx.tev_kon, k);
    cb[80] = (g_gx.bp[0x00] >> 10 & 15u) + 1u;
    cb[81] = g_gx.bp[0xF3];
    cb[82] = gx_tex_views, cb[83] = gx_logic_mode();
    for (u32 i = 0; i < 5; i++) cb[84 + i] = g_gx.bp[0xEEu + i];
    cb[89] = gx_tex_prec, cb[90] = gx_dst_alpha(), cb[91] = 0;
    for (u32 c = 0; c < 8; c++) cb[92 + c] = (g_gx.bp[0x30u + 2u * c] & 0xFFFFu) | (g_gx.bp[0x31u + 2u * c] & 0xFFFFu) << 16;
#ifdef GC_REPLAY_TESTS
    if (gx_replay_plant == 8)
        for (u32 c = 1; c < 8; c++) cb[92 + c] = cb[92]; /* plant: every coordinate scaled by coordinate 0's size */
#endif
    for (u32 m = 0; m < 8; m++) cb[100 + m] = g_gx.bp[m < 4u ? 0x88u + m : 0xA4u + m];
}
