/* The Core's sampler and per-frame record: see perf.h. A thread of its own wakes every --perf-sample microseconds,
 * holds each registered thread for the moment it takes to read its instruction pointer, and writes one record:
 *   t_us, tick, vblank, meta (thread | busy << 7 | section << 8 | depth << 16 | callers << 24), where, then depth words of that
 *   thread's call stack by original address (perf_push's or perf_stack_source's for the game thread, or the thread's own ring,
 *   perf_thread_stack), then `callers` words: the exe offsets of the host functions that called the one at `where`, innermost
 *   first (perf_where.c perf_callers; none on a 32-bit build or in a file from before them)
 * busy: the thread used the processor for most of the time since its last sample. Not busy and not inside a system DLL
 * means Windows had not run it (it was ready but descheduled): the report names that an OS stall.
 * `where` is an offset in the exe; bit 31 set means the thread was inside a system DLL (a wait, a file read) and the
 * offset is the nearest caller in the exe found on its stack. The file starts with "PRF1", the exe's size, the period,
 * the number of sections and their names (32 bytes each). The time the threads were held is logged: the sampler's own
 * cost. This replaces runtime/prof_sample.c (counts by address only, Dreamcast kit only, 1 ms at best). Where a thread is
 * comes from perf_where.c (64-bit: unwound by the tables). */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <windows.h>
#include <intrin.h>
#include <timeapi.h>
#include "base.h"
#include "console.h"
#include "perf.h"

#pragma comment(lib, "winmm.lib")
#define WORDS_MAX (32u << 20) /* 128 MB, taken only with --perf-sample: five minutes at 2,000 samples a second on two threads, or two at 400 on twenty threads with their stacks */
#define HEAD 5u
#define CALLERS 4u /* host callers kept per sample (perf_callers) */

int g_perf_on, g_perf_frames;
u32 g_perf_tick, g_perf_depth, g_perf_stack[PERF_DEPTH], g_perf_from;
volatile int g_perf_live;
static u32 (*g_stack_copy)(u32 *out, u32 max);
static void (*g_kit_report)(void);
#define g_from g_perf_from

static u32 g_us, g_plant_us, g_plant_sys_us, *g_w, g_nw, g_taken[PERF_THREADS], g_dropped, g_nsections, g_noslot, g_live_tick[2];
static const char *g_path;
static const char *const *g_section_names;
static int (*g_section_now)(void);
static HANDLE g_thread[PERF_THREADS];
static volatile LONG g_stop, g_started;
static u64 g_freq, g_t0, g_held;
static __declspec(thread) int t_kind = PERF_THREADS; /* which thread this is: the game's, the one showing, or another */
extern uintptr_t g_perf_base, g_perf_code; /* perf_where.c */
extern u32 g_perf_size, g_perf_code_size;
u32 perf_where(const CONTEXT *c, int busy);
u32 perf_callers(const CONTEXT *c, u32 *out, u32 max);
static u64 g_cycles[PERF_THREADS], g_tsc[PERF_THREADS]; /* a thread's processor time and the clock at its last sample */
static const u32 *g_ring[PERF_THREADS]; /* a thread's own call stack by original address, if it keeps one */
static const volatile unsigned *g_ringdepth[PERF_THREADS];
static u32 g_ringmask[PERF_THREADS];
static DWORD g_tid[PERF_THREADS];
static __declspec(thread) const u32 *t_ring;
static __declspec(thread) const volatile unsigned *t_ringdepth;
static __declspec(thread) u32 t_ringmask;

static u64 now(void)
{
    LARGE_INTEGER t;
    QueryPerformanceCounter(&t);
    return (u64)t.QuadPart;
}

static u32 us_since_start(void) { return (u32)((now() - g_t0) * 1000000u / g_freq); }

static void start_clock(void)
{
    LARGE_INTEGER f;
    const IMAGE_DOS_HEADER *dos;
    if (g_freq) return;
    QueryPerformanceFrequency(&f);
    g_freq = (u64)f.QuadPart;
    g_t0 = now();
    g_perf_base = (uintptr_t)GetModuleHandleW(NULL);
    dos = (const IMAGE_DOS_HEADER *)g_perf_base;
    const IMAGE_NT_HEADERS *nt = (const IMAGE_NT_HEADERS *)(g_perf_base + (u32)dos->e_lfanew); /* the 64-bit form on x64 */
    g_perf_size = nt->OptionalHeader.SizeOfImage;
    g_perf_code = g_perf_base + nt->OptionalHeader.BaseOfCode;
    g_perf_code_size = nt->OptionalHeader.SizeOfCode;
}

static void take(u32 which)
{
    CONTEXT c;
    u64 a = now();
    if (SuspendThread(g_thread[which]) == (DWORD)-1) return;
#ifdef _M_IX86
    c.ContextFlags = CONTEXT_CONTROL;
#else
    c.ContextFlags = CONTEXT_CONTROL | CONTEXT_INTEGER; /* the unwinder restores saved registers frame by frame */
#endif
    if (GetThreadContext(g_thread[which], &c) && g_nw + HEAD + PERF_DEPTH + CALLERS <= WORDS_MAX) {
        const u32 *ring = g_ring[which];
        u32 d = ring ? *g_ringdepth[which] : 0u, m = g_ringmask[which];
        u32 depth = ring ? (d < PERF_DEPTH ? d : PERF_DEPTH) : which != PERF_GAME ? 0u
                  : g_stack_copy ? g_stack_copy(g_w + g_nw + HEAD, PERF_DEPTH) : g_perf_depth < PERF_DEPTH ? g_perf_depth : PERF_DEPTH;
        u32 section = which == PERF_GAME && g_section_now ? (u32)g_section_now() & 0xffu : 0xffu;
        u32 *w = g_w + g_nw;
        ULONG64 cycles = 0;
        u64 tsc = __rdtsc();
        int busy;
        QueryThreadCycleTime(g_thread[which], &cycles);
        busy = g_tsc[which] && (cycles - g_cycles[which]) * 4u > (tsc - g_tsc[which]) * 3u; /* held ~10% of it */
        g_cycles[which] = cycles;
        g_tsc[which] = tsc;
        w[0] = (u32)((a - g_t0) * 1000000u / g_freq);
        w[1] = g_perf_tick;
        w[2] = port_vblank_count();
        w[3] = which | (busy ? 0x80u : 0u) | section << 8 | depth << 16;
        w[4] = perf_where(&c, busy);
        if (ring) { /* the innermost calls, outermost first as perf_push keeps them */
            if (depth > m + 1u) depth = m + 1u, w[3] = (w[3] & 0xffffu) | depth << 16;
            for (u32 k = 0; k < depth; k++) w[HEAD + k] = ring[(d - depth + k) & m];
        } else if (!g_stack_copy) {
            memcpy(w + HEAD, g_perf_stack, depth * sizeof *w);
        }
        depth = (w[3] >> 16) & 0xffu;
        {
            u32 nc = perf_callers(&c, w + HEAD + depth, CALLERS);
            w[3] |= nc << 24;
            g_nw += HEAD + depth + nc;
        }
        g_taken[which]++;
    } else {
        g_dropped++;
    }
    ResumeThread(g_thread[which]);
    g_held += now() - a;
}

static DWORD WINAPI sampler(void *arg)
{
    /* a high-resolution timer where Windows has one (10 1803 on); else Sleep(1) at a 1 ms scheduler tick */
    HANDLE timer = CreateWaitableTimerExW(NULL, NULL, 0x00000002u /* CREATE_WAITABLE_TIMER_HIGH_RESOLUTION */, TIMER_ALL_ACCESS);
    (void)arg;
    timeBeginPeriod(1);
    while (!g_stop) {
        LARGE_INTEGER due;
        due.QuadPart = -(LONGLONG)g_us * 10;
        if (timer && SetWaitableTimer(timer, &due, 0, NULL, NULL, FALSE)) WaitForSingleObject(timer, 100);
        else Sleep(1); /* not the tick: the sampler's own thread */
        if (port_vblank_count() < g_from) continue;
        if (!g_perf_live) g_live_tick[0] = g_perf_tick, g_perf_live = 1;
        g_live_tick[1] = g_perf_tick;
        for (u32 i = 0; i < PERF_THREADS; i++)
            if (g_thread[i]) take(i);
    }
    timeEndPeriod(1);
    if (timer) CloseHandle(timer);
    return 0;
}

void perf_thread_stack(const u32 *ring, const volatile unsigned *depth, unsigned mask)
{
    t_ring = ring, t_ringdepth = depth, t_ringmask = mask;
}

/* The sample buffer, taken at the first sampled thread, once the kit has mapped guest memory at its fixed addresses: taken
 * at the options, 128 MB landed from about 0x03000000 over the Dreamcast extra RAM's 0x08000000 (Power Stone 2, 2026-11-30). */
static int take_buffer(void)
{
    u32 *w = g_w ? NULL : malloc(WORDS_MAX * sizeof *w);
    if (w && InterlockedCompareExchangePointer((void *volatile *)&g_w, w, NULL)) free(w);
    return g_w != NULL;
}

/* Registers the calling thread in slot `which`, or in a free slot from PERF_OTHER (PERF_ANY). A thread already in a slot
 * moves to the one asked for (a kit's thread registered as another can turn out to be the game's) and keeps its ring. */
void perf_thread(int which)
{
    HANDLE h;
    int from = t_kind;
    if (!g_perf_on || !take_buffer()) {
        if (which != PERF_ANY) t_kind = which; /* the named timers file their time by thread with no sampler too */
        return;
    }
    if (from == which || (which == PERF_ANY && from < PERF_THREADS)) return;
    if (which != PERF_ANY && g_thread[which]) return; /* another thread holds it */
    start_clock();
    if (from < PERF_THREADS) h = g_thread[from];
    else if (!DuplicateHandle(GetCurrentProcess(), GetCurrentThread(), GetCurrentProcess(), &h, 0, FALSE, DUPLICATE_SAME_ACCESS))
        return;
    if (which == PERF_ANY) {
        for (which = PERF_OTHER; which < PERF_THREADS; which++)
            if (!InterlockedCompareExchangePointer((void *volatile *)&g_thread[which], h, NULL)) break;
    } else if (InterlockedCompareExchangePointer((void *volatile *)&g_thread[which], h, NULL)) {
        which = PERF_THREADS;
    }
    if (which >= PERF_THREADS) {
        InterlockedIncrement((volatile LONG *)&g_noslot); /* reported at the end: a thread the profile does not show */
        if (from >= PERF_THREADS) CloseHandle(h);
        return;
    }
    g_ringmask[which] = t_ringmask, g_ringdepth[which] = t_ringdepth, g_ring[which] = t_ring;
    g_tid[which] = GetCurrentThreadId();
    if (from < PERF_THREADS) g_thread[from] = NULL, g_ring[from] = NULL;
    t_kind = which;
    if (!InterlockedExchange(&g_started, 1)) CloseHandle(CreateThread(NULL, 0, sampler, NULL, 0, NULL));
}

void perf_kit_report(void (*fn)(void)) { g_kit_report = fn; }

void perf_stack_source(u32 (*copy)(u32 *out, u32 max)) { g_stack_copy = copy; }

void perf_sections(int (*section_now)(void), const char *const *names, int count)
{
    g_section_names = names;
    g_nsections = (u32)count;
    g_section_now = section_now;
}


static const char *const g_timer_names[PERF_TIMERS] = {"pacing sleep", "present", "wait to show", "save file read",
                                                       "audio put", "planted slow function", "planted system-call spin"};
#define TIMERS_ALL (PERF_TIMERS + PERF_KIT_TIMERS)
#define BAR_US 6670u /* port/tools/perf_report.py BAR_US */
static const char *const *g_kit_names;
static int g_kit_count;
static volatile LONG64 g_timer_sum[PERF_THREADS + 1][TIMERS_ALL], g_timer_frame[PERF_THREADS + 1][TIMERS_ALL];
static volatile LONG g_timer_calls[PERF_THREADS + 1][TIMERS_ALL], g_timer_longest[PERF_THREADS + 1][TIMERS_ALL];
static LONG64 g_timer_split[2][PERF_THREADS + 1][TIMERS_ALL]; /* by the shown frame each fell in: within the bar, over it */
static u32 g_split_frames[2];

void perf_kit_timers(const char *const *names, int count)
{
    g_kit_names = names;
    g_kit_count = count < PERF_KIT_TIMERS ? count : PERF_KIT_TIMERS;
}

static void split_timers(u32 make_us);
static u32 frame_timer_us(int which);
/* perf_trace.c, at each shown frame: its present and wait-to-show time, then the timers' split by the bar */
void perf_frame_timers(u32 make_us, u32 *present_us, u32 *show_wait_us)
{
    *present_us = frame_timer_us(PERF_T_PRESENT); /* every thread's, since the last shown frame */
    *show_wait_us = frame_timer_us(PERF_T_SHOW_WAIT);
    split_timers(make_us);
}

u32 perf_now_us(void)
{
    start_clock();
    return us_since_start();
}

static u32 frame_timer_us(int which)
{
    LONG64 t = 0;
    for (int k = 0; k <= PERF_THREADS; k++) t += g_timer_frame[k][which];
    return (u32)((u64)t * 1000000u / g_freq);
}

/* At each shown frame (from --perf-from on): the timers' time since the last one goes to that frame's side of the bar. */
static void split_timers(u32 make_us)
{
    int over = make_us > BAR_US;
    g_split_frames[over]++;
    for (int k = 0; k <= PERF_THREADS; k++)
        for (int i = 0; i < TIMERS_ALL; i++) g_timer_split[over][k][i] += InterlockedExchange64(&g_timer_frame[k][i], 0);
}

u64 perf_timer_clock(void)
{
    start_clock();
    return port_vblank_count() < g_from ? 0 : now();
}

void perf_timer_add(int which, u64 began)
{
    u64 d = now() - began;
    if ((unsigned)which >= (unsigned)TIMERS_ALL) return;
    InterlockedExchangeAdd64(&g_timer_sum[t_kind][which], (LONG64)d);
    InterlockedExchangeAdd64(&g_timer_frame[t_kind][which], (LONG64)d);
    InterlockedIncrement(&g_timer_calls[t_kind][which]);
    if ((LONG)d > g_timer_longest[t_kind][which]) g_timer_longest[t_kind][which] = (LONG)d;
}

/* The planted slow function: named in port.map like any other, so the report must rank it first. */
__declspec(noinline) void perf_planted_slow_function(u32 us)
{
    static u64 per_us; /* processor clock counts in a microsecond, measured once over 2 ms */
    u64 from;
    start_clock();
    if (!per_us) {
        u64 t = now(), c = __rdtsc();
        while (now() - t < g_freq / 500u) {
        }
        per_us = (__rdtsc() - c) / 2000u + 1u;
    }
    from = __rdtsc();
    while (__rdtsc() - from < (u64)us * per_us) { /* in its own code: a spin on a clock read sits in the system */
    }
}

/* The second plant: the same time spent inside system calls (the clock read). The report must not give it to another
 * function: it shows under this name, or as time in the kernel whose caller is not known. */
__declspec(noinline) void perf_planted_system_call(u32 us)
{
    u64 end;
    start_clock();
    end = now() + (u64)us * g_freq / 1000000u;
    while (now() < end) {
    }
}

void perf_plant(void)
{
    if (port_vblank_count() < g_from) return;
    if (g_plant_us) {
        u64 t = perf_timer_begin();
        perf_planted_slow_function(g_plant_us);
        perf_timer_end(PERF_T_PLANT, t);
    }
    if (g_plant_sys_us) {
        u64 t = perf_timer_begin();
        perf_planted_system_call(g_plant_sys_us);
        perf_timer_end(PERF_T_PLANT_SYS, t);
    }
}

static void write_samples(void)
{
    FILE *f;
    u32 head[5];
    char name[32];
    if (!g_path || !g_w || fopen_s(&f, g_path, "wb") || !f) return;
    head[0] = 0x31465250u; /* "PRF1" */
    head[1] = g_perf_size;
    head[2] = g_us;
    head[3] = g_nsections;
    head[4] = g_nw;
    fwrite(head, sizeof head, 1, f);
    for (u32 i = 0; i < g_nsections; i++) {
        memset(name, 0, sizeof name);
        strncpy_s(name, sizeof name, g_section_names[i], _TRUNCATE);
        fwrite(name, sizeof name, 1, f);
    }
    fwrite(g_w, sizeof *g_w, g_nw, f);
    fclose(f);
}

void perf_report(void)
{
    if (g_perf_on && g_started) {
        u32 n = 0;
        for (int k = 0; k < PERF_THREADS; k++) n += g_taken[k];
        g_stop = 1;
        Sleep(20); /* the sampler's last pass */
        write_samples();
        port_log("perf: %u samples of the game thread and %u of the thread showing frames, one every %u us from vertical "
                 "blank %u; %u dropped; the threads were held %.1f ms in all (%.2f us a sample)\n", g_taken[PERF_GAME],
                 g_taken[PERF_SHOW], g_us, g_from, g_dropped, (double)g_held * 1000.0 / (double)g_freq,
                 n ? (double)g_held * 1000000.0 / (double)g_freq / (double)n : 0.0);
        if (g_noslot) port_log("perf: %u threads asked for a sampler slot and got none (all %d are taken)\n", g_noslot, PERF_THREADS);
        for (int k = 0; k < PERF_THREADS; k++)
            if (g_taken[k]) port_log("perf: %u samples of thread %d (host thread %lu)\n", g_taken[k], k, g_tid[k]);
        port_log("perf: sampled ticks %u to %u\n", g_live_tick[0], g_live_tick[1]);
        if (g_kit_report) g_kit_report();
    }
    if (g_perf_on && g_split_frames[0] + g_split_frames[1])
        port_log("perf: timer frames: %u within the bar, %u over it (made in over %u us)\n", g_split_frames[0], g_split_frames[1], BAR_US);
    for (int k = 0; g_perf_on && k <= PERF_THREADS; k++)
        for (int i = 0; i < TIMERS_ALL; i++)
            if (g_timer_calls[k][i])
                port_log("perf: timer %s %s: %.1f ms in %u calls, longest %.2f ms; %.1f ms in frames within the bar, %.1f ms in "
                         "frames over it\n", k == PERF_GAME ? "game" : k == PERF_SHOW ? "show" : "other",
                         i < PERF_TIMERS ? g_timer_names[i] : i - PERF_TIMERS < g_kit_count ? g_kit_names[i - PERF_TIMERS] : "kit",
                         (double)g_timer_sum[k][i] * 1000.0 / (double)g_freq, (u32)g_timer_calls[k][i],
                         (double)g_timer_longest[k][i] * 1000.0 / (double)g_freq, (double)g_timer_split[0][k][i] * 1000.0 / (double)g_freq,
                         (double)g_timer_split[1][k][i] * 1000.0 / (double)g_freq);
    if (g_plant_sys_us) port_log("perf: planted system-call spin, %u us in every tick\n", g_plant_sys_us);
    if (g_plant_us) port_log("perf: planted slow function, %u us in every tick\n", g_plant_us);
    perf_trace_write();
}

int perf_option(const char *arg, const char *value)
{
    if (!value) return 0;
    if (!strcmp(arg, "--perf-sample") || !strcmp(arg, "--prof-sample")) { /* the second: prof_sample.c's old name */
        g_us = (u32)strtoul(value, NULL, 10);
        if (g_us && g_us < 100u) g_us = 100u;
        g_perf_on = g_us != 0; /* the buffer is taken later, at the first sampled thread (take_buffer) */
        return 2;
    }
    if (!strcmp(arg, "--perf-samples") || !strcmp(arg, "--prof-samples")) {
        g_path = value;
        return 2;
    }
    if (perf_trace_option(arg, value)) return 2; /* --play-frames, --perf-from load+N */
    if (!strcmp(arg, "--perf-from")) {
        g_from = (u32)strtoul(value, NULL, 10);
        return 2;
    }
    if (!strcmp(arg, "--perf-plant-sys")) return g_plant_sys_us = (u32)strtoul(value, NULL, 10), 2;
    if (!strcmp(arg, "--perf-plant")) {
        g_plant_us = (u32)strtoul(value, NULL, 10);
        return 2;
    }
    return 0;
}
