# Nativiser M1: results and admission rules (Power Stone 2, 2026-11-24)

Moved from `docs/NATIVISER.md` on 2026-11-25 so that file stays within its size; everything here still holds.

## M1 results (Power Stone 2, laptop2, 2026-11-24)

Candidate: the live line (game 1fc03b51, kit ec6e8e51) plus this branch's commits, never promoted. Scene: the rec_fight
replay, fixed clock, vblanks 6100..15990 (9891 ticks). laptop2 is for comparing builds, not for the verdict. Its
run-to-run noise was 10 to 30% while other jobs ran, so only paired, interleaved rounds count. The last 2 rounds ran
on a quiet machine. Figures are the game thread's ms per tick, mean/p99, with WORK as the mean:

| build | game mean | game p99 | WORK mean | 8c188422 share of samples | 8c17f620 + 8c18bf20 |
|---|---|---|---|---|---|
| off (native []) | 2.744 | 5.887 | 6.070 | 8.55% | 5.6% |
| o2 (/O2 /GL, LTCG) | 2.610 (-4.9%) | 5.671 | 5.908 | 8.36% | 4.0% |
| o2,ret_switch | 2.570 (-6.4%) | 5.579 | 5.859 | 8.14% | 3.8% |
| o2,ret_switch,ram_access | 2.569 (-6.4%) | 5.538 | 5.876 | 8.16% | 3.9% |

3 earlier off/o2 pairs on a loaded machine: 4.85 against 4.68 game ms (-3.5%). Judge: 25 of the 34 ranked functions
pass strict at /O2 with each transform set. 21 are taken: 8c052d30 is edited by tx_edits, 8c05a870 has no harness, and
the rest are not hot enough to rank. Caller-visible mode passes none of the other 9. Each of those 9 fails on an
exit-register (r4..r6) or T fact, which its callers do read. 8 of them fail the same way as the live raw C at /O1 under
today's harness. Verdict: the compiler alone (o2) gives about 5% of game time. ret_switch adds about 1.5%. ram_access
adds nothing measurable, so the stop rule applies. The game is at 2.6 ms of 16.67 here, well under the 60 fps bar on
this machine. Next: the user's laptop for timing, and the work orders by ms (8c188422 is about 0.48 ms a tick here: 8.1% of the 5.86 ms WORK).
The replay compares and the kit tests are under "The judge runs the copy as built" below.

Faults found on the way, now fixed: the judge's lint refused a #define prelude; natc was never made because
native_files.cmake was not a CMake configure input; jobreg keys on the command, so one variant's build could stand in
for another (proof script: the native list goes to --changed). Script: docs/proofs/2026-11-24-nativiser-m1/job.py.

### The judge runs the copy as built (2026-11-24)

The user, asked "Shall I have the judge test the inline-memory copies as built before anything merges?": "Yes, fix
that". Until then the judge ran a judged form of the copy: `_ram` accessors renamed back to the checked `rd`/`wr` ones.
That form agrees with the copy only if every address the nativiser called main RAM really is main RAM. That is the claim
under test, so the judge did not test it.

What stays from that work: `dp_judge.py --native` compiles the copy byte for byte (`native_copy`); `judged_form` and
`judged_sha` are gone, and `nativiser record` matches the copy's own sha. The `_ram` accessors and the `not_main_ram`
reason it added went with `ram_access` (below).

The replays of that round (rec_fight to vblank 15990, fixed clock, `job.py cmp`) were each 0 of 15,948 frames
differing with the same 47,057,652 sound bytes and the same exit: o2,ret_switch,ram_access against off; off against
the live build (kit ec6e8e51); master de0c4ad5 against the merged branch c3700373, both native off.

### Tried and removed: ram_access (2026-11-24)

`ram_access` made a guest access plain (no `volatile`, no area-5/P4 or store-queue test) where the nativiser proved
the address main RAM: `r15` plus a constant, or a main-RAM constant. On Power Stone 2 it gave no measurable gain over
o2,ret_switch (2.569 against 2.570 game ms, table above). An outside review found hazards it could not judge: the
optimiser could treat two views of one main-RAM byte (0x8c... and 0xac...) as different objects, or drop repeated
stores and hoist a poll of an 8/16-bit flag that another thread (disc_fill, frame_thread) or handler changes; `r15 = sp`
was taken without bounding sp, and only an access's first byte was tested; the judge's `_ram` calls were out of line
at one-unit /O2 while the port force-inlines them under /GL /LTCG, so a judge PASS could not see optimiser effects; and
the not-main-RAM check fired only on accesses a vector ran. The user, asked whether to keep it switched off: "Why would
we keep if it does nothing and has bugs?". So the transform, the port's `PORT_NATIVE` accessors, the judge runtime's
`_ram` accessors and the `not_main_ram` reason are gone; game.json `native` naming it is an unknown transform. The real
fix for the stack's cost is stack slots as locals (M2, frame promotion), judged caller-visible.

### Admission safety (2026-11-24)

An outside review of how a copy reaches a build, each point confirmed in the code, fixed with a test that fails on
875b1c0d and passes now (`tests/test_nativiser.py`):
1. A later FAIL was thrown away: `record` kept an earlier PASS against any later non-PASS for the same sha. Now any
   non-PASS for the copy's sha clears it; a caller-visible PASS lifts a strict FAIL only when recorded with
   `--mode caller_visible`, and the row keeps both judges (`combined`). Record.test_later_fail_wins,
   Record.test_caller_visible_lifts_a_strict_fail_only_explicitly.
2. A verdict carried no evidence of how it was judged (`record --opt` was a label defaulting to /O2). Now `dp_judge
   --native` writes into each row what it did: the level and mode `run_check` reports, the vector total and
   `judge_fingerprint` (the judge runtime's *.c/*.h, the port's `tc_rt_inline.h`, the function's harness folder).
   `select` needs every recorded judge at the level natc compiles at (`need_opt`: /O2 with o2 or game_o2, else /O1;
   CMake compiles natc at that `PORT_NATIVE_OPT`), more than 0 vectors and today's fingerprint; a legacy row (with
   `judged_sha` or without judges) is "judge again". `--memo` is refused with `--native`.
   Select.test_needs_the_judges_evidence, Record.test_pass_needs_the_judges_evidence, Judge.test_native_evidence,
   Judge.test_fingerprint.
3. `sq_fast` and `move_tables` could rewrite a selected copy after `select`, so the compiler got text the judge never
   saw. Rule chosen: `select` runs last in `tx_edits.passes` and takes only a wrapper that still includes its judged
   file; a function a pass rewrites builds from that pass's copy of its judged file, as without "native" (reason
   printed). Select.test_rewritten_by_a_pass_is_not_taken.
4. natc was linked only inside `if(PORT_TX)`, and an empty list was written `set(PORT_TX_NATIVE)`, which unsets the
   variable and can expose a cache entry. Now `port/native.cmake` keeps `PORT_TX_ALL` for the translated build, natc is
   linked on its own, empty lists are written `""`, and a translated build without `native_files.cmake` stops (a gen
   folder from before the nativiser, never a configure input). Select.test_off_is_today,
   CMakeNative.test_natc_linked_outside_if_port_tx, CMakeNative.test_refusals.
5. The wrapper included the mutable `native/gen/ADDR.c`, and `apply` re-read the file to hash it. Now `apply` hashes the
   bytes it writes and writes copies and state.json atomically; `select` copies the verified bytes into the build
   folder (`out/native/ADDR.c`) and the wrapper includes that; `native_files.cmake` lists each with its sha256, and
   `port/native.cmake` makes each a configure input and stops the build if it differs.
   Select.test_build_takes_a_frozen_copy, CMakeNative.test_refusals.

Tests (laptop2): on 875b1c0d's code the new test_nativiser fails 14 tests; with the change test_nativiser and
test_raw_runner_reuse give 26 passed, 1 skipped (raw_runner_reuse's VC test: no config vcvars there), with VCVARS32 set.
Kit tests (test_tx_port, test_sq_fast, test_port_contract, test_tool_index, test_port_kit) fail only master's known
three: the TOOLS.md 144 fps line, KitIsGameFree's 9 hits, the 18 oversize files.

Re-judge (laptop2, kit nat-cand2 + this change, o2,ret_switch, /O2 strict, each row with the judge's evidence): of the
39 listed functions 25 PASS, 9 FAIL (the same exit-register or T facts as before), 5 have no verdict (no harness or not
translated). The caller-visible judge was not run again: it passed none of the 9 last time. Laptop2's game workspace
held a slim harness (meta.json only), so its 39 harness folders were filled from the judged workspace: the build's
fingerprint must see the vectors the judge saw.

Build o2,ret_switch: 16 functions taken. Rule 3 keeps 11 out because a pass rewrites them: 7 move_tables, 3 sq_fast,
1 tx_edits (8c052d30); 9 of those 11 had a PASS, among them the heaviest, 8c188422, and the draw pair 8c17f620 and
8c18bf20. So most of the measured o2,ret_switch gain is not in this build: getting it back means making those copies
from the rewritten text and judging that, which the oracle's vectors cannot do for moved tables as they stand.
Replay against off (rec_fight to vblank 15990, fixed clock): 0 of 15,948 frames differ, the same 47,057,652 sound
bytes, the same exit.

Kit tests on the merged branch: test_nativiser and test_raw_runner_reuse pass (the runner-reuse fake `_build` now
takes the judge's `opt`). Master's own failures are unchanged by the branch and are not fixed here:
- test_tool_index: the TOOLS.md scorecard_runtime line still says 144 fps, not 60;
- KitIsGameFree: 9 hits in base/perf.c, runtime/guest_mem.c, tools/perf.py and tools/perf_report.py;
- the same 18 oversize files, among them contract_doc.py (406 lines on master).
