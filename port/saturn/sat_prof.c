/* --prof-calls FILE: every guest call through tc_call (sat_call.c call_in), counted by its caller and its target, from the
 * measured segment's start (--perf-from: base/perf.c's g_perf_restarts; from the first call without it) to the exit. The
 * caller is the innermost open frame: the interpreted function the interpreter is in when the sampler keeps its calls
 * (sat.h sat_ist), else the CPU's innermost frame. port/tools/nativiser.py report shares the call path's sampled time out
 * to the callers by these counts (docs/NATIVISER.md, "The report"). Off (no option): sat_call.c tests one int per call.
 *
 * Nearest existing: port/runtime/prof_calls.c - the Dreamcast kit's --prof-calls, by target only and not linked into the
 * Saturn kit; the report needs the caller, so a call's cost goes to the function that makes it. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "sat.h"
#include "sat_cpu.h"
#include "sat_sys.h"
#include "perf.h"

SatCpu *sat_cpu_cur(void); /* sat_call.c */

int sat_prof_calls_on;
enum { SLOTS = 1 << 16 };
static struct {
    u32 from, to, n;
} *g_e;
static const char *g_path;
static u32 g_distinct, g_lost, g_seen, g_vb0;
static unsigned long long g_total;

void sat_prof_calls_option(const char *value)
{
    g_path = value && *value ? value : NULL;
    sat_prof_calls_on = g_path != NULL;
}

static u32 caller(void)
{
    const SatCpu *c = sat_cpu_cur();
    int id = (int)(c - g_cpu) & 1, n = sat_ist_n[id];
    if (sat_interp_depth[id] && sat_interp_depth[id] == (u32)c->depth && n > sat_ist_base[id] && n <= SAT_IST_MAX)
        return sat_ist[id][n - 1];
    return c->depth > 0 && c->depth <= 512 ? c->stack[c->depth - 1] : 0u;
}

void sat_prof_call(u32 target)
{
    u32 from = caller(), to = target & 0xdfffffffu, s;
    if (!g_e || g_seen != g_perf_restarts) { /* the first call, or a new measured segment: start again */
        if (!g_e && !(g_e = calloc(SLOTS, sizeof *g_e))) {
            sat_prof_calls_on = 0;
            return;
        }
        memset(g_e, 0, SLOTS * sizeof *g_e);
        g_seen = g_perf_restarts, g_vb0 = sat_vblank_count(), g_total = 0, g_distinct = g_lost = 0;
    }
    g_total++;
    s = (((from >> 1) * 2654435761u) ^ ((to >> 1) * 40503u)) & (SLOTS - 1u);
    while (g_e[s].n && (g_e[s].from != from || g_e[s].to != to)) s = (s + 1u) & (SLOTS - 1u);
    if (!g_e[s].n) {
        if (g_distinct >= SLOTS - 256u) {
            g_lost++;
            return;
        }
        g_distinct++;
        g_e[s].from = from, g_e[s].to = to;
    }
    g_e[s].n++;
}

void sat_prof_calls_report(void)
{
    FILE *f;
    u32 blanks;
    if (!g_path || !g_e) return;
    blanks = sat_vblank_count() - g_vb0;
    if (fopen_s(&f, g_path, "w") || !f) {
        port_log("prof-calls: cannot write %s\n", g_path);
        return;
    }
    fprintf(f, "# guest calls by caller and target over %u vertical blanks: caller target count\n", blanks);
    for (u32 s = 0; s < SLOTS; s++)
        if (g_e[s].n) fprintf(f, "%08x %08x %u\n", g_e[s].from, g_e[s].to, g_e[s].n);
    fclose(f);
    port_log("prof-calls: %llu calls over %u blanks, %u caller-target pairs (%u calls not kept: table full) to %s\n", g_total, blanks,
             g_distinct, g_lost, g_path);
}
