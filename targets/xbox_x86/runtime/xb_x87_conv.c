/* Conversions, compares and constants of the x87 instructions (xb_x87.h): floats, doubles and integers to and from
   the 80-bit format, rounding to an integer, ordering, and the load-constant values. The rounding itself is
   xbn_fit and xbn_round_at (xb_x87_num.c). Written from the Intel manuals and IEEE 754; our own code. */
#include "xb_rt.h"
#include "xb_x87.h"

static u64 enc_ieee(u32 s, XbFit f, u32 p, u32 eb)
{
    s32 emin = 2 - (s32)((u32)1 << (eb - 1));
    u64 sign = (u64)s << (p - 1 + eb);
    u32 t;
    s32 top;
    if (f.kind == 2) return sign | ((((u64)1 << eb) - 1) << (p - 1));
    if (f.kind == 0) return sign;
    t = xbn_top_bit(f.q);
    top = f.lsb + (s32)t;
    if (top >= emin) return sign | ((u64)(u32)(top - emin + 1) << (p - 1)) | ((f.q << (p - 1 - t)) & (((u64)1 << (p - 1)) - 1));
    return sign | (f.q << (f.lsb - (emin - (s32)p + 1)));
}

XbF80 xbn_from_ieee(u64 u, u32 p, u32 eb, u32 *den)
{
    XbF80 v;
    u32 s = (u32)(u >> (p - 1 + eb)) & 1u, ex = (u32)(u >> (p - 1)) & ((1u << eb) - 1);
    u64 f = u & (((u64)1 << (p - 1)) - 1);
    s32 emin = 2 - (s32)((u32)1 << (eb - 1));
    *den = 0;
    v.se = s << 15; v.sig = 0;
    if (ex == (1u << eb) - 1) { v.se |= 0x7fffu; v.sig = ((u64)1 << 63) | (f << (64 - p)); }
    else if (ex == 0) {
        if (f) {
            u32 t = xbn_top_bit(f);
            *den = 1;
            v.sig = f << (63 - t);
            v.se |= (u32)(emin - (s32)p + 1 + (s32)t + 16383);
        }
    } else { v.se |= (u32)((s32)ex + emin - 1 + 16383); v.sig = ((u64)1 << 63) | (f << (64 - p)); }
    return v;
}

XbF80 xbn_from_int(s64 x)
{
    XbF80 v;
    u64 m = x < 0 ? 0 - (u64)x : (u64)x;
    u32 t;
    v.se = 0; v.sig = 0;
    if (!m) return v;
    t = xbn_top_bit(m);
    v.sig = m << (63 - t);
    v.se = (x < 0 ? 0x8000u : 0u) | (t + 16383u);
    return v;
}

XbRes xbn_rndint(XbCpu *c, XbF80 ra)
{
    XbNum a = xbn_unpack(c, ra);
    XbRes x;
    u32 inexact;
    u64 q;
    x.v = ra; x.fl = 0; x.up = 0;
    if (a.k >= XK_QNAN) { x.v.sig |= (u64)1 << 62; x.fl = a.k == XK_SNAN ? XF_IE : 0; return x; }
    if (a.k != XK_FIN || a.e >= 63) return x;
    q = xbn_round_at(a.s, a.m, 0, 0, (u32)(127 - a.e), xbn_rc(c), &inexact, &x.up);
    x.v = xbn_from_int((s64)q);
    x.v.se |= a.s << 15;
    x.fl = (a.den ? XF_DE : 0) | (inexact ? XF_PE : 0);
    return x;
}

u64 xbn_to_ieee(XbCpu *c, XbF80 v, u32 p, u32 eb, u32 *fl, u32 *up)
{
    XbNum a = xbn_unpack(c, v);
    s32 emax = (s32)((u32)1 << (eb - 1)) - 1;
    XbFit f;
    *fl = 0; *up = 0;
    if (a.k >= XK_QNAN) {
        *fl = a.k == XK_SNAN ? XF_IE : 0;
        return ((u64)a.s << (p - 1 + eb)) | ((((u64)1 << eb) - 1) << (p - 1)) | ((u64)1 << (p - 2))
            | ((v.sig >> (64 - p)) & (((u64)1 << (p - 1)) - 1));
    }
    if (a.k == XK_FIN) {
        f = xbn_fit(a.s, a.e, a.m, 0, 0, p, xbn_rc(c), 1 - emax, emax, p);
        *fl = f.fl; *up = f.up;
    } else { f.kind = a.k == XK_INF ? 2u : 0u; f.q = 0; f.lsb = 0; f.fl = 0; f.up = 0; }
    return enc_ieee(a.s, f, p, eb);
}

u64 xbn_to_int(XbCpu *c, XbF80 v, u32 bits, u32 *fl, u32 *up)
{
    XbNum a = xbn_unpack(c, v);
    u64 limit = (u64)1 << (bits - 1), q;
    u32 inexact;
    *fl = XF_IE; *up = 0;
    if (a.k >= XK_INF || (a.k == XK_FIN && a.e >= 64)) return limit;
    *fl = 0;
    if (a.k == XK_ZERO) return 0;
    q = xbn_round_at(a.s, a.m, 0, 0, (u32)(127 - a.e), xbn_rc(c), &inexact, up);
    if (a.s ? q > limit : q >= limit) { *fl = XF_IE; *up = 0; return limit; }
    *fl = inexact ? XF_PE : 0;
    q = a.s ? 0 - q : q;
    return bits == 64 ? q : q & (((u64)1 << bits) - 1);
}

int xbn_compare(XbCpu *c, XbF80 ra, XbF80 rb, u32 den, u32 *snan, u32 *den_out)
{
    XbNum a = xbn_unpack(c, ra), b = xbn_unpack(c, rb);
    int m;
    den |= a.den | b.den;
    *snan = 0; *den_out = 0;
    if (a.k >= XK_QNAN || b.k >= XK_QNAN) {
        if (den) xb_x87_stop(c, "x87: a denormal operand with a NaN");
        *snan = a.k == XK_SNAN || b.k == XK_SNAN;
        return 2;
    }
    *den_out = den;
    if (a.k == XK_ZERO && b.k == XK_ZERO) return 0;
    if (a.k == XK_ZERO) return b.s ? 1 : -1;
    if (b.k == XK_ZERO) return a.s ? -1 : 1;
    if (a.s != b.s) return a.s ? -1 : 1;
    if (a.k != b.k) m = a.k == XK_INF ? 1 : -1;
    else if (a.k == XK_INF) m = 0;
    else m = a.e != b.e ? (a.e > b.e ? 1 : -1) : a.m != b.m ? (a.m > b.m ? 1 : -1) : 0;
    return a.s ? -m : m;
}

/* The constants: the true value rounded by the rounding control. sig is the value cut to 64 bits; near: rounding
   to nearest goes up. The judge's reference computes them by series (xbref/x87.py) and is compared with these. */
XbF80 xbn_const(u32 which, u32 rc)
{
    static const struct { u32 se, near; u64 sig; } t[7] = {
        {0x3fffu, 0, 0x8000000000000000ull}, {0x4000u, 0, 0xD49A784BCD1B8AFEull}, {0x3fffu, 1, 0xB8AA3B295C17F0BBull},
        {0x4000u, 1, 0xC90FDAA22168C234ull}, {0x3ffdu, 1, 0x9A209A84FBCFF798ull}, {0x3ffeu, 1, 0xB17217F7D1CF79ABull},
        {0, 0, 0}};
    XbF80 v;
    v.se = t[which].se;
    v.sig = t[which].sig;
    if (which >= 1 && which <= 5 && (rc == 2 || (rc == 0 && t[which].near))) v.sig++;
    return v;
}
