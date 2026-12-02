# PowerPC single-precision multiply-add without a rounding-mode change (Xbox 360 kit, 2026-11-25)

The nativiser report on Too Human (`docs/proofs/2026-11-25-nativiser-report-x360`) found `tc_ppc.c fma_single` at
51.03 ms a frame summed over threads and 2.95 ms on the game thread (MAGNUS): every `fmadds`/`fmsubs` (and the `fnm`
forms, which call them) saved, set and restored the rounding mode and tested the inexact flag around a C library `fma`.
MAGNUS numbers rank work only; the verdict against 16.67 ms comes only from the user's laptop.

## The change

`targets/xbox360_ppc/runtime/tc_rt.h` (with `TC_FMA_FUSED`, the target's setting) gives translated code an inline
`ppc_fmadds`, `ppc_fmsubs`, `ppc_fnmadds`, `ppc_fnmsubs`. When `a` and `c` are finite singles and `|b| < 2^1000`:
`p = a * c` is exact in double (24 + 24 bits, exponents in [-149, 127]); TwoSum gives `s + e == p + b` exactly; the
round-to-odd double is `s`, or its neighbour on `e`'s side when `s` is even and `e != 0`; rounding that to single is
the single rounding of the exact value (53 >= 24 + 2), the bits the general route gets from its toward-zero `fma` plus
sticky bit. Anything else (NaN, infinity, a or c not a single, huge b) calls the general route, unchanged and now
named `ppc_fmadds_slow` / `ppc_fmsubs_slow` in `tc_ppc.c`. `TC_FMA_FAST=0` puts every op on the general route (the
answer key). The full argument is the comment above the code in `tc_rt.h`.

Rounding modes: the runtime runs translated code in the host's round-to-nearest only (`mtfsf` keeps FPSCR but does not
model the rounding mode; nothing in the runtime or kit changes MXCSR around translated code; Too Human's native matrix
routine sets FTZ/DAZ only inside its own SSE block and restores it). That is the one mode compared below.

## Proof

### 1. Bit-for-bit against the general route (MAGNUS, 2 threads, below normal, 759 s)

A scratch tool (kept in the card's `.work/x360-fma/bf`, not a test) compiled the kit's `tc_ppc.c` and `tc_rt.h` at the
kit's flags (`/O1 /fp:strict /DTC_FMA_FUSED=1`) and compared, for every triple, the inline `fmadds` and `fmsubs`
with `ppc_fmadds_slow` / `ppc_fmsubs_slow` (today's code, unchanged), and on 1 triple in 16 also the `fnm` forms
and the exported out-of-line entry points. "Odd fix" counts triples where step 3 moved `s`; "two roundings would
differ" counts fast-path triples where a plain `(f32)(p + b)` would have been wrong: the sets reach the hard cases.

| set | triples | fast path | differences | odd fix taken | two roundings would differ |
|---|---|---|---|---|---|
| random bit patterns | 210,000,000 | 0.00% | 0 | 0 | 0 |
| random single bit patterns (all NaN, inf, denormal singles) | 210,000,000 | 98.83% | 0 | 163,857,686 | 18 |
| single a, c + random double b | 210,000,000 | 98.01% | 0 | 151,897,475 | 29 |
| game-like singles | 315,000,000 | 100.00% | 0 | 105,413,548 | 6 |
| 52 specials crossed (zeros, denormals, FLT/DBL limits, overflow tie, 2^1000 edge, qNaN/sNaN payloads, non-singles) | 140,608 | 10.81% | 0 | 8,487 | 459 |
| specials mixed with random | 168,000,000 | 32.90% | 0 | 40,915,038 | 379,948 |
| near single ties (built at, and below double precision around, single midpoints) | 357,000,000 | 100.00% | 0 | 146,081,817 | 56,410,898 |
| denormal single results | 210,000,000 | 100.00% | 0 | 83,506,693 | 3,710,381 |
| overflow boundary (FLT_MAX, the 2^128 - 2^103 tie) | 210,000,000 | 100.00% | 0 | 6,086,810 | 1,916,016 |
| cancellation a*c ~ -b (incl. signed zeros) | 210,000,000 | 100.00% | 0 | 0 | 0 |
| **total** | **2,100,140,608** (x2 ops) | 84.31% | **0** | | |

Rounding mode: host round-to-nearest, the only mode translated code runs in (see above).

### 2. The judge (MAGNUS, DP `x360-fma`, 2 jobs, below normal)

- The 8 functions that passed in the earlier side workspace (827bc268, 8263d428, 829ed7f8, 82d98270, 823fafc0, 829efaa8,
  82905590, 82a78630), judged on the harnesses the `x360-judge-vmx` card's workspace holds (read only: `dp_judge`
  mirrors them): **8 PASS**. Only 8263d428 calls the fmadds family (14 calls); the rest are unchanged code paths.
- The game workspace's earlier PASS functions that call the fmadds family: only **10** of the 513 do (the brief's 505
  was the PASS count, not the fmadds count): **10 PASS** (8253a818, 826a3580, 828c9a10, 8291d1f8, 8292f130, 8294b220,
  829bf250, 829f6e20, 82d471c0, 82d5abf8).
- To reach more than 30, a side workspace was set up (`x360setup.py` from the game workspace's inputs) with 48 roots
  that call the fmadds family and no vector helper (8 of them hot in the report, 40 picked at random, seed 20261125, from
  995) and prepared (2 slots, 150 s kill): 43 prepared, 4 killed at the limit, 1 refused. Judged: **42 PASS, 1
  NO_VECTORS** (82959778: 2 valid vectors), 0 FAIL.

### 3. Measurements (MAGNUS: rank only, no verdict against 16.67 ms)

Micro-benchmark (one thread, below normal, 65,536 triples a pass, the kit's flags):

| inputs | inline new | old (general route) | out-of-line new |
|---|---|---|---|
| fast-path (single a, c, b) | 11.4 ns/op | 170-185 ns/op | 13.8-16.6 ns/op |
| slow-path (a not a single) | 157-163 ns/op | 143-146 ns/op | 149-155 ns/op |

Too Human, the report card's stretch: build `nativiser-report-x360` + `x360-perf-live` (as the report) + this commit,
incremental from the golive seed with the shared runtime, the kit and the 1,260 generated files that call the fmadds
family recompiled (1,583 s, exe sha256 c176c18fc98f); no window, 2560x1600, real clock, user save, START@40 plus
auto-A to 2200, sampler 2.5 ms from blank 200, `XB_PROF_CALLS` from 845; `nativiser.py report` on gameplay 845..2200.
"Before" is the report run (exe 9eb4f85f8953), one run each, so run-to-run noise applies.

| gameplay 845..2200 | before | after |
|---|---|---|
| wall clock, ms a frame | 47.60 | 40.07 |
| "math helper on emulated hardware", game thread (critical path), ms a frame | 2.95 | 0.18 |
| "math helper on emulated hardware", summed over threads | 51.03 | 3.47 |
| fma_single (general route) attributed anywhere | 51.03 summed | 0.03 (in 8294ee60, plus ppc_fmsubs_slow 0.01) |
| game thread busy | 43.00 | 37.74 |
| thread 19 busy (82ec1178's thread) | 46.74 | 13.77 |
| 82ec1178 self | 22.62 (21.08 of it fma_single) | 3.51 |
| automation could remove, critical / summed | 11.99 / 140.34 | 9.08 / 80.01 |

The remaining "math helper" time is `ppc_single_bits` and the like, not the multiply-add.

### 4. GameCube

`targets/gamecube_ppc/runtime/tc_ppc.c` has no such pattern: its `ppc_fmadds`/`ppc_fmsubs` round twice in double
(`p = a * c; s = p + b; (f64)(f32)s`) to match the 750CL and its oracle (the GameCube target's own decision), with no
rounding-mode or flag calls, so there is nothing to change there. The Xbox 360 `fma_single` was the only
`fesetround`/`fegetround` in the repository.

## Not covered

- Non-nearest host rounding modes: the runtime never runs translated code in one; the fast path would differ there.
- The double-precision `fmadd`/`fmsub` still call the C library `fma` (no mode change): out of scope.
- The readable-C runtime links the out-of-line `ppc_fmadds` (now the fast one) and was not rebuilt or judged here.
