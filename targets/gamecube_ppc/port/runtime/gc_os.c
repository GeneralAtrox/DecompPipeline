/* What the IPL leaves in low memory before the game's __start (the boot block), the time base, and the host roles
 * gen_gc.py gives functions it does not translate (gc_port_form.time_role; MusyX's entries go to gc_snd.c).
 *
 * The time base runs at a quarter of the bus clock (40.5 MHz) from the host's counter, so OSGetTime and OSGetTick move
 * on the real clock. A spin of N ticks (the SDK's short delays) returns at once: its caller only needs the time to pass,
 * and the hardware it waits on answers at once here.
 *
 * Nearest existing: targets/gamecube_ppc/runtime/tc_reset.h (the judge's MEM1 reset: an image and zeros, no boot block). */
#include <windows.h>
#include "gc.h"
#include "base.h"

static LARGE_INTEGER s_freq, s_t0;
static PortSpeedClock s_clock;
static volatile LONG s_role_calls[GC_ROLE_COUNT];

u64 gc_timebase(void)
{
    LARGE_INTEGER t;
    u64 d;
    if (!s_freq.QuadPart) {
        QueryPerformanceFrequency(&s_freq);
        QueryPerformanceCounter(&s_t0);
    }
    QueryPerformanceCounter(&t);
    d = (u64)(t.QuadPart - s_t0.QuadPart);
    d = d / (u64)s_freq.QuadPart * GC_TB_HZ + d % (u64)s_freq.QuadPart * GC_TB_HZ / (u64)s_freq.QuadPart;
    return (u64)port_speed_clock(&s_clock, (s64)d, port_speed());
}

/* The OS globals at 0x80000000 (Dolphin OS's BootInfo and the block after it), as a retail console's IPL and apploader
 * leave them: the disc ID (gc_dvd_boot copies it), the boot magic, memory sizes, the arena's top, the FST and bi2. */
void gc_boot_block(u32 fst_addr, u32 fst_max, u32 bi2_addr, u32 arena_hi)
{
    gc_put32(0x80000020u, 0x0D15EA5Eu); /* a normal boot */
    gc_put32(0x80000024u, 1u);          /* boot info version */
    gc_put32(0x80000028u, GC_MEM1_SIZE);
    gc_put32(0x8000002Cu, 3u);          /* console type: retail */
    gc_put32(0x80000030u, 0u);          /* arena low: the linker's */
    gc_put32(0x80000034u, arena_hi);
    gc_put32(0x80000038u, fst_addr);
    gc_put32(0x8000003Cu, fst_max);
    gc_put32(0x800000CCu, 0u);          /* video mode: NTSC */
    gc_put32(0x800000D0u, GC_ARAM_SIZE);
    gc_put32(0x800000F0u, GC_MEM1_SIZE); /* simulated memory size */
    gc_put32(0x800000F4u, bi2_addr);
    gc_put32(0x800000F8u, GC_BUS_HZ);
    gc_put32(0x800000FCu, GC_CPU_HZ);
    gc_put32(0x800030E4u, 0u);          /* no buttons held at reset */
}

/* MWCC's 64-bit helpers (gc_port_form.U64_HELPERS, in order): r3:r4 op r5:r6 (a shift: by r5), the result in r3:r4. A divisor
 * of 0 gives 0 (the console's loop gives its own garbage). */
static void u64_op(u32 op, const TcArgs *a, GcRet *o)
{
    u64 x = (u64)a->r[0] << 32 | a->r[1], y = (u64)a->r[2] << 32 | a->r[3], r = 0;
    u32 n = a->r[2] & 63u;
    switch (op) {
    case 0: r = y ? x / y : 0; break;
    case 1: r = y ? (u64)((s64)x / (s64)y) : 0; break;
    case 2: r = y ? x % y : 0; break;
    case 3: r = y ? (u64)((s64)x % (s64)y) : 0; break;
    case 4: r = x << n; break;
    case 5: r = x >> n; break;
    case 6: r = (u64)((s64)x >> n); break;
    default: gc_stop("role", "a 64-bit helper the kit does not know", op);
    }
    o->kind = 3, o->r3 = (u32)(r >> 32), o->r4 = (u32)r;
}

void gc_role(const GcFn *f, const TcArgs *a, GcRet *o)
{
    u64 tb;
    if (f->role < GC_ROLE_COUNT) InterlockedIncrement(&s_role_calls[f->role]);
    switch (f->role) {
    case GC_ROLE_TB64:
        tb = gc_timebase();
        o->kind = 3, o->r3 = (u32)(tb >> 32), o->r4 = (u32)tb;
        return;
    case GC_ROLE_TB32:
        o->kind = 1, o->r3 = (u32)gc_timebase();
        return;
    case GC_ROLE_TB_SPIN:
        return;
    case GC_ROLE_MUSYX:
        gc_snd_call(f->addr, a, o);
        return;
    case GC_ROLE_U64:
        u64_op(f->arg, a, o);
        return;
    case GC_ROLE_IRQ_OFF: case GC_ROLE_IRQ_ON: case GC_ROLE_IRQ_RESTORE: case GC_ROLE_MTDEC: case GC_ROLE_MFDEC:
        gc_irq_role(f->role, a, o);
        return;
    case GC_ROLE_CTX_SAVE:
        gc_ctx_save(f, a, o);
        return;
    case GC_ROLE_CTX_LOAD:
        gc_ctx_load(a, o);
        return;
    default:
        gc_stop("role", "a host role the kit does not know", f->addr);
    }
}

void gc_dev_report(void)
{
    port_log("os roles: time base 64-bit x%ld, 32-bit x%ld, spins x%ld, MusyX entries x%ld, 64-bit helpers x%ld; interrupts off x%ld, on x%ld, "
             "restore x%ld; context save x%ld, load x%ld; decrementer set x%ld, read x%ld\n", s_role_calls[1], s_role_calls[2],
             s_role_calls[3], s_role_calls[4], s_role_calls[5], s_role_calls[6], s_role_calls[7], s_role_calls[8], s_role_calls[9],
             s_role_calls[10], s_role_calls[11], s_role_calls[12]);
    gc_irq_report();
    gc_thread_report();
    port_log("vi: %u retraces passed, frame buffer %08x\n", gc_vi_retraces(), gc_vi_xfb());
    gc_dvd_report();
    gc_si_report();
    gc_exi_report();
    gc_dsp_report();
}
