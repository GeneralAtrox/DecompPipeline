/* Runner-only interface to the runtime. Decompiled code must never include this file. */
#ifndef TC_RT_INTERNAL_H
#define TC_RT_INTERNAL_H

#include <setjmp.h>
#include <stdio.h>
#include "tc_rt.h"

#define TCRT_RAM_BASE 0x8c000000u
#define TCRT_RAM_SIZE 0x01000000u
#define TCRT_VALID_LO 0x8c010000u /* the image's start: inputs, pokes and the stricter judge's reach begin here */
/* Main RAM's first byte: an access of the C from here on is memory, the system area below the image included (BIOS
 * syscall vectors, the console's stack under 8c00f400), as in the oracle (TcBase.MEM_LO). It reads 0 unless written. */
#define TCRT_MEM_LO TCRT_RAM_BASE

/* vectors.txt header line S (TcSq: a function sending a state pointer's store queue): the store-queue window
 * 0xe0000000..0xe3ffffff folds onto RAM too, its four views of the 16 MB, as in the port (port.h GUEST_SQ_BASE). */
extern int tcrt_sq_window;
/* header line w (TcBase.CE_WINDOW): a Windows CE program at its image base, its process window
 * 0x00010000..0x00ffffff folded onto RAM (address | 0x8c000000), as the oracle folds it */
extern int tcrt_ce_window;
extern char tcrt_sq_line[1024]; /* the line (runner.c): "S N" then per callee register "target reg lo hi" (xemu) */
void tcrt_set_sq_window(void);

/* Main RAM is also visible at 0x0c... (P0); with the MMU off it is the same bytes. Every access and call target is
 * folded to its 0x8c... form, exactly as the oracle does (TcBase.fold: P0, and the window after a line S). */
static inline u32 tcrt_fold(u32 a)
{
    if (tcrt_sq_window && a - 0xe0000000u < 0x04000000u) return 0x8c000000u | (a & 0x00ffffffu);
    if (tcrt_ce_window && a - 0x00010000u < 0x00ff0000u) return 0x8c000000u | a;
    return (a >= 0x0c000000u && a < 0x0d000000u) ? (a | 0x80000000u) : a;
}
#define TCRT_STACK_LO 0x8cff0000u
/* Area 5 (external devices, physical 0x14000000..0x17ffffff in every P0..P3 view): on a retail Dreamcast nothing
 * answers there and a read returns 0 (Flycast, the project's reference: sh4_mem.cpp ReadMem_extdev_T, mapped by
 * map_area5 for each of the 8 mirrors below P4). Served only for a function whose listed hardware ops say so
 * (TcHw "read area5", vectors.txt header line y): Power Stone 2 8c0454a0 indexes a table with its own r15. */
static inline int tcrt_area5(u32 a, u32 size)
{
    u32 z = a + size - 1u;
    return a < 0xe0000000u && z >= a && (a & 0x1c000000u) == 0x14000000u && (z & 0x1c000000u) == 0x14000000u
           && (a ^ z) < 0x04000000u;
}
/* PVR video memory in the P2 view (0xa5000000..0xa57fffff): served only for a function whose listed hardware ops say
 * so (TcHw "read vram", vectors.txt header line v). The word at a 4-aligned A is the same function as TcBase.vramWord. */
static inline int tcrt_vram(u32 a, u32 size) { return a >= 0xa5000000u && size <= 0x00800000u && a - 0xa5000000u <= 0x00800000u - size; }
static inline u32 tcrt_vram_word(u32 a) { return ((a >> 2) & 0x1fffffu) * 0x9e3779b1u + 0x7f4a7c15u; }
/* P4 operand-cache address array (tc_p4.c): stores there are logged and compared, not faults */
#define TCRT_P4_OCA_LO 0xf4000000u
#define TCRT_P4_OCA_HI 0xf5000000u
/* QACR0/1, the store queues' area registers (Spawn 8c05fec2 sets them before its sends): logged the same way; the
 * window still folds onto RAM (tcrt_fold), as in the port */
#define TCRT_P4_QACR_LO 0xff000038u
#define TCRT_P4_QACR_HI 0xff000040u
int tcrt_hw_logged(u32 a, u32 size);           /* header line h: a store into the register blocks (tc_p4.c) */
int tcrt_hw_load(u32 a, u32 size, u32 *v);     /* 1: a load from them, *v its bytes (header line h) */
void tcrt_set_hw_store(void);                  /* header line h: the register blocks are storage (TcHw.derive) */
void tcrt_set_vbr_state(void);                 /* header line B: VBR is state (TcHw) */
void tcrt_report_vbr(FILE *out);               /* line VB: VBR at exit, only after a line B */
/* A load from the operand-cache address array reads 0 (an empty cache's tags, as the oracle's: TcFold.getChunk) */
static inline int tcrt_p4_oca(u32 a, u32 size) { return a >= TCRT_P4_OCA_LO && a <= TCRT_P4_OCA_HI - size; }
static inline int tcrt_p4_logged(u32 a, u32 size)
{
    return (a >= TCRT_P4_OCA_LO && a <= TCRT_P4_OCA_HI - size) || (a >= TCRT_P4_QACR_LO && a <= TCRT_P4_QACR_HI - size)
           || tcrt_hw_logged(a, size);
}
#define TCRT_SP 0x8cffe000u
#define TCRT_RETS 1024 /* scripted call results per vector at most (line C; TcOracle.RETS, 256 unless core/oracle_limits lists more); a later call returns 0 */

int tcrt_init(const char *image, const char *code_ranges, const char *fsca_table);
void tcrt_reset(void);
int tcrt_done(void); /* the runner's exit code at the end of the run (tc_reset.h) */
void tcrt_set_fpscr(u32 fpscr);          /* FPSCR at entry (vectors.txt line P): its RM sets MXCSR.RC at reset */
void tcrt_poke(u32 addr, const u8 *data, u32 len);
void tcrt_set_xf(const u32 bits[16]);
void tcrt_set_fh(const u32 bits[4]);     /* fr12..fr15 at entry (vectors.txt line H) */
void tcrt_report_fh(FILE *out);          /* fr12..fr15 at exit (line FH): only for vectors with an H line */
void tcrt_set_gs(const u32 bits[7]);     /* r8..r14 at entry (line G) */
void tcrt_report_gs(FILE *out);          /* r8..r14 at exit (line GH): only for vectors with a G line */
void tcrt_set_sr(u32 imask);            /* line I: SR at entry, MD=1 and this interrupt mask (TcSr) */
void tcrt_report_sr(FILE *out);         /* line IM: the interrupt mask at exit, only after a line I */
void tcrt_add_hw(u32 reg, u32 value);   /* header line Y: a listed hardware register and its value (TcHw) */
void tcrt_set_gbr_state(void);          /* header line Z: GBR is state (TcHw) */
void tcrt_set_run_flag(u32 word, u32 callee, u32 n); /* header line f: callee's Nth call clears word (TcCalls) */
void tcrt_set_run_bits(u32 bits); /* line f's settable form: that call sets bits in the word (tc_flag.h) */
void tcrt_report_gbr(FILE *out);        /* line GB: GBR at exit, only after a line Z */
void tcrt_set_low(const u32 bits[4]);    /* r0..r3 at entry (line L) */
void tcrt_set_ro(const u32 r4_7[4]);     /* r4..r7 at entry (line R): sh4_r(4..7) until a call (TcOut) */
void tcrt_set_ro_mask(u32 mask);        /* header line O: r(4+k) compared at exit for bit k (TcOut) */
void tcrt_report_ro(FILE *out);         /* line RO: r4..r7 at exit, only after a line O */
void tcrt_set_t_export(void);          /* header line t: T compared at exit (TcTflag) */
void tcrt_report_t(FILE *out);         /* line RT: T at exit, only after a line t */
void tcrt_set_vram(void);              /* header line v: video memory window reads (TcHw "read vram") */
void tcrt_set_area5(void);             /* header line y: area-5 reads return 0 (TcHw "read area5") */
u32 tcrt_low(int index);                 /* for the generated thunk: a parameter in r0..r3 */
void tcrt_set_retx(u32 value);           /* for the generated thunk: the extra result word (line RETX) */
void tcrt_set_call_returns(const u32 rets[TCRT_RETS]);
#define TCRT_LIVE_SET 64 /* a K line's set at most: TcLive's 4 constants, or a branch sled's slots (TcSledRun, TcSled.MAX_SLOTS) */
void tcrt_add_live(u32 target, u32 reg, u32 n, const u32 d[TCRT_LIVE_SET]); /* header line K: a callee changing rN (TcLive, TcOut) */
void tcrt_set_cap(u32 calls); /* line c: the vector ends after this many calls (tc_cap.h, TcCap) */
void tcrt_set_draws(const u32 draws[16]); /* line A: the vector's draws for the K callees' deltas */
void tcrt_report(FILE *out, u32 r0, u32 fr0_bits);
int tcrt_reimage(const char *image); /* tc_onestart.h: the second image's pass in the same start (argc 9) */
/* tc_halt (TcExit), tc_spin (TcSpin): longjmp here; the runner sets it before each vector. tcrt_halted: the vector
 * halted (1: HALT, 2: HALT SPIN, 3: HALT CAP, tc_cap.h). */
extern jmp_buf tcrt_halt_jmp;
extern int tcrt_halted;

/* tc_fpu.c: the FPU registers (fr0..fr15, xf0..xf15 = XMTRX, the FPSCR mode bits FR, SZ, PR). */
void tcrt_fpu_reset(void);
void tcrt_set_fq(const u32 bits[16]);    /* fr0..fr15 at entry (line Q): the whole FPU is state (meta fpu_state) */
int tcrt_fpu_state(void);                /* line Q was given */
void tcrt_fpu_result(u32 bits);          /* a mocked call's result, in fr0 as in r0 */
void tcrt_fpu_log(u32 *rec, const TcArgs *args); /* call log fields 5..12, 21..24 and, with line Q, 36..56 */
void tcrt_report_xf(FILE *out);          /* line XF */
void tcrt_report_fq(FILE *out);          /* fr0..fr15 and the mode word at exit (line QH): only with line Q */
void tcrt_set_fpscr_state(u32 fpscr);    /* line N: the vector's entry FPSCR, FPSCR is state (TcFpscr) */
int tcrt_fpu_pr(void);                   /* FPSCR.PR now (the pair helpers: double or single, as the SH-4) */
void tcrt_fpscr_call(void);              /* a call: FPSCR there (line FC) */
void tcrt_report_fpscr(FILE *out);       /* lines FS and FC: only after a line N */

/* tc_strict.h (included by tc_rt.c): the stricter judge's vectors.txt lines J and U (header), N and W (per
 * vector, after tcrt_reset, which forgets them), and its report (CS lines). */
void tcrt_strict_line(const char *line);
void tcrt_strict_reset(void);
int tcrt_strict_flags(void);
void tcrt_strict_report(FILE *out);
void tcrt_fpu_scratch(int i, u32 bits); /* mock_junk: fri (1..11) after a mocked call (tc_fpu.c) */
u32 tcrt_fr_bits(int index);             /* fr0..fr15 as bits (the exit frame, XR) */

/* tc_p4.c: stores to the P4 operand-cache address array and QACR0/1, reported as W lines. */
int tcrt_p4_store(u32 addr, u32 value, u32 size); /* 1: addr is one of them (the store is logged) */
void tcrt_p4_reset(void);
void tcrt_p4_report(FILE *out);

#endif
