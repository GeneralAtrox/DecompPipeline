/* Host answers for the C runtime and XAPI leaf functions the translator refuses (XBP_ROLE_LIBC; the table's purge
 * field holds the operation). libmatch names them in every title (LIBCMT and XAPILIB are linked by all), so this is
 * console-wide: memmove's jump tables, the 64-bit divide helpers' rcr and shrd, rdtsc. Each answer matches the
 * library's contract (registers out, the bytes it pops) and its translated body takes over when the translator learns
 * the instruction (only refused bodies get the role).
 *
 * Nearest existing: runtime/xbp_hle.c (the hardware libraries' cut, answered as a device) - these are plain code with a
 * fixed result, so they keep their own switch and stay out of XBP_RUN's families. */
#include <windows.h>
#include <string.h>
#include "xbp.h"
#include "base.h"

#define A(i) rd32(c->esp + 4u + 4u * (i))

static void copy(u32 dst, u32 src, u32 n)
{
    u8 *d = xbp_ram(dst, n), *s = xbp_ram(src, n);
    if (!n) return;
    if (d && s) {
        memmove(d, s, n);
        return;
    }
    if (dst <= src || dst >= src + n)
        for (u32 i = 0; i < n; i++) wr8(dst + i, (u8)rd8(src + i));
    else
        for (u32 i = n; i-- > 0;) wr8(dst + i, (u8)rd8(src + i));
}

static u32 find(u32 hay, u32 needle)
{
    u32 nl = 0;
    while (rd8(needle + nl)) nl++;
    for (u32 h = hay;; h++) {
        u32 k = 0;
        while (k < nl && rd8(h + k) == rd8(needle + k)) k++;
        if (k == nl) return h;
        if (!rd8(h)) return 0;
    }
}

static u64 q(XbCpu *c, u32 i) { return (u64)A(i) | (u64)A(i + 1u) << 32; }
static void out64(XbCpu *c, u64 v) { c->eax = (u32)v, c->edx = (u32)(v >> 32); }

static u64 shift(XbCpu *c, int arith)
{
    u64 v = (u64)c->eax | (u64)c->edx << 32;
    u32 n = c->ecx & 0xFFu;
    if (n >= 64u) return arith && (s64)v < 0 ? ~0ull : 0;
    return arith ? (u64)((s64)v >> n) : v >> n;
}

static void divide(XbCpu *c, u32 op, u32 at)
{
    u64 a = q(c, 0), b = q(c, 2);
    if (!b) xb_divide_fault(c, at);
    switch (op) {
    case XBP_LIBC_ALLDIV: out64(c, (u64)((s64)a / (s64)b)); break;
    case XBP_LIBC_ALLREM: out64(c, (u64)((s64)a % (s64)b)); break;
    case XBP_LIBC_AULLDIV: out64(c, a / b); break;
    case XBP_LIBC_AULLREM: out64(c, a % b); break;
    default: out64(c, a / b), c->ecx = (u32)(a % b), c->ebx = (u32)((a % b) >> 32); break; /* __aulldvrm */
    }
}

static u32 s_count[XBP_LIBC_COUNT];

void xbp_libc(const XbpFn *f, XbCpu *c)
{
    u32 op = f->purge < XBP_LIBC_COUNT ? f->purge : 0, pop = 0;
    char s[512];
    if (!s_count[op]++) port_log("libc: first %s (host)\n", f->name ? f->name : "?");
    switch (op) {
    case XBP_LIBC_MEMMOVE: copy(A(0), A(1), A(2)), c->eax = A(0); break;
    case XBP_LIBC_STRCPY: {
        u32 d = A(0), sp = A(1), i = 0;
        for (u8 b; (b = (u8)rd8(sp + i)) != 0; i++) wr8(d + i, b);
        wr8(d + i, 0), c->eax = d;
        break;
    }
    case XBP_LIBC_STRSTR: c->eax = find(A(0), A(1)); break;
    case XBP_LIBC_ALLDIV: case XBP_LIBC_ALLREM: case XBP_LIBC_AULLDIV: case XBP_LIBC_AULLREM: case XBP_LIBC_AULLDVRM:
        divide(c, op, f->addr), pop = 16u;
        break;
    case XBP_LIBC_AULLSHR: out64(c, shift(c, 0)); break;
    case XBP_LIBC_ALLSHR: out64(c, shift(c, 1)); break;
    case XBP_LIBC_QPC: {                                      /* QueryPerformanceCounter(LARGE_INTEGER *): rdtsc, 733 MHz */
        u64 t = xbp_now_ms() * 733333ull;
        wr32(A(0), (u32)t), wr32(A(0) + 4u, (u32)(t >> 32)), c->eax = 1u, pop = 4u;
        break;
    }
    case XBP_LIBC_OUTPUT: c->eax = (u32)xbp_libc_output(c, A(0), A(1), A(2), 0); break;
    case XBP_LIBC_WOUTPUT: c->eax = (u32)xbp_libc_output(c, A(0), A(1), A(2), 1); break;
    case XBP_LIBC_LONGJMP: xbp_longjmp(c);
    case XBP_LIBC_DEBUGSTR: xbp_gstr(A(0), s, sizeof s), port_log("debug: %s", s), pop = 4u; break;
    default: xbp_stop("libc", "a C runtime role the kit has no answer for", f->addr);
    }
    c->esp += 4u + pop;
}

void xbp_libc_report(void)
{
    u32 n = 0;
    for (u32 i = 1; i < XBP_LIBC_COUNT; i++) n += s_count[i];
    port_log("libc host calls: %u\n", n);
}
