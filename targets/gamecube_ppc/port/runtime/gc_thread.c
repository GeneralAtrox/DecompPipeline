/* The OS's threads as host fibers. A guest thread's registers live in the translated code's C locals, so a thread is a
 * host stack: each OSContext the OS switches through is bound to the fiber that runs it.
 *
 * OSSaveContext (a host role wrapped around its translated body, which fills the context) binds the context to the
 * running fiber and stamps its SRR0. OSLoadContext (a host role: its rfi) then means one of three things:
 *   - the running fiber's own context: the return from an interrupt (or a yield to itself): EE from the context's SRR1;
 *   - a context bound to another fiber (stamp intact): that fiber resumes where it switched away, in its own OSLoadContext;
 *   - a context never saved here (OSCreateThread's, SRR0 the thread's function): a new fiber runs the function on the
 *     context's stack with its r3 and r4, then its link register (OSExitThread) with the result.
 * A fiber whose context is started again (a thread re-created on the same OSThread) is deleted once nothing is bound to it.
 *
 * Nearest existing: targets/xbox360_ppc/port/runtime/xb_call.c (the Xbox 360 kit's guest threads as host threads; the
 * GameCube's OS switches cooperatively, so fibers keep the console's one-at-a-time order). */
#include <windows.h>
#include <string.h>
#include "gc.h"
#include "base.h"

#define FIB_N 64u
#define BIND_N 256u
#define FIB_STACK (64u << 20)

typedef struct Fib {
    void *h;
    u32 sp, depth;
    GcIrqFrame *irq_frame;
    int ee, used;
    u32 entry, stack, r3, r4, lr, ee0;
} Fib;

static Fib s_fib[FIB_N];
static u32 s_cur, s_stamp, s_switches, s_started, s_reaped;
static struct { u32 ctx, fib; } s_bind[BIND_N];

void gc_thread_init(void)
{
    for (unsigned i = 0; i < gc_fn_count; i++)
        if (gc_fn_table[i].role == GC_ROLE_CTX_SAVE) s_stamp = gc_fn_table[i].addr;
    s_fib[0].used = 1;
}

static int bound(u32 ctx)
{
    for (u32 i = 0; i < BIND_N; i++)
        if (s_bind[i].ctx == ctx) return (int)i;
    return -1;
}

static void bind(u32 ctx, u32 fib)
{
    int b = bound(ctx);
    if (b < 0) b = bound(0);
    if (b < 0) gc_stop("threads", "more than 256 thread contexts", ctx);
    s_bind[b].ctx = ctx;
    s_bind[b].fib = fib;
}

static void switch_to(u32 n)
{
    Fib *me;
    if (!s_fib[0].h) s_fib[0].h = ConvertThreadToFiber(NULL);
    me = &s_fib[s_cur];
    me->sp = gc_sp;
    me->depth = gc_call_depth();
    me->ee = gc_irq_enabled();
    me->irq_frame = gc_irq_frame();
    s_cur = n;
    s_switches++;
    /* A handler can schedule another thread before it returns on this fiber. */
    gc_irq_set_frame(s_fib[n].irq_frame);
    SwitchToFiber(s_fib[n].h);
    me = &s_fib[s_cur]; /* back: whoever switched here set s_cur to this fiber */
    gc_sp = me->sp;
    gc_call_depth_set(me->depth);
    gc_irq_set_enabled(me->ee);
}

static void WINAPI fiber_main(void *p)
{
    Fib *f = &s_fib[(u32)(UINT_PTR)p];
    TcArgs a;
    u32 r;
    gc_sp = f->stack;
    gc_call_depth_set(0);
    gc_irq_set_enabled(f->ee0);
    memset(&a, 0, sizeof a);
    a.r[0] = f->r3;
    a.r[1] = f->r4;
    r = tc_call(f->entry, &a);
    memset(&a, 0, sizeof a);
    a.r[0] = r;
    (void)tc_call(f->lr, &a);
    gc_stop("thread_return", "a guest thread returned past its exit", f->entry);
}

static void reap(u32 n)
{
    for (u32 i = 0; i < BIND_N; i++)
        if (s_bind[i].ctx && s_bind[i].fib == n) return;
    if (n == 0 || n == s_cur || !s_fib[n].used) return;
    DeleteFiber(s_fib[n].h);
    memset(&s_fib[n], 0, sizeof s_fib[n]);
    s_reaped++;
}

static u32 start(u32 ctx)
{
    u32 n = 1;
    while (n < FIB_N && s_fib[n].used) n++;
    if (n >= FIB_N) gc_stop("threads", "more than 64 guest threads at once", ctx);
    s_fib[n].used = 1;
    s_fib[n].entry = rd32(ctx + 0x198u);
    s_fib[n].stack = rd32(ctx + 4u);
    s_fib[n].r3 = rd32(ctx + 0xCu);
    s_fib[n].r4 = rd32(ctx + 0x10u);
    s_fib[n].lr = rd32(ctx + 0x84u);
    s_fib[n].ee0 = rd32(ctx + 0x19Cu) >> 15 & 1u;
    if (!s_fib[0].h) s_fib[0].h = ConvertThreadToFiber(NULL);
    s_fib[n].h = CreateFiberEx(64u << 10, FIB_STACK, 0, fiber_main, (void *)(UINT_PTR)n);
    if (!s_fib[n].h) gc_stop("threads", "the host could not make a fiber", ctx);
    if (s_started++ < 16) port_log("thread: context %08x starts %08x on stack %08x (fiber %u)\n", ctx, s_fib[n].entry, s_fib[n].stack, n);
    return n;
}

static void stamp(u32 ctx, int ee)
{
    wr32(ctx + 0x198u, s_stamp);
    wr32(ctx + 0x19Cu, ee ? 0x9032u : 0x1032u);
}

/* The context an interrupt is taken in: it belongs to the running fiber, and its return re-enables EE */
void gc_thread_irq_context(u32 ctx)
{
    bind(ctx, s_cur);
    stamp(ctx, 1);
}

void gc_ctx_save(const GcFn *f, const TcArgs *a, GcRet *o)
{
    u32 ctx = a->r[0];
    f->fn(a, o);
    bind(ctx, s_cur);
    stamp(ctx, gc_irq_enabled());
    o->kind = 1;
    o->r3 = 0;
}

void gc_ctx_load(const TcArgs *a, GcRet *o)
{
    u32 ctx = a->r[0], n;
    int b = bound(ctx);
    o->kind = 1;
    o->r3 = rd32(ctx + 0xCu);
    if (b >= 0 && s_stamp && rd32(ctx + 0x198u) == s_stamp) {
        n = s_bind[b].fib;
        if (n == s_cur) {
            gc_irq_set_enabled((int)(rd32(ctx + 0x19Cu) >> 15 & 1u));
            gc_irq_return(ctx);
            return;
        }
        switch_to(n);
        return;
    }
    if (b >= 0) {
        u32 old = s_bind[b].fib;
        s_bind[b].ctx = 0;
        reap(old);
    }
    n = start(ctx);
    bind(ctx, n);
    switch_to(n);
}

void gc_thread_report(void)
{
    u32 live = 0;
    for (u32 i = 0; i < FIB_N; i++) live += s_fib[i].used != 0;
    port_log("threads: %u started, %u live fibers, %u switches, %u reaped; running fiber %u\n", s_started, live, s_switches, s_reaped, s_cur);
}
