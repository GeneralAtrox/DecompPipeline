/* gba_cpu.h: the guest state and helpers the GBA ARM7TDMI translator's C (gba_translate.py) is written against.
   The port runtime supplies the memory bus (gba_r8..gba_w32), the BIOS calls (gba_swi) and gba_unhandled; the
   translated file supplies gba_dispatch. Shift helpers follow the barrel shifter's register-shift rules; immediate
   shifts arrive normalised (LSR/ASR #32, RRX) so one helper serves both. */
#ifndef GBA_CPU_H
#define GBA_CPU_H
#include <stdint.h>

typedef struct gba_cpu {
    uint32_t r[16];
    uint32_t n, z, c, v;   /* flags, each 0 or 1 */
    uint32_t pc, t;        /* where execution continues, and the Thumb bit, when translated code leaves */
    uint32_t ctl, spsr;    /* CPSR bits 7..0 without T (I, F, mode), the current SPSR */
    uint32_t halted, fault_pc;
} gba_cpu_t;

uint32_t gba_r8(gba_cpu_t *cpu, uint32_t a);
uint32_t gba_r16(gba_cpu_t *cpu, uint32_t a);
uint32_t gba_r32(gba_cpu_t *cpu, uint32_t a);
void gba_w8(gba_cpu_t *cpu, uint32_t a, uint32_t v);
void gba_w16(gba_cpu_t *cpu, uint32_t a, uint32_t v);
void gba_w32(gba_cpu_t *cpu, uint32_t a, uint32_t v);
void gba_swi(gba_cpu_t *cpu, uint32_t n);
void gba_unhandled(gba_cpu_t *cpu, uint32_t addr);
void gba_dispatch(gba_cpu_t *cpu);

#define GBA_LSL 0u
#define GBA_LSR 1u
#define GBA_ASR 2u
#define GBA_ROR 3u
#define GBA_RRX 4u

static inline uint32_t gba_ror(uint32_t v, uint32_t n)
{
    n &= 31u;
    return n ? (v >> n) | (v << (32u - n)) : v;
}

static inline uint32_t gba_shift(uint32_t v, uint32_t type, uint32_t n, uint32_t *c)
{
    if (type == GBA_RRX) {
        uint32_t r = (*c << 31) | (v >> 1);
        *c = v & 1u;
        return r;
    }
    if (n == 0u)
        return v;
    switch (type) {
    case GBA_LSL:
        if (n < 32u) { *c = (v >> (32u - n)) & 1u; return v << n; }
        *c = n == 32u ? v & 1u : 0u;
        return 0u;
    case GBA_LSR:
        if (n < 32u) { *c = (v >> (n - 1u)) & 1u; return v >> n; }
        *c = n == 32u ? v >> 31 : 0u;
        return 0u;
    case GBA_ASR:
        if (n < 32u) { *c = (v >> (n - 1u)) & 1u; return (uint32_t)((int32_t)v >> n); }
        *c = v >> 31;
        return (uint32_t)((int32_t)v >> 31);
    default:
        n &= 31u;
        if (n == 0u) { *c = v >> 31; return v; }
        *c = (v >> (n - 1u)) & 1u;
        return gba_ror(v, n);
    }
}

static inline uint32_t gba_shv(uint32_t v, uint32_t type, uint32_t n, uint32_t c)
{
    return gba_shift(v, type, n, &c);
}

static inline void gba_nz(gba_cpu_t *cpu, uint32_t r)
{
    cpu->n = r >> 31;
    cpu->z = r == 0u;
}

/* a + b + cin; subtraction is a + ~b + carry, as the ALU does it. With s, sets N Z C V. */
static inline uint32_t gba_adc(gba_cpu_t *cpu, uint32_t a, uint32_t b, uint32_t cin, int s)
{
    uint64_t w = (uint64_t)a + b + cin;
    uint32_t r = (uint32_t)w;
    if (s) {
        cpu->c = (uint32_t)(w >> 32);
        cpu->v = ((a ^ r) & (b ^ r)) >> 31;
        gba_nz(cpu, r);
    }
    return r;
}

static inline uint32_t gba_ld32(gba_cpu_t *cpu, uint32_t a)
{
    return gba_ror(gba_r32(cpu, a & ~3u), (a & 3u) * 8u);
}

static inline uint32_t gba_ld16(gba_cpu_t *cpu, uint32_t a)
{
    return gba_ror(gba_r16(cpu, a & ~1u), (a & 1u) * 8u);
}

static inline uint32_t gba_ld16s(gba_cpu_t *cpu, uint32_t a)
{
    if (a & 1u)
        return (uint32_t)(int32_t)(int8_t)(uint8_t)gba_r8(cpu, a);
    return (uint32_t)(int32_t)(int16_t)(uint16_t)gba_r16(cpu, a);
}

static inline uint32_t gba_ld8s(gba_cpu_t *cpu, uint32_t a)
{
    return (uint32_t)(int32_t)(int8_t)(uint8_t)gba_r8(cpu, a);
}

static inline uint32_t gba_cpsr(const gba_cpu_t *cpu)
{
    return cpu->n << 31 | cpu->z << 30 | cpu->c << 29 | cpu->v << 28 | cpu->t << 5 | cpu->ctl;
}

static inline void gba_msr(gba_cpu_t *cpu, uint32_t v, uint32_t mask, int spsr)
{
    if (spsr) {
        uint32_t k, m = 0u;
        for (k = 0u; k < 4u; k++)
            if (mask >> k & 1u)
                m |= 0xFFu << (8u * k);
        cpu->spsr = (cpu->spsr & ~m) | (v & m);
        return;
    }
    if (mask & 8u) {
        cpu->n = v >> 31;
        cpu->z = v >> 30 & 1u;
        cpu->c = v >> 29 & 1u;
        cpu->v = v >> 28 & 1u;
    }
    if (mask & 1u)
        cpu->ctl = v & 0xDFu;
}

static inline void gba_jump(gba_cpu_t *cpu, uint32_t v, uint32_t thumb)
{
    cpu->t = thumb;
    cpu->pc = thumb ? v & ~1u : v & ~3u;
}

/* Runs translated code from cpu->pc until it reaches ret (a call's return address) or halts. */
static inline void gba_run_until(gba_cpu_t *cpu, uint32_t ret)
{
    while (cpu->pc != ret && !cpu->halted)
        gba_dispatch(cpu);
}
#endif
