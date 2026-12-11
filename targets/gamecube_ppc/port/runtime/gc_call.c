/* Calls between translated functions: tc_call / tc_callf find the target in gen/tables.c (one slot per word of the text
 * range, so a call is one load), run its thunk or its host role, and keep the last call's r3, r4 and f1 for tc_lastr and
 * friends. A target the table lacks stops the run (missing_function) with the call stack and the last calls.
 *
 * Nearest existing: targets/xbox360_ppc/port/runtime/xb_call.c (the same job for the Xbox 360 kit, with guest threads,
 * imports and C++ exceptions); this one has one guest thread and no imports. */
#include <windows.h>
#include <stdlib.h>
#include <string.h>
#include "gc.h"
#include "base.h"

u32 gc_sp;
f64 gc_rf1;
f64 gc_rf2;
static u32 s_lo, s_words;
static const GcFn **s_slot;
static u32 s_last_r3, s_last_r4;
static f64 s_last_f1, s_last_f2;
static u8 *s_touched;
static u32 s_ntouched;
static volatile LONG64 s_calls;
#define STACK_N 512u
static u32 s_stack[STACK_N];
static volatile LONG s_depth;
#define RING_N 64u
static u32 s_ring[RING_N];
static volatile LONG s_ring_at;
/* GC_CALL_WATCH=ADDR[,ADDR..] (hex, up to 8): each call logs its frame, r3..r6, f1..f3 and its result, up to
 * GC_CALL_WATCH_N times (200); GC_CALL_WATCH_DUMP=N also logs N words at r3 after the call (a matrix it filled;
 * *N: at the word r3 points to);
 * GC_CALL_WATCH_FROM=FRAME starts at that frame */
static u32 s_cw[8], s_ncw, s_cw_left = 200u, s_cw_dump, s_cw_deref, s_cw_from;

static void watch_init(void)
{
    const char *w = getenv("GC_CALL_WATCH"), *n = getenv("GC_CALL_WATCH_N"), *d = getenv("GC_CALL_WATCH_DUMP"),
               *fr = getenv("GC_CALL_WATCH_FROM");
    for (char *e; w && *w && s_ncw < 8u; w = *e ? e + 1 : e) s_cw[s_ncw++] = (u32)strtoul(w, &e, 16);
    if (n) s_cw_left = (u32)atoi(n);
    if (d) s_cw_deref = *d == '*', s_cw_dump = (u32)atoi(d + s_cw_deref);
    if (fr) s_cw_from = (u32)atoi(fr);
}

static int watched(u32 t)
{
    for (u32 i = 0; i < s_ncw; i++)
        if (s_cw[i] == t) return s_cw_left > 0 && gc_frame_number() >= s_cw_from;
    return 0;
}

static void watch_log(u32 t, const TcArgs *a, const GcRet *o)
{
    char line[600];
    int n;
    u32 at = s_cw_deref && a->r[0] >> 31 && gc_ram(a->r[0], 4) ? rd32(a->r[0]) : a->r[0];
    if (!(at >> 31) || !gc_ram(at, 4u * s_cw_dump)) at = 0x80000000u; /* not a pointer: the dump shows low memory */
    if (!o) {
        for (u32 i = 0; s_cw_deref && i < s_cw_dump && i < 32u; i++) port_log("  in %08x: %08x\n", at + 4u * i, rd32(at + 4u * i));
        port_log("call %08x frame %u depth %ld: r3 %08x r4 %08x r5 %08x r6 %08x f1 %g f2 %g f3 %g\n", t, gc_frame_number(),
                 (long)s_depth, a->r[0], a->r[1], a->r[2], a->r[3], a->f[0], a->f[1], a->f[2]);
        return;
    }
    s_cw_left--;
    n = sprintf_s(line, sizeof line, "  ret %08x: kind %u r3 %08x f1 %g", t, o->kind, o->r3, o->f1);
    for (u32 i = 0; i < s_cw_dump && i < 32u && n < 500; i++) {
        u32 w = rd32(at + 4u * i);
        f32 f;
        memcpy(&f, &w, 4);
        n += sprintf_s(line + n, sizeof line - n, " %g", (double)f);
    }
    port_log("%s\n", line);
}

int gc_call_init(void)
{
    u32 lo = 0xFFFFFFFFu, hi = 0;
    for (unsigned i = 0; i < gc_fn_count; i++) {
        if (gc_fn_table[i].addr < lo) lo = gc_fn_table[i].addr;
        if (gc_fn_table[i].addr > hi) hi = gc_fn_table[i].addr;
    }
    if (!gc_fn_count || hi < lo) return 0;
    s_lo = lo;
    s_words = (hi - lo) / 4u + 1u;
    s_slot = (const GcFn **)calloc(s_words, sizeof *s_slot);
    s_touched = (u8 *)calloc(gc_fn_count, 1);
    if (!s_slot || !s_touched) return 0;
    watch_init();
    for (unsigned i = 0; i < gc_fn_count; i++) s_slot[(gc_fn_table[i].addr - lo) / 4u] = &gc_fn_table[i];
    return 1;
}

static const GcFn *find(u32 t)
{
    u32 k;
    if (t - 0xC0000000u < GC_MEM1_SIZE) t -= 0x40000000u; /* the uncached view of the same code */
    k = (t - s_lo) / 4u;
    return (t & 3u) == 0 && t >= s_lo && k < s_words ? s_slot[k] : NULL;
}

static void call(u32 target, const TcArgs *a, GcRet *o)
{
    const GcFn *f = find(target);
    if (!f && gc_rel_section_count) f = find(gc_rel_entry(target));
    LONG d;
    int w = s_ncw && watched(target);
    s_ring[(u32)InterlockedIncrement(&s_ring_at) % RING_N] = target;
    if (!f) gc_stop("missing_function", "a call target the tables lack", target);
    if ((u64)InterlockedIncrement64(&s_calls) % 512u == 0 || gc_irq_ready) gc_irq_poll(); /* a call is where an interrupt is taken */
    if (!s_touched[f - gc_fn_table]) {
        s_touched[f - gc_fn_table] = 1;
        s_ntouched++;
    }
    d = InterlockedIncrement(&s_depth);
    if ((u32)d <= STACK_N) s_stack[d - 1] = target;
    if (d > 20000) gc_stop("deep_recursion", "the call depth passed 20000", target);
    o->kind = 0;
    /* r3, r4 and f1 as the callee found them: what a caller reads after a callee that leaves them (a void one, or
     * MusyX's hwTransAddr, a bare blr that returns its r3) unless its own calls or its result replace them */
    s_last_r3 = a->r[0], s_last_r4 = a->r[1], s_last_f1 = a->f[0];
    if (w) watch_log(target, a, NULL);
    gc_rf2 = a->f[1]; /* f2 as the callee found it, unless the body hands back its own (tc_xrf(2u, f2)) */
    gc_in_r12 = a->r12[0]; /* read by the callee at entry (tc_inr(12u)) before any call of its own */
    if (f->role) gc_role(f, a, o);
    else f->fn(a, o);
    s_last_f2 = gc_rf2;
    if (w) watch_log(target, a, o);
    InterlockedDecrement(&s_depth);
    if (o->kind == 1) s_last_r3 = o->r3;
    else if (o->kind == 2) s_last_f1 = o->f1;
    else if (o->kind == 3) s_last_r3 = o->r3, s_last_r4 = o->r4;
    else if (o->kind == 4) s_last_r3 = o->r3, s_last_f1 = o->f1;
}

u32 gc_in_r12;

u32 tc_call(u32 target, const TcArgs *args)
{
    GcRet o;
    call(target, args, &o);
    return s_last_r3;
}

f64 tc_callf(u32 target, const TcArgs *args)
{
    GcRet o;
    call(target, args, &o);
    return s_last_f1;
}

u32 tc_lastr(void) { return s_last_r3; }
u32 tc_lastr4(void) { return s_last_r4; }
f64 tc_lastf(void) { return s_last_f1; }
f64 tc_lastf2(void) { return s_last_f2; }
u32 gc_call_depth(void) { return (u32)s_depth; }
void gc_call_depth_set(u32 depth) { s_depth = (LONG)depth; }
u64 gc_call_count(void) { return (u64)s_calls; }

void gc_trace_dump(void)
{
    LONG d = s_depth, at = s_ring_at;
    char line[1024];
    int n = 0;
    n += sprintf_s(line + n, sizeof line - n, "call stack (%ld deep, innermost last):", d);
    for (LONG i = d > 24 ? d - 24 : 0; i < d && i < (LONG)STACK_N && n < 900; i++) n += sprintf_s(line + n, sizeof line - n, " %08x", s_stack[i]);
    port_log("%s\n", line);
    n = sprintf_s(line, sizeof line, "last calls (oldest first):");
    for (u32 i = 0; i < 32u && n < 900; i++) n += sprintf_s(line + n, sizeof line - n, " %08x", s_ring[(u32)(at - 31 + (LONG)i) % RING_N]);
    port_log("%s\n", line);
}

void gc_call_report(void)
{
    FILE *f = NULL;
    char p[600];
    unsigned roles = 0;
    for (unsigned i = 0; i < gc_fn_count; i++) roles += gc_fn_table[i].role != 0;
    port_log("touched %u of %u functions (%u translated, %u host roles); calls %lld\n", s_ntouched, gc_fn_count, gc_fn_count - roles,
             roles, (long long)s_calls);
    sprintf_s(p, sizeof p, "%s.touched", port_log_path());
    if (!fopen_s(&f, p, "w") && f) {
        for (unsigned i = 0; i < gc_fn_count; i++)
            if (s_touched[i]) fprintf(f, "%08x%s\n", gc_fn_table[i].addr, gc_fn_table[i].fn ? "" : " role");
        fclose(f);
    }
}
