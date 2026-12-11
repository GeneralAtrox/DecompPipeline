/* sat_gpu_stubs.c: what sat_gpu_replay.exe's kit files call into the rest of the kit and the base for, as a replay with no
 * game has it: the video memories (sat_vdp.c's, filled from the pack), one band, no Clearer text, no menu panel, no wide
 * picture, a log to stderr, a console with the frame capture. Each is the value the kit's own file gives when its
 * feature is off, so the renderer's code runs the path every check run takes. The GPU renderer is the kit's own (linked
 * whole); what it takes from the base is sat_gpu_warp.c's.
 *
 * Nearest existing: port/saturn/none/sat_hooks_none.c - the empty game hook table for a game exe; this stands in for the
 * kit's other files, which need a game, a disc and a window. */
#include <stdarg.h>
#include <stdio.h>
#include <string.h>
#include <windows.h>
#include "sat.h"
#include "sat_sys.h"
#include "sat_vdp.h"
#include "sat_gpu.h"
#include "bands.h"
#include "work_count.h"
#include "console.h"
#include "sat_game.h"

/* sat_vdp.c's memories: the pack's */
u8 sat_v1_vram[0x80000], sat_v1_fb[2][0x40000], sat_v2_vram[0x80000], sat_v2_cram[0x1000];
u8 sat_v1_reg[0x20], sat_v2_reg[0x200];
u32 sat_vwatch_lo, sat_vwatch_hi, sat_vwatch_vb;
u8 *sat_v1_draw_fb(void) { return sat_v1_fb[0]; }
const u8 *sat_v1_display_fb(void) { return sat_v1_fb[0]; } /* the list just drawn is the one shown */
void sat_v2_dump_regs(void) {}

/* the base: the log, the console, one band, the work counts off */
const PortConsole port_console = {"saturn", "Saturn", SAT_GAME_NAME, "saturn gpu replay 1", 320u, 224u, SAT_FRAME_HZ, PORT_CONSOLE_FCAP};
void port_log(const char *fmt, ...)
{
    va_list ap;
    va_start(ap, fmt);
    vfprintf(stderr, fmt, ap);
    va_end(ap);
}
int console_capture_bmp(const char *path) { (void)path; return 0; } /* the replay writes final.png itself */
unsigned long port_full_path_name(const char *path, unsigned long cap, char *out, char **file_part) { return GetFullPathNameA(path, cap, out, file_part); }
int scene_make_dir(const char *dir) { return CreateDirectoryA(dir, NULL) || GetLastError() == ERROR_ALREADY_EXISTS; }
void bands_run(BandFn fn, void *ctx) { fn(ctx, 0u, 1u); }
unsigned bands_count(void) { return 1u; }
int g_work_on;
u64 g_work_now[WC_N];
u32 sat_vblank_count(void) { return 0u; }
void sat_perf_phase(int phase) { (void)phase; }
void sat_perf_v1(long long ticks) { (void)ticks; }

/* the menu panel (sat_panel.c), off */
void sat_panel_mark(u32 pmod, u32 colr) { (void)pmod, (void)colr; }
int sat_panel_frame(void) { return 0; }
u32 sat_panel_dot(u32 (*word)(u32 x, u32 y), u32 x, u32 y, u32 rgb, int spr_pr, int pn, u32 under, u32 left)
{
    (void)word, (void)x, (void)y, (void)spr_pr, (void)pn, (void)under, (void)left;
    return rgb;
}

/* the picture at the screen's width (sat_wide.c), no twin */
u32 sat_wide_sw = 320u;
int sat_wide_now;
u32 sat_wide_width(u32 w) { return w; }
u8 *sat_wide_fb(const u8 *guest) { (void)guest; return NULL; }
int sat_wide_fb_ox(const u8 *fb) { (void)fb; return 0; }
void sat_wide_back(u8 *guest) { (void)guest; }
const u8 *sat_wide_spr(const u8 *guest, u32 *shift, u32 *ox, u32 *mask)
{
    *shift = 9u, *ox = 0u, *mask = 0x3ffffu;
    return guest;
}

/* Clearer text (sat_text*.c), off */
int sat_text_on;
u16 sat_text_v2_map[1];
u8 sat_text_v2_layer[1];
u32 sat_text_v2_bm, sat_text_with[1];
void sat_text_begin(u8 *guest, u8 *target) { (void)guest, (void)target; }
void sat_text_end(void) {}
void sat_text_seen(const SatTextSprite *s) { (void)s; }
int sat_text_item(int visit) { (void)visit; return -1; }
u16 *sat_text_keep(int item, int after, int *x0, int *y0, int *x1, int *y1)
{
    static u16 none[1];
    (void)item, (void)after;
    *x0 = *y0 = 0, *x1 = *y1 = -1;
    return none;
}
int sat_text_v2_scan(const SatPlane *planes, const int *act, int nact, u32 w, u32 h, u32 ww, u32 ox)
{
    (void)planes, (void)act, (void)nact, (void)w, (void)h, (void)ww, (void)ox;
    return 0;
}
u32 sat_text_v2_tag(int layer, u32 charnum, u32 pal, int hf, int vf) { (void)layer, (void)charnum, (void)pal, (void)hf, (void)vf; return 0u; }
const u8 *sat_text_spr(const u8 *fb, const u16 **mask, u32 frame_w) { (void)frame_w; *mask = NULL; return fb; }
u32 sat_text_spans(u16 *xa, u16 *xb, u32 pw, u32 ph, u32 pox) { (void)xa, (void)xb, (void)pw, (void)ph, (void)pox; return 0u; }
void sat_text_frame(u32 *px, u32 w, u32 h, u32 ox) { (void)px, (void)w, (void)h, (void)ox; }
