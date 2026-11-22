/* The 68000 core: registers, operands, flags, exceptions and the run loop. The instruction groups are in
 * sat_m68k_g0.c (bit ops, immediates, MOVE, ADDQ, branches), sat_m68k_g4.c (the miscellaneous group) and sat_m68k_g8.c
 * (OR, SUB, CMP, AND, ADD and the shifts).
 *
 * The run loop skips an idle loop exactly. Nothing outside the 68000 changes what it reads during a run (the SH-2's side
 * waits or holds its writes while a frame of sound runs, and the timers and voices move only between runs), so a pass of a
 * loop that starts with the same registers and reads the same values does the same again. The drivers' wait loop polls
 * the SCSP and its queues and counts its passes in RAM (addq.w #1 to a word only that instruction reads). So where a jump
 * back lands, the interpreter records two passes back to that point: the same registers at both ends, the same accesses
 * in the same order, only RAM written, and each write either the value already there, a store of the same value (which
 * the pass may read back, as RTS reads what BSR pushed), or a counter (one instruction reading and writing a word nothing else in the pass touches, by the same step both passes).
 * That pass is the loop's template. Later, landing there with the same registers, the same interrupt lines, the same
 * code and every value the pass reads the same, the whole passes that fit before the run ends are counted at once: the
 * clocks, the counters stepped and the stores made. A counter is stepped only while it stays on the same side of its
 * sign bit and off zero, so every skipped pass would have set the same flags; the passes past that, and the last ones of
 * the run, run as before, so the run ends on the same instruction with the same clocks and memory. Env DP_M68K_IDLE=0
 * runs every pass.
 * The recorder (env DP_M68K_PCS=PREFIX, for the translator tools/m68k_translate.py): PREFIX.pcs, one byte per sound RAM
 * word (1 executed, 2 reached by a jump), and PREFIX.ram, the sound RAM at exit; the log gets the PCs that took the clocks.
 * A game's translated blocks (sat_m68k_native, from the translator, compiled with the game) run where they cover the PC and
 * the code there is still theirs; they do exactly what the interpreter does. Env DP_M68K_NATIVE=0 runs the interpreter
 * (the answer key); the recorder runs it too. Without the game's file the table is empty (sat_m68k_native_none).
 *
 * Nearest existing: runtime/arm7.c (the Dreamcast sound CPU, an ARM) - a different instruction set, so nothing to share;
 * its idle skip (runtime/arm7_scan.c) knows the AICA driver's own wait loops, where this one needs no list. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "sat_m68k_i.h"

M68k m68k;
static int g_idle = -1;                 /* the skip is on (env DP_M68K_IDLE) */
static unsigned long long g_idle_cyc, g_all_cyc; /* clocks skipped as idle, and all clocks run */
static u8 *g_rec;                       /* the recorder's map, one byte a word */
static u32 *g_rec_cyc;                  /* and its clocks per instruction address */
static char g_rec_path[260];
static int g_native;                    /* the translated blocks run */
static u32 *g_nat_ix;                   /* per sound RAM word: 1 + the first table entry at that pc, or 0 */
static unsigned long long g_nat_cyc;    /* clocks run in translated blocks */
u32 m68k_rs, m68k_rc, m68k_blk_lo, m68k_blk_len;
int m68k_hit;
const M68kNative sat_m68k_native_none = {0u, 0};
#if defined(_M_IX86) /* x86 decorates C symbols with a leading underscore, and /alternatename takes the decorated names */
#pragma comment(linker, "/alternatename:_sat_m68k_native=_sat_m68k_native_none")
#else
#pragma comment(linker, "/alternatename:sat_m68k_native=sat_m68k_native_none")
#endif
const u32 m_mask[3] = {0xffu, 0xffffu, 0xffffffffu};
const u32 m_msb[3] = {0x80u, 0x8000u, 0x80000000u};

#define ACC_MAX 64u
typedef struct {
    u32 pc, a, v; /* the instruction, the address (sound RAM as 0..7ffff), the value read or written */
    u8 sz, wr;
} Acc;
static Acc *g_log;     /* while a pass is recorded: its accesses */
static u32 g_logn, g_cur_pc;
static int g_logbad;

static u32 norm(u32 a) { a &= 0xffffffu; return a < 0x100000u ? a & 0x7ffffu : a; }

static void log_acc(int wr, u32 a, int sz, u32 v)
{
    Acc *e;
    if (g_logn >= ACC_MAX) { g_logbad = 1; return; }
    e = g_log + g_logn++;
    e->pc = g_cur_pc, e->a = norm(a), e->v = v, e->sz = (u8)sz, e->wr = (u8)wr;
    if (wr && e->a >= 0x80000u) g_logbad = 1; /* a write to the SCSP: not idle */
}

u32 m_rd(u32 a, int sz)
{
    u32 v;
    m68k.cyc += sz == 4 ? 8u : 4u;
    v = sat_snd_rd(a & 0xffffffu, sz);
    if (g_log) log_acc(0, a, sz, v);
    return v;
}

void m_wr(u32 a, int sz, u32 v)
{
    if (g_log) log_acc(1, a, sz, v);
    if ((a & 0x7ffffu) - m68k_blk_lo + 3u < m68k_blk_len + 3u) m68k_hit = 1; /* on the running block's code (or near: harmless) */
    m68k.cyc += sz == 4 ? 8u : 4u;
    sat_snd_wr(a & 0xffffffu, sz, v);
}

u32 m_fetch(void)
{
    u32 v;
    m68k.cyc += 4u;
    v = sat_snd_rd(m68k.pc & 0xffffffu, 2);
    m68k.pc += 2;
    return v;
}

u32 m_fetch32(void)
{
    u32 hi = m_fetch();
    return hi << 16 | m_fetch();
}

void m_push32(u32 v)
{
    m68k.a[7] -= 4;
    m_wr(m68k.a[7], 4, v);
}

u32 m_pop32(void)
{
    u32 v = m_rd(m68k.a[7], 4);
    m68k.a[7] += 4;
    return v;
}

u32 getd(int r, int sz) { return m68k.d[r] & m_mask[sz]; }

void setd(int r, int sz, u32 v)
{
    if (sz == 2) m68k.d[r] = v;
    else m68k.d[r] = (m68k.d[r] & ~m_mask[sz]) | (v & m_mask[sz]);
}

int sz_of(u32 op) { return (int)((op >> 6) & 3u); }

u32 m_sext(u32 v, int sz) { return sz == 0 ? (u32)(s32)(s8)v : sz == 1 ? (u32)(s32)(s16)v : v; }

static u32 index_ea(u32 base)
{
    u32 x = m_fetch();
    u32 r = (x & 0x8000u) ? m68k.a[(x >> 12) & 7u] : m68k.d[(x >> 12) & 7u];
    if (!(x & 0x800u)) r = (u32)(s32)(s16)r;
    return base + r + (u32)(s32)(s8)x;
}

void ea_decode(Ea *e, int mode, int reg, int sz)
{
    int bytes = 1 << sz;
    u32 a;
    switch (mode) {
    case 0: e->kind = 0, e->v = (u32)reg; return;
    case 1: e->kind = 1, e->v = (u32)reg; return;
    case 2: a = m68k.a[reg]; break;
    case 3:
        a = m68k.a[reg];
        m68k.a[reg] += (u32)(bytes == 1 && reg == 7 ? 2 : bytes);
        break;
    case 4:
        m68k.a[reg] -= (u32)(bytes == 1 && reg == 7 ? 2 : bytes);
        a = m68k.a[reg];
        break;
    case 5: a = m68k.a[reg] + (u32)(s32)(s16)m_fetch(); break;
    case 6: a = index_ea(m68k.a[reg]); break;
    default:
        switch (reg) {
        case 0: a = (u32)(s32)(s16)m_fetch(); break;
        case 1: a = m_fetch32(); break;
        case 2: {
            u32 base = m68k.pc;
            a = base + (u32)(s32)(s16)m_fetch();
            break;
        }
        case 3: a = index_ea(m68k.pc); break;
        default:
            e->kind = 3;
            e->v = sz == 2 ? m_fetch32() : (m_fetch() & m_mask[sz]);
            return;
        }
        break;
    }
    e->kind = 2, e->v = a;
}

u32 ea_get(const Ea *e, int sz)
{
    switch (e->kind) {
    case 0: return m68k.d[e->v] & m_mask[sz];
    case 1: return m68k.a[e->v] & m_mask[sz];
    case 2: return m_rd(e->v, 1 << sz);
    default: return e->v;
    }
}

void ea_put(const Ea *e, int sz, u32 v)
{
    if (e->kind == 0) setd((int)e->v, sz, v);
    else if (e->kind == 1) m68k.a[e->v] = v;
    else if (e->kind == 2) m_wr(e->v, 1 << sz, v & m_mask[sz]);
}

u32 ea_addr(int mode, int reg)
{
    Ea e;
    if (mode == 2) return m68k.a[reg]; /* no bus access */
    ea_decode(&e, mode, reg, 2);
    return e.v;
}

void set_sr(u32 v)
{
    if ((v ^ m68k.sr) & SR_S) {
        u32 t = m68k.a[7];
        m68k.a[7] = m68k.other_sp;
        m68k.other_sp = t;
    }
    m68k.sr = (u16)(v & 0xa71fu);
}

void exception(int vec)
{
    u32 old = m68k.sr;
    set_sr((old | SR_S) & ~0x8000u);
    m_push32(m68k.pc);
    m68k.a[7] -= 2;
    m_wr(m68k.a[7], 2, old);
    m68k.pc = m_rd((u32)vec * 4u, 4);
    m68k.cyc += 34;
}

int cond(int c)
{
    int fc = m68k.sr & FC, fv = (m68k.sr & FV) != 0, fz = (m68k.sr & FZ) != 0, fn = (m68k.sr & FN) != 0;
    switch (c) {
    case 0: return 1;
    case 1: return 0;
    case 2: return !fc && !fz;
    case 3: return fc || fz;
    case 4: return !fc;
    case 5: return fc;
    case 6: return !fz;
    case 7: return fz;
    case 8: return !fv;
    case 9: return fv;
    case 10: return !fn;
    case 11: return fn;
    case 12: return fn == fv;
    case 13: return fn != fv;
    case 14: return !fz && fn == fv;
    default: return fz || fn != fv;
    }
}

static void flags(u32 r, int sz, u32 c, u32 v, int x, int ext)
{
    u32 f = (u32)m68k.sr & 0xffe0u;
    int z = (r & m_mask[sz]) == 0;
    if (ext) z = z && (m68k.sr & FZ);
    f |= (r & m_msb[sz] ? FN : 0u) | (z ? FZ : 0u) | (v ? FV : 0u) | (c ? FC : 0u);
    f |= x ? (c ? FX : 0u) : (m68k.sr & FX);
    m68k.sr = (u16)f;
}

u32 alu_add(u32 s, u32 d, int sz, u32 cin, int ext)
{
    unsigned long long t = (unsigned long long)s + d + cin;
    u32 r = (u32)t & m_mask[sz];
    flags(r, sz, (u32)(t >> (8 << sz)) & 1u, (s ^ r) & (d ^ r) & m_msb[sz], 1, ext);
    return r;
}

u32 alu_sub(u32 s, u32 d, int sz, u32 cin, int ext)
{
    unsigned long long t = (unsigned long long)d - s - cin;
    u32 r = (u32)t & m_mask[sz];
    flags(r, sz, (u32)(t >> (8 << sz)) & 1u, (s ^ d) & (d ^ r) & m_msb[sz], 1, ext);
    return r;
}

void alu_cmp(u32 s, u32 d, int sz)
{
    unsigned long long t = (unsigned long long)d - s;
    u32 r = (u32)t & m_mask[sz];
    flags(r, sz, (u32)(t >> (8 << sz)) & 1u, (s ^ d) & (d ^ r) & m_msb[sz], 0, 0);
}

u32 alu_logic(u32 r, int sz)
{
    r &= m_mask[sz];
    flags(r, sz, 0, 0, 0, 0);
    return r;
}

void set_nz(u32 r, int sz) { flags(r, sz, 0, 0, 0, 0); }

u32 shift(int type, int left, u32 v, u32 cnt, int sz)
{
    u32 m = m_mask[sz], msb = m_msb[sz], x = (m68k.sr & FX) != 0, c = 0, ov = 0;
    v &= m;
    if (cnt == 0) c = type == 2 ? x : 0;
    for (u32 i = 0; i < cnt; i++) {
        u32 out;
        if (left) {
            out = (v & msb) != 0;
            v = (v << 1) & m;
            if (type == 2) v |= x;
            else if (type == 3) v |= out;
            if (type == 0 && ((v & msb) != 0) != (out != 0)) ov = 1;
        } else {
            u32 sign = v & msb;
            out = v & 1u;
            v >>= 1;
            if (type == 0) v |= sign;
            else if (type == 2 && x) v |= msb;
            else if (type == 3 && out) v |= msb;
        }
        c = out;
        if (type != 3) x = out;
    }
    flags(v, sz, c, ov, 0, 0);
    if (type != 3 && cnt) m68k.sr = (u16)((m68k.sr & ~FX) | (x ? FX : 0u));
    return v;
}

void m68k_reset(void)
{
    for (int i = 0; i < 8; i++) m68k.d[i] = m68k.a[i] = 0;
    m68k.sr = SR_S | 0x0700u;
    m68k.other_sp = 0;
    m68k.a[7] = m_rd(0, 4);
    m68k.pc = m_rd(4, 4);
    m68k.stopped = 0;
    m68k.ipl = 0;
    m68k.cyc = 0;
}

void m68k_set_ipl(int level) { m68k.ipl = (u8)level; }

static void execute(u32 op);
void m68k_exec(u32 op) { execute(op); }

static void execute(u32 op)
{
    switch (op >> 12) {
    case 0: op_g0(op); break;
    case 1: case 2: case 3: op_move(op); break;
    case 4: op_g4(op); break;
    case 5: op_g5(op); break;
    case 6: op_g6(op); break;
    case 7:
        m68k.d[(op >> 9) & 7u] = m_sext(op & 0xffu, 0);
        set_nz(m68k.d[(op >> 9) & 7u], 2);
        break;
    case 8: op_g8(op); break;
    case 9: case 13: op_g9d(op); break;
    case 11: op_gb(op); break;
    case 12: op_gc(op); break;
    case 14: op_ge(op); break;
    default: m68k.pc -= 2; exception(op >> 12 == 10 ? 10 : 11); break;
    }
}

/* the idle loop's template: one pass from its head back to it (see the top) */
enum { K_READ, K_CREAD, K_SAME, K_COUNT, K_STORE, K_FWD };
/* why a pass was not taken: counted, and the first ones logged */
enum { W_LOG, W_LONG, W_IPL, W_REGS, W_SHAPE, W_CODE, W_RMW, W_STORE, W_READ, W_N };
static const char *const g_why_name[W_N] = {"over 64 accesses or an SCSP write", "over 16384 clocks", "interrupt lines moved", "registers differ at the head",
                                            "the two passes differ in their accesses", "too much code or a write on it", "a read-modify-write that is no counter",
                                            "a store that changes or is touched", "a read that differs"};
static u32 g_why[W_N], g_why_logged;
typedef struct {
    u32 head, d[8], a[8], other_sp, len, n, lo, hi, last;
    u16 sr;
    u8 ipl;
    int ok, fails;
    Acc acc[ACC_MAX];
    u8 kind[ACC_MAX];
    s32 step[ACC_MAX];
    u8 code[4096];
} Tmpl;
static Tmpl g_t;
static int g_tstate;                  /* 0, or recording pass 1 or 2 of a template */
static Acc g_la[ACC_MAX], g_lb[ACC_MAX];
static u32 g_na, g_lena, g_tc0, g_pmin, g_pmax, g_arrivals, g_built, g_skips;
static struct { u32 pc, until; } g_bad[8];
static u32 g_bad_i;

static int head_same(void)
{
    return m68k.sr == g_t.sr && m68k.other_sp == g_t.other_sp && !memcmp(g_t.d, m68k.d, sizeof g_t.d) && !memcmp(g_t.a, m68k.a, sizeof g_t.a);
}

static int is_bad(u32 pc)
{
    for (u32 i = 0; i < 8u; i++)
        if (g_bad[i].pc == pc && (s32)(g_bad[i].until - g_arrivals) > 0) return 1;
    return 0;
}

static void rec_stop(int bad)
{
    if (bad - 1 >= 0 && bad - 1 < W_N) {
        g_why[bad - 1]++;
        if (++g_why_logged <= 16u) port_log("m68k: loop at %06x not taken: %s (%u accesses)\n", g_t.head, g_why_name[bad - 1], g_logn);
    }
    if (bad) g_bad[g_bad_i].pc = g_t.head, g_bad[g_bad_i].until = g_arrivals + 4096u, g_bad_i = (g_bad_i + 1u) & 7u;
    g_tstate = 0, g_log = NULL;
}

static void rec_start(u32 pc)
{
    g_t.head = pc, g_t.sr = m68k.sr, g_t.other_sp = m68k.other_sp, g_t.ipl = m68k.ipl, g_t.ok = 0;
    memcpy(g_t.d, m68k.d, sizeof g_t.d), memcpy(g_t.a, m68k.a, sizeof g_t.a);
    g_tstate = 1, g_log = g_la, g_logn = 0, g_logbad = 0, g_tc0 = m68k.cyc, g_pmin = g_pmax = pc;
}

static int overlaps(const Acc *x, const Acc *y) { return x->a < y->a + y->sz && y->a < x->a + x->sz; }

/* a store the pass may read back: every other access to its bytes is a read of the same word, after it of the value stored */
static int fwd_ok(const Acc *b, u32 n, u32 i)
{
    for (u32 k = 0; k < n; k++)
        if (k != i && overlaps(b + k, b + i) && (b[k].wr || b[k].a != b[i].a || b[k].sz != b[i].sz || (k > i && b[k].v != b[i].v))) return 0;
    return 1;
}

/* only accesses i and j (j may be i) touch e's bytes in pass b of n */
static int alone(const Acc *b, u32 n, u32 i, u32 j)
{
    for (u32 k = 0; k < n; k++)
        if (k != i && k != j && overlaps(b + k, b + i)) return 0;
    return 1;
}

/* two passes recorded: the template, if they are one idle pass done twice */
static void build(u32 lenb)
{
    const Acc *A = g_la, *B = g_lb;
    u32 n = g_logn, lo = g_pmin, hi = g_pmax + 16u;
    int why = W_SHAPE + 1;
    if (g_na != n || g_lena != lenb || !lenb) goto bad;
    why = W_CODE + 1;
    if (hi - lo > sizeof g_t.code || hi > 0x80000u) goto bad;
    memset(g_t.kind, 0, sizeof g_t.kind);
    why = W_SHAPE + 1;
    for (u32 i = 0; i < n; i++)
        if (A[i].pc != B[i].pc || A[i].a != B[i].a || A[i].sz != B[i].sz || A[i].wr != B[i].wr) goto bad;
    for (u32 i = 0; i < n; i++) {
        u32 m = B[i].sz == 1 ? 0xffu : B[i].sz == 2 ? 0xffffu : 0xffffffffu, msb = m ^ (m >> 1);
        if (!B[i].wr) continue;
        why = W_CODE + 1;
        if (B[i].a < hi && lo < B[i].a + B[i].sz) goto bad; /* on the loop's own code */
        why = W_RMW + 1;
        if (i && !B[i - 1].wr && B[i - 1].pc == B[i].pc && B[i - 1].a == B[i].a && B[i - 1].sz == B[i].sz) { /* one instruction's read and write */
            u32 da = (A[i].v - A[i - 1].v) & m, db = (B[i].v - B[i - 1].v) & m;
            if (!da && !db) {
                g_t.kind[i] = K_SAME; /* its read is checked as any other */
            } else if (da == db && alone(B, n, i, i - 1) && B[i - 1].v == A[i].v && (B[i - 1].v & msb) == (B[i].v & msb) && B[i].v) {
                g_t.kind[i - 1] = K_CREAD, g_t.kind[i] = K_COUNT;
                g_t.step[i] = (db & msb) ? -(s32)((m - db + 1u) & 0x7fffffffu) : (s32)db;
            } else {
                goto bad;
            }
        } else if (A[i].v == B[i].v && fwd_ok(B, n, i)) {
            g_t.kind[i] = K_STORE;
            for (u32 k = i + 1; k < n; k++)
                if (overlaps(B + k, B + i)) g_t.kind[k] = K_FWD; /* reads back what the pass stored */
        } else {
            why = W_STORE + 1;
            goto bad;
        }
    }
    why = W_READ + 1;
    for (u32 i = 0; i < n; i++)
        if (!B[i].wr && g_t.kind[i] == K_READ && A[i].v != B[i].v) goto bad;
    memcpy(g_t.acc, B, n * sizeof *B);
    memcpy(g_t.code, sat_sound_ram_bytes + lo, hi - lo);
    g_t.n = n, g_t.len = lenb, g_t.lo = lo, g_t.hi = hi, g_t.ok = 1, g_t.fails = 0, g_t.last = g_arrivals;
    if (++g_built <= 8u) port_log("m68k: idle loop at %06x: %u clocks a pass, %u accesses, code %05x-%05x\n", g_t.head, lenb, n, lo, hi);
    rec_stop(0);
    return;
bad:
    rec_stop(why);
}

/* landed on the template's head: count the whole passes that fit before the run ends */
static void try_skip(u32 start, u32 cycles)
{
    u32 used = m68k.cyc - start, lvl = m68k.ipl, k;
    g_t.last = g_arrivals;
    if (used >= cycles || lvl != g_t.ipl || (lvl && (lvl == 7u || lvl > ((m68k.sr >> 8) & 7u))) || !head_same()) goto fail;
    k = (cycles - used - 1u) / g_t.len;
    if (!k) return;
    if (memcmp(sat_sound_ram_bytes + g_t.lo, g_t.code, g_t.hi - g_t.lo)) goto fail;
    for (u32 i = 0; i < g_t.n; i++) {
        const Acc *e = g_t.acc + i;
        if (g_t.kind[i] == K_READ && !e->wr) {
            if (sat_snd_rd(e->a, e->sz) != e->v) goto fail;
        } else if (g_t.kind[i] == K_COUNT) {
            u32 m = e->sz == 1 ? 0xffu : e->sz == 2 ? 0xffffu : 0xffffffffu, msb = m ^ (m >> 1), v = sat_snd_rd(e->a, e->sz), room;
            s32 d = g_t.step[i];
            if ((v & msb) != (e->v & msb)) goto fail;
            if (d > 0) {
                u32 end = (e->v & msb) ? m : msb - 1u;
                room = (end - v) / (u32)d;
            } else {
                u32 beg = (e->v & msb) ? msb : 1u;
                if (v < beg) goto fail;
                room = (v - beg) / (u32)(-d);
            }
            if (room < k) k = room;
        }
    }
    if (!k) return;
    for (u32 i = 0; i < g_t.n; i++) {
        const Acc *e = g_t.acc + i;
        if (g_t.kind[i] == K_COUNT) sat_snd_wr(e->a, e->sz, sat_snd_rd(e->a, e->sz) + k * (u32)g_t.step[i]);
        else if (g_t.kind[i] == K_STORE) sat_snd_wr(e->a, e->sz, e->v);
    }
    m68k.cyc += k * g_t.len;
    g_idle_cyc += (unsigned long long)k * g_t.len;
    g_t.fails = 0, g_skips++;
    return;
fail:
    if (++g_t.fails > 1024) g_t.ok = 0; /* the game has moved on: record again */
}

static void opts(void)
{
    char v[260];
    size_t n = 0;
    g_idle = !(getenv_s(&n, v, sizeof v, "DP_M68K_IDLE") == 0 && n > 1 && v[0] == '0');
    if (getenv_s(&n, v, sizeof v, "DP_M68K_PCS") == 0 && n > 1) {
        g_rec = (u8 *)calloc(0x40000u, 1);
        g_rec_cyc = (u32 *)calloc(0x40000u, sizeof(u32));
        strncpy_s(g_rec_path, sizeof g_rec_path, v, _TRUNCATE);
    }
    port_log("m68k: idle-loop skip %s%s%s\n", g_idle ? "on" : "off (DP_M68K_IDLE=0)", g_rec ? "; recording executed addresses to " : "", g_rec ? g_rec_path : "");
    g_native = sat_m68k_native.n && !g_rec && !(getenv_s(&n, v, sizeof v, "DP_M68K_NATIVE") == 0 && n > 1 && v[0] == '0');
    if (g_native) {
        g_nat_ix = (u32 *)calloc(0x40000u, sizeof(u32));
        if (!g_nat_ix) g_native = 0;
        for (u32 i = sat_m68k_native.n; g_native && i-- > 0;)
            if (sat_m68k_native.e[i].pc < 0x80000u) g_nat_ix[sat_m68k_native.e[i].pc >> 1] = i + 1u; /* the first of a pc's entries */
    }
    port_log("m68k: %u translated blocks%s\n", sat_m68k_native.n,
             !sat_m68k_native.n ? " (the game has none): the interpreter runs" : g_native ? " run where they cover the code" : g_rec ? ", off while recording: the interpreter runs" : ", off (DP_M68K_NATIVE=0): the interpreter runs");
}

u32 m68k_run(u32 cycles)
{
    u32 start = m68k.cyc, last_at = 0xffffffffu;
    if (g_idle < 0) opts();
    m68k_rs = start, m68k_rc = cycles;
    while (m68k.cyc - start < cycles) {
        u32 lvl = m68k.ipl;
        if (lvl && (lvl == 7 || lvl > (u32)((m68k.sr >> 8) & 7u))) {
            u32 old = m68k.sr;
            if (g_tstate) rec_stop(0);
            m68k.stopped = 0;
            set_sr((old | SR_S) & ~0x8000u);
            m_push32(m68k.pc);
            m68k.a[7] -= 2;
            m_wr(m68k.a[7], 2, old);
            m68k.sr = (u16)((m68k.sr & ~0x0700u) | (lvl << 8));
            m68k.pc = m_rd((24u + lvl) * 4u, 4);
            m68k.cyc += 44;
            continue;
        }
        if (m68k.stopped) {
            m68k.cyc = start + cycles;
            break;
        }
        {
            u32 at = m68k.pc, c0 = m68k.cyc;
            int ran = 0;
            if (g_native && !g_tstate && at < 0x80000u && g_nat_ix[at >> 1]) {
                const M68kNativeEntry *e = sat_m68k_native.e + g_nat_ix[at >> 1] - 1u, *end = sat_m68k_native.e + sat_m68k_native.n;
                for (; !ran && e < end && e->pc == at; e++) ran = e->fn();
                m68k_blk_len = 0;
                if (ran) g_nat_cyc += m68k.cyc - c0;
            }
            if (!ran) {
                if (g_rec && at < 0x80000u) {
                    u32 d = at - last_at;
                    g_rec[at >> 1] |= (u8)(1u | (last_at == 0xffffffffu || d - 2u > 8u ? 2u : 0u));
                }
                if (g_tstate) {
                    g_cur_pc = at;
                    if (at < g_pmin) g_pmin = at;
                    if (at > g_pmax) g_pmax = at;
                }
                execute(m_fetch());
                if (g_rec && at < 0x80000u) g_rec_cyc[at >> 1] += m68k.cyc - c0, last_at = at;
            }
            if (g_tstate) { /* recording a pass */
                if (g_logbad || m68k.cyc - g_tc0 > 16384u || m68k.ipl != g_t.ipl) {
                    rec_stop(g_logbad ? W_LOG + 1 : m68k.ipl != g_t.ipl ? W_IPL + 1 : W_LONG + 1);
                } else if (m68k.pc == g_t.head) {
                    if (!head_same()) rec_stop(W_REGS + 1);
                    else if (g_tstate == 1) g_na = g_logn, g_lena = m68k.cyc - g_tc0, g_tstate = 2, g_log = g_lb, g_logn = 0, g_tc0 = m68k.cyc;
                    else build(m68k.cyc - g_tc0);
                }
            } else if (m68k.pc <= at && g_idle) { /* a jump back: the head of a loop */
                g_arrivals++;
                if (g_t.ok && m68k.pc == g_t.head) try_skip(start, cycles);
                else if (g_t.ok && g_arrivals - g_t.last > 65536u) g_t.ok = 0; /* its loop no longer runs */
                else if (!g_t.ok && !is_bad(m68k.pc)) rec_start(m68k.pc);
            }
        }
    }
    if (g_tstate) rec_stop(0); /* a pass is recorded within one run */
    g_all_cyc += m68k.cyc - start;
    return m68k.cyc - start;
}

/* at exit: the clocks the skip saved; with the recorder, its files and the addresses that took the most clocks */
void m68k_report(void)
{
    port_log("m68k: %llu clocks run, %llu of them (%.1f %%) skipped as idle loops (%u skips, %u loops recorded), %llu (%.1f %%) in translated blocks\n", g_all_cyc,
             g_idle_cyc, g_all_cyc ? 100.0 * (double)g_idle_cyc / (double)g_all_cyc : 0.0, g_skips, g_built, g_nat_cyc,
             g_all_cyc ? 100.0 * (double)g_nat_cyc / (double)g_all_cyc : 0.0);
    for (u32 i = 0; i < W_N; i++)
        if (g_why[i]) port_log("m68k:   loops not taken, %s: %u\n", g_why_name[i], g_why[i]);
    if (g_rec) {
        char path[300];
        FILE *f;
        u32 top[16] = {0}, n = 0;
        unsigned long long sum = 0;
        sprintf_s(path, sizeof path, "%s.pcs", g_rec_path);
        if (!fopen_s(&f, path, "wb")) fwrite(g_rec, 1, 0x40000u, f), fclose(f);
        sprintf_s(path, sizeof path, "%s.ram", g_rec_path);
        if (!fopen_s(&f, path, "wb")) fwrite(sat_sound_ram_bytes, 1, 0x80000u, f), fclose(f);
        for (u32 i = 0; i < 0x40000u; i++) {
            sum += g_rec_cyc[i];
            n += g_rec[i] & 1u;
            for (u32 k = 0; k < 16u; k++)
                if (g_rec_cyc[i] > g_rec_cyc[top[k]]) {
                    memmove(top + k + 1, top + k, (15u - k) * sizeof top[0]);
                    top[k] = i;
                    break;
                }
        }
        port_log("m68k: recorder: %u instruction addresses executed, %llu clocks interpreted; the most:\n", n, sum);
        for (u32 k = 0; k < 16u && g_rec_cyc[top[k]]; k++)
            port_log("m68k:   %06x  %5.1f %%  op %04x\n", top[k] * 2u, 100.0 * (double)g_rec_cyc[top[k]] / (double)(sum ? sum : 1), sat_snd_rd(top[k] * 2u, 2));
    }
}
