/* The console's own instructions in translated code (xb_rt.h; the translator's port mode, lift_bits.py): int3 and hlt
 * stop the run with their address, rdtsc counts at the Xbox's 733 MHz on the run's clock, cpuid answers as the
 * console's Pentium III (Coppermine, family 6 model 8) does, and the I/O ports (the PIC, the PIT, the SMBus) read as
 * zeros and swallow writes, each port's first use logged.
 *
 * Nearest existing: xbp_call.c's xb_divide_fault, the other processor event a title can raise; this file holds the
 * instructions that need the console rather than memory. */
#include <string.h>
#include "xbp.h"
#include "base.h"

static u64 s_tsc_last;
static u32 s_in, s_out;
static u8 s_seen[0x10000];

void xb_trap(XbCpu *c, u32 addr, u32 kind)
{
    (void)c;
    xbp_stop(kind == 3 ? "int3" : "hlt", "the title stopped itself here (a debug break or a halt)", addr);
}

u64 xb_rdtsc(void)
{
    u64 t = xbp_now_ms() * 733333ull;
    if (t <= s_tsc_last) t = s_tsc_last + 1u; /* never stands still: titles spin on it */
    return s_tsc_last = t;
}

void xb_cpuid(u32 leaf, u32 sub, u32 out[4])
{
    (void)sub;
    memset(out, 0, 4 * sizeof *out);
    if (leaf == 0) {
        out[0] = 2u, out[1] = 0x756e6547u, out[3] = 0x49656e69u, out[2] = 0x6c65746eu; /* "GenuineIntel" */
    } else if (leaf == 1) {
        out[0] = 0x00000683u, out[3] = 0x0383f9ffu; /* fpu tsc cx8 cmov mmx fxsr sse */
    } else if (leaf == 2) {
        out[0] = 0x03020101u, out[3] = 0x0c040882u;
    }
}

u32 xb_port_in(u32 port, u32 bits)
{
    port &= 0xffffu;
    s_in++;
    if (!s_seen[port]) s_seen[port] = 1, port_log("io: first read of port %04x (%u bits) answers 0\n", port, bits);
    return 0;
}

void xb_port_out(u32 port, u32 bits, u32 v)
{
    port &= 0xffffu;
    s_out++;
    if (!s_seen[port]) s_seen[port] = 1, port_log("io: first write of port %04x (%u bits, %08x) ignored\n", port, bits, v);
}
