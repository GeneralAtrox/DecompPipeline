/* The kit's start-up, called by the base's entry (base/host_main.cpp): --iso DISC with the log (--log) and the base's
 * options. It boots the disc as the IPL and apploader would (gc_dvd_boot), calls the DOL's entry point (__start, which
 * runs the SDK's init and the game's main) on the boot code's stack, and logs what ends the run. --seconds N ends it after
 * N seconds whatever the game is doing (0 or none: never, a play run). --shot-frames N,N,... saves those frames as PNGs
 * (gc_gx_shot.c).
 *
 * Nearest existing: targets/xbox360_ppc/port/runtime/xb_main.c (the same shape for an XEX image). */
#include <windows.h>
#include <stdlib.h>
#include <string.h>
#include "gc_gx_fcap.h"
#include "console.h"
#include "game_log.h"
#include "scene_dump.h"
#include "session.h"
#include "play_stats.h"
#include "pace.h"
#include "present.h"
#include "present_cpu.h"
#include "host.h"

void gc_gx_report(void);
void gc_snd_report(void);
static u32 s_frames;

u32 gc_frame_number(void) { return s_frames; }

static void report(void)
{
    gc_call_report();
    gc_mem_report();
    gc_hw_report();
    gc_gx_report();
    gc_snd_report();
}

void port_exit(const char *why, int code)
{
    static LONG exiting;
    if (InterlockedExchange(&exiting, 1)) return;
    port_log("EXIT: %s after %u vertical blanks (code %d)\n", why, s_frames, code);
    report();
    play_stats_report();
    game_log_end(!strcmp(why, "the window was closed") ? "the window was closed by the user" : why, code, code != 0);
    port_log_flush();
    ExitProcess((UINT)code);
}

void gc_stop(const char *kind, const char *detail, u32 value)
{
    static LONG stopping;
    FILE *f = NULL;
    char p[600];
    if (InterlockedExchange(&stopping, 1)) Sleep(INFINITE); /* not the tick: the first stop names the run */
    port_log("STOP %s %08x %s\n", kind, value, detail);
    gc_trace_dump();
    sprintf_s(p, sizeof p, "%s.stop", port_log_path());
    if (!fopen_s(&f, p, "w") && f) {
        fprintf(f, "%s %08x\n", kind, value);
        fclose(f);
    }
    if (GetEnvironmentVariableA("GC_DUMP_MEM", NULL, 0)) { /* a debugging run: MEM1 as the stop left it, beside the log (delete it after) */
        sprintf_s(p, sizeof p, "%s.mem1", port_log_path());
        if (!fopen_s(&f, p, "wb") && f) {
            fwrite(gc_mem1, 1, GC_MEM1_SIZE, f);
            fclose(f);
        }
    }
    port_exit(kind, 3);
}

static DWORD WINAPI watchdog(LPVOID p)
{
    Sleep((DWORD)(UINT_PTR)p * 1000u); /* not the tick: a watchdog */
    port_log("STOP timeout - the run was still going\n");
    gc_trace_dump();
    port_exit("watchdog", 4);
    return 0;
}

/* A frame ends here (an EFB copy to the XFB): the base's per-frame work, then the wait for the next 1/60 s */
void gc_tick_end(void)
{
    u32 frame = ++s_frames;
    port_speed_gen();
    game_log_poll(frame);
    gc_si_sample();
    scene_dump_poll(frame);
    play_stats_shown();
    play_stats_wait(1);
    if (host_fixed_clock()) host_virt_to_tick(); /* on the real clock VI's retrace paces the game, as on the console */
    play_stats_wait(0);
}

typedef struct KitRun {
    const char *iso, *log;
    unsigned seconds;
} KitRun;

static int kit_option(const char *a, const char *v, KitRun *r)
{
    if (!v) return 0;
    if (!strcmp(a, "--iso") || !strcmp(a, "--image")) r->iso = v;
    else if (!strcmp(a, "--log")) r->log = v;
    else if (!strcmp(a, "--seconds")) r->seconds = (unsigned)atoi(v);
    else if (!strcmp(a, "--fixed-clock")) host_set_fixed_clock(atoi(v) != 0);
    else if (!strcmp(a, "--shot-frames")) gx_shot_option(v);
    else return 0;
    return 2;
}

int port_main(int argc, char **argv)
{
    KitRun run = {NULL, "gamecube_port.log", 0};
    TcArgs a;
    host_set_args(argc, argv);
    for (int i = 1, used; i < argc; i += used) {
        const char *o = argv[i], *v = i + 1 < argc ? argv[i + 1] : NULL;
        if ((used = input_live_option(o, v)) != 0) continue;
        if ((used = kit_option(o, v, &run)) == 0 && (used = input_option(o, v)) == 0 && (used = session_option(o, v)) == 0 &&
            (used = scene_dump_option(o, v)) == 0 && (used = game_log_option(o, v)) == 0 && (used = play_stats_option(o, v)) == 0 &&
            (used = host_window_option(o, v)) == 0 && (used = pace_option(o, v)) == 0 && (used = cpu_present_option(o, v)) == 0)
            used = 1;
    }
    port_log_open(run.log);
    game_log_start();
    host_phangrade_start();
    if (!run.iso) {
        port_log("usage: gc_run --iso DISC.iso [--log LOG] [--seconds N] [--shot-frames N,N,...]\n");
        return 2;
    }
    if ((g_gfx.headless || host_fixed_clock()) && !g_gfx.aspect_set) { /* checks stay at the game's own shape */
        g_gfx.aspect_set = 1;
        g_gfx.aspect = 4.0f / 3.0f;
    }
    port_speed_allow(1);
    gx_pack_init();
    if (!gfx_init_window_later()) { /* headless: the device now; a play run's window opens with the first frame (gc_gx_efb.c) */
        port_log("the base's Direct3D 11 device did not open\n");
        return 2;
    }
    if (!gc_mem_init() || !gc_call_init()) {
        port_log("cannot set up guest memory or the call tables\n");
        return 2;
    }
    if (!gc_dvd_open(run.iso)) {
        port_log("%s: not a GameCube disc image\n", run.iso);
        return 2;
    }
    if (memcmp(gc_disc_header(), gc_game_id, 6) != 0) {
        port_log("%s: the disc is %.6s, this build is for %s\n", run.iso, (const char *)gc_disc_header(), gc_game_id);
        return 5;
    }
    if (!gc_dvd_boot()) {
        port_log("boot: the disc's executable could not be loaded\n");
        return 2;
    }
    gc_thread_init();
    if (run.seconds) CreateThread(NULL, 0, watchdog, (LPVOID)(UINT_PTR)run.seconds, 0, NULL);
    memset(&a, 0, sizeof a);
    gc_sp = gc_stack_top;
    port_log("start %08x on stack %08x: %u functions in the tables\n", gc_entry, gc_sp, gc_fn_count);
    (void)tc_call(gc_entry, &a);
    port_exit("the entry point returned", 0);
    return 0;
}
