/* DecompPipeline GameCube PowerPC (Gekko) runtime: the ONLY interface a decompiled function may use.
 *
 * All guest pointers are u32 guest addresses (MEM1 0x80000000..0x817fffff; the uncached view 0xc0000000.. is the
 * same bytes), accessed through the rd and wr functions below. Memory is BIG endian, as on the GameCube: rd32
 * returns the word the PowerPC loads, whatever the host byte order.
 *
 * Floating point: a PowerPC float register (f0..f31) always holds a double. Use f64 for float registers and
 * f32 only for what the original rounds to single: a single-precision instruction's result (fadds, fmuls,
 * frsp, ...) is (f64)(f32)(double operation), and lfs / stfs move singles to and from memory.
 */
#ifndef TC_RT_H
#define TC_RT_H

#include <stdint.h>

typedef uint8_t u8;
typedef uint16_t u16;
typedef uint32_t u32;
typedef uint64_t u64;
typedef int8_t s8;
typedef int16_t s16;
typedef int32_t s32;
typedef int64_t s64;
typedef float f32;
typedef double f64;

/* Guest memory, big endian. */
u8 rd8(u32 addr);
u16 rd16(u32 addr);
u32 rd32(u32 addr);
u64 rd64(u32 addr);
f32 rdf32(u32 addr);                 /* lfs reads this, widened by px_lfs: a plain (f64) cast quiets a signalling NaN on x86 */
f64 rdf64(u32 addr);                 /* lfd */
void wr8(u32 addr, u8 value);
void wr16(u32 addr, u16 value);
void wr32(u32 addr, u32 value);
void wr64(u32 addr, u64 value);
void wrf32(u32 addr, f32 value);     /* stfs of a register holding a single (the usual case) */
void wrf32d(u32 addr, f64 value);    /* stfs of a register holding any double: the 750CL's store conversion */
void wrf64(u32 addr, f64 value);     /* stfd */

/* A callee-saved register's value at exit (r14..r31, f14..f31), for the strict judge's exit frame. */
void tc_xr(u32 k, u32 value);
/* MSR: the value a translated function enters with, and its value at exit when it ran mtmsr (reported "MSR" when it
   is not TC_MSR_ENTRY; TcFixups.MSR_ENTRY, translate.MSR_ENTRY). */
#define TC_MSR_ENTRY 0xB032u
void tc_xmsr(u32 value);
void tc_xrf(u32 k, f64 value);
/* A register save/restore helper entry (CodeWarrior's _savegpr_N / _restgpr_N / _savefpr_N / _restfpr_N chains,
   which move r14..r31 or f14..f31 to or from the area r11 points at): r11's value at entry (tc_inr(11u)) and r14..r31,
   f14..f31 as they were at entry. The test vector gives them (vectors.txt X); for every other function, and for any
   other register, they are 0. A restore reports what it loads with tc_xr / tc_xrf. */
u32 tc_inr(u32 k);
f64 tc_inf(u32 k);

/* Calls to other original functions (including calls through function pointers: bctrl, blrl).
 * Fill r[0..7] = r3..r10 and f[0..7] = f1..f8 exactly as the original sets them before the bl, and s[0..7] =
 * the words at r1+8, r1+12, ... r1+36 at the call (stack arguments). A call through a function pointer (a target
 * context.md does not list) is compared on the argument registers the original set since its entry or its last call
 * (after a call: its results r3 and f1), in order up to the first it did not set (r3..r10; f1..f8): fill those as
 * it leaves them, its own parameters included. Every call the original makes must be made,
 * in the same order, with the same target. A tail call (b to another function) is `return tc_call(...)`.
 * tc_call returns the callee's r3, tc_callf its f1. (The test harness's mocked callee sets both.) Where the original
 * reads both after one call, take the other from tc_lastr() (r3) or tc_lastf() (f1): the last call's result, no
 * new call. A callee returning 64 bits gives r3:r4 (high:low): read r4 with tc_lastr4(). */
typedef struct {
    u32 r[8];
    f64 f[8];
    u32 s[8];
    u32 r12[1]; /* r12, at a call to a function that reads it on entry (MWCC's __ptmf_scall): its tc_inr(12u) */
} TcArgs;

u32 tc_call(u32 target, const TcArgs *args);
f64 tc_callf(u32 target, const TcArgs *args);
u32 tc_lastr(void);  /* the last call's r3 (0 before any call) */
u32 tc_lastr4(void); /* the last call's r4: the low word of a 64-bit result r3:r4 */
f64 tc_lastf(void);  /* the last call's f1 (0 before any call) */
f64 tc_lastf2(void); /* the last call's f2: a second float result, such as a cosine beside its sine (0 in the judge) */

/* PowerPC instruction helpers, bit-exact with the reference model (the oracle). */
s32 ppc_fctiwz(f64 x);               /* fctiwz: toward zero, saturating (NaN and < -2^31 -> 0x80000000) */
s32 ppc_fctiw(f64 x);                /* fctiw: to nearest even, saturating */
u32 ppc_single_bits(f64 x);          /* the word stfs stores from a register holding x */
f64 ppc_frsp(f64 x);                 /* frsp: (f64)(f32)x */
f64 ppc_fmadds(f64 a, f64 c, f64 b); /* fmadds fD,fA,fC,fB: (f64)(f32)((a * c) + b), each step in double */
f64 ppc_fmsubs(f64 a, f64 c, f64 b); /* fmsubs: (f64)(f32)((a * c) - b) */
f64 ppc_fnmadds(f64 a, f64 c, f64 b); /* fnmadds: -(f64)(f32)((a * c) + b) */
f64 ppc_fnmsubs(f64 a, f64 c, f64 b); /* fnmsubs: -(f64)(f32)((a * c) - b) */
f64 ppc_fsel(f64 a, f64 c, f64 b);   /* fsel fD,fA,fC,fB: a >= 0.0 ? c : b (NaN a gives b) */
f64 ppc_fabs(f64 x);                 /* fabs: clears the sign bit */
f64 ppc_fnabs(f64 x);                /* fnabs: sets the sign bit */
f64 ppc_frsqrte(f64 x);              /* frsqrte: the 750CL's table estimate of 1/sqrt(x) (not the exact value) */
f64 ppc_fres(f64 x);                 /* fres: the 750CL's table estimate of 1/x */
u32 ppc_cntlzw(u32 x);               /* cntlzw: leading zeros, 32 for 0 */
u32 ppc_rlwinm(u32 s, int sh, int mb, int me);         /* rlwinm rA,rS,SH,MB,ME */
u32 ppc_rlwimi(u32 a, u32 s, int sh, int mb, int me);  /* rlwimi rA,rS,SH,MB,ME (a: rA before) */
s32 ppc_divw(s32 a, s32 b);          /* divw (0x80000000 / -1 = 0x80000000; never called with b = 0 in a test) */
u32 ppc_divwu(u32 a, u32 b);         /* divwu */
u32 ppc_mulhw(s32 a, s32 b);         /* mulhw: the high word of the 64-bit product */
u32 ppc_mulhwu(u32 a, u32 b);        /* mulhwu */

#endif
