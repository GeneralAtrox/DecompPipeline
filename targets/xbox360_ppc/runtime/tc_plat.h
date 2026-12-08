/* The Xbox 360 judge runtime's platform shim: what runner.c and tc_rt.c need that only MSVC on Windows had (the Dreamcast runtime's
 * tc_plat.h is the model). Included by tc_rt_internal.h, so the runner's files only; translated C never sees it.
 *
 * Windows (MSVC, or clang with DP_JUDGE_CC=clang): TC_NOINLINE is __declspec(noinline) and nothing else is defined: the runtime compiles
 * to what it did before this file. Linux (clang, core/ccdriver.py): the Annex K calls the runtime uses (fopen_s; sscanf_s and fscanf_s
 * with %x/%d/%s), _strtoui64, and tcrt_plat_call, which stands for runner.c's __try/__except: fn(ctx) under signal handlers that end it
 * with the code SEH would have given (tc_plat_posix.h, included by runner.c alone, holds the body). */
#ifndef TC_PLAT_H
#define TC_PLAT_H

#ifdef _WIN32
#define TC_NOINLINE __declspec(noinline)
#else
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>

#define TC_NOINLINE __attribute__((noinline))
#define fscanf_s fscanf /* tcrt_init's code ranges: %x only */
#define _strtoui64 strtoull

/* MSVC's sscanf_s passes a %s buffer's size after it; vsscanf ignores that trailing argument (a function, not a macro to sscanf: clang
 * would refuse the extra argument at -Werror) */
static inline int sscanf_s(const char *s, const char *fmt, ...)
{
    va_list ap;
    va_start(ap, fmt);
    int n = vsscanf(s, fmt, ap);
    va_end(ap);
    return n;
}

static inline int fopen_s(FILE **f, const char *path, const char *mode)
{
    *f = fopen(path, mode);
    return *f ? 0 : 1;
}

/* fn(ctx) under the fault handlers: 0 when it returned, else the Windows exception code of the fault (0xC0000005 access violation,
 * 0xC00000FD stack overflow, 0xC0000094 integer divide by zero, 0xC0000095 integer overflow, 0xC000001D illegal instruction), so the
 * runner's "CRASH %08x" line is the same text on both. */
int tcrt_plat_call(void (*fn)(void *), void *ctx);
#endif

#endif
