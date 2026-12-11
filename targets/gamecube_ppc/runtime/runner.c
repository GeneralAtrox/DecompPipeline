/* Test runner: executes the decompiled function on every vector and prints its observable effects in the
 * oracle's expected.txt format (TcVectors.writeVector).
 *
 * usage: runner <main.dol> <code_ranges> <vectors.txt> <dev|hidden|all> <out.txt>
 *
 * vectors.txt per vector: V id set / R r3..r10 / F f1..f8 (double bits) / C r3 per mocked call / D f1 per mocked
 * call (double bits) / X r11 r14..r31 f14..f31 (a save/restore helper entry's frame) / M addr bytes (memory
 * patches) / E.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifdef _WIN32
#include <windows.h>
#define TC_NOINLINE __declspec(noinline)
#else
#include "tc_plat.h"
#endif
#include "tc_rt_internal.h"

/* Generated per function (hooks ppc_check.gen_thunk): unpacks the argument registers and calls fn_<addr>. */
void tc_thunk(const u32 *r, const f64 *f, u32 *out_r3, u32 *out_r4, f64 *out_f1);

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
static int run_one(const u32 *r, const f64 *f, u32 *r3, u32 *r4, f64 *f1)
{
    __try {
        tc_thunk(r, f, r3, r4, f1);
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return (int)GetExceptionCode();
    }
    return 0;
}
#else
struct thunk_args {
    const u32 *r;
    const f64 *f;
    u32 *r3;
    u32 *r4;
    f64 *f1;
};

static void call_thunk(void *p)
{
    struct thunk_args *a = p;
    tc_thunk(a->r, a->f, a->r3, a->r4, a->f1);
}

static int run_one(const u32 *r, const f64 *f, u32 *r3, u32 *r4, f64 *f1)
{
    struct thunk_args a = {r, f, r3, r4, f1};
    return tcrt_plat_call(call_thunk, &a);
}
#endif

static FILE *open_file(const char *path, const char *mode)
{
    FILE *f = NULL;
    return fopen_s(&f, path, mode) == 0 ? f : NULL;
}

static void words(const char *p, u32 *out, int n)
{
    char *e = (char *)p;
    for (int i = 0; i < n; i++) out[i] = (u32)strtoul(e, &e, 16);
}

static void dwords(const char *p, u64 *out, int n)
{
    char *e = (char *)p;
    for (int i = 0; i < n; i++) out[i] = (u64)strtoull(e, &e, 16);
}

/* vectors.txt X: r11, r14..r31 (words), f14..f31 (64-bit bits): a helper entry's frame (tcrt_set_frame). */
static void frame_line(const char *p)
{
    char *e = (char *)p;
    u32 r11 = (u32)strtoul(e, &e, 16), gpr[18];
    u64 fpr[18];
    for (int i = 0; i < 18; i++) gpr[i] = (u32)strtoul(e, &e, 16);
    for (int i = 0; i < 18; i++) fpr[i] = (u64)strtoull(e, &e, 16);
    tcrt_set_frame(r11, gpr, fpr);
}

int main(int argc, char **argv)
{
    if (argc != 6) {
        fprintf(stderr, "usage: runner dol code_ranges vectors set out\n");
        return 2;
    }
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
    static u32 r[8], rets[TCRT_RETS], hw[16];
    static u64 fbits[8], frets[TCRT_RETS];
    static f64 f[8];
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
                fprintf(out, "V %d %s\n", id, set);
            }
        } else if (!active) {
            continue;
        } else if (line[0] == 'N' || line[0] == 'W') { /* after V's reset: the junk's key, a snapshot (tc_strict.h) */
            tcrt_strict_line(line);
        } else if (line[0] == 'Q' || line[0] == 'K') { /* after V's reset: r4 results, callee writes (tc_fx.h) */
            tcrt_fx_line(line);
        } else if (line[0] == 'R') {
            words(line + 1, r, 8);
        } else if (line[0] == 'F') {
            dwords(line + 1, fbits, 8);
        } else if (line[0] == 'C') {
            words(line + 1, rets, TCRT_RETS); /* 16 words, more when a later call's result was repaired */
        } else if (line[0] == 'D') {
            dwords(line + 1, frets, TCRT_RETS);
        } else if (line[0] == 'H') {
            words(line + 1, hw, 16);
            tcrt_set_hw(hw);
        } else if (line[0] == 'X') {
            frame_line(line + 1);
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
            u32 r3 = 0, r4 = 0;
            f64 f1 = 0.0;
            paint_stack();
            int code = run_one(r, f, &r3, &r4, &f1);
            if (code) fprintf(out, "CRASH %08x\n", (u32)code);
            u64 b;
            memcpy(&b, &f1, 8);
            tcrt_report(out, r3, b, r4);
            fprintf(out, "E\n");
            fflush(out);
            active = 0;
        }
    }
    fclose(in);
    fclose(out);
    return tcrt_done(); /* 0, or the reset check's code (tc_reset.h) */
}
