/* The host of xbp_gpu_replay.exe (runtime/xbp_gpu_replay.c), built only by xbp_gpu_oracle.py: the base's headless Direct3D 11 device, the frame capture enabled, and the kit's guest
 * calls the replay never makes (no title code, threads or clock) answered as nothing.
 *
 * Nearest existing: port/pvr/tools/replay_host.c - the same stand-ins for the Dreamcast's replay, with its own console. */
#ifdef XBP_GPU_REPLAY
#include <stdio.h>
#include <stdlib.h>
#include "xbp_d3d.h"
#include "host.h"
#include "present.h"

int xbp_gpu_replay(int argc, char **argv);

const PortConsole port_console = {
    "xbox", "Xbox", "xbp_gpu_replay", "XBGPU1", 640u, 480u, 60u, PORT_CONSOLE_FCAP, 0, NULL,
};

int xbp_replay_device(int warp)
{
    IDXGIFactory2 *factory = NULL;
    int ok;
    g_gfx.headless = 1;
    g_gfx.warp = warp;
    if (FAILED(CreateDXGIFactory2(0, &IID_IDXGIFactory2, (void **)&factory))) return 0;
    ok = gfx_make_device(factory) && gfx_resize(640, 480);
    IDXGIFactory2_Release(factory);
    return ok;
}

int main(void)
{
    int argc = 0;
    char **argv = port_utf8_argv(&argc);
    return argv ? xbp_gpu_replay(argc, argv) : 1;
}

/* The kit's machine, which a replay has none of: memory below the stack for its objects, no title code, threads or clock */
const XbpFn xbp_fn_table[1] = {{0}};
const u32 xbp_d3d_device_layout[4] = {0};
const u32 xbp_d3d_vblank_offset = 0;
const u32 xbp_fn_count = 0;
const u32 xbp_d3d_index_data_slot = 0;
const u32 xbp_d3d_tss_slot = 0;
const char xbp_game_id[] = "replay", xbp_game_name[] = "replay";
static u32 s_bump = 0x03F00000u;
u32 xbp_alloc(u32 size, u32 align, u32 lo, u32 hi, int top)
{
    u32 at = (s_bump + align - 1u) & ~(align - 1u);
    (void)lo, (void)hi, (void)top;
    if (at + size > XBP_RAM_SIZE || at + size < at) return 0xFFFFFFFFu;
    s_bump = at + size;
    return at;
}
void xbp_free(u32 addr) { (void)addr; } /* Replay owns its arena for the whole capture. */
void xbp_stop(const char *kind, const char *detail, u32 value)
{
    fprintf(stderr, "xbp_gpu_replay: %s: %s (%08x)\n", kind, detail, value);
    exit(3);
}
u32 xbp_guest_call(XbCpu *c, u32 fn, u32 n, const u32 *args) { (void)c, (void)fn, (void)n, (void)args; return 0; }
void xbp_thread_yield(int kind, u64 wake_ms, u32 wait_on) { (void)kind, (void)wake_ms, (void)wait_on; }
u64 xbp_now_ms(void) { return 0; }
void xbp_tick_end(void) {}
int console_capture_bmp(const char *path) { (void)path; return 0; }
int console_present_option(const char *arg, const char *value) { (void)arg; (void)value; return 0; }
void console_present_over(void *back_buffer) { (void)back_buffer; }
void console_present_release(void) {}
int console_widens(void) { return 0; }
u64 g_work_now[WC_N];
void gfx_edges_release(void) {}
void gfx_lock(void) {}
void gfx_lock_report(double secs) { (void)secs; }
void gfx_lock_waits(unsigned *n, unsigned long long *us) { *n = 0; *us = 0; }
int gfx_on_present_thread(void) { return 0; }
void gfx_pump(void) {}
void gfx_unlock(void) {}
int host_fixed_clock(void) { return 1; }
void host_window_frame(void) {}
void *host_window_hwnd(void) { return NULL; }
int host_window_open(const char *title, unsigned *w, unsigned *h, int *fullscreen)
{
    (void)title; (void)w; (void)h; (void)fullscreen;
    return 0;
}
int host_window_option(const char *arg, const char *value) { (void)arg; (void)value; return 0; }
const char *host_window_state(void) { return "headless"; }
void pace_sleep_us(u64 us) { (void)us; }
void perf_timer_add(int which, u64 began) { (void)which; (void)began; }
u64 perf_timer_clock(void) { return 0; }
void port_exit(const char *why, int code) { fputs(why, stderr); exit(code); }
u32 port_vblank_count(void) { return g_gfx.frames; }
long show_count_held(void) { return 0; }
int show_count_take(void *latency, unsigned wait) { (void)latency; (void)wait; return 0; }
void show_count_used(void *latency) { (void)latency; }
int g_perf_on, g_perf_frames, g_work_on;
int gfx_open_window(void) { return 0; }
int gfx_window_pending(void) { return 0; }
#endif
