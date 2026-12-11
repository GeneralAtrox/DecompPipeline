/* The Xbox kit's D3D8 frame for the base's frame capture (frame_capture.h). While g_fcap_on, each draw the kit makes is a
 * "draw" record with the state it drew with: target, viewport, blend, depth, alpha test, cull, a hash of the vertex program
 * (or FVF) and stage 0's combiner, texture 0 with its bytes' sha256, the pixels it covers and its non-finite values. Each
 * clear is a "clear"; each draw or call the kit does not carry out is a "skip" with its reason; each present writes the
 * back buffer as pass_000.png with its "copy" and "present" records and final.png. Off, each hook costs the test of
 * g_fcap_on. xbp_gpu_replay's --max-draw stops drawing after that many draws (g_xbp_max_draw).
 *
 * Nearest existing: port/pvr/pvr_fcap.c - the Dreamcast's records, made from its TA lists, not from D3D8 calls. */
#include <windows.h>
#include <bcrypt.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "xbp_d3d.h"
#include "present.h"
#include "frame_capture.h"

u32 g_xbp_max_draw = ~0u;
static u32 s_drawn;

int xbp_sha256(const void *p, size_t n, char hex[65])
{
    u8 d[32];
    hex[0] = 0;
    if (n > 0xFFFFFFFFu || !BCRYPT_SUCCESS(BCryptHash(BCRYPT_SHA256_ALG_HANDLE, NULL, 0, (PUCHAR)p, (ULONG)n, d, sizeof d))) return 0;
    for (u32 i = 0; i < 32u; i++) sprintf_s(hex + 2u * i, 3, "%02x", d[i]);
    return 1;
}

static const char *blend_name(u32 v)
{
    static const char *const k[9] = {"src_color", "inv_src_color", "src_alpha", "inv_src_alpha", "dst_alpha",
                                     "inv_dst_alpha", "dst_color", "inv_dst_color", "src_alpha_sat"};
    static const char *const kc[4] = {"const_color", "inv_const_color", "const_alpha", "inv_const_alpha"};
    if (v == 0 || v == 1u) return v ? "one" : "zero";
    if (v >= 0x300u && v <= 0x308u) return k[v - 0x300u];
    return v >= 0x8001u && v <= 0x8004u ? kc[v - 0x8001u] : "unknown";
}

static const char *alpha_blend_name(u32 v)
{
    if (v == 0x300u || v == 0x301u) return blend_name(v + 2u);
    if (v == 0x306u || v == 0x307u) return blend_name(v - 2u);
    if (v == 0x308u) return "one";
    return blend_name(v);
}

static const char *op_name(u32 v)
{
    return v == 0x8006u ? "add" : v == 0x800Au ? "subtract" : v == 0x800Bu ? "rev_subtract" : v == 0x8007u ? "min" :
           v == 0x8008u ? "max" : "unknown";
}

static const char *func_name(u32 v)
{
    static const char *const k[8] = {"never", "less", "equal", "less_equal", "greater", "not_equal", "greater_equal", "always"};
    return v >= 0x200u && v < 0x208u ? k[v - 0x200u] : "unknown";
}

static const char *wrap_name(u32 v) { return v == 2u ? "mirror" : v == 3u || v == 5u ? "clamp" : v == 4u ? "border" : "wrap"; }
static const char *yes(u32 v) { return v ? "true" : "false"; }

static u64 fnv(const void *p, size_t n, u64 h)
{
    for (size_t i = 0; i < n; i++) h = (h ^ ((const u8 *)p)[i]) * 0x100000001B3ull;
    return h;
}

/* The vertex program's code (or the FVF), stage 0's colour and alpha work, texturing and the texture factor */
static u64 prog_hash(int textured)
{
    u32 vs = g_xd.vshader, i = (vs - XBP_VSH_HANDLE0) / 2u;
    u64 h = 0xCBF29CE484222325ull;
    if ((vs & 1u) && vs >= XBP_VSH_HANDLE0 && i < g_xbp_nvsh && g_xbp_vsh[i]) h = fnv(g_xbp_vsh[i]->code, 16u * g_xbp_vsh[i]->n, h);
    else h = fnv(&vs, 4, h);
    const u32 *ps = xbp_ps_definition(g_xd.pshader);
    if (ps) h = fnv(ps, XBP_PS_DEF_WORDS * sizeof(u32), h);
    h = fnv(&g_xd.tss[0][12], 8u * 4u, h);
    return fnv(&g_xd.tfactor, 4, fnv(&textured, sizeof textured, h));
}

void xbp_fcap_skip(const char *why, int expected)
{
    fcap_rec("\"k\":\"skip\",\"pass_id\":0,\"reason\":\"%s\",\"expected\":%s", why, expected ? "true" : "false");
}

/* A call the kit does not model, or takes and does not apply (state the draws do not use yet) */
void xbp_fcap_call(const char *name, int modelled)
{
    static const char *const kept[] = {"D3DDevice_SetScissors", "D3DDevice_SetPixelShaderConstant", "D3DDevice_SetRenderStateNotInline",
                                       "D3DDevice_SetMaterial", "D3DDevice_SetLight", "D3DDevice_LightEnable", "D3DDevice_SetGammaRamp",
                                       "D3DDevice_SetFlickerFilter", "D3DDevice_SetSoftDisplayFilter", "D3DDevice_SetScreenSpaceOffset",
                                       NULL};
    if (!modelled) {
        fcap_rec("\"k\":\"skip\",\"pass_id\":0,\"reason\":\"%s is not modelled\",\"expected\":false,\"call\":\"%s\"", name, name);
        return;
    }
    for (const char *const *k = kept; *k; k++)
        if (!strcmp(*k, name)) fcap_rec("\"k\":\"skip\",\"pass_id\":0,\"reason\":\"%s is taken and not applied\",\"expected\":true,\"call\":\"%s\"", name, name);
}

void xbp_fcap_clear(u32 flags, u32 argb, f32x z, u32 stencil)
{
    fcap_rec("\"k\":\"clear\",\"pass_id\":0,\"flags\":%u,\"color\":\"0x%08x\",\"z\":%g,\"stencil\":%u,\"applied\":%s", flags, argb,
             isfinite(z) ? (double)z : 0.0, stencil, yes(g_xd.rt == g_xd.backbuffer));
}

static int clampi(double v, int lo, int hi) { return v < lo ? lo : v > hi ? hi : (int)v; }

/* Texture 0 as the draw samples it: its format code, shape, addressing and the sha256 of its level 0 */
static void texture_json(const void *srv, char *out, size_t cap)
{
    XbpTexInfo t;
    const u8 *b;
    char sha[65];
    u32 n;
    out[0] = 0;
    if (!srv || !g_xd.tex[0] || !xbp_tex_info(g_xd.tex[0], &t)) return;
    n = xbp_tex_bytes(&t);
    if (!(b = xbp_ram(XBP_KSEG | t.data, n)) || !xbp_sha256(b, n, sha)) return;
    sprintf_s(out, cap, "{\"slot\":0,\"fmt\":\"nv2a_0x%02x\",\"w\":%u,\"h\":%u,\"mips\":%u,\"wrap\":[\"%s\",\"%s\"],"
              "\"filter\":\"linear\",\"sha256\":\"%s\"}", t.fmt, t.w, t.h, t.levels ? t.levels : 1u, wrap_name(g_xd.tss[0][0]),
              wrap_name(g_xd.tss[0][1]), sha);
}

/* 0: the draw is past --max-draw and is not made */
int xbp_fcap_draw(int topo, const XbpHv *v, u32 nv, u32 ni, int pre, const void *srv)
{
    static const char *const prims[3] = {"points", "lines", "triangles"};
    u32 bw = g_xd.bb_w ? g_xd.bb_w : 640u, bh = g_xd.bb_h ? g_xd.bb_h : 480u, bad = 0, m = g_xd.simple[0x16];
    double vp[6], x0 = 1e30, y0 = 1e30, x1 = -1e30, y1 = -1e30;
    int behind = 0, b[4];
    char tex[400];
    if (s_drawn >= g_xbp_max_draw) {
        if (g_fcap_on) xbp_fcap_skip("past --max-draw", 1);
        return 0;
    }
    s_drawn++;
    if (!g_fcap_on) return 1;
    for (u32 k = 0; k < 6u; k++) vp[k] = pre ? (k == 2u ? bw : k == 3u ? bh : k == 5u ? 1.0 : 0.0) : (double)g_xd.vp[k];
    for (u32 i = 0; i < nv; i++) {
        const XbpHv *p = &v[i];
        double x, y;
        for (u32 k = 0; k < 4u; k++) bad += !isfinite(p->p[k]);
        bad += !isfinite(p->uv[0]) + !isfinite(p->uv[1]);
        if (!(p->p[3] > 0)) {
            behind = 1;
            continue;
        }
        x = vp[0] + (p->p[0] / p->p[3] + 1.0) * 0.5 * vp[2], y = vp[1] + (1.0 - p->p[1] / p->p[3]) * 0.5 * vp[3];
        x0 = x < x0 ? x : x0, y0 = y < y0 ? y : y0, x1 = x > x1 ? x : x1, y1 = y > y1 ? y : y1;
    }
    if (behind) x0 = vp[0], y0 = vp[1], x1 = vp[0] + vp[2], y1 = vp[1] + vp[3];
    if (x0 > x1) x0 = x1 = y0 = y1 = 0;
    b[0] = clampi(floor(x0 + 1e-3), 0, (int)bw), b[1] = clampi(floor(y0 + 1e-3), 0, (int)bh); /* float rounding off whole pixels */
    b[2] = clampi(ceil(x1 - 1e-3), b[0], (int)bw), b[3] = clampi(ceil(y1 - 1e-3), b[1], (int)bh);
    texture_json(srv, tex, sizeof tex);
    fcap_rec("\"k\":\"draw\",\"pass_id\":0,\"prim\":\"%s\",\"vtx_count\":%u,\"target\":{\"w\":%u,\"h\":%u,\"fmt\":\"x8r8g8b8\"},"
             "\"viewport\":[%g,%g,%g,%g,%g,%g],\"scissor\":[0,0,%u,%u],\"blend\":{\"enable\":%s,\"src_rgb\":\"%s\",\"dst_rgb\":\"%s\","
             "\"op_rgb\":\"%s\",\"src_a\":\"%s\",\"dst_a\":\"%s\",\"op_a\":\"%s\",\"logic_op\":\"none\",\"write_mask\":%u},"
             "\"depth\":{\"enable\":%s,\"write\":%s,\"func\":\"%s\",\"bias\":0},\"alpha_test\":{\"enable\":%s,\"func\":\"%s\",\"ref\":%u},"
             "\"cull\":\"%s\",\"prog_hash\":\"%016llx\",\"textures\":[%s],\"bbox_px\":[%d,%d,%d,%d],\"nan_inf\":%u,\"pretransformed\":%s",
             prims[topo], ni, bw, bh, vp[0], vp[1], vp[2], vp[3], vp[4], vp[5], bw, bh, yes(g_xd.simple[1] & 1u),
             blend_name(g_xd.simple[0x11]), blend_name(g_xd.simple[0x12]), op_name(g_xd.simple[0x14]), alpha_blend_name(g_xd.simple[0x11]),
             alpha_blend_name(g_xd.simple[0x12]), op_name(g_xd.simple[0x14]),
             ((m >> 16) & 1u) | ((m >> 8) & 1u) << 1 | (m & 1u) << 2 | ((m >> 24) & 1u) << 3, yes(g_xd.zenable),
             yes(g_xd.simple[0x17]), func_name(g_xd.simple[0x15]), yes(g_xd.simple[0] & 1u), func_name(g_xd.simple[0xF]),
             g_xd.simple[0x10] & 255u, g_xd.cull == 0x900u ? "front" : g_xd.cull == 0x901u ? "back" : "none",
             (unsigned long long)prog_hash(srv != NULL), tex, b[0], b[1], b[2], b[3], bad, yes((u32)pre));
    return 1;
}

/* The back buffer read back: pass_000.png and final.png (alpha shown as opaque), the copy's numbers and the present */
int xbp_fcap_present(void)
{
    ID3D11Texture2D *rt = (ID3D11Texture2D *)xbp_gpu_target(), *st = NULL;
    D3D11_TEXTURE2D_DESC d;
    D3D11_MAPPED_SUBRESOURCE m;
    double lo = 1.0, hi = 0.0, sum = 0.0;
    u32 zero = 0;
    u8 *px = NULL;
    int ok;
    s_drawn = 0;
    if (!g_fcap_on || !rt) return 0;
    ID3D11Texture2D_GetDesc(rt, &d);
    d.Usage = D3D11_USAGE_STAGING, d.BindFlags = 0, d.CPUAccessFlags = D3D11_CPU_ACCESS_READ, d.MiscFlags = 0;
    if (FAILED(ID3D11Device_CreateTexture2D(g_gfx.dev, &d, NULL, &st))) return 0;
    gfx_lock();
    ID3D11DeviceContext_CopyResource(g_gfx.ctx, (ID3D11Resource *)st, (ID3D11Resource *)rt);
    ok = SUCCEEDED(ID3D11DeviceContext_Map(g_gfx.ctx, (ID3D11Resource *)st, 0, D3D11_MAP_READ, 0, &m));
    if (ok && (px = (u8 *)malloc((size_t)d.Width * d.Height * 4u)) != NULL)
        for (u32 y = 0; y < d.Height; y++) {
            u8 *o = px + (size_t)y * d.Width * 4u;
            memcpy(o, (const u8 *)m.pData + (size_t)y * m.RowPitch, (size_t)d.Width * 4u);
            for (u32 x = 0; x < d.Width; x++, o += 4) {
                u32 mx = o[0] > o[1] ? o[0] : o[1], mn = o[0] < o[1] ? o[0] : o[1];
                mx = o[2] > mx ? o[2] : mx, mn = o[2] < mn ? o[2] : mn;
                o[3] = 255u, zero += !mx, sum += o[0] + o[1] + o[2];
                lo = mn / 255.0 < lo ? mn / 255.0 : lo, hi = mx / 255.0 > hi ? mx / 255.0 : hi;
            }
        }
    if (ok) ID3D11DeviceContext_Unmap(g_gfx.ctx, (ID3D11Resource *)st, 0);
    gfx_unlock();
    ID3D11Texture2D_Release(st);
    if (!px) return 0;
    fcap_png("pass_000", d.Width, d.Height, px, d.Width * 4u);
    fcap_rec("\"k\":\"copy\",\"pass_id\":0,\"kind\":\"present\",\"dst_png\":\"pass_000.png\",\"w\":%u,\"h\":%u,\"stats\":{\"min\":%.6f,"
             "\"max\":%.6f,\"mean\":%.6f,\"pct_zero\":%.4f,\"pct_over_1\":0,\"nan_inf\":0}", d.Width, d.Height, lo, hi,
             sum / (3.0 * 255.0 * d.Width * d.Height), 100.0 * zero / ((double)d.Width * d.Height));
    fcap_rec("\"k\":\"present\",\"pass_id\":0,\"w\":%u,\"h\":%u,\"frame\":%u", d.Width, d.Height, g_xd.frames);
    fcap_final_rgba(d.Width, d.Height, px, d.Width * 4u);
    free(px);
    return 1;
}
