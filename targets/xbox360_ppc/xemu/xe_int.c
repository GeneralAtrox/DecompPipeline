/* xemu (Xenon): the instruction dispatch, the D-form integer instructions, the rotates, the branches and the CR
 * logical instructions (PowerPC Book I chapters 2 and 3).
 *
 * Registers are 64 bits and every result is the 64-bit one, as the oracle's PowerPC:BE:64 language computes it, with
 * the oracle's 32-bit-mode corrections (TcFixups: the Xenon runs with MSR[SF] = 0): a record form's CR0 is that of
 * the result's low word, and XER[CA] of the carry instructions is the carry out of the low word. A compare with L = 0
 * compares the low words. The rotate and shift results are the runtime's helpers (tc_ppc.c), which are the oracle's
 * own model. A branch's CTR test uses the 64-bit CTR; a target through LR or CTR is their low word, unmasked. */
#include "xe.h"

#define RD(w) ((int)((w) >> 21) & 31)
#define RA(w) ((int)((w) >> 16) & 31)
#define RB(w) ((int)((w) >> 11) & 31)
#define SIMM(w) ((u64)(s64)(s16)((w) & 0xffffu))
#define UIMM(w) ((u64)((w) & 0xffffu))

void xe_setcr(Xe *x, int field, u32 v4)
{
    int sh = 28 - 4 * field;
    x->cr = (x->cr & ~(15u << sh)) | (v4 & 15u) << sh;
}

u32 xe_crbit(const Xe *x, int bit) { return (x->cr >> (31 - bit)) & 1u; }

void xe_cr0(Xe *x, u64 result)
{
    s32 lo = (s32)(u32)result;
    xe_setcr(x, 0, (lo < 0 ? 8u : lo > 0 ? 4u : 2u) | x->so);
}

/* rule 1 a + b, 2 ~a + b + 1, 3 a + b + CA, 4 ~a + b + CA: the carry out of the low 32 bits */
u32 xe_carry32(int rule, u64 a, u64 b, u32 cin)
{
    u64 aa = (rule == 2 || rule == 4 ? ~a : a) & 0xffffffffull;
    u64 extra = rule == 1 ? 0 : rule == 2 ? 1 : cin;
    return (u32)((aa + (b & 0xffffffffull) + extra) >> 32) & 1u;
}

static void cmp_signed(Xe *x, int field, s64 a, s64 b)
{
    xe_setcr(x, field, (a < b ? 8u : a > b ? 4u : 2u) | x->so);
}

static void cmp_unsigned(Xe *x, int field, u64 a, u64 b)
{
    xe_setcr(x, field, (a < b ? 8u : a > b ? 4u : 2u) | x->so);
}

/* cmpi, cmpli, cmp, cmpl: L (bit 21) picks the doublewords, else the low words */
static void compare(Xe *x, u32 w, int logical, u64 b)
{
    int field = (int)(w >> 23) & 7, l = (int)(w >> 21) & 1;
    u64 a = x->r[RA(w)];
    if (w & 0x00400000u) xe_fail("compare with a reserved bit", x->pc, w);
    if (logical) cmp_unsigned(x, field, l ? a : (u32)a, l ? b : (u32)b);
    else cmp_signed(x, field, l ? (s64)a : (s64)(s32)(u32)a, l ? (s64)b : (s64)(s32)(u32)b);
}

static void trap(Xe *x, u32 w, s64 a, s64 b)
{
    u32 to = (w >> 21) & 31;
    if (((to & 16) && a < b) || ((to & 8) && a > b) || ((to & 4) && a == b) || ((to & 2) && (u64)a < (u64)b)
        || ((to & 1) && (u64)a > (u64)b))
        xe_fail("trap taken (the oracle's vector would be invalid)", x->pc, w);
}

/* bc, bclr, bcctr: BO's decrement and condition, then the branch (LK: LR = the next instruction) */
static void branch_cond(Xe *x, u32 w, int kind, u32 target)
{
    u32 bo = (w >> 21) & 31, bi = (w >> 16) & 31;
    if (!(bo & 4)) {
        if (kind == 2) xe_fail("bcctr decrementing CTR", x->pc, w);
        x->ctr--;
    }
    int ctr_ok = (bo & 4) || ((u32)(x->ctr != 0) != ((bo >> 1) & 1u));
    int cond_ok = (bo & 16) || xe_crbit(x, (int)bi) == ((bo >> 3) & 1);
    if (kind == 1) target = (u32)x->lr;  /* the oracle keeps the low two bits (Ghidra's goto [LR]): a CALL record's */
    if (kind == 2) target = (u32)x->ctr; /* target through a random pointer is CTR as it is, as the C passes it */
    if (w & 1) {
        x->lr = (u64)x->pc + 4;
        x->call = 1;
        x->computed = kind != 0;
    }
    if (ctr_ok && cond_ok) x->npc = target;
}

static void op19(Xe *x, u32 w)
{
    u32 xo = (w >> 1) & 0x3ff;
    int d = RD(w), a = RA(w), b = RB(w);
    u32 ba = xe_crbit(x, a), bb = xe_crbit(x, b), r;
    switch (xo) {
    case 16: branch_cond(x, w, 1, 0); return;
    case 528: branch_cond(x, w, 2, 0); return;
    case 0: xe_setcr(x, d >> 2, x->cr >> (28 - 4 * (a >> 2))); return; /* mcrf */
    case 150: return;                                                   /* isync */
    case 257: r = ba & bb; break;                                       /* crand */
    case 449: r = ba | bb; break;                                       /* cror */
    case 193: r = ba ^ bb; break;                                       /* crxor */
    case 225: r = !(ba & bb); break;                                    /* crnand */
    case 33: r = !(ba | bb); break;                                     /* crnor */
    case 289: r = ba == bb; break;                                      /* creqv */
    case 129: r = ba & !bb; break;                                      /* crandc */
    case 417: r = ba | !bb; break;                                      /* crorc */
    default: xe_fail("opcode 19 instruction", x->pc, w); return;
    }
    x->cr = (x->cr & ~(1u << (31 - d))) | (r & 1u) << (31 - d);
}

/* rldicl, rldicr, rldic, rldimi (MD form) and rldcl, rldcr (MDS form) */
static void op30(Xe *x, u32 w)
{
    u64 s = x->r[RD(w)], v;
    int sh = (int)((w >> 11) & 31) | (int)((w >> 1) & 1) << 5;
    u32 m6 = (w >> 5) & 0x3f;
    int mb = (int)((m6 & 1) << 5 | m6 >> 1);
    switch ((w >> 2) & 7) {
    case 0: v = ppc_rldicl(s, sh, mb); break;
    case 1: v = ppc_rldicr(s, sh, mb); break;
    case 2: v = ppc_rldic(s, sh, mb); break;
    case 3: v = ppc_rldimi(x->r[RA(w)], s, sh, mb); break;
    case 4:
        if (((w >> 1) & 15) == 8) v = ppc_rldcl(s, x->r[RB(w)], mb);
        else if (((w >> 1) & 15) == 9) v = ppc_rldcr(s, x->r[RB(w)], mb);
        else xe_fail("opcode 30 instruction", x->pc, w), v = 0;
        break;
    default: xe_fail("opcode 30 instruction", x->pc, w); v = 0;
    }
    x->r[RA(w)] = v;
    if (w & 1) xe_cr0(x, v);
}

static void rotate(Xe *x, u32 w, int op)
{
    u64 s = x->r[RD(w)], v;
    int sh = RB(w), mb = (int)(w >> 6) & 31, me = (int)(w >> 1) & 31;
    if (op == 20) v = ppc_rlwimi(x->r[RA(w)], s, sh, mb, me);
    else if (op == 21) v = ppc_rlwinm(s, sh, mb, me);
    else v = ppc_rlwnm(s, x->r[RB(w)], mb, me);
    x->r[RA(w)] = v;
    if (w & 1) xe_cr0(x, v);
}

void xe_exec(Xe *x, u32 w)
{
    u32 op = w >> 26;
    int d = RD(w), a = RA(w);
    u64 ra = x->r[a], v;
    switch (op) {
    case 2: trap(x, w, (s64)ra, (s64)SIMM(w)); return;                                     /* tdi */
    case 3: trap(x, w, (s64)(s32)(u32)ra, (s64)(s32)(u32)SIMM(w)); return;                 /* twi */
    case 4: xe_exec_vmx(x, w); return;
    case 7: x->r[d] = ra * SIMM(w); return;                                                /* mulli */
    case 8:                                                                                /* subfic */
        x->r[d] = SIMM(w) - ra;
        x->ca = xe_carry32(2, ra, SIMM(w), 0);
        return;
    case 10: compare(x, w, 1, UIMM(w)); return;                                            /* cmpli */
    case 11: compare(x, w, 0, SIMM(w)); return;                                            /* cmpi */
    case 12:                                                                               /* addic */
    case 13:                                                                               /* addic. */
        v = ra + SIMM(w);
        x->ca = xe_carry32(1, ra, SIMM(w), 0);
        x->r[d] = v;
        if (op == 13) xe_cr0(x, v);
        return;
    case 14: x->r[d] = (a ? ra : 0) + SIMM(w); return;                                     /* addi */
    case 15: x->r[d] = (a ? ra : 0) + (SIMM(w) << 16); return;                             /* addis */
    case 16: branch_cond(x, w, 0, (w & 2 ? 0 : x->pc) + (u32)(s32)(s16)(w & 0xfffcu)); return; /* bc */
    case 18: {                                                                             /* b */
        u32 li = w & 0x03fffffcu;
        if (li & 0x02000000u) li |= 0xfc000000u;
        x->npc = (w & 2 ? 0 : x->pc) + li;
        if (w & 1) x->lr = (u64)x->pc + 4, x->call = 1;
        return;
    }
    case 19: op19(x, w); return;
    case 20: case 21: case 23: rotate(x, w, (int)op); return;
    case 24: x->r[a] = x->r[d] | UIMM(w); return;                                          /* ori */
    case 25: x->r[a] = x->r[d] | UIMM(w) << 16; return;                                    /* oris */
    case 26: x->r[a] = x->r[d] ^ UIMM(w); return;                                          /* xori */
    case 27: x->r[a] = x->r[d] ^ UIMM(w) << 16; return;                                    /* xoris */
    case 28: x->r[a] = v = x->r[d] & UIMM(w); xe_cr0(x, v); return;                        /* andi. */
    case 29: x->r[a] = v = x->r[d] & UIMM(w) << 16; xe_cr0(x, v); return;                  /* andis. */
    case 30: op30(x, w); return;
    case 31: if (!xe_exec_memx(x, w)) xe_exec31(x, w); return;
    case 59: case 63: xe_exec_fpu(x, w); return;
    default:
        if (!xe_exec_mem(x, w)) xe_fail("instruction", x->pc, w);
    }
}
