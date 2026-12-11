/* LIBCMT's _output and _woutput(FILE *stream, const char or wchar_t *format, va_list args), the cores of every printf
 * and wprintf, answered by the host (XBP_LIBC_OUTPUT and _WOUTPUT; the translator refuses their state-table jump).
 * Characters go through the guest FILE exactly as _putc_lk and _putwc_lk do: into _ptr while _cnt lasts (two bytes a
 * character for the wide one), then the title's own _flsbuf or _flswbuf (a string stream's answers EOF and the result
 * is -1, as in the console's CRT). The format is the console CRT's: flags, width and precision (with *), h l ll L w I
 * I32 I64 sizes, d i u o x X c C s S Z p n e E f g G a A; in the wide one %s is wide and %S narrow, h and l force
 * either; %p is eight upper-case digits. Floating point is formatted by the host's CRT from the same double.
 *
 * Nearest existing: runtime/xbp_libc.c (the leaf helpers' switch) - the formatter is a parser of its own, kept out of
 * that file's size. */
#include <windows.h>
#include <stdio.h>
#include <string.h>
#include "xbp.h"
#include "base.h"

typedef struct Out {
    XbCpu *c;
    u32 f, ap, step; /* step: the format's character size, 1 or 2 (and the stream's) */
    int n, bad;
} Out;

static void put(Out *o, u32 ch)
{
    s32 cnt = (s32)rd32(o->f + 4u) - (s32)o->step;
    wr32(o->f + 4u, (u32)cnt);
    if (cnt >= 0) {
        u32 p = rd32(o->f);
        if (o->step == 2u) wr16(p, (u16)ch);
        else wr8(p, (u8)ch);
        wr32(o->f, p + o->step);
    } else {
        u32 fl = o->step == 2u ? xbp_libc_flswbuf : xbp_libc_flsbuf, args[2] = {o->step == 2u ? ch & 0xFFFFu : ch & 0xFFu, o->f};
        if (!fl || (s32)xbp_guest_call(o->c, fl, 2, args) == -1) o->bad = 1;
    }
    o->n++;
}

static void puts_n(Out *o, const char *s, int n)
{
    for (int i = 0; i < n; i++) put(o, (u8)s[i]);
}

static u32 arg32(Out *o)
{
    u32 v = rd32(o->ap);
    o->ap += 4u;
    return v;
}

static u64 arg64(Out *o)
{
    u64 v = (u64)rd32(o->ap) | (u64)rd32(o->ap + 4u) << 32;
    o->ap += 8u;
    return v;
}

/* A guest string (narrow, wide or counted) into s, at most max characters (max < 0: all). */
static int text(u32 p, int wide, int counted, int max, u16 *s, int cap)
{
    int n = 0;
    u32 len = 0xFFFFFFFFu;
    if (counted && p) len = rd16(p) / (wide ? 2u : 1u), p = rd32(p + 4u);
    if (!p) {
        for (const char *z = "(null)"; *z && n < cap && (max < 0 || n < max); z++) s[n++] = (u16)*z;
        return n;
    }
    while (n < cap && (max < 0 || n < max) && (u32)n < len) {
        u32 ch = wide ? rd16(p + 2u * (u32)n) : rd8(p + (u32)n);
        if (!ch && !counted) break;
        s[n++] = (u16)ch;
    }
    return n;
}

static void pad(Out *o, int n)
{
    while (n-- > 0) put(o, ' ');
}

#define CH(at) (o.step == 2u ? (int)rd16(at) : (int)rd8(at))
#define NEXT() (p += o.step, CH(p))

int xbp_libc_output(XbCpu *c, u32 stream, u32 fmt, u32 ap, int wide_stream)
{
    Out o = {c, stream, ap, wide_stream ? 2u : 1u, 0, 0};
    static char s[4096];
    static u16 w[4096];
    for (u32 p = fmt;; p += o.step) {
        char spec[32], *q = spec;
        int ch = CH(p), width = -1, prec = -1, left = 0, size = 0, n;
        if (!ch) break;
        if (ch != '%') {
            put(&o, (u32)ch);
            continue;
        }
        *q++ = '%';
        while ((ch = NEXT()) == '-' || ch == '+' || ch == ' ' || ch == '#' || ch == '0')
            if (q < spec + 8) *q++ = (char)ch, left |= ch == '-';
        if (ch == '*') {
            width = (int)arg32(&o), ch = NEXT();
            if (width < 0) width = -width, left = 1, *q++ = '-';
        } else for (width = 0; ch >= '0' && ch <= '9'; ch = NEXT()) width = width * 10 + ch - '0';
        if (ch == '.') {
            ch = NEXT();
            if (ch == '*') prec = (int)arg32(&o), ch = NEXT();
            else for (prec = 0; ch >= '0' && ch <= '9'; ch = NEXT()) prec = prec * 10 + ch - '0';
        }
        for (;; ch = NEXT()) {
            if (ch == 'h') size = -1;
            else if (ch == 'l' && CH(p + o.step) == 'l') size = 64, p += o.step;
            else if (ch == 'l' || ch == 'w') size = size ? size : 32;
            else if (ch == 'L') size = 64;
            else if (ch == 'I' && CH(p + o.step) == '6' && CH(p + 2u * o.step) == '4') size = 64, p += 2u * o.step;
            else if (ch == 'I' && CH(p + o.step) == '3' && CH(p + 2u * o.step) == '2') size = 32, p += 2u * o.step;
            else if (ch == 'I') size = 32;
            else break;
        }
        if (width > 0) q += sprintf_s(q, 8, "%d", width);
        if (prec >= 0) q += sprintf_s(q, 8, ".%d", prec);
        /* a string or character argument is wide: %s and %c follow the stream, %S and %C the other kind; h narrows and
         * l or w widens */
        int wide_arg = size == -1 ? 0 : size == 32 ? 1 : ((ch == 's' || ch == 'c') == (o.step == 2u));
        switch (ch) {
        case 'd': case 'i': case 'u': case 'o': case 'x': case 'X': {
            u64 v = size == 64 ? arg64(&o) : arg32(&o);
            int sgn = ch == 'd' || ch == 'i';
            if (size == -1) v = sgn ? (u64)(s64)(s16)v : (u16)v;
            else if (size != 64) v = sgn ? (u64)(s64)(s32)v : (u32)v;
            q[0] = 'l', q[1] = 'l', q[2] = (char)ch, q[3] = 0;
            n = sgn ? sprintf_s(s, sizeof s, spec, (long long)v) : sprintf_s(s, sizeof s, spec, (unsigned long long)v);
            puts_n(&o, s, n);
            break;
        }
        case 'p':
            n = sprintf_s(s, sizeof s, "%08X", arg32(&o));
            pad(&o, left ? 0 : width - n), puts_n(&o, s, n), pad(&o, left ? width - n : 0);
            break;
        case 'e': case 'E': case 'f': case 'g': case 'G': case 'a': case 'A': {
            u64 bits = arg64(&o);
            double d;
            memcpy(&d, &bits, 8);
            q[0] = (char)ch, q[1] = 0;
            n = sprintf_s(s, sizeof s, spec, d);
            puts_n(&o, s, n > 0 ? n : 0);
            break;
        }
        case 'c': case 'C': {
            u32 one = arg32(&o) & (wide_arg ? 0xFFFFu : 0xFFu);
            pad(&o, left ? 0 : width - 1), put(&o, one), pad(&o, left ? width - 1 : 0);
            break;
        }
        case 's': case 'S': case 'Z':
            n = text(arg32(&o), wide_arg, ch == 'Z', prec, w, (int)(sizeof w / sizeof w[0]));
            pad(&o, left ? 0 : width - n);
            for (int i = 0; i < n; i++) put(&o, o.step == 2u || w[i] < 0x100u ? w[i] : '?');
            pad(&o, left ? width - n : 0);
            break;
        case 'n': {
            u32 at = arg32(&o);
            if (size == -1) wr16(at, (u16)o.n);
            else wr32(at, (u32)o.n);
            break;
        }
        case 0: p -= o.step; break;
        default: put(&o, (u32)ch); break;
        }
    }
    return o.bad ? -1 : o.n;
}
