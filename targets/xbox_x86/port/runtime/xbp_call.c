/* Calls between translated functions (xb_rt.h's xb_call and xb_calli): the target is found in gen/tables.c's sorted
 * table and its translated body, its host role (a cut library's API) or its loud stop (the translator refused it) runs.
 * A code export of the kernel reached through a pointer (its thunk slot holds 0x80000000 | ordinal) is the kernel's
 * host call. The call stack, the last calls and the functions touched are kept for the run's report.
 *
 * Nearest existing: targets/gamecube_ppc/port/runtime/gc_call.c (a slot per text word, PowerPC argument records); an
 * x86 function takes the whole register file and its stack, so the table is searched by address. */
#include <windows.h>
#include <stdlib.h>
#include <string.h>
#include "xbp.h"
#include "base.h"

XbCpu xbp_cpu;
static u8 *s_touched;
static u32 s_ntouched;
static u64 s_calls, s_ticks;
#define STACK_N 512u
static u32 s_stack0[STACK_N], *s_stack = s_stack0, s_depth;
#define RING_N 64u
static u32 s_ring[RING_N], s_ring_at;

int xbp_call_init(void)
{
    for (u32 i = 1; i < xbp_fn_count; i++)
        if (xbp_fn_table[i - 1].addr >= xbp_fn_table[i].addr) return 0;
    s_touched = (u8 *)calloc(xbp_fn_count ? xbp_fn_count : 1u, 1);
    return s_touched != NULL;
}

static const XbpFn *find(u32 t)
{
    u32 lo = 0, hi = xbp_fn_count;
    while (lo < hi) {
        u32 mid = (lo + hi) / 2u;
        if (xbp_fn_table[mid].addr < t) lo = mid + 1u;
        else hi = mid;
    }
    return lo < xbp_fn_count && xbp_fn_table[lo].addr == t ? &xbp_fn_table[lo] : NULL;
}

static int kernel_target(XbCpu *c, u32 t)
{
    u32 o = t ^ 0x80000000u;
    if (o >= XBP_KORD_MAX || !xbp_kernel_fns[o]) return 0;
    xbp_kernel_fns[o](c);
    return 1;
}

/* XBP_TRACE_CALLS=lo-hi (hex) logs each call into [lo, hi): depth, its first three stack arguments, eax on return */
static u32 s_tr_lo = 1, s_tr_hi, s_tr_n;

static int traced(u32 t)
{
    if (s_tr_lo == 1) {
        char v[64] = {0};
        s_tr_lo = 0;
        if (GetEnvironmentVariableA("XBP_TRACE_CALLS", v, sizeof v)) sscanf_s(v, "%x-%x", &s_tr_lo, &s_tr_hi);
    }
    return t >= s_tr_lo && t < s_tr_hi && s_tr_n < 20000u;
}

static void run(XbCpu *c, const XbpFn *f, u32 t)
{
    u32 i = (u32)(f - xbp_fn_table);
    int tr = traced(t);
    if (tr) s_tr_n++, port_log("call %*s%08x (%08x %08x %08x) ecx %08x\n", (int)(s_depth % 40u), "", t, rd32(c->esp + 4u),
                              rd32(c->esp + 8u), rd32(c->esp + 12u), c->ecx);
    if (!s_touched[i]) s_touched[i] = 1, s_ntouched++;
    s_calls++;
    s_ring[s_ring_at++ % RING_N] = t;
    if (s_depth < STACK_N) s_stack[s_depth] = t;
    if (++s_depth > 20000u) xbp_stop("deep_recursion", "the call depth passed 20000", t);
    if (f->role == XBP_ROLE_KERNEL_JMP) {
        if (!kernel_target(c, XBP_KSEG | f->purge)) xbp_stop("kernel", f->name, f->purge);
    } else if (f->role == XBP_ROLE_LIBC) {
        xbp_libc(f, c);
    } else if (f->role && f->role != XBP_ROLE_REFUSED && xbp_role_cut(f->role)) xbp_role(f, c);
    else if (f->fn) f->fn(c);
    else xbp_stop("untranslated", f->name ? f->name : "the translator refused this function", t);
    s_depth--;
    if (tr) port_log("ret  %*s%08x -> %08x\n", (int)(s_depth % 40u), "", t, c->eax);
}

void xb_call(XbCpu *c, u32 target)
{
    const XbpFn *f = find(target);
    if (!f) {
        if (kernel_target(c, target)) return;
        xbp_stop("missing_function", "a call target the tables lack", target);
    }
    run(c, f, target);
}

void xb_calli(XbCpu *c, u32 target, u32 site)
{
    const XbpFn *f = find(target);
    if (!f) {
        if (kernel_target(c, target)) return;
        port_log("indirect call or jump at %08x\n", site);
        xbp_stop("missing_function", "an indirect target the tables lack", target);
    }
    run(c, f, target);
}

/* Every 16384th backward jump the console's interrupts that are due run (xbp_interrupts): a loop that spins on a
 * counter the vertical-blank callback moves sees it move, and a higher priority thread whose wait ended runs at once
 * (xbp_thread_preempt). Every 262144th the running thread's time slice ends
 * (xbp_thread_slice): a thread that spins on a flag another thread sets lets that thread run, as the console's
 * preemptive scheduler would. Counted in backward jumps, so a run repeats exactly. */
void xb_tick(XbCpu *c, u32 esp)
{
    if ((++s_ticks & 0x3FFFu) == 0) {
        xbp_disc_io_poll();
        if (c->irq_disabled) return;
        xbp_interrupts(c, esp);
        if ((s_ticks & 0x3FFFFu) == 0) xbp_thread_slice();
        else xbp_thread_preempt();
    }
}

void xb_divide_fault(XbCpu *c, u32 addr)
{
    (void)c;
    xbp_stop("divide_fault", "a divide by zero or a quotient too big (the console raises #DE)", addr);
}

void xb_x87_stop(XbCpu *c, const char *why)
{
    (void)c;
    xbp_stop("x87", why, 0);
}

u32 xbp_guest_call(XbCpu *c, u32 fn, u32 n, const u32 *args)
{
    u32 sp = c->esp;
    for (u32 i = n; i-- > 0;) {
        c->esp -= 4u;
        wr32(c->esp, args[i]);
    }
    c->esp -= 4u;
    wr32(c->esp, 0xFFFFFFF0u); /* the return address nothing reads: the host's C stack returns */
    xb_call(c, fn);
    c->esp = sp;
    return c->eax;
}

void xbp_call_bind(u32 *stack, u32 depth) { s_stack = stack, s_depth = depth; }
u32 xbp_call_depth_get(void) { return s_depth; }
void xbp_call_depth_set(u32 depth) { s_depth = depth; }

void xbp_trace_dump(void)
{
    const XbCpu *c = xbp_cur_cpu();
    char line[1024];
    int n = sprintf_s(line, sizeof line, "call stack (%u deep, innermost last):", s_depth);
    for (u32 i = s_depth > 24u ? s_depth - 24u : 0; i < s_depth && i < STACK_N && n < 900; i++)
        n += sprintf_s(line + n, sizeof line - n, " %08x", s_stack[i]);
    port_log("%s\n", line);
    n = sprintf_s(line, sizeof line, "last calls (oldest first):");
    for (u32 i = 0; i < 32u && n < 900; i++) n += sprintf_s(line + n, sizeof line - n, " %08x", s_ring[(s_ring_at - 32u + i) % RING_N]);
    port_log("%s\n", line);
    port_log("registers: eax %08x ecx %08x edx %08x ebx %08x esp %08x ebp %08x esi %08x edi %08x\n", c->eax, c->ecx, c->edx,
             c->ebx, c->esp, c->ebp, c->esi, c->edi);
    port_log("pcr: tls array %08x -> %08x, current thread %08x (tls %08x), tls index %u\n", rd32(c->fs_base + 4u),
             rd32(rd32(c->fs_base + 4u)), rd32(c->fs_base + 0x28u), rd32(rd32(c->fs_base + 0x28u) + 0x28u),
             xbp_xbe.tls ? rd32(rd32(xbp_xbe.tls + 8u)) : 0);
}

void xbp_call_report(void)
{
    FILE *f = NULL;
    char p[600];
    u32 roles = 0, refused = 0, translated = 0;
    for (u32 i = 0; i < xbp_fn_count; i++) {
        roles += xbp_fn_table[i].role != 0 && xbp_fn_table[i].role != XBP_ROLE_REFUSED &&
                 xbp_fn_table[i].role != XBP_ROLE_KERNEL_JMP && xbp_fn_table[i].role != XBP_ROLE_LIBC;
        translated += xbp_fn_table[i].fn != NULL;
        refused += xbp_fn_table[i].role == XBP_ROLE_REFUSED;
    }
    port_log("touched %u of %u functions (%u translated, %u cut at a library, %u refused); calls %llu, backward jumps %llu\n",
             s_ntouched, xbp_fn_count, translated, roles, refused, (unsigned long long)s_calls,
             (unsigned long long)s_ticks);
    sprintf_s(p, sizeof p, "%s.touched", port_log_path());
    if (!fopen_s(&f, p, "w") && f) {
        for (u32 i = 0; i < xbp_fn_count; i++)
            if (s_touched[i]) fprintf(f, "%08x%s%s\n", xbp_fn_table[i].addr, xbp_fn_table[i].name ? " " : "",
                                      xbp_fn_table[i].name ? xbp_fn_table[i].name : "");
        fclose(f);
    }
}
