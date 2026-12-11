/* Dreamcast port kit: the guest side of start-up (the host's main, base/host_main.cpp, comes first). Maps guest
 * RAM, loads the boot file from the user's disc image into it, installs the guest-call dispatcher and runs the game's
 * entry function (game.json "entry", called by the generated port_entry.c) until it stops, faults or the watchdog
 * fires. Functions with no readable C and no platform-layer replacement are logging stubs (tools/gen_port.py).
 *
 *   port.exe --disc <image.cue|image.gdi> [--seconds N] [--log FILE] [--check-fsca FILE] [--dump-boot FILE]
 *            [--must-work FILE]   (stop at the first call of a listed stub)
 *            [--fixed-clock 1]    (virtual time: the TMU, the vertical blank and the RTC repeat exactly)
 *            [--fast-until N]     (the fixed clock until vertical blank N, then real time: watch from there)
 *            [--headless] [--warp] [--window WxH] [--size WxH]   (runtime/gfx: no window, the WARP rasterizer, a
 *                                  window instead of full screen, the headless output size; default 640x480)
 *            [--dump-frames N,N,..] [--dump-every N] [--dump-dir DIR] [--dump-hashes FILE]   (frame PNGs, gfx_capture.c)
 *            [--input START@300,A@600+30,..]   (scripted presses at vertical blanks, gfx/gfx_input.c)
 *            [--save-dir DIR] [--vmu A1,B1,..|off|none]   (save files, default data\saves beside port.exe and none
 *                                  kept by a --fixed-clock run; the memory card sockets, sdk/bu_vmu.c, default A1)
 *            [--vmu-screen off|side|over]   (the cards' LCDs beside or over the picture, gfx/gfx_vmu.c; default off)
 *            [--settings FILE|none]   (the saved options, base/host_settings.cpp; default data\settings.txt)
 *            [--flash FILE]       (the console's 128 KB flash ROM image, sdk/fm_mng.c; default a stock console's)
 *            [--audio on|off] [--audio-dump FILE.wav]   (the sound device, off by default in --headless and
 *                                  --fixed-clock runs; the mix as a WAV file, gfx/gfx_audio.c)
 *            [--present tick|interp] [--interp-frames N] [--interp-verify 1] [--fps N]   (in-between frames,
 *                                  frame_extra.c)
 *            [--thunks on|off]    (calls through guest pointers jump straight to the host function, dispatch.c)
 *            [--replay FILE.ptrec] [--record off]   (the session recording from boot, session.c)
 *            [--state-save VB:SLOT] [--state-load VB:SLOT|VB:FILE]   (save states, replayed from boot: dc_state.c)
 *            [--scene-dump-at V] [--scene-dir DIR] [--stop-at V]   (Copy agent prompt, scene_dump.c)
 *            [--lockstep-spec FILE] [--lockstep-trace FILE] [--lockstep FILE] [--lockstep-end exit]
 *            [--lockstep-watch W@N]
 *                                  (the lockstep check, lockstep.c)
 *            [--hw-out FILE] [--hw-tex FILE] [--hw-strip L:S:V@F] [--hw-watch-ram A@F] [--hw-watch-vram A:N@F]
 *                                  (the hardware check, with --lockstep; hw_check.c)
 *            [--diag-skip FILE] [--diag-cover FILE]   (bring-up sweeps, tools/bu_sweep.py; diag.c)
 *            [--survey 1]         (the boot survey: every missing piece in one run, bring-up only; survey.c)
 *            [--ssaa 2|4] [--aniso N]   (look-review prototypes, off by default: supersampling, anisotropic
 *                                  filtering; runtime/gfx/gfx_present.c, pvr/pvr_states.c)
 */
#include <stdlib.h>
#include <string.h>
#include <windows.h>
#include "port.h"
#include "platform.h"
#include "gfx/gfx.h"
#include "host.h"
#include "scene_dump.h"
#include "session.h"
#include "game_log.h"
#include "lockstep.h"
#include "prof.h"
#include "play_stats.h"
#include "frame_cost.h"
#include "work_count.h"
#include "survey.h"
#include "aica.h"

#ifdef PORT_CHECKED
#include <rtcapi.h>
#include <stdarg.h>
#include <wchar.h>
#include "path_utf8.h"
#endif

static HANDLE g_game_thread;
static DWORD g_seconds = 20; /* --seconds: the watchdog; 0 none (the host passes 0 for a launcher's play run) */
static int g_thunks = 1; /* --thunks on|off: dispatch.c's jump thunks */
static volatile LONG g_exiting;

/* Text on the stack (a message being formatted or shown): runs of 16 or more printable characters. */
static void log_stack_strings(const u32 *sp, u32 bytes)
{
    const char *p = (const char *)sp, *end = p + bytes;
    MEMORY_BASIC_INFORMATION mi;
    if (VirtualQuery(sp, &mi, sizeof mi) && (const char *)mi.BaseAddress + mi.RegionSize < end)
        end = (const char *)mi.BaseAddress + mi.RegionSize;
    for (int shown = 0; p < end && shown < 8;) {
        const char *s = p;
        while (s < end && *s >= ' ' && *s < 0x7f) s++;
        if (s - p >= 16) {
            port_log("  text at stack+%03x: %.*s\n", (u32)(p - (const char *)sp), (int)(s - p > 200 ? 200 : s - p), p);
            shown++;
        }
        p = s + 1;
    }
}

static void log_game_thread(void)
{
    CONTEXT c;
    MEMORY_BASIC_INFORMATION mi;
    HMODULE in = NULL;
    char path[MAX_PATH] = "an address outside any module";
    memset(&c, 0, sizeof c);
    c.ContextFlags = CONTEXT_CONTROL | CONTEXT_INTEGER;
    if (SuspendThread(g_game_thread) == (DWORD)-1 || !GetThreadContext(g_game_thread, &c)) return;
    HMODULE m = GetModuleHandleW(NULL);
    const IMAGE_NT_HEADERS *nt = (const IMAGE_NT_HEADERS *)((const u8 *)m + ((const IMAGE_DOS_HEADER *)m)->e_lfanew);
    uintptr_t img = (uintptr_t)m, lo = img + nt->OptionalHeader.BaseOfCode, hi = lo + nt->OptionalHeader.SizeOfCode;
    /* Which module the thread is in: port.exe, or a system or driver DLL (a wait, a write, the GPU driver), named so
     * that a hang outside port.exe is not read as one in the last port.exe caller the scan below finds. */
    if (GetModuleHandleExA(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
                           (LPCSTR)(uintptr_t)c.Eip, &in) && in)
        port_module_file_name(in, path, sizeof path);
    const char *name = strrchr(path, '\\') ? strrchr(path, '\\') + 1 : path;
    port_log("game thread: eip %s+%08x (port.exe+%08x) esp %08lx\n", name, (u32)(c.Eip - (uintptr_t)in),
             (u32)(c.Eip - img), c.Esp);
    /* Words on the stack that point into port.exe's code, to the end of the stack's region: return addresses, and
     * stale ones that an earlier call left in a frame (a driver's frames can be deep, so the scan goes past 1 KB). */
    port_log("  port.exe code addresses on the stack (live callers, and stale ones from earlier calls):\n");
    const u32 *sp = (const u32 *)(uintptr_t)c.Esp;
    u32 words = 0x8000u / 4u, left = 256u; /* the old 1 KB if the region cannot be read */
    if (VirtualQuery(sp, &mi, sizeof mi))
        left = (u32)((const u8 *)mi.BaseAddress + mi.RegionSize - (const u8 *)sp) / 4u;
    if (left < words) words = left;
    for (u32 i = 0, n = 0; i < words && n < 160; i++)
        if (sp[i] >= lo && sp[i] < hi) {
            port_log("  stack+%04x: port.exe+%08x\n", i * 4, (u32)(sp[i] - img));
            n++;
        }
    log_stack_strings(sp, 0x2000);
}

/* How a port_exit reads as the game log's last line: who ended the run. */
static const char *end_words(const char *why, int code)
{
    static char text[300];
    if (!strcmp(why, "the window was closed")) return "the window was closed by the user";
    if (!strcmp(why, "the entry function returned")) return "the game's own exit (its entry function returned)";
    if (!strcmp(why, "--stop-at reached")) return "stopped at the vertical blank asked for (--stop-at)";
    sprintf_s(text, sizeof text, "%s: %s", code ? "stopped by the build" : "stopped", why);
    return text;
}

void port_exit(const char *why, int code)
{
    if (InterlockedExchange(&g_exiting, 1)) return;
    survey_stop(); /* --survey 1 only */
    port_log("EXIT: %s after %u vertical blanks\n", why, port_vblank_count());
    play_stats_report();
    work_count_report();
    game_log_end(end_words(why, code), code, code != 0);
    dispatch_report();
    guest_p4_report();
    port_stub_report();
    port_extra_report();
    xcost_report();
    pvr_oit_report();
    pvr_tex_report();
    dc_wait_report(); /* the nativiser's wait_loops: nothing when no loop was passed */
    prof_report();
    lockstep_close();
    port_log_flush();
    host_stopped(why, code, !strcmp(why, "the entry function returned") ? HOST_STOPPED_ENTRY : HOST_STOPPED_AUTO);
    ExitProcess((UINT)code);
}

#ifdef PORT_CHECKED
/* A checked build's run-time check failure (tools/build.py --checked): the message names the local a callee wrote
 * past. It ends the run with exit code 3, like a must-work stub. */
static int __cdecl rtc_report(int type, const wchar_t *file, int line, const wchar_t *module, const wchar_t *fmt, ...)
{
    wchar_t msg[512];
    va_list ap;
    (void)type;
    (void)file;
    (void)line;
    (void)module;
    va_start(ap, fmt);
    _vsnwprintf_s(msg, 512, _TRUNCATE, fmt, ap);
    va_end(ap);
    port_log("RTC: %ls\n", msg);
    port_exit("run-time check failure", PORT_EXIT_HALTED);
    return 1;
}
#endif

static DWORD WINAPI watchdog(void *arg)
{
    (void)arg;
    Sleep(g_seconds * 1000u); /* not the tick: a watchdog or sampler thread */
    port_log("WATCHDOG: %lu s elapsed\n", g_seconds);
    log_game_thread();
    port_exit("watchdog", PORT_EXIT_WATCHDOG);
    return 0;
}

/* 0 when the boot file is loaded, else the exit code: PORT_EXIT_DISC the disc is missing or unreadable,
 * PORT_EXIT_OTHER_GAME it has no boot file. */
static u8 *g_boot_image;
static u32 g_boot_size;

static int load_boot(const char *image, const char *dump)
{
    PortDisc *d = disc_open(image);
    char boot[32];
    u32 size = 0;
    if (!d) {
        port_log("disc: cannot open %s\n", image);
        return PORT_EXIT_DISC;
    }
    if (PORT_BOOT_FILE[0]) { /* game.json "boot_file" */
        strncpy_s(boot, sizeof boot, PORT_BOOT_FILE, _TRUNCATE);
    } else if (!disc_boot_name(d, boot, sizeof boot)) {
        port_log("disc: no IP.BIN boot file name\n");
        disc_close(d);
        return PORT_EXIT_OTHER_GAME;
    }
    u8 *data = disc_read_file(d, boot, &size);
    if (!data || !guest_load(PORT_IMAGE_BASE, data, size)) {
        port_log("disc: cannot load %s\n", boot);
        free(data);
        disc_close(d);
        return PORT_EXIT_OTHER_GAME;
    }
    disc_set_run(d); /* kept open for the game's gdFs reads */
    disc_loose_start(image); /* after the boot file is read: a loose file never replaces it */
    if (g_thunks) dispatch_thunks(PORT_IMAGE_BASE, PORT_IMAGE_BASE + size);
    port_log("disc: %s, %u bytes loaded at %08x\n", boot, size, PORT_IMAGE_BASE);
    if (dump) {
        FILE *f = NULL;
        if (fopen_s(&f, dump, "wb") == 0 && f) {
            fwrite(data, 1, size, f);
            fclose(f);
        }
    }
    port_bios_init(); /* the boot ROM's system-call vectors, as it leaves them (bios_dc.c) */
    g_boot_image = data; /* kept: the thunks overwrite function starts in guest RAM (port_boot_image) */
    g_boot_size = size;
    return 0;
}

/* The boot file as the disc holds it, before any thunk was written over it: code a kit module reads (guest_ctx.c). */
const u8 *port_boot_image(u32 *size)
{
    if (size) *size = g_boot_size;
    return g_boot_image;
}

/* Called by the host's main (base/host_main.cpp) with the saved settings and the defaults before the command line. */
/* The loader puts the main thread's stack (CMakeLists /STACK, 16 MB reserved) at a low address, covering the
 * guest's low P0 windows through the external G2 slot at 01000000. The stack keeps the loader's file views out
 * of those addresses. Create the startup fiber while that stack is still reserved so its own stack lands
 * elsewhere, then free the loader stack and hold the guest windows there until they are mapped. The window,
 * the pump fiber (base/host_modal.cpp) and coro.c stay on the same thread. The startup fiber exits the process.
 * If fiber creation fails, startup continues on the loader stack and logs any unavailable guest views. */
#define START_STACK 0x800000u
static int start_main(int argc, char **argv);
static struct { int argc; char **argv; void *loader_stack; } g_start;

static VOID CALLBACK start_fiber(void *unused)
{
    (void)unused;
    if (g_start.loader_stack) VirtualFree(g_start.loader_stack, 0, MEM_RELEASE);
    host_hold(0x005f0000u, 0x10000u);        /* guest_mem.c HW_REGS_PHYS */
    host_hold(0x00600000u, 0x10000u);        /* guest_mem.c G2_MODEM_PHYS */
    host_hold(AICA_RAM_PHYS, AICA_RAM_SIZE); /* aica.h */
    host_hold(GUEST_G2_EXT_PHYS, GUEST_G2_WINDOW_SIZE);
    int code = start_main(g_start.argc, g_start.argv);
    if (code) host_stopped("the start-up stopped before the game ran (the log above says why)", code, HOST_STOPPED_AUTO);
    exit(code);
}

int port_main(int argc, char **argv)
{
    MEMORY_BASIC_INFORMATION mi;
    void *self = IsThreadAFiber() ? GetCurrentFiber() : ConvertThreadToFiber(NULL);
    void *f = self ? CreateFiberEx(0, START_STACK, FIBER_FLAG_FLOAT_SWITCH, start_fiber, NULL) : NULL;
    if (!f) return start_main(argc, argv);
    g_start.argc = argc, g_start.argv = argv;
    g_start.loader_stack = VirtualQuery(&mi, &mi, sizeof mi) ? mi.AllocationBase : NULL;
    SwitchToFiber(f);
    return 0; /* not reached: start_fiber exits */
}

static int start_main(int argc, char **argv)
{
    const char *image = NULL, *log = "port.log", *fsca = NULL, *dump = NULL, *must = NULL;
    host_set_args(argc, argv);
    for (int i = 1, used; i < argc; i += used) {
        const char *a = argv[i], *v = i + 1 < argc ? argv[i + 1] : NULL;
        if ((used = input_live_option(a, v)) != 0) continue; /* every argument is offered to it first: the options below
                                                                  would otherwise hide --fixed-clock and --fast-until */
        if ((used = dc_state_option(a, v)) != 0) continue; /* before --fast-until and --replay: a state load sets them */
        used = v ? 2 : 1;
        if (!strcmp(a, "--disc") && v) image = v;
        else if (!strcmp(a, "--seconds") && v) g_seconds = (DWORD)atoi(v);
        else if (!strcmp(a, "--log") && v) log = v;
        else if (!strcmp(a, "--check-fsca") && v) fsca = v;
        else if (!strcmp(a, "--dump-boot") && v) dump = v;
        else if (!strcmp(a, "--must-work") && v) must = v;
        else if (!strcmp(a, "--fixed-clock") && v) host_set_fixed_clock(atoi(v) != 0);
        else if (!strcmp(a, "--fast-until") && v) {
            host_set_fixed_clock(1);
            host_set_fast_until((u32)strtoul(v, NULL, 10));
        }
        else if (!strcmp(a, "--save-dir") && v) host_set_save_dir(v);
        else if (!strcmp(a, "--thunks") && v) g_thunks = strcmp(v, "off") != 0;
        else if (!strcmp(a, "--wait-loops") && v) dc_wait_option(v); /* the nativiser's wait_loops (dc_wait.c) */
        else if ((used = input_option(a, v)) == 0 && (used = audio_option(a, v)) == 0 && (used = gfx_option(a, v)) == 0
                 && (used = extra_option(a, v)) == 0 && (used = session_option(a, v)) == 0 &&
                 (used = scene_dump_option(a, v)) == 0 && (used = game_log_option(a, v)) == 0 &&
                 (used = lockstep_option(a, v)) == 0 && (used = diag_option(a, v)) == 0 &&
                 (used = prof_option(a, v)) == 0 && (used = xcost_option(a, v)) == 0 && (used = play_stats_option(a, v)) == 0 && (used = work_count_option(a, v)) == 0 &&
                 (used = pace_option(a, v)) == 0 && (used = survey_option(a, v)) == 0)
            used = 1; /* unknown: skipped */
    }
    port_log_open(log);
    game_log_start();
    host_phangrade_start();
    dc_state_start();
#ifdef PORT_CHECKED
    _RTC_SetErrorFuncW(rtc_report);
#endif
    if (!image) {
        port_log("usage: port --disc <image.cue|image.gdi> [--seconds N] [--log FILE] [--check-fsca FILE]\n");
        return PORT_EXIT_FAILED;
    }
    if (must && !port_stub_must_work(must)) {
        port_log("must-work list: cannot read %s\n", must);
        return PORT_EXIT_FAILED;
    }
    if (!guest_mem_init() || !sh4_rt_init(fsca)) return PORT_EXIT_FAILED;
    if (!gfx_init()) return PORT_EXIT_FAILED;
    if (!dispatch_install()) {
        port_log("dispatch: cannot install the handler\n");
        return PORT_EXIT_FAILED;
    }
    port_log("dispatch: %d guest functions\n", dispatch_count());
    diag_install();
    survey_start(); /* --survey 1 only */
    int boot = load_boot(image, dump);
    if (boot) return boot;
    DuplicateHandle(GetCurrentProcess(), GetCurrentThread(), GetCurrentProcess(), &g_game_thread, 0, FALSE,
                    DUPLICATE_SAME_ACCESS);
    if (g_seconds) CreateThread(NULL, 0, watchdog, NULL, 0, NULL);
    port_log("start: %s (%08x)\n", PORT_ENTRY_NAME, PORT_ENTRY_ADDR);
    port_log_flush();
    sh4_rt_set_fpu_mode();
    port_game_entry();
    port_exit("the entry function returned", PORT_EXIT_OK);
    return 0;
}
