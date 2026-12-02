/* XB_PROF=US: where a stretch of real-clock time goes. Every US microseconds (1000 at least) each guest thread is stopped for a moment and
 * its instruction pointer kept with the vertical blank; at the end of the run all of them go to <log>.prof, records of
 * {vertical blank, thread index, offset}, the offset from the exe's base. A pointer outside the exe (a wait, the host GPU's driver) is
 * kept as the nearest return address into the exe on the thread's stack, with bit 31 set. Read against xbox_run.map
 * (the linker's map: fn_<guest address> for the game's functions, the kit's own by name) for the logos, the menu, any stretch the
 * "state:" lines bound.
 * Nearest existing: XB_SAMPLE (every guest thread's stack of indirect calls every few seconds: what a stuck screen waits on, not
 * where time goes) and port/runtime/prof_sample.c (the Dreamcast kit's 32-bit game-thread sampler, Eip only, not linked here). */
#include <windows.h>
#include <timeapi.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "xb.h"
#include "console.h"

#define PROF_MAX 6000000u
typedef struct { u32 vblank, off; u32 thread; } ProfRec;
static ProfRec *s_rec;
static volatile LONG s_n;
static uintptr_t s_base, s_size;

static u32 offset_of(const CONTEXT *c)
{
    if (c->Rip - s_base < s_size) return (u32)(c->Rip - s_base);
    __try {
        const uintptr_t *sp = (const uintptr_t *)(uintptr_t)c->Rsp;
        for (int i = 0; i < 1024; i++)
            if (sp[i] - s_base < s_size) return (u32)(sp[i] - s_base) | 0x80000000u;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
    }
    return 0xffffffffu;
}

static DWORD WINAPI profiler(LPVOID p)
{
    DWORD ms = (DWORD)(UINT_PTR)p / 1000u;
    HANDLE th[64] = {0};
    unsigned long ids[64];
    unsigned n = 0, i, m;
    if (!ms) ms = 1;
    timeBeginPeriod(1);
    for (;;) {
        Sleep(ms);   /* not the tick: a profiler's period */
        for (m = xb_thread_ids(ids, 64); n < m; n++)
            th[n] = OpenThread(THREAD_SUSPEND_RESUME | THREAD_GET_CONTEXT | THREAD_QUERY_INFORMATION, FALSE, ids[n]);
        for (i = 0; i < n; i++) {
            CONTEXT c;
            LONG k;
            if (!th[i] || SuspendThread(th[i]) == (DWORD)-1) continue;
            c.ContextFlags = CONTEXT_CONTROL;
            if (GetThreadContext(th[i], &c) && (k = InterlockedIncrement(&s_n) - 1) < (LONG)PROF_MAX) {
                s_rec[k].vblank = port_vblank_count();
                s_rec[k].thread = i;
                s_rec[k].off = offset_of(&c);
            }
            ResumeThread(th[i]);
        }
    }
}

void xb_prof_start(void)
{
    const char *e = getenv("XB_PROF");
    const IMAGE_DOS_HEADER *dos;
    if (!e || atoi(e) <= 0) return;
    s_base = (uintptr_t)GetModuleHandleW(NULL);
    dos = (const IMAGE_DOS_HEADER *)s_base;
    s_size = ((const IMAGE_NT_HEADERS *)(s_base + (uintptr_t)dos->e_lfanew))->OptionalHeader.SizeOfImage;
    s_rec = (ProfRec *)VirtualAlloc(NULL, PROF_MAX * sizeof *s_rec, MEM_RESERVE | MEM_COMMIT, PAGE_READWRITE);
    if (!s_rec) return;
    port_log("prof: every %d us, exe base %llx size %llx, written to %s.prof at the end\n", atoi(e), (unsigned long long)s_base,
             (unsigned long long)s_size, port_log_path());
    CreateThread(NULL, 0, profiler, (LPVOID)(UINT_PTR)atoi(e), 0, NULL);
}

void xb_prof_write(void)
{
    FILE *f = NULL;
    char p[540];
    LONG n = s_n < (LONG)PROF_MAX ? s_n : (LONG)PROF_MAX;
    if (!s_rec) return;
    sprintf_s(p, sizeof p, "%s.prof", port_log_path());
    if (!fopen_s(&f, p, "wb") && f) {
        fwrite(s_rec, sizeof *s_rec, (size_t)n, f);
        fclose(f);
    }
    port_log("prof: %ld samples written to %s\n", n, p);
}

/* XB_PROF_CALLS=FILE[@BLANK], with --perf-sample: every guest call through tc_call while the sampler samples (g_perf_live; from
 * vertical blank BLANK on when given, so the counts cover one stretch of the samples), counted
 * by thread, caller (the innermost open guest frame, xb_call.c's stack) and target, written at exit as lines "caller target
 * count host_thread" under a "# ... over N vertical blanks" header. `nativiser.py report` charges each thread's sampled call-path
 * time to the callers by these counts (docs/NATIVISER.md, "The report"). Each thread counts into its own table, so no lock is
 * taken; a table is heap memory, kept after its thread ends. Off: xb_call.c's one test of g_perf_live per call, then one here.
 * Nearest existing: port/saturn/sat_prof.c, the Saturn kit's --prof-calls (one table for the CPU, not per thread) */
enum { PC_SLOTS = 1 << 15, PC_THREADS = 64 };
typedef struct { u32 from, to, n; } PcEdge;
static int s_pc_on = -1;   /* -1: XB_PROF_CALLS not read yet */
static char s_pc_path[520];
static u32 s_pc_from;
static __declspec(thread) PcEdge *s_pc;
static __declspec(thread) int s_pc_none;
static struct { PcEdge *e; unsigned long tid; } s_pc_tab[PC_THREADS];
static volatile LONG s_pc_n, s_pc_lost, s_pc_vb_set;
static u32 s_pc_vb0;

void xb_prof_call(u32 caller, u32 target)
{
    u32 s;
    if (s_pc_on < 0) {
        const char *e = getenv("XB_PROF_CALLS"), *at = e ? strrchr(e, '@') : NULL;
        if (e && *e) strncpy_s(s_pc_path, sizeof s_pc_path, e, at ? (size_t)(at - e) : _TRUNCATE);
        s_pc_from = at ? (u32)strtoul(at + 1, NULL, 10) : 0u;
        s_pc_on = s_pc_path[0] != 0;
    }
    if (!s_pc_on || s_pc_none || (s_pc_from && port_vblank_count() < s_pc_from)) return;
    if (!s_pc) {
        LONG k = InterlockedIncrement(&s_pc_n) - 1;
        if (k >= PC_THREADS || !(s_pc = (PcEdge *)calloc(PC_SLOTS, sizeof *s_pc))) {
            s_pc_none = 1;
            return;
        }
        s_pc_tab[k].tid = GetCurrentThreadId(), s_pc_tab[k].e = s_pc;
        if (!InterlockedExchange(&s_pc_vb_set, 1)) s_pc_vb0 = port_vblank_count();
    }
    s = (((caller >> 2) * 2654435761u) ^ ((target >> 2) * 40503u)) & (PC_SLOTS - 1u);
    for (u32 probe = 0; s_pc[s].n && (s_pc[s].from != caller || s_pc[s].to != target); probe++, s = (s + 1u) & (PC_SLOTS - 1u))
        if (probe > PC_SLOTS / 2u) {
            InterlockedIncrement(&s_pc_lost);
            return;
        }
    s_pc[s].from = caller, s_pc[s].to = target, s_pc[s].n++;
}

void xb_prof_calls_report(void)
{
    FILE *f = NULL;
    LONG n = s_pc_n < PC_THREADS ? s_pc_n : PC_THREADS;
    u64 total = 0;
    u32 blanks = port_vblank_count() - s_pc_vb0;
    if (s_pc_on <= 0 || !n) return;
    if (fopen_s(&f, s_pc_path, "w") || !f) {
        port_log("prof-calls: cannot write %s\n", s_pc_path);
        return;
    }
    fprintf(f, "# guest calls by caller and target over %u vertical blanks: caller target count host_thread\n", blanks);
    for (LONG k = 0; k < n; k++)
        for (u32 s = 0; s_pc_tab[k].e && s < PC_SLOTS; s++)
            if (s_pc_tab[k].e[s].n) {
                fprintf(f, "%08x %08x %u %lu\n", s_pc_tab[k].e[s].from, s_pc_tab[k].e[s].to, s_pc_tab[k].e[s].n, s_pc_tab[k].tid);
                total += s_pc_tab[k].e[s].n;
            }
    fclose(f);
    port_log("prof-calls: %llu calls on %ld threads over %u blanks (%ld not kept: a table full) to %s\n", total, n, blanks,
             (long)s_pc_lost, s_pc_path);
}
