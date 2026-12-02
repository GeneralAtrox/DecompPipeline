# Proof: the judge built into the nativiser (`nativiser judge`), Power Stone 2, laptop2, 2026-11-25

The user: "Shouldnt the nativiser have the judge built in?" Code: `port/tools/nativiser_judge.py`; workflow in
`docs/NATIVISER.md`, "The judge built in". laptop2 compares and judges; it gives no timing verdict.

Inputs: game 1fc03b51 (the live line the M1 card used: aa87c900 + the menu_choices commits), its workspace copied from
laptop2's native-draw card, with the translator_c rows of that copy. Judge workspace `ws/recheck-ps2` (harness with
vectors). Hot set: the 39 functions M1 ranked (`--funcs`; no fresh perf.py segment was made for this card). Kits:
master 635e028bf, branch deedbed29 (7afa368ca for the broken-copy run). Recording rec_fight, fixed clock, to vertical
blank 15990.

| step | result |
|---|---|
| `nativiser judge --transforms o2,ret_switch`, no `native/` folder at the start | 337 s: 39 copies made, 39 harness folders brought from the judge workspace, 39 judged at /O2 strict: 28 PASS, 11 FAIL; caller-visible on the 11: 0 PASS; raw control at /O1 on the 11: all 11 fail in their judged raw form too (translator_c's PASS is stale for them) |
| build with native o2,ret_switch | 18 nativised functions taken; 21 not taken, each with the reason: 11 judge FAIL (with the failing fact, e.g. `r5 at exit ... expected 0x8cffdfe4, got 0x8cffdfcc`), 10 rewritten by a build pass (sq_fast, tx_edits, move_tables) |
| replay, branch on vs master off | 0 of 15,948 frames differ, 12,023 distinct; sound 47,057,652 bytes, the same; the same exit |
| replay, branch off vs master off | 0 of 15,948 frames differ; the same sound and exit (exe bytes differ: same size 45,035,520, different link) |
| a broken copy of 8c2b9a14 (the main exit's `sh4_set_r(14, r14 ^ 1u)`, recorded as a transform's output would be), and 8c052d30's evidence made stale (an old fingerprint) | 27 s: 37 kept with current evidence (not judged), 8c052d30 judged again (PASS), 8c2b9a14 judged: FAIL, `r14 at exit: expected 0x00000000, got 0x00000001`; listed as work order WO-J8 |
| build with the broken copy | 17 taken; `8c2b9a14 (judge verdict FAIL: compare; r14 at exit: expected 0x00000000, got 0x00000001 (the caller keeps it: the original restores it before returning))` |

**18, not 16.** The 18 are the 16 taken on 2026-11-24 plus 8c188420 and 8c2b9a14. Of the 39, five are not in the judge
workspace's `matched/` (8c18bf20, 8c188420, 8c197240, 8c2b9a14, 8c05a870). The M1 job called dp_judge without `--all`,
which judges only `matched/` functions, so those five had no verdict ("no harness or not translated"). The command
passes `--all`: 3 of the five pass (8c18bf20 stays out, as move_tables rewrites it), 2 fail. Among the other 34 the
counts are M1's: 25 PASS, 9 of them rewritten by a pass, so 16 taken.

A first attempt at breaking the copy (`return r0 ^ 1u` in the body of 8c2b9a14) passed, which is correct: the function
is void in its signature and nothing reads the body's C return value. The second break changed a register its callers
keep.

Not re-run after the proof: the commit after 7afa368ca, which keeps the raw-control verdict in the state row. In the second
run above, the 11 kept FAILs showed "raw C PASS" and a transform work order, because the raw control had run only for
functions judged in that run. It now keeps the control's verdict for the row's source sha and runs it for any FAIL
without one. That changes the report's wording, not what is admitted.

Not done here: Saturn and Xbox 360 raw judging through the same interface is wired but was not run (MAGNUS was busy
and laptop2 holds neither game's judge workspace). The report section was made from judge.json by the same renderer
(`nativiser_judge.section`), not on a fresh report folder. Card job: `.work/nativiser-judge/nj.py` (not committed; it
adapts `docs/proofs/2026-11-24-nativiser-m1/job.py`). laptop2's card folder was deleted after the verdicts were recorded.
