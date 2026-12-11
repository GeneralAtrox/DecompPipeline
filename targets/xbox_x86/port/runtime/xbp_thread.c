/* The title's threads as host fibers, scheduled by priority as the console's kernel does: a thread runs until it
 * waits on something not yet signalled, delays, yields, is suspended or ends, or until its time slice ends
 * (xbp_thread_slice, counted in backward jumps) while another ready thread of its priority or higher waits; then the
 * ready threads of the highest priority run in turn. Waiting threads are given turns to check their waits. Each has its own registers (XbCpu),
 * guest stack, KTHREAD (with its TLS block) and call stack for the report; switching sets the processor block's
 * current thread. Thread 0 is the boot thread that runs the XBE's entry point. A round in which no thread made progress
 * sleeps until the nearest timeout, or, with none, stops the run as a deadlock naming what each thread waits on.
 *
 * Nearest existing: targets/gamecube_ppc/port/runtime/gc_thread.c (the Dolphin OS's threads as fibers, switched by
 * its own context calls); here the kernel's waits are the switch points. */
#include <windows.h>
#include <string.h>
#include <stdio.h>
#include <stdlib.h>
#include "xbp.h"
#include "base.h"

#define THREADS 64u
#define KTHREAD_BYTES 0x1000u
#define FIBER_RESERVE (128u << 20)
enum { T_FREE, T_READY, T_WAIT, T_DELAY, T_SUSPENDED, T_DONE };

typedef struct XbpThread {
    void *fiber;
    XbCpu cpu;
    u32 id, state, handle, kthread, sysr, start, ctx, stack_top, wait_on, depth, susp, stack_block, refs;
    s32 prio;
    u64 wake, ran_ms, turns;
    u32 stack[512];
} XbpThread;

static XbpThread s_t[THREADS];
static u32 s_n, s_cur, s_switches, s_made, s_ended;
static u64 s_idle_ms;
static void *s_sched;
static int s_progress;

XbCpu *xbp_cur_cpu(void) { return s_n ? &s_t[s_cur].cpu : &xbp_cpu; }
void xbp_thread_progress(void) { s_progress = 1; }

static void bind(XbpThread *t)
{
    u32 pcr = XBP_KBLK + XBP_K_PCR;
    wr32(pcr + 0x28u, t->kthread);
    /* NtTib.StackBase: the thread's TLS block ends there (KTHREAD.TlsData = StackBase - its size), and the compiler's
     * TLS reads [fs:[4] + _tls_index * 4] with the negative index the title's entry sets (-size / 4). */
    wr32(pcr + 4u, rd32(t->kthread + 0x1Cu)), wr32(pcr + 8u, rd32(t->kthread + 0x20u));
    xbp_call_bind(t->stack, t->depth);
}

__declspec(noreturn) void xbp_thread_exit(void)
{
    XbpThread *t = &s_t[s_cur];
    port_log("thread %u ended\n", t->id);
    t->state = T_DONE;
    s_ended++;
    wr32(t->kthread + 4u, 1); /* a wait on the thread is satisfied */
    s_progress = 1;
    SwitchToFiber(s_sched);
    xbp_stop("thread", "an ended thread was resumed", t->id);
}

static void WINAPI fiber_main(void *p)
{
    XbpThread *t = (XbpThread *)p;
    XbCpu *c = &t->cpu;
    if (t->id == 0) {
        c->esp -= 4u;
        wr32(c->esp, 0xFFFFFFF0u); /* the entry's return address: the host's C stack returns */
        xb_call(c, t->start);
    } else if (t->sysr) {
        u32 a[2] = {t->start, t->ctx};
        xbp_guest_call(c, t->sysr, 2, a); /* SystemRoutine(StartRoutine, StartContext) */
    } else {
        xbp_guest_call(c, t->start, 1, &t->ctx);
    }
    xbp_thread_exit();
}

static u32 available_slot(void)
{
    for (u32 i = 1; i < s_n; i++) {
        XbpThread *t = &s_t[i];
        XbpObj *obj = t->handle ? xbp_obj(t->handle) : NULL;
        if (t->state == T_DONE && !t->fiber && !t->refs && (!obj || obj->body != t->kthread)) return i;
    }
    if (s_n >= THREADS) xbp_stop("thread", "more guest threads than the kit holds", THREADS);
    return s_n;
}

static XbpThread *make(u32 slot, u32 kthread, u32 sysr, u32 start, u32 ctx, u32 stack_top)
{
    XbpThread *t = &s_t[slot];
    if (slot == s_n) s_n++;
    memset(t, 0, sizeof *t);
    t->id = s_made++, t->kthread = kthread, t->sysr = sysr, t->start = start, t->ctx = ctx, t->stack_top = stack_top;
    t->cpu.esp = stack_top - 16u, t->cpu.fs_base = XBP_KBLK + XBP_K_PCR;
    t->cpu.mxcsr = 0x1F80u, t->cpu.fcw = 0x27Fu, t->cpu.fempty = 0xFFu;
    t->fiber = CreateFiberEx(64u << 10, FIBER_RESERVE, FIBER_FLAG_FLOAT_SWITCH, fiber_main, t);
    if (!t->fiber) xbp_stop("thread", "no host fiber for a guest thread", t->id);
    t->state = T_READY;
    return t;
}

u32 xbp_thread_new(u32 sysr, u32 start, u32 ctx, u32 stack_size, u32 tls_size, int suspended)
{
    u32 h, kt, size, stk, tls = 0;
    XbpThread *t;
    u32 slot = available_slot();
    /* The body stays valid for handles and waits after exit. Use kernel space
     * already reserved for these objects so it cannot fragment title RAM. */
    h = xbp_obj_new(XBP_OBJ_THREAD, 6);
    kt = XBP_KBLK + XBP_K_THREADS + slot * KTHREAD_BYTES;
    memset(xbp_ram(kt, KTHREAD_BYTES), 0, KTHREAD_BYTES);
    size = ((stack_size < 0x10000u ? 0x10000u : stack_size) + 0xFFFFu) & ~0xFFFFu;
    stk = xbp_alloc_stack(size);
    if (stk == 0xFFFFFFFFu) xbp_stop("memory", "no room for a thread's stack", size);
    if (tls_size) tls = XBP_KSEG | (stk + size - ((tls_size + 3u) & ~3u)); /* the stack's top; XapiThreadStartup fills it */
    wr8(kt, 6), wr8(kt + 2u, 0x40), wr32(kt + 8u, kt + 8u), wr32(kt + 12u, kt + 8u);
    wr32(kt + 0x1Cu, stk + size), wr32(kt + 0x20u, stk), wr32(kt + 0x28u, tls);
    xbp_obj(h)->body = kt;
    t = make(slot, kt, sysr, start, ctx, tls ? tls & ~XBP_KSEG : stk + size);
    t->handle = h, t->stack_block = stk;
    if (suspended) t->state = T_SUSPENDED;
    s_progress = 1;
    port_log("thread %u: system routine %08x, start %08x (%08x), stack %08x..%08x, TLS %u bytes%s\n", t->id, sysr, start,
             ctx, stk, stk + size, tls_size, suspended ? ", suspended" : "");
    return h;
}

/* A handle number may refer to another object after the thread's handle closes. */
static XbpThread *by(u32 h, u32 kthread)
{
    if (h == 0xFFFFFFFEu) return &s_t[s_cur];
    if (h) {
        XbpObj *obj = xbp_obj(h);
        if (!obj || obj->type != XBP_OBJ_THREAD) return NULL;
        kthread = obj->body;
    }
    if (kthread)
        for (u32 i = 0; i < s_n; i++)
            if (s_t[i].kthread == kthread) return &s_t[i];
    return NULL;
}

void xbp_thread_ref(u32 kthread, int add)
{
    XbpThread *t = by(0, kthread);
    if (t && add) t->refs++;
    else if (t && t->refs) t->refs--;
}

u32 xbp_thread_resume(u32 h)
{
    XbpThread *t = by(h, 0);
    u32 prev;
    if (!t) return 0;
    prev = t->susp + (t->state == T_SUSPENDED);
    if (t->susp) t->susp--;
    else if (t->state == T_SUSPENDED) t->state = T_READY;
    s_progress = 1;
    return prev;
}

u32 xbp_thread_suspend(u32 h)
{
    XbpThread *t = by(h, 0);
    u32 prev;
    if (!t) return 0;
    prev = t->susp + (t->state == T_SUSPENDED);
    t->susp++;
    if (t == &s_t[s_cur]) xbp_thread_yield(XBP_Y_YIELD, 0, 0);
    return prev;
}

s32 xbp_thread_priority(u32 kthread, s32 v, int set)
{
    XbpThread *t = by(0, kthread);
    s32 old;
    if (!t) return 0;
    old = t->prio;
    if (set) t->prio = v, s_progress = 1;
    return old;
}

static int ready(const XbpThread *t, u64 now)
{
    return !t->susp && (t->state == T_READY || (t->state == T_DELAY && now >= t->wake));
}

void xbp_thread_yield(int kind, u64 wake, u32 wait_on)
{
    XbpThread *t = &s_t[s_cur];
    t->state = kind == XBP_Y_WAIT ? T_WAIT : kind == XBP_Y_DELAY ? T_DELAY : T_READY;
    t->wake = wake, t->wait_on = wait_on, t->depth = xbp_call_depth_get();
    if (kind != XBP_Y_WAIT) s_progress = 1; /* time passes for a delay or a yield */
    SwitchToFiber(s_sched);
}

static void sample(void) /* XBP_TRACE_SLICES=n: the running thread's innermost calls at its first n time slices */
{
    static int limit = -1;
    XbpThread *t = &s_t[s_cur];
    u32 d = xbp_call_depth_get();
    char calls[200] = "";
    int n = 0;
    if (limit < 0) {
        char v[16] = "";
        limit = GetEnvironmentVariableA("XBP_TRACE_SLICES", v, sizeof v) ? atoi(v) : 0;
    }
    if (limit <= 0) return;
    limit--;
    for (u32 k = d > 12u ? d - 12u : 0; k < d && k < 512u && n < 180; k++)
        n += sprintf_s(calls + n, sizeof calls - n, " %08x", t->stack[k]);
    port_log("slice: thread %u calls%s\n", s_cur, calls);
}

void xbp_thread_preempt(void) /* the console switches at once to a higher priority thread whose wait or delay ended */
{
    u64 now = xbp_now_ms();
    for (u32 i = 0; i < s_n; i++)
        if (i != s_cur && ready(&s_t[i], now) && s_t[i].prio > s_t[s_cur].prio) {
            xbp_thread_yield(XBP_Y_YIELD, 0, 0);
            return;
        }
}

void xbp_thread_slice(void)
{
    u32 other = 0;
    u64 now = xbp_now_ms();
    sample();
    for (u32 i = 0; i < s_n && !other; i++) /* a waiting thread gets its turn to check its wait */
        other = i != s_cur && (ready(&s_t[i], now) || (s_t[i].state == T_WAIT && !s_t[i].susp)) && s_t[i].prio >= s_t[s_cur].prio;
    if (other) xbp_thread_yield(XBP_Y_YIELD, 0, 0);
}

static __declspec(noreturn) void deadlock(void)
{
    for (u32 i = 0; i < s_n; i++)
        if (s_t[i].state == T_WAIT || s_t[i].state == T_SUSPENDED)
            port_log("thread %u %s: waits on %08x (type %u), start %08x\n", i, s_t[i].state == T_WAIT ? "waits" : "suspended",
                     s_t[i].wait_on, s_t[i].wait_on ? rd8(s_t[i].wait_on) : 0, s_t[i].start);
    xbp_stop("deadlock", "every guest thread waits on something no thread will signal", s_n);
}

void xbp_threads_run(u32 entry)
{
    s_sched = ConvertThreadToFiberEx(NULL, FIBER_FLAG_FLOAT_SWITCH);
    if (!s_sched) xbp_stop("thread", "the host thread could not become a fiber", 0);
    make(0, XBP_KBLK + XBP_K_THREAD, 0, entry, 0, XBP_STACK_TOP);
    for (;;) {
        u32 live = 0;
        u64 now = xbp_now_ms(), next = ~0ull;
        s32 top = -0x7FFFFFFF;
        s_progress = 0;
        for (u32 i = 0; i < s_n; i++)
            if (ready(&s_t[i], now) && s_t[i].prio > top) top = s_t[i].prio;
        for (u32 i = 0; i < s_n; i++) {
            XbpThread *t = &s_t[i];
            if (t->state == T_DONE && t->fiber) { /* its stack (and TLS) back, as the kernel frees them; the KTHREAD stays */
                DeleteFiber(t->fiber), t->fiber = NULL;
                if (t->stack_block) xbp_free(t->stack_block), t->stack_block = 0;
            }
            if (t->state == T_DONE || t->state == T_FREE) continue;
            live++;
            if (t->state == T_SUSPENDED || t->susp) continue;
            if (ready(t, now) && t->prio < top) continue; /* a higher priority thread is ready */
            if ((t->state == T_DELAY || (t->state == T_WAIT && t->wake)) && now < t->wake) {
                if (t->wake < next) next = t->wake;
                if (t->state == T_DELAY) continue;
            }
            s_cur = i;
            bind(t);
            SwitchToFiber(t->fiber);
            xbp_disc_io_poll();
            s_switches++, t->turns++, t->ran_ms += xbp_now_ms() - now, now = xbp_now_ms();
        }
        if (!live) return;
        if (!s_progress) {
            if (next == ~0ull) deadlock();
            now = xbp_now_ms();
            if (next > now) { /* not the tick: every thread waits */
                DWORD ms = (DWORD)(next - now < 10u ? next - now : 10u);
                pace_sleep_us((u64)ms * 1000u), s_idle_ms += ms; /* the base's sleep */
            }
        }
    }
}

void xbp_thread_report(void)
{
    port_log("threads: %u made, %u ended, %u switches; running thread %u; %llu ms with every thread waiting\n", s_made, s_ended,
             s_switches, s_t[s_cur].id, s_idle_ms);
    for (u32 i = 0; i < s_n; i++) {
        static const char *const st[] = {"free", "ready", "waiting", "delayed", "suspended", "ended"};
        u32 d = i == s_cur ? xbp_call_depth_get() : s_t[i].depth;
        char calls[160] = "";
        int n = 0;
        for (u32 k = d > 8u ? d - 8u : 0; k < d && k < 512u && n < 140; k++)
            n += sprintf_s(calls + n, sizeof calls - n, " %08x", s_t[i].stack[k]);
        port_log("  thread %u: start %08x, %s, priority %d, suspend count %u, %llu turns, %llu ms run, calls%s\n", s_t[i].id, s_t[i].start,
                 s_t[i].state < 6u ? st[s_t[i].state] : "?", s_t[i].prio, s_t[i].susp, s_t[i].turns, s_t[i].ran_ms, calls);
    }
}
