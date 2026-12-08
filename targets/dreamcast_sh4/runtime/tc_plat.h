/* The judge runtime's platform shim: what the runner and tc_rt.c need that only MSVC on Windows had. Included by runner.c and tc_reset.h.
 *
 * Windows (MSVC): TC_NOINLINE is __declspec(noinline) and nothing else is defined: the runtime compiles to what it did before this file.
 * Linux (clang, core/ccdriver.py): the Annex K calls the runtime uses (fopen_s, getenv_s, sscanf_s and fscanf_s with %x/%d only) as
 * plain C, and tcrt_plat_call, which stands for runner.c's __try/__except: fn(ctx) under signal handlers that end it with the code SEH
 * would have given (tc_plat_posix.h, compiled into tc_rt.c through tc_reset.h, holds the bodies and the write watch). */
#ifndef TC_PLAT_H
#define TC_PLAT_H

#ifdef _WIN32
#define TC_NOINLINE __declspec(noinline)
#else
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define TC_NOINLINE __attribute__((noinline))
#define fscanf_s fscanf /* tcrt_init's code ranges: %x only */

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

/* MSVC's: 0 and *n = 0 (buf "") when the variable is unset; 0 and *n = its length + 1 when it fits; 34 (ERANGE) and *n = the size needed
 * when it does not. */
static inline int getenv_s(size_t *n, char *buf, size_t size, const char *name)
{
    const char *v = getenv(name);
    *n = 0;
    if (size) buf[0] = 0;
    if (!v) return 0;
    *n = strlen(v) + 1;
    if (*n > size) return 34;
    memcpy(buf, v, *n);
    return 0;
}

/* fn(ctx) under the fault handlers: 0 when it returned, else the Windows exception code of the fault (0xC0000005 access violation,
 * 0xC00000FD stack overflow, 0xC0000094 integer divide by zero, 0xC0000095 integer overflow, 0xC000001D illegal instruction), so the
 * runner's "CRASH %08x" line is the same text on both. tcrt_plat_left: the call was left by a longjmp (tc_halt), not by its return. */
int tcrt_plat_call(void (*fn)(void *), void *ctx);
void tcrt_plat_left(void);

/* xemu (the junk-RAM pass's runner, targets/dreamcast_sh4/xemu) also needs: RaiseException (xe_fail's end of the vector: the call ends
 * as a fault with that code, CRASH e0580001 as on Windows), the runner's arguments as __argc/__argv (runner.c sets them),
 * GetEnvironmentVariableA (its return: the length when it fits, else the size needed, 0 when unset) and strtok_s. */
typedef unsigned long DWORD;
__attribute__((noreturn)) void tcrt_plat_raise(unsigned code);
#define RaiseException(code, flags, n, args) tcrt_plat_raise(code)
extern int tcrt_argc;
extern char **tcrt_argv;
#define __argc tcrt_argc
#define __argv tcrt_argv
#define strtok_s strtok_r

static inline DWORD GetEnvironmentVariableA(const char *name, char *buf, DWORD size)
{
    const char *v = getenv(name);
    size_t n = v ? strlen(v) : 0;
    if (!v) return 0;
    if (n + 1 > size) return (DWORD)(n + 1);
    memcpy(buf, v, n + 1);
    return (DWORD)n;
}
#endif

#endif
