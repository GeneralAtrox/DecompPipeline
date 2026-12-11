/* xb_wait.c: the kit's side of the nativiser's wait_loops transform on the Xbox 360 (port/tools/nativiser_wait_flow.py,
 * docs/NATIVISER.md "Wait loops").
 *
 * A wait loop in translated C reads guest memory until another guest thread changes it (Full Auto's main thread waits
 * on the counter at 826f8db0 in 82190328). Each guest thread runs on a host thread, so the value changes when the other
 * thread writes it, at whatever pass of the loop that is; nothing in the loop's own pass can make it change. The
 * generated loop calls xb_wait_pass after a pass that goes round again, with the values its exit tests read on that
 * pass. A pass whose values are those of the pass before it at the same loop on the same thread is idle: after
 * IDLE_PAUSE idle passes in a row each further one is followed by the CPU's pause hint, 1, then 4 (IDLE_MORE), then 16
 * (IDLE_MOST) of them as the run of idle passes grows: well under a microsecond, so the loop still sees the change at
 * once. Any change of value starts the count again, so a loop that works (its reads change) never pauses. A pause
 * between two passes is what the host scheduler can already do at any instruction: the values the loop reads, the pass
 * it leaves on and everything after it are those of a run without the pause; only the spinning is gentler.
 *
 * The core is never given away. Full Auto (2026-12-09) with SwitchToThread after 256 idle passes raced slower (p99 35
 * and 59 ms against 27 to 29 ms): a waiter that hands its core to a ready thread wakes up a time slice late. The pause
 * hint keeps the waiter on its core and stops it taking issue slots and the polled cache line from a thread sharing it.
 *
 * --wait-loops off: no pause (the same passes as a build without the transform); the counts are still logged. At exit
 * the log has "wait loops: N loop(s) over F blanks" and per loop "wait loop FN#L: P passes went round, Q passes paused
 * (H pause hints, T ms idle)", read by nativiser_wait.run_counts for the report.
 *
 * Nearest existing: xb_wait_stats.h (XB_WAIT_STATS), which times the kit's own waits on the game's objects; a loop in
 * the game's code that spins on memory never reaches it. */
#include <windows.h>
#include <intrin.h>
#include <string.h>
#include "xb.h"

enum { SITES = 256, IDLE_PAUSE = 16, IDLE_MORE = 256, IDLE_MOST = 4096 };

typedef struct {
    volatile LONG fn, loop;
    volatile LONG64 passes, paused, hints, ticks;
} WaitSite;

static WaitSite g_site[SITES];
static volatile LONG g_nsite, g_lost;
static SRWLOCK g_lock = SRWLOCK_INIT;
static int g_off;
static unsigned g_frame0 = ~0u;

static __declspec(thread) struct {
    int site;          /* the last loop this thread passed through, -1 none */
    unsigned long long hash;
    unsigned idle;     /* idle passes in a row */
    LONG64 t0;         /* the last idle pass (QueryPerformanceCounter) */
} t_w = {-1, 0, 0, 0};

void xb_wait_option(const char *v) { g_off = v && !strcmp(v, "off"); } /* --wait-loops pause (default) | off */

static int site_of(u32 fn, u32 loop)
{
    LONG n = g_nsite, i;
    for (i = 0; i < n; i++)
        if ((u32)g_site[i].fn == fn && (u32)g_site[i].loop == loop) return i;
    AcquireSRWLockExclusive(&g_lock);
    for (n = g_nsite, i = 0; i < n; i++)
        if ((u32)g_site[i].fn == fn && (u32)g_site[i].loop == loop) break;
    if (i == n && n < SITES) {
        g_site[n].fn = (LONG)fn, g_site[n].loop = (LONG)loop;
        InterlockedExchange(&g_nsite, n + 1);   /* published after the row is filled */
    }
    ReleaseSRWLockExclusive(&g_lock);
    if (i >= SITES) {
        InterlockedIncrement(&g_lost);
        return -1;
    }
    if (g_frame0 == ~0u) g_frame0 = xb_frame_number();
    return i;
}

/* After a pass of loop `loop` of function fn that goes round again: the n values its exit tests read on that pass. */
void xb_wait_pass(u32 fn, u32 loop, const u64 *v, u32 n)
{
    unsigned long long h = 1469598103934665603ull;
    int s;
    u32 i;
    for (i = 0; i < n; i++) h = (h ^ v[i]) * 1099511628211ull;
    s = t_w.site >= 0 && (u32)g_site[t_w.site].fn == fn && (u32)g_site[t_w.site].loop == loop ? t_w.site : site_of(fn, loop);
    if (s < 0) return;   /* table full: no pause */
    InterlockedIncrement64(&g_site[s].passes);
    if (s != t_w.site || h != t_w.hash) {   /* another loop, or a value changed: this pass did something */
        t_w.site = s, t_w.hash = h, t_w.idle = 0;
        return;
    }
    {   /* idle: the time since the idle pass before is time spent waiting (none counted after the loop leaves) */
        LARGE_INTEGER t;
        QueryPerformanceCounter(&t);
        if (t_w.idle++) InterlockedAdd64(&g_site[s].ticks, t.QuadPart - t_w.t0);
        t_w.t0 = t.QuadPart;
    }
    if (g_off || t_w.idle < IDLE_PAUSE) return;
    n = t_w.idle < IDLE_MORE ? 1u : t_w.idle < IDLE_MOST ? 4u : 16u;
    InterlockedIncrement64(&g_site[s].paused);
    InterlockedAdd64(&g_site[s].hints, n);
    for (i = 0; i < n; i++) _mm_pause();
}

void xb_wait_report(void)
{
    LARGE_INTEGER f;
    LONG n = g_nsite, i;
    if (!n) return;
    QueryPerformanceFrequency(&f);
    port_log("wait loops: %ld loop(s) over %u blanks (%ld not kept: table full)%s\n", n,
             g_frame0 == ~0u ? 0u : xb_frame_number() - g_frame0, g_lost, g_off ? ", --wait-loops off" : "");
    for (i = 0; i < n; i++)
        port_log("wait loop %08x#%u: %lld passes went round, %lld passes paused (%lld pause hints, %.1f ms idle)\n", (u32)g_site[i].fn,
                 (u32)g_site[i].loop, (long long)g_site[i].passes, (long long)g_site[i].paused, (long long)g_site[i].hints,
                 (double)g_site[i].ticks * 1000.0 / (double)f.QuadPart);
}
