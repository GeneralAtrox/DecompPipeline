/* sat_fcap_v2.c: pass 1 of the Saturn's frame capture records (sat_fcap.c has the head): after sat_compose, a "draw" for
 * each VDP2 layer that can show, a "skip" for each layer or VDP2 feature on that does not show or the composer does not
 * draw yet (sat_vdp2.c's and sat_vdp2_win.c's heads list them), the "copy" of the picture as pass_001.png, the "present".
 *
 * Nearest existing: sat_fcap.c - pass 0 (VDP1's list), split off at the kit's file size. */
#include <stdio.h>
#include <string.h>
#include "sat.h"
#include "sat_vdp.h"
#include "sat_fcap.h"
#include "sat_gpu.h"

static u32 R2(u32 o) { return ((u32)sat_v2_reg[o] << 8) | sat_v2_reg[o + 1]; }

/* a layer's colour calculation and offset as the record's blend: its ratio or the add mode, offset A or B */
static void blend(char *out, size_t cap, int ccen, int ratio, int layer_bit)
{
    u32 ccctl = R2(0xec), clofen = R2(0x110), clofsl = R2(0x112);
    const char *off = (clofen >> layer_bit) & 1u ? ((clofsl >> layer_bit) & 1u ? "+offset_b" : "+offset_a") : "";
    if (!ccen) sprintf_s(out, cap, "none%s", off);
    else if (ccctl & 0x100u) sprintf_s(out, cap, "cc_add%s", off);
    else if (ratio < 0) sprintf_s(out, cap, "cc_ratio_per_dot%s", off); /* the sprite's: its dots' CC bits pick the ratio */
    else sprintf_s(out, cap, "cc_ratio_%d%s", ratio, off);
}

static void skip(const char *what, const char *why) { fcap_rec("\"k\":\"skip\",\"pass_id\":1,\"prim\":\"%s\",\"why\":\"%s\"", what, why); }

void sat_fcap_v2(u32 ww, u32 h)
{
    static const char *names[5] = {"NBG0", "NBG1", "NBG2", "NBG3", "RBG0"};
    static const u8 wreg[6] = {0xd4, 0xd1, 0xd0, 0xd3, 0xd2, 0xd5}; /* sat_vdp2_win.c's: each layer's window control byte */
    u32 tvmd = R2(0), spctl = R2(0xe0), bk = ((R2(0xac) & 7u) << 16 | R2(0xae)) * 2u;
    char bl[64], st[256];
    int png;
    if (!g_fcap_on) return;
    if (!(tvmd & 0x8000u)) skip("ALL", "TVMD's DISP is off: the picture is black");
    else {
        for (int n = 0; n < 5; n++) {
            const SatPlane *g = sat_v2_plane(n);
            u32 wc = sat_v2_reg[wreg[n + 1]] & 0xbfu;
            if (!g->on) continue;
            if (!g->prio) {
                skip(names[n], "priority 0: not shown");
                continue;
            }
            blend(bl, sizeof bl, g->ccen, g->ccratio, n);
            fcap_rec("\"k\":\"draw\",\"pass_id\":1,\"prim\":\"%s\",\"vtx_count\":4,\"target\":\"vdp2_frame\",\"viewport\":[0,0,%u,%u],\"scissor\":\"%s%02x\","
                     "\"blend\":\"%s\",\"depth\":%d,\"alpha_test\":\"%s\",\"cull\":\"none\",\"prog_hash\":\"%02x%02x%02x%02x\",\"textures\":[{\"kind\":\"%s\","
                     "\"cc\":%d,\"charpx\":%d,\"pn1w\":%d,\"map0\":%u,\"bmbase\":%u,\"craoff\":%d}],\"scroll\":[%u,%u],\"zoom\":[%u,%u],\"bbox_px\":[0,0,%u,%u],\"nan_inf\":0",
                     names[n], ww, h, (wc & 0x2au) ? "window_" : "none", (wc & 0x2au) ? wc : 0u, bl, g->prio, g->tpon ? "none" : "zero_transparent",
                     (u32)g->cc, (u32)(g->bitmap | g->pn1w << 1 | g->cnsm << 2), (u32)g->charpx, (u32)(g->sfpr | g->sfcc << 2), g->bitmap ? "bitmap" : "cell",
                     g->cc, g->charpx, g->pn1w, g->map[0], g->bmbase, g->craoff, g->scx >> 8, g->scy >> 8, g->zx, g->zy, ww - 1u, h - 1u);
        }
        blend(bl, sizeof bl, (R2(0xec) >> 6) & 1u, -1, 6);
        fcap_rec("\"k\":\"draw\",\"pass_id\":1,\"prim\":\"SPRITE\",\"vtx_count\":4,\"target\":\"vdp2_frame\",\"viewport\":[0,0,%u,%u],\"scissor\":\"%s\","
                 "\"blend\":\"%s\",\"depth\":\"%u,%u,%u,%u,%u,%u,%u,%u\",\"alpha_test\":\"dot_code_0\",\"cull\":\"none\",\"prog_hash\":\"%04x\",\"textures\":[\"vdp1_fb\"],"
                 "\"bbox_px\":[0,0,%u,%u],\"nan_inf\":0",
                 ww, h, (sat_v2_reg[0xd4] & 0x2au) ? "window" : "none", bl, R2(0xf0) & 7u, R2(0xf0) >> 8 & 7u, R2(0xf2) & 7u, R2(0xf2) >> 8 & 7u, R2(0xf4) & 7u,
                 R2(0xf4) >> 8 & 7u, R2(0xf6) & 7u, R2(0xf6) >> 8 & 7u, spctl, ww - 1u, h - 1u);
        blend(bl, sizeof bl, 0, 0, 5);
        fcap_rec("\"k\":\"draw\",\"pass_id\":1,\"prim\":\"BACK\",\"vtx_count\":4,\"target\":\"vdp2_frame\",\"viewport\":[0,0,%u,%u],\"scissor\":\"none\",\"blend\":\"%s\","
                 "\"depth\":0,\"alpha_test\":\"none\",\"cull\":\"none\",\"prog_hash\":\"%04x\",\"textures\":[{\"addr\":%u,\"per_line\":%u}],\"bbox_px\":[0,0,%u,%u],\"nan_inf\":0",
                 ww, h, bl, R2(0xac) >> 15, bk, R2(0xac) >> 15, ww - 1u, h - 1u);
        if (R2(0x20) & 0x20u) skip("RBG1", "RBG1 is not composed yet");
        if ((R2(0x20) & 0x10u) && (R2(0xb0) & 3u)) skip("RBG0", "rotation parameter B is not composed yet");
        if ((R2(0x9a) & 0x101u) && (R2(0x20) & 3u)) skip("NBG0", "vertical cell scroll is not composed yet");
        if (spctl & 0x10u) skip("SPRITE", "the sprite window is not composed yet");
        if (R2(0x22) & 0x1fu) skip("ALL", "mosaic is not composed yet");
        if (R2(0xe8) & 0x3fu) skip("LNCL", "the line colour screen is not composed yet");
        if (R2(0xe2) & 0x13fu) skip("ALL", "shadow (SDCTL) is not composed yet");
        if (!sat_v1g_replay && ((tvmd >> 6) & 3u) == 3u) skip("ALL", "double-density interlace is not composed yet");
    }
    for (u32 y = 0; y < h; y++)
        for (u32 x = 0; x < ww; x++) {
            u32 c = sat_frame[y * ww + x];
            u8 *p = sat_fcap_rgba + (y * ww + x) * 4u;
            p[0] = (u8)(c >> 16), p[1] = (u8)(c >> 8), p[2] = (u8)c, p[3] = 255;
        }
    png = fcap_png("pass_001", ww, h, sat_fcap_rgba, ww * 4u);
    sat_fcap_stats(st, sizeof st, sat_fcap_rgba, ww, h);
    fcap_rec("\"k\":\"copy\",\"pass_id\":1,\"kind\":\"present\",\"src\":\"vdp2_frame\",\"src_box\":[0,0,%u,%u],\"dst_png\":\"%s\",%s", ww, h, png ? "pass_001.png" : "", st);
    fcap_rec("\"k\":\"present\",\"pass_id\":1,\"width\":%u,\"height\":%u", ww, h);
}
