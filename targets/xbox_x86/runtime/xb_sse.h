/* SSE1 single-precision arithmetic of translated original-Xbox code, on bit patterns, exact: docs/XBOX_X86_TARGET.md.
   The host's float arithmetic under /fp:strict is IEEE single, round to nearest; what IEEE leaves open the
   processor decides and is written out here: a NaN operand comes back quieted, the first operand's before the
   second's; an invalid operation gives the default NaN with the sign set; min and max return the second operand
   when either is a NaN or both are zero; a conversion that does not fit gives 0x80000000. MXCSR's rounding and
   masks are the reset ones: a function that writes MXCSR is not translated. Our own code. */
#ifndef XB_SSE_H
#define XB_SSE_H
#include <math.h>
#include <string.h>

#define XB_QNAN 0xffc00000u

static inline float xb_f(u32 v) { float f; memcpy(&f, &v, 4); return f; }
static inline u32 xb_u(float f) { u32 v; memcpy(&v, &f, 4); return v; }
static inline u32 xb_isnan(u32 v) { return (u32)((v & 0x7fffffffu) > 0x7f800000u); }

#define XB_BIN(name, expr) \
    static inline u32 name(u32 a, u32 b) \
    { \
        u32 r; \
        if (xb_isnan(a)) return a | 0x00400000u; \
        if (xb_isnan(b)) return b | 0x00400000u; \
        r = xb_u(expr); \
        return xb_isnan(r) ? XB_QNAN : r; \
    }
XB_BIN(xb_addss, xb_f(a) + xb_f(b))
XB_BIN(xb_subss, xb_f(a) - xb_f(b))
XB_BIN(xb_mulss, xb_f(a) * xb_f(b))
XB_BIN(xb_divss, xb_f(a) / xb_f(b))

static inline u32 xb_sqrtss(u32 a)
{
    if (xb_isnan(a)) return a | 0x00400000u;
    if (a > 0x80000000u) return XB_QNAN; /* negative and not -0 */
    return xb_u(sqrtf(xb_f(a)));
}

static inline u32 xb_minss(u32 a, u32 b)
{
    if (xb_isnan(a) || xb_isnan(b)) return b;
    return xb_f(a) < xb_f(b) ? a : b;
}

static inline u32 xb_maxss(u32 a, u32 b)
{
    if (xb_isnan(a) || xb_isnan(b)) return b;
    return xb_f(a) > xb_f(b) ? a : b;
}

/* cmpss and cmpps: predicate 0 eq, 1 lt, 2 le, 3 unordered, and 4..7 their negations; all ones when it holds. */
static inline u32 xb_cmpss(u32 a, u32 b, u32 pred)
{
    u32 un = xb_isnan(a) | xb_isnan(b), r;
    float x = xb_f(a), y = xb_f(b);
    switch (pred & 3u) {
    case 0: r = (u32)(!un && x == y); break;
    case 1: r = (u32)(!un && x < y); break;
    case 2: r = (u32)(!un && x <= y); break;
    default: r = un; break;
    }
    if (pred & 4u) r ^= 1u;
    return r ? 0xffffffffu : 0u;
}

static inline u32 xb_cvtsi2ss(u32 v) { return xb_u((float)(s32)v); }

static inline u32 xb_cvttss2si(u32 a)
{
    float x = xb_f(a);
    if (xb_isnan(a) || x >= 2147483648.0f || x < -2147483648.0f) return 0x80000000u;
    return (u32)(s32)x;
}

/* Round to nearest, ties to even: MXCSR's reset rounding. */
static inline u32 xb_cvtss2si(u32 a)
{
    double d = (double)xb_f(a), t, frac;
    if (xb_isnan(a)) return 0x80000000u;
    t = floor(d);
    frac = d - t;
    if (frac > 0.5 || (frac == 0.5 && fmod(t, 2.0) != 0.0)) t += 1.0;
    if (!(t >= -2147483648.0 && t <= 2147483647.0)) return 0x80000000u;
    return (u32)(s32)t;
}

#endif
