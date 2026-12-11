/* x87 floating point of translated original-Xbox code, exact: docs/XBOX_X86_TARGET.md, "x87".
   The eight registers hold the 80-bit extended format as bits (XbF80 in XbCpu) and every operation is done in
   integer arithmetic and rounded once, to the precision and rounding the control word holds, so the bits are the
   processor's under 24-bit, 53-bit and 64-bit precision alike; no host floating point is used. The stack is a real
   stack (ftop, an empty bit per physical register). Written from the Intel manuals; our own code.
   What stops loudly instead of being approximated (xb_x87_stop does not return): a stack fault, a control word that
   unmasks an exception or holds the reserved precision, an unsupported 80-bit encoding, and the few cases the
   manuals leave open (two NaNs differing only in sign, a denormal operand with a NaN or an invalid operation,
   fprem by infinity or across an exponent difference of 64 or more). */
#ifndef XB_X87_H
#define XB_X87_H

#define XF_IE 0x01u
#define XF_DE 0x02u
#define XF_ZE 0x04u
#define XF_OE 0x08u
#define XF_UE 0x10u
#define XF_PE 0x20u
#define XF_C0 0x100u
#define XF_C1 0x200u
#define XF_C2 0x400u
#define XF_C3 0x4000u
#define XF_CC (XF_C0 | XF_C1 | XF_C2 | XF_C3)

enum { XB_FADD, XB_FSUB, XB_FMUL, XB_FDIV, XB_FSUBR, XB_FDIVR };

#define XB_RD64(p) (((u64)rd32((p) + 4u) << 32) | rd32(p))

#ifdef _MSC_VER
__declspec(noreturn)
#else
__attribute__((noreturn))
#endif
void xb_x87_stop(XbCpu *c, const char *why);

void xb_fpush(XbCpu *c, XbF80 v);
void xb_fpop(XbCpu *c);
void xb_fld32(XbCpu *c, u32 bits);
void xb_fld64(XbCpu *c, u64 bits);
void xb_fld80(XbCpu *c, u64 sig, u32 se);
void xb_fldst(XbCpu *c, u32 i);
void xb_fild(XbCpu *c, s64 v);
void xb_fldc(XbCpu *c, u32 which); /* 0 fld1, 1 fldl2t, 2 fldl2e, 3 fldpi, 4 fldlg2, 5 fldln2, 6 fldz */
u32 xb_fst32(XbCpu *c);
u64 xb_fst64(XbCpu *c);
XbF80 xb_fst80(XbCpu *c);
void xb_fstst(XbCpu *c, u32 i);
u64 xb_fist(XbCpu *c, u32 bits);
/* st(dst) = st(dst) op operand; the R forms: operand op st(dst). */
void xb_fop_st(XbCpu *c, u32 op, u32 dst, u32 src);
void xb_fop_m32(XbCpu *c, u32 op, u32 bits);
void xb_fop_m64(XbCpu *c, u32 op, u64 bits);
void xb_fop_int(XbCpu *c, u32 op, s32 v);
void xb_fcom_st(XbCpu *c, u32 i, u32 quiet);
void xb_fcom_m32(XbCpu *c, u32 bits);
void xb_fcom_m64(XbCpu *c, u64 bits);
void xb_fcom_int(XbCpu *c, s32 v);
u32 xb_fcomi(XbCpu *c, u32 i, u32 quiet); /* ZF in bit 6, PF in bit 2, CF in bit 0 */
void xb_ftst(XbCpu *c);
void xb_fxam(XbCpu *c);
void xb_fxch(XbCpu *c, u32 i);
void xb_fchs(XbCpu *c);
void xb_fabs(XbCpu *c);
void xb_fsqrt(XbCpu *c);
void xb_frndint(XbCpu *c);
void xb_fprem(XbCpu *c);
void xb_fldcw(XbCpu *c, u32 v);
u32 xb_fnstsw(XbCpu *c);
void xb_fnclex(XbCpu *c);
void xb_fninit(XbCpu *c);
void xb_fnsave(XbCpu *c, u32 addr, u32 bits);
void xb_frstor(XbCpu *c, u32 addr, u32 bits);
void xb_ffree(XbCpu *c, u32 i);
/* Port builds only (xb_x87_trans.c): the transcendental instruction whose D9 byte is which, in host double. */
void xb_ftrans(XbCpu *c, u32 which);

/* The arithmetic under the instructions (xb_x87_num.c). */
enum { XK_ZERO, XK_FIN, XK_INF, XK_QNAN, XK_SNAN };
typedef struct XbNum { /* finite: m has bit 63 set and the value is m * 2^(e - 63) */
    u32 k, s, den;
    s32 e;
    u64 m;
} XbNum;
typedef struct XbRes {
    XbF80 v;
    u32 fl, up;
} XbRes;

typedef struct XbFit { /* a rounded result: kind 0 zero, 1 q * 2^lsb, 2 infinity */
    u32 kind, fl, up;
    s32 lsb;
    u64 q;
} XbFit;

u32 xbn_rc(const XbCpu *c);
u32 xbn_top_bit(u64 q);
u64 xbn_round_at(u32 s, u64 hi, u64 lo, u32 st, u32 drop, u32 rc, u32 *inexact, u32 *up);
XbFit xbn_fit(u32 s, s32 e, u64 hi, u64 lo, u32 st, u32 p, u32 rc, s32 emin, s32 emax, u32 width);
XbNum xbn_unpack(XbCpu *c, XbF80 v);
XbF80 xbn_from_ieee(u64 u, u32 p, u32 eb, u32 *den);
XbF80 xbn_from_int(s64 v);
XbRes xbn_arith(XbCpu *c, u32 op, XbF80 a, XbF80 b, u32 den);
XbRes xbn_sqrt(XbCpu *c, XbF80 a);
XbRes xbn_rndint(XbCpu *c, XbF80 a);
XbRes xbn_prem(XbCpu *c, XbF80 a, XbF80 b, u32 *q, u32 *defined);
u64 xbn_to_ieee(XbCpu *c, XbF80 v, u32 p, u32 eb, u32 *fl, u32 *up);
u64 xbn_to_int(XbCpu *c, XbF80 v, u32 bits, u32 *fl, u32 *up);
int xbn_compare(XbCpu *c, XbF80 a, XbF80 b, u32 den, u32 *snan, u32 *den_out); /* -1, 0, 1, or 2 unordered */
XbF80 xbn_const(u32 which, u32 rc);

#endif
