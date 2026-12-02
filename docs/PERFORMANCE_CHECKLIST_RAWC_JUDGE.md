# Raw C judge: where the time goes and what to fix

A shortened record of a measured review of the Raw C judge (laptop2, 58 Tech Romancer functions, 2026-11-29). The full brief, with file and line references and the proof rules for each stage, lives in `.work\checklist-1129\judge-review.md` on the main laptop (not committed). Stages 1 and 2 have landed (see "Landed: list reset and per-run constants" at the end); stages 3 and 4 have landed and stage 5 was stopped (see "H. Landed: batched ledger save and scratch deletion; process split stopped"). The sections below are the review as measured before the fix. Statements marked **(inferred)** were reasoned from the code or from other numbers, not measured directly. The checklist rows this feeds are in [PERFORMANCE_CHECKLIST.md](PERFORMANCE_CHECKLIST.md), section Raw C.

## In short

- The judge spends 61% of a function's time (1 job) and about 80% (8 jobs) copying 16 MB of memory 96 times in each of **four** runner runs per function. It is a memory copy, not disk, process start or the virus scanner.
- Restoring only what a vector wrote removes it: **0.86 s to 0.26 s per function at 8 jobs** (a 7,461-function game: 107 min to 32 min), with every verdict and every result file identical on the 58 sample functions. The Xbox 360 runtime already resets this way.
- After that the limit is the single Python process: taking per-run constants once, saving the ledger less often and running several judge processes brings the same game to about **11 min** (0.09 s per function), still with identical verdicts.
- None of those needs the user's decision. Fewer vectors, other compiler flags, dropping a runner run and a virus-scanner exclusion do, and after the reset fix they are worth 0.015 to 0.045 s per function each.

## How it was measured

- Machine: laptop2 (i9-13900H, 20 logical CPUs, DDR 3200 16+32 GB, NVMe Micron 2400 1 TB and Samsung 990 PRO 2 TB). Windows Defender is off there; a third-party antivirus is the active scanner (its exclusions could not be read).
- Sample: 58 Tech Romancer functions, all 58 PASS in every run. Private clone at 40a834d2 and a private copy of the workspace (deleted at the end). The Tech Romancer project was only read.
- Every run went through `tools/jobreg.py run` (six jobs, all exit 0).
- Timing: wrappers patched in at run time around the judge's own functions, and a throwaway runner runtime with timers and switches read from the environment. Both live only in `.work\checklist-1129\judge-review-src` (git-ignored, 7 files, 124 KB).
- "Identical" always means: verdict, `check.json` (minus the junk timing field and the root path), `work.c`, `actual.txt`, `actual_junk.txt` and the junk oracle's `zero.txt` and `junk.txt`, compared with the stock 1-job run, 58 of 58, in every variant and at every job count.
- The machine was not idle: about 14% busy with nothing of mine running (someone else's another program and a `cmd`, constant through all runs, not touched).
- Measurement artefact: the harness set `PYTHONDONTWRITEBYTECODE=1` in parts A and B, so the translator child recompiled its sources each time. Translate reads 224 ms there; with bytecode cached it is 119 ms.
- Noise: the same setting run twice gave 221.4 and 233.2 functions/min (5%). Runs are 5 to 85 s long. Differences under about 5% at 8 jobs are not findings.

## A. Time split for one function

Median ms per function, stock code. The judge runs the runner four times for a passing function: the C on the zero image, the emulator (xemu) on the zero image and on the junk image, and the C on the junk image.

| Part | 1 job | 8 jobs |
|---|---|---|
| Translate (new Python process) | 119 (imports 109, set-up 13, the translation itself 9) | 513 |
| Compile (`cl /c` of work.c + thunk.c) | 70 | part of 347 |
| Link | 59 to 66 | part of 347 |
| Build, rest (compiler environment 15, keep runner copy 41, keys 7) | 54 | 141 (environment 155 in some runs) |
| Process start and exit, 4 runs (create 6 + launch wrapper 10 each, less overlap) | about 48 | not separable |
| Image load, 4 runs (2.0, 2.0, 12.3, 12.4) | 29 | about 100 (40 on the junk runs) |
| Code map, 4 runs (2.1 each) | 8 | (inferred: about 20) |
| 1 MB sine/cosine table, 4 runs (0.9 each) | 4 | (inferred: about 10) |
| First reset (one full copy per run), 4 runs (5.4 each) | 22 | inside the next row |
| **Per-vector reset copy, 4 runs x 96 resets (165 to 169 per run)** | **668** | **4,727** (1,144 to 1,244 per run) |
| Function run, 4 runs (C 0.1 and 0.2, xemu 1.8 and 8.3) | 10 | (inferred: under 50) |
| Result write in the runner (2.5 measured on the C zero run) | about 10 (inferred for the other three) | about 28 |
| Vector read and parse in the runner, open, close | about 28 | not separable |
| Compare and parse in Python (vectors 2, results 3 + 5, compare 2 + 4, junk verdicts 4, unfit 2) | 22 | not separable |
| Keys and hashes per function (fail key 36 of which judge stamp 30; junk image 14; xemu key 11; table 6; file hash 6; json 3) | 76 | 189 + 68 + more |
| Result write (`check.json`) | 1 | 1 |
| Ledger save, recorded run, 58-row ledger (finish 26, save 9, prove 5) | 26 | 26 |
| Ledger save, recorded run, 7,461-row ledger | (inferred: about 135) | 402 (save 176, the rest is waiting for the lock) |
| Rest | about 20 | |
| **Whole attempt, not recorded** | **1,256** (1,361 measured with the artefact) | **6,539 in its thread; 861 of wall per function** |

Once per run, not per function: oracle freshness scan 1.33 s (38 ms per call when `--follow` scans per arriving function), runtime objects 0.39 s.

At 1 job the four runner runs are 826 ms of the attempt (202 + 199 + 216 + 209). At 8 jobs they are 5,183 ms of 6,539. Throughput, stock: 41.1 functions/min at 1 job; 63.1 at 4 jobs; 69.7 at 8; 71.7 at 12; 72.0 at 16; 72.3 at 20.

## B. Why a runner measured 5.6 s in the judge and 0.5 s alone

Two things, both measured.

1. **The judge's runner figure is four runs, not one.** `tools/bench_rawc.py` sums the runner time of a function, and a passing function runs the runner four times. Here: four runs summed 5.18 s at 8 jobs.
2. **Each run is 6 to 7 times slower when eight run at once, because they all copy memory and the machine's total copy rate is fixed.** The time inside the runner's reset loop alone goes from 165 ms at 1 job to 1,144 to 1,244 ms at 8 jobs. Running N copies of the same stock runner at once:

| Runners at once | 1 | 2 | 4 | 8 | 12 | 16 | 20 |
|---|---|---|---|---|---|---|---|
| Wall per run, ms | 231 | 439 | 853 | 1,518 | 2,195 | 2,853 | 3,438 |
| Of which resets, ms | 192 | 398 | 793 | 1,428 | 2,088 | 2,719 | 3,275 |
| Total copy rate, GB/s | 9 | 8 | 8 | 9 | 9 | 10 | 10 |
| Same, restoring only written pages, ms | 32 | 37 | 60 | 62 | 73 | 82 | 90 |
| Same, image mapped copy-on-write, ms | 27 | 30 | 29 | 32 | 32 | 35 | 38 |

The total stays at 9 to 10 GB/s whatever N is, so time per run grows in step with N. That is also why adding jobs past 4 buys nothing today while the machine reads 35 to 83% busy: the CPUs are busy waiting on memory.

Ruled out, with numbers:
- Process creation: the runner with no arguments, warm, 6 ms; `cmd /c exit` 8 ms.
- Disk: every input is in the file cache; image read 2.0 ms, table 0.9 ms.
- The scanner: The antivirus service used 0.2 CPU-s over 40 runs. A fresh copy of an exe costs 17 ms on first start (max 22) against 8 on the second. In the judge that cost lands in the keep-runner copy (41 to 43 ms at 1 job); with that copy switched off it moves to the first run (31 to 65 ms). So it is 35 to 45 ms per function wherever it lands, not seconds.
- The launch wrapper: 230 ms against 220 ms run directly, about 10 ms.

One more effect at 8 jobs, smaller: the judge is one Python process, so its own per-function work stretches 5 to 10 times under the interpreter lock (compiler environment 15 to 155-298 ms, judge stamp 30 to 156-282, xemu key 11 to 68-156).

## C. Options, ranked by seconds per function saved

7,461-function game at 8 jobs on laptop2. Verdicts and result files were identical 58 of 58 for every measured row.

| # | Option | Saving per function | Game total after it | Risk to verdicts | User's decision? |
|---|---|---|---|---|---|
| 1 | Reset only what a vector wrote | 0.604 s (0.861 to 0.257); 0.68 s at 1 job | 107 to 32 min | None seen; a full compare after every reset passed in all 232 runs | No |
| 2 | Save the ledger less often than every pass | 0.110 s on recorded runs with a 7,461-row ledger (66.7 to 59.4 functions/min today); a save is 135 to 176 ms there and 1.7 s at 80,000 rows, so after option 1 it would cap a recorded run near 340 functions/min **(inferred)** | not run in place | None; a crash loses the last few seconds of verdicts, which are re-judged | No (say so in the handover) |
| 3 | Several judge processes instead of one | 0.089 s (343.5 to 696 functions/min of judging time, 8 processes x 2 jobs; 4 x 4 gives 644; 2 x 4 483) | 21.7 to 10.7 min, measured with options 1, 4, 5, 6 on | None; needs option 2 first | No |
| 4 | Per-run constants taken once (compiler environment, judge stamp, xemu key, image hash, table hash) | 0.072 s (233 to 324 functions/min on top of option 1); 0.069 s at 1 job | 32 to 23 min | None if a change of the judge's files during a run still stops the run | No |
| 5 | Translator kept in one process | 0.114 s at 1 job (567 to 453 ms); none at 8 jobs inside the one judge process (217 against 233) | counted in option 3's figure | None: C identical 58 of 58 | No |
| 6 | Image mapped read-only, guest memory copy-on-write | 0.070 s at 1 job (678 to 603 ms); 0.021 s at 8 jobs (306 to 343 functions/min, near the noise) | 23 to 21.7 min | None seen | No |
| 7 | One compile call for many functions | 0.035 s serial (cl 126 ms to 31 + link 60), 0.059 s with `/MP` (7 + 60); a bound, not built into the judge | | None: batch-built runners gave identical results 57 of 57 | No |
| 8 | One runner process for many functions | bound about 0.10 to 0.14 s at 1 job; not built | | Real: state can leak between functions | No, but not recommended |
| 9 | Skip the keep-runner copy in the translate pass | 0.015 s at 1 job, 0 at 8 jobs; 205 KB of disk per function | | None | No |
| 10 | Delete a function's scratch at its verdict | 0 s (costs 2 ms); 1.50 MB per function, 11.2 GB per game | | None; a failing function's files must stay | No |
| 11 | Larger read buffer in the runner | 0 (606 against 603 ms) | | | Not worth doing |
| 12 | Compressed or binary vectors | 0 s (plain read 0.95 ms, parse under 7 ms per run); disk only: 8.7 GB per game to 2.6 GB with zstd, or 4.8 GB with NTFS compression and no code change | | None if the runner sees the same bytes | No for NTFS compression; a format change is a session call |
| 13 | Scanner exclusion for build folders | 0.035 to 0.045 s | | None | **Yes**: a security setting, only the user or an admin may change it |
| 14 | `/Od` instead of `/O1`, or no `/FA` listing | 0.014 s and 0.004 s; precompiled header at most 0.005 s | | Changes the code the judge runs | **Yes** |
| 15 | Fewer vectors, or stop at the first passing set | before option 1: up to 0.6 s; after it at most 0.015 s | | **Weakens the proof** | **Yes**, and not worth asking once option 1 is in |
| 16 | Drop one of the four runner runs | after option 1: 0.016 to 0.045 s per run | | **Weakens the proof** | **Yes**, same remark |

What is left after options 1, 4, 5, 6 at 1 job (317 ms per function): compile and link 129, four runs 109 (54 + 16 + 23 + 16), translate 10, everything else about 70. The compiler is then the largest part, which is why option 7 is the next concept, not more runner work.

Other measured numbers:
- OS write-watch reset (`MEM_WRITE_WATCH`): 683 ms at 1 job, 219.3 functions/min at 8 jobs. Same gain as the list, with a system call per reset.
- Job count after option 1: 212 functions/min at 4 jobs, 233 at 8, 239 at 12, 239 at 16, 237 at 20. With options 4 to 6: 294 (4), 343.5 (8), 352 (12), 348 (16), 362 (20), the machine 33 to 37% busy: the one Python process is the limit.
- Re-judge with the junk oracle already kept, stock: 835 ms at 1 job, 119 functions/min at 8 jobs.
- Scratch per function, kept run: 1.50 MB. Harness (vectors + expected) 1,171,629 bytes per function. Deleting 58 build folders: 0.12 s.
- Ledger `save_rows` with one changed row: 58 rows load 6 / save 5 ms; 7,461 rows (13.7 MB) 210 / 135 ms; 80,000 rows (147 MB) 2,350 / 1,688 ms.

## D. The stages that need no decision

Order: 1, then 2, 3, 4 in any order, then 5. Each is its own commit with its own proof (stock against the stage switched on, at 1 job and 8 jobs, all compared files identical 58 of 58). Every stage that changes a key or the judge's code sits behind a config key, default off. A stage that fails its stop condition is reported, not worked around.

1. **Reset only what a vector wrote** (0.60 s per function). The three runtimes that still copy the whole guest image on every reset (Dreamcast, GameCube, Saturn) restore only the bytes in the write list and poked ranges, as the Xbox 360 runtime does, with a built-in end-of-run compare against the pristine image. Expected: attempt 678 ms at 1 job (from 1,361); 221 to 233 functions/min at 8 jobs (from 69.7). Stop if the full-copy fallback fires on more than 1% of vectors or the gain at 1 job is under 0.3 s.
2. **Per-run constants taken once** (0.07 s). Compiler environment, judge stamp, xemu key, image and table hashes held for the life of the process; the fail key computed only on a FAIL; the judge stamp rechecked about every 60 s so an edit during a run still stops it. Expected, on top of stage 1: 498 ms at 1 job (from 567); 323.7 functions/min at 8 jobs (from 233); Python CPU 13.2 s (from 24.3).
3. **Ledger saved less often** (0.11 s per recorded function today, more after stage 1). Mark dirty, write every few seconds, at the end and on any error. Expected: `job_finish` median 402 ms to under 30 ms; 59.4 to at least 66 functions/min on the stock runtime. A verdict reaches the disk a few seconds late.
4. **Delete a function's scratch at its recorded verdict** (11.2 GB per game, 2 ms per function). Reuse `build_prune.after_job`; a FAIL and `--keep` keep everything.
5. **Several judge processes, translator kept alive** (0.09 s). N judge processes with jobs/N threads each and a merge of their rows (needs stage 3), and the translator as a kept child per thread. Measured judging rate with stages 1, 2 and the mapped image on: 387 functions/min for 1 x 8, 483 for 2 x 4, 644 for 4 x 4, 600 for 6 x 3, 696 for 8 x 2 (runs of 5 to 9 s: the order is the finding, not the last digit). Stop if 4 x 2 is not at least 30% faster than 1 x 8.

Not in this brief: the mapped image (6), batch compile (7) and one runner for many functions (8) come after stage 5 and need a fresh measurement then; option 7 is the likely next step.

A runtime change makes every cache miss once (runtime objects, kept runners, junk oracles, judge stamp) whether the switch is on or off. It clears no verdict in a ledger **(inferred)**. The three runtimes and the config key go in one commit, and the default flips in the same proof round.

## F. Not verified

- The antivirus exclusion list (not readable), so "is the build folder excluded" is answered only by effect: a fresh exe costs 35 to 45 ms once.
- Saturn and GameCube runtimes: same reset code by reading, no sample measured. Saturn's guest memory is far smaller than 16 MB, so its gain is smaller **(inferred)**. Xbox 360 already resets by list.
- The byte-list form of stage 1 (the Xbox 360 pattern) on Dreamcast: the measured variant was the page list.
- A kept translator child, a batched ledger save and a split into several processes inside the real tool: measured only as throwaway patches or stand-alone scripts.
- One runner process for many functions: bounded from parts, not built.
- Cold-cache disk behaviour and prefetch: every read was warm.
- CPU cache counters: none taken.
- The mutation check and other games' verdicts: not run (that belongs to the fix).
- Whether a moved judge stamp makes a wave re-judge matched functions: reasoned from the code, not run.
- Failing functions: all 58 pass, so the cost and the early-exit path of a FAIL were not measured.
- Sample size: 58 functions, runs of 5 to 85 s, with about 3 CPUs' worth of someone else's load on laptop2 throughout.
- MAGNUS and the main laptop: nothing measured there.
- The 80,000-function case: ledger times measured at 80,000 rows; judge throughput at that scale is extrapolated.

## G. Landed: list reset and per-run constants

Coordinator-checked results of the fixer's proof on laptop2, 2026-11-29. Commits on private master: stage 1 `judge_list_reset` 31b9826e, stage 2 `judge_run_consts` c28de78c, both default ON in 4e5401ec.

- **Stage 1:** reset only what a vector wrote. **Stage 2:** per-run constants once per process, and the fail key only on a FAIL.
- **Identity:** 58 Tech Romancer functions, stock against each stage and against default-on, at 1 and 8 jobs: verdict, `check.json`, `work.c`, `actual.txt`, `actual_junk.txt`, and the oracle's `zero.txt` and `junk.txt` identical 58 of 58. The verify-after-every-reset check never fired. Full-copy fallback 0 of 22,636 list resets. Stage 2 keys (judge stamp, runner key, xemu key, oracle key, image name, sine table) are equal with the switch off and on. Mutation check: 582 kills on both builds, 848 mutants, 0 kills lost. PenPen, 100 functions at 8 jobs: 100 of 100 identical.
- **Times** (laptop2, same hour, stock to default-on): 1,263 to 500 ms per function at 1 job; 68.1 to 280.4 functions/min at 8 jobs; four runner runs 840 to 153 ms at 1 job. Stage 1 alone 211.9 functions/min at 8 jobs; stage 2 on top 278.4. A 7,461-function game at 8 jobs: about 110 min to about 27 min of judging (computed: 7,461 / 68.1 = 109.6 min; 7,461 / 280.4 = 26.6 min).
- **Saturn and GameCube:** code changed and compiled; every guest-memory write path was read and found to go through mark or tcrt_poke. NOT measured (no workspace on laptop2). The built-in end-of-run compare stops a run rather than give a verdict if a write is missed.
- **New behaviour:** a run stops with "the judge's files or config changed during this run" if judge files, runtime, config, compiler or a stamped state file change mid-run. Caches (runtime objects, kept runners, xemu key, judge stamp) miss once and refill as functions are next judged; kept junk oracles are reused; no re-judge wave is needed.
- **Known small fault:** the proof-only verify file loses a few lines when 8 runners append at once (231 run lines in one run; 398 of 400 on PenPen). The check itself works through the exit code.
- **Left:** ledger save, single Python process, translator process per function, then compile and link (about 129 ms of 317 at 1 job).

## H. Landed: batched ledger save and scratch deletion; process split stopped

Fixer's proof on laptop2, 2026-11-29, 58 Tech Romancer functions, 7,461-row ledger; commits checked on private master by the coordinator.

- **Stage 3, ledger saved at most every 5 s** (`ledger_save_s`: 5, default on; 286c494d, b8636f98). Identity: verdicts, all compared files and the final ledger identical (0 of 7,461 rows differ) at 1 and 8 jobs. 8 jobs: 198.9 to 202.3 became 310.7 to 316.4 functions/min; `job_finish` median 320 to 328 ms became 16 ms. 1 job: 85.9 to 88.3 became 101.2 to 102.4 functions/min. Killed-run check: the ledger loads; 13 of 20 finished functions were on disk, the other 7 are the up-to-5-second loss and are judged again. Trade: a verdict reaches the ledger up to 5 s late (the Game Monitor's function view lags by as much); the `--rows` file is still written per function.
- **Stage 4, scratch deleted at a recorded PASS** (`build_prune.on_translate_pass`, default on; 635315d4). Disk per passed function 1.503 MB became 0.007 MB (about 11 GB per 7,461-function game). No measurable time cost (297 to 300 against 316 functions/min, inside the 5% noise). Keeps `runs/ADDR` (check.json, work.c), `matched/ADDR.c` and `work/ADDR.c`; deletes the runner programs, kept runner and junk oracle, so a re-judge rebuilds them (one compile, two xemu runs). A FAIL keeps everything. The boot test, nativiser, refine and the Game Monitor read none of the deleted files (searched).
- **Stage 5, several judge processes: stopped on its own condition, not landed** (code on private branch `perf-judge2-split`, 17aa9b73). Functions/min, two runs each: 1x8 348.0 and 316.4; 2x4 331.4 and 278.4; 4x2 305.3 and 285.2; 4x4 294.9 and 322.2; 8x2 267.7 and 263.6. This contradicts the review's stand-alone estimate (696 at 8x2): with stages 1 to 4 in the real tool, more processes do not help, so the single Python process is not the limit now. What the limit is: not measured. Kept translator child: not built (it needs the split; a long-lived process cannot promise today's exact time-out and crash verdicts; the review measured no gain at 8 jobs).
- **End to end now:** about 297 to 316 functions/min at 1 process x 8 jobs on default-on master; a 7,461-function game is about 24 to 25 minutes of judging (extrapolated from 58 functions), from about 107 to 110 at the start of the day.
- **Revert per game** in `project.json`: `"ledger_save_s": 0` and `"build_prune": {"on_translate_pass": false}`.
- **Left:** what limits the judge at about 300 functions/min (not measured), compile and link (now the largest part), translator process per function (0.11 s, not built), batch compile (0.035 to 0.06 s, not built).
