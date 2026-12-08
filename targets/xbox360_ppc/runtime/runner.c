/* Test runner: executes the decompiled function on every vector and prints its observable effects in the
 * oracle's expected.txt format (x360_compare.py documents both formats).
 *
 * usage: runner <image.bin> <code_ranges> <vectors.txt> <dev|hidden|all> <out.txt> [exit]
 *   exit: the C is the translator's exit-state form; print its exit record (tc_exit.c) after each vector
 *
 * vectors.txt per vector: V id set / R r3..r10 (64-bit) / F f1..f13 (double bits) / C r3 per mocked call /
 * D f1 per mocked call (double bits) / M addr bytes (memory patches) / A r12 CR: the entry seeds of a function that reads
 * r12 or CR fields before setting them (absent: 0) / N r14..r31, G f14..f31 (bits), K CR: the entry values the oracle
 * seeds for the exit state (absent: 0), whose K replaces A's CR2..CR4 in that run (TcOracle.setEntry) / E.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifdef _WIN32
#include <windows.h>
#endif
#include "tc_rt_internal.h" /* and tc_plat.h: Linux stand-ins for the Windows calls below */
#ifndef _WIN32
#include "tc_plat_posix.h"
#endif

/* Generated per function (x360_check.gen_thunk): unpacks the argument registers and calls fn_<addr>. */
void tc_thunk(const u64 *r, const f64 *f, u64 *out_r3, f64 *out_f1);

#define TCX_CR_EXIT 0x00fff000ull /* CR2..CR4: the exit-state run's seeds (TcExit.CR_SEEDED) */

static int hexval(int c)
{
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

/* Fills the stack the function will run on with one pattern before each vector. A local the C never sets (an
 * argument slot of a TcArgs it fills only in part) then reads the same bits on every run and machine, not a host
 * address left by the last vector, and never equals an expected value by luck of what was there before. */
#define TC_PAINT 0xa5a5a5a5a5a5a5a5ull
static TC_NOINLINE void paint_stack(void)
{
    volatile u64 pad[1 << 13];
    for (int i = 0; i < (1 << 13); i++) pad[i] = TC_PAINT;
}

#ifdef _WIN32
static int run_one(const u64 *r, const f64 *f, u64 *r3, f64 *f1)
{
    __try {
        tc_thunk(r, f, r3, f1);
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return (int)GetExceptionCode();
    }
    return 0;
}
#else
struct thunk_args {
    const u64 *r;
    const f64 *f;
    u64 *r3;
    f64 *f1;
};

static void call_thunk(void *p)
{
    struct thunk_args *a = (struct thunk_args *)p;
    tc_thunk(a->r, a->f, a->r3, a->f1);
}

/* As above, the fault caught by signal handlers (tc_plat.h tcrt_plat_call) with the same exception codes. */
static int run_one(const u64 *r, const f64 *f, u64 *r3, f64 *f1)
{
    struct thunk_args a = {r, f, r3, f1};
    return tcrt_plat_call(call_thunk, &a);
}
#endif

static FILE *open_file(const char *path, const char *mode)
{
    FILE *f = NULL;
    return fopen_s(&f, path, mode) == 0 ? f : NULL;
}

static void dwords(const char *p, u64 *out, int n)
{
    char *e = (char *)p;
    for (int i = 0; i < n; i++) out[i] = (u64)_strtoui64(e, &e, 16);
}

int main(int argc, char **argv)
{
    if (argc != 6 && !(argc == 7 && strcmp(argv[6], "exit") == 0)) {
        fprintf(stderr, "usage: runner image code_ranges vectors set out [exit]\n");
        return 2;
    }
    tcx_on = argc == 7;
    if (!tcrt_init(argv[1], argv[2])) {
        fprintf(stderr, "runner: runtime init failed\n");
        return 2;
    }
    FILE *in = open_file(argv[3], "r");
    FILE *out = open_file(argv[5], "w");
    if (!in || !out) {
        fprintf(stderr, "runner: cannot open vectors or output\n");
        return 2;
    }
    const char *want = argv[4];
    static char line[1 << 16];
    static u8 buf[1 << 15];
    static u64 r[8], fbits[TCRT_CALL_FLOATS], rets[16], frets[16], nv[18], fnv[18];
    static f64 f[TCRT_CALL_FLOATS];
    u64 cr = 0, acr = 0, r12 = 0;
    int id = -1, active = 0;
    while (fgets(line, sizeof line, in)) {
        if (line[0] == 'J' || line[0] == 'U') { /* the stricter judge's flags and facts (tc_strict.h) */
            tcrt_strict_line(line);
        } else if (line[0] == 'V') {
            char set[16] = {0};
            sscanf_s(line + 2, "%d %15s", &id, set, (unsigned)sizeof set);
            active = strcmp(want, "all") == 0 || strcmp(want, set) == 0;
            if (active) {
                tcrt_reset();
                memset(r, 0, sizeof r);
                memset(fbits, 0, sizeof fbits);
                memset(rets, 0, sizeof rets);
                memset(frets, 0, sizeof frets);
                memset(nv, 0, sizeof nv);
                memset(fnv, 0, sizeof fnv);
                cr = acr = r12 = 0;
                tcx_seed_clear();
                fprintf(out, "V %d %s\n", id, set);
            }
        } else if (!active) {
            continue;
        } else if (line[0] == 'N' || line[0] == 'W') { /* after V's reset: the junk's key, a snapshot (tc_strict.h) */
            tcrt_strict_line(line);
        } else if (line[0] == 'R') {
            dwords(line + 1, r, 8);
        } else if (line[0] == 'F') {
            dwords(line + 1, fbits, TCRT_CALL_FLOATS);
        } else if (line[0] == 'C') {
            dwords(line + 1, rets, 16);
        } else if (line[0] == 'D') {
            dwords(line + 1, frets, 16);
        } else if (line[0] == 'Q') { /* the exit state's r14..r31 entry values (TcExit; N is tc_strict.h's) */
            dwords(line + 1, nv, 18);
        } else if (line[0] == 'G') {
            dwords(line + 1, fnv, 18);
        } else if (line[0] == 'A') {
            u64 a[2] = {0, 0};
            dwords(line + 1, a, 2);
            r12 = a[0];
            acr = a[1];
        } else if (line[0] == 'S') { /* S n w0 w1 w2 w3: vN's entry value (TcVSeed) */
            char *p = line + 1;
            u32 n = (u32)strtoul(p, &p, 10), w[4];
            for (int i = 0; i < 4; i++) w[i] = (u32)strtoul(p, &p, 16);
            tcx_seed_v(n, w);
        } else if (line[0] == 'O') { /* O so: XER[SO] at entry (TcVSeed) */
            tcx_seed_so((u32)strtoul(line + 1, NULL, 16));
        } else if (line[0] == 'K') {
            dwords(line + 1, &cr, 1);
        } else if (line[0] == 'M') {
            char *p = line + 2;
            u32 addr = (u32)strtoul(p, &p, 16);
            while (*p == ' ') p++;
            u32 n = 0;
            while (hexval(p[0]) >= 0 && hexval(p[1]) >= 0 && n < sizeof buf) {
                buf[n++] = (u8)(hexval(p[0]) * 16 + hexval(p[1]));
                p += 2;
            }
            tcrt_poke(addr, buf, n);
        } else if (line[0] == 'E') {
            memcpy(f, fbits, sizeof f);
            tcrt_set_call_returns(rets, frets);
            tcx_begin(r, fbits, nv, fnv, (u32)(tcx_on ? (acr & ~TCX_CR_EXIT) | (cr & TCX_CR_EXIT) : acr), r12);
            u64 r3 = 0;
            f64 f1 = 0.0;
            paint_stack();
            int code = run_one(r, f, &r3, &f1);
            if (code) fprintf(out, "CRASH %08x\n", (u32)code);
            u64 b;
            memcpy(&b, &f1, 8);
            tcrt_report(out, r3, b);
            tcx_vreport(out);
            if (tcx_on) tcx_report(out);
            fprintf(out, "E\n");
            fflush(out);
            active = 0;
        }
    }
    fclose(in);
    fclose(out);
    return 0;
}
