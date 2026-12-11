/* User-mode APCs: the completion routines of the title's asynchronous file I/O (XAPI's ReadFileEx / WriteFileEx pass
 * NtReadFile an ApcRoutine, normally the kernel's NtUserIoApcDispatcher, and the user routine as its context). The
 * kit's I/O finishes at once, so the APC is queued to the thread that asked for it at that point, and runs when that
 * thread next waits alertably in user mode (KeDelayExecutionThread, Ke/NtWaitFor*), whose wait then returns
 * STATUS_USER_APC - as on the console, where a title polls a "done" flag that only the completion routine sets.
 *
 * Nearest existing: none in the kit; the Xbox kernel's KeInsertQueueApc / KiDeliverApc, user mode only. */
#include <windows.h>
#include <string.h>
#include "xbp.h"
#include "base.h"

#define APC_N 256u
#define ORD_USER_IO_APC_DISPATCHER 232u

typedef struct Apc {
    u32 thread, routine, ctx, iosb, seq; /* thread 0: a free slot */
} Apc;

static Apc s_apc[APC_N];
static u32 s_seq, s_queued, s_run, s_pending;

static u32 cur_thread(void) { return rd32(XBP_KBLK + XBP_K_PCR + 0x28u); }

/* NtReadFile / NtWriteFile(h, event, apc, ctx, iosb, ...) that completed: its APC, if it named one */
void xbp_apc_io(XbCpu *c, u32 iosb)
{
    u32 routine = KARG(2);
    if (!routine) return;
    for (u32 i = 0; i < APC_N; i++)
        if (!s_apc[i].thread) {
            s_apc[i].thread = cur_thread(), s_apc[i].routine = routine, s_apc[i].ctx = KARG(3), s_apc[i].iosb = iosb;
            s_apc[i].seq = ++s_seq;
            s_queued++, s_pending++;
            return;
        }
    xbp_stop("kernel", "the kit's APC queue is full (the title never waits alertably)", APC_N);
}

/* NtUserIoApcDispatcher(context = the LPOVERLAPPED_COMPLETION_ROUTINE, iosb = the OVERLAPPED, reserved) */
static void io_dispatch(XbCpu *c, u32 routine, u32 iosb)
{
    u32 st = rd32(iosb), a[3];
    static const u32 map[][2] = {{0xC0000034u, 2}, {0xC0000008u, 6}, {0xC0000011u, 38}, {0xC000000Du, 87}};
    a[0] = 0, a[1] = rd32(iosb + 4u), a[2] = iosb;
    if (st & 0x80000000u) {
        a[0] = 317u; /* ERROR_MR_MID_NOT_FOUND */
        for (u32 i = 0; i < sizeof map / sizeof map[0]; i++)
            if (map[i][0] == st) a[0] = map[i][1];
    }
    xbp_guest_call(c, routine, 3, a);
}

static u32 k_user_io_apc(XbCpu *c)
{
    io_dispatch(c, KARG(0), KARG(1));
    return 0;
}

/* the running thread's queued APCs, oldest first (and any their routines queue); 1 if any ran */
int xbp_apc_deliver(XbCpu *c)
{
    u32 me = cur_thread();
    int ran = 0;
    while (s_pending) {
        Apc a;
        u32 best = APC_N;
        for (u32 i = 0; i < APC_N; i++)
            if (s_apc[i].thread == me && (best == APC_N || s_apc[i].seq < s_apc[best].seq)) best = i;
        if (best == APC_N) break;
        a = s_apc[best];
        memset(&s_apc[best], 0, sizeof s_apc[best]);
        s_pending--, s_run++, ran = 1;
        if (a.routine == (XBP_KSEG | ORD_USER_IO_APC_DISPATCHER)) io_dispatch(c, a.ctx, a.iosb);
        else {
            u32 args[3] = {a.ctx, a.iosb, 0};
            xbp_guest_call(c, a.routine, 3, args);
        }
    }
    return ran;
}

void xbp_apc_register(void) { xbp_k_set(ORD_USER_IO_APC_DISPATCHER, k_user_io_apc); }

void xbp_apc_report(void)
{
    if (s_queued) port_log("apcs: %u queued by file I/O, %u run in alertable waits, %u still queued\n", s_queued, s_run, s_pending);
}
