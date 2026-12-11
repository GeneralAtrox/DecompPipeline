/* Readable-C runtime: stores to the P4 operand-cache address array (0xF4000000..0xF4FFFFFF) and to QACR0/1
 * (0xFF000038..0xFF00003F, in a page kept the same way), as runtime/tc_p4.c
 * logs them for raw C (that file is linked here too: the log, its limits and its W lines are the same code).
 *
 * Raw C stores through wr8/wr16/wr32 (rd_mem.c checks the range). Readable C stores through a pointer: the array is
 * kept reserved and inaccessible, so the store faults; the handler (rd_veh.c) asks rd_p4_fault, which decodes the
 * size of the storing instruction, opens the page and single-steps it, and rd_p4_step then logs the bytes stored and
 * closes the page again. A load faults and is not let through (the original's test run reads 0 there:
 * TcFold.getChunk; the vector differs), and so does a store by an instruction the decoder does not know: the vector then differs, it can
 * never match wrongly.
 *
 * Both pages sit at fixed addresses, so the runner links without ASLR (core/readable_check.link_flags): with it, a
 * mapped section took QACR0/1's page in 26 of 300 runs, the store then crashed the runner (test_p4_window's flake).
 * A page that cannot be had still ends the run at init, loudly, rather than as a crash on correct C.
 */
#include <stdio.h>
#include <string.h>
#include <windows.h>
#include "rd_internal.h"

static int g_mapped, g_qacr;
static u32 g_addr, g_size; /* the store being single-stepped (g_size 0: none) */

int rd_p4_init(void)
{
    void *want = (void *)(uintptr_t)TCRT_P4_OCA_LO;
    g_mapped = VirtualAlloc(want, TCRT_P4_OCA_HI - TCRT_P4_OCA_LO, MEM_RESERVE | MEM_COMMIT, PAGE_NOACCESS) == want;
    if (!g_mapped)
        fprintf(stderr, "runner: cannot map the P4 operand-cache array at %08x (error %lu)\n", TCRT_P4_OCA_LO,
                GetLastError());
    want = (void *)(uintptr_t)(TCRT_P4_QACR_LO & ~0xffffu);
    g_qacr = VirtualAlloc(want, 0x10000, MEM_RESERVE | MEM_COMMIT, PAGE_NOACCESS) == want;
    if (!g_qacr)
        fprintf(stderr, "runner: cannot map QACR0/1's page at %08x (error %lu)\n", TCRT_P4_QACR_LO & ~0xffffu,
                GetLastError());
    return g_mapped && g_qacr;
}

/* Bytes of a ModRM memory operand after the opcode byte (the ModRM byte, a SIB byte, the displacement). */
static u32 modrm_len(const u8 *m)
{
    u32 mod = m[0] >> 6, rm = m[0] & 7u, n = 1;
    if (rm == 4) n++; /* SIB */
    if (mod == 1) n += 1;
    else if (mod == 2 || (mod == 0 && rm == 5) || (mod == 0 && rm == 4 && (m[1] & 7u) == 5)) n += 4;
    return n;
}

/* An immediate AND with 0 or OR with all ones (0x80/0x81/0x83 /4 or /1): its result does not depend on the old
 * contents, so it is a store. MSVC /O1 stores a zero as `and DWORD PTR [eax+1448], 0` (TC 8c058dca: before batch 22
 * the decoder did not know it and the run crashed). */
static u32 const_rmw(const u8 *p, int opsize)
{
    u32 reg = (p[1] >> 3) & 7u, width = p[0] == 0x80 ? 1u : (opsize ? 2u : 4u);
    if ((p[1] >> 6) == 3 || (reg != 4 && reg != 1)) return 0;
    const u8 *imm = p + 1 + modrm_len(p + 1);
    u32 v = 0, n = p[0] == 0x81 ? width : 1u;
    memcpy(&v, imm, n);
    u32 all = n == 1 ? 0xffu : (n == 2 ? 0xffffu : 0xffffffffu);
    return (reg == 4 && v == 0) || (reg == 1 && v == all) ? width : 0;
}

/* Bytes stored by the instruction at p, or 0 when it is not a plain store the decoder knows. */
static u32 store_size(const u8 *p)
{
    int opsize = 0, rep = 0;
    for (;; p++) {
        if (*p == 0x66) opsize = 1;
        else if (*p == 0xf3 || *p == 0xf2) rep = *p;
        else if (*p == 0x26 || *p == 0x2e || *p == 0x36 || *p == 0x3e || *p == 0x64 || *p == 0x65) continue;
        else break;
    }
    u8 reg = (u8)((p[1] >> 3) & 7);
    switch (p[0]) {
    case 0x88: return 1;                         /* mov r/m8, r8 */
    case 0xc6: return reg == 0 ? 1 : 0;          /* mov r/m8, imm8 */
    case 0x89: return opsize ? 2 : 4;            /* mov r/m, r */
    case 0xc7: return reg == 0 ? (opsize ? 2u : 4u) : 0; /* mov r/m, imm */
    case 0xa2: return 1;                         /* mov moffs8, al: a constant address (QACR0/1) */
    case 0xa3: return opsize ? 2 : 4;            /* mov moffs, eax */
    case 0x80: case 0x81: case 0x83: return const_rmw(p, opsize); /* and 0 / or -1 */
    case 0xd9: return (reg == 2 || reg == 3) ? 4 : 0;    /* fst / fstp m32 */
    case 0xaa: return rep ? 0 : 1;               /* stosb (one at a time only) */
    case 0xab: return rep ? 0 : (opsize ? 2u : 4u);
    case 0x0f:
        if (p[1] == 0x11) return rep == 0xf3 ? 4 : 0; /* movss m32, xmm */
        if (p[1] == 0x7e && opsize) return 4;         /* movd m32, xmm */
        return 0;
    default: return 0;
    }
}

static void protect(u32 addr, DWORD prot)
{
    DWORD old;
    VirtualProtect((void *)(uintptr_t)(addr & ~(RD_PAGE - 1)), RD_PAGE, prot, &old);
}

int rd_p4_fault(u32 addr, int is_write, void *context)
{
    CONTEXT *c = (CONTEXT *)context;
    if (!is_write || g_size || !tcrt_p4_logged(addr, 1)) return 0;
    if (!(addr >= TCRT_P4_OCA_LO && addr < TCRT_P4_OCA_HI ? g_mapped : g_qacr)) return 0;
    u32 size = store_size((const u8 *)(uintptr_t)c->Eip);
    if (!size || !tcrt_p4_logged(addr, size) || ((addr ^ (addr + size - 1)) & ~(RD_PAGE - 1))) return 0;
    g_addr = addr;
    g_size = size;
    protect(addr, PAGE_READWRITE);
    c->EFlags |= 0x100; /* trap flag: rd_p4_step after this one instruction */
    return 1;
}

int rd_p4_step(void)
{
    if (!g_size) return 0;
    u32 v = 0;
    memcpy(&v, (const void *)(uintptr_t)g_addr, g_size);
    protect(g_addr, PAGE_NOACCESS);
    tcrt_p4_store(g_addr, v, g_size);
    g_size = 0;
    return 1;
}

void rd_p4_reset(void)
{
    g_size = 0;
    tcrt_p4_reset();
}

/* A call to an unknown target: does its caller take an f32 from the x87 stack after the call? (MSVC: fstp/fld right
 * after, possibly behind the caller's stack cleanup; `return handler(x);` leaves it to the caller's caller, TC 8c01c0e8,
 * so a ret goes on one frame up.) sp: at the call's return address. A wrong guess can only make results differ. */
char rd_guess_ret(const u32 *sp, u32 ebp, uintptr_t lo, uintptr_t hi)
{
    const u8 *p = (const u8 *)(uintptr_t)*sp++;
    for (int frame = 0; frame < 2; frame++) {
        for (int k = 0; k < 8; k++) {
            if (p[0] == 0x83 && p[1] == 0xc4) { sp += (u8)p[2] / 4; p += 3; }
            else if (p[0] == 0x81 && p[1] == 0xc4) { sp += *(const u32 *)(p + 2) / 4; p += 6; }
            else if (frame == 0 && p[0] == 0x8b && p[1] == 0xe5) { sp = (const u32 *)(uintptr_t)ebp; p += 2; }
            else if (p[0] == 0x59 || p[0] == 0x5b || p[0] == 0x5d || p[0] == 0x5e || p[0] == 0x5f) { sp++; p++; }
            else if (p[0] == 0x8b && (p[1] & 0xc7) == 0x44 && p[2] == 0x24) p += 4; /* mov r32,[esp+d8]: fstp's address */
            else break;
        }
        if (p[0] == 0xd9 || p[0] == 0xdd) return 'f';
        if (p[0] != 0xc3 || *sp < lo || *sp >= hi) break;
        p = (const u8 *)(uintptr_t)*sp++;
    }
    return 'i';
}
