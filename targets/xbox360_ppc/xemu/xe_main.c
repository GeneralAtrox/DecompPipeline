/* xemu (Xenon): the run of one vector (tc_thunk), the function's config, instruction fetch, the mocked calls and the
 * hand-over of state to and from the runtime.
 *
 * The runner calls tc_thunk once per vector after the runtime has taken the vector's lines. The entry state is the
 * oracle's (TcOracle.setEntry): r3..r10 and f1..f13 the vector's, r1 = 0x700fe000, LR = the sentinel 0x700ff000,
 * the project's fixed registers (r13), r12 and the CR fields of line A, XER[SO] of line O, the vector registers of
 * lines S, everything else 0. Each step first asks where the PC is (TcOracle.runOracle):
 *   - the sentinel: the run ends;
 *   - the function's own entry reached by a call, or outside both the body and the frame helpers: a mocked call.
 *     Its record (target, r3..r10, f1..f13, the doublewords at r1+0x50+8N) goes to tc_call, r3 and f1 get the
 *     vector's scripted results, and the volatile registers the callee may write are zeroed: at a direct call
 *     (bl) the callee's own set (the config's "zero" lines, from meta.json "keeps"), else all of them. Execution goes
 *     on at LR; a call that returned past the body's end ends the run (TcRun.pastEnd);
 *   - else the instruction runs.
 *
 * The config file named by environment variable XEMU_FN (x360_xemu.py writes it) has one item per line:
 *   entry ADDR | body LO HI | helper LO HI (half-open; several) | zero CALLEE MASK (xe_keep_order bits zeroed after
 *   a direct call to CALLEE; default all) | fixed N VALUE (rN at entry) | image PATH | code PATH (the runner's
 *   image and code ranges again: no argv on Linux)
 * The machine code comes from the image file itself, and so do data reads of code
 * bytes (a switch table, the only ones a valid vector makes): the runtime would report them as rule R8. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <signal.h>
#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#endif
#include "tc_rt_internal.h"
#include "xe.h"
#ifndef _WIN32
#define strtok_s strtok_r
#endif

#define STEP_LIMIT 4000000L /* the oracle stops at 500000 steps (TcBase.STEP_LIMIT) */
#define CALL_LIMIT 4096     /* TcOracle.CALL_LIMIT */
#define MAX_RANGES 512
#define MAX_ZERO 512

static int g_loaded, g_trace;
static u8 *g_image;
static u32 g_image_size, g_entry;
static u32 g_body[MAX_RANGES][2], g_nbody, g_helper[MAX_RANGES][2], g_nhelper;
static u32 g_zero[MAX_ZERO][2], g_nzero;
static u64 g_fixed[32];
static u8 g_has_fixed[32];
static u32 (*g_code)[2], g_ncode;

void xe_fail(const char *why, u32 pc, u32 word)
{
    fprintf(stderr, "xemu: FALLBACK %s at %08x (word %08x)\n", why, pc, word);
    fflush(stderr);
#ifdef _WIN32
    RaiseException(0xe0580002u, 0, 0, NULL);
#else
    raise(SIGILL);
#endif
    exit(3);
}

static char *read_all(const char *path, u32 *size)
{
    FILE *f = NULL;
    if (fopen_s(&f, path, "rb") != 0 || !f) return NULL;
    fseek(f, 0, SEEK_END);
    long n = ftell(f);
    fseek(f, 0, SEEK_SET);
    char *buf = n > 0 ? (char *)malloc((size_t)n + 1) : NULL;
    if (buf && fread(buf, 1, (size_t)n, f) != (size_t)n) {
        free(buf);
        buf = NULL;
    }
    fclose(f);
    *size = buf ? (u32)n : 0;
    if (buf) buf[n] = 0;
    return buf;
}

static int env(const char *name, char *out, u32 cap)
{
#ifdef _WIN32
    DWORD n = GetEnvironmentVariableA(name, out, cap);
    return n > 0 && n < cap;
#else
    const char *v = getenv(name);
    if (!v || strlen(v) >= cap) return 0;
    strcpy(out, v);
    return 1;
#endif
}

static void add_range(u32 (*r)[2], u32 *n, const char *p)
{
    char *e = NULL;
    if (*n == MAX_RANGES) xe_fail("config: too many ranges", 0, 0);
    r[*n][0] = (u32)strtoul(p, &e, 16);
    r[(*n)++][1] = (u32)strtoul(e, NULL, 16);
}

/* state/code_ranges.txt: "lo hi" per line, sorted (the runtime's R8 map) */
static void load_code(const char *path)
{
    u32 size = 0, cap = 1024;
    char *text = read_all(path, &size), *p = text, *e = NULL;
    if (!text) xe_fail("cannot read the code ranges", 0, 0);
    g_code = malloc(sizeof *g_code * cap);
    while (g_code && *p) {
        u32 lo = (u32)strtoul(p, &e, 16), hi;
        if (e == p) break;
        hi = (u32)strtoul(e, &p, 16);
        if (g_ncode == cap) g_code = realloc(g_code, sizeof *g_code * (cap *= 2));
        if (!g_code) break;
        g_code[g_ncode][0] = lo;
        g_code[g_ncode++][1] = hi;
    }
    if (!g_code) xe_fail("out of memory", 0, 0);
    free(text);
}

static void load_config(void)
{
    char path[1024];
    u32 size = 0;
    if (!env("XEMU_FN", path, sizeof path)) xe_fail("no XEMU_FN config", 0, 0);
    char *text = read_all(path, &size), *ctx = NULL;
    if (!text) xe_fail("cannot read the config", 0, 0);
    for (char *ln = strtok_s(text, "\r\n", &ctx); ln; ln = strtok_s(NULL, "\r\n", &ctx)) {
        char *e = NULL;
        if (strncmp(ln, "entry ", 6) == 0) {
            g_entry = (u32)strtoul(ln + 6, NULL, 16);
        } else if (strncmp(ln, "body ", 5) == 0) {
            add_range(g_body, &g_nbody, ln + 5);
        } else if (strncmp(ln, "helper ", 7) == 0) {
            add_range(g_helper, &g_nhelper, ln + 7);
        } else if (strncmp(ln, "zero ", 5) == 0 && g_nzero < MAX_ZERO) {
            g_zero[g_nzero][0] = (u32)strtoul(ln + 5, &e, 16);
            g_zero[g_nzero++][1] = (u32)strtoul(e, NULL, 16);
        } else if (strncmp(ln, "fixed ", 6) == 0) {
            u32 n = (u32)strtoul(ln + 6, &e, 10);
            if (n < 32) g_fixed[n] = _strtoui64(e, NULL, 16), g_has_fixed[n] = 1;
        } else if (strncmp(ln, "image ", 6) == 0) {
            g_image = (u8 *)read_all(ln + 6, &g_image_size);
        } else if (strncmp(ln, "code ", 5) == 0) {
            load_code(ln + 5);
        }
    }
    free(text);
    if (!g_entry || !g_nbody || !g_image || !g_code) xe_fail("config has no entry, body, image or code ranges", 0, 0);
    g_trace = env("XEMU_TRACE", path, sizeof path);
    if (env("XEMU_MODEL", path, sizeof path)) xe_model_parse(path);
    g_loaded = 1;
}

static int in(u32 (*r)[2], u32 n, u32 pc)
{
    for (u32 i = 0; i < n; i++)
        if (pc >= r[i][0] && pc < r[i][1]) return 1;
    return 0;
}

static int is_code(u32 a)
{
    u32 lo = 0, hi = g_ncode;
    while (lo < hi) {
        u32 m = (lo + hi) / 2;
        if (a < g_code[m][0]) hi = m;
        else if (a >= g_code[m][1]) lo = m + 1;
        else return 1;
    }
    return 0;
}

u32 xe_fetch(u32 pc)
{
    u32 off = pc - XE_IMAGE_BASE;
    if (off >= g_image_size || g_image_size - off < 4 || (pc & 3)) xe_fail("fetch outside the image", pc, 0);
    const u8 *p = g_image + off;
    return (u32)p[0] << 24 | (u32)p[1] << 16 | (u32)p[2] << 8 | p[3];
}

int xe_mapped(u32 a, u32 size)
{
    u32 e = a + size - 1;
    if (e < a) return 0;
    if (a >= TCRT_HEAP_BASE && e < TCRT_HEAP_BASE + TCRT_HEAP_SIZE) return 1;
    if (a >= TCRT_STACK_BASE && e < TCRT_STACK_BASE + TCRT_STACK_SIZE) return 1;
    if (a >= TCRT_KERNEL_BASE && e - TCRT_KERNEL_BASE < TCRT_KERNEL_SIZE) return 1;
    return a >= XE_IMAGE_BASE && e - XE_IMAGE_BASE < ((g_image_size + 0xffffu) & ~0xffffu);
}

u64 xe_load(u32 a, int size)
{
    u32 off = a - XE_IMAGE_BASE;
    xe_touch(a, size);
    if (off < g_image_size && g_image_size - off >= (u32)size && is_code(a)) {
        u64 v = 0;
        for (int i = 0; i < size; i++) v = v << 8 | g_image[off + (u32)i];
        return v;
    }
    switch (size) {
    case 1: return rd8(a);
    case 2: return rd16(a);
    case 4: return rd32(a);
    default: return rd64(a);
    }
}

void xe_store(u32 a, u64 v, int size)
{
    xe_touch(a, size);
    switch (size) {
    case 1: wr8(a, (u8)v); break;
    case 2: wr16(a, (u16)v); break;
    case 4: wr32(a, (u32)v); break;
    default: wr64(a, v); break;
    }
}

/* TcPrepare.KEEP_ORDER: the volatile registers but r3 and f1, bit i of a zero mask */
static u64 *keep_reg(Xe *x, int i)
{
    if (i == 0) return &x->r[0];
    if (i <= 9) return &x->r[3 + i];  /* r4..r12 */
    if (i == 10) return &x->f[0];
    if (i <= 22) return &x->f[i - 9]; /* f2..f13 */
    return &x->ctr;
}

static void call(Xe *x, u32 target, int direct)
{
    TcArgs a;
    memset(&a, 0, sizeof a);
    for (int i = 0; i < 8; i++) a.r[i] = x->r[3 + i];
    for (int i = 0; i < 13; i++) a.f[i] = xe_d(x->f[1 + i]);
    u32 sp = (u32)x->r[1];
    for (u32 i = 0; i < 8; i++) {
        u32 w = sp + XE_STACK_ARGS + 8 * i;
        a.s[i] = xe_mapped(w, 8) ? xe_callread(w, rd64(w)) : 0; /* the stack: no code bytes, no R8 */
    }
    x->r[3] = tc_call(target, &a);
    x->f[1] = xe_b(tc_lastf());
    u32 mask = XE_KEEP_ALL;
    for (u32 k = 0; direct && k < g_nzero; k++)
        if (g_zero[k][0] == target) mask = g_zero[k][1];
    for (int i = 0; i < 24; i++)
        if (mask >> i & 1) *keep_reg(x, i) = 0;
}

static void trace(const Xe *x, u32 pc, u32 w)
{
    fprintf(stderr, "%08x %08x cr %08x ca%u lr %08x ctr %llx |", pc, w, x->cr, x->ca, (u32)x->lr,
            (unsigned long long)x->ctr);
    for (int i = 0; i < 32; i++) fprintf(stderr, " %llx", (unsigned long long)x->r[i]);
    fputc('\n', stderr);
}

static void entry_state(Xe *x, const u64 *r, const f64 *f)
{
    memset(x, 0, sizeof *x);
    for (int i = 0; i < 8; i++) x->r[3 + i] = r[i];
    for (int i = 0; i < 13; i++) x->f[1 + i] = xe_b(f[i]);
    for (int i = 0; i < 32; i++)
        if (g_has_fixed[i]) x->r[i] = g_fixed[i];
    x->r[1] = XE_SP;
    x->lr = XE_SENTINEL;
    x->r[12] = tcx_in_r(12); /* line A (0 without it) */
    for (int b = 0; b < 32; b++) x->cr |= tcx_in_cr((u32)b) << (31 - b);
    x->so = tcx_in_so();
    for (u32 n = 0; n < 128; n++) tcx_in_v(n, x->v[n]);
}

void tc_thunk(const u64 *r, const f64 *f, u64 *out_r3, f64 *out_f1)
{
    static Xe x;
    if (!g_loaded) load_config();
    entry_state(&x, r, f);
    xe_touch_reset();
    u32 pc = g_entry, calls = 0;
    int prev = 0, prev_call = 0, prev_computed = 0; /* prev: an instruction ran since the entry or the last call */
    long steps = 0;
    for (;;) {
        if (pc == XE_SENTINEL) break;
        int self = pc == g_entry && prev && prev_call;
        if (self || (!in(g_body, g_nbody, pc) && !in(g_helper, g_nhelper, pc))) {
            int past = !self && !prev && calls > 0 && in(g_body, g_nbody, pc - 4);
            if (calls >= CALL_LIMIT) xe_fail("call limit", pc, 0);
            call(&x, pc, prev && prev_call && !prev_computed);
            calls++;
            if (past) break;
            pc = (u32)x.lr;
            prev = 0;
            continue;
        }
        if (++steps > STEP_LIMIT) xe_fail("step limit", pc, 0);
        u32 w = xe_fetch(pc);
        x.pc = pc;
        x.npc = pc + 4;
        x.call = x.computed = 0;
        xe_exec(&x, w);
        if (g_trace) trace(&x, pc, w);
        prev = 1;
        prev_call = x.call;
        prev_computed = x.computed;
        pc = x.npc;
    }
    *out_r3 = x.r[3];
    *out_f1 = xe_d(x.f[1]);
}
