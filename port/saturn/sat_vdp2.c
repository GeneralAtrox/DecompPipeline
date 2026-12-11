/* VDP2: composes the picture from the scroll planes NBG0..NBG3, the VDP1 sprite layer and the back screen into
 * sat_frame (0x00RRGGBB). Per pixel each layer gives a colour and a priority; the highest priority wins, and a layer
 * with colour calculation on blends with the one under it (by its ratio, or added: CCMD). Cell and bitmap planes, 1- and 2-word pattern names, the
 * colour modes, scroll and zoom, colour offset, RBG0 (rotation parameter A, sat_vdp2_rot.c), windows and line scroll
 * (sat_vdp2_win.c); wider than the screen (sat_wide.c; a bitmap plane over the screen alone). Not yet: RBG1, rotation parameter B, vertical cell scroll, the sprite window, mosaic.
 *
 * Nearest existing: pvr/ (PowerVR) - a different chip; nothing Saturn-side to extend. */
#include <stdio.h>
#include <string.h>
#include <stdlib.h>
#include "sat.h"
#include "sat_sys.h"
#include "sat_vdp.h"
#include "sat_vdp2_name.h"
#include "work_count.h"
#include "bands.h"
#include "sat_gpu.h"
#include "sat_fcap.h"

u32 sat_frame[SAT_MAX_W * SAT_MAX_H];
u32 sat_frame_w = 320, sat_frame_h = 224;
u32 sat_layer_mask = 0xffffffffu; /* --layers HEX: bit 0 the sprite layer, bits 1..4 NBG0..NBG3, bit 5 RBG0 (a test aid: which layer draws what) */

enum { L_SPR, L_NBG0, L_NBG1, L_NBG2, L_NBG3, L_RBG0, L_BACK, NLAYERS };

typedef SatPlane Nbg;
static Nbg g_n[5]; /* NBG0..NBG3, RBG0 */
u32 sat_v2_hist[2048]; /* NBG1 colour indexes drawn (a test aid; sat_vdp2_win.c reports them) */
static u32 g_spctl, g_ccctl, g_clofen, g_clofsl, g_ramctl, g_tvmd;
static int g_off[2][3]; /* colour offsets A and B: r, g, b */
u32 sat_cram[2048], sat_cram_mask; /* colour memory as RGB, made once a frame: it cannot change while the picture is composed */
static u8 g_cram_msb[2048];          /* and each colour's MSB (a sprite's colour calculation condition 3 reads it) */
/* each band of the picture's own scratch (bands.h): the name last read from a layer's map, so the rest of that cell's
 * dots need not read it again; RBG0's line; the NBG1 colour indexes it drew */
typedef struct {
    struct { u32 key, charnum, pal, sf, tag; int hf, vf; } cell[5];
    u32 lt; /* the last dot read's cell: clearer text's tag for it (sat_text_v2.c), 0 not lettering */
    SatRotLine rot;
    u32 hist[2048], rx[SAT_MAX_W], ry[SAT_MAX_W]; /* and RBG0's map dots on the line */
    u8 rok[SAT_MAX_W];
} Band;
static Band g_band[BANDS_MAX];
static u32 g_w, g_h, g_bklines, g_ww, g_ox; /* the screen's size and back screen mode, for the bands; the picture's width, the screen's x in it */
static u32 *g_out = sat_frame, g_tpx[SAT_MAX_W * SAT_MAX_H], g_tw2[SAT_MAX_W * SAT_MAX_H], g_ppics, g_pchk, g_pbad, g_pbad_dots; /* rows()' picture; part()'s */
static u16 g_xa[SAT_MAX_H], g_xb[SAT_MAX_H]; /* part(): per line the dots Clearer text reads, [xa, xb) */
static int g_part;
static unsigned long long g_pdots, g_pcdots;
static int g_act[5], g_nact, g_pan, g_gpu; /* the planes that can show (on, a priority, not masked), in layer order; the panel (sat_panel.c); the GPU places the sprite (sat_v2g.c) */

static u32 R(u32 o) { return ((u32)sat_v2_reg[o] << 8) | sat_v2_reg[o + 1]; }
static u32 vb(u32 a) { return sat_v2_vram[a & 0x7ffffu]; }
static u32 vw(u32 a) { return (vb(a) << 8) | vb(a + 1u); }
static u32 vl(u32 a) { return (vw(a) << 16) | vw(a + 2u); }

static void cram_load(void)
{
    u32 mode = (g_ramctl >> 12) & 3u, n = mode == 1u ? 2048u : 1024u;
    sat_cram_mask = n - 1u;
    for (u32 i = 0; i < n; i++) {
        if (mode == 2u) {
            u32 o = i * 4u, w = ((u32)sat_v2_cram[o] << 24) | ((u32)sat_v2_cram[o + 1] << 16) | ((u32)sat_v2_cram[o + 2] << 8) | sat_v2_cram[o + 3];
            sat_cram[i] = ((w & 0xffu) << 16) | (w & 0xff00u) | ((w >> 16) & 0xffu);
            g_cram_msb[i] = (u8)(w >> 31);
        } else {
            u32 c = ((u32)sat_v2_cram[i * 2u] << 8) | sat_v2_cram[i * 2u + 1u];
            sat_cram[i] = sat_rgb555(c);
            g_cram_msb[i] = (u8)(c >> 15);
        }
    }
}

/* the sprite layer's registers, read once a frame */
static int g_v2on; /* clearer text found lettering in the planes for this picture (sat_text_v2.c) */
static const u8 *g_spr_fb, *g_spr_src; static const u16 *g_tmask; /* clearer text (sat_text.c): the layer shown, the one with the lettering, its dots */
static u32 g_spr_sh = 9u, g_spr_ox, g_spr_mask = 0x3ffffu; /* its row shift, x offset and mask: a wide twin's (sat_wide.c) */
static int g_spr_prio[8], g_spr_ratio[8];
static u32 g_spr_craoff;

static void spr_setup(void)
{
    g_spr_fb = sat_wide_spr(sat_v1_display_fb(), &g_spr_sh, &g_spr_ox, &g_spr_mask);
    g_spr_craoff = ((R(0xe6) >> 4) & 7u) * 256u;
    for (u32 i = 0; i < 8u; i++) g_spr_prio[i] = (int)((R(0xf0 + (i & 6u)) >> (8 * (i & 1u))) & 7u), g_spr_ratio[i] = (int)((R(0x100 + (i & 6u)) >> (8 * (i & 1u))) & 31u);
}

#include "sat_vdp2_plane.h"

/* a plane's dot's priority and colour calculation, with the special functions (SFPRMD, SFCCMD) applied: per character the
 * priority's LSB is the name's SPR bit and the calculation only where its SCC bit is set; per dot only where the dot's
 * code is also one the special code names; by MSB only where the colour's MSB is set. 0: the dot does not show */
static __inline int nbg_prio(const Nbg *g, u32 sf, int *cce)
{
    int p = g->prio;
    *cce = g->ccen;
    if (g->sfpr == 1) p = (p & 6) | (int)(sf & 1u);
    else if (g->sfpr == 2) p = (p & 6) | (int)((sf & 1u) && (sf & 4u));
    if (*cce && g->sfcc) *cce = g->sfcc == 1 ? (int)(sf >> 1 & 1u) : g->sfcc == 2 ? (int)((sf & 2u) && (sf & 4u)) : (int)(sf >> 3 & 1u);
    return p;
}

static u32 spr_word(u32 x, u32 y) { u32 o = (((y << g_spr_sh) + x + g_spr_ox) * 2u) & g_spr_mask; return (u32)g_spr_fb[o] << 8 | g_spr_fb[o + 1]; }
/* the sprite layer at (x, y): 1 with colour and priority when a VDP1 pixel is there */
/* a sprite framebuffer word's priority, colour calculation and dot code, by the sprite data type (SPCTL) */
static __inline void spr_split(u32 w, u32 type, u32 *ppr, u32 *pcc, u32 *pdc)
{
    u32 pr, cc, dc;
    switch (type) { /* the VDP2 manual's sprite data types: in 2..7 bit 15 is the shadow / sprite window bit, not priority */
    case 0: pr = w >> 14; cc = (w >> 11) & 7u; dc = w & 0x7ffu; break;
    case 1: pr = w >> 13; cc = (w >> 11) & 3u; dc = w & 0x7ffu; break;
    case 2: pr = (w >> 14) & 1u; cc = (w >> 11) & 7u; dc = w & 0x7ffu; break;
    case 3: pr = (w >> 13) & 3u; cc = (w >> 11) & 3u; dc = w & 0x7ffu; break;
    case 4: pr = (w >> 13) & 3u; cc = (w >> 10) & 7u; dc = w & 0x3ffu; break;
    case 5: pr = (w >> 12) & 7u; cc = (w >> 11) & 1u; dc = w & 0x7ffu; break;
    case 6: pr = (w >> 12) & 7u; cc = (w >> 10) & 3u; dc = w & 0x3ffu; break;
    case 7: pr = (w >> 12) & 7u; cc = (w >> 9) & 7u; dc = w & 0x1ffu; break;
    default: {
        static const u8 dot[8] = {0x7f, 0x3f, 0x3f, 0x3f, 0xff, 0xff, 0xff, 0xff};
        if (!sat_v1g_replay) { pr = (w >> 7) & 1u, cc = 0u, dc = w & 0x7fu; break; }
        pr = type == 11u || type == 15u ? 0u : type == 10u || type == 14u ? (w >> 6) & 3u : (w >> 7) & 1u;
        cc = type == 11u || type == 15u ? (w >> 6) & 3u : type == 9u || type == 13u ? (w >> 6) & 1u : 0u;
        dc = w & dot[type & 7u];
        break;
    }
    }
    *ppr = pr, *pcc = cc, *pdc = dc;
}
/* the colour a VDP1 framebuffer word shows as on the sprite layer (the last compose's registers and colours), 0 none */
int sat_v2_word_rgb(u32 w, u32 *rgb)
{
    u32 pr, cc, dc;
    if ((!sat_v1g_replay || (g_spctl & 15u) < 8u) && (g_spctl & 0x20u) && (w & 0x8000u)) return *rgb = sat_rgb555(w), 1;
    spr_split(w, g_spctl & 15u, &pr, &cc, &dc);
    return dc ? (*rgb = sat_cram_rgb(dc + g_spr_craoff), 1) : 0;
}
static int spr_dot(const u8 *fb, u32 x, u32 y, u32 *rgb, int *prio, int *ccen, int *ratio)
{
    u32 o = (((y << g_spr_sh) + x + g_spr_ox) * 2u) & g_spr_mask;
    u32 w = sat_replay_v1_bytes() ? sat_replay_sprite_word(fb, g_w, x, y) : (u32)fb[o] << 8 | fb[o + 1];
    u32 type = g_spctl & 15u, pr, cc, dc, code, msb;
    if ((!sat_v1g_replay || type < 8u) && (g_spctl & 0x20u) && (w & 0x8000u)) { /* RGB data */
        *rgb = sat_rgb555(w);
        pr = 0;
        cc = 0;
        msb = 1u;
    } else {
        spr_split(w, type, &pr, &cc, &dc);
        if (dc == 0) return 0;
        *rgb = sat_cram_rgb(dc + g_spr_craoff);
        msb = g_cram_msb[(dc + g_spr_craoff) & sat_cram_mask];
    }
    code = pr;
    *prio = g_spr_prio[code & 7u];
    *ccen = 0;
    *ratio = 0;
    if (g_ccctl & 0x40u) { /* CCCTL's SPCCEN (bit 8 is CCMD); SPCCCS compares the priority number with SPCCN; CC bits: the ratio */
        int n = (int)((g_spctl >> 8) & 7u), mode = (int)((g_spctl >> 12) & 3u), p = *prio;
        int ok = mode == 0 ? p <= n : mode == 1 ? p == n : mode == 2 ? p >= n : msb != 0; /* 3: the colour's MSB (an RGB dot's is 1) */
        *ccen = ok;
        *ratio = g_spr_ratio[cc & 7u];
    }
    return 1;
}
static u32 blend(u32 a, u32 b, int ratio) /* a over b, a's weight (31 - ratio) / 32 */
{ u32 out = 0; for (int s = 0; s <= 16; s += 8) out |= ((((a >> s) & 0xffu) * (u32)(31 - ratio) + ((b >> s) & 0xffu) * (u32)(ratio + 1)) / 32u) << s; return out; }
static u32 add_sat(u32 a, u32 b) /* CCCTL's CCMD: a plus b, each channel held at 255 */
{ u32 out = 0; for (int s = 0; s <= 16; s += 8) { u32 v = ((a >> s) & 0xffu) + ((b >> s) & 0xffu); out |= (v > 255u ? 255u : v) << s; } return out; }
static u32 offset_color(u32 c, int sel)
{ u32 out = 0; for (int i = 0; i < 3; i++) { int s = 16 - 8 * i, v = (int)((c >> s) & 0xffu) + g_off[sel][i]; out |= (u32)(v < 0 ? 0 : v > 255 ? 255 : v) << s; } return out; }

/* the top two layers at a dot, as they come in layer order: a later one wins only with a higher priority */
typedef struct { int best, second, pb, ps, cce, rat; u32 cb, cs; } Top;
static __inline void top(Top *t, int l, int p, u32 c, int cce, int rat)
{
    if (t->best < 0 || p > t->pb) t->second = t->best, t->ps = t->pb, t->cs = t->cb, t->best = l, t->pb = p, t->cb = c, t->cce = cce, t->rat = rat;
    else if (t->second < 0 || p > t->ps) t->second = l, t->ps = p, t->cs = c;
}
static u32 pick(const Top *t, u32 back) /* the dot's colour: the top layer's, its colour calculation with the second, the offset */
{
    u32 rgb = t->best < 0 ? back : !t->cce ? t->cb : (g_ccctl & 0x100u) ? add_sat(t->cb, t->second >= 0 ? t->cs : back) : blend(t->cb, t->second >= 0 ? t->cs : back, t->rat);
    int l = t->best < 0 ? 5 : t->best == L_SPR ? 6 : t->best - 1;
    return (g_clofen >> l) & 1u ? offset_color(rgb, (int)((g_clofsl >> l) & 1u)) : rgb;
}

static void load_offsets(void)
{
    for (int k = 0; k < 6; k++) g_off[k / 3][k % 3] = (int)(R(0x114u + 6u * (u32)(k / 3) + 2u * (u32)(k % 3)) & 0x1ffu) ^ 0x100, g_off[k / 3][k % 3] -= 0x100;
}

/* the GPU's compose (sat_gpu.h): the colour without a sprite, the top plane's (the back screen's), the word that places the sprite */
static void gpu_put(u32 i, u32 rgb, const Top *t, u32 back, int sa)
{
    u32 *s = sat_v2g_stk + i * 4u, n1 = t->best >= 0 ? (u32)t->best - 1u : 0u;
    s[0] = rgb, s[1] = t->best >= 0 ? t->cb : back, s[3] = (u32)(t->best + 1) | (u32)(t->second + 1) << 3;
    s[2] = (t->best >= 0 ? (u32)t->pb : 0u) | (t->second >= 0 ? (u32)t->ps << 3 : 0u) | (u32)t->cce << 6 | (u32)t->rat << 7 | ((g_clofen >> n1) & 1u) << 12 | ((g_clofsl >> n1) & 1u) << 13 | (u32)sa << 14;
}

/* the rows of one band (bands.h) of the picture, with that band's scratch. Per line: the layers that can show there
 * (a window hiding one along the whole line drops it) and RBG0's map dots; per dot the top two layers */
static void rows(void *ctx, unsigned band, unsigned bands)
{
    Band *b = &g_band[band];
    u32 w = g_w, h = g_h, bklines = g_bklines, y1 = h * (band + 1u) / bands, x0 = 0u - g_ox;
    (void)ctx;
    for (int n = 0; n < 5; n++) b->cell[n].key = 0xffffffffu;
    b->rot.line = 0xffffffffu;
    memset(b->hist, 0, sizeof b->hist);
    for (u32 y = h * band / bands; y < y1; y++) {
        u32 back = ((R(0xac) & 7u) << 16 | R(0xae)) * 2u, *out = g_out + y * g_ww, xa = g_part ? g_xa[y] : 0u, xe = g_part ? g_xb[y] : g_ww;
        int act[5], each[6], na = 0, spr;
        SatWinLine wl;
        if (xa >= xe) continue; /* part(): no lettering on this line */
        back = sat_rgb555(vw(back + (bklines ? sat_replay_v2_line(y) * 2u : 0u)));
        sat_win_line(&wl, y, g_n);
        spr = (sat_layer_mask & 1u) && !sat_win_span(&wl, 0, x0, g_ww, &each[5]);
        for (int i = 0; i < g_nact; i++)
            if (!sat_win_span(&wl, g_act[i] + 1, x0, g_ww, &each[na]) && (g_act[i] < 4 || sat_rbg0_row(&b->rot, sat_replay_v2_line(y), x0, g_ww, b->rx, b->ry, b->rok))) act[na++] = g_act[i];
        for (u32 wx = xa, x = xa - g_ox; wx < xe; wx++, x++) { /* x: the screen's, before it when widened */
            Top t = {-1, -1, 0, 0, 0, 0, 0u, 0u}, tw = t; /* tw: with the lettering, at a dot clearer text took it from */
            u32 rgb, sf, spx = w > 512u && !sat_replay_v1_bytes() ? x / 2u : x, mk = 0, lt = 0, id;
            int pr, cce, rat, np, ncc, sa = spr && !(each[5] && sat_win_hide(&wl, 0, x));
            if (sa && !g_gpu) { /* with g_gpu the GPU places the sprite (sat_v2g.c) */
                if (spr_dot(g_spr_fb, spx, y, &rgb, &pr, &cce, &rat) && pr) top(&t, L_SPR, pr, rgb, cce, rat);
                if (g_tmask && (mk = g_tmask[((((y << g_spr_sh) + spx + g_spr_ox) * 2u) & g_spr_mask) >> 1]) != 0) {
                    if (spr_dot(g_spr_src, spx, y, &rgb, &pr, &cce, &rat) && pr) top(&tw, L_SPR, pr, rgb, cce, rat);
                } else if (g_v2on) tw = t;
            }
            for (int i = 0; i < na; i++) {
                int n = act[i];
                const Nbg *g = &g_n[n];
                u32 sx = (wl.scx[n] + x * wl.zx[n]) >> 8, sy = wl.scy[n] >> 8;
                if (each[i] && sat_win_hide(&wl, n + 1, x)) continue;
                if (n < 4 && g->bitmap && x >= w) continue; /* widened: an NBG bitmap shows over the screen alone (sat_wide.c); RBG0 carries on */
                if (n == 4 && !(b->rok[wx] && (sx = b->rx[wx], sy = b->ry[wx], 1))) continue; /* RBG0: its map dot, or none */
                if (nbg_dot(b, g, sx, sy, &rgb, &sf) && (np = nbg_prio(g, sf, &ncc)) > 0) {
                    if (g_v2on && b->lt && (id = sat_text_v2_map[y * g_ww + wx]) != 0 && sat_text_v2_layer[id] == (u8)n) { /* a plane's lettering: with it only */
                        top(&tw, L_NBG0 + n, np, rgb, ncc, g->ccratio), lt = 1;
                        continue;
                    }
                    top(&t, L_NBG0 + n, np, rgb, ncc, g->ccratio);
                    if (mk || g_v2on) top(&tw, L_NBG0 + n, np, rgb, ncc, g->ccratio);
                }
            }
            rgb = pick(&t, back);
            if (g_tmask || g_v2on) sat_text_with[y * g_ww + wx] = mk || lt ? pick(&tw, back) : rgb;
            if (g_pan) /* the menu panel: what is under it, marked for the presenter (sat_panel.c) */
                rgb = sat_panel_dot(spr_word, w > 512u ? x / 2u : x, y, rgb, t.best == L_SPR ? t.pb : -1, t.best == L_SPR ? (t.second >= 0 ? t.ps : -1) : t.best >= 0 ? t.pb : -1, t.best == L_SPR && t.second >= 0 ? t.cs : back, wx ? out[wx - 1] : 0u);
            out[wx] = rgb;
            if (g_gpu) gpu_put(y * g_ww + wx, rgb, &t, back, sa);
        }
    }
}

/* Clearer text's dots (its items' boxes, sat_text_spans) composed by rows() alone, into g_tpx and sat_text_with. With the
 * planes on the GPU the picture comes into sat_frame a blank late (sat_v2p.c), so Clearer text reads these and nothing
 * waits for the GPU. With --vdp2 check they are made after the whole picture too, and compared with it. */
static u32 part(void)
{
    u32 d = sat_text_spans(g_xa, g_xb, g_ww, g_h, g_ox);
    if (d) {
        g_out = g_tpx, g_part = 1, g_gpu = 0;
        bands_run(rows, NULL);
        g_out = sat_frame, g_part = 0;
    }
    return d;
}

static u32 *text_dots(int how, u32 h)
{
    u32 n = g_ww * h, d, bad = 0;
    if (!(how & 2) || !(g_tmask || g_v2on) || sat_v2g_v1()) return sat_frame;
    if (!(how & 4)) {
        g_pdots += part(), g_ppics++;
        return g_tpx;
    }
    memcpy(g_tw2, sat_text_with, (size_t)n * 4u);
    d = part();
    for (u32 y = 0; d && y < h; y++)
        for (u32 x = g_xa[y], i = y * g_ww + x; x < g_xb[y]; x++, i++) bad += g_tpx[i] != sat_frame[i] || sat_text_with[i] != g_tw2[i];
    memcpy(sat_text_with, g_tw2, (size_t)n * 4u);
    g_pchk++, g_pcdots += d, g_pbad += bad != 0, g_pbad_dots += bad;
    return sat_frame;
}

void sat_v2_part_report(void)
{
    if (g_ppics)
        port_log("vdp2 planes: Clearer text's lettering in %u pictures composed on the GPU: its dots made by the CPU (%.0f a picture), not read back\n", g_ppics,
                 (double)g_pdots / g_ppics);
    if (g_pchk)
        port_log("vdp2 check: Clearer text's dots made by the CPU alone in %u pictures (%llu dots), %u differ from the whole picture's (%u dots)\n", g_pchk, g_pcdots,
                 g_pbad, g_pbad_dots);
}

void sat_compose(void)
{
    work_add(WC_COMPOSES, 1);
    u32 hres, vres, w, h;
    g_tvmd = R(0);
    g_ccctl = R(0xec);
    g_spctl = R(0xe0);
    g_ramctl = R(0x0e);
    g_clofen = R(0x110);
    g_clofsl = R(0x112);
    hres = g_tvmd & 7u;
    vres = (g_tvmd >> 4) & 3u;
    w = (hres & 2u ? 640u : 320u) + ((hres & 1u) ? (hres & 2u ? 64u : 32u) : 0u);
    h = vres == 0 ? 224u : vres == 1 ? 240u : 256u;
    sat_frame_w = g_ww = sat_wide_width(w), g_ox = (g_ww - w) / 2u;
    sat_frame_h = h;
    int how = sat_v2g_begin(sat_v1_display_fb(), w); /* 1 the GPU places the sprite (sat_v2g.c); 2 it composes the planes too (sat_v2p.c), 6 checked */
    if (!(g_tvmd & 0x8000u)) {
        memset(sat_frame, 0, g_ww * h * sizeof(u32)), sat_text_frame(NULL, 0, 0, 0);
        if (g_fcap_on) sat_fcap_v2(g_ww, h);
        return;
    }
    for (int i = 0; i < 5; i++) nbg_setup(i);
    for (int n = g_nact = 0; n < 5; n++)
        if (g_n[n].on && g_n[n].prio && ((sat_layer_mask >> (n + 1)) & 1u)) g_act[g_nact++] = n;
    load_offsets();
    sat_win_setup();
    if (sat_vwatch_lo == 0x25f80000u && sat_vblank_count() == sat_vwatch_vb) sat_v2_dump_regs();
    g_w = w;
    g_h = h, g_pan = sat_panel_frame();
    g_bklines = (R(0xac) & 0x8000u) ? 1u : 0u; /* BKCLMD; TVMD bit 8 is the border's mode, not this */
    g_spr_src = g_spr_fb, g_spr_fb = sat_text_spr(g_spr_src, &g_tmask, w);
    g_v2on = sat_text_v2_scan(g_n, g_act, g_nact, w, h, g_ww, g_ox);
    SatV2gFrame f = {sat_cram, sat_cram_mask, g_cram_msb, g_spctl, g_ccctl, g_spr_craoff, g_clofen, g_clofsl, w, h, g_ww, g_ox, g_spr_prio, g_spr_ratio, {{0}},
                     g_n, g_act, g_nact, g_bklines, g_spr_fb, g_spr_src, g_tmask, g_spr_sh, g_spr_ox, g_spr_mask, g_v2on};
    memcpy(f.off, g_off, sizeof f.off);
    if (how & 4) g_gpu = 1, bands_run(rows, NULL); /* --vdp2 check: the CPU's stack first, to compare the GPU's with */
    if (how != 2) { /* the CPU's planes (with the sprite, or for the GPU to place it: how 1) */
        g_gpu = how == 1, bands_run(rows, NULL);
        memset(sat_v2_hist, 0, sizeof sat_v2_hist);
        for (unsigned b = 0; b < bands_count(); b++)
            for (u32 i = 0; i < 2048u; i++) sat_v2_hist[i] += g_band[b].hist[i];
    }
    if (how == 1) sat_v2g_end(&f);
    if (how & 2) sat_v2p_draw(&f, how);
    sat_text_frame(text_dots(how, h), g_ww, h, g_ox); /* clearer text's pictures over this one */
    sat_v2g_frame(how, g_ww, h, g_ox); /* the game's drawing over the picture (sat_hooks.h frame; sat_v2g.c watches it) */
    if (g_fcap_on) sat_fcap_v2(g_ww, h); /* the frame capture's pass 1 (sat_fcap_v2.c) */
}

/* after a compose, for a kit screen (sat_screen.c): plane n's registers (NBG0..NBG3, RBG0); the sprite layer at a dot */
const SatPlane *sat_v2_plane(int n) { return &g_n[n]; }
int sat_v2_sprite(u32 x, u32 y, u32 *rgb) { int pr, cc, ratio; return spr_dot(g_spr_fb, x, y, rgb, &pr, &cc, &ratio); }
