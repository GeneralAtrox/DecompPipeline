/* VDP1's commands as the GPU's records (sat_v1g.c draws them with sat_gpu_hlsl.c's ps_v1): the list is walked by
 * sat_vdp1_list.c as for the CPU, and each command is decoded as sat_vdp1.c's draw_cmd decodes it, with the clip and
 * local-coordinate state at that point. A quad's corners go to target dots: a corner below the quad's centre (across or
 * down) to the first target dot of its Saturn dot, one above it to the last, one at it by its place in the quad, so a
 * sprite covers the target dots of the Saturn dots it covers and polygons that share Saturn vertices meet as on the chip.
 * The walk's counts come from the mapped corners. A quad that is twisted, flat, within 8 dots or with an edge of 4 dots or
 * less is marked for the shader to try every line (its binary search assumes a convex quad whose lines are long enough
 * to have a side); C:\Projects\SegaSaturn\Robopit\.work\gpu\inv_check.py checks the search against the walk.
 *
 * Nearest existing: sat_vdp1.c's draw_cmd and quad (the same decoding and counts, drawn there on the CPU). */
#include <string.h>
#include "sat.h"
#include "sat_sys.h"
#include "sat_vdp.h"
#include "sat_gpu.h"
#include "work_count.h"

typedef SatV1gRec Rec;
static int g_sysx, g_sysy, g_ux0, g_uy0, g_ux1, g_uy1, g_lx, g_ly, g_ox, g_sw1; /* the list's state, Saturn dots */

static u32 v1w(u32 a) { return ((u32)sat_v1_vram[a & 0x7fffeu] << 8) | sat_v1_vram[(a & 0x7fffeu) + 1]; }
static int sx13(u32 v) { return (int)((s32)(v << 19) >> 19); }
static int wl(int v) { return g_ox && v <= 0 ? v - g_ox : v; }
static int wr(int v) { return g_ox && v >= g_sw1 ? v + g_ox : v; }
static int iabs(int a) { return a < 0 ? -a : a; }
static int imax(int a, int b) { return a > b ? a : b; }
static int imin(int a, int b) { return a < b ? a : b; }
static int cheb(int dx, int dy) { return imax(iabs(dx), iabs(dy)); }

/* the box in target dots, clipped to the target and the clip rectangles: 0 if nothing is left */
static int clip_box(Rec *r, u32 pmod, int x0, int y0, int x1, int y1)
{
    int b[4] = {imax(x0, 0), imax(y0, 0), imin(x1, (int)sat_gpu_map.vw - 1), imin(y1, (int)sat_gpu_map.vh - 1)};
    b[2] = imin(b[2], sat_gpu_lox(r->sysx + 1) - 1), b[3] = imin(b[3], sat_gpu_loy(r->sysy + 1) - 1);
    if (((pmod >> 9) & 3u) == 2u) { /* inside the user clip only: bit 10 on, bit 9 clear */
        b[0] = imax(b[0], sat_gpu_lox(r->ux0)), b[1] = imax(b[1], sat_gpu_loy(r->uy0));
        b[2] = imin(b[2], sat_gpu_lox(r->ux1 + 1) - 1), b[3] = imin(b[3], sat_gpu_loy(r->uy1 + 1) - 1);
    }
    memcpy(r->box, b, sizeof b);
    return b[0] <= b[2] && b[1] <= b[3];
}

static Rec *start(u32 pmod, u32 colr)
{
    Rec *r = sat_v1g_rec_add();
    r->pmod = pmod, r->colr = colr;
    r->sysx = g_sysx + g_ox, r->sysy = g_sysy, r->ux0 = g_ux0 + g_ox, r->uy0 = g_uy0, r->ux1 = g_ux1 + g_ox, r->uy1 = g_uy1;
    return r;
}

/* a line at the Saturn dot, enlarged (sat_vdp1.c line: span with no texture) */
static void line_rec(u32 pmod, u32 colr, int gour, int xa, int ya, u32 ga, int xb, int yb, u32 gb)
{
    Rec *r = start(pmod, colr);
    int ca = xa + g_ox, cb = xb + g_ox;
    r->kind = 2, r->cx[0] = ca, r->cy[0] = ya, r->cx[1] = cb, r->cy[1] = yb, r->g01 = ga | gb << 16, r->flags = gour ? 4u : 0u;
    if (!clip_box(r, pmod, sat_gpu_lox(imin(ca, cb)), sat_gpu_loy(imin(ya, yb)), sat_gpu_lox(imax(ca, cb) + 1) - 1, sat_gpu_loy(imax(ya, yb) + 1) - 1)) sat_v1g_rec_drop();
}

/* the lines at the end whose line is a dots long (b at the other end) that are shorter than 6 dots: their side test is noise,
 * so the shader tries them all (a thin triangle's apex) */
static int short_lines(int a, int b, int steps, int sc)
{
    long long k;
    if (a >= 6) return 0;
    if (b <= a) return steps;
    k = (long long)(6 - a) * sc / (b - a) + 2;
    return k < steps ? (int)k : steps;
}

static int convex(const int *x, const int *y)
{
    int pos = 0, neg = 0;
    for (int k = 0; k < 4; k++) {
        long long c = (long long)(x[(k + 1) & 3] - x[k]) * (y[(k + 2) & 3] - y[(k + 1) & 3]) - (long long)(y[(k + 1) & 3] - y[k]) * (x[(k + 2) & 3] - x[(k + 1) & 3]);
        pos |= c > 0, neg |= c < 0;
    }
    return !(pos && neg);
}

/* a quad (sat_vdp1.c quad): its corners mapped to target dots, the walk's counts, and whether the shader may search */
static void quad_rec(const int *sx, const int *sy, const u32 *g, int flat, u32 pmod, u32 colr, u32 tex, int tw, int th, u32 ctrl, int gour)
{
    Rec *r = start(pmod, colr);
    int sumx = 0, sumy = 0, x[4], y[4], n, dtl, ext, mnx, mny, mxx, mxy, tiny, sliver, c0, c1, thin, s0, s1, all;
    long long o = 0;
    for (int k = 0; k < 4; k++) sumx += sx[k] + g_ox, sumy += sy[k];
    for (int k = 0; k < 4; k++) {
        int c = sx[k] + g_ox, hx = 4 * c > sumx || (4 * c == sumx && (k == 1 || k == 2)), hy = 4 * sy[k] > sumy || (4 * sy[k] == sumy && k >= 2);
        x[k] = hx ? sat_gpu_lox(c + 1) - 1 : sat_gpu_lox(c);
        y[k] = hy ? sat_gpu_loy(sy[k] + 1) - 1 : sat_gpu_loy(sy[k]);
        r->cx[k] = x[k], r->cy[k] = y[k];
    }
    n = imax(cheb(x[3] - x[0], y[3] - y[0]), cheb(x[2] - x[1], y[2] - y[1])) + 1;
    dtl = imin(cheb(x[3] - x[0], y[3] - y[0]), cheb(x[2] - x[1], y[2] - y[1]));
    r->kind = flat, r->tex = tex, r->tw = tw, r->th = th;
    r->steps = flat ? n : imax(n, th), r->sc = imax(r->steps - 1, 1), r->l0 = flat ? r->sc / 2 : 0, r->nearl = 3 * r->sc / imax(dtl, 1) + 3;
    mnx = imin(imin(x[0], x[1]), imin(x[2], x[3])), mxx = imax(imax(x[0], x[1]), imax(x[2], x[3]));
    mny = imin(imin(y[0], y[1]), imin(y[2], y[3])), mxy = imax(imax(y[0], y[1]), imax(y[2], y[3]));
    ext = imax(mxx - mnx, mxy - mny);
    if ((unsigned long long)ext * (unsigned)r->steps + (unsigned)r->sc >= 0xffffffffull || (unsigned long long)ext * (unsigned)ext >= 0xffffffffull) {
        sat_v1g_big++, sat_v1g_rec_drop(); /* the shader's 32-bit walk would overflow: a quad far larger than the screen */
        return;
    }
    for (int k = 0; k < 4; k++) o += (long long)x[k] * y[(k + 1) & 3] - (long long)x[(k + 1) & 3] * y[k];
    tiny = ext <= 8, c0 = cheb(x[1] - x[0], y[1] - y[0]), c1 = cheb(x[2] - x[3], y[2] - y[3]), sliver = imax(c0, c1) <= 4;
    thin = (o < 0 ? -o : o) <= 8ll * imax(imax(c0, c1), 1); /* under 4 dots across its lines */
    s0 = short_lines(c0, c1, r->steps, r->sc), s1 = short_lines(c1, c0, r->steps, r->sc);
    all = sliver || tiny || thin || o == 0 || !convex(x, y) || s0 + s1 >= r->steps || imax(s0, s1) > 0xffff;
    r->flags = ((ctrl >> 4) & 1u) | ((ctrl >> 4) & 2u) | (gour ? 4u : 0u) | (all ? 8u : 0u) | (o > 0 ? 16u : 0u);
    r->ends = all ? 0 : s0 | s1 << 16;
    if (!flat && !(pmod & 0x80u) && ((pmod >> 3) & 7u) != 5u) r->flags |= 64u; /* end codes on */
    r->g01 = g[0] | g[1] << 16, r->g23 = g[2] | g[3] << 16;
    if (!clip_box(r, pmod, mnx - 1, mny - 1, mxx + 1, mxy + 1)) sat_v1g_rec_drop();
}

void sat_v1g_begin(void)
{
    g_sw1 = (int)sat_wide_sw - 1, g_ox = sat_gpu_map.ox;
    const int xmax = (int)sat_replay_v1_width() - 1, ymax = (int)sat_replay_v1_height() - 1;
    g_sysx = wr(xmax), g_sysy = ymax, g_ux0 = wl(0), g_uy0 = 0, g_ux1 = wr(xmax), g_uy1 = ymax, g_lx = g_ly = 0;
}

void sat_v1g_cmd(u32 cmd, u32 ctrl)
{
    u32 comm = ctrl & 15u, pm = v1w(cmd + 4u), colr = v1w(cmd + 6u), size = v1w(cmd + 0xau), tex = (v1w(cmd + 8u) * 8u) & 0x7ffffu, g[4];
    int x[4], y[4], tw = (int)((size >> 8) & 0x3fu) * 8, th = (int)(size & 0xffu), gour = (pm & 7u) == 4u || (pm & 7u) >= 6u;
    for (int i = 0; i < 4; i++) {
        x[i] = sx13(v1w(cmd + 0x0cu + 4u * (u32)i)) + g_lx, y[i] = sx13(v1w(cmd + 0x0eu + 4u * (u32)i)) + g_ly;
        g[i] = gour ? v1w(v1w(cmd + 0x1cu) * 8u + 2u * (u32)i) : 0x8210u;
    }
    switch (comm) {
    case 8: g_ux0 = wl(sx13(v1w(cmd + 0x0c))), g_uy0 = sx13(v1w(cmd + 0x0e)), g_ux1 = wr(sx13(v1w(cmd + 0x14))), g_uy1 = sx13(v1w(cmd + 0x16)); return;
    case 9: g_sysx = wr(sx13(v1w(cmd + 0x14))), g_sysy = sx13(v1w(cmd + 0x16)); return;
    case 10: g_lx = sx13(v1w(cmd + 0x0c)), g_ly = sx13(v1w(cmd + 0x0e)); return;
    case 0: /* normal sprite: the first vertex and the texture's size */
        x[1] = x[2] = x[0] + tw - 1, x[3] = x[0], y[1] = y[0], y[2] = y[3] = y[0] + th - 1;
        break;
    case 1: { /* scaled sprite */
        u32 zp = (ctrl >> 8) & 15u;
        int xa = x[0], ya = y[0], x0, y0, x1, y1;
        if (zp == 0) {
            x0 = xa, y0 = ya, x1 = x[2], y1 = y[2];
        } else {
            int w = sx13(v1w(cmd + 0x10)), h = sx13(v1w(cmd + 0x12));
            x0 = (zp & 3u) == 1u ? xa : (zp & 3u) == 2u ? xa - w / 2 : xa - w;
            y0 = (zp >> 2) == 1u ? ya : (zp >> 2) == 2u ? ya - h / 2 : ya - h;
            x1 = x0 + w, y1 = y0 + h;
        }
        x[0] = x[3] = x0, x[1] = x[2] = x1, y[0] = y[1] = y0, y[2] = y[3] = y1;
        break;
    }
    case 2: break;
    case 4: { /* a polygon across the screen's whole width (a clear or a fade): to a wide twin's edges too (sat_vdp1.c wfill) */
        int lo = imin(imin(x[0], x[1]), imin(x[2], x[3])), hi = imax(imax(x[0], x[1]), imax(x[2], x[3]));
        for (int i = 0; g_ox && lo <= 0 && hi >= g_sw1 && i < 4; i++) x[i] = wr(wl(x[i]));
        break;
    }
    case 5: case 6: /* polyline, line */
        work_add(WC_SPRITE_COMMANDS, 1), sat_v1g_cmds++;
        line_rec(pm, colr, gour, x[0], y[0], g[0], x[1], y[1], g[1]);
        for (int i = 1; comm == 5 && i < 4; i++) line_rec(pm, colr, gour, x[i], y[i], g[i], x[(i + 1) & 3], y[(i + 1) & 3], g[(i + 1) & 3]);
        return;
    default: return;
    }
    work_add(WC_SPRITE_COMMANDS, 1), sat_v1g_cmds++;
    quad_rec(x, y, g, comm == 4, pm, colr, tex, tw, th, comm == 4 ? 0u : ctrl, gour);
}

