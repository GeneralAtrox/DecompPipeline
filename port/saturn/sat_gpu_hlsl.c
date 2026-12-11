/* The shaders of the GPU VDP1 and compose (sat_v1g.c, sat_v2g.c), compiled at start-up with the compiler Windows carries
 * (d3dcompiler_47.dll), as base/present_cpu.c does.
 *
 *  ps_v1: one VDP1 command per instance over its box. The chip draws a quad as lines between two edge walkers; for this
 *  pixel the shader finds the lines that may touch it (binary searches of the side test at the corners of the 5x5 box
 *  round the pixel, and the lines under 6 dots long at either end; every line for a twisted, flat, thin, tiny or sliver
 *  quad) and, per line, the one step whose pixel (or
 *  "no holes" extra pixel) it is, with the CPU's integer walks (sat_walk.h, sat_vdp1.c span and poly_line). A replace
 *  mode takes the last line that writes the pixel; shadow and half-transparent blend every one in order, over the
 *  framebuffer word read from a copy of the box. Texel, end code, transparency, Gouraud, mesh and the clips are
 *  sat_vdp1.c's. Lines and polylines are tested at the Saturn dot (enlarged). The target holds the chip's 16-bit word.
 *  ps_comp: the picture at the target's size: the CPU's compose of the planes without the sprite (sat_v2g.c's stack)
 *  with the VDP1 word at this pixel decoded and placed as sat_vdp2.c's spr_dot, top and blend do; the word from the GPU's
 *  VDP1 target, or (--vdp1 soft, a list the CPU drew) from the CPU's framebuffer at 1x.
 *  ps_v2: the planes at the Saturn's resolution (sat_v2p.c), into the stack ps_comp reads, as sat_vdp2.c's rows() does.
 *
 * Nearest existing: base/present_cpu.c's k_hlsl (a nearest-neighbour blit, compiled the same way); nothing draws VDP1. */
#include <windows.h>
#include <string.h>
#include "sat_gpu.h"
#pragma warning(push)
#pragma warning(disable : 4201)
#include <d3dcompiler.h>
#pragma warning(pop)

static const char sat_gpu_hlsl[] =
    "struct Cmd { int4 cx, cy; int kind; uint pmod, colr, tex; int tw, th; uint flags; int steps, sc, l0; uint g01, g23;\n"
    "  int4 box; int sysx, sysy, ux0, uy0, ux1, uy1, nearl, ends; };\n"
    "ByteAddressBuffer vram : register(t0); StructuredBuffer<Cmd> cmds : register(t1); Texture2D<uint> dstt : register(t2);\n"
    "cbuffer K : register(b0) { int4 kmap; int4 kmisc; float4 krt; int4 kfill; };\n"
    "struct VO { float4 pos : SV_Position; nointerpolation uint id : ID; };\n"
    "static const uint tri[6] = { 0, 1, 2, 2, 1, 3 };\n"
    "float4 boxpos(int4 b, uint v) { uint q = tri[v]; float x = (q & 1) ? b.z + 1 : b.x, y = (q & 2) ? b.w + 1 : b.y;\n"
    "  return float4(x / krt.x * 2 - 1, 1 - y / krt.y * 2, 0, 1); }\n"
    "VO vs_v1(uint v : SV_VertexID, uint inst : SV_InstanceID) { VO o; o.id = (uint)kmisc.x + inst; o.pos = boxpos(cmds[o.id].box, v); return o; }\n"
    "float4 vs_fill(uint v : SV_VertexID) : SV_Position { return boxpos(kfill, v); }\n"
    "uint ps_fill() : SV_Target { return (uint)kmisc.w; }\n"
    "int satx(int X) { return ((X + 1) * kmap.y - 1) / kmap.x; }\n"
    "int saty(int Y) { return ((Y + 1) * kmap.w - 1) / kmap.z; }\n"
    "uint rb(uint a) { a &= 0x7ffffu; return (vram.Load(a & ~3u) >> ((a & 3u) * 8u)) & 0xffu; }\n"
    "uint rw(uint a) { a &= 0x7fffeu; uint d = vram.Load(a & ~3u), h = (a & 2u) ? d >> 16 : d & 0xffffu; return ((h & 0xffu) << 8) | (h >> 8); }\n"
    "int wk(int s, int span, int den, int i, int l0) { int q = (int)(((uint)abs(span) * (uint)i + (uint)l0) / (uint)den); return span < 0 ? s - q : s + q; }\n"
    "int tdiv(int a, int b) { int q = abs(a) / b; return a < 0 ? -q : q; }\n"
    "uint gmix(uint a, uint b, int num, int den) {\n"
    "  int r = (int)(a & 31u) + tdiv(((int)(b & 31u) - (int)(a & 31u)) * num, den);\n"
    "  int g = (int)((a >> 5) & 31u) + tdiv(((int)((b >> 5) & 31u) - (int)((a >> 5) & 31u)) * num, den);\n"
    "  int l = (int)((a >> 10) & 31u) + tdiv(((int)((b >> 10) & 31u) - (int)((a >> 10) & 31u)) * num, den);\n"
    "  return (((uint)l << 10) | ((uint)g << 5) | (uint)r) & 0xffffu; }\n"
    "uint shade(uint c, uint g) {\n"
    "  int r = clamp((int)(c & 31u) + (int)(g & 31u) - 16, 0, 31), gr = clamp((int)((c >> 5) & 31u) + (int)((g >> 5) & 31u) - 16, 0, 31);\n"
    "  int b = clamp((int)((c >> 10) & 31u) + (int)((g >> 10) & 31u) - 16, 0, 31);\n"
    "  return (c & 0x8000u) | ((uint)b << 10) | ((uint)gr << 5) | (uint)r; }\n"
    "uint apply(uint c, uint b, uint cc, uint g) {\n"
    "  if (cc == 4u || cc == 6u || cc == 7u) c = shade(c, g);\n"
    "  if (cc == 1u) c = ((b & 0x7bdeu) >> 1) | (b & 0x8000u);\n"
    "  else if (cc == 2u || cc == 6u) c = ((c & 0x7bdeu) >> 1) | (c & 0x8000u);\n"
    "  else if ((cc == 3u || cc == 7u) && (b & 0x8000u)) c = (((c & 0x7bdeu) >> 1) + ((b & 0x7bdeu) >> 1)) | 0x8000u;\n"
    "  return c & 0xffffu; }\n"
    "int texel(Cmd c, int u, int v) {\n"
    "  uint cm = (c.pmod >> 3) & 7u, dot; bool ecd = (c.pmod & 0x80u) != 0, spd = (c.pmod & 0x40u) != 0; uint i = (uint)(v * c.tw + u);\n"
    "  if (cm == 5u) { uint w = rw(c.tex + i * 2u); return (w == 0u && !spd) ? -1 : (int)w; }\n"
    "  if (cm <= 1u) { dot = rb(c.tex + (uint)((int)i >> 1)); dot = (u & 1) ? dot & 15u : dot >> 4; if (dot == 15u && !ecd) return -2; }\n"
    "  else { dot = rb(c.tex + i); if (dot == 255u && !ecd) return -2; }\n"
    "  if (dot == 0u && !spd) return -1;\n"
    "  if (cm == 0u) return (int)((c.colr & 0xfff0u) | dot);\n"
    "  if (cm == 1u) return (int)rw((c.colr & 0xffffu) * 8u + dot * 2u);\n"
    "  if (cm == 2u) return (int)((c.colr & 0xffc0u) | (dot & 63u));\n"
    "  if (cm == 3u) return (int)((c.colr & 0xff80u) | (dot & 127u));\n"
    "  return (int)((c.colr & 0xff00u) | dot); }\n"
    "void lr(Cmd c, int i, out int2 L, out int2 R) {\n"
    "  L = int2(wk(c.cx.x, c.cx.w - c.cx.x, c.sc, i, c.l0), wk(c.cy.x, c.cy.w - c.cy.x, c.sc, i, c.l0));\n"
    "  R = int2(wk(c.cx.y, c.cx.z - c.cx.y, c.sc, i, c.l0), wk(c.cy.y, c.cy.z - c.cy.y, c.sc, i, c.l0)); }\n"
    "int at(int s, int span, int den, int k) { return wk(s, span, den, k, 0); }\n"
    /* the step of span's line L->R whose pixel or extra pixel is P, -1 none (sat_vdp1.c span) */
    "int lk(int2 L, int2 R, int2 P, bool ex) {\n"
    "  int dx = R.x - L.x, dy = R.y - L.y, ax = abs(dx), ay = abs(dy), sx = dx < 0 ? -1 : 1, sy = dy < 0 ? -1 : 1;\n"
    "  int n = max(ax, ay) + 1, den = max(n - 1, 1), k, ke;\n"
    "  if (ax >= ay) {\n"
    "    k = (P.x - L.x) * sx; if (k >= 0 && k < n && at(L.y, dy, den, k) == P.y) return k;\n"
    "    ke = sx == sy ? k + 1 : k; if (!ex) return -1;\n"
    "    if (ke >= 1 && ke < n) { int a = at(L.y, dy, den, ke), b = at(L.y, dy, den, ke - 1); if (a != b && (sx == sy ? a : b) == P.y) return ke; }\n"
    "  } else {\n"
    "    k = (P.y - L.y) * sy; if (k >= 0 && k < n && at(L.x, dx, den, k) == P.x) return k;\n"
    "    ke = sx == sy ? k : k + 1; if (!ex) return -1;\n"
    "    if (ke >= 1 && ke < n) { int a = at(L.x, dx, den, ke), b = at(L.x, dx, den, ke - 1); if (a != b && (sx == sy ? b : a) == P.x) return ke; }\n"
    "  }\n"
    "  return -1; }\n"
    /* poly_line's minor steps taken in steps 0..j, and the step whose pixel or extra pixel is P */
    "int msteps(int j, int major, int minor) { if (j < 0 || major == 0) return 0; uint a = (uint)minor * (uint)(j + 1);\n"
    "  return (int)(a / (uint)major + ((uint)major - 1u + 2u * (a % (uint)major)) / (2u * (uint)major)); }\n"
    "int pj(int2 A, int2 B, int2 P) {\n"
    "  int dx = abs(B.x - A.x), dy = abs(B.y - A.y), xi = B.x < A.x ? -1 : 1, yi = B.y < A.y ? -1 : 1, mj = max(dx, dy), mn = min(dx, dy), j;\n"
    "  if (dx >= dy) {\n"
    "    j = (P.x - A.x) * xi; if (j >= 0 && j <= mj && A.y + yi * msteps(j - 1, mj, mn) == P.y) return j;\n"
    "    if (xi != yi) j -= 1;\n"
    "    if (j >= 0 && j <= mj && msteps(j, mj, mn) != msteps(j - 1, mj, mn) && A.y + yi * msteps(j - 1, mj, mn) + (xi == yi ? yi : 0) == P.y) return j;\n"
    "  } else {\n"
    "    j = (P.y - A.y) * yi; if (j >= 0 && j <= mj && A.x + xi * msteps(j - 1, mj, mn) == P.x) return j;\n"
    "    if (xi == yi) j -= 1;\n"
    "    if (j >= 0 && j <= mj && msteps(j, mj, mn) != msteps(j - 1, mj, mn) && A.x + xi * msteps(j - 1, mj, mn) + (xi == yi ? 0 : xi) == P.x) return j;\n"
    "  }\n"
    "  return -1; }\n"
    /* line i writes P: its colour word and Gouraud word */
    /* sat_vdp1.c outside(): a line whose box is past the system clip's edge, or outside the user clip, draws nothing */
    "bool cull(Cmd c, int2 L, int2 R) { int x0 = min(L.x, R.x), x1 = max(L.x, R.x), y0 = min(L.y, R.y), y1 = max(L.y, R.y);\n"
    "  if (x1 < 0 || y1 < 0 || satx(x0) > c.sysx || saty(y0) > c.sysy) return true;\n"
    "  return ((c.pmod >> 9) & 3u) == 2u && (satx(x1) < c.ux0 || saty(y1) < c.uy0 || satx(x0) > c.ux1 || saty(y0) > c.uy1); }\n"
    "bool hit(Cmd c, int i, int2 P, out uint col, out uint g) {\n"
    "  int2 L, R; lr(c, i, L, R); col = c.colr & 0xffffu; g = 0x8210u; if (cull(c, L, R)) return false;\n"
    "  bool gour = (c.flags & 4u) != 0; uint gl = 0, gr = 0;\n"
    "  if (gour) { gl = gmix(c.g01 & 0xffffu, c.g23 >> 16, i, c.sc); gr = gmix(c.g01 >> 16, c.g23 & 0xffffu, i, c.sc); }\n"
    "  if (c.kind == 1) { int j = pj(L, R, P); if (j < 0) return false;\n"
    "    if (gour) g = gmix(gl, gr, j, max(max(abs(R.x - L.x), abs(R.y - L.y)), 1)); return true; }\n"
    "  int k = lk(L, R, P, (kmisc.z & 2) == 0); if (k < 0) return false;\n"
    "  int n = max(abs(R.x - L.x), abs(R.y - L.y)) + 1, v = (int)((uint)i * (uint)c.th / (uint)c.steps), u = (int)((uint)k * (uint)c.tw / (uint)n);\n"
    "  if (c.flags & 2u) v = c.th - 1 - v;\n"
    "  int t = texel(c, (c.flags & 1u) ? c.tw - 1 - u : u, v); if (t < 0) return false;\n"
    "  if (c.flags & 64u) {\n" /* end codes on: the line ends at the first end-code texel it samples */
    "    if (n >= c.tw) { int last = (int)((uint)(k - 1) * (uint)c.tw / (uint)n);\n"
    "      [loop] for (int w = 0; w <= last && k > 0; w++) if (texel(c, (c.flags & 1u) ? c.tw - 1 - w : w, v) == -2) return false; }\n"
    "    else { [loop] for (int kk = 0; kk < k; kk++) { int w = (int)((uint)kk * (uint)c.tw / (uint)n); if (texel(c, (c.flags & 1u) ? c.tw - 1 - w : w, v) == -2) return false; } }\n"
    "  }\n"
    "  col = (uint)t; if (gour) g = gmix(gl, gr, k, max(n - 1, 1)); return true; }\n"
    "bool after(Cmd c, int i, float2 Q, float o) { int2 L, R; lr(c, i, L, R); return ((float)(R.x - L.x) * (Q.y - L.y) - (float)(R.y - L.y) * (Q.x - L.x)) * o > 0; }\n"
    "int firstnot(Cmd c, float2 Q, float o) { int a = -1, b = c.steps; [loop] while (b - a > 1) { int m = (a + b) >> 1; if (after(c, m, Q, o)) a = m; else b = m; } return b; }\n"
    "uint ps_v1(VO vi) : SV_Target {\n"
    "  Cmd c = cmds[vi.id]; int X = (int)vi.pos.x, Y = (int)vi.pos.y, sx = satx(X), sy = saty(Y); uint cc = c.pmod & 7u, clipm = (c.pmod >> 9) & 3u;\n"
    "  if (sx > c.sysx || sy > c.sysy || ((kmisc.z & 16) && (sy & 1) != ((kmisc.z >> 5) & 1))) discard;\n"
    "  if (clipm & 2u) { bool inside = sx >= c.ux0 && sx <= c.ux1 && sy >= c.uy0 && sy <= c.uy1; if ((clipm & 1u) ? inside : !inside) discard; }\n"
    "  if ((c.pmod & 0x100u) && ((kmisc.z & 1) && c.kind != 2 ? ((X - kmap.x * kmisc.y / kmap.y) ^ Y) & 1 : ((sx - kmisc.y) ^ sy) & 1)) discard;\n"
    "  if (kmisc.z & 8) cc = 0u;\n"
    "  bool rd = cc == 1u || cc == 3u || cc == 7u; uint res = rd ? dstt.Load(int3(X, Y, 0)) : 0u, col, g; bool any = false;\n"
    "  if (c.kind == 2) {\n" /* a line, at the Saturn dot */
    "    int2 A = int2(c.cx.x, c.cy.x), B = int2(c.cx.y, c.cy.y), d = B - A; int n = max(abs(d.x), abs(d.y)) + 1, den = max(n - 1, 1), k;\n"
    "    if (abs(d.x) >= abs(d.y)) { k = (sx - A.x) * (d.x < 0 ? -1 : 1); if (k < 0 || k >= n || at(A.y, d.y, den, k) != sy) discard; }\n"
    "    else { k = (sy - A.y) * (d.y < 0 ? -1 : 1); if (k < 0 || k >= n || at(A.x, d.x, den, k) != sx) discard; }\n"
    "    return apply(c.colr & 0xffffu, res, cc, (c.flags & 4u) ? gmix(c.g01 & 0xffffu, c.g01 >> 16, k, den) : 0x8210u) & ((kmisc.z & 8) ? 255u : 65535u); }\n"
    "  int lo = 0, hi = c.steps - 1; int2 P = int2(X, Y);\n"
    "  if (!(c.flags & 8u)) {\n"
    "    float o = (c.flags & 16u) ? 1.0 : -1.0; int f0 = firstnot(c, float2(X - 2, Y - 2), o), f1 = firstnot(c, float2(X + 2, Y - 2), o);\n"
    "    int f2 = firstnot(c, float2(X - 2, Y + 2), o), f3 = firstnot(c, float2(X + 2, Y + 2), o);\n"
    "    lo = max(0, min(min(f0, f1), min(f2, f3)) - 2); hi = min(c.steps - 1, max(max(f0, f1), max(f2, f3)) + 1);\n"
    "    if (min(max(abs(X - c.cx.x), abs(Y - c.cy.x)), max(abs(X - c.cx.y), abs(Y - c.cy.y))) <= 3) { lo = 0; hi = max(hi, min(c.steps - 1, c.nearl)); }\n"
    "    if (min(max(abs(X - c.cx.z), abs(Y - c.cy.z)), max(abs(X - c.cx.w), abs(Y - c.cy.w))) <= 3) { hi = c.steps - 1; lo = min(lo, max(0, c.sc - c.nearl)); }\n"
    "  }\n"
    /* the lines tried, in order: [0, n0) the short first lines, [lo, hi] the window, [z0, steps) the short last lines */
    "  int n0 = 0, z0 = c.steps; if (!(c.flags & 8u)) { n0 = c.ends & 0xffff; z0 = c.steps - (c.ends >> 16);\n"
    "    if (lo <= n0) { lo = 0; hi = max(hi, n0 - 1); n0 = 0; } if (hi + 1 >= z0) { lo = min(lo, z0); hi = c.steps - 1; z0 = c.steps; } }\n"
    "  int nw = hi - lo + 1, nt = n0 + nw + c.steps - z0;\n"
    "  if (!rd) { [loop] for (int t = nt - 1; t >= 0; t--) { int i = t < n0 ? t : t < n0 + nw ? lo + t - n0 : z0 + t - n0 - nw;\n"
    "      if (hit(c, i, P, col, g)) { res = apply(col, 0u, cc, g); any = true; break; } } }\n"
    "  else { [loop] for (int t = 0; t < nt; t++) { int i = t < n0 ? t : t < n0 + nw ? lo + t - n0 : z0 + t - n0 - nw;\n"
    "      if (hit(c, i, P, col, g)) { res = apply(col, res, cc, g); any = true; if (kmisc.z & 4) break; } } }\n"
    "  if (!any) discard;\n"
    "  return res & ((kmisc.z & 8) ? 255u : 65535u); }\n"
    /* ---- the compose ---- */
    "Texture2D<uint4> stk : register(t3); Texture2D<uint> v1 : register(t4); Buffer<uint> cram : register(t5); Texture2D<uint> sfb : register(t12);\n"
    "cbuffer C : register(b1) { int4 cmap; int4 cm1; int4 cm2; int4 pr0, pr1, ra0, ra1, ofa, ofb; int4 cm3; };\n"
    "float4 vs_comp(uint v : SV_VertexID) : SV_Position { float2 uv = float2((v << 1) & 2, v & 2); return float4(uv * float2(2, -2) + float2(-1, 1), 0, 1); }\n"
    "uint rgb555(uint w) { uint r = w & 31u, g = (w >> 5) & 31u, b = (w >> 10) & 31u; return ((r << 3 | r >> 2) << 16) | ((g << 3 | g >> 2) << 8) | (b << 3 | b >> 2); }\n"
    "int pick(int4 a, int4 b, uint i) { return i < 4u ? a[i] : b[i - 4u]; }\n"
    "uint blend(uint a, uint b, int r) { uint o = 0; [unroll] for (int s = 0; s <= 16; s += 8) o |= ((((a >> s) & 255u) * (uint)(31 - r) + ((b >> s) & 255u) * (uint)(r + 1)) / 32u) << s; return o; }\n"
    "uint addsat(uint a, uint b) { uint o = 0; [unroll] for (int s = 0; s <= 16; s += 8) o |= min(((a >> s) & 255u) + ((b >> s) & 255u), 255u) << s; return o; }\n"
    "uint offs(uint c, int sel) { uint o = 0; int4 f = sel ? ofb : ofa; [unroll] for (int i = 0; i < 3; i++) { int s = 16 - 8 * i;\n"
    "  o |= (uint)clamp((int)((c >> s) & 255u) + f[i], 0, 255) << s; } return o; }\n"
    "float4 ps_comp(float4 pos : SV_Position) : SV_Target {\n"
    "  int X = (int)pos.x, Y = (int)pos.y, wx = ((X + 1) * cmap.y - 1) / cmap.x, y = ((Y + 1) * cmap.w - 1) / cmap.z;\n"
    "  uint4 s = stk.Load(int3(wx, y, 0)); uint rgb = s.x, meta = s.z;\n"
    "  if ((cm2.w & 1) && (meta & 0x4000u)) {\n"
    "    uint w; if (cm2.w & 4) {\n" /* the CPU's framebuffer: sat_vdp2.c spr_dot's word (cm3: row shift, x offset, word mask, ox) */
    "      uint wi = (((uint)y << (uint)cm3.x) + (uint)(wx - cm3.w) + (uint)cm3.y) & (uint)cm3.z; w = sfb.Load(int3(wi & ((1u << (uint)cm3.x) - 1u), wi >> (uint)cm3.x, 0)); w = ((w & 255u) << 8) | (w >> 8); }\n"
    "    else { int xv = (cm2.w & 8) ? wx / 2 : (wx + cm1.x) * cmap.x / cmap.y + X - wx * cmap.x / cmap.y;\n"
    "      if ((cm2.w & 16) && !(cm2.w & 32)) xv *= 2;\n"
    "      int yv = (cm2.w & 64) ? 2 * Y + ((cm2.w >> 7) & 1) : Y; w = v1.Load(int3(xv, yv, 0)); }\n"
    "    uint spctl = (uint)cm1.y, pr, cc, dc, sc, msb = 1u;\n"
    "    bool ok = true, ccmd = ((uint)cm1.z & 0x100u) != 0u;\n"
    "    if ((!(cm2.w & 256) || (spctl & 15u) < 8u) && (spctl & 0x20u) && (w & 0x8000u)) { sc = rgb555(w); pr = 0; cc = 0; }\n"
    "    else { uint t = spctl & 15u;\n"
    "      if (t == 0u) { pr = w >> 14; cc = (w >> 11) & 7u; dc = w & 0x7ffu; } else if (t == 1u) { pr = w >> 13; cc = (w >> 11) & 3u; dc = w & 0x7ffu; }\n"
    "      else if (t == 2u) { pr = (w >> 14) & 1u; cc = (w >> 11) & 7u; dc = w & 0x7ffu; } else if (t == 3u) { pr = (w >> 13) & 3u; cc = (w >> 11) & 3u; dc = w & 0x7ffu; }\n"
    "      else if (t == 4u) { pr = (w >> 13) & 3u; cc = (w >> 10) & 7u; dc = w & 0x3ffu; } else if (t == 5u) { pr = (w >> 12) & 7u; cc = (w >> 11) & 1u; dc = w & 0x7ffu; }\n"
    "      else if (t == 6u) { pr = (w >> 12) & 7u; cc = (w >> 10) & 3u; dc = w & 0x3ffu; } else if (t == 7u) { pr = (w >> 12) & 7u; cc = (w >> 9) & 7u; dc = w & 0x1ffu; }\n"
    "      else if (!(cm2.w & 256)) { pr = (w >> 7) & 1u; cc = 0u; dc = w & 0x7fu; }\n"
    "      else { pr = t == 11u || t == 15u ? 0u : t == 10u || t == 14u ? (w >> 6) & 3u : (w >> 7) & 1u;\n"
    "        cc = t == 11u || t == 15u ? (w >> 6) & 3u : t == 9u || t == 13u ? (w >> 6) & 1u : 0u;\n"
    "        dc = w & (t >= 12u ? 0xffu : t == 8u ? 0x7fu : 0x3fu); }\n"
    "      ok = dc != 0u; sc = ok ? cram[(dc + (uint)cm1.w) & (uint)cm2.z] : 0u; msb = sc >> 24; sc &= 0xffffffu; }\n"
    "    int ps = pick(pr0, pr1, pr & 7u), ratio = 0; bool cce = false;\n"
    "    if ((uint)cm1.z & 0x40u) { int n = (int)((spctl >> 8) & 7u); uint mode = (spctl >> 12) & 3u; /* SPCCEN; SPCCCS on the priority number */\n"
    "      cce = mode == 0u ? ps <= n : mode == 1u ? ps == n : mode == 2u ? ps >= n : msb != 0u; ratio = pick(ra0, ra1, cc & 7u); }\n"
    "    int p1 = (int)(meta & 7u), p2 = (int)((meta >> 3) & 7u);\n"
    "    if (ok && ps) {\n"
    "      if (p1 == 0 || ps >= p1) { rgb = !cce ? sc : ccmd ? addsat(sc, s.y) : blend(sc, s.y, ratio); if (cm2.x) rgb = offs(rgb, cm2.y); }\n"
    "      else if (p2 == 0 || ps >= p2) { rgb = !(meta & 64u) ? s.y : ccmd ? addsat(s.y, sc) : blend(s.y, sc, (int)((meta >> 7) & 31u)); if (meta & 0x1000u) rgb = offs(rgb, (meta >> 13) & 1u); }\n"
    "    }\n"
    "  }\n"
    "  if ((cm2.w & 2) && X == 100 && Y == 100) rgb ^= 1u;\n"
    "  return float4(((rgb >> 16) & 255u) / 255.0, ((rgb >> 8) & 255u) / 255.0, (rgb & 255u) / 255.0, 1); }\n"
    /* ---- the planes (sat_v2p.c): sat_vdp2.c's nbg_dot, nbg_prio, top, pick and gpu_put per dot, into the stack ---- */
    "ByteAddressBuffer v2ram : register(t6); ByteAddressBuffer plb : register(t7); ByteAddressBuffer lnb : register(t8);\n"
    "Texture2D<uint> rot : register(t9); Texture2D<uint> tmap : register(t10); ByteAddressBuffer tb : register(t11);\n"
    "cbuffer V : register(b2) { int4 vg; int4 vr; int4 va; int4 vb; int4 vf; };\n" /* ww h ox plant; ccctl clofen clofsl gen; act; act4 nact wintab winon; flags bm */
    "uint vb2(uint a) { a &= 0x7ffffu; return (v2ram.Load(a & ~3u) >> ((a & 3u) * 8u)) & 255u; }\n"
    /* a word from one Load, as ps_v1's rw (every caller's address is even): two vb2 calls compiled (d3dcompiler_47) to the
     * even dot's low byte for odd dots of 2048-colour and RGB cells (sat_gpu_oracle.py --gpu, scene probe_cell_16bit) */
    "uint vw2(uint a) { a &= 0x7fffeu; uint d = v2ram.Load(a & ~3u), h = (a & 2u) != 0u ? d >> 16 : d & 0xffffu; return ((h & 0xffu) << 8) | (h >> 8); }\n"
    "uint vl2(uint a) { return (vw2(a) << 16) | vw2(a + 2u); }\n"
    "uint plu(uint n, uint k) { return plb.Load((n * 45u + k) * 4u); }\n" /* SatPlane's words: on 0, bitmap 1, charpx 2, pn1w 3, cnsm 4, cc 5, tpon 6, prio 7, ccen 8, ccratio 9, plw 10, plh 11, bmw 12, bmh 13, craoff 14, splt 15, scn 16, bmpal 17, maps 18, sfpr 19, sfcc 20, sfcode 21, pnsf 22, bmsf 23, map 24-39, bmbase 40 */
    "int pli(uint n, uint k) { return (int)plu(n, k); }\n"
    "uint lnu(uint y, uint k) { return lnb.Load((y * 21u + k) * 4u); }\n" /* a line: back 0, xs 1-2, xw 3-4, scx 5-9, scy 10-14, zx 15-19, act 20 */
    "bool hide(uint l, uint x, uint xs0, uint xs1, uint xw0, uint xw1) { uint m = (x - xs0 <= xw0 ? 1u : 0u) | (x - xs1 <= xw1 ? 2u : 0u);\n"
    "  return (((uint)vb.w >> l) & 1u) != 0u && (((uint)vb.z >> (l * 4u + m)) & 1u) != 0u; }\n"
    "void nameat(uint n, uint px, uint py, out uint chn, out uint pal, out uint sf, out uint hf, out uint vfl) {\n"
    "  uint plw = plu(n, 10u), plh = plu(n, 11u), maps = plu(n, 18u), cs = plu(n, 2u), csh = cs == 16u ? 4u : 3u, pw = pli(n, 3u) != 0 ? 2u : 4u, scn = plu(n, 16u);\n"
    "  uint planew = 512u * plw, planeh = 512u * plh; px &= planew * maps - 1u; py &= planeh * maps - 1u;\n"
    "  uint plane = (py >> (8u + plh)) * maps + (px >> (8u + plw)), x = px & (planew - 1u), y = py & (planeh - 1u), page = (y >> 9) * plw + (x >> 9), pn;\n"
    "  x &= 511u; y &= 511u;\n"
    "  uint a = plu(n, 24u + plane) + page * (cs == 8u ? 4096u : 1024u) * pw + ((y >> csh) * (512u >> csh) + (x >> csh)) * pw;\n"
    "  hf = 0u; vfl = 0u; sf = plu(n, 22u);\n"
    "  if (pw == 2u) { pn = vw2(a); bool cn = pli(n, 4u) != 0;\n"
    "    if (cn) chn = (pn & 0xfffu) | ((scn & 0x1cu) << 10); else { chn = (pn & 0x3ffu) | ((scn & 0x1fu) << 10); vfl = (pn >> 11) & 1u; hf = (pn >> 10) & 1u; }\n"
    "    if (cs == 16u) chn = cn ? (((pn & 0xfffu) << 2) | (scn & 3u) | ((scn & 0x10u) << 10)) : (((pn & 0x3ffu) << 2) | (scn & 3u) | ((scn & 0x1cu) << 10));\n"
    "    pal = pli(n, 5u) == 1 ? ((pn >> 12) & 7u) << 4 : ((pn >> 12) & 15u) | (plu(n, 15u) << 4); }\n"
    "  else { pn = (vw2(a) << 16) | vw2(a + 2u); chn = pn & 0x7fffu; pal = (pn >> 16) & 0x7fu; vfl = pn >> 31; hf = (pn >> 30) & 1u;\n"
    "    sf = ((pn >> 29) & 1u) | ((pn >> 27) & 2u); } }\n"
    /* Clearer text's tag for a cell's name (sat_text_v2.c name_get, the same table and probe) */
    "uint ttag(uint n, uint chn, uint pal, uint hf, uint vfl) {\n"
    "  uint key = (chn & 0x1ffffu) | ((pal & 0x7fu) << 17) | (hf << 24) | (vfl << 25) | (n << 26), s = (key * 2654435761u) >> 20;\n"
    "  [loop] for (uint i = 0u; i < 64u; i++) { uint b = (520u + s * 3u) * 4u; if (tb.Load(b + 4u) != (uint)vr.w) return 0u;\n"
    "    if (tb.Load(b) == key) { int t = (int)tb.Load(b + 8u); return t > 0 ? (uint)t : 0u; } s = (s + 1u) & 4095u; }\n"
    "  return 0u; }\n"
    "bool ndot(uint n, uint px, uint py, out uint rgb, out uint sf, out uint lt) {\n"
    "  uint dot, idx, pal = 0u, chsf = plu(n, 22u), cc = plu(n, 5u), base; rgb = 0u; sf = 0u; lt = 0u;\n"
    "  if (pli(n, 1u) != 0) { uint bw = plu(n, 12u); lt = ((uint)vf.y >> n) & 1u; px &= bw - 1u; py &= plu(n, 13u) - 1u; base = plu(n, 40u); pal = plu(n, 17u); chsf = plu(n, 23u);\n"
    "    uint i = py * bw + px;\n"
    "    if (cc == 0u) { dot = vb2(base + i / 2u); dot = (px & 1u) != 0u ? dot & 15u : dot >> 4; } else if (cc == 1u) dot = vb2(base + i); else if (cc <= 3u) dot = vw2(base + i * 2u); else dot = vl2(base + i * 4u); }\n"
    "  else { uint cs = plu(n, 2u), chn, hf, vfl; nameat(n, px, py, chn, pal, chsf, hf, vfl);\n"
    "    if (vf.x & 1) lt = ttag(n, chn, pal, hf, vfl);\n"
    "    uint cxx = px & (cs - 1u), cyy = py & (cs - 1u); if (hf != 0u) cxx = cs - 1u - cxx; if (vfl != 0u) cyy = cs - 1u - cyy;\n"
    "    uint cb = cc == 0u ? 32u : cc == 1u ? 64u : cc <= 3u ? 128u : 256u, cx = cxx & 7u, cy = cyy & 7u;\n"
    "    base = chn * 0x20u + (cs == 16u ? ((cyy / 8u) * 2u + cxx / 8u) * cb : 0u);\n"
    "    if (cc == 0u) { dot = vb2(base + cy * 4u + cx / 2u); dot = (cx & 1u) != 0u ? dot & 15u : dot >> 4; } else if (cc == 1u) dot = vb2(base + cy * 8u + cx);\n"
    "    else if (cc <= 3u) dot = vw2(base + (cy * 8u + cx) * 2u); else dot = vl2(base + (cy * 8u + cx) * 4u); }\n"
    "  bool tp = pli(n, 6u) != 0;\n"
    "  if (cc == 0u) { if (dot == 0u && !tp) return false; idx = ((pal & 0x7fu) << 4) | dot; }\n"
    "  else if (cc == 1u) { if (dot == 0u && !tp) return false; idx = ((pal & 0x70u) << 4) | dot; }\n"
    "  else if (cc == 2u) { if ((dot & 0x7ffu) == 0u && !tp) return false; idx = dot & 0x7ffu; }\n"
    "  else if (cc == 3u) { if ((dot & 0x8000u) == 0u && !tp) return false; rgb = rgb555(dot); sf = chsf | ((dot >> 12) & 8u); return true; }\n"
    "  else { if ((dot & 0x80000000u) == 0u && !tp) return false; rgb = ((dot & 255u) << 16) | (dot & 0xff00u) | ((dot >> 16) & 255u); sf = chsf | ((dot >> 28) & 8u); return true; }\n"
    "  uint ci = (idx + plu(n, 14u)) & (uint)cm2.z, c = cram[ci]; rgb = c & 0xffffffu;\n"
    "  sf = chsf | (((plu(n, 21u) >> ((dot >> 1) & 7u)) & 1u) << 2) | ((c >> 24) << 3); return true; }\n"
    "int nprio(uint n, uint sf, out int cce) { int p = pli(n, 7u), sp = pli(n, 19u), sc = pli(n, 20u); cce = pli(n, 8u);\n"
    "  if (sp == 1) p = (p & 6) | (int)(sf & 1u); else if (sp == 2) p = (p & 6) | ((sf & 5u) == 5u ? 1 : 0);\n"
    "  if (cce != 0 && sc != 0) cce = sc == 1 ? (int)((sf >> 1) & 1u) : sc == 2 ? ((sf & 6u) == 6u ? 1 : 0) : (int)((sf >> 3) & 1u);\n"
    "  if (vg.w == 1) p ^= 1;\n" /* --vdp2-plant 1 */
    "  return p; }\n"
    "struct Tp { int best, second, pb, ps, cce, rat; uint cb, cs; };\n"
    "void top(inout Tp t, int l, int p, uint c, int cce, int rat) {\n"
    "  if (t.best < 0 || p > t.pb) { t.second = t.best; t.ps = t.pb; t.cs = t.cb; t.best = l; t.pb = p; t.cb = c; t.cce = cce; t.rat = rat; }\n"
    "  else if (t.second < 0 || p > t.ps) { t.second = l; t.ps = p; t.cs = c; } }\n"
    "uint pk(Tp t, uint back) { uint u = t.second >= 0 ? t.cs : back, rgb = t.best < 0 ? back : t.cce == 0 ? t.cb : ((uint)vr.x & 0x100u) != 0u ? addsat(t.cb, u) : blend(t.cb, u, t.rat);\n"
    "  uint l = t.best < 0 ? 5u : (uint)t.best - 1u; return (((uint)vr.y >> l) & 1u) != 0u ? offs(rgb, (int)(((uint)vr.z >> l) & 1u)) : rgb; }\n"
    "struct SO { uint4 s : SV_Target0; float4 c : SV_Target1; };\n"
    "SO ps_v2(float4 pos : SV_Position) {\n"
    "  uint wx = (uint)pos.x, y = (uint)pos.y, x = wx - (uint)vg.z, back = lnu(y, 0u), xs0 = lnu(y, 1u), xs1 = lnu(y, 2u), xw0 = lnu(y, 3u), xw1 = lnu(y, 4u), act = lnu(y, 20u);\n"
    "  if (vg.w == 3 && xs0 != 0x80000000u) xs0 -= 1u;\n" /* --vdp2-plant 3 */
    "  Tp t; t.best = -1; t.second = -1; t.pb = 0; t.ps = 0; t.cce = 0; t.rat = 0; t.cb = 0u; t.cs = 0u;\n"
    "  uint sa = ((act >> 8) & 1u) != 0u && !hide(0u, x, xs0, xs1, xw0, xw1) ? 1u : 0u;\n"
    "  [loop] for (int i = 0; i < vb.y; i++) { uint n = (uint)(i < 4 ? va[i] : vb.x);\n"
    "    if (((act >> n) & 1u) == 0u || hide(n + 1u, x, xs0, xs1, xw0, xw1)) continue;\n"
    "    if (n < 4u && pli(n, 1u) != 0 && x >= (uint)(vg.x - 2 * vg.z)) continue;\n" /* widened: an NBG bitmap shows over the screen alone (sat_wide.c, sat_vdp2.c); RBG0 carries on */
    "    uint sx = (lnu(y, 5u + n) + x * lnu(y, 15u + n)) >> 8, sy = lnu(y, 10u + n) >> 8, rgb, sf, lt; int cce;\n"
    "    if (n == 4u) { uint r = rot.Load(int3(wx, y, 0)); if ((r >> 31) == 0u) continue; sx = r & 0x3fffu; sy = (r >> 14) & 0x3fffu; }\n"
    "    if (!ndot(n, sx, sy, rgb, sf, lt)) continue;\n"
    "    int np = nprio(n, sf, cce); if (np <= 0) continue;\n"
    "    if ((vf.x & 2) != 0 && lt != 0u) { uint id = tmap.Load(int3(wx, y, 0)); if (id != 0u && tb.Load(id * 4u) == n) continue; }\n" /* the lettering, left out */
    "    top(t, (int)n + 1, np, rgb, cce, pli(n, 9u) + (vg.w == 2 ? 1 : 0)); }\n" /* --vdp2-plant 2 */
    "  uint n1 = t.best >= 0 ? (uint)t.best - 1u : 0u, rgb = pk(t, back); SO o;\n"
    "  o.s = uint4(rgb, t.best >= 0 ? t.cb : back, (t.best >= 0 ? (uint)t.pb : 0u) | (t.second >= 0 ? (uint)t.ps << 3 : 0u) | ((uint)t.cce << 6) | ((uint)t.rat << 7)\n"
    "    | ((((uint)vr.y >> n1) & 1u) << 12) | ((((uint)vr.z >> n1) & 1u) << 13) | (sa << 14), (uint)(t.best + 1) | ((uint)(t.second + 1) << 3));\n"
    "  o.c = float4(((rgb >> 16) & 255u) / 255.0, ((rgb >> 8) & 255u) / 255.0, (rgb & 255u) / 255.0, 1); return o; }\n";

static pD3DCompile g_compile;

static ID3DBlob *compile(const char *entry, const char *target)
{
    ID3DBlob *code = NULL, *err = NULL;
    HRESULT hr;
    if (!g_compile) {
        HMODULE dll = LoadLibraryW(L"d3dcompiler_47.dll");
        g_compile = dll ? (pD3DCompile)(void *)GetProcAddress(dll, "D3DCompile") : NULL;
        if (!g_compile) {
            port_log("vdp1 gpu: no d3dcompiler_47.dll\n");
            return NULL;
        }
    }
    hr = g_compile(sat_gpu_hlsl, sizeof sat_gpu_hlsl - 1, "sat_gpu", NULL, NULL, entry, target, D3DCOMPILE_OPTIMIZATION_LEVEL3, 0, &code, &err);
    if (FAILED(hr)) port_log("vdp1 gpu: shader %s failed (%08lx): %s\n", entry, (unsigned long)hr, err ? (const char *)ID3D10Blob_GetBufferPointer(err) : "");
    if (err) ID3D10Blob_Release(err);
    return code;
}

/* the compile (about 2 s for ps_v1 on MAGNUS) runs on a thread of its own from start-up, not in a frame of play */
enum { NENTRY = 7 };
static const char *const k_entry[NENTRY] = {"vs_v1", "ps_v1", "vs_fill", "ps_fill", "vs_comp", "ps_comp", "ps_v2"};
static ID3DBlob *g_blob[NENTRY];
static volatile LONG g_warm; /* 0 not started, 1 compiling, 2 done */

static DWORD WINAPI warm(LPVOID unused)
{
    (void)unused;
    for (int i = 0; i < NENTRY; i++) g_blob[i] = compile(k_entry[i], k_entry[i][0] == 'v' ? "vs_5_0" : "ps_5_0");
    InterlockedExchange(&g_warm, 2);
    return 0;
}

void sat_gpu_warm(void)
{
    HANDLE t;
    if (InterlockedCompareExchange(&g_warm, 1, 0) != 0) return;
    t = CreateThread(NULL, 0, warm, NULL, 0, NULL);
    if (t) CloseHandle(t);
    else warm(NULL);
}

int sat_gpu_pending(void) { return InterlockedCompareExchange(&g_warm, 0, 0) == 1; }

/* the warmed blob of this entry (taken once), or compiled now */
static ID3DBlob *blob(const char *entry, const char *target)
{
    for (int i = 0; i < NENTRY; i++)
        if (!strcmp(entry, k_entry[i]) && g_warm == 2 && g_blob[i]) {
            ID3DBlob *b = g_blob[i];
            g_blob[i] = NULL;
            return b;
        }
    return compile(entry, target);
}

ID3D11VertexShader *sat_gpu_vs(const char *entry)
{
    ID3D11VertexShader *vs = NULL;
    ID3DBlob *b = blob(entry, "vs_5_0");
    if (b && FAILED(ID3D11Device_CreateVertexShader(g_gfx.dev, ID3D10Blob_GetBufferPointer(b), ID3D10Blob_GetBufferSize(b), NULL, &vs))) vs = NULL;
    if (b) ID3D10Blob_Release(b);
    return vs;
}

ID3D11PixelShader *sat_gpu_ps(const char *entry)
{
    ID3D11PixelShader *ps = NULL;
    ID3DBlob *b = blob(entry, "ps_5_0");
    if (b && FAILED(ID3D11Device_CreatePixelShader(g_gfx.dev, ID3D10Blob_GetBufferPointer(b), ID3D10Blob_GetBufferSize(b), NULL, &ps))) ps = NULL;
    if (b) ID3D10Blob_Release(b);
    return ps;
}
