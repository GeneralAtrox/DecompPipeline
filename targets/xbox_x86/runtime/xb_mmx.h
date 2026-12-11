/* MMX and the Pentium III's integer SIMD additions of translated original-Xbox code, exact: docs/XBOX_X86_TARGET.md,
   "MMX and SSE1". An mm register is the low 64 bits of the x87 physical register of the same number (c->st[n].sig),
   as on the processor: every MMX instruction but emms sets TOP to 0 and every tag valid (XB_MMX), a write to mm n
   also sets that register's sign and exponent bits to all ones (XB_MMW), and emms empties every tag. The packed
   operations below work on the 64 bits as lanes of 8, 16 or 32 bits, lowest lane first. Written from the Intel
   instruction reference; our own code. */
#ifndef XB_MMX_H
#define XB_MMX_H
#include "xb_sse.h"

#define XB_MMX(c) ((c)->ftop = 0u, (c)->fempty = 0u)
#define XB_MMW(c, n, v) ((c)->st[n].sig = (v), (c)->st[n].se = 0xffffu)

static inline u64 xb_lmask(u32 w) { return w == 64u ? ~0ull : (1ull << w) - 1u; }
static inline s64 xb_lsx(u64 x, u32 w) { return w == 64u ? (s64)x : (s64)(x << (64u - w)) >> (64u - w); }
static inline s64 xb_clamp(s64 v, s64 lo, s64 hi) { return v < lo ? lo : v > hi ? hi : v; }

enum { XB_PADD, XB_PSUB, XB_PADDS, XB_PSUBS, XB_PADDUS, XB_PSUBUS, XB_PCMPEQ, XB_PCMPGT, XB_PMULL, XB_PMULH,
       XB_PMULHU, XB_PAVG, XB_PMINU, XB_PMAXU, XB_PMINS, XB_PMAXS };

/* One lane-wise operation of lane width w on a and b. */
static inline u64 xb_pop(u32 op, u32 w, u64 a, u64 b)
{
    u64 m = xb_lmask(w), r = 0;
    s64 smin = -(s64)(1ull << (w - 1u)), smax = (s64)(1ull << (w - 1u)) - 1;
    u32 i;
    for (i = 0; i < 64u; i += w) {
        u64 x = (a >> i) & m, y = (b >> i) & m, v;
        s64 sx = xb_lsx(x, w), sy = xb_lsx(y, w);
        switch (op) {
        case XB_PADD: v = x + y; break;
        case XB_PSUB: v = x - y; break;
        case XB_PADDS: v = (u64)xb_clamp(sx + sy, smin, smax); break;
        case XB_PSUBS: v = (u64)xb_clamp(sx - sy, smin, smax); break;
        case XB_PADDUS: v = x + y > m ? m : x + y; break;
        case XB_PSUBUS: v = x > y ? x - y : 0u; break;
        case XB_PCMPEQ: v = x == y ? m : 0u; break;
        case XB_PCMPGT: v = sx > sy ? m : 0u; break;
        case XB_PMULL: v = (u64)(sx * sy); break;
        case XB_PMULH: v = (u64)((sx * sy) >> w); break;
        case XB_PMULHU: v = (x * y) >> w; break;
        case XB_PAVG: v = (x + y + 1u) >> 1; break;
        case XB_PMINU: v = x < y ? x : y; break;
        case XB_PMAXU: v = x > y ? x : y; break;
        case XB_PMINS: v = sx < sy ? x : y; break;
        default: v = sx > sy ? x : y; break;
        }
        r |= (v & m) << i;
    }
    return r;
}

/* Shifts of every lane of width w by a 64-bit count n: kind 0 logical right, 1 arithmetic right, 2 left. A count past
   the lane width clears the lane (right arithmetic: fills it with the sign). */
static inline u64 xb_psh(u32 kind, u32 w, u64 a, u64 n)
{
    u64 m = xb_lmask(w), r = 0;
    u32 i, k = n >= w ? w : (u32)n;
    for (i = 0; i < 64u; i += w) {
        u64 x = (a >> i) & m, v;
        if (kind == 1u) v = (u64)(xb_lsx(x, w) >> (k == w ? w - 1u : k));
        else if (k == w) v = 0u;
        else v = kind == 0u ? x >> k : x << k;
        r |= (v & m) << i;
    }
    return r;
}

/* packsswb (w 16), packssdw (w 32): the signed lanes of a then b, saturated to half width; packuswb: unsigned. */
static inline u64 xb_pack(u32 w, u32 uns, u64 a, u64 b)
{
    u32 h = w / 2u, i, n = 64u / w;
    s64 lo = uns ? 0 : -(s64)(1ull << (h - 1u)), hi = uns ? (s64)xb_lmask(h) : (s64)(1ull << (h - 1u)) - 1;
    u64 r = 0;
    for (i = 0; i < 2u * n; i++) {
        u64 src = i < n ? a : b;
        s64 v = xb_clamp(xb_lsx((src >> (w * (i % n))) & xb_lmask(w), w), lo, hi);
        r |= ((u64)v & xb_lmask(h)) << (h * i);
    }
    return r;
}

/* punpckl (hi 0) and punpckh (hi 1): lanes of width w from the low or high halves of a and b, interleaved. */
static inline u64 xb_punpck(u32 w, u32 hi, u64 a, u64 b)
{
    u32 i, base = hi ? 32u : 0u;
    u64 r = 0, m = xb_lmask(w);
    for (i = 0; i < 32u / w; i++) {
        r |= ((a >> (base + w * i)) & m) << (2u * w * i);
        r |= ((b >> (base + w * i)) & m) << (2u * w * i + w);
    }
    return r;
}

static inline u64 xb_pmaddwd(u64 a, u64 b)
{
    u32 k;
    u64 r = 0;
    for (k = 0; k < 2u; k++) {
        s64 lo = xb_lsx((a >> (32u * k)) & 0xffffu, 16u) * xb_lsx((b >> (32u * k)) & 0xffffu, 16u);
        s64 hi = xb_lsx((a >> (32u * k + 16u)) & 0xffffu, 16u) * xb_lsx((b >> (32u * k + 16u)) & 0xffffu, 16u);
        r |= ((u64)(lo + hi) & 0xffffffffu) << (32u * k);
    }
    return r;
}

static inline u64 xb_psadbw(u64 a, u64 b)
{
    u32 i;
    u64 s = 0;
    for (i = 0; i < 64u; i += 8u) {
        u64 x = (a >> i) & 0xffu, y = (b >> i) & 0xffu;
        s += x > y ? x - y : y - x;
    }
    return s;
}

static inline u64 xb_pshufw(u64 b, u32 imm)
{
    u32 k;
    u64 r = 0;
    for (k = 0; k < 4u; k++) r |= ((b >> (16u * ((imm >> (2u * k)) & 3u))) & 0xffffu) << (16u * k);
    return r;
}

static inline u32 xb_pmovmskb(u64 a)
{
    u32 i, r = 0;
    for (i = 0; i < 8u; i++) r |= (u32)((a >> (8u * i + 7u)) & 1u) << i;
    return r;
}

static inline u64 xb_rd64(u32 p) { return ((u64)rd32(p + 4u) << 32) | rd32(p); }
static inline void xb_wr64(u32 p, u64 v)
{
    wr32(p, (u32)v);
    wr32(p + 4u, (u32)(v >> 32));
}

#endif
