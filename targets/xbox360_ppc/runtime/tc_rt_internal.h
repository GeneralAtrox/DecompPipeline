/* Runner-only interface to the Xbox 360 runtime. Decompiled code must never include this file.
 *
 * The guest memory map (target.json "memory", the oracle's TcBase): four regions, everything else faults.
 *   image   0x82000000..  the loaded title (image.bin from tools/xex.py, imports resolved)
 *   heap    0x40000000..0x40100000  test pointers: scratch 0x40000000..0x40001000, generator heap above it
 *   stack   0x70000000..0x70100000  r1 = 0x700fe000 at entry; writes here are not compared
 *   kernel  0x7fff0000..0x80000000  r13's processor block (0x7fff0000) and the imported kernel variables
 */
#ifndef TC_RT_INTERNAL_H
#define TC_RT_INTERNAL_H

#include <stdio.h>
#include "tc_plat.h"
#include "tc_rt.h"

#define TCRT_IMAGE_BASE 0x82000000u
#define TCRT_IMAGE_MAX 0x0e000000u
#define TCRT_HEAP_BASE 0x40000000u
#define TCRT_HEAP_SIZE 0x00100000u
#define TCRT_STACK_BASE 0x70000000u
#define TCRT_STACK_SIZE 0x00100000u
#define TCRT_KERNEL_BASE 0x7fff0000u
#define TCRT_KERNEL_SIZE 0x00010000u
#define TCRT_SP 0x700fe000u
#define TCRT_CALL_FLOATS 13

int tcrt_init(const char *image, const char *code_ranges);
void tcrt_reset(void);
void tcrt_poke(u32 addr, const u8 *data, u32 len);
void tcrt_set_call_returns(const u64 rets[16], const u64 frets[16]);
void tcrt_report(FILE *out, u64 r3, u64 f1_bits);
/* tc_strict.h (included by tc_rt.c): the stricter judge's vectors.txt lines J and U (header), N and W (per
 * vector, after tcrt_reset, which forgets them), and its report (CS lines). */
void tcrt_strict_line(const char *line);
void tcrt_strict_reset(void);
int tcrt_strict_flags(void);
void tcrt_strict_report(FILE *out);
/* The exit record (tc_exit.c): tcx_on (runner argument "exit") adds the stack writes (XW) to tcrt_report and the
 * registers (tcx_report: XS, XF, XC, XV); tcx_begin sets the entry values before each vector. */
extern int tcx_on;
void tcx_begin(const u64 r[8], const u64 f[TCRT_CALL_FLOATS], const u64 nv[18], const u64 fnv[18], u32 cr, u64 r12);
void tcx_report(FILE *out);
void tcx_seed_clear(void);
void tcx_seed_v(u32 n, const u32 *w); /* vectors.txt S: an entry vector register (TcVSeed) */
void tcx_seed_so(u32 so);              /* vectors.txt O: XER[SO] at entry */
void tcx_vreport(FILE *out);           /* VR: the caller-visible vector registers changed */

#endif
