/* The kernel's objects, waits, threads, timers and interrupt level. Objects (events, mutants, threads, files) are
 * handles to a body in the kit's kernel block whose dispatcher header the title's own Ke* calls read and write. A
 * wait that is not satisfied switches to the next guest thread (xbp_thread.c) until it is, or its timeout passes.
 *
 * Nearest existing: targets/gamecube_ppc/port/runtime/gc_thread.c (the Dolphin OS's threads as host fibers); the
 * Xbox's threads are the kernel's, reached through these exports, and come after M0. */
#include <windows.h>
#include <string.h>
#include "xbp.h"
#include "base.h"

static XbpObj s_obj[XBP_K_OBJ_N];
static u32 s_irql, s_threads, s_waits, s_timeouts;

u32 xbp_obj_new(u32 type, u8 htype)
{
    for (u32 i = 0; i < XBP_K_OBJ_N; i++)
        if (!s_obj[i].type) {
            u32 b = XBP_KBLK + XBP_K_OBJ + 0x40u * i;
            memset(&s_obj[i], 0, sizeof s_obj[i]);
            s_obj[i].type = type, s_obj[i].body = b;
            for (u32 k = 0; k < 0x40u; k += 4u) wr32(b + k, 0);
            wr8(b, htype), wr8(b + 2u, 4), wr32(b + 8u, b + 8u), wr32(b + 12u, b + 8u);
            return 0x1000u + 4u * i;
        }
    xbp_stop("kernel", "the kit's object table is full", XBP_K_OBJ_N);
}

XbpObj *xbp_obj(u32 h)
{
    u32 i = (h - 0x1000u) / 4u;
    return (h & 3u) == 0 && i < XBP_K_OBJ_N && s_obj[i].type ? &s_obj[i] : NULL;
}

void xbp_obj_close(u32 h)
{
    XbpObj *o = xbp_obj(h);
    if (o) {
        if (o->type == XBP_OBJ_FILE) xbp_disc_io_cancel(h);
        o->type = 0;
    }
}

static u32 body_of(u32 h)
{
    XbpObj *o = xbp_obj(h);
    if (h == 0xFFFFFFFEu) return rd32(XBP_KBLK + XBP_K_PCR + 0x28u); /* NtCurrentThread: the running thread's KTHREAD */
    return o ? o->body : 0;
}

/* 0 satisfied (and taken), 1 not signalled */
static int take(u32 b)
{
    u32 type = rd8(b) & 0x7Fu;
    s32 sig = (s32)rd32(b + 4u);
    if (type == 2u) { /* mutant: owned by the thread that waits; cooperative threads never contend mid-hold */
        wr32(b + 4u, 0);
        return 0;
    }
    if (sig <= 0) return 1;
    if (type == 1u || type == 9u) wr32(b + 4u, 0);      /* synchronization event or timer */
    else if (type == 5u) wr32(b + 4u, (u32)(sig - 1)); /* semaphore */
    return 0;
}

#define NOW 1ull
/* when a wait's timeout (a guest LARGE_INTEGER, 100 ns units: negative relative, positive absolute) ends, in host ms;
 * 0 forever, NOW at once */
static u64 deadline(u32 timeout)
{
    s64 t, ms;
    FILETIME ft;
    if (!timeout) return 0;
    t = (s64)((u64)rd32(timeout) | (u64)rd32(timeout + 4u) << 32);
    if (t < 0) ms = -t / 10000;
    else {
        GetSystemTimeAsFileTime(&ft);
        ms = (t - (s64)((u64)ft.dwLowDateTime | (u64)ft.dwHighDateTime << 32)) / 10000;
    }
    return ms <= 0 ? NOW : xbp_now_ms() + (u64)ms;
}

static u32 timed_out(void)
{
    s_timeouts++;
    return 0x102u; /* STATUS_TIMEOUT */
}

#define USER_APC 0xC0u /* STATUS_USER_APC: an alertable wait ran the thread's queued APCs (xbp_kernel_apc.c) */

static u32 wait_body(XbCpu *c, u32 b, u32 timeout, int alertable)
{
    u64 dl = deadline(timeout);
    s_waits++;
    if (!b) return 0xC0000008u; /* STATUS_INVALID_HANDLE */
    for (;;) {
        if (alertable && xbp_apc_deliver(c)) return USER_APC;
        if (!take(b)) return xbp_thread_progress(), 0;
        if (dl == NOW) return xbp_thread_yield(XBP_Y_YIELD, 0, b), timed_out();
        if (dl && xbp_now_ms() >= dl) return timed_out();
        if (!xbp_d3d_wait_vblank(c, b, dl)) xbp_thread_yield(XBP_Y_WAIT, dl, b);
    }
}

static u32 wait_one(XbCpu *c, u32 body, u32 timeout, int alertable)
{
    xbp_thread_ref(body, 1);
    u32 result = wait_body(c, body, timeout, alertable);
    xbp_thread_ref(body, 0);
    return result;
}

/* Alertable user-mode waits run the thread's APCs: KeWaitForSingleObject(obj, reason, mode, alertable, timeout),
 * NtWaitForSingleObject(h, alertable, timeout), NtWaitForSingleObjectEx(h, mode, alertable, timeout) */
static u32 k_ke_wait(XbCpu *c) { return wait_one(c, KARG(0), KARG(4), KARG(2) == 1u && (KARG(3) & 0xFFu)); }
static u32 k_nt_wait(XbCpu *c) { return wait_one(c, body_of(KARG(0)), KARG(2), (KARG(1) & 0xFFu) != 0); }
static u32 k_nt_wait_ex(XbCpu *c) { return wait_one(c, body_of(KARG(0)), KARG(3), KARG(1) == 1u && (KARG(2) & 0xFFu)); }

static s32 multi_ready(u32 n, u32 hs, int any)
{
    u32 ready = 0;
    for (u32 i = 0; i < n; i++) {
        u32 b = body_of(rd32(hs + 4u * i));
        if (any && b && !take(b)) return (s32)i;
        ready += b && ((s32)rd32(b + 4u) > 0 || (rd8(b) & 0x7Fu) == 2u);
    }
    if (any || ready != n) return -1;
    for (u32 i = 0; i < n; i++) take(body_of(rd32(hs + 4u * i)));
    return 0;
}

static u32 k_nt_wait_multi(XbCpu *c)
{
    u32 n = KARG(0), hs = KARG(1);
    int any = KARG(2) == 1u;
    u64 dl = deadline(KARG(5));
    int alertable = KARG(3) == 1u && (KARG(4) & 0xFFu); /* (n, handles, type, mode, alertable, timeout) */
    s_waits++;
    for (u32 i = 0; i < n; i++)
        if (!body_of(rd32(hs + 4u * i))) return 0xC0000008u;
    for (;;) {
        s32 r;
        if (alertable && xbp_apc_deliver(c)) return USER_APC;
        r = multi_ready(n, hs, any);
        if (r >= 0) return xbp_thread_progress(), (u32)r;
        if (dl == NOW) return xbp_thread_yield(XBP_Y_YIELD, 0, body_of(rd32(hs))), timed_out();
        if (dl && xbp_now_ms() >= dl) return timed_out();
        xbp_thread_yield(XBP_Y_WAIT, dl, body_of(rd32(hs)));
    }
}

static u32 k_create_event(XbCpu *c)
{
    u32 h = xbp_obj_new(XBP_OBJ_EVENT, (u8)KARG(2));
    wr32(xbp_obj(h)->body + 4u, KARG(3) & 0xFFu);
    wr32(KARG(0), h);
    return 0;
}

static u32 k_ke_set_event(XbCpu *c)
{
    u32 prev = rd32(KARG(0) + 4u);
    wr32(KARG(0) + 4u, 1);
    xbp_thread_progress();
    return prev;
}

static u32 k_nt_set_event(XbCpu *c)
{
    u32 b = body_of(KARG(0));
    if (!b) return 0xC0000008u;
    if (KARG(1)) wr32(KARG(1), rd32(b + 4u));
    wr32(b + 4u, 1);
    xbp_thread_progress();
    return 0;
}

static u32 k_nt_clear_event(XbCpu *c)
{
    XbpObj *o = xbp_obj(KARG(0));
    if (!o) return 0xC0000008u; /* STATUS_INVALID_HANDLE */
    if (o->type != XBP_OBJ_EVENT) return 0xC0000024u; /* STATUS_OBJECT_TYPE_MISMATCH */
    wr32(o->body + 4u, 0);
    return 0;
}

int xbp_event_signal(u32 handle)
{
    u32 b = body_of(handle);
    if (!b) return 0;
    wr32(b + 4u, 1);
    xbp_thread_progress();
    return 1;
}

static u32 k_create_mutant(XbCpu *c)
{
    u32 h = xbp_obj_new(XBP_OBJ_MUTANT, 2);
    wr32(xbp_obj(h)->body + 4u, (KARG(2) & 0xFFu) ? 0 : 1u);
    wr32(KARG(0), h);
    return 0;
}

static u32 k_release_mutant(XbCpu *c)
{
    u32 b = body_of(KARG(0));
    if (!b) return 0xC0000008u;
    if (KARG(1)) wr32(KARG(1), rd32(b + 4u));
    wr32(b + 4u, 1);
    return 0;
}

/* PsCreateSystemThreadEx(handle*, extension, stack, tls, id*, start, context, suspended, debug, system routine) */
static u32 k_create_thread(XbCpu *c)
{
    u32 h = xbp_thread_new(KARG(9), KARG(5), KARG(6), KARG(2), KARG(3), (KARG(7) & 0xFFu) != 0);
    wr32(KARG(0), h);
    if (KARG(4)) wr32(KARG(4), h);
    s_threads++;
    return 0;
}

static u32 k_terminate_thread(XbCpu *c) /* PsTerminateSystemThread(status): ETHREAD.ExitStatus, which GetExitCodeThread reads */
{
    wr32(rd32(XBP_KBLK + XBP_K_PCR + 0x28u) + 0x120u, KARG(0));
    xbp_thread_exit();
}

static u32 k_resume(XbCpu *c)
{
    u32 prev = xbp_thread_resume(KARG(0));
    if (KARG(1)) wr32(KARG(1), prev);
    xbp_thread_yield(XBP_Y_YIELD, 0, 0); /* the console preempts for a resumed thread: it runs until it waits */
    return 0;
}

static u32 k_suspend(XbCpu *c) /* NtSuspendThread(h, *previous) */
{
    u32 prev = xbp_thread_suspend(KARG(0));
    if (KARG(1)) wr32(KARG(1), prev);
    return 0;
}

static u32 k_set_prio(XbCpu *c) { return (u32)xbp_thread_priority(KARG(0), (s32)KARG(1), 1); } /* KeSetBasePriorityThread */
static u32 k_query_prio(XbCpu *c) { return (u32)xbp_thread_priority(KARG(0), 0, 0); }        /* KeQueryBasePriorityThread */

static u32 k_ref_object(XbCpu *c)
{
    u32 b = body_of(KARG(0));
    if (!b) return 0xC0000008u;
    wr32(KARG(2), b);
    xbp_thread_ref(b, 1);
    return 0;
}

static u32 k_close(XbCpu *c)
{
    XbpObj *o = xbp_obj(KARG(0));
    if (!o) return 0xC0000008u;
    if (o->type == XBP_OBJ_HFILE) xbp_hdd_close(o);
    xbp_obj_close(KARG(0));
    return 0;
}

static u32 k_init_timer(XbCpu *c)
{
    u32 t = KARG(0);
    for (u32 i = 0; i < 0x28u; i += 4u) wr32(t + i, 0);
    wr8(t, (u8)(8u + (KARG(1) & 1u))), wr8(t + 2u, 10), wr32(t + 8u, t + 8u), wr32(t + 12u, t + 8u);
    return 0;
}

static u32 k_init_dpc(XbCpu *c)
{
    u32 d = KARG(0);
    for (u32 i = 0; i < 0x1Cu; i += 4u) wr32(d + i, 0);
    wr16(d, 19), wr32(d + 0xCu, KARG(1)), wr32(d + 0x10u, KARG(2));
    return 0;
}

static u32 k_sync_exec(XbCpu *c)
{
    u32 ctx = KARG(2);
    return xbp_guest_call(c, KARG(1), 1, &ctx) & 0xFFu;
}

static u32 k_raise_dpc(XbCpu *c) { u32 o = s_irql; (void)c; s_irql = 2; wr8(XBP_KBLK + 0x24u, 2); return o; }
static u32 k_raise(XbCpu *c) { u32 o = s_irql; s_irql = c->ecx & 0xFFu; wr8(XBP_KBLK + 0x24u, (u8)s_irql); return o; }
static u32 k_lower(XbCpu *c) { s_irql = c->ecx & 0xFFu; wr8(XBP_KBLK + 0x24u, (u8)s_irql); return 0; }
static u32 k_ref_body(XbCpu *c) { xbp_thread_ref(c->ecx, 1); return 0; }
static u32 k_deref_body(XbCpu *c) { xbp_thread_ref(c->ecx, 0); return 0; }
static u32 k_zero(XbCpu *c) { (void)c; return 0; }
static u32 k_true(XbCpu *c) { (void)c; return 1; }
static u32 k_delay(XbCpu *c) /* KeDelayExecutionThread(mode, alertable, interval) */
{
    u64 dl = deadline(KARG(2));
    if (KARG(0) == 1u && (KARG(1) & 0xFFu) && xbp_apc_deliver(c)) return USER_APC;
    xbp_thread_yield(dl > NOW ? XBP_Y_DELAY : XBP_Y_YIELD, dl, 0);
    return 0;
}

static u32 k_yield(XbCpu *c)
{
    (void)c;
    xbp_thread_yield(XBP_Y_YIELD, 0, 0);
    return 0;
}

static u32 k_vector(XbCpu *c)
{
    if (KARG(1)) wr8(KARG(1), 6);
    return 0x30u + (KARG(0) & 0xFu);
}

void xbp_ksync_register(void)
{
    static const struct { u16 o; XbpK h; } k[] = {
        {44, k_vector}, {97, k_zero}, {98, k_true}, {99, k_delay}, {100, k_zero}, {107, k_init_dpc}, {109, k_zero},
        {113, k_init_timer}, {119, k_true}, {124, k_query_prio}, {129, k_raise_dpc}, {137, k_true}, {139, k_zero},
        {142, k_zero}, {143, k_set_prio}, {144, k_zero}, {145, k_ke_set_event}, {149, k_zero}, {153, k_sync_exec},
        {159, k_ke_wait}, {160, k_raise}, {161, k_lower}, {186, k_nt_clear_event}, {187, k_close}, {189, k_create_event}, {192, k_create_mutant},
        {221, k_release_mutant}, {224, k_resume}, {225, k_nt_set_event}, {231, k_suspend}, {233, k_nt_wait},
        {234, k_nt_wait_ex}, {235, k_nt_wait_multi}, {238, k_yield}, {246, k_ref_object}, {250, k_deref_body}, {251, k_ref_body},
        {255, k_create_thread}, {258, k_terminate_thread}};
    for (u32 i = 0; i < sizeof k / sizeof k[0]; i++) xbp_k_set(k[i].o, k[i].h);
    xbp_apc_register();
}

void xbp_ksync_report(void)
{
    port_log("threads created by the title %u, waits %u, timed out %u\n", s_threads, s_waits, s_timeouts);
    xbp_apc_report();
}
