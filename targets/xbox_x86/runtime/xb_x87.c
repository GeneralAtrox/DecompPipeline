/* The x87 instructions of translated original-Xbox code (xb_x87.h), on the state in XbCpu: st[] are the physical
   registers, ftop the top of the stack, fempty a bit per empty physical register, fsw the status word without TOP.
   Condition bits the manuals leave undefined after an instruction keep their value. Written from the Intel
   instruction reference; our own code. */
#include "xb_rt.h"
#include "xb_x87.h"

static XbF80 *reg(XbCpu *c, u32 i)
{
    u32 k = (c->ftop + i) & 7u;
    if ((c->fempty >> k) & 1u) xb_x87_stop(c, "x87 stack underflow");
    return &c->st[k];
}

static void set(XbCpu *c, u32 i, XbF80 v)
{
    u32 k = (c->ftop + i) & 7u;
    c->st[k] = v;
    c->fempty &= ~(1u << k);
}

void xb_fpush(XbCpu *c, XbF80 v)
{
    u32 k = (c->ftop - 1u) & 7u;
    if (!((c->fempty >> k) & 1u)) xb_x87_stop(c, "x87 stack overflow");
    c->ftop = k;
    c->st[k] = v;
    c->fempty &= ~(1u << k);
}

void xb_fpop(XbCpu *c)
{
    (void)reg(c, 0);
    c->fempty |= 1u << c->ftop;
    c->ftop = (c->ftop + 1u) & 7u;
}

/* The end of an instruction: exception flags and C1; C0 C2 C3 stay. */
static void done(XbCpu *c, u32 fl, u32 c1)
{
    c->fsw = (c->fsw & ~XF_C1) | fl | (c1 ? XF_C1 : 0u);
}

/* The same for an instruction that defines all four condition bits. */
static void done_cc(XbCpu *c, u32 fl, u32 cc)
{
    c->fsw = (c->fsw & ~XF_CC) | fl | cc;
}

static XbF80 quiet_load(XbCpu *c, u64 bits, u32 p, u32 eb)
{
    u32 den;
    XbF80 v = xbn_from_ieee(bits, p, eb, &den);
    if ((v.se & 0x7fffu) == 0x7fffu && (v.sig << 1) != 0 && !((v.sig >> 62) & 1)) {
        v.sig |= (u64)1 << 62;
        den = XF_IE;
    } else den = den ? XF_DE : 0u;
    xb_fpush(c, v);
    done(c, den, 0);
    return v;
}

void xb_fld32(XbCpu *c, u32 bits) { (void)quiet_load(c, bits, 24, 8); }
void xb_fld64(XbCpu *c, u64 bits) { (void)quiet_load(c, bits, 53, 11); }

void xb_fld80(XbCpu *c, u64 sig, u32 se)
{
    XbF80 v;
    v.sig = sig; v.se = se & 0xffffu;
    (void)xbn_unpack(c, v);
    xb_fpush(c, v);
    done(c, 0, 0);
}

void xb_fldst(XbCpu *c, u32 i)
{
    XbF80 v = *reg(c, i);
    xb_fpush(c, v);
    done(c, 0, 0);
}

void xb_fild(XbCpu *c, s64 v)
{
    xb_fpush(c, xbn_from_int(v));
    done(c, 0, 0);
}

void xb_fldc(XbCpu *c, u32 which)
{
    xb_fpush(c, xbn_const(which, (c->fcw >> 10) & 3u));
    done(c, 0, 0);
}

u32 xb_fst32(XbCpu *c)
{
    u32 fl, up;
    u64 r = xbn_to_ieee(c, *reg(c, 0), 24, 8, &fl, &up);
    done(c, fl, up);
    return (u32)r;
}

u64 xb_fst64(XbCpu *c)
{
    u32 fl, up;
    u64 r = xbn_to_ieee(c, *reg(c, 0), 53, 11, &fl, &up);
    done(c, fl, up);
    return r;
}

XbF80 xb_fst80(XbCpu *c)
{
    XbF80 v = *reg(c, 0);
    done(c, 0, 0);
    return v;
}

void xb_fstst(XbCpu *c, u32 i)
{
    set(c, i, *reg(c, 0));
    done(c, 0, 0);
}

u64 xb_fist(XbCpu *c, u32 bits)
{
    u32 fl, up;
    u64 r = xbn_to_int(c, *reg(c, 0), bits, &fl, &up);
    done(c, fl, up);
    return r;
}

static void arith(XbCpu *c, u32 op, u32 dst, XbF80 b, u32 den)
{
    XbF80 a = *reg(c, dst);
    XbRes r;
    if (op == XB_FSUBR) r = xbn_arith(c, XB_FSUB, b, a, den);
    else if (op == XB_FDIVR) r = xbn_arith(c, XB_FDIV, b, a, den);
    else r = xbn_arith(c, op, a, b, den);
    set(c, dst, r.v);
    done(c, r.fl, r.up);
}

void xb_fop_st(XbCpu *c, u32 op, u32 dst, u32 src)
{
    (void)reg(c, dst);
    arith(c, op, dst, *reg(c, src), 0);
}

void xb_fop_m32(XbCpu *c, u32 op, u32 bits)
{
    u32 den;
    XbF80 b = xbn_from_ieee(bits, 24, 8, &den);
    arith(c, op, 0, b, den);
}

void xb_fop_m64(XbCpu *c, u32 op, u64 bits)
{
    u32 den;
    XbF80 b = xbn_from_ieee(bits, 53, 11, &den);
    arith(c, op, 0, b, den);
}

void xb_fop_int(XbCpu *c, u32 op, s32 v) { arith(c, op, 0, xbn_from_int(v), 0); }

static u32 compare(XbCpu *c, XbF80 b, u32 den, u32 quiet, int *order)
{
    u32 snan, d;
    *order = xbn_compare(c, *reg(c, 0), b, den, &snan, &d);
    return (d ? XF_DE : 0u) | ((*order == 2 && (snan || !quiet)) ? XF_IE : 0u);
}

static void fcom(XbCpu *c, XbF80 b, u32 den, u32 quiet)
{
    int o;
    u32 fl = compare(c, b, den, quiet, &o);
    done_cc(c, fl, o == 2 ? XF_C3 | XF_C2 | XF_C0 : o == 0 ? XF_C3 : o < 0 ? XF_C0 : 0u);
}

void xb_fcom_st(XbCpu *c, u32 i, u32 quiet)
{
    (void)reg(c, 0);
    fcom(c, *reg(c, i), 0, quiet);
}

void xb_fcom_m32(XbCpu *c, u32 bits)
{
    u32 den;
    XbF80 b = xbn_from_ieee(bits, 24, 8, &den);
    fcom(c, b, den, 0);
}

void xb_fcom_m64(XbCpu *c, u64 bits)
{
    u32 den;
    XbF80 b = xbn_from_ieee(bits, 53, 11, &den);
    fcom(c, b, den, 0);
}

void xb_fcom_int(XbCpu *c, s32 v) { fcom(c, xbn_from_int(v), 0, 0); }

void xb_ftst(XbCpu *c)
{
    XbF80 z;
    z.sig = 0; z.se = 0;
    fcom(c, z, 0, 0);
}

u32 xb_fcomi(XbCpu *c, u32 i, u32 quiet)
{
    int o;
    u32 fl;
    (void)reg(c, 0);
    fl = compare(c, *reg(c, i), 0, quiet, &o) & XF_IE; /* the manual lists no denormal exception for fcomi */
    done(c, fl, 0);
    return o == 2 ? 0x45u : o == 0 ? 0x40u : o < 0 ? 0x01u : 0u;
}

void xb_fxam(XbCpu *c)
{
    XbF80 v = c->st[c->ftop & 7u];
    u32 ex = v.se & 0x7fffu, cc;
    if ((c->fempty >> (c->ftop & 7u)) & 1u) cc = XF_C3 | XF_C0;
    else if (ex == 0x7fffu && (v.sig >> 63)) cc = (v.sig << 1) == 0 ? XF_C2 | XF_C0 : XF_C0;
    else if (ex == 0) cc = v.sig == 0 ? XF_C3 : XF_C3 | XF_C2;
    else cc = (v.sig >> 63) ? XF_C2 : 0u;
    done_cc(c, 0, cc | ((v.se >> 15) & 1u ? XF_C1 : 0u));
}

void xb_fxch(XbCpu *c, u32 i)
{
    XbF80 a = *reg(c, 0), b = *reg(c, i);
    set(c, 0, b);
    set(c, i, a);
    done(c, 0, 0);
}

void xb_fchs(XbCpu *c) { reg(c, 0)->se ^= 0x8000u; done(c, 0, 0); }
void xb_fabs(XbCpu *c) { reg(c, 0)->se &= 0x7fffu; done(c, 0, 0); }

void xb_fsqrt(XbCpu *c)
{
    XbRes r = xbn_sqrt(c, *reg(c, 0));
    set(c, 0, r.v);
    done(c, r.fl, r.up);
}

void xb_frndint(XbCpu *c)
{
    XbRes r = xbn_rndint(c, *reg(c, 0));
    set(c, 0, r.v);
    done(c, r.fl, r.up);
}

void xb_fprem(XbCpu *c)
{
    u32 q, defined;
    XbF80 a = *reg(c, 0);
    XbRes r = xbn_prem(c, a, *reg(c, 1), &q, &defined);
    set(c, 0, r.v);
    if (defined) done_cc(c, r.fl, ((q & 4u) ? XF_C0 : 0u) | ((q & 2u) ? XF_C3 : 0u) | ((q & 1u) ? XF_C1 : 0u));
    else done(c, r.fl, 0);
}

void xb_fldcw(XbCpu *c, u32 v)
{
    if ((v & 0x3fu) != 0x3fu || ((v >> 8) & 3u) == 1u)
        xb_x87_stop(c, "x87 control word unmasks an exception or holds the reserved precision");
    c->fcw = v & 0xffffu;
}

u32 xb_fnstsw(XbCpu *c) { return (c->fsw | (c->ftop << 11)) & 0xffffu; }
void xb_fnclex(XbCpu *c) { c->fsw &= XF_CC; }

void xb_fninit(XbCpu *c)
{
    c->fcw = 0x37fu;
    c->fsw = 0;
    c->fempty = 0xffu;
    c->ftop = 0;
}

void xb_ffree(XbCpu *c, u32 i) { c->fempty |= 1u << ((c->ftop + i) & 7u); }
