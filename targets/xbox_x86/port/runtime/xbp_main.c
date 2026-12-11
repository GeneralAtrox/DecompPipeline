/* The kit's start-up, called by the base's entry (base/host_main.cpp): --iso DISC with the log (--log) and the base's
 * options. It reads default.xbe from the disc, loads it as the console's loader would (xbp_xbe.c), sets up the kernel's
 * processor block, main thread and TLS, and runs the XBE's entry point as the boot thread (xbp_thread.c). --seconds N ends
 * the run after N seconds whatever the title is doing (0 or none: never, a play run); --shot-frames N,N,... saves those
 * frames as PNGs in a shots folder beside the log (xbp_d3d_shot.c). The log ends with what stopped
 * the run and the report: functions touched, kernel and library calls, memory, files, device registers.
 * --fcap-pack DIR:FRAME records that frame draw by draw (frame_capture.h, xbp_d3d_fcap.c). The machine's clock
 * (xbp_now_ms) runs through the base's fast forward and Game speed (port_speed_clock), so the title's own waits follow them.
 *
 * Nearest existing: targets/gamecube_ppc/port/runtime/gc_main.c (the same shape for a DOL on a GameCube disc). */
#include <windows.h>
#include <stdlib.h>
#include <string.h>
#include "xbp.h"
#include "xbp_d3d.h"
#include "console.h"
#include "game_log.h"
#include "scene_dump.h"
#include "session.h"
#include "play_stats.h"
#include "pace.h"
#include "present.h"
#include "present_cpu.h"
#include "host.h"
#include "base.h"
#include "frame_capture.h"

static u32 s_frames;
static DWORD s_t0;

u32 xbp_frame_number(void) { return s_frames; }

/* The machine's clock in ms: the computer's, ahead or behind by fast forward and Game speed (as fast as it goes: 16x) */
u64 xbp_now_ms(void)
{
    static PortSpeedClock clk;
    static LARGE_INTEGER hz;
    LARGE_INTEGER t;
    u32 speed = port_speed();
    s64 us;
    if (!hz.QuadPart) QueryPerformanceFrequency(&hz);
    QueryPerformanceCounter(&t);
    us = t.QuadPart / hz.QuadPart * 1000000 + t.QuadPart % hz.QuadPart * 1000000 / hz.QuadPart;
    return (u64)port_speed_clock(&clk, us, speed == PORT_SPEED_FREE ? 16u : speed) / 1000u;
}

/* The title's id as a GPU pack's game (a slug: letters, digits, - and _) */
static void pack_game(void)
{
    size_t n = 0;
    for (const char *p = xbp_game_id; *p && n + 1u < sizeof g_xbp_pack_game; p++)
        if ((*p >= '0' && *p <= '9') || (*p >= 'a' && *p <= 'z') || (*p >= 'A' && *p <= 'Z') || (n && (*p == '-' || *p == '_')))
            g_xbp_pack_game[n++] = *p;
    if (n) g_xbp_pack_game[n] = 0;
}

static void report(void)
{
    xbp_call_report();
    xbp_kernel_report();
    xbp_hle_report();
    xbp_d3d_report();
    xbp_dsound_report();
    xbp_libc_report();
    xbp_kmem_report();
    xbp_ksync_report();
    xbp_thread_report();
    xbp_kio_report();
    xbp_mem_report();
}

void port_exit(const char *why, int code)
{
    static LONG exiting;
    if (InterlockedExchange(&exiting, 1)) return;
    port_log("EXIT: %s after %u frames, %u ms (code %d)\n", why, s_frames, GetTickCount() - s_t0, code);
    report();
    play_stats_report();
    game_log_end(!strcmp(why, "the window was closed") ? "the window was closed by the user" : why, code, code != 0);
    port_log_flush();
    ExitProcess((UINT)code);
}

void xbp_stop(const char *kind, const char *detail, u32 value)
{
    static LONG stopping;
    FILE *f = NULL;
    char p[600];
    if (InterlockedExchange(&stopping, 1)) Sleep(INFINITE); /* not the tick: the first stop names the run */
    port_log("STOP %s %08x %s\n", kind, value, detail);
    xbp_trace_dump();
    sprintf_s(p, sizeof p, "%s.stop", port_log_path());
    if (!fopen_s(&f, p, "w") && f) {
        fprintf(f, "%s %08x %s\n", kind, value, detail);
        fclose(f);
    }
    port_exit(kind, 3);
    ExitProcess(3);
}

static DWORD WINAPI watchdog(LPVOID p)
{
    Sleep((DWORD)(UINT_PTR)p * 1000u); /* not the tick: a watchdog */
    port_log("STOP timeout - the run was still going\n");
    xbp_trace_dump();
    port_exit("watchdog", 4);
    return 0;
}

/* A frame ends here (D3DDevice_Swap): the base's per-frame work, then the wait for the next 1/60 s */
void xbp_tick_end(void)
{
    u32 frame = ++s_frames;
    xbp_disc_io_poll();
    game_log_poll(frame);
    scene_dump_poll(frame);
    fcap_poll_frame(frame);
    play_stats_shown();
    play_stats_wait(1);
    if (host_fixed_clock()) host_virt_to_tick();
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
    else if (!strcmp(a, "--shot-frames")) xbp_shot_option(v);
    else if (!strcmp(a, "--fcap-pack")) return fcap_option(a, v);
    else return 0;
    return 2;
}

static int boot(const KitRun *run)
{
    u32 size = 0;
    u8 *xbe;
    int ok;
    if (!xbp_disc_open(run->iso)) return port_log("%s: not an Xbox disc image\n", run->iso), 2;
    if (!(xbe = xbp_disc_slurp("default.xbe", &size))) return port_log("%s: no default.xbe on the disc\n", run->iso), 2;
    xbp_kmem_reserve(0, xbp_image_base + xbp_image_size);
    xbp_kmem_reserve(XBP_KRES - XBP_STACK_SIZE, XBP_RAM_SIZE);
    xbp_kernel_init();
    ok = xbp_xbe_load(xbe, size);
    if (ok < 0) return port_log("%s: default.xbe is not the build this port was made from (%s)\n", run->iso, xbp_game_id), 5;
    if (!ok) return port_log("%s: default.xbe could not be loaded\n", run->iso), 2;
    xbp_kernel_tls(xbp_xbe.tls);
    return 0;
}

int port_main(int argc, char **argv)
{
    KitRun run = {NULL, "xbox_port.log", 0};
    int rc;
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
    s_t0 = GetTickCount();
    port_speed_allow(!host_fixed_clock()); /* fast forward and Game speed: a play run on the real clock */
    if (!run.iso) return port_log("usage: xbp_run --iso DISC.iso [--log LOG] [--seconds N]\n"), 2;
    if ((g_gfx.headless || host_fixed_clock()) && !g_gfx.aspect_set) { /* checks stay at the game's own shape */
        g_gfx.aspect_set = 1;
        g_gfx.aspect = 4.0f / 3.0f;
    }
    if (!gfx_init_window_later()) return port_log("the base's Direct3D 11 device did not open\n"), 2;
    if (!xbp_mem_init() || !xbp_call_init()) return port_log("cannot set up guest memory or the call table\n"), 2;
    if ((rc = boot(&run)) != 0) return rc;
    pack_game();
    if (run.seconds) CreateThread(NULL, 0, watchdog, (LPVOID)(UINT_PTR)run.seconds, 0, NULL);
    port_log("start %s (%s) at %08x on stack %08x: %u functions in the table\n", xbp_game_name, xbp_game_id, xbp_entry,
             XBP_STACK_TOP, xbp_fn_count);
    xbp_threads_run(xbp_entry);
    port_exit("every guest thread ended", 0);
    return 0;
}
