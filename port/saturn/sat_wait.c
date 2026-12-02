/* The kit's side of the nativiser's wait_loops transform (port/tools/nativiser_wait.py, docs/NATIVISER.md "Wait loops").
 *
 * A wait loop in translated C reads work RAM and changes nothing until what it reads changes. Between the machine's
 * events nothing can change it: interrupts, the other SH-2 and the blank come only at a tc_spin (a quantum of sat_steps
 * reached: tc_steps, sat_steps_slow), at a busy poll (every 65,536th plain read: sat_mem.c rd8/16/32) or at a hint (a
 * cache-through read). So each pass between two events reads the same value, takes the same branch and leaves the same
 * registers, and differs from the pass before only in the counts it adds: K steps and its reads (g_reads, the ring of
 * the last reads). The generated loop calls sat_wait_pass after a pass that goes round again; it adds the counts of
 * every further pass that cannot reach an event, at once, and the loop's next real pass is the one that reaches it, at
 * the same count, from the same code point, as without the transform. The exit value, the pass the loop exits on and
 * everything the game and the kit can read afterwards are the same; only the host's time spinning is gone.
 *
 * An event can come inside a pass after its read (a spin at the tc_steps after it, which may run the blank's handler that
 * clears the flag): that pass goes round on the old value and the next one may see a new one. So a skip follows only a
 * clean pass: since the same loop's last call exactly one pass's counts were added (K steps, n reads: nothing else ran)
 * and neither count crossed its event boundary. After any event one more pass runs for real.
 *
 * A pass is skipped only while every read is plain work RAM (no cache-through bit: those reads are hand-over points,
 * sat_poll_hint) and neither count can reach its event inside the skipped passes: steps (interp time model) below the
 * next multiple of SAT_STEP_Q, reads below the next multiple of 65,536. Off (no "wait_loops" in game.json native)
 * nothing calls this. --time-model calls: tc_steps counts nothing, so only the reads bound a skip.
 *
 * The counts per loop are logged at exit ("wait loops:"), from the measured segment's start (--perf-from) as
 * --prof-calls is: real passes that went round again (each reached an event or could skip none) and passes skipped.
 * --wait-loops off runs every pass (the same build as the answer key: the counts are still logged).
 *
 * Nearest existing: sat_steps_advance (sat_interp.c), which this uses to add the steps (no spin is due inside them), and
 * vblank_waits (tools/gen_saturn.py), a loop named by hand in game.json that spins the machine at once: it changes the
 * time the game sees, this does not. */
#include <string.h>
#include "sat.h"
#include "sat_sys.h"
#include "perf.h"

u32 *sat_mem_reads_at(void); /* sat_mem.c: the plain-read count a busy poll is due by */

enum { SITES = 256 };
static struct {
    u32 fn, loop, r0;
    unsigned long long calls, passed, s0;
} g_site[SITES];
static int g_nsite, g_last, g_lost, g_off;
static u32 g_seen = 0xffffffffu, g_vb0;

void sat_wait_option(const char *v) { g_off = v && !strcmp(v, "off"); } /* --wait-loops skip (default) | off */

static int plain_ram(u32 a)
{
    if (a & 0x20000000u) return 0; /* cache-through: sat_poll_hint, a hand-over point */
    return a - 0x06000000u < 0x02000000u || a - SAT_WRAM_L_BASE < SAT_WRAM_SIZE;
}

static int site(u32 fn, u32 loop)
{
    if (g_seen != g_perf_restarts) { /* a new measured segment (or the first call): start the counts again */
        memset(g_site, 0, sizeof g_site);
        g_nsite = g_last = g_lost = 0, g_seen = g_perf_restarts, g_vb0 = sat_vblank_count();
    }
    if (g_nsite && g_site[g_last].fn == fn && g_site[g_last].loop == loop) return g_last;
    for (int i = 0; i < g_nsite; i++)
        if (g_site[i].fn == fn && g_site[i].loop == loop) return g_last = i;
    if (g_nsite >= SITES) {
        g_lost++;
        return -1;
    }
    g_site[g_nsite].fn = fn, g_site[g_nsite].loop = loop;
    return g_last = g_nsite++;
}

/* After a pass of loop `loop` of function fn that goes round again: steps K per pass (the tc_steps in its body), the
 * addresses of its n reads in their order. Adds the counts of the passes that cannot reach an event. */
void sat_wait_pass(u32 fn, u32 loop, u32 steps, const u32 *addr, u32 n)
{
    u32 *reads = sat_mem_reads_at(), skip, k = sat_time_calls ? 0u : steps;
    int s = site(fn, loop), clean;
    if (s < 0) return; /* table full: every pass runs */
    g_site[s].calls++;
    clean = g_site[s].calls > 1u && sat_steps - g_site[s].s0 == k && *reads - g_site[s].r0 == n &&
            g_site[s].s0 / SAT_STEP_Q == sat_steps / SAT_STEP_Q && g_site[s].r0 >> 16 == *reads >> 16;
    g_site[s].s0 = sat_steps, g_site[s].r0 = *reads; /* this pass's end: the next call's pass starts here */
    if (!clean || g_off || !n) return;
    for (u32 i = 0; i < n; i++)
        if (!plain_ram(addr[i])) return;
    skip = (0xffffu - (*reads & 0xffffu)) / n; /* the read that makes the count a multiple of 65,536 is a busy poll */
    if (k) {
        u32 lo = (u32)sat_steps & (SAT_STEP_Q - 1u), room = (SAT_STEP_Q - 1u - lo) / k; /* a multiple of Q is a spin */
        if (room < skip) skip = room;
    }
    if (!skip) return;
    if (k) sat_steps_advance((unsigned long long)skip * k); /* below the quantum: no spin */
    u32 total = skip * n, from = total > 8u ? total - 8u : 0u; /* the ring keeps the last 8 reads */
    for (u32 i = from; i < total; i++) sat_rd_ring[(sat_rd_n + i) & 7u] = addr[i % n];
    sat_rd_n += total;
    *reads += total;
    g_site[s].passed += skip, g_site[s].s0 = sat_steps, g_site[s].r0 = *reads; /* the skipped passes end here */
}

void sat_wait_report(void)
{
    if (!g_nsite) return;
    u32 blanks = sat_vblank_count() - g_vb0;
    port_log("wait loops: %d loop(s) over %u blanks (%d not kept: table full)\n", g_nsite, blanks, g_lost);
    for (int i = 0; i < g_nsite; i++)
        port_log("wait loop %08x#%u: %llu passes went round, %llu passes skipped\n", g_site[i].fn, g_site[i].loop, g_site[i].calls,
                 g_site[i].passed);
}
