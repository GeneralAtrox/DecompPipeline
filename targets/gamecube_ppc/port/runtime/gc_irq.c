/* Interrupts: MSR[EE], PI's causes delivered to the OS's own handlers, and the decrementer.
 *
 * The judge form folds the MSR to a constant, so EE is the kit's: the SDK's OSDisableInterrupts, OSEnableInterrupts and
 * OSRestoreInterrupts are host roles (gc_port_form.os_role finds them by shape) that keep it here. An interrupt is taken
 * where the translated code can stop: at a call (gc_call.c polls here when a cause is set, and every 512 calls for the
 * clock) and in a spin loop (the port form puts gc_spin in every empty loop that waits on memory). Taking one calls the
 * C handler the OS's exception stub ends in (the stub in the exception table at 0x80003000 saves the registers and
 * branches to it: __OSDispatchInterruptHandler for external interrupts, the alarm's callback for the decrementer) with
 * the exception number and the current context, on the interrupted stack, with EE off. The handler's closing
 * OSLoadContext of that context is the return (gc_thread.c).
 *
 * A device's completion is raised a few hundred calls after the command that started it (gc_irq_raise_later): a
 * console's DVD read or SI transfer takes time, and the SDK's code may set its callback after starting the command.
 *
 * Nearest existing: targets/xbox360_ppc/port/runtime/xb_call.c (the Xbox 360 kit's interrupt-free guest threads); the
 * console's own exception path is what is mirrored here. */
#include <windows.h>
#include <setjmp.h>
#include <string.h>
#include "gc.h"
#include "base.h"
#include "host.h"

#define DEFER_CALLS 256u
#define STORM 2000u

volatile u32 gc_irq_ready;
struct GcIrqFrame { jmp_buf resume; u32 ctx, exception; };
static GcIrqFrame *s_frame;
static int s_ee;
static u32 s_later;
static u64 s_later_due, s_dec_at;
static int s_dec_armed, s_dec_due;
static u32 s_taken[16], s_dec_taken, s_spins, s_sleeps, s_storm_mask, s_storm_n, s_storm_last, s_no_handler;

int gc_irq_enabled(void) { return s_ee; }
GcIrqFrame *gc_irq_frame(void) { return s_frame; }
void gc_irq_set_frame(GcIrqFrame *frame) { s_frame = frame; }

void gc_irq_return(u32 ctx)
{
    /* The decrementer handler uses OSLoadContext for early exits. External IRQs
       also use it when scheduling threads, where the fiber has its own continuation. */
    if (s_frame && s_frame->exception == 8u && s_frame->ctx == ctx) longjmp(s_frame->resume, 1);
}

void gc_irq_set_enabled(int on)
{
    s_ee = on != 0;
    if (s_ee) gc_irq_ready = 1;
}

void gc_irq_raise_later(u32 cause)
{
    if (!s_later) s_later_due = gc_call_count() + DEFER_CALLS;
    s_later |= cause;
    gc_irq_ready = 1;
}

/* A cause its device already acknowledged or masked (gc_irq_level found it off: the handler of the same line ran for
 * another of its causes, as AIDINT and ARINT share the DSP's, or the game polled and acknowledged SI): raised later it
 * would stay set with no handler to clear it, the OS would dispatch it before the line's other causes every time,
 * and the storm guard would mask the whole line (Skies' MusyX stopped with SI and the DSP masked together) */
void gc_irq_drop_later(u32 cause) { s_later &= ~cause; }

/* The C handler an exception stub ends in: its first unconditional branch (b, not bl) */
static u32 c_handler(u32 exc)
{
    u32 stub = rd32(0x80003000u + 4u * exc);
    const u8 *p = gc_ram(stub, 64u * 4u);
    if (!p) return 0;
    for (u32 i = 0; i < 64u; i++) {
        u32 w = (u32)p[4 * i] << 24 | (u32)p[4 * i + 1] << 16 | (u32)p[4 * i + 2] << 8 | p[4 * i + 3];
        if (w >> 26 == 18u && (w & 3u) == 0) {
            u32 d = w & 0x03FFFFFCu;
            return stub + 4u * i + (d & 0x02000000u ? d - 0x04000000u : d);
        }
    }
    return 0;
}

static int deliver(u32 exc)
{
    u32 ctx = rd32(0x800000D4u), h = c_handler(exc), sp = gc_sp;
    u32 depth = gc_call_depth();
    GcIrqFrame frame;
    TcArgs a;
    if (!h || !ctx) {
        if (s_no_handler++ < 4) port_log("irq: exception %u has no handler yet (stub %08x, context %08x)\n", exc, rd32(0x80003000u + 4u * exc), ctx);
        return 0;
    }
    s_ee = 0;
    frame.ctx = ctx;
    frame.exception = exc;
    s_frame = &frame;
    gc_thread_irq_context(ctx);
    memset(&a, 0, sizeof a);
    a.r[0] = exc;
    a.r[1] = ctx;
    gc_sp = sp - 8u; /* the stub's stwu r1,-8(r1) on the interrupted stack */
    /* OSLoadContext resumes the interrupted code, even if the handler has more C statements. */
    if (exc != 8u || setjmp(frame.resume) == 0) (void)tc_call(h, &a);
    gc_call_depth_set(depth);
    gc_sp = sp;
    s_frame = NULL;
    s_ee = 1;
    return 1;
}

static u32 pending(void)
{
    return gc_reg(0x3000u, 4) & gc_reg(0x3004u, 4) & 0x3FFFu & ~s_storm_mask;
}

/* 1 if an interrupt was taken */
int gc_irq_poll(void)
{
    u32 p;
    gc_irq_ready = 0;
    if (s_later && gc_call_count() >= s_later_due) {
        u32 c = s_later;
        s_later = 0;
        gc_irq_raise(c);
    }
    if (s_later) gc_irq_ready = 1;
    gc_vi_update();
    gc_ai_update();
    if (s_dec_armed && (s64)(gc_timebase() - s_dec_at) >= 0) s_dec_armed = 0, s_dec_due = 1;
    if (!s_ee || s_frame) return 0;
    if ((p = pending()) != 0) {
        unsigned long bit;
        _BitScanForward(&bit, p);
        s_taken[bit & 15u]++;
        if (!deliver(4u)) return 0;
        if (pending() == p && p == s_storm_last) { /* the handler did not clear it: an ack the kit does not answer */
            if (++s_storm_n >= STORM) {
                port_log("irq: cause %04x stays set after %u deliveries: masked (a device's acknowledge is not answered); DSPCSR %04x, "
                         "SICSR %08x, frame %u\n", p, STORM, gc_reg(0x500Au, 2), gc_reg(0x6434u, 4), gc_frame_number());
                s_storm_mask |= p;
            }
        } else {
            s_storm_n = 0;
        }
        s_storm_last = p;
        return 1;
    }
    if (s_dec_due) {
        s_dec_due = 0;
        s_dec_taken++;
        return deliver(8u);
    }
    return 0;
}

/* The body the port form gives an empty loop that waits on memory: take what is due, else wait for the next event */
void gc_spin(void)
{
    u64 now, at, wait_ms;
    u32 speed, pct;
    s_spins++;
    if (s_later) s_later_due = 0;
    if (gc_irq_poll() || !s_ee) return;
    now = gc_timebase();
    at = gc_vi_next_tb();
    if (gc_ai_next_tb() < at) at = gc_ai_next_tb();
    if (s_dec_armed && (s64)(s_dec_at - at) < 0) at = s_dec_at;
    speed = port_speed();
    pct = speed == 1u ? port_game_speed_paced() : speed == PORT_SPEED_FREE ? 100u : speed * 100u;
    wait_ms = (s64)(at - now) > 0 ? (at - now) * 100000u / (GC_TB_HZ * (u64)pct) : 0;
    if (wait_ms >= 2) {
        s_sleeps++;
        if (pct != 100u && wait_ms > 10u) wait_ms = 10u;
        pace_sleep_us((wait_ms - 1u) * 1000u);
        if (pct != 100u) gfx_pump_mine();
    } else {
        host_sleep_ms(0);
    }
}

/* PPCMtdec / PPCMfdec: the decrementer counts down at the time base's rate; past zero it interrupts */
void gc_dec_set(u32 v)
{
    s_dec_at = gc_timebase() + (u64)(s64)(s32)v;
    s_dec_armed = 1;
    s_dec_due = 0;
    gc_irq_ready = 1;
}

u32 gc_dec_get(void) { return s_dec_armed ? (u32)(s_dec_at - gc_timebase()) : 0xFFFFFFFFu; }

void gc_irq_role(u32 role, const TcArgs *a, GcRet *o)
{
    int old = s_ee;
    o->kind = 1;
    o->r3 = (u32)old;
    switch (role) {
    case GC_ROLE_IRQ_OFF: s_ee = 0; break;
    case GC_ROLE_IRQ_ON: gc_irq_set_enabled(1); break;
    case GC_ROLE_IRQ_RESTORE: gc_irq_set_enabled(a->r[0] != 0); break;
    case GC_ROLE_MTDEC: gc_dec_set(a->r[0]); o->kind = 0; break;
    case GC_ROLE_MFDEC: o->r3 = gc_dec_get(); break;
    default: break;
    }
}

void gc_irq_report(void)
{
    static const char *const irq[14] = {"error", "reset", "DI", "SI", "EXI", "AI", "DSP", "MI", "VI", "PE token", "PE finish", "CP", "debug", "HSP"};
    char line[600];
    int n = sprintf_s(line, sizeof line, "irq taken:");
    for (unsigned i = 0; i < 14; i++)
        if (s_taken[i]) n += sprintf_s(line + n, sizeof line - n, " %s x%u", irq[i], s_taken[i]);
    sprintf_s(line + n, sizeof line - n, "; decrementer x%u; spins %u (%u slept); EE %d; handler active %d; masked %04x",
              s_dec_taken, s_spins, s_sleeps, s_ee, s_frame != NULL, s_storm_mask);
    port_log("%s\n", line);
}
