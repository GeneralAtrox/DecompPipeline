/* xemu (Xenon): opcode 31's register instructions (Book I 3.3): the XO-form arithmetic, the X-form logical, shift,
 * extend and count instructions, compares and traps, and the CR and SPR moves. The loads and stores of opcode 31 are
 * xe_mem.c's.
 *
 * Results are 64-bit; XER[CA] of the carry forms is the carry out of the low word (TcFixups.mode32After) and a
 * record form's CR0 that of the low word. The overflow forms (OE = 1) fall back: the oracle's OV and SO rules for
 * them were never checked against the Xenon. */
#include "xe.h"

#define RD(w) ((int)((w) >> 21) & 31)
#define RA(w) ((int)((w) >> 16) & 31)
#define RB(w) ((int)((w) >> 11) & 31)

static void cmp_x(Xe *x, u32 w, int logical)
{
    int field = (int)(w >> 23) & 7, l = (int)(w >> 21) & 1;
    u64 a = x->r[RA(w)], b = x->r[RB(w)];
    u32 v;
    if (logical) {
        u64 p = l ? a : (u32)a, q = l ? b : (u32)b;
        v = p < q ? 8u : p > q ? 4u : 2u;
    } else {
        s64 p = l ? (s64)a : (s64)(s32)(u32)a, q = l ? (s64)b : (s64)(s32)(u32)b;
        v = p < q ? 8u : p > q ? 4u : 2u;
    }
    xe_setcr(x, field, v | x->so);
}

static void trap_x(Xe *x, u32 w, int dword)
{
    u32 to = (w >> 21) & 31;
    u64 ua = x->r[RA(w)], ub = x->r[RB(w)];
    s64 a = dword ? (s64)ua : (s64)(s32)(u32)ua, b = dword ? (s64)ub : (s64)(s32)(u32)ub;
    if (((to & 16) && a < b) || ((to & 8) && a > b) || ((to & 4) && a == b) || ((to & 2) && (u64)a < (u64)b)
        || ((to & 1) && (u64)a > (u64)b))
        xe_fail("trap taken (the oracle's vector would be invalid)", x->pc, w);
}

static int is_div(u32 xo9) { return xo9 == 491 || xo9 == 459 || xo9 == 489 || xo9 == 457; }

/* the XO-form arithmetic: 1 when xo9 is one */
static int arith(Xe *x, u32 w, u32 xo9)
{
    u64 a = x->r[RA(w)], b = x->r[RB(w)], v;
    u32 cin = x->ca;
    if (is_div(xo9) && (xo9 == 491 || xo9 == 459 ? (u32)b == 0 : b == 0)) xe_fail("division by zero", x->pc, w);
    switch (xo9) {
    case 266: v = a + b; break;                                                  /* add */
    case 10: v = a + b; x->ca = xe_carry32(1, a, b, 0); break;                   /* addc */
    case 138: v = a + b + cin; x->ca = xe_carry32(3, a, b, cin); break;          /* adde */
    case 202: v = a + cin; x->ca = xe_carry32(3, a, 0, cin); break;              /* addze */
    case 234: v = a + ~0ull + cin; x->ca = xe_carry32(3, a, ~0ull, cin); break;  /* addme */
    case 40: v = b - a; break;                                                   /* subf */
    case 8: v = b - a; x->ca = xe_carry32(2, a, b, 0); break;                    /* subfc */
    case 136: v = ~a + b + cin; x->ca = xe_carry32(4, a, b, cin); break;         /* subfe */
    case 200: v = ~a + cin; x->ca = xe_carry32(4, a, 0, cin); break;             /* subfze */
    case 232: v = ~a + ~0ull + cin; x->ca = xe_carry32(4, a, ~0ull, cin); break; /* subfme */
    case 104: v = 0 - a; break;                                                  /* neg */
    case 235: v = ppc_mullw(a, b); break;
    case 233: v = a * b; break;                                                  /* mulld */
    case 75: v = ppc_mulhw(a, b); break;
    case 11: v = ppc_mulhwu(a, b); break;
    case 73: v = ppc_mulhd(a, b); break;
    case 9: v = ppc_mulhdu(a, b); break;
    case 491: v = ppc_divw(a, b); break;
    case 459: v = ppc_divwu(a, b); break;
    case 489: v = ppc_divd(a, b); break;
    case 457: v = ppc_divdu(a, b); break;
    default: return 0;
    }
    if (w & 0x400u) xe_fail("overflow form (OE = 1)", x->pc, w);
    x->r[RD(w)] = v;
    if (w & 1) xe_cr0(x, v);
    return 1;
}

static void spr(Xe *x, u32 w, int to)
{
    u32 n = ((w >> 16) & 31) | ((w >> 11) & 31) << 5;
    u64 *r = &x->r[RD(w)];
    if (n == 8) {
        if (to) x->lr = *r;
        else *r = x->lr;
    } else if (n == 9) {
        if (to) x->ctr = *r;
        else *r = x->ctr;
    } else {
        xe_fail(to ? "mtspr of an unmodelled register" : "mfspr of an unmodelled register", x->pc, w);
    }
}

void xe_exec31(Xe *x, u32 w)
{
    u32 xo = (w >> 1) & 0x3ff;
    int s = RD(w);
    u64 rs = x->r[s], rb = x->r[RB(w)], v;
    u32 ca = 0;
    if (arith(x, w, xo & 0x1ff)) return;
    switch (xo) {
    case 0: cmp_x(x, w, 0); return;
    case 32: cmp_x(x, w, 1); return;
    case 4: trap_x(x, w, 0); return;
    case 68: trap_x(x, w, 1); return;
    case 28: v = rs & rb; break;                                      /* and */
    case 60: v = rs & ~rb; break;                                     /* andc */
    case 444: v = rs | rb; break;                                     /* or (mr) */
    case 412: v = rs | ~rb; break;                                    /* orc */
    case 316: v = rs ^ rb; break;                                     /* xor */
    case 476: v = ~(rs & rb); break;                                  /* nand */
    case 124: v = ~(rs | rb); break;                                  /* nor (not) */
    case 284: v = ~(rs ^ rb); break;                                  /* eqv */
    case 954: v = (u64)(s64)(s8)(u8)rs; break;                        /* extsb */
    case 922: v = (u64)(s64)(s16)(u16)rs; break;                      /* extsh */
    case 986: v = (u64)(s64)(s32)(u32)rs; break;                      /* extsw */
    case 26: v = ppc_cntlzw(rs); break;
    case 58: v = ppc_cntlzd(rs); break;
    case 24: v = ppc_slw(rs, rb); break;
    case 536: v = ppc_srw(rs, rb); break;
    case 27: v = ppc_sld(rs, rb); break;
    case 539: v = ppc_srd(rs, rb); break;
    case 792: v = ppc_sraw(rs, rb, &ca); x->ca = ca; break;
    case 824: v = ppc_srawi(rs, RB(w), &ca); x->ca = ca; break;
    case 794: v = ppc_srad(rs, rb, &ca); x->ca = ca; break;
    case 826: case 827:                                               /* sradi (sh[5] is bit 1) */
        v = ppc_sradi(rs, RB(w) | (int)(w >> 1 & 1) << 5, &ca);
        x->ca = ca;
        break;
    case 19:                                                          /* mfcr */
        if (w & 0x00100000u) xe_fail("mfocrf", x->pc, w);
        x->r[s] = x->cr;
        return;
    case 144: {                                                       /* mtcrf */
        u32 fxm = (w >> 12) & 0xff;
        if (w & 0x00100000u) xe_fail("mtocrf", x->pc, w);
        for (int k = 0; k < 8; k++)
            if (fxm >> (7 - k) & 1) xe_setcr(x, k, (u32)rs >> (28 - 4 * k));
        return;
    }
    case 339: spr(x, w, 0); return;
    case 467: spr(x, w, 1); return;
    case 278: case 246: case 598: case 854: return;                   /* dcbt, dcbtst, sync, eieio */
    default: xe_fail("opcode 31 instruction", x->pc, w); return;
    }
    x->r[RA(w)] = v;
    if (w & 1) xe_cr0(x, v);
}
