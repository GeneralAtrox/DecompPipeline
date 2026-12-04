/* Presents a frame: the VDP2 picture (sat_vdp2.c) composed once per vertical blank, then shown through the base's
 * window (base/present_cpu.c). The window, its menu bar, the keyboard and the close button are the base's
 * (base/host_window.cpp); this file keeps what is the Saturn's: when a frame is composed, the PNG shots
 * (`--shot VB FILE`, `--shot-every N`), the picture-pacing report and the hooks the base's per-frame services want
 * (the game log, the scene dump, the play summary). `--headless` shows nothing.
 *
 * Nearest existing: runtime/gfx/gfx_present.c (the Dreamcast's side of the same presenter): the Saturn's frame is a CPU
 * buffer, so it goes through base/present_cpu.c, which any CPU-composed console can use. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <windows.h>
#include "sat.h"
#include "sat_sys.h"
#include "sat_vdp.h"
#include "console.h"
#include "game_log.h"
#include "scene_dump.h"
#include "play_stats.h"
#include "work_count.h"
#include "present_cpu.h"
#include "sat_screen.h"
#ifdef PORT_SATURN_FRONTEND
#include "frontend/startup.h"
#endif
#include "sat_cd.h"
#include "sat_gpu.h"
#include "host.h"

static int g_headless, g_shot_pending;
static u32 g_shot_vb, g_shot_every, g_shots_taken;
static char g_shot_path[260];
u32 sat_shot_max = 60; /* --shot-max: shots of a --shot-every run (a run that hashes and deletes them can take every frame) */

void sat_video_options(int headless, u32 shot_vb, const char *shot_path, u32 every)
{
    g_headless = headless;
    g_shot_every = every;
    if (shot_path) {
        g_shot_vb = shot_vb;
        g_shot_pending = 1;
        strncpy(g_shot_path, shot_path, sizeof g_shot_path - 1);
    }
}

int sat_video_headless(void) { return g_headless; }

/* --dump-frames N,N,.. [--dump-dir DIR]: the picture at the first vertical blank at or after each N, as DIR/frame_NNNNNN.png
 * (what the scene dump's replay command asks for; the Dreamcast kit's names). --dump-ram on adds the work RAM there. */
static u32 g_dump_at[16];
static unsigned g_dump_n, g_dump_next;
static int g_dump_ram; /* --dump-ram on: each dump also writes DIR/ram_NNNNNN.bin, low then high work RAM (as the guest holds
                          them), for comparing a game's state between runs (a test aid) */
static char g_dump_dir[260] = ".";

int sat_video_dump_option(const char *arg, const char *value)
{
    if (!value) return 0;
    if (!strcmp(arg, "--dump-dir")) {
        strncpy(g_dump_dir, value, sizeof g_dump_dir - 1);
        return 2;
    }
    if (!strcmp(arg, "--dump-ram")) {
        g_dump_ram = strcmp(value, "off") != 0;
        return 2;
    }
    if (!strcmp(arg, "--dump-frames")) {
        for (const char *s = value; *s && g_dump_n < 16;) {
            char *end;
            g_dump_at[g_dump_n++] = (u32)strtoul(s, &end, 10);
            s = *end == ',' ? end + 1 : end;
            if (end == s && *s) break;
        }
        return 2;
    }
    return 0;
}

void sat_video_init(void)
{
    int dev = !g_headless || g_work_on || sat_v1g_wanted() || sat_v2p_wanted(); /* --vdp1 gpu, --vdp2 gpu draw on the device, window or not */
    if (sat_v2p_wanted()) sat_gpu_warm();
    if (dev && !cpu_present_open())
        port_log("video: no window; the run goes on without a picture\n");
    else if (dev) {
#ifdef PORT_SATURN_FRONTEND
        if (host_window_hwnd()) {
            if (sat_intro_enabled) sat_frontend_intro(sat_intro_sound);
            if (sat_menu_enabled) sat_frontend_menu(NULL);
        }
#endif
        cpu_present_thread_start(!g_headless && !host_fixed_clock()); /* a play run's frames are shown by a thread of their own */
    }
#ifdef PORT_SATURN_FRONTEND
    sat_smpc_panel_clock(sat_menu_epoch);
#endif
}

/* Picture pacing, for judging stutter on the real clock: the wall time between presents (buckets, ms) and how many
 * presents each distinct picture is held (a 25 fps movie on a 50 Hz game wants steady runs of 2). */
static u32 g_gap[6], g_held[10], g_prev_hash, g_run;
static char g_seq[1500]; /* each picture's hold, 1..9, in order */
static u32 g_nseq;
static LONGLONG g_prev_t;

static void pacing_note(LONGLONG now)
{
    u32 h = 2166136261u;
    LONGLONG freq;
    LARGE_INTEGER f;
    QueryPerformanceFrequency(&f);
    freq = f.QuadPart;
    for (u32 i = 0; i < sat_frame_w * sat_frame_h; i += 7) h = (h ^ sat_frame[i]) * 16777619u;
    if (g_prev_t) {
        u32 ms = (u32)((now - g_prev_t) * 1000 / freq);
        g_gap[ms < 15 ? 0 : ms < 25 ? 1 : ms < 35 ? 2 : ms < 50 ? 3 : ms < 100 ? 4 : 5]++;
    }
    g_prev_t = now;
    if (h == g_prev_hash) {
        g_run++;
    } else {
        g_held[g_run > 9 ? 9 : g_run]++;
        if (g_nseq < sizeof g_seq - 1) g_seq[g_nseq++] = (char)('0' + (g_run > 9 ? 9 : g_run));
        g_run = 1;
        g_prev_hash = h;
    }
}

void sat_video_pacing_report(void)
{
    port_log("pacing: holds in order: %s\n", g_seq);
    port_log("pacing: gap between presents <15 ms %u, <25 %u, <35 %u, <50 %u, <100 %u, more %u\n", g_gap[0], g_gap[1], g_gap[2], g_gap[3], g_gap[4], g_gap[5]);
    port_log("pacing: presents a picture was held for 1..9+: %u %u %u %u %u %u %u %u %u\n", g_held[1], g_held[2], g_held[3], g_held[4], g_held[5], g_held[6], g_held[7], g_held[8], g_held[9]);
    cpu_present_report();
    sat_inb_report();
    sat_v1g_report();
    sat_v2p_report();
}

/* With --present-thread the frame is posted to the thread that shows it, which counts the shown frames and their draw for
 * the play summary; the picture's time here is then the tick's. */
/* the composed picture is black (every dot 0); it stops at the first lit dot, so a normal picture costs a few reads */
static int frame_black(void)
{
    const u32 *p = sat_frame, *end = sat_frame + sat_frame_w * sat_frame_h;
    while (p < end && !(*p & 0xffffffu)) p++;
    return sat_frame_w && p == end;
}

static int g_black_was; /* the last picture was black */

/* --vdp1/--vdp2 gpu with the GPU's picture not at 1x (a window): sat_frame then holds the planes without the sprites
 * (sat_v2p.c late, g_s0), so a black or still verdict from it alone is wrong wherever the sprites are the picture (DF's
 * map on black planes ran without waiting, 10010 blanks in 30 s). Such a verdict is checked against the picture as shown,
 * read back at its size (sat_v2g_shot); only then, so a normal picture costs nothing more. The instant drive's loading-screen
 * test (sat_video_picture) reads that picture while a read is going (sat_cd_reading). */
static int shown_partial(void)
{
    u32 w, h;
    return sat_v2g_pic(&w, &h) != NULL && (w != sat_frame_w || h != sat_frame_h);
}

static int shown_black(void)
{
    const u32 *px;
    u32 w, h;
    if (!frame_black()) return 0;
    if (!shown_partial()) return 1;
    sat_v2g_shot(&px, &w, &h);
    for (const u32 *p = px, *end = px + (size_t)w * h; p < end; p++)
        if (*p & 0xffffffu) return 0;
    return 1;
}

/* the picture as shown, read back at its size (shown_partial), and a key of it */
static unsigned long long shown_key(const u32 **px, u32 *w, u32 *h)
{
    unsigned long long k = 1469598103934665603ull;
    sat_v2g_shot(px, w, h);
    for (size_t i = 0, n = (size_t)*w * *h; i < n; i++) k = (k ^ (*px)[i]) * 1099511628211ull;
    return k;
}

/* A play run's picture with VDP1 or VDP2 on the GPU (--vdp1, --vdp2 gpu or check): its device work, composing it to posting
 * it, under one take of gfx_lock (base gfx_batch), not one a step (begin, planes, readback, hold, the post's copy): each
 * take could meet the thread that shows frames. The soft path takes none; a run with no showing thread has no lock. */
int sat_gpu_batch(void)
{
    int b = cpu_present_threaded() && (sat_v1g_wanted() || sat_v2p_wanted());
    if (b) gfx_batch(1);
    return b;
}
void sat_gpu_batch_end(int taken) { if (taken) gfx_batch(0); }

void sat_present(void)
{
    LARGE_INTEGER t0, t1, t2;
    int own = !cpu_present_threaded(), scr;
    const u32 *pic = sat_frame;
    u32 pw, ph;
    QueryPerformanceCounter(&t0);
    if (own) play_stats_draw(1);
    sat_perf_phase(1);
    sat_wide_frame(); /* the picture's width this blank (sat_wide.c) */
    sat_inb_vblank();
    int bt = sat_gpu_batch();
    sat_compose();
    sat_perf_phase(0);
    QueryPerformanceCounter(&t1);
    sat_sec = SAT_SEC_SHOW;
    sat_perf_compose(t1.QuadPart - t0.QuadPart);
    pacing_note(t1.QuadPart);
    {
        int wide = console_widens(), black;
        if (sat_black_possible() && (g_black_was || sat_cd_reading())) sat_frame_now_for(4); /* exact while a load or black lasts (--vdp2 gpu: else a blank late) */
        g_black_was = black = sat_black_possible() || wide ? shown_black() : 0;
        if (sat_black_possible()) sat_black_frame(black);
        if (wide) sat_wide_seen(black); /* the log's "widescreen: shown" lines (sat_wide.c) */
    }
    pw = sat_frame_w, ph = sat_frame_h;
    scr = sat_screen_make(&pic, &pw, &ph); /* a kit screen is up (sat_screen.c): its picture, -1 not made yet */
    if (g_shot_pending && sat_vblank_count() >= g_shot_vb) {
        char path[300];
        snprintf(path, sizeof path, g_shot_every ? "%s_%05u.png" : "%s", g_shot_path, sat_vblank_count());
        g_shot_pending = g_shot_every != 0 && ++g_shots_taken < sat_shot_max;
        g_shot_vb += g_shot_every;
        sat_vdp_report();
        if (!scr) sat_v2g_shot(&pic, &pw, &ph); /* the GPU's picture at its size (sat_v2g.c), or sat_frame */
        if (sat_png_write(path, pic, pw, ph))
            port_log("shot: %s (%ux%u) at vertical blank %u\n", path, pw, ph, sat_vblank_count());
    }
    if (g_dump_next < g_dump_n && sat_vblank_count() >= g_dump_at[g_dump_next]) {
        char path[300];
        snprintf(path, sizeof path, "%s/frame_%06u.png", g_dump_dir, g_dump_at[g_dump_next++]);
        if (!scr) sat_v2g_shot(&pic, &pw, &ph);
        if (sat_png_write(path, pic, pw, ph)) port_log("dump: %s (%ux%u) at vertical blank %u\n", path, pw, ph, sat_vblank_count());
        if (sat_text_shot_k()) snprintf(path, sizeof path, "%s/frame_%06u_clear.png", g_dump_dir, g_dump_at[g_dump_next - 1]), sat_text_png(path, pic, pw, ph);
        if (g_dump_ram) {
            FILE *f;
            snprintf(path, sizeof path, "%s/ram_%06u.bin", g_dump_dir, g_dump_at[g_dump_next - 1]);
            if ((f = fopen(path, "wb")) != NULL) {
                fwrite(sat_ram_l(), 1, SAT_WRAM_SIZE, f), fwrite(sat_ram_h(), 1, SAT_WRAM_SIZE, f), fclose(f);
                port_log("dump: %s (work RAM) at vertical blank %u\n", path, sat_vblank_count());
            }
        }
    }
    if (scr) {
        if (scr > 0 && (!g_headless || g_work_on)) sat_screen_post(sat_vblank_count());
    } else if (sat_inb_live()) {
        sat_inb_post(); /* shown a blank later, after the in-between frames (sat_inb.c) */
    } else if (!g_headless || g_work_on) {
        sat_wide_post(sat_frame, sat_frame_w, sat_frame_h, sat_vblank_count());
    }
    sat_gpu_batch_end(bt);
    if (own) play_stats_draw(0);
    QueryPerformanceCounter(&t2);
    sat_sec = SAT_SEC_GAME;
    sat_perf_show(t2.QuadPart - t1.QuadPart);
    game_log_poll(sat_vblank_count());
    scene_dump_poll(sat_vblank_count());
    if (own) play_stats_shown();
}

/* sat_cd.c: the composed picture is black (a read that begins on it is not a loading picture's). Not when Clearer text
 * took the lettering out of it to draw it over (Dragon Force's NOW LOADING: its words and dots are all the picture has) */
int sat_video_black(void) { return shown_black() && !sat_text_mark(); }

/* sat_cd.c, once a blank with the instant drive on: 2 a loading screen's picture (lettering on black: not black, under an
 * eighth of its dots lit, the same as at the two blanks before; Dragon Force's NOW LOADING), 0 one that moves (not black, changed at each of the last two blanks: a battle's troops marching in,
 * its dialogue typing; the game streaming while it plays), 1 black or not yet known. Copies the picture only when it
 * changed. While a quick read is going (sat_cd_reading) with --vdp1/--vdp2 gpu, the verdict is from this picture
 * (sat_frame_now), and when the GPU's is not at 1x (a window: sat_frame is then the planes without the sprites) black and
 * still are confirmed against the picture as shown, read back at its size: black only if it is all black, still only if
 * it too held for two blanks, the lit share counted in it. A change in it alone (sprites, or a picture the CPU composed
 * between GPU ones) is "not yet known", never "moving", so it cannot end a loading screen's pacing. Soft: as before. */
int sat_video_picture(void)
{
    static u32 prev[SAT_MAX_W * SAT_MAX_H], pw, ph, pvb, same_n, diff_n, kvb, ks_n;
    static unsigned long long pk; /* the picture as shown: its key at blank kvb, held for ks_n blanks */
    u32 n, vb = sat_vblank_count();
    int known = pvb + 1u == vb, same, reading = sat_cd_reading();
    if (reading) sat_frame_now_for(4); /* --vdp2 gpu: this picture, not the last one's */
    n = sat_frame_w * sat_frame_h;
    same = known && pw == sat_frame_w && ph == sat_frame_h && !memcmp(prev, sat_frame, (size_t)n * 4u);
    same_n = same ? same_n + 1u : 0u;
    diff_n = known && !same ? diff_n + 1u : 0u;
    if (!same) memcpy(prev, sat_frame, (size_t)n * 4u);
    pw = sat_frame_w, ph = sat_frame_h, pvb = vb;
    if (reading && shown_partial()) {
        const u32 *px, *p, *end;
        u32 w, h, lit = 0;
        unsigned long long k = shown_key(&px, &w, &h);
        ks_n = kvb + 1u == vb && k == pk ? ks_n + 1u : 0u;
        pk = k, kvb = vb;
        for (p = px, end = px + (size_t)w * h; p < end; p++) lit += (*p & 0xffffffu) != 0u;
        if (!lit && !sat_text_mark()) return 1;
        if (same_n >= 2u && ks_n >= 2u) return (size_t)lit * 8u < (size_t)w * h ? 2 : 1;
        return diff_n >= 2u ? 0 : 1;
    }
    if (frame_black() && !sat_text_mark()) return 1;
    if (same_n >= 2u) { /* still: a loading screen's if it is mostly black */
        const u32 *p = sat_frame, *end = sat_frame + n;
        u32 lit = 0;
        for (; p < end; p++) lit += (*p & 0xffffffu) != 0u;
        return lit * 8u < n ? 2 : 1;
    }
    return diff_n >= 2u ? 0 : 1;
}
