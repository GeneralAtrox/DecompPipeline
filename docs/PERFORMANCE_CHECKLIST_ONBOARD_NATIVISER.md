# Performance checklist: measured review of Onboard and Nativiser

Measured on laptop2, 2026-11-29, one run for every figure (no noise estimate): PenPen for Onboard, Power Stone 2 for the Nativiser. Nothing in the pipeline was changed by the review, and nothing was fixed when it was written; a fixer builds the no-decision items (stages below). The full brief, with the fix stages, quick proofs and stop conditions, is in `.work\checklist-1129\onboard-nativiser-review.md` on the main laptop (not committed). Entry page: [PERFORMANCE_CHECKLIST.md](PERFORMANCE_CHECKLIST.md). Rows: [onboard](PERFORMANCE_CHECKLIST_STEPS_ONBOARD_BOOT.md), [nativiser](PERFORMANCE_CHECKLIST_STEPS_NATIVISER_PLAYTEST.md). "(inferred)" and "(scaled)" mark a figure that is reasoned or scaled, not timed.

## How it was measured

- **Onboard.** The Game Monitor button's own command (`gm_onboard.py:66`): `autoonboard.py --console dreamcast --until symbols --here`, into a private folder, from the PenPen (Europe) disc (164 files, 122.6 MB, boot file with 6,427 functions). Stage seconds are the tool's verdict files; the census split is `state/game_setup.json`, the analyzer table in `state/ghidra_setup.log` and the timestamps in Ghidra's `application.log`.
- Ghidra refuses a project under `.work` (`onboard_stages.py:220-231`), so the first run stopped at the census after 19.8 s; a `ghidra_dir` outside `.work` (deleted afterwards) let it resume.
- **Disc scan split:** the `gdrom.scan` loop re-timed part by part (same disc, warm file cache).
- **Nativiser.** A private copy (623 MB) of Power Stone 2's 2026-11-25 card (39 hot functions, a kept `perf.py segment` run, `port.map`). Commands: the button's `nativiser.py report`, then `apply`, then `judge --transforms o2,ret_switch --jobs 6`, output lines time-stamped.
- **Read, not re-run:** earlier PenPen and Tech Romancer stage seconds on laptop2, the 2026-11-25 card's `judge.json`, build and replay figures from [the boot and build review](PERFORMANCE_CHECKLIST_BOOT_BUILD.md).
- **Not run:** a benchmark (`perf.py segment`), a build, a replay compare.

## Onboard: time per stage (Dreamcast, PenPen, one run)

| Stage | Seconds | Share | Note |
|---|---|---|---|
| project | 0.1 | 0% | |
| machine | 0.0 | 0% | |
| disc (ISO walk + `gdrom.scan`) | 17.0 | 11% | scan loop alone 14.8 s warm |
| extract | 1.7 | 1% | 164 files, 122.6 MB |
| census | 134.5 | 88% | two Ghidra launches (the other three in the earlier audit are outside the button) |
| symbols | not applicable | | Dreamcast (`onboard_stages.py:412`) |
| **Total of stages** | **153.3** | | wall 19.8 s + 134.7 s |

**Census, 134.5 s:**

| Part | Seconds |
|---|---|
| Launch 1, `decomp.py setup` | 121.1 |
| - JVM start and exit after the save | about 7 |
| - start, import, TcSetup | 7 |
| - auto-analysis | 56 (Ghidra's table says 55) |
| - TcDead (1,382 functions made) | 21 |
| - TcOrphans | 12 |
| - TcSwitch | 8 |
| - TcCatalog | 6 |
| - TcRuns 2, TcJumpIn and TcPrune 1, TcCont 1, TcOverride and TcPools under 1 | |
| Launch 2, decode check | 11.9 (Ghidra 9.0: 3 s to the script, 4 s script, 2 s exit; Python check 2.9) |
| Stage overhead | 1.5 |

**Analyzers (Ghidra's own table, both passes, 62 s):** SuperH4 Constant Reference 28.2, Decompiler Switch Analysis 16.0, Stack 11.0, Reference 1.6, Subroutine References 1.1, the rest under 1 s each.

**Disc scan loop, 14.8 s:** version-string regex 8.43 (57%), pointer loops 3.12 (21%), `struct.unpack` 1.88, opcode counts 0.85, reading the disc 0.52. Files that score as code: 2.2 MB of 122.6 MB.

**Recorded earlier on laptop2 (read only):** PenPen 2026-11-24: disc 31, setup 301.4, decode check 29.0 (the same work took 2.5 times as long that day; the load is not recorded). Tech Romancer: disc 90, extract 5, census 191, estimate 1,086. So Onboard is about 2.5 to 5.5 minutes a game, 67% to 88% of it the census.

## Nativiser: time per part of a round (Dreamcast, Power Stone 2)

| Part | Seconds | How known |
|---|---|---|
| Benchmark, one kept segment (15,990 blanks, fixed clock, headless) | about 69 (inferred) | 15,947 frames at the kept run's `shown_fps 230.7`; not run |
| Report (the button) | 5.6, then stops with an error | measured twice (5.6, 5.5) |
| Apply, 39 copies, `o2,ret_switch` | 1.4 | measured (0.036 s a function) |
| Judge, 11 copies from nothing, `/O2`, 6 jobs | 11.4 | 10 PASS, 1 NOVECTORS; about 1.0 s a function |
| The same 11 at 12 jobs, and at 1 job | 10.5, and 15.4 | 1 to 12 jobs saves 4.9 s of 15.4 |
| Judge again, nothing changed | 1.9 | 11 of 11 kept with current evidence |
| Judge, the same 11 plus `8c063e26` | over 150, 0 rows kept | measured twice (6 and 12 jobs) |
| Judge, `8c063e26` alone, 1 job | over 270, 0 rows | stopped by the 270 s limit; first pass took 243 s |
| Build with the copies | 30 to 760 | boot and build review, not re-run |
| One replay compare | 174 (5,855 blanks) to 405 (15,990 blanks) | boot and build review; card log of 2026-11-25 |

The judge is not the large part of a round unless one function runs to its limit: 39 copies scale to about 40 s (scaled), against 337 s recorded on 2026-11-25 before the judge's list-reset work, and 392 s for 89 copies at `/O1` that day. Build and replay compare are 85% or more of a round.

The judge barely scales with jobs on a small list: 15.4 s at 1 job, 11.4 at 6, 10.5 at 12. Fitted, about 10 s of a run does not shrink with jobs (65% of the 1-job time). 1.9 s of it is the tool's fixed cost (the unchanged rerun); the other 8 s (workspace mirror, runtime warm-up, self-check, `jobreg`) was not split.

## The leads, each with its number

1. **"Ghidra runs more analyzers than the pipeline uses": partly confirmed, small.** Analysis is 62 s of the 121 s setup (51%); Stack is 11.0 s. The fixup scripts are the other 51 s (42%): TcDead 21 s and TcOrphans 12 s are not profiled inside.
   - **Stack analyzer off (catalog identity trial, a second private copy, one run):** setup 101.9 s against 121.1 s (19.2 s less by the clock; Ghidra's table 51 s against 62 s). `catalog.json` and the eight fixup tables are byte-identical, 9 of 9 files. The decode check passes with a byte-identical `decode_check.tsv` (489,024 instructions of 6,427 functions, 0 disagreements, 9.6 s). The trial does not show what a later prepare or oracle run reads from the project, so it stays the user's decision.
   - Constant Reference (28.2 s) and Switch (16.0 s) feed the fixups (TcSwitch reads switch tables) and were not trialled.
2. **"Ghidra is launched several times where one launch might do": refuted as a cost.** The button makes two launches. The second costs 9.0 s, of which the script is 4 s, so one launch would save about 5 s a game (3.7% of the census).
3. **"Onboarding repeats work a later step redoes": confirmed, three cases.**
   - The disc is read by the scan and again by the extract: the repeat is at most 1.7 s.
   - The scan runs its version-string regex over every file but prints the result only for files that score as code: 8.4 s of 14.8 s on PenPen is for output nobody reads.
   - **A second click with nothing changed is not a no-op** (fault, below).
4. **"Does the judge judge every function or only transformed ones; one process or many": only what lacks current evidence; one process per mode.** Measured: 11 of 11 kept, 1.9 s against 11.4 s. Raw C is judged only for hot functions with no translator verdict. All 12 runners were compiled within 3 s of the start at 6 jobs.
5. **"How long is a transform-and-rejudge round": 13 s for 11 functions, unless one function runs long.** With `8c063e26` in the list the strict run was still on that function at 125 s, hit the 150 s `--timeout`, and returned 0 rows. Alone at 1 job it ran past 270 s. The default `--timeout` is 2,400 s. Why it runs long at `/O2` was not established.
6. **"Does a rerun with nothing changed redo work": judge no (1.9 s); report yes (5.6 s each time); after a timed-out judge, everything.**

## Faults found

1. **The report stops with a TypeError on Power Stone 2.** `unsupported format string passed to NoneType.__format__` at `nativiser_report.py:247` (`f"{a:08x}"` with `a` None), run without `--calls` on the kept segment of 2026-11-25. The Nativiser button's command therefore never finished on this game; it was timed only to its error (5.6 s). The cause was not found.
2. **The judge loses every row on a time-out and exits 0.** Results are gathered in list order and saved only at checkpoints, so the 11 finished functions were lost, the tool said "12 cannot judge", and the next run judged all 12 again (over 100 s more).
3. **Onboard `plan` ignores `--until` once all stages are done.** `autoonboard.plan` (`autoonboard.py:186-199`) starts at the first stage not done; when all six are done that is `estimate`, after `symbols`, so `until in names` is false and the rest of the order is returned. Measured: a re-click started `prepare_list.py --serve --slots 5` on a 60-function sample 2 s after launch and was still running at the 120 s bound. Tech Romancer's recorded estimate is 1,086 s, and `translate` (the whole Raw C) follows it. The button's own text says a second run only redoes what is not done.

## Options, ranked by time saved

| # | Option | Saved | Needs the user? |
|---|---|---|---|
| 1 | `plan` honours `--until` when the stages before it are done | 1,086 s of estimate (Tech Romancer) plus the Raw C run it starts, on each re-click of a finished game | no |
| 2 | Judge keeps finished rows on a time-out and exits non-zero | up to the limit (150 s here, 2,400 s default) plus every other function judged again | no |
| 3 | Version regex only for files whose strings are printed | 8.4 s PenPen; about 50 s Tech Romancer (scaled from its 90 s disc stage) | no |
| 4 | Report runs to the end on Power Stone 2 | not a saving: the step cannot finish there today | no |
| 5 | Script seconds written into the census record (measurement) | none; gives the split by script | no |
| 6 | **Stack analyzer off in the census** | 19 s PenPen (census outputs identical) | **yes** |
| 7 | **A per-function limit in the nativiser judge** shorter than the run's | most of a long function's time | **yes** |
| 8 | Pointer counts only for code files, or counted faster | 3.1 s PenPen | no, but changes `disc_scan.tsv` unless counted identically |
| 9 | Decode check inside the setup launch | about 5 s | no |
| 10 | Census started while the rest of the disc extracts | at most 1.7 s (PenPen), 5 s (Tech Romancer) | no |
| 11 | **Trim Constant Reference (28 s) or Switch (16 s) analysis** | up to 28 s and 16 s; not trialled | **yes**, very likely changes the catalog |

Items 8 to 10 are left out of the fixer's brief: each saving is small beside the proof it needs (about 120 games to repay item 9). The Nativiser button runs only on the main laptop (`gm_nativiser.py:112-113`); at 5.6 s it is light.

## Not measured

- Every figure is one run. PenPen's own census took 301 s on 2026-11-24 and 121 s today, so single figures can be off by a factor of two under load.
- No benchmark, build or replay compare was run; the benchmark's 69 s is a division, not a timing. Nativiser benchmark, build and replay were not measured here.
- The report was never timed to its end; the cause of its error was not found.
- Why `8c063e26` runs long at `/O2`, and whether it does with the default limit. Whether `dp_judge.py` has a per-function limit was not read.
- Judge scaling on a list longer than 11; the 8 s of unsplit fixed time; judge at `/O1` on today's branch; the caller-visible, raw-control and fresh modes.
- The remote path (`--host`): bundle and disc copy over scp, the single ssh batch.
- Saturn, GameCube and Xbox 360 onboarding (their symbols stages are the long ones in the code: 1,800 s and 2,700 s bounds).
- The estimate stage's own split (outside the button, but a re-click starts it).
- Inside TcDead and TcOrphans; Ghidra heap and collector settings; CPU share of any stage.
- Whether anything outside the catalog reads what the Stack analyzer writes (the trial compares census outputs only).

## Landed 2026-11-29

Fixer's proofs on laptop2, one run each; the coordinator checked the commits on private master and game-monitor. The three faults above are fixed. No row was ticked for them: a fixed fault is not a measurement showing no gain left (Onboard stays 7 of 45, Nativiser 6 of 45).

- **Nativiser report TypeError on Power Stone 2 fixed (75b18cce).** The report command now exits 0 and writes `report.json` in 5.6 s. Not checked byte-identical on a game where it already worked.
- **Nativiser judge on a time-out (9ec1d857, ef4a14a5).** It keeps finished rows, names the function TIMEOUT and exits non-zero. Proof, 12 functions, 60 s limit: before 0 rows and exit 0; after 10 PASS + 1 NOVECTORS recorded, 1 TIMEOUT (`8c063e26`), and a rerun judged only that one. No per-function limit added (the user's decision). Cause of `8c063e26` running long: not measured.
- **Onboard `--until` honoured (a474e2df, d16bd232).** A re-click with `--until symbols` on a finished PenPen copy returns in 0.1 s and starts nothing (before: started the estimate, 1,086 s on Tech Romancer, then Raw C). Built-in assert that no planned stage goes past `--until`.
- **Disc scan version strings only for printed rows (5b160a6f, on by default in 06a54a08).** Output identical (same SHA-256 for stdout and tsv, both discs); PenPen 12.9 to 5.6 s, Power Stone 2 31.6 to 14.9 s.
- **Go live exit-7 fallback (game-monitor e987ffb7).** On `replay_compare` exit 7 the app runs the compare once more with `--png-frames` and tells the user; exit 7 is never a pass. Not run end to end.
