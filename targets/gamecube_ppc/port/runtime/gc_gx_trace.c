/* GC_GX_TRACE=N (a debugging run): every draw of frame N logged with the state it drew with - the vertex layout, its
 * first vertices before and after XF, the viewport, scissor, depth and blend modes, the TEV stages and the texture maps
 * they sample (the first 200 in full, then a line each until GC_GX_TRACE_FROM), and its EFB copies (gx_trace_copy) in their place among
 * the draws. What a wrong or missing picture needs looked at first.
 *
 * Nearest existing: the base's frame capture (frame_capture.h) records draws for kits that set PORT_CONSOLE_FCAP; this
 * is the kit's own short text form until the GameCube kit fills those records. */
#include <windows.h>
#include <stdio.h>
#include <stdlib.h>
#include "gc_gx.h"
#include "base.h"

static int s_on = -1;
const u8 *gx_trace_data; /* the draw's vertex bytes (gc_gx_d3d.c) */
static u32 s_frame, s_n, s_from = 200u; /* GC_GX_TRACE_FROM=K: draws from K in full again */

int gx_trace_on(void)
{
    if (s_on < 0) {
        char v[32];
        s_on = GetEnvironmentVariableA("GC_GX_TRACE", v, sizeof v) > 0;
        s_frame = s_on ? (u32)strtoul(v, NULL, 10) : 0;
        if (GetEnvironmentVariableA("GC_GX_TRACE_FROM", v, sizeof v) > 0) s_from = (u32)strtoul(v, NULL, 10);
    }
    return s_on && gc_gx_frames() + 1u == s_frame && s_n < 40000u;
}

void gx_trace_copy(u32 ctl, u32 dst)
{
    if (gx_trace_on())
        port_log("trace copy after draw %u: ctl %06x (%s, format %u, clear %u) rect %06x %06x to %08x; blend %06x zmode %06x pe %06x clear %06x %06x\n",
                 s_n, ctl, ctl >> 14 & 1u ? "XFB" : "texture", ctl >> 3 & 15u, ctl >> 11 & 1u, g_gx.bp[0x49], g_gx.bp[0x4A], dst,
                 g_gx.bp[0x41], g_gx.bp[0x40], g_gx.bp[0x43], g_gx.bp[0x4F], g_gx.bp[0x50]);
}

void gx_trace_draw(u32 prim, u32 vat, u32 count, const GxIn *in, const GxVtx *out)
{
    u32 stages = (g_gx.bp[0x00] >> 10 & 15u) + 1u;
    if (s_n >= 200u && s_n < s_from) {
        u32 t0 = g_gx.bp[0x28] & 0xFFFu, m = (t0 & 7u) < 4 ? 0x80u + (t0 & 7u) : 0xA0u + (t0 & 7u) - 4u;
        port_log("trace draw %u: prim %02x n %u stages %u zmode %06x blend %06x acmp %06x cc0 %06x ac0 %06x order %06x map0 %08x regs %06x %06x\n",
                 s_n++, prim, count, stages, g_gx.bp[0x40], g_gx.bp[0x41], g_gx.bp[0xF3], g_gx.bp[0xC0], g_gx.bp[0xC1], g_gx.bp[0x28],
                 (g_gx.bp[m + 0x14u] & 0xFFFFFFu) << 5, g_gx.tev_reg[0], g_gx.tev_reg[1]);
        return;
    }
    if (gx_trace_data) {
        const u8 *d = gx_trace_data;
        port_log("  data %p: %02x%02x%02x%02x %02x%02x%02x%02x %02x%02x%02x%02x %02x%02x%02x%02x\n", (const void *)d, d[0], d[1], d[2], d[3],
                 d[4], d[5], d[6], d[7], d[8], d[9], d[10], d[11], d[12], d[13], d[14], d[15]);
    }
    port_log("trace draw %u: prim %02x vat %u count %u; VCD %08x %08x VAT %08x %08x %08x; mtxidx %08x; genmode %06x\n", s_n++, prim, vat,
             count, g_gx.cp[0x50], g_gx.cp[0x60], g_gx.cp[0x70 + vat], g_gx.cp[0x80 + vat], g_gx.cp[0x90 + vat], g_gx.xf[0x1018],
             g_gx.bp[0x00]);
    port_log("  viewport %g %g %g %g %g %g; proj %g %g %g %g %g %g type %u (z %08x %08x p45 %08x %08x); scissor %06x %06x off %06x\n", gx_xf_f(0x101A),
             gx_xf_f(0x101B), gx_xf_f(0x101C), gx_xf_f(0x101D), gx_xf_f(0x101E), gx_xf_f(0x101F), gx_xf_f(0x1020), gx_xf_f(0x1021),
             gx_xf_f(0x1022), gx_xf_f(0x1023), gx_xf_f(0x1024), gx_xf_f(0x1025), g_gx.xf[0x1026], g_gx.xf[0x101C], g_gx.xf[0x101F], g_gx.xf[0x1024], g_gx.xf[0x1025], g_gx.bp[0x20], g_gx.bp[0x21],
             g_gx.bp[0x59]);
    port_log("  zmode %06x blend %06x pe %06x acmp %06x; chans %u ctl %08x %08x %08x %08x mat %08x amb %08x; texgens %u info %08x\n",
             g_gx.bp[0x40], g_gx.bp[0x41], g_gx.bp[0x43], g_gx.bp[0xF3], g_gx.xf[0x1009], g_gx.xf[0x100E], g_gx.xf[0x100F],
             g_gx.xf[0x1010], g_gx.xf[0x1011], g_gx.xf[0x100C], g_gx.xf[0x100A], g_gx.xf[0x103F], g_gx.xf[0x1040]);
    for (u32 s = 0; s < stages && s < 4; s++) {
        u32 tr = g_gx.bp[0x28u + s / 2u] >> (s & 1u ? 12 : 0) & 0xFFFu, map = tr & 7u, m = map < 4 ? 0x80u + map : 0xA0u + map - 4u;
        port_log("  stage %u: cc %06x ac %06x order %03x ksel %06x; map %u img0 %06x addr %08x tlut %06x mode0 %06x\n", s,
                 g_gx.bp[0xC0u + 2u * s], g_gx.bp[0xC1u + 2u * s], tr, g_gx.bp[0xF6u + s / 2u], map, g_gx.bp[m + 8u],
                 (g_gx.bp[m + 0x14u] & 0xFFFFFFu) << 5, g_gx.bp[m + 0x18u], g_gx.bp[m]);
    }
    port_log("  BP writes: 0x41 %u, 0x42 %u (%06x), 0x43 %u, 0xfe %u\n", gx_bp_count(0x41), gx_bp_count(0x42), g_gx.bp[0x42], gx_bp_count(0x43),
             gx_bp_count(0xFE));
    {
        u32 m = (count ? in[0].pnmtx : 0u) * 4u;
        port_log("  pos matrix %u: %g %g %g %g / %g %g %g %g / %g %g %g %g (%08x %08x %08x)\n", m / 4u, gx_xf_f(m), gx_xf_f(m + 1),
                 gx_xf_f(m + 2), gx_xf_f(m + 3), gx_xf_f(m + 4), gx_xf_f(m + 5), gx_xf_f(m + 6), gx_xf_f(m + 7), gx_xf_f(m + 8),
                 gx_xf_f(m + 9), gx_xf_f(m + 10), gx_xf_f(m + 11), g_gx.xf[m], g_gx.xf[m + 1], g_gx.xf[m + 3]);
    }
    port_log("  regs %06x %06x %06x %06x kon %06x %06x\n", g_gx.tev_reg[0], g_gx.tev_reg[1], g_gx.tev_reg[2], g_gx.tev_reg[3],
             g_gx.tev_kon[0], g_gx.tev_kon[1]);
    for (u32 i = 0; i < count && i < 4u; i++)
        port_log("  v%u: in %g %g %g col %02x%02x%02x%02x tex %g %g mtx %u -> %g %g %g %g col %02x%02x%02x%02x uv %g %g\n", i,
                 in[i].pos[0], in[i].pos[1], in[i].pos[2], in[i].col[0][0], in[i].col[0][1], in[i].col[0][2], in[i].col[0][3],
                 in[i].tex[0][0], in[i].tex[0][1], in[i].pnmtx, out[i].pos[0], out[i].pos[1], out[i].pos[2], out[i].pos[3],
                 out[i].col[0][0], out[i].col[0][1], out[i].col[0][2], out[i].col[0][3], out[i].uv[0][0], out[i].uv[0][1]);
}
