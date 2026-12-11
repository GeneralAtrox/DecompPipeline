/* xemu (Xenon): an independent PowerPC interpreter, the second emulator beside the oracle (x360_xemu.py).
 *
 * The oracle's expected.txt comes from Ghidra's p-code emulation with the Xenon fixups (TcOracle, TcFixups). This
 * interpreter runs the same vectors on the original machine code a second way, written from the PowerPC books and
 * the oracle's documented rules (TcOracle's entry state and mocked calls, TcFixups' 32-bit mode, NaN and single
 * results), not from Ghidra's SLEIGH. Like the Dreamcast's xemu (targets/dreamcast_sh4/xemu) it links with the
 * unchanged judge runtime in place of a translated function (it defines tc_thunk): the vectors, the mocked callees
 * (tc_call), the memory model, the write and call logs and the report are the runtime's own, so its output compares
 * with expected.txt line for line.
 *
 * An instruction it does not run (VMX, FPSCR moves, overflow forms, system ops) ends the vector through xe_fail with
 * a line "xemu: FALLBACK ..." on stderr: the driver then leaves that function to Ghidra's TcPrepare.
 *
 * Our own code, no emulator's source in it (DecompPipeline is published: no GPL code inside it). */
#ifndef XE_H
#define XE_H

#include "tc_rt.h"

#define XE_SENTINEL 0x700ff000u /* TcBase.SENTINEL: LR at entry */
#define XE_SP 0x700fe000u       /* TcBase.SP: r1 at entry */
#define XE_STACK_ARGS 0x50u     /* the Nth stack doubleword argument is at r1 + 0x50 + 8N */
#define XE_IMAGE_BASE 0x82000000u
#define XE_KEEP_ALL 0x00ffffffu /* every register of xe_keep_order zeroed after a mocked call */

typedef struct {
    u64 r[32];
    u64 f[32];       /* double bits */
    u32 v[128][4];   /* VMX128 registers, element 0 first */
    u64 lr, ctr;
    u32 cr;          /* CR0 in bits 31..28 */
    u32 ca, so, ov;  /* XER */
    u32 pc;          /* the instruction running */
    u32 npc;         /* the next one (pc + 4 unless a branch is taken) */
    int call;        /* the instruction is a call (a branch with LK = 1), taken or not: TcOracle.callAt */
    int computed;    /* ... through LR or CTR (not direct: TcOracle.clobbered zeroes every volatile) */
} Xe;

/* xe_main.c */
void xe_fail(const char *why, u32 pc, u32 word); /* ends the vector: the function falls back to Ghidra */
u32 xe_fetch(u32 pc);
int xe_mapped(u32 a, u32 size);                  /* TcBase.mapped: the four regions */

/* xe_int.c: one instruction; the opcode groups below */
void xe_exec(Xe *x, u32 w);
void xe_exec31(Xe *x, u32 w);
void xe_exec_fpu(Xe *x, u32 w);
void xe_exec_vmx(Xe *x, u32 w);
int xe_exec_mem(Xe *x, u32 w);   /* D/DS-form loads and stores: 0 when w is none */
int xe_exec_memx(Xe *x, u32 w);  /* X-form (opcode 31) loads and stores: 0 when w is none */

/* CR and record forms */
void xe_setcr(Xe *x, int field, u32 v4);
u32 xe_crbit(const Xe *x, int bit);
void xe_cr0(Xe *x, u64 result);  /* a record form: CR0 from the low word (TcFixups.mode32After) and SO */
u32 xe_carry32(int rule, u64 a, u64 b, u32 cin); /* TcFixups.carry32 */

/* memory: data reads of code bytes (a switch table) come from the image, not through the runtime's R8 */
u64 xe_load(u32 a, int size);
void xe_store(u32 a, u64 v, int size);

/* triage models (xe_model.c): an older oracle's rule in place of the current one */
extern int xe_model_ghnan, xe_model_callread;
void xe_model_parse(const char *list);
void xe_touch_reset(void);
void xe_touch(u32 a, int size);
u64 xe_callread(u32 a, u64 v);

/* FPU helpers (xe_fpu.c) */
u64 xe_lfs_bits(u32 single);     /* lfs: the double a single's bits load as (TcNaN.load for a NaN) */

static inline f64 xe_d(u64 b)
{
    union { u64 u; f64 d; } v;
    v.u = b;
    return v.d;
}

static inline u64 xe_b(f64 d)
{
    union { u64 u; f64 d; } v;
    v.d = d;
    return v.u;
}

#endif
