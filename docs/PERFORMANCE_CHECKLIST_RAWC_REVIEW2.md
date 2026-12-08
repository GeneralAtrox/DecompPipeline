# Raw C: review of the remaining checklist rows (2026-11-29)

A reviewer measured this on laptop2 on 2026-11-29. **The coordinator has not re-run it**: every figure below is the reviewer's, taken as reported. Figures marked (inferred) were reasoned from other numbers, not measured. The checklist states that follow from it are in [PERFORMANCE_CHECKLIST.md](PERFORMANCE_CHECKLIST.md) (Raw C tables) and [PERFORMANCE_CHECKLIST_TIER2.md](PERFORMANCE_CHECKLIST_TIER2.md). Earlier detail: [log](PERFORMANCE_CHECKLIST_RAWC_LOG.md), [judge review](PERFORMANCE_CHECKLIST_RAWC_JUDGE.md).

Setup: laptop2 (i9-13900H: 6 P cores with 2 threads each, logical CPUs 0-11; 8 E cores, 12-19; 47.6 GB). Private master 602c20ef in a clean bench clone. Another user's windowed program ran throughout (1.1 to 1.3 cores on P cores; baseline load 1.6 to 2.6 cores). Every heavy run went through `tools/jobreg.py`, one at a time. Sample: 60 functions, rebuilt as the project's 58 harness folders plus the two the log names as the earlier sample's killed pair (the earlier `sample60.txt` was gone, so the order may differ). Ghidra side: `tools/bench_rawc.py`, 8 judge jobs, 300 s kill, `DP_GHIDRA_CTX_CAP=1`, `DP_ORACLE_STEP_MEMO=1`. Guards in all three runs: harness 58 of 58 equal to the project's, 0 files changed outside the run folder, steps and runs identical, 60 of 60 prepared. Judge: the bench's judge child on a private workspace copy, 58 of 58 PASS every run. Counters: `xperf` PROC_THREAD, LOADER, CSWITCH with InstructionRetired, TotalCycles, LLCMisses, LLCReference, paired per processor (0 negative deltas in 520,592 and 561,866 switches; 2.1% and 2.2% of switches had no counter record and were dropped; 4.0 to 4.2 GHz on CPUs 0-11 and 3.2 to 3.3 GHz on 12-19, as the two core types run).

## A. Noise: what one pair of runs can detect

Same setting twice (runs A and B):

| Figure | Spread |
|---|---|
| Ghidra side, script seconds summed over 60 functions (986.4 / 985.1) | 0.13% |
| Function seconds summed, all phases | 0.37% |
| Sampler emulation samples | 0.33% |
| Prepare wall (set by the longest function) | 1.6% |
| Bench functions/min | 1.5% |
| Java CPU seconds | 2.7% |
| One function's script time, 36 functions of 2 s or more | median 1.014; 10th to 90th percentile 0.886 to 1.363; mean deviation 13.8% |
| Judge inside the bench, wall for 58 functions | 1.5% |
| Judge alone, functions/min (305.2 / 319.5) | 4.6% |
| Judge alone, thread ms per function (1,220 / 1,218) | 0.2% |
| Judge alone, machine CPU ms per function | 13% (the other user's load moved) |

The log's earlier three-run sets at 8 slots spread 4.8% and 3.2%.

What one pair can detect:
- Ghidra side, script-seconds sum: 0.1% today; with the earlier triples, under 3% is not a finding from one pair.
- Bench functions/min and prepare wall are stable but blind: they are set by the longest function plus start-up.
- One function's time: under about 30% is not a finding.
- Judge functions/min on 58 functions: under about 10% is not a finding. Machine CPU is worse.
- The 5 to 8% differences seen earlier fit comparing wall, functions/min or single functions (inferred).

**Rule from now on.**
1. Ghidra-side comparisons use the **summed per-function script seconds**, with identical step counts (and runs) checked first.
2. Judge comparisons use **thread milliseconds per function** (translate + judge, summed).
3. Both are already in `bench.json` and the judge rows; `bench.txt` does not print them as headlines yet (brief G.4 below).
4. Sampler counts for a per-stage claim (0.33%). Interleave A, B, A only for a claim under 3%. Do not use machine CPU or wall on laptop2 while the other user's program runs.
5. Core pinning was not tried as a noise fix: placement changes the result itself, so it is a setting to test.

## B. The judge: bound and floor

58 functions, bytecode cached unless stated.

| Jobs | Functions/min | Wall ms/function | Thread ms/function | Threads busy | Translate | Build | Four runs | Rest (Python) | Judge process CPU |
|---|---|---|---|---|---|---|---|---|---|
| 1 | 107.3 | 559 | 534 | 95% | 124 | 175 | 158 | 77 | 0.20 core |
| 4 | 253.5 | 237 | 797 | 84% | 171 | 212 | 233 | 182 | 0.66 core |
| 8 | 305.2, 319.5 | 197, 188 | 1,220, 1,218 | 78%, 81% | 232, 227 | 298, 277 | 320, 332 | 370, 381 | 1.04, 1.02 core |
| 16 | 338.0 | 177 | 1,985 | 70% | 287 | 415 | 442 | 841 | 1.35 core |
| 8, as the bench runs it | 274.4 | 219 | 1,415 | 81% | 387 | 303 | 329 | 395 | 0.94 core |

At 8 jobs: machine 5.3 to 5.8 cores busy of 20 logical; disk 30 to 42 MB written with 0 to 1 ms of disk time; 24.7 GB RAM free; the scanner (`ekrn.exe`) and the kernel together about 57 and 71 ms of CPU per function at every job count. A neutral CPU-only Python child ran 135 / 179 / 213 / 278 ms at 1 / 4 / 8 / 16 at once; fresh-program starts per second were 81 / 201 / 266 / 293.

**The bound at 8 jobs is CPU, in two forms that meet at about 300 to 390 functions/min:**
1. Every child runs slower with eight at once although the machine is about 40% busy: the neutral child takes 1.58 times as long; translate stretches 1.85 times, build 1.64, runner runs 2.06. That is core speed (E cores, shared P cores, lower clock), not the judge's code. At 1,220 thread ms per function, 8 threads cannot beat 393 functions/min.
2. The judge's one Python process sits at 1.02 to 1.04 cores: its interpreter lock is saturated. 200 ms of CPU per function at 8 jobs, so 1 core / 0.200 s = 300 functions/min; threads wait for it 19 to 22% of the time.
- Not the bound: compiler process start, disk, memory.
- Not settled: why the process split showed no gain (both limits sit within 25% of each other, and those runs were 5 to 9 s with a start cost per process, inferred).
- **Bench artefact:** `bench_rawc.py` sets `PYTHONDONTWRITEBYTECODE=1` for the judge, so translate costs 387 against 230 thread ms and functions/min is 12% low. The bench understates the judge.

**Floor per function (today's design):** work at full core speed, measured at 1 job, is 534 ms of thread time, 731 ms of machine CPU. At 8 jobs, if a thread ran as fast as at 1: 534 / 8 = **67 ms per function** (896 functions/min); by CPU capacity about **75 ms** (inferred). Today 188 to 197 ms: **2.8 to 2.9 times the floor**. A 7,461-function game: 23.4 to 24.5 min today against 8.3 to 9.3 min. In a first Raw C pass prepare feeds the judge only 21.8 functions/min, so its speed matters for a re-judge of a whole game.

## C. Ghidra side: counters, the 30%, the floor

4 slots (run C) against 8 slots (runs A, B), same 60 functions and steps:

| | 4 slots | 8 slots | Change |
|---|---|---|---|
| Script seconds, sum | 805.3 | 986.4, 985.1 | +22.4% |
| of which emulation | 501 | 558, 555 | +11% |
| of which our script code | 214 | 303, 308 | +43% |
| of which decompile | 51 | 77, 76 | +49% |
| of which emulator access | 37 | 44, 42 | +15% |
| Java CPU seconds | 1,089 | 1,524, 1,483 | +38% |
| One function, 8-slot over 4-slot, median of 32 of 2 s or more | | | 1.62 to 1.67 |
| The two longest functions | 236, 202 | 243, 214 and 235, 207 | 0 to 6% |

The emulation split (decode / p-code generation / execution / tracker / unmarked) is the same at both: about 45 / 33 / 13.5 / 7 / 2.3%.

Counters, Java threads only, 12 s window at 90 s (at 8 slots the queue was thinning: 5 to 6 JVMs busy, 4 at 4 slots; 5.8 Java cores busy in both):

| Where the thread ran | Share of Java time, 4 / 8 slots | GHz | Instructions per cycle | Billion instr/s | LLC misses per 1,000 instr |
|---|---|---|---|---|---|
| P core, sibling idle | 35.1% / 29.7% | 4.24 / 4.12 | 1.97 / 1.88 | 8.34 / 7.76 | 3.13 / 3.62 |
| P core, sibling busy | 11.8% / 17.6% | 4.10 / 3.97 | 1.45 / 1.40 | 5.94 / 5.55 | 3.00 / 3.41 |
| E core | **53.1% / 52.7%** | 3.32 / 3.24 | 1.33 / 1.23 | 4.43 / 3.98 | 4.64 / 4.90 |
| All Java | | | | 5.98 / 5.38 (-10.1%) | |

P cores were idle 72 to 75% of the time; GC 1.0 to 1.1% of script time.

**What is explained and what is not.**
1. **Emulation (+11%) is explained:** a Java core-second does 10.1% less work with 5 to 6 JVMs busy than with 4. Clock is 2.4 to 3.0% lower, instructions per cycle 3.6 to 8.0% lower (cache misses per instruction up 6 to 16%), about 2.1% from more time on a shared P core. About 5% per extra busy JVM, the log's slope of 6% per worker.
2. **The larger part of today's +22% is not explained:** our script code +43% and decompile +49%, concentrated in short functions (median 1.6 times slower; the two long ones 0 to 6%). Counters do not explain it. Candidate (inferred, not measured): JVM warm-up, 8 servers each warming over 7.5 functions instead of 15; if so it shrinks on a full game.
3. **E-core finding (new):** 53% of Java time ran on E cores, where a thread does 0.51 to 0.53 of a P core's work, while P cores sat idle. A standing loss at every worker count, not part of the 4-to-8 rise. Cause not measured (below-normal priority, power plan, or the other user's program). The earlier pin trial that found no gain inferred the CPU numbering; the clocks confirm 0-11 are P threads in pairs, 12-19 E cores.
- About 8 GB/s of cache-line traffic, 128 million LLC misses a second, the same at 4 and 8 slots (inferred from the count).

**Floor per function, Ghidra side** (8 slots, runs A and B): today 19.05 s of worker time: script 16.43 (emulation 9.28, our script code 5.10, decompile 1.28, emulator access 0.71) plus 2.62 outside it (JVM start share 1.43, open + project + program 1.45 with start-up, post 0.10); 4.94 h for 7,461 functions. Emulation by phase: decode 4.18 s, p-code generation 3.02, execution 1.24, tracker 0.63, unmarked 0.21.
- **Decode and generation done once per instruction (the user's decision):** 19.05 - 7.20 = **11.85 s**, 62% of today, 3.07 h a game. A bound: a cache still pays its lookups.
- Further, no decision (tail and small memos about 1.5 s, TcServe date checks 0.37 s): about **10.0 s**. Today is 1.6 to 1.9 times the floor.
- On a P core running alone the script work would take 0.69 of today's time (about 5 s less), but only 5 to 6 workers fit there.

## D. The nine old "in use" ticks

| Row | Evidence | State now |
|---|---|---|
| Asynchronous processing | Judge capacity 305 to 320 functions/min against prepare's 21.8: a harness never queues; follow scan 38 ms per function. Gain under 0.04 s per function, no wall | stands |
| Pipelining | The 12.1 against 19.9 min figure predates the judge's speed-up. `machine_size.plan()` on laptop2 now gives 7 slots and 7 jobs (8 and 6 at share 0.9; 6 slots when 3 cores are busy), holding 40% of cores for a judge needing about 0.2 core. 7 against 8 slots is about 35 min a game, 6 against 8 about 79 min (interpolated, not measured in overlap) | **reopened** |
| Memoisation | Gain left is measured: TcServe date re-checks 0.37 s per function; callees decompiled again per caller up to 1.0 s; identical functions across games at most 22.1% of prepares | **reopened** |
| Precomputation | Runtime objects once holds, but each request still spends 1.45 s in open + project + program (7.6% of function time). Whether a served slot can keep them open was not read | **reopened** (not settled) |
| Incremental computation | Turning on any one of `ghidra_ctx_cap`, `oracle_step_memo`, `oracle_tail_memo`, `oracle_small_memo` makes 58 of 58 harnesses "old stamp" (0 of 58 with none on) although the bytes are equal 58 of 58. A full re-prepare is 4.9 h a game | **reopened** |
| Network optimisation | No network call on the per-function path; 3.5 to 6.3 KB/s during judge runs against 1.0 to 3.8 KB/s idle | stands |
| Task partitioning | Serial part under 1 s; best order saves under 1% (98 to 130 s a game); 60 of 60 finish inside the kill | stands |
| Profiling and hotspots | Sampler marks 97.7 to 97.9% of emulation samples; the judge's bound and core placement are now measured. One gap: the bench's judge figure is 12% low | stands |
| Execution time and throughput | Summed stage times repeat to 0.1 to 0.4%; work counters identical. Headline functions/min is blind (A) | stands (print the sums) |

Five stand, four reopened.

## E. Rows still open, and the one new tick

Measured, gain left, what would close it:

| Row | Measurement | Gain left | What would close it |
|---|---|---|---|
| Multiprocessing | Judge process at 1.02 to 1.04 cores; threads 78 to 81% busy | up to 0.04 s per function | The split measured on 500 or more functions with a ledger |
| Distributed computing | none (MAGNUS unreachable) | a second machine's slots | A function list split over two hosts, or a stated reason |
| CPU cache locality | LLC misses per 1,000 instr 3.0 to 3.6 (P), 4.6 to 4.9 (E); up 6 to 16% from 4 to 6 busy JVMs | up to 5.5% of emulation; the lever is the decode cache | A capture at 8 fully busy, then a reason that layout is Ghidra's |
| Data structures | prepare script not measured inside | unknown | An allocation profile of the script side |
| Algorithmic complexity | decode 44.5 to 45.1%, generation 32.5 to 33.0% of emulation | 7.2 s per function | The user's decision on a decode cache |
| Batch processing | translate 124 ms at 1 job, 230 at 8; build 175 and 288 | 0.11 s at 1 job; about 0.03 s wall at 8 (inferred) | A kept translator child measured in the tool |
| Prefetching | disk read time 0 to 1 ms per warm run; a harness is 1.17 MB on NVMe | 0.002 s or less: **a computed bound, not a measurement, so it stays open** | A cold run |
| Memory-mapped files | not re-measured | 0.07 s at 1 job, 0.02 s at 8 (inside the judge's 4.6% noise) | Thread-ms comparison (0.2% noise) |
| Compression | not re-measured | 0 s; 8.7 GB a game | NTFS compression tried on one real run |
| Load balancing, Scheduling | a function's time varies 14% between identical runs | under 1% | A cost estimate before prepare, or a decision that 1% is not worth it |
| Resource utilisation | 53% of Java time on E cores, P cores 72 to 75% idle | prepare up to 3.4 s per function (estimate) | The placement trial (G.1) |
| Memory throughput | about 8 GB/s at 5.8 Java cores (inferred) | unknown at 8 to 10 busy | A capture with 8 busy on a queue of 150 or more functions |
| I/O throughput and latency | judge 30 to 42 MB, 0 to 1 ms of disk time; prepare side not measured | none seen on the judge | Disk counters during a prepare run |

**New tick: Cache hit/miss rates.** Taken with per-processor pairing, 0 negative deltas; nothing left in the measuring itself. What it found sits under Resource utilisation and CPU cache locality.

Second tier (all stay open; floor known, gap not closed): Theoretical floor (judge 67 to 75 ms against 188 to 197 ms; prepare 10.0 to 11.85 s against 19.05 s), Work that need not be done (58 of 58 stale per switch; 4.9 h a game), Hardware performance counters (TLB, branches, false sharing, translator and judge not taken), Compile once, reuse (decode + generation 77.6% of emulation, 7.2 s per function).

**Counts.** First tier Raw C: 30 - 4 reopened + 1 new = **27 ticked, 18 open**.

## F. Options, ranked

Per function is worker time at 8 slots (Ghidra side) or wall at 8 jobs (judge); per game is 7,461 functions on laptop2.

| # | Option | Per function | Per game | Risk | User's decision? |
|---|---|---|---|---|---|
| 1 | Decode and p-code cache in the emulator | up to 7.2 s | up to 112 min | A different engine path under the answer key | **Yes** |
| 2 | Ghidra JVMs on P cores first | up to 3.4 s (estimate) | up to 54 min | Low; an earlier pin trial found nothing, numbering unverified | No |
| 3 | Restamp route for the four config switches | 19.05 s not re-prepared | 4.9 h, once per game per switch | Medium: a stamp given without a prepare, on a sample proof | No |
| 4 | Slots' share in overlap | | 35 to 79 min (interpolated) | Low | No |
| 5 | Open + project + program per request | up to 1.45 s | up to 22 min | Not read | No |
| 6 | Callees not decompiled again per caller | up to 1.0 s | up to 16 min | Medium: a cache across requests | No |
| 7 | TcServe script-date checks | 0.37 s | 5.8 min | Low; a `perf-serve` trial was in the registry, result not read | No |
| 8 | Judge: several processes or a kept translator child | 0.03 to 0.04 s | 4 to 5 min per re-judge | Medium | No |
| 9 | Judge: batch compile, mapped image | 0.02 to 0.06 s | 2 to 7 min per re-judge | Low | No |
| 10 | Scanner exclusion for build folders | under 0.04 s wall | under 5 min per re-judge | Security setting | **Yes** |
| 11 | Fewer vectors, sooner loop cut, budget matching step cost, `/Od` | 0.015 s (judge); hours on loop functions | | Changes the answer key | **Yes** |
| 12 | Patched Ghidra | not sized | | | **Yes** |
| 13 | Shared store of identical functions across games | at most 22.1% of prepares | | A redesign of the stamp key | No |

## G. Fix briefs (no-decision items, trial first)

Left out as small against their proof cost: options 8 and 9, longest-first scheduling.
- **G.1 Core placement for the Ghidra JVMs.** `core/ghidra_server.py` (`jvm_env()` and the server start); switch `ghidra_core_placement`, default off; trial values: normal priority, affinity of one thread per P core (0, 2, 4, 6, 8, 10) for the first six slots. Read the CPU layout from Windows (efficiency class), never a fixed list. Not in a stamp scope. Proof under 10 min: two 60-function runs, off then on, harness 58 of 58 equal, script-seconds sum compared (noise 0.13%). Stop if gain under 5% or the other user's program visibly loses P cores.
- **G.2 Restamp route for flag scopes.** `tools/selective_restamp.py` `--change flag:<scope>` with an empty "can differ" set; sample prepared with the switch on, every harness byte-equal required, then the rest get today's stamp. Dry run by default. Refuse on the first differing byte. Proof: a Tech Romancer copy, `ghidra_ctx_cap` on, sample of 58, then the freshness scan reads 0 stale where it read 58.
- **G.3 Slots' share in overlap.** `tools/machine_size.py` `SLOT_SHARE` as config `slot_share`, default 0.6, trial 0.9; the plan never returns fewer than 1 judge job. Proof: one overlapped 60-function wave per share; stop if the judge ends with a backlog or the gain is under 5%.
- **G.4 The bench reports what repeats.** `tools/bench_rawc.py` (at the 400-line limit, so summary lines move to `tools/bench_samples.py`): print the script-seconds sum, function-seconds sum and judge thread ms per function as headlines; give the judge child a bytecode cache folder inside the run folder instead of `PYTHONDONTWRITEBYTECODE=1`. Proof: translate thread ms falls from about 387 to about 230.

## H. Not verified

- 8 JVMs fully busy, and 10 slots (the queue thins after about 70 s).
- Why 53% of Java time lands on E cores.
- That JVM warm-up causes the +43% script code and +49% decompile, and that it shrinks on a full game.
- Run A's counter window caught server start-up and is not used.
- The judge with `--record` and a 7,461-row ledger; failing functions (all 58 pass); the split into several judge processes.
- A production run's own bytecode cache state (the reviewer's was a private folder).
- Translator and judge hardware counters; TLB, branch and false-sharing counters anywhere.
- What open + project + program (1.45 s) does.
- Whether new games get `ghidra_ctx_cap` and `oracle_step_memo` set at onboarding (defaults are false).
- The sample's order against the lost `sample60.txt`.
- Saturn, GameCube, MAGNUS, the main laptop: nothing measured.
- The old-stamp finding was confirmed by reading and the stamp trial only; no re-prepare was run.

## Landed after the review (2026-11-29)

The fixer's proofs are from laptop2. The coordinator checked that the commits are on master and that the default is off, and has not re-run the trials.

- **Bench headline (45eb3ead, 516237c8).** `tools/bench_rawc.py` now prints script seconds summed, function seconds summed and judge thread ms per function first. Bytecode is cached in the run folder. Judge translate went from 387 to 271.9 ms per function; judge thread ms from 1,415 to 1,305.
- **Core placement (`ghidra_core_placement`, values false / "normal" / "pcore", `core/core_placement.py`, default false; ab05e363): tried and ruled out on laptop2.** Off: 976.3 script seconds summed. Pinned to P cores: 1,159.5, which is 18.8% slower. Harnesses 58 of 58 equal; steps 132,136,038 and runs 27,208 identical. The JVMs were already at normal priority, so "normal" changes nothing. The other user's process kept its CPU (1.21 against 1.20 cores). The review's "up to 54 min a game" estimate is withdrawn. Why Java time lands on E cores is still unexplained; re-measure per machine at rollout.
- **Flag-scope restamp (`tools/restamp_flags.py`, 82678a7e; dry run unless `--apply`).** On a copy of Tech Romancer with `ghidra_ctx_cap` on: 8 of 8 sample harnesses byte-equal, 50 restamped without a prepare, freshness scan 58 stale to 0 of 58. Turning on a Ghidra switch no longer costs a 4.9-hour re-prepare per game. Not run on a whole game.
- **Not done:** the `slot_share` trial (SLOT_SHARE is still 0.6).

## Row measurements (2026-11-29)

A measurer's runs on laptop2 (Tech Romancer `decomp`, read only; the same 58 harnesses and 60 functions as the review; each measured once; the coordinator has not re-run them). Bench clone at private master 4b02b2a0. Every heavy run went through `tools/jobreg.py run`, one at a time. Noise to beat: script-seconds sum 0.13-3%, judge thread-ms 0.2% (1.7% across two warm judge passes). Per game = 7,461 functions. Full notes: `.work/checklist-1129/rawc-rows-measured.md` (not committed).

| Row | Measured | Result |
|---|---|---|
| I/O throughput and latency (prepare) | 60 functions, 5 slots, typeperf each second | Disk busy 2.2% (p95 10.5%, max 47%), queue 0.044 (p95 0.21), read latency 0.18 ms, write 0.33 ms, 3.8 MB/s read, 4.2 MB/s write. Bound 7.2 s of 325 s, at most 0.12 s per function. Open: not zero, and the writes are not named |
| Prefetching (judge, cold against warm) | 58 functions, 8 jobs, copy made with `robocopy /J`, then cold and warm passes | Cold 1,158 thread-ms per function; warm 1,151 and 1,171. Cold read 61.3 MB in 158 reads, 0 ms read time. Nothing to hide |
| Compression (NTFS) | `compact /c /s` on the workspace copy, scratch created compressed | Workspace 83.2 to 44.6 MB (1.9:1); scratch 99.5 to 66.3 MB (1.5:1). Judge 1,145 thread-ms against 1,151 and 1,171: space only, no speed |
| CPU cache locality | xperf PMC window 12.2 s, 160 functions, 8 slots all busy | P cores IPC 0.76, 5.11 misses per 1,000 instructions; E cores IPC 0.79, 5.21. Layout is Ghidra's; only lever is the decode cache |
| Memory throughput | same window plus typeperf | About 12 GB/s computed (148 GB in 12.2 s; 16 GB/s with other processes), 17.3 GB free (low 16.3), 164 hard faults/s, CPU 70%. No bandwidth or paging limit |
| Hardware performance counters (second tier) | same window | Instructions, cycles and LLC now taken at 8 busy. TLB, branch, false-sharing, translator and judge counters not captured: open |
| Data structures | JFR (`GHIDRA_HEADLESS_JAVA_OPTIONS`), same run as I/O | GC 10.1 s = 1.06% of 954.7 s script time. Top allocators Ghidra's decoder: `ParserWalker.<init>` 20.6%, `getFixedHandle` 6.5%, `PcodeEmitObjects.dump` 4.9%; none of our sites in the top five |
| Load balancing / Scheduling | list-scheduling replay of PenPen `prepare_timing.jsonl` (5,649 functions), seed 1129 | Pre-prepare estimate against script seconds, Spearman: bytes 0.648, blocks 0.599, loops 0.487. 640-function list: longest-first (true times) saves 35 s (6%) at 5 slots, 104 s (24%) at 8; bytes-first is worse than address order (+93 s at 5, +49 s at 8). Whole game as one list: 5 s and 13 s (0.1-0.4%). As 640-lists: about 7 min at 5 slots, 20 min at 8. Open |
| Memory-mapped files, Batch processing | searched 4b02b2a0 for a switch | None exists; both need code. Bounds from the judge review: mapped 0.07 s at 1 job, 0.02 s at 8; batch 0.11 s at 1 job, about 0.03 s at 8 |

Not measured: no A/B repeats (one run each); JFR's own overhead not separated; the IPC fall from 5-6 to 8 JVMs is not attributed (function mix differs); one seed for the scheduling replay, with a function's time rising with concurrency not modelled; the other user's `runblack-windowed.exe` load is inside "other processes"; peak space not sampled.

Found, not fixed: `tools/bench_rawc.py` line 307 raises `JSONDecodeError` on an empty line in `prepare_timing.jsonl` when `--prepare-s` cuts prepare short, so no `bench.json` is written for that run.


## Second pass on the open rows (2026-11-29, laptop2)

By a measurer, not re-run by the coordinator, one run: `tools/bench_rawc.py`, Tech Romancer `decomp` (read only), 60 functions, 5 slots, kill 300 s, code at 3633807c. Another user's `RivalStarsHorseRacing.exe` and `runblack-windowed.exe` were running (4.9 cores busy, 19.4 GB free), so timings are not comparable with earlier runs; only byte and file counts are used. rc 0, 59 prepared, 1 at the 300 s limit. No ticks were applied; counts stay 31 of 45 and 138 of 177.

- **I/O (open).** Bytes per process, read / write MB: java.exe x10 751 / 389; prepare_list 378 / 238; judge child 681 / 172; bench 154 / 65; decompile.exe x40 11 / 41. Files created 746 MB: 5 slot copies 474.2 MB (5 x 47.4 by `_refresh_copy`, `core/ghidra.py:224-233`, plus about the same again written by Ghidra into each slot on first open; fresh once per catalog change, `_copy_is_fresh` `:218-221`; the bench pays it every run); Ghidra cache 61.0 MB (6 MB per JVM start); `vectors.txt` 54.9 MB and `expected.txt` 11.4 MB (the product); judge scratch 72.9 MB (judge, not prepare). 95 short-lived files (74 are prepare_new staging renames). The second 47 MB per slot is inferred, not traced.
- **Load balancing and Scheduling (open).** PenPen `state/prepare_timing.jsonl`: 6,028 records, 5,847 functions, 180 with two or more. Replay as one list, seconds, at 5 slots / 8 slots: address order 1,825 / 1,192; production 1,824 / 1,183; previous-time first 1,662 / 1,042; true longest-first and bound 1,657 / 1,036. Previous-time order is within 5 to 6 s of the bound and saves 163 s (9%) at 5 and 150 s (13%) at 8 on such a list. Re-prepares are 3% of PenPen's functions, and flag switches restamp instead of re-preparing.
- **Multiprocessing (open).** Needs code (see the row). Bound up to 0.04 s a function, 4 to 5 min per whole re-judge of a 7,461-function game.
- **Pipelining and Multicore (open, user's decision on the cap).** `machine_size.plan()`, overlap plan (slots, jobs): now 5, 5; 0 busy 5, 10; 3 busy 5, 7; cap 8, 19.4 GB free, 2 busy 5, 8; cap 8, 30 or 38 GB free, 2 busy 7, 6. At cap 5 nothing is left; cap 5 against 8 is +21% (PenPen 640) to +41% (Tech Romancer 60) steady functions/min. The bench cannot overlap, so the plan was not exercised.
- **Memoisation, Precomputation, Incremental computation, Resource utilisation (open):** each is down to the single left-over item in its row.
- Not measured: the pipe and socket I/O is inside psutil's per-process counts, so the process table overstates file I/O; files shorter-lived than 4 s were missed except by the counters; one seed and 180 functions for the replay. laptop2 was cleaned afterwards (peak held about 0.85 GB).
