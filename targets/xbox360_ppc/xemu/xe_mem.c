/* xemu (Xenon): the loads and stores (Book I 3.3.2, 3.3.3, 4.6.2, 4.6.3): D-form, DS-form (ld, lwa, std), X-form
 * indexed and byte-reversed, their update forms, lmw and stmw, and the floating-point ones.
 *
 * The effective address is (rA|0) + displacement or (rA|0) + rB in 64 bits; memory is at its low word (the Xenon's
 * 32-bit addresses, as the oracle's 64-32addr language and the runtime have it), and an update form writes the whole
 * 64-bit sum to rA. Loads zero-extend, the algebraic ones sign-extend. lfs widens a single exactly (a NaN keeps its
 * fraction: TcNaN.load); stfs stores the architecture's conversion (ppc_single_bits: TcFixups); stfiwx the low word. */
#include "xe.h"

#define RD(w) ((int)((w) >> 21) & 31)
#define RA(w) ((int)((w) >> 16) & 31)
#define RB(w) ((int)((w) >> 11) & 31)

enum { LZ, LS, ST, LFS, LFD, STFS, STFD, STFIW, LBR, STBR };

typedef struct {
    u16 xo;
    u8 size, kind, update;
} Form;

/* opcode 31's loads and stores by extended opcode */
static const Form XF[] = {
    {23, 4, LZ, 0}, {55, 4, LZ, 1}, {87, 1, LZ, 0}, {119, 1, LZ, 1}, {151, 4, ST, 0}, {183, 4, ST, 1},
    {215, 1, ST, 0}, {247, 1, ST, 1}, {279, 2, LZ, 0}, {311, 2, LZ, 1}, {343, 2, LS, 0}, {375, 2, LS, 1},
    {407, 2, ST, 0}, {439, 2, ST, 1}, {341, 4, LS, 0}, {373, 4, LS, 1}, {21, 8, LZ, 0}, {53, 8, LZ, 1},
    {149, 8, ST, 0}, {181, 8, ST, 1}, {535, 4, LFS, 0}, {567, 4, LFS, 1}, {599, 8, LFD, 0}, {631, 8, LFD, 1},
    {663, 4, STFS, 0}, {695, 4, STFS, 1}, {727, 8, STFD, 0}, {759, 8, STFD, 1}, {983, 4, STFIW, 0},
    {534, 4, LBR, 0}, {790, 2, LBR, 0}, {532, 8, LBR, 0}, {662, 4, STBR, 0}, {918, 2, STBR, 0}, {660, 8, STBR, 0},
};

static u64 swap(u64 v, int size)
{
    u64 r = 0;
    for (int i = 0; i < size; i++, v >>= 8) r = r << 8 | (v & 0xff);
    return r;
}

static void mem_access(Xe *x, u32 w, Form f, u64 ea)
{
    int d = RD(w), a = RA(w);
    u32 at = (u32)ea;
    u64 v;
    if (f.update && (a == 0 || (a == d && f.kind <= LS))) xe_fail("invalid update form", x->pc, w);
    switch (f.kind) {
    case LZ: x->r[d] = xe_load(at, f.size); break;
    case LS:
        v = xe_load(at, f.size);
        x->r[d] = f.size == 2 ? (u64)(s64)(s16)(u16)v : (u64)(s64)(s32)(u32)v;
        break;
    case ST: xe_store(at, x->r[d], f.size); break;
    case LFS: x->f[d] = xe_lfs_bits((u32)xe_load(at, 4)); break;
    case LFD: x->f[d] = xe_load(at, 8); break;
    case STFS: xe_store(at, ppc_single_bits(xe_d(x->f[d])), 4); break;
    case STFD: xe_store(at, x->f[d], 8); break;
    case STFIW: xe_store(at, (u32)x->f[d], 4); break;
    case LBR: x->r[d] = swap(xe_load(at, f.size), f.size); break;
    default: xe_store(at, swap(x->r[d], f.size), f.size); break;
    }
    if (f.update) x->r[a] = ea;
}

int xe_exec_memx(Xe *x, u32 w)
{
    u32 xo = (w >> 1) & 0x3ff;
    for (u32 i = 0; i < sizeof XF / sizeof XF[0]; i++) {
        if (XF[i].xo != xo) continue;
        int a = RA(w);
        mem_access(x, w, XF[i], (a ? x->r[a] : 0) + x->r[RB(w)]);
        return 1;
    }
    return 0;
}

static void multiple(Xe *x, u32 w, int store)
{
    int a = RA(w);
    u32 at = (u32)((a ? x->r[a] : 0) + (u64)(s64)(s16)(w & 0xffffu));
    for (int r = RD(w); r < 32; r++, at += 4) {
        if (store) xe_store(at, x->r[r], 4);
        else if (r == a) xe_fail("lmw over its base register", x->pc, w);
        else x->r[r] = xe_load(at, 4);
    }
}

int xe_exec_mem(Xe *x, u32 w)
{
    static const Form D[24] = {
        {32, 4, LZ, 0}, {33, 4, LZ, 1}, {34, 1, LZ, 0}, {35, 1, LZ, 1}, {36, 4, ST, 0}, {37, 4, ST, 1},
        {38, 1, ST, 0}, {39, 1, ST, 1}, {40, 2, LZ, 0}, {41, 2, LZ, 1}, {42, 2, LS, 0}, {43, 2, LS, 1},
        {44, 2, ST, 0}, {45, 2, ST, 1}, {46, 0, 0, 0}, {47, 0, 0, 0}, {48, 4, LFS, 0}, {49, 4, LFS, 1},
        {50, 8, LFD, 0}, {51, 8, LFD, 1}, {52, 4, STFS, 0}, {53, 4, STFS, 1}, {54, 8, STFD, 0}, {55, 8, STFD, 1},
    };
    u32 op = w >> 26;
    int a = RA(w);
    u64 base = a ? x->r[a] : 0;
    if (op == 46 || op == 47) {
        multiple(x, w, op == 47);
        return 1;
    }
    if (op >= 32 && op <= 55) {
        mem_access(x, w, D[op - 32], base + (u64)(s64)(s16)(w & 0xffffu));
        return 1;
    }
    if (op == 58 || op == 62) {
        static const Form DS[5] = {{0, 8, LZ, 0}, {1, 8, LZ, 1}, {2, 4, LS, 0}, {0, 8, ST, 0}, {1, 8, ST, 1}};
        u32 k = w & 3;
        if ((op == 58 && k > 2) || (op == 62 && k > 1)) xe_fail("DS-form instruction", x->pc, w);
        mem_access(x, w, DS[op == 58 ? k : 3 + k], base + (u64)(s64)(s16)(w & 0xfffcu));
        return 1;
    }
    return 0;
}
