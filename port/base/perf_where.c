/* Where a sampled thread is, as an offset in the exe (perf.c holds the thread; perf.h says what the offset means).
 * In a system DLL the caller in the exe is found on the stack: on a 64-bit build by the unwind tables every x64 module
 * carries, frame by frame; on a 32-bit build (no tables, no frame pointers) by a scan for the nearest stack word that is
 * a return address after a real call. The scan is also the 64-bit fallback, for code with no table (a driver's generated
 * code). Split from perf.c to keep each file short. */
#include <string.h>
#include <windows.h>
#include "base.h"

uintptr_t g_perf_base, g_perf_code; /* set by perf.c's start_clock */
u32 g_perf_size, g_perf_code_size;

/* Whether a stack word is a return address into the exe's code: in the code section and just after a call whose
 * target makes sense (a direct call into the code, a call through a pointer in the image such as an import, or a call
 * through a register). A saved register that points at the exe's data, or at guest memory linked into the code
 * section, is not a caller: the planted function caught both being named as one (a Dreamcast game, 2026-11-12 and -13). */
static int returns_to_code(uintptr_t v)
{
    const u8 *p = (const u8 *)v;
    int rel;
    if (v - g_perf_code >= g_perf_code_size || v - g_perf_code < 7u) return 0;
    memcpy(&rel, p - 4, sizeof rel);
    if (p[-5] == 0xe8u && v + (uintptr_t)(intptr_t)rel - g_perf_code < g_perf_code_size) return 1;
#ifdef _M_IX86
    if (p[-6] == 0xffu && p[-5] == 0x15u && (uintptr_t)(u32)rel - g_perf_base < g_perf_size) return 1; /* call [pointer] */
#else
    if (p[-6] == 0xffu && p[-5] == 0x15u && v + (uintptr_t)(intptr_t)rel - g_perf_base < g_perf_size) return 1; /* [rip+] */
#endif
    return p[-2] == 0xffu && (p[-1] & 0xf8u) == 0xd0u; /* call register (with a REX prefix before it for r8-r15) */
}

#ifdef _M_IX86
/* Whether a 32-bit thread's context sits at a system call's return (ntdll and win32u: call edx, then ret). */
static int at_system_call(uintptr_t ip)
{
    __try {
        const u8 *p = (const u8 *)ip;
        return p[-2] == 0xffu && p[-1] == 0xd2u && (p[0] == 0xc2u || p[0] == 0xc3u);
    } __except (EXCEPTION_EXECUTE_HANDLER) {
    }
    return 0;
}
#else
/* A 64-bit thread in a system DLL: unwound by the tables to the first frame in the exe, which must be a return address
 * after a real call. Not a guess from stack words, so a stale word left by an earlier call is never named. A frame with
 * no table is taken as a leaf (its return address on top of the stack); a wrong guess there ends in a word that is not a
 * return address into the exe, and the scan decides. */
static u32 unwind_to_exe(CONTEXT c)
{
    __try {
        for (int i = 0; i < 32; i++) {
            DWORD64 base = 0, ip = c.Rip, frame = 0;
            void *data = NULL;
            PRUNTIME_FUNCTION f;
            if (ip - g_perf_base < g_perf_size) return returns_to_code((uintptr_t)ip) ? (u32)(ip - g_perf_base) | 0x80000000u : 0xffffffffu;
            f = RtlLookupFunctionEntry(ip, &base, NULL);
            if (f) {
                RtlVirtualUnwind(UNW_FLAG_NHANDLER, base, ip, f, &c, &data, &frame, NULL);
            } else {
                c.Rip = *(const DWORD64 *)c.Rsp;
                c.Rsp += 8;
            }
            if (!c.Rip) break;
        }
    } __except (EXCEPTION_EXECUTE_HANDLER) {
    }
    return 0xffffffffu;
}
#endif

/* The callers in the exe above where a thread is: up to max return addresses into the exe after the first frame in it,
 * innermost first, unwound by the tables (each one a return address after a real call, less one so it falls inside the
 * call). What called a library function such as memcpy, or which graphics code a driver call came from: the report splits
 * that time by them (nativiser report). 64-bit only: a 32-bit build has no tables and keeps none. */
u32 perf_callers(const CONTEXT *c0, u32 *out, u32 max)
{
#ifdef _M_IX86
    (void)c0, (void)out, (void)max;
    return 0;
#else
    CONTEXT c = *c0;
    u32 n = 0;
    int seen = 0;
    __try {
        for (int i = 0; i < 48 && n < max; i++) {
            DWORD64 base = 0, ip = c.Rip, frame = 0;
            void *data = NULL;
            PRUNTIME_FUNCTION f;
            if (ip - g_perf_base < g_perf_size) {
                if (seen) {
                    if (!returns_to_code((uintptr_t)ip)) break;
                    out[n++] = (u32)(ip - 1u - g_perf_base);
                }
                seen = 1;
            }
            f = RtlLookupFunctionEntry(ip, &base, NULL);
            if (f) {
                RtlVirtualUnwind(UNW_FLAG_NHANDLER, base, ip, f, &c, &data, &frame, NULL);
            } else {
                c.Rip = *(const DWORD64 *)c.Rsp;
                c.Rsp += 8;
            }
            if (!c.Rip) break;
        }
    } __except (EXCEPTION_EXECUTE_HANDLER) {
    }
    return n;
#endif
}

/* busy: the thread used the processor for most of the time since its last sample. A 32-bit thread that is busy inside
 * the kernel has no context to trust: Windows keeps the one of its last blocking call, so its stack would name that
 * call's caller (a Dreamcast game, 2026-11-13: a spin on the clock read was given to the game's wait stub). Such a sample says so
 * (0xfffffffe) and the report places it by section and game call stack instead. A blocked thread's context is good, and
 * a 64-bit thread's context is its own at the system call, busy or not (it is unwound). */
u32 perf_where(const CONTEXT *c, int busy)
{
#ifdef _M_IX86
    uintptr_t ip = c->Eip, sp = c->Esp;
    if (busy && ip - g_perf_base >= g_perf_size && at_system_call(ip)) return 0xfffffffeu;
#else
    uintptr_t ip = c->Rip, sp = c->Rsp;
    u32 at;
    (void)busy;
    if (ip - g_perf_base >= g_perf_size && (at = unwind_to_exe(*c)) != 0xffffffffu) return at;
#endif
    if (ip - g_perf_base < g_perf_size) return (u32)(ip - g_perf_base);
    __try {
        const uintptr_t *s = (const uintptr_t *)sp;
        for (int i = 0; i < 512; i++)
            if (returns_to_code(s[i])) return (u32)(s[i] - g_perf_base) | 0x80000000u;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
    }
    return 0xffffffffu; /* nothing of the exe on its stack */
}
