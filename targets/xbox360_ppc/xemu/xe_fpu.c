/* xemu (Xenon): the floating-point instructions (Book I 4.6), with the results the oracle's Xenon fixups give
 * (TcFixups, the shared TcNaN and TcSingle):
 *  - an arithmetic result is the host's IEEE double one (round to nearest); a single-precision one is that double
 *    rounded to single by IEEE (subnormals included: TcSingle);
 *  - a NaN result is the first NaN of frA, frB, frC (the fields, not the assembly order) quieted, else the default
 *    NaN 0x7ff8000000000000; a single result keeps the top 23 fraction bits (TcNaN.arith); the fnm forms do not
 *    negate it;
 *  - the multiply-adds are fused (target.json "fma": "fused"; the runtime's ppc_fm* helpers are the oracle's model);
 *  - fctiw, fctiwz, fctid, fctidz saturate (the word ones sign-extended in the register: ppc_fctiw_fpr);
 *  - fneg, fabs change only the sign bit, NaN or not; fmr and fsel copy bits.
 * FPSCR is not modelled (the oracle refuses its moves); a record form (Rc = 1) and fnabs of a NaN (Ghidra's own
 * NaN, not fixed up) fall back, as do the estimates. */
#include <math.h>
#include "xe.h"

#define FD(w) ((int)((w) >> 21) & 31)
#define FA(w) ((int)((w) >> 16) & 31)
#define FB(w) ((int)((w) >> 11) & 31)
#define FC(w) ((int)((w) >> 6) & 31)
#define SIGN 0x8000000000000000ull
#define QUIET 0x0008000000000000ull
#define DEFAULT_NAN 0x7ff8000000000000ull
#define SINGLE_MASK 0xffffffffe0000000ull

static int nan64(u64 d) { return (d & 0x7ff0000000000000ull) == 0x7ff0000000000000ull && (d & 0x000fffffffffffffull); }

u64 xe_lfs_bits(u32 s)
{
    union { u32 u; f32 f; } v;
    if ((s & 0x7f800000u) == 0x7f800000u && (s & 0x007fffffu))
        return xe_model_ghnan ? DEFAULT_NAN : (u64)(s & 0x80000000u) << 32 | 0x7ff0000000000000ull | (u64)(s & 0x007fffffu) << 29;
    v.u = s;
    return xe_b((f64)v.f);
}

/* TcNaN.arith: p, q, r are frA, frB, frC's bits (in that order; 0 where the instruction has none) */
static u64 nan_result(u64 p, int np, u64 q, int nq, u64 r, int nr, int single)
{
    u64 v = DEFAULT_NAN;
    if (xe_model_ghnan) /* Ghidra's own: canonical with a NaN operand, else its invalid operation's */
        return (np && nan64(p)) || (nq && nan64(q)) || (nr && nan64(r)) ? DEFAULT_NAN : DEFAULT_NAN | SIGN;
    if (np && nan64(p)) v = p | QUIET;
    else if (nq && nan64(q)) v = q | QUIET;
    else if (nr && nan64(r)) v = r | QUIET;
    return single ? v & SINGLE_MASK : v;
}

static u64 single_of(f64 d) { return xe_b((f64)(f32)d); }

/* the A-form arithmetic of opcode 59 (single) and 63 (double) */
static void arith(Xe *x, u32 w, int single)
{
    u32 xo = (w >> 1) & 31;
    u64 ba = x->f[FA(w)], bb = x->f[FB(w)], bc = x->f[FC(w)], res;
    f64 a = xe_d(ba), b = xe_d(bb), c = xe_d(bc), d;
    int hasA = 1, hasB = 1, hasC = 0;
    switch (xo) {
    case 18: d = a / b; break;
    case 20: d = a - b; break;
    case 21: d = a + b; break;
    case 22: d = sqrt(b); hasA = 0; break;
    case 25: d = a * c; hasB = 0; hasC = 1; break;
    case 23:
        if (single) xe_fail("opcode 59 instruction", x->pc, w);
        x->f[FD(w)] = a >= 0.0 ? bc : bb; /* fsel: a NaN a gives b */
        return;
    case 28: case 29: case 30: case 31:
        hasC = 1;
        if (single) d = xo == 28 ? ppc_fmsubs(a, c, b) : xo == 29 ? ppc_fmadds(a, c, b)
                        : xo == 30 ? ppc_fnmsubs(a, c, b) : ppc_fnmadds(a, c, b);
        else d = xo == 28 ? ppc_fmsub(a, c, b) : xo == 29 ? ppc_fmadd(a, c, b)
                 : xo == 30 ? ppc_fnmsub(a, c, b) : ppc_fnmadd(a, c, b);
        res = xe_b(d);
        x->f[FD(w)] = nan64(res) ? nan_result(ba, 1, bb, 1, bc, 1, single) : res;
        return;
    default: xe_fail(single ? "opcode 59 instruction" : "opcode 63 instruction", x->pc, w); return;
    }
    res = xe_b(d);
    if (nan64(res)) res = nan_result(ba, hasA, bb, hasB, bc, hasC, single);
    else if (single) res = single_of(d);
    x->f[FD(w)] = res;
}

void xe_exec_fpu(Xe *x, u32 w)
{
    u32 xo = (w >> 1) & 0x3ff;
    int single = (w >> 26) == 59;
    u64 bb = x->f[FB(w)];
    f64 b = xe_d(bb);
    if (w & 1) xe_fail("floating-point record form (CR1)", x->pc, w);
    if ((xo & 31) >= 16) {
        arith(x, w, single);
        return;
    }
    if (single) xe_fail("opcode 59 instruction", x->pc, w);
    switch (xo) {
    case 0: case 32: {                                         /* fcmpu, fcmpo */
        f64 a = xe_d(x->f[FA(w)]);
        u32 v = a < b ? 8u : a > b ? 4u : a == b ? 2u : 1u;
        xe_setcr(x, (int)(w >> 23) & 7, v);
        return;
    }
    case 12:                                                   /* frsp */
        x->f[FD(w)] = nan64(bb) ? nan_result(bb, 1, 0, 0, 0, 0, 1) : single_of(b);
        return;
    case 14: x->f[FD(w)] = ppc_fctiw_fpr(ppc_fctiw(b)); return;
    case 15: x->f[FD(w)] = ppc_fctiw_fpr(ppc_fctiwz(b)); return;
    case 814: x->f[FD(w)] = (u64)ppc_fctid(b); return;
    case 815: x->f[FD(w)] = (u64)ppc_fctidz(b); return;
    case 846: x->f[FD(w)] = xe_b(ppc_fcfid(bb)); return;
    case 40: x->f[FD(w)] = bb ^ SIGN; return;                  /* fneg */
    case 264: x->f[FD(w)] = bb & ~SIGN; return;                /* fabs */
    case 72: x->f[FD(w)] = bb; return;                         /* fmr */
    case 136:                                                  /* fnabs */
        if (nan64(bb)) xe_fail("fnabs of a NaN", x->pc, w);
        x->f[FD(w)] = bb | SIGN;
        return;
    default: xe_fail("opcode 63 instruction (FPSCR or estimate)", x->pc, w);
    }
}
