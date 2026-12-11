/* The slice judge's runner: runs translated functions on the job's vectors and writes what the judge compares.
   usage: runner <image.bin> <image base, hex> <job.txt> <mem.bin> <out.txt>
   Memory: the loaded image at its base, a scratch region and a stack (mem.bin holds both, the same bytes the answer
   key starts from); any other address is a fault. Every call is mocked exactly as the answer key mocks it
   (ghidra_scripts/XbOracle.java): the record, the scripted results, flags cleared, the return address and the
   callee's own arguments removed. Output per vector: V line (registers, flags), C lines (calls), W lines (the final
   bytes of every address written, in address order). Job lines: slice_translate.py. P lines poke bytes before the
   next vector (a repaired pointer, a global); S lines give the argument bytes an indirect call site's mocked callee
   removes. The image is read as data here and never executed. */
#define _CRT_SECURE_NO_WARNINGS
#include "xb_rt.h"
#include <setjmp.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define SCR_BASE 0x02000000u
#define SCR_SIZE 0x10000u
#define STK_BASE 0x02F00000u
#define STK_SIZE 0x4000u
#define ENTRY_ESP (STK_BASE + 0x3000u)
#define SENTINEL 0x7FFE0000u
#define CALL_LIMIT 256
#define TICK_LIMIT 2000000
#define WLOG_MAX 0x40000
#define MAX_T 4096

extern const XbEntry xb_table[];
extern const u32 xb_table_n;

static u8 *img, *img0;
static u32 img_base, img_size;
static u8 scr[SCR_SIZE], stk[STK_SIZE], mem0[SCR_SIZE + STK_SIZE];
static jmp_buf jb;
static const char *why;
static u32 wlog_a[WLOG_MAX], wlog_n;
static long ticks;
static u32 t_addr[MAX_T], t_purge[MAX_T], t_n, s_addr[MAX_T], s_purge[MAX_T], s_n, rets[8], ncalls;
static s32 t_fd[MAX_T], s_fd[MAX_T]; /* what each mocked callee does to the x87 stack depth */
static u32 y_have, y_cw, y_n;        /* the x87 entry state of the next vector (a Y line) */
static XbF80 y_in[8];
#define MAX_P 8192
static u32 p_addr[MAX_P], p_n, q_addr[MAX_P], q_n; /* pokes waiting for the next vector; pokes of the last one */
static u8 p_val[MAX_P];
static u32 x_in[32], x_have; /* the xmm lanes of the next vector (an X line), when its function uses them */
#define CALL_TXT (2 + 8 + 17 * 9 + 2 + 8 * 21 + 1) /* "C ", the target, 17 fields of " %08x", NUL */
static char calls_txt[CALL_LIMIT][CALL_TXT];
static FILE *out;

#ifdef _MSC_VER
__declspec(noreturn)
#else
__attribute__((noreturn))
#endif
static void fault(const char *w);

static void fault(const char *w)
{
    why = w;
    longjmp(jb, 1);
}

static u8 *mem(u32 a, u32 n)
{
    u8 *p = 0;
    if (a >= img_base && a - img_base <= img_size - n) p = img + (a - img_base);
    else if (a >= SCR_BASE && a - SCR_BASE <= SCR_SIZE - n) p = scr + (a - SCR_BASE);
    else if (a >= STK_BASE && a - STK_BASE <= STK_SIZE - n) p = stk + (a - STK_BASE);
    if (!p) fault("memory access outside the regions");
    return p;
}

static u8 *wmem(u32 a, u32 n)
{
    u8 *p = mem(a, n);
    u32 i;
    if (wlog_n + n > WLOG_MAX) fault("write log full");
    for (i = 0; i < n; i++) wlog_a[wlog_n++] = a + i;
    return p;
}

u32 rd8(u32 a) { return *mem(a, 1); }
u32 rd16(u32 a) { u8 *p = mem(a, 2); return (u32)p[0] | (u32)p[1] << 8; }
u32 rd32(u32 a) { u8 *p = mem(a, 4); return (u32)p[0] | (u32)p[1] << 8 | (u32)p[2] << 16 | (u32)p[3] << 24; }
void wr8(u32 a, u32 v) { u8 *p = wmem(a, 1); p[0] = (u8)v; }
void wr16(u32 a, u32 v) { u8 *p = wmem(a, 2); p[0] = (u8)v; p[1] = (u8)(v >> 8); }
void wr32(u32 a, u32 v) { u8 *p = wmem(a, 4); p[0] = (u8)v; p[1] = (u8)(v >> 8); p[2] = (u8)(v >> 16); p[3] = (u8)(v >> 24); }

void xb_tick(XbCpu *c, u32 esp)
{
    (void)c, (void)esp;
    if (++ticks > TICK_LIMIT) fault("tick limit (a loop that does not end)");
}

static void mock(XbCpu *c, u32 target, u32 purge, s32 fd)
{
    u32 i, k;
    s32 j;
    char *p;
    const u32 *r = &c->eax;
    if (ncalls >= CALL_LIMIT) fault("call limit");
    p = calls_txt[ncalls];
    p += sprintf(p, "C %08x", target);
    for (i = 0; i < 8; i++) p += sprintf(p, " %08x", r[i]);
    for (i = 0; i < 9; i++) p += sprintf(p, " %08x", rd32(c->esp + 4 * i));
    if (y_have) {
        p += sprintf(p, " Y");
        for (i = 0; i < 8; i++) {
            u32 ph = (c->ftop + i) & 7u;
            if ((c->fempty >> ph) & 1u) p += sprintf(p, " -");
            else p += sprintf(p, " %04x%016llx", c->st[ph].se, (unsigned long long)c->st[ph].sig);
        }
    }
    if (p - calls_txt[ncalls] >= CALL_TXT) fault("call record overran its buffer");
    k = ncalls++ % 8;
    c->eax = rets[k];
    c->edx = rets[(k + 1) % 8] ^ 0x13579BDFu;
    c->ecx = rets[(k + 2) % 8] ^ 0x2468ACE0u;
    c->cf = c->pf = c->af = c->zf = c->sf = c->of = 0;
    c->esp += 4 + purge;
    if (!y_have) return;
    for (j = 0; j < -fd; j++) xb_fpop(c);
    for (j = 0; j < fd; j++) { /* a scripted float result: a scripted integer / 256 */
        u32 v = rets[(k + 3u + (u32)j) % 8];
        XbF80 f = xbn_from_int((s64)(s32)v);
        if (v) f.se -= 8;
        xb_fpush(c, f);
    }
}

void xb_x87_stop(XbCpu *c, const char *w)
{
    (void)c;
    fault(w);
}

void xb_call(XbCpu *c, u32 target)
{
    u32 i;
    for (i = 0; i < t_n; i++) if (t_addr[i] == target) { mock(c, target, t_purge[i], t_fd[i]); return; }
    fault("call to a target the job does not list");
}

void xb_calli(XbCpu *c, u32 target, u32 site)
{
    u32 i;
    for (i = 0; i < s_n; i++) if (s_addr[i] == site) { mock(c, target, s_purge[i], s_fd[i]); return; }
    fault("indirect call site the job does not list");
}

/* A kernel import is a host call by name (xb_kernel.h); the judge mocks it like any callee. The record's target is
   what the import slot holds in the image: 0x80000000 | ordinal. */
void xb_kernel_call(XbCpu *c, u32 ordinal, const char *name, u32 purge)
{
    (void)name;
    mock(c, 0x80000000u | ordinal, purge, 0);
}

void xb_divide_fault(XbCpu *c, u32 addr)
{
    (void)c;
    (void)addr;
    fault("divide fault");
}

static u8 *raw(u32 a)
{
    if (a >= img_base && a - img_base < img_size) return img + (a - img_base);
    if (a >= SCR_BASE && a - SCR_BASE < SCR_SIZE) return scr + (a - SCR_BASE);
    if (a >= STK_BASE && a - STK_BASE < STK_SIZE) return stk + (a - STK_BASE);
    fprintf(stderr, "poke outside the regions: %08x\n", a);
    exit(2);
}

static int cmp_u32(const void *a, const void *b)
{
    u32 x = *(const u32 *)a, y = *(const u32 *)b;
    return x < y ? -1 : x > y;
}

static void put_writes(void)
{
    u32 i, j;
    qsort(wlog_a, wlog_n, sizeof(u32), cmp_u32);
    for (i = 0; i < wlog_n; i = j) {
        u32 a = wlog_a[i], end = a;
        fprintf(out, "W %08x ", a);
        for (j = i; j < wlog_n && wlog_a[j] <= end; j++) {
            if (wlog_a[j] == end) { fprintf(out, "%02x", *mem(end, 1)); end++; }
        }
        fputc('\n', out);
    }
}

static void reset(void)
{
    u32 i;
    for (i = 0; i < wlog_n; i++) {
        u32 a = wlog_a[i];
        if (a >= img_base && a - img_base < img_size) img[a - img_base] = img0[a - img_base];
    }
    for (i = 0; i < q_n; i++) {
        u32 a = q_addr[i];
        if (a >= img_base && a - img_base < img_size) img[a - img_base] = img0[a - img_base];
    }
    q_n = 0;
    memcpy(scr, mem0, SCR_SIZE);
    memcpy(stk, mem0 + SCR_SIZE, STK_SIZE);
    wlog_n = 0;
    ncalls = 0;
    ticks = 0;
}

static void run(void (*fn)(XbCpu *), char *line)
{
    u32 v[33], i, n = 0;
    XbCpu c;
    char *p = line + 1;
    while (n < 33) { char *e; v[n] = (u32)strtoul(p, &e, 16); if (e == p) break; p = e; n++; }
    if (n != 33) { fprintf(stderr, "bad vector line\n"); exit(2); }
    reset();
    memset(&c, 0, sizeof(c));
    c.mxcsr = 0x1F80u;
    if (x_have) memcpy(c.xmm, x_in, sizeof(x_in));
    c.fcw = 0x37fu;
    c.fempty = 0xffu;
    if (y_have) {
        c.fcw = y_cw;
        c.ftop = (8u - y_n) & 7u;
        for (i = 0; i < y_n; i++) { c.st[(c.ftop + i) & 7u] = y_in[i]; c.fempty &= ~(1u << ((c.ftop + i) & 7u)); }
    }
    c.eax = v[1]; c.ecx = v[2]; c.edx = v[3]; c.ebx = v[4]; c.ebp = v[5]; c.esi = v[6]; c.edi = v[7];
    c.esp = ENTRY_ESP;
    c.cf = v[8] & 1; c.pf = (v[8] >> 2) & 1; c.af = (v[8] >> 4) & 1;
    c.zf = (v[8] >> 6) & 1; c.sf = (v[8] >> 7) & 1; c.of = (v[8] >> 11) & 1;
    for (i = 0; i < 17; i++) {
        u32 w = i ? v[8 + i] : SENTINEL, a = ENTRY_ESP - STK_BASE + 4 * i;
        stk[a] = (u8)w; stk[a + 1] = (u8)(w >> 8); stk[a + 2] = (u8)(w >> 16); stk[a + 3] = (u8)(w >> 24);
    }
    for (i = 0; i < 8; i++) rets[i] = v[25 + i];
    for (i = 0; i < p_n; i++) { *raw(p_addr[i]) = p_val[i]; q_addr[q_n++] = p_addr[i]; }
    p_n = 0;
    c.df = 0;
    c.fs_base = SCR_BASE + 0x800u;
    if (setjmp(jb)) {
        fprintf(out, "V %u FAULT %s\n", v[0], why);
        return;
    }
    fn(&c);
    fprintf(out, "V %u OK %08x %08x %08x %08x %08x %08x %08x %08x %08x\n", v[0], c.eax, c.ecx, c.edx, c.ebx, c.esp, c.ebp,
            c.esi, c.edi, c.cf | (c.pf << 2) | (c.af << 4) | (c.zf << 6) | (c.sf << 7) | (c.df << 10) | (c.of << 11));
    for (i = 0; i < ncalls; i++) fprintf(out, "%s\n", calls_txt[i]);
    put_writes();
    if (x_have) {
        fprintf(out, "X");
        for (i = 0; i < 32; i++) fprintf(out, " %08x", c.xmm[i / 4][i % 4]);
        fprintf(out, " %08x\n", c.mxcsr);
    }
    if (y_have) {
        fprintf(out, "Y %04x %04x %02x", c.fcw, c.fsw | (c.ftop << 11), c.fempty);
        for (i = 0; i < 8; i++) fprintf(out, " %04x%016llx", c.st[i].se, (unsigned long long)c.st[i].sig);
        fputc('\n', out);
    }
}

static u8 *slurp(const char *path, long *n)
{
    FILE *f = fopen(path, "rb");
    u8 *b;
    if (!f) { fprintf(stderr, "cannot open %s\n", path); exit(2); }
    fseek(f, 0, SEEK_END); *n = ftell(f); fseek(f, 0, SEEK_SET);
    b = (u8 *)malloc((size_t)*n + 1);
    if (!b || fread(b, 1, (size_t)*n, f) != (size_t)*n) { fprintf(stderr, "cannot read %s\n", path); exit(2); }
    fclose(f);
    return b;
}

int main(int argc, char **argv)
{
    long n;
    char line[1024];
    void (*fn)(XbCpu *) = 0;
    FILE *job;
    u8 *m;
    if (argc != 6) { fprintf(stderr, "usage: runner image.bin base job.txt mem.bin out.txt\n"); return 2; }
    img0 = slurp(argv[1], &n);
    img_size = (u32)n;
    img = (u8 *)malloc(img_size);
    if (!img) return 2;
    memcpy(img, img0, img_size);
    img_base = (u32)strtoul(argv[2], 0, 16);
    m = slurp(argv[4], &n);
    if (n != (long)sizeof(mem0)) { fprintf(stderr, "mem.bin is not %u bytes\n", (u32)sizeof(mem0)); return 2; }
    memcpy(mem0, m, sizeof(mem0));
    job = fopen(argv[3], "r");
    out = fopen(argv[5], "w");
    if (!job || !out) { fprintf(stderr, "cannot open the job or the output\n"); return 2; }
    while (fgets(line, sizeof(line), job)) {
        if (line[0] == 'F') {
            u32 a = (u32)strtoul(line + 1, 0, 16), lo = 0, hi = xb_table_n;
            while (lo < hi) { u32 mid = (lo + hi) / 2; if (xb_table[mid].addr < a) lo = mid + 1; else hi = mid; }
            fn = lo < xb_table_n && xb_table[lo].addr == a ? xb_table[lo].fn : 0;
            t_n = s_n = p_n = 0;
            if (fn) fprintf(out, "F %08x\n", a);
        } else if (line[0] == 'T' && fn) {
            char *e;
            if (t_n >= MAX_T) { fprintf(stderr, "too many call targets\n"); return 2; }
            t_addr[t_n] = (u32)strtoul(line + 1, &e, 16);
            t_purge[t_n] = (u32)strtoul(e, &e, 16);
            t_fd[t_n++] = (s32)strtol(e, 0, 10);
        } else if (line[0] == 'S' && fn) {
            char *e;
            if (s_n >= MAX_T) { fprintf(stderr, "too many call sites\n"); return 2; }
            s_addr[s_n] = (u32)strtoul(line + 1, &e, 16);
            s_purge[s_n] = (u32)strtoul(e, &e, 16);
            s_fd[s_n++] = (s32)strtol(e, 0, 10);
        } else if (line[0] == 'P' && fn) {
            char *e;
            u32 a = (u32)strtoul(line + 1, &e, 16), b;
            while (*e == ' ') e++;
            for (; sscanf(e, "%2x", &b) == 1; e += 2, a++) {
                if (p_n >= MAX_P) { fprintf(stderr, "too many pokes\n"); return 2; }
                p_addr[p_n] = a; p_val[p_n++] = (u8)b;
            }
        } else if (line[0] == 'X' && fn) {
            char *p = line + 1, *e;
            for (x_have = 0; x_have < 32; x_have++, p = e) x_in[x_have] = (u32)strtoul(p, &e, 16);
        } else if (line[0] == 'Y' && fn) {
            char *p = line + 1, *e;
            y_cw = (u32)strtoul(p, &e, 16);
            for (y_n = 0, p = e; y_n < 8; y_n++, p = e) {
                u32 se = (u32)strtoul(p, &e, 16);
                if (e == p) break;
                y_in[y_n].se = se;
                y_in[y_n].sig = strtoull(e, &e, 16);
            }
            y_have = 1;
        } else if (line[0] == 'V' && fn) {
            run(fn, line);
            x_have = 0;
            y_have = 0;
        }
    }
    fclose(out);
    return 0;
}
