/* Flipper's registers at 0xcc000000, as the translated SDK reads and writes them. Every register is first a plain store
 * (big endian, so a 32-bit write fills two 16-bit registers as on the bus); the device files answer the ones whose value
 * moves (gc_vi.c, gc_dvd.c, gc_si.c, gc_exi.c, gc_dsp.c) and the write-gather pipe goes to the GX decoder. Interrupt
 * causes are set in PI's cause register while their device's status holds them (gc_irq.c takes them).
 *
 * Nearest existing: targets/gamecube_ppc/runtime/tc_rt.c's hardware lines (the judge logs a store and faults a read);
 * a run needs answers. */
#include <windows.h>
#include <intrin.h>
#include <string.h>
#include "gc.h"
#include "base.h"

static u8 s_regs[0x10000];
static volatile LONG s_reads[0x4000], s_writes[0x4000];
static volatile LONG s_irqs[14];
#define TRACE_N 32u
static u32 s_trace[TRACE_N];
static volatile LONG s_trace_at;

u32 gc_reg(u32 off, int size)
{
    const u8 *p = s_regs + (off & 0xFFFFu);
    if (off > 0x10000u - (u32)size) return 0;
    return size == 4 ? _byteswap_ulong(*(const u32 *)p) : size == 2 ? _byteswap_ushort(*(const u16 *)p) : *p;
}

void gc_reg_set(u32 off, u32 v, int size)
{
    u8 *p = s_regs + (off & 0xFFFFu);
    if (off > 0x10000u - (u32)size) return;
    if (size == 4) *(u32 *)p = _byteswap_ulong(v);
    else if (size == 2) *(u16 *)p = _byteswap_ushort((u16)v);
    else *p = (u8)v;
}

void gc_irq_raise(u32 cause)
{
    unsigned long bit;
    gc_reg_set(0x3000u, gc_reg(0x3000u, 4) | cause, 4);
    if (_BitScanForward(&bit, cause) && bit < 14) InterlockedIncrement(&s_irqs[bit]);
    gc_irq_ready = 1;
}

void gc_irq_lower(u32 cause) { gc_reg_set(0x3000u, gc_reg(0x3000u, 4) & ~cause, 4); }

void gc_irq_level(u32 cause, int on)
{
    if (!on) gc_irq_lower(cause), gc_irq_drop_later(cause); /* acknowledged or masked: a deferred raise is stale */
    else if (!(gc_reg(0x3000u, 4) & cause)) gc_irq_raise(cause);
}

static void note(u32 off, int write)
{
    InterlockedIncrement(write ? &s_writes[off >> 2] : &s_reads[off >> 2]);
    s_trace[(u32)InterlockedIncrement(&s_trace_at) % TRACE_N] = off | (write ? 0x80000000u : 0);
}

/* CP's status (0xcc000000): the GP is always idle and its FIFO never over- or underflows, as the decoder drains the
 * pipe at once */
static u32 cp_read(u32 off, int size)
{
    if (off == 0x0000u) return 0x000Cu;
    return gc_reg(off, size);
}

static u32 pi_read(u32 off, int size)
{
    if (off == 0x302Cu && !gc_reg(0x302Cu, 4)) return size == 4 ? 0x246500B1u : 0x2465u; /* the Flipper revision */
    return gc_reg(off, size);
}

static void pi_write(u32 off, u32 v, int size)
{
    if (off == 0x3000u && size == 4) { /* the cause register: a written bit acknowledges */
        gc_reg_set(off, gc_reg(off, 4) & ~v, 4);
        return;
    }
    gc_reg_set(off, v, size);
    if (off == 0x3014u && size == 4) gc_wgp_reset_gather();
}

u32 gc_mmio_read(u32 off, int size)
{
    u32 v;
    note(off, 0);
    switch (off & 0xFC00u) {
    case 0x0000u: case 0x0400u: case 0x0800u: case 0x0C00u: return cp_read(off, size);
    case 0x2000u: case 0x2400u: return gc_vi_read(off, size, &v) ? v : gc_reg(off, size);
    case 0x3000u: return pi_read(off, size);
    case 0x5000u: case 0x6C00u: return gc_dsp_read(off, size, &v) ? v : gc_reg(off, size);
    case 0x6000u: return gc_di_read(off, size, &v) ? v : gc_reg(off, size);
    case 0x6400u: return gc_si_read(off, size, &v) ? v : gc_reg(off, size);
    case 0x6800u: return gc_exi_read(off, size, &v) ? v : gc_reg(off, size);
    case 0x8000u: return 0;
    default: return gc_reg(off, size);
    }
}

void gc_mmio_write(u32 off, u32 v, int size)
{
    if ((off & 0xF000u) == 0x8000u) { /* the write-gather pipe: counted by the decoder, not here (it is the busiest) */
        gc_wgp_write(v, size);
        return;
    }
    note(off, 1);
    switch (off & 0xFC00u) {
    case 0x0000u:
        gc_reg_set(off, v, size);
        if (off <= 3u && off + (u32)size > 2u) gc_wgp_link((gc_reg(0x0002u, 2) & 0x10u) != 0);
        return;
    case 0x1000u: if (!gc_pe_write(off, v, size)) gc_reg_set(off, v, size); return;
    case 0x2000u: case 0x2400u: if (!gc_vi_write(off, v, size)) gc_reg_set(off, v, size); return;
    case 0x3000u: pi_write(off, v, size); return;
    case 0x5000u: case 0x6C00u: if (!gc_dsp_write(off, v, size)) gc_reg_set(off, v, size); return;
    case 0x6000u: if (!gc_di_write(off, v, size)) gc_reg_set(off, v, size); return;
    case 0x6400u: if (!gc_si_write(off, v, size)) gc_reg_set(off, v, size); return;
    case 0x6800u: if (!gc_exi_write(off, v, size)) gc_reg_set(off, v, size); return;
    default: gc_reg_set(off, v, size); return;
    }
}

static const char *block_name(u32 off)
{
    static const struct { u32 lo; const char *name; } k[] = {{0x0000u, "CP"}, {0x1000u, "PE"}, {0x2000u, "VI"}, {0x3000u, "PI"},
                                                              {0x4000u, "MI"}, {0x5000u, "DSP"}, {0x6000u, "DI"}, {0x6400u, "SI"},
                                                              {0x6800u, "EXI"}, {0x6C00u, "AI"}, {0x7000u, "?"}};
    const char *n = "?";
    for (unsigned i = 0; i < sizeof k / sizeof k[0]; i++)
        if (off >= k[i].lo) n = k[i].name;
    return n;
}

void gc_hw_report(void)
{
    static const char *const irq[14] = {"error", "reset", "DI", "SI", "EXI", "AI", "DSP", "MI", "VI", "PE token", "PE finish", "CP", "debug", "HSP"};
    char line[1024];
    int n = 0;
    u32 top[8] = {0};
    for (u32 i = 0; i < 0x4000u; i++) { /* the most-read registers: a poll the run sat in shows here */
        for (unsigned k = 0; k < 8; k++) {
            if (s_reads[i] > (top[k] ? s_reads[top[k] - 1] : 0)) {
                memmove(top + k + 1, top + k, (7 - k) * sizeof top[0]);
                top[k] = i + 1;
                break;
            }
        }
    }
    n = sprintf_s(line, sizeof line, "hw most read:");
    for (unsigned k = 0; k < 8 && top[k]; k++)
        n += sprintf_s(line + n, sizeof line - n, " %s %04x x%ld", block_name((top[k] - 1) * 4), (top[k] - 1) * 4, s_reads[top[k] - 1]);
    port_log("%s\n", line);
    n = sprintf_s(line, sizeof line, "hw interrupts raised:");
    for (unsigned i = 0; i < 14; i++)
        if (s_irqs[i]) n += sprintf_s(line + n, sizeof line - n, " %s x%ld", irq[i], s_irqs[i]);
    port_log("%s\n", line);
    n = sprintf_s(line, sizeof line, "hw last accesses (oldest first):");
    for (u32 i = 0; i < TRACE_N; i++) {
        u32 t = s_trace[(u32)(s_trace_at + 1 + (LONG)i) % TRACE_N];
        if (t) n += sprintf_s(line + n, sizeof line - n, " %c%s:%04x", t >> 31 ? 'w' : 'r', block_name(t & 0xFFFFu), t & 0xFFFFu);
    }
    port_log("%s\n", line);
    gc_dev_report();
}
