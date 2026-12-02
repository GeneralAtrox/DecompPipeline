# The nativiser report on the Xbox 360 kit: Too Human gameplay (MAGNUS, 2026-11-25)

Measured on MAGNUS. These numbers rank work only; the verdict against 16.67 ms comes only from the user's laptop.
Numbers only: no game code. The full report stays in the game's `.work/nativiser-report/REPORT.md`.

**Build and run.** Branch `nativiser-report-x360` merged with `x360-perf-live` (helper branch, not pushed), built
incremental on MAGNUS (117 objects, 1292 s, exe sha256 9eb4f85f8953). No window, 2560x1600, real clock, user save,
START@40 plus auto-A, `--stop-at 2200`; sampler every 2.5 ms from blank 200 (29,121 samples of the game thread,
0 dropped); `XB_PROF_CALLS` from blank 845: 352,387,562 calls on 14 threads over 1,355 blanks, none lost. Stretches:
gameplay 845..2200 (47.60 ms a frame on the wall clock), menu 333..506. Report: 21 s from the saved samples.

## Known items: found or missed

| known item (x360-perf, 2026-11-24) | ground truth (this run, counted) | found | class | fix |
|---|---|---|---|---|
| a function at 29 ms/frame summed, "probable spin wait" | not run at all in gameplay: 0 calls into it or its two callers, 0 samples in its body. The 29 ms is the linker's one shared copy of the vector dot-product helper (457 objects at one address), named after the first object; 11,806 samples, 98% on threads 4-7, run by other functions (top two 3,751 and 3,623 samples) | Y, after a fix (first pass: named the wrong function) | emulated vector instruction | per-CPU native SIMD form of each emulated instruction |
| call dispatch, ~221,609 calls/tick, 28.6 ms summed, 4.49 ms game thread | 260,065 calls/blank counted; game thread 39,938 | Y | call dispatch: 4.05 ms critical, 24.30 summed, 0.101 us/call | NATIVISER_M2 T1 direct_calls + T6 call_table |
| drawing 31.15 of 55.2 ms on the game thread | kit graphics 25.62 ms critical | Y | not CPU game code (28.24 ms with system and descheduled) | kit work: by part xb_d3d (draw submission) 13.91, xb_vconv (vertex conversion) 5.36, driver under the kit 3.53 (gpu_draw 3.09), xb_gpu (command replay, shader find) 2.42, xb_state 0.41 |
| C library 6.87 ms on the game thread, by caller | 5.12 ms critical (this build) | Y | library, or math helper when an instruction helper calls it | by caller kind: kit drawing 2.91, runtime helpers 2.65 (one FPU helper 2.62), translated 0.29; by function: free 1.25, fenv get control 0.90, fenv get status 0.77, malloc 0.65, fenv set 0.43, memcpy/memset loops 0.54 |
| 56 functions hold 80%, none judged | 36 of 2,451 hold 80% (all threads, gameplay) | Y | judge coverage | 13 have a verdict, 5 PASS; 31 listed as the judge's next work |

## Critical path (game thread, gameplay, ms a frame)

Automation could remove up to 11.99; work orders 2.83; not CPU game code 28.24; waiting 3.03; game logic under
0.25 ms 1.11. Summed over all threads: automation 140.34, work orders 4.79, not CPU game code 81.31.

## Found, not suspected (checked by hand against the C and the kit source)

1. **The single-precision fused multiply-add helper** (`tc_ppc.c fma_single`) saves, sets and restores the rounding
   mode and tests the inexact flag on every op (five C library calls). 51.03 ms summed, 2.95 ms critical; one
   function on thread 19 spends 20.34 ms in it. Class: math helper (per CPU, one change for every PowerPC game).
2. **The emulated VMX dot product** (`xv_dot1`, a 640-bit bit-exact accumulator) behind each `vmsum4fp`: the two
   top functions call it 96 and 16 times a call (4x4 matrix products, with 424-483 vector register loads and
   stores around them). 41.03 ms summed. Class: emulated vector instruction.
3. **Two guest functions the kit replaces natively** spend 2.56 and 1.95 ms critical in malloc/free and the memory
   helpers (no generated C: the report lists them as not classifiable).

## Fixes made from this run (game-agnostic, with tests that fail before)

- identical-code folding: a helper, or folded code, is charged to the function running (stack top);
- a CPU-instruction helper and the C library under it are a math helper; `perf_map` tiers the translator runtime
  (`tc_*`) as kit and the Core's objects by stem (they were "the game's own native source").

## What it can't classify yet

Functions with time but no generated C (kit replacements): 4. Time with no guest frame: none. The drawing split is
by kit object, not by the command-buffer packet.

## Tests (MAGNUS)

Full kit list on the branch: 1,123 passed, 11 failed; the base (6917465d8) fails 9 of the same files' tests
(KitIsGameFree 2, tool index, 6 tooling tests that need a git checkout). The 2 extra: the thread-list test (fixed:
it now stands in for the new report hook) and a timing test that passed on rerun. After the fixes: 53 passed, 1
failed (tool index, failing before). `tests/test_nativiser_threads.py` fails on the base (no module). Dragon Force
reports re-rendered from saved JSON: byte-identical.
