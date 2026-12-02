# Performance fundamentals checklist

The user's rule (2026-11-28): every pipeline step is put through the list below, and each item is ticked off only when **verified**. "In theory, we get to the best by using every way possible." The research is for the whole pipeline, so every fix must be game-agnostic, and shared code goes in one library (the seven requirements of 2026-11-26 in the user feedback ledger).

**Verified** was tightened by the user on 2026-11-28: "I want everything understood and tested. If its impossible to increase efficiency anymore, then that concept can be checked off. Its important we think about even the smallest improvements, because if you have 80,000 functions to go through, an improvement of 0.1 seconds adds up." So a tick now means one of two things: the technique has been tested on this step and no further gain is left in it (with the measurement that shows it), or there is a stated reason it cannot help that step. "In use" alone is not a tick: a technique that is in use but could still give more stays **open**, with what is left written beside it. **Open** also means not met, partly met, or not measured. "Not measured" is never a tick.

**Small gains count.** Savings are judged per function across a whole queue, not per run: 0.1 s on each of 80,000 functions is 2.2 hours of work. Nothing is dropped for being small; it is ranked by its total over the queue.

## Where each step stands

| Step | Verified | Open | Looked at |
|---|---|---|---|
| Raw C (Ghidra prepare, translate, judge) | 8 of 45 stand (do not apply, each with a reason); 12 more were ticked as "in use or tested" under the earlier rule and must be re-checked for remaining gain | 25, plus those 12 until re-checked | 2026-11-28, on Tech Romancer's estimate on laptop2 |
| Onboard (its other stages) | 0 | all | not yet |
| Boot to main menu | 0 | all | not yet |
| Nativiser and benchmark | 0 | all | not yet |
| Playtest loop builds, 60 fps check, Release | 0 | all | not yet |

## Plan

Agreed direction (the user, 2026-11-28): research and benchmarking first, then apply the techniques.

1. **Measure what decides the order.** Read-only, started 2026-11-28: how much of a new game is code already seen (inside the game and across our games); what the runner does in its fixed 2 seconds; what separates the slow and time-limit functions from the rest.
2. **Make the benchmark repeatable.** One command, a fixed sample of functions, the same numbers every time (functions a minute, time per phase, worker busy share, GB written), kept per machine. Every later change is shown before and after on it. Needs timing marks inside the Ghidra script and a run at 5, 6 and 8 workers on laptop2 (about an hour of that machine).
3. **Apply, highest cost first, automation first, one change at a time.** Each change is switchable, proven by the judge giving the same verdicts, and shown on the benchmark. Order is set by step 1 and 2's numbers, not guessed.
4. **Tick the checklist** as each item is verified, then do the same for the other pipeline steps.

## First measurements, 2026-11-28

Plan step 1. Read-only, by a study agent; not re-run by the coordinator.

**Repeated code.** Functions compared by their machine code with addresses masked (the same idea as `core/xmatch.py` `normalize`).

| Game | Functions | Repeats of another function in the same game | Share of bytes |
|---|---|---|---|
| Tech Romancer | 7,459 | 578 (7.7%) | 0.9% |
| Power Stone 2 | 9,645 | 555 (5.8%) | 0.8% |
| Power Stone 1 | 5,314 | 305 (5.7%) | 0.7% |
| Vigilante 8 | 5,376 | 1,196 (22.2%) | 7.0% |
| Toy Commander | 4,182 | 251 (6.0%) | 0.7% |

- Tech Romancer against the other four: 1,812 of its functions (24.3%) appear in at least one of them, but they are small: 8.2% of its bytes. Among functions of 40 bytes or more, 13.3%.
- All five together: 31,976 functions, 24,922 distinct. A shared store would have saved at most 22.1% of prepares and 6.8% of bytes.
- Equal code is necessary for reuse, not enough: a prepare is also keyed on the function's address (the vector seed), its callees' results, the catalog and the binary (`core/oracle_stamp.py`). So a shared store is a redesign of that key, for a gain of at most about a fifth. **Standing: worth less than first thought; not first in the order.**
- Matching by masked code across projects already exists for reusing matched C (`core/xmatch.py`, `xproject.py`, `core/lookalike.py`); nothing reuses prepare results across games.

**The runner's fixed 2 seconds.** A `runner.exe` is compiled for every function (`core/check.py`). On start it reads the game image into 16 MB of memory, builds a code map and loads a 1 MB table, the same for every function of a game. Then for every test vector it copies the whole 16 MB again (`tc_rt.c` `tcrt_reset`), about 100 times a function. The source does not account for the full 2 seconds: part may be the virus scanner checking each freshly built program (`core/build_prune.py` notes this). **Standing: time the start against the run before building anything.** One process for many functions is possible only if function code is loaded instead of linked in, and a dozen run flags are reset.

**Slow functions.** Of 60 sampled, 2 hit the 900 s limit and 4 took 79 to 455 s.

- Size does not predict it: two of the slow ones are 28 and 38 bytes.
- Loops do, partly: 5 of the 6 slow ones contain a loop, against 10 of the 54 fast ones. The three heaviest also have 71 to 101 floating-point instructions.
- There are no timing marks inside the script phase (`core/prepare_timing.py` has only its start and end). Marks would go in `TcPrepare.java` and `TcOracle.java`.
- Five other rows were Ghidra failing to launch for about 1,000 s each, then succeeding on a re-run; cause unknown.

## Techniques beyond the list

The list above is general. These fit this pipeline in particular. All are ideas from 2026-11-28: none is measured, none is built, and each needs the same verified tick as the rest.

| Technique | What it would do | Standing |
|---|---|---|
| Reuse across games by content | Key every prepared function by its code bytes with addresses masked, and keep the result in one store all games share. Library code (Shinobi, Kamui, ADX) repeats between games built on the same SDK, and duplicates repeat inside one game. A function seen before costs nothing | Not measured: the share of repeats per game is unknown. Likely the largest win for the whole pipeline |
| Three machines on one run | Split the function list between laptop2, MAGNUS and the main laptop and merge the rows | The merge exists (`--merge-from`); the split does not. The main laptop is barred from heavy work by the user's own rule, so that part is his decision. MAGNUS is slower and was unreachable on 2026-11-28 |
| First results first | Prepare what the boot path needs before the rest, so Boot to main menu can start hours before Raw C finishes | Not built. Shortens the wait for the first useful result, not the total |
| Reuse the emulator between test runs | Build it once per function and reset its state, instead of a new one for each run | Dropped, 2026-11-28: the benchmark measured building the emulator at 3 s of 1,952 s, so there is nothing to save |
| A faster answer key | Make the test vectors with a purpose-built SH-4 interpreter instead of Ghidra's general emulator, proven equal to Ghidra on a sample | Not built. Large change to the judge's answer key, so a design decision |
| Helpers that stay open | One compiler and one runner process that take many functions, instead of one of each per function | Not built. Removes the fixed 2 seconds per function |
| Work in memory | Keep judge scratch on a RAM disk and write only the kept results to the drive | Not built. laptop2 has the memory. Mostly saves disk (6 GB or more); the drives are SSDs, so the time gain is expected to be small. Not measured |
| Tuning the Java side | Heap size, garbage collector and worker count set for the machine | Not measured. Ghidra runs on its defaults |
| Predict the slow ones | Estimate a function's cost from its size and loops, schedule the heavy ones first and give them their own limit | Not built |
| Fewer vectors where safe | Fewer than 48 + 48 runs for trivial functions | The user's decision: it weakens the proof |
| GPU | Run the emulation on the graphics card | Does not fit: the work is branchy, one instruction at a time, inside Ghidra's Java code. It would mean rewriting the emulator, with no expectation of a gain |
| Virtual machines | Run workers in virtual machines | Does not speed anything up; it adds overhead. Only useful for isolation |
| CPU cache | Arrange data so the processor's cache is used well | Not ours to arrange inside Ghidra. It applies to our own runner and translator, where nothing has been profiled yet |

## Raw C

Evidence is two study agents' reading of the code and of laptop2's timing log on 2026-11-28, plus a 10-function timing of translate and judge. The coordinator checked only that the fixed caps named are in `tools/machine_size.py`. Nothing here has been fixed.

### 1. Parallelism and concurrency

| Fundamental | State | Evidence, or what is missing |
|---|---|---|
| Multicore | open | Measured: 6 workers gives the same 7.4 functions a minute as 5, because four functions that run to the time limit set the wall time. 8 workers does not start (Ghidra start-up error, twice). So more workers is not a gain until the slow functions and the start-up fault are dealt with |
| Multithreading | verified | Does not apply to prepare (one function per Ghidra JVM); judge jobs already run as a thread pool (`tools/translate_backlog.py`) |
| Multiprocessing | open | One process per Ghidra worker is in place. The judge starts a new translator, compiler and runner process for every function |
| SIMD / vectorisation | verified | Does not apply: the heavy work is p-code emulation inside Ghidra, not our code |
| GPU acceleration | verified | Does not apply: branchy per-vector emulation, and the judge is bit-exact |
| Distributed computing | open | Not met: one `--host` per run (`tools/AutoOnboard/autoonboard.py`); nothing splits the function list across machines |
| Asynchronous processing | verified | Met: the judge is fed each harness as it lands (`tools/wave_game.py`, `translate_backlog --follow`) |
| Pipelining | verified | Met and measured: prepare and judge overlapping took 12.1 min against 19.9 min one after the other, on 120 PenPen functions (`tools/machine_size.py` docstring) |

### 2. Memory optimisation

| Fundamental | State | Evidence, or what is missing |
|---|---|---|
| CPU cache locality | open | Not measured: no profiler data exists for the prepare script |
| Memory bandwidth | open | Not measured |
| Memory alignment | verified | Does not apply: memory layout is the JVM's, not ours |
| Memory allocation | verified | Measured 2026-11-28 by the benchmark: building the emulator is 3 s of 1,952 s of prepare time, so it is not a cost. The earlier reading (most of a function is set-up) was wrong. Inside the judge's runner, though, 0.43 s of a 0.51 s run is copying 16 MB of memory once per test vector: see Batch processing |
| Zero-copy processing | verified | Does not apply: each harness is written once as text and read once |
| NUMA awareness | verified | Does not apply: single-socket laptops |
| Data structures | open | Not measured inside the prepare script |

### 3. Computational efficiency

| Fundamental | State | Evidence, or what is missing |
|---|---|---|
| Algorithmic complexity | open | Now located, not solved: the time is the emulated test-vector runs (vectors pass 1,213 s of the sample; emulation 919 s by kind). Four of 60 functions do not finish their vectors in 300 s. Why those four run so long is the next question |
| Memoisation | verified | Met: current harnesses and refusals with the same inputs are skipped (`tools/prepare_list.py`); the job registry reuses finished jobs |
| Precomputation | verified | Met: the runtime objects are compiled once per content, not per function (`check.py`) |
| Batch processing | open | Not met: one function per Ghidra call and one runner per function. The runner costs a fixed 2.1 to 2.3 s whatever the function, 74% of judge time |
| Compiler optimisation | verified | Met and measured: `/O1`, and the compiler is 0.27 s of 2.9 s per function, so little is left to win there |
| Reduced precision | verified | Does not apply: the judge compares bit for bit |
| Early termination | open | Not met: always 48 + 48 vectors per function. Deciding a pass on fewer would weaken the proof, so it is the user's decision |
| Incremental computation | verified | Met: a stopped run resumes where it was; only changed functions are redone |
| Hardware acceleration | verified | Does not apply, for the same reason as GPU |

### 4. I/O optimisation

| Fundamental | State | Evidence, or what is missing |
|---|---|---|
| Buffering | open | Not measured: the runner's read pattern is unexamined |
| Prefetching | open | Not measured |
| Memory-mapped files | open | Not measured |
| SSD / NVMe storage | open | Not checked: the build machine's drive type was assumed, not read |
| Compression | open | Not met: about 0.9 MB of text vectors per function is stored as is (about 7 GB for 7,341 functions), and judge scratch is never deleted (the two studies put it at 6 to 18 GB) |
| Network optimisation | verified | Met: results stay on the build machine; only a short verdict crosses the network |

### 5. Workload orchestration

| Fundamental | State | Evidence, or what is missing |
|---|---|---|
| Load balancing | open | Not met: one 455 s function holds a worker while the others drain; small on a full run |
| Task partitioning | verified | Met: each function is an independent unit, queued callees first (`tools/prepare_list.py`) |
| Lock contention | open | Not measured: the ledger is saved under a file lock on every recorded pass |
| Thread affinity | open | Not measured: none is set, and whether it would help is unknown |
| Scheduling | open | Partly: first-in first-out, callees first; only the known slow class goes last. Longest-first is not used |
| Resource utilisation | open | Not measured: workers were recorded 52 to 75% busy on an earlier game and the cause was never found |
| Synchronisation overhead | open | Not measured |

### 6. Performance measurement

| Fundamental | State | Evidence, or what is missing |
|---|---|---|
| Profiling and hotspots | verified | Met since 2026-11-28: `tools/bench_rawc.py` times each pass inside the Ghidra script and each part of the judge, on a fixed 60-function sample |
| CPU and GPU utilisation | verified | Measured by the benchmark: 66.9% during prepare and 71.6% during the judge at 5 workers on laptop2; worker busy share 0.77 to 1.00. No GPU work exists |
| Cache hit/miss rates | open | Missing |
| Memory throughput | open | Missing |
| I/O throughput and latency | open | Missing |
| Execution time and throughput | verified | Met: per-phase times for every prepare (`prepare_timing.jsonl`) and the estimate stage |
| Scaling efficiency | open | Partly: two valid points on this sample (5 and 6 workers, no gain); 8 workers failed to start |
| Amdahl and Gustafson | open | Not measured: the serial share of a run is unknown (inferred under 1%) |

### Biggest open items for Raw C, by cost

1. **Functions that hit the time limit are left out of the forecast.** 2 of 60 sampled functions did. Scaled up that is about 245 functions and roughly 5 more hours on 5 workers (inferred from a small sample).
2. **Unexplained slow functions.** 4 of 58 take most of the prepare time and nobody knows why; timing marks inside the script come first.
3. **Loops driven by random test values.** See "Slow-function study" below: a few functions run many test runs to the 500,000-step limit, and the budget meant to stop them fires after the kill. (This item used to read "a new emulator per vector run"; the benchmark disproved that: 3 s.)
4. **Worker count.** 5 on a 20-thread, 48 GB machine; about 3 hours if 8 fit (inferred), and no scaling measurement above 5.
5. **One machine per run.** Up to half the time with a second equal machine.
6. **A runner process per function.** About 4.4 core-hours of fixed start-up across 7,341 functions.
7. **Disk.** Uncompressed vectors and undeleted judge scratch, 14 GB or more a game.

A floor for this game as the step stands: about 8.8 hours on 5 workers (the sample's script time scaled up), before the time-limit functions are added back. Items 2 and 3 would move the floor itself.

## Slow-function study, 2026-11-28

Reading and measuring only; no fix. Six slow functions of the Tech Romancer sample, re-run with four typical ones on laptop2 (5 slots, 300 s kill). Results: `.work/study-slow/bench.json` in the perf-bench worktree (not committed).

**Cause, measured for one function and inferred for four.** Each slow function has a loop whose count comes straight from a random test value (a register or a word of input memory), so many runs go to the per-run limit of 500,000 steps (`STEP_LIMIT`, `TcBase.java:47`). Measured: 8c26f53c (a word copy, count = r6/4) made 5,002,120 steps in 211 runs in both runs, at 48,000 and 60,000 emulated steps a second, so a run at the limit costs about 10 s. The four functions killed at 300 s (8c220a3c, 8c2568a8, 8c22755a, 8c258718) record no steps, so for them the cause is read from their code, not measured. 8c2347c0 is a different fault: 88 s of set-up (decompile and script) for 19 instructions, 0.14 s of emulation.

**Why nothing stops them.** The work budget assumes 65,000 work a second; loop-heavy functions manage about 43,000, so the budget (750 s) would fire at about 1,130 s, after both the 300 s benchmark kill and the 900 s production kill. They end as killed errors, not refusals. The early stop needs 16 tries first, up to about 176 s. The slow class only gives a later turn and a longer kill; it cuts no work.

**Corrections.** "About 7,000 steps a second" was wrong arithmetic (the killed functions' time was counted, their steps were not): the rate is 40,000 to 60,000, and varies about 25% between runs on laptop2. Retries of invalid vectors and emulator construction are not causes.

**Not proven.** Whether float instructions also make each step slower (two of the three float functions spend more time in our script code than the integer loop does: a hint only), and which script methods are hot. The benchmark does not keep the sampler files and records no steps for a killed function. Settling it needs a small change to the benchmark tool and one more run. Candidates from reading the code: instruction lookups on every step in `TcExit.halts` and `TcPair.drOperands`, register reads by name in `TcFpu`, call-record strings.

**Remedies, by expected saving on a whole game. None applied.**

| Remedy | Changes the answer key | Rough saving |
|---|---|---|
| Cut loop counts sooner for loop-driven functions (start the rescue after a few step-limited tries, not 16) | Yes: the user's decision, with a proof | 3.5 to 7 hours on 5 workers, if about 490 functions behave this way (inferred from 4 of 60) |
| Make the budget match the real cost of a step, so a function is refused inside the kill instead of killed | Yes: the user's decision | Up to 900 s for each function killed today, and no failures afterwards |
| Cache the per-step lookups and build call records only when needed | No: results identical | An estimate, 1.5 to 2.5 hours; not measured |
| The 88 s set-up of 8c2347c0 | No | Needs its own study |
| Faster float emulation, fewer retries | - | No evidence for either |

### Second run, 2026-11-28: step counts and hot frames

The benchmark now keeps the sampler's top frames and the oracle's counters for killed functions (perf-bench 7081bb32). Same ten functions, 5 slots, 300 s kill, 5 ms sampler. Guard held: 6 of 6 finished harnesses equal to the project's, nothing changed outside the run folder.

| Function | Result | Runs | Steps | Emulated steps a second | Tries ended at step limit / call cap |
|---|---|---|---|---|---|
| 8c220a3c | killed | 566 | 7.53 M | 47,500 | 0 / 34 |
| 8c2568a8 (float) | killed | 97 | 8.14 M | 48,000 | 10 / 0 |
| 8c22755a (float) | killed | 213 | 7.20 M | 43,700 | 13 / 0 |
| 8c258718 (float) | killed | 316 | 8.60 M | 43,600 | 6 / 0 |
| 8c26f53c | prepared | 211 | 5.00 M | 47,900 | 10 / 0 |
| 8c2347c0 | prepared | 192 | 2,880 | - | 0 / 0 |

- **Settled: float steps are not slower.** 43,600 to 48,000 steps a second for the float functions, 47,900 for the integer loop, 47,100 for a typical function (8c115e18). The cause is many steps: 7 to 8.6 million each before the kill. 8c220a3c ends its tries at the 4,096-call cap instead.
- **New finding: building Java exception stack traces.** `Throwable.fillInStackTrace` is the innermost frame in 23 to 32% of samples of the five slow functions, and also in typical ones (26%, 16% and 8% of samples for 8c115e18, 8c013efc, 8c0fa2d8). Something builds an exception on about every emulated step. Who throws it is not known yet (the sampler kept only the innermost frame); being measured next.
- **Our own script code, about 15% of the slow functions' samples:** `TcTrack.written` (getPcode) 3.3%, `TcTrack.split` and `TcTrack.value` (String.matches) 2.6% and 1.9%, `TcOracle.runOracle` itself 2.5%, `TcLoads.stepInstructions` (two listing lookups) 4.3%, `TcExit.halts` 1.2%, `TcBase.hex` (String.format) 0.8%. Ghidra decoding the instruction again on every step: about 5%.
- **8c2347c0:** 48 s of script code in set-up, mostly `TcTail.callPr` walking backwards through instructions.
- **Ranking now:** (1) find and remove the per-step exception (about a quarter of emulation time on every function, if it carries no meaning; not yet known); (2) cache the per-step lookups and pattern matches (results identical; ceiling about 14% on these functions); (3) cut loop counts sooner or make the budget match real cost (changes the answer key: the user's decision). Faster float emulation is dropped.

### Third and fourth runs, 2026-11-28/29: the per-step exception explained

- **What it is.** Ghidra's `AddressOverflowException`, built inside `Address.addNoWrap(1)`. Chain, the same for both functions measured: our `emu.step` in `TcOracle.runOracle` > `EmulatorHelper.step` > `Emulate.executeInstruction` > `Emulate.emitPcode` > `Disassembler.pseudoDisassembleBlock` > `DisassemblerContextImpl.flowStart` (directly, and through `getNextContextInFlow`) > `setNextContextChangePoint` > `addNoWrap(1)`.
- **Why.** The emulator decodes the current instruction again on every step. The decode asks over what stretch of addresses the context register keeps its value; that stretch runs to the top of the ram address space, so "last address + 1" overflows and Ghidra throws, catches, and sets "no later change point". That is the true answer, so the exception carries no meaning for the oracle's results; it only costs the time to build the stack trace. Read from Ghidra's own source on laptop2.
- **Cost, measured.** 35.1% of all samples on 8c26f53c, 20.6% on 8c115e18 (earlier runs: 23 to 40% across functions). It is on every function that emulates. Up to twice a step (inferred from two call paths, about 60/40).
- **Not our scripts.** Nothing in `Tc*` throws or catches it.
- **Ways to remove it, none tried.** (a) In prepare, make the context register's value range end below the top of the address space (for example set explicitly over the image): decode should be identical, but the scripts are hashed into the oracle stamp, so every stamp changes and identical harness bytes must be proven. A guess not yet checked against more of Ghidra's source. (b) An emulator that decodes once and caches, or a patched Ghidra: a new answer-key engine, to be proven whole. First check for either: a run with this sampler showing the exception gone and the guard equal.
- Benchmark commits on perf-bench: 7081bb32, cfb528a3, 7ea5f1b8, 7251d709. Results (not committed): `.work/study-slow/bench-4fn.json`, `bench-2fn.json`.

### Trial of a fix for the per-step exception, 2026-11-29 (branch `perf-ctx-range`, not merged)

- **The context-range idea cannot be done from our side.** Read from Ghidra 12.1.2's source: the emulator's disassembler is built with no Program, so the project's context is never consulted; the range comes from a private map that fills only when an instruction carries a context value, and the SH-1/2/4 processor definitions have no context register. The map stays empty, the range always runs to the top of the space, and "+1" overflows twice on every decode. Only reflection into Ghidra's internals or a patched Ghidra could change that; neither was tried.
- **What was tried instead:** cap the depth of Java exception stack traces in every Ghidra JVM at 16 frames (`-XX:MaxJavaStackTraceDepth=16`, set in `core/ghidra_server.py` `jvm_env()`), behind a switch: config `ghidra_fast_throw` (default off) or `DP_GHIDRA_FAST_THROW=1`. Off leaves the environment as before. Turning traces off entirely (`-XX:-StackTraceInThrowable`) stops Ghidra loading the SH-4 language, so that is out.
- **Measured, one run on laptop2, six functions.** Results identical: harness files byte-equal 5 of 5, stamps equal 5 of 5 (no hashed script changed, so no game would re-prepare anything), nothing changed outside the run folder. Loop-heavy functions gain: 8c26f53c script time 119 to 124 s before, 97.4 s after (about 20% less); 8c258718 reached 11.6 M steps before the 300 s kill against 8.6 to 9.2 M. Typical functions (10 to 20 s) show no gain outside the run-to-run noise of about 25% on laptop2.
- **Not a tick.** The exception is still built and thrown; only its stack walk is shorter. Whether a cap below 16 still starts Ghidra is untested. With the switch on, the sampler's own stacks appear to be cut too (inferred), so the pass and kind split of that run cannot be trusted; phase timings were used. With it on, Ghidra's logs show 16 frames of any exception.
- **Left to try for this cost:** a lower cap; filling Ghidra's private map by reflection so the exception is never thrown; a patched Ghidra; or an emulator that decodes once. The last three are design decisions.

### The per-step exception removed, 2026-11-29 (branch `perf-ctxcap` 01890afb, on master since ec496389; off by default)

Order the user asked for: a Fable 5.2 agent on High reviewed, a second agent fixed.

- **Review.** Cause confirmed from Ghidra 12.1.2 source, with one correction: the empty structure is the disassembler's `temporaryContextMap` (`Disassembler.DisassemblerProgramContext.getRegisterValueRangeContaining`), consulted unclipped because `Emulate` builds its disassembler with no Program. Exactly two throws per decode. The stack-depth cap (`perf-ctx-range`) is not to be merged: it cuts the benchmark sampler's own stacks, helps only loops, and pays nothing once the throw is gone. Options weighed: reflection entry (chosen), decode cache, PcodeEmulator (has the same throw), our own p-code loop, patched Ghidra class, context register in the language.
- **Fix.** `core/ghidra_shared/emu/TcCtxCap.java` (115 lines): once per emulator, by reflection, one inert entry at the top address of the code space in `temporaryContextMap`, so the range no longer ends at the top and nothing overflows. Called from `TcStrict.of` (not `TcOracle.java`, which two stamp scopes name). Switch: config `ghidra_ctx_cap` (default false) or `DP_GHIDRA_CTX_CAP=1`; if a field lookup fails it disables itself and prepare carries on. Dreamcast only so far; Saturn's call site is left out (no Saturn workspace on laptop2, benchmark phases are Dreamcast only). Ghidra's install untouched.
- **Proof, laptop2, 5 slots, 300 s kill, 5 ms sampler; numbers checked in the json by the coordinator.**

| Check | Result |
|---|---|
| Stamps with the switch off | 58 of 58 unchanged |
| Harness files and stamps, switch on, six functions | 6 of 6 equal, nothing changed outside the run folder |
| Harness files and stamps, switch on, 60-function sample | 58 of 58 equal |
| `AddressOverflowException` samples, switch on | 0 (was 6 to 33% of samples per function) |
| Steps and runs per function | unchanged (8c26f53c 5,002,120 / 211; 8c115e18 386,309 / 1,034) |
| 8c26f53c emulated steps a second, off to on | 60,200 to 112,600 (1.87 times); script time 97.5 s to 60.0 s |
| 8c115e18 | 30,100 to 51,900 steps a second; script time 20.3 s to 14.7 s |
| Functions killed at 300 s in the sample | 4 before, 2 now (8c220a3c and 8c258718 finish; 8c22755a and 8c2568a8 still killed at about 18 M steps) |
| Sample throughput | 7.64 functions a minute against 7.45: still set by the two that run to the kill |

- **Not proven.** The config key on (it moves every stamp by design and needs a restamp route for existing games); Saturn; PowerPC targets (they have a context register, so the throw should be rarer: inferred). 8c258718 finished only 8 s under the kill in the six-function run.
- **Next cost, from the same sampler.** The top emulation frames are now Ghidra decoding each instruction again on every step (`ConstructState.computeHashCode`, `SleighParserContext.getInstructionBytes`, `SleighInstructionPrototype.resolve`, `PcodeEmit.dump`): at least 16% of all samples, possibly far more (the HashMap and tree frames may belong to it; innermost frames only, so inferred). A decode cache changes what the engine consults: the user's decision.
- **Tool note.** `tools/bench_rawc.py --sample` reads a file only; the "How to run" text below that speaks of a comma list is wrong.

### Tail and small memos, 2026-11-29 (branch `perf-tail`, off by default)

- **What.** Two switches, Dreamcast only, each with the TcMemo first-hit guard (recompute once, compare, and on a mismatch print one "TcMemo: tail disabled" or "small disabled" line and turn that switch off for the JVM). Tail: `TcTail.extent` kept per entry address and program (config `oracle_tail_memo`, `DP_ORACLE_TAIL_MEMO=1`). Small: `core/ghidra_shared/emu/TcKeep.java` keeps register handles, lower-cased instruction text and FPU op facts; `callPr`, `TcSaves`, `TcFlow.maskOf` use precompiled patterns; `TcCount` parses once per instruction; `TcTrack` keeps the call-argument list per written set (config `oracle_small_memo`, `DP_ORACLE_SMALL_MEMO=1`). `TcTrack.flow` left alone: its answer depends on the run's float-bit set. New stamp scopes `oracle_small_memo` and `oracle_tail_memo` in `targets/dreamcast_sh4/target.json`.
- **Proof, laptop2, 60-function sample, 5 slots, 8 jobs, 300 s kill, 5 ms sampler; baseline taken in the same session with ctx_cap and step memo on.**

| Check | Result |
|---|---|
| Stamps with the keys off, perf-tail against master d1d85f88 | 58 of 58 unchanged |
| Six functions, new envs unset | 6 of 6 equal; runs 3,590, steps 22,245,726 (as before) |
| Harness files and stamps, baseline and all four on | 58 of 58 equal in both, nothing changed outside the run folder |
| Runs and steps, both runs | 27,208 and 132,136,038 exactly |
| "disabled" lines | none |
| `TcTail` own samples | 15,201 to 3,252 (21%) |
| `TcTail.callPr` | 9,846 to 1,392 (14%) |
| `TcTail.prValue`, `TcTail.extent` | 1,565 to 30; 516 to 211 |
| `TcPair`, `TcFpu.bits`, `TcLoads.reg` | 2,227 to 78; 1,606 to 13; 980 to 11 |
| `TcTrack` lambdas, `TcTrack.step` | 1,155 to 6; 4,357 to 2,750 |
| `TcFlow.maskOf`, `TcSaves`, `TcCount` | 786 to 7; 912 to 142; 733 to 71 |
| `TcFpu.before`, `after`, `at` | 1,190 to 1,242; 465 to 787; 50 to 25 (no gain) |
| New `TcKeep` frames (take over the samples of the emulator reads they wrap) | 6,946 (`read` 4,540, `text` 2,308) |
| All samples, wall time | 159,912 to 145,308 (9% fewer); 314.8 s to 294.7 s |

- **Not a big win.** The tail costs are mostly gone, but the emulator register reads and `Instruction.toString` now show under `TcKeep`; the whole sample falls about 9%, inside laptop2's run-to-run noise for wall time. The sample is still set by the functions that run to the kill.
- **Not proven.** The config keys on (they move stamps by design); Saturn and GameCube (not touched).

### Decode memo, 2026-12-01 (config `oracle_decode_memo`, off in config.json, on in new Dreamcast workspaces)

- **Cause.** The align pass's 3,601 runs on Toy Commander 8c09d738 are its spec: the first pass left 32 dev and 32 hidden vectors out for address errors, and `TcAlign.replace` tries up to 8 times each (6 replaced). Cutting runs would change the summary's work counts and the later budgets. The repeated work was inside each step: Ghidra decoded the pc's instruction and generated its p-code again on every step of every run (decode plus generation about 70% of the emulation samples).
- **What.** `core/ghidra_shared/decode/TcDecode.java` (`DP_ORACLE_DECODE_MEMO=1`) swaps each emulator's pseudo disassembler for a subclass that keeps each decoded block and its p-code per language and address with the bytes it came from, given back only while those bytes are unchanged. First hit of each block: the old decode runs too and is compared; a difference prints "TcDecode: disabled". Called from `TcStrict.of` before TcCtxCap. Stamp scope `oracle_decode_memo` (first).
- **Proof, main laptop, 26 functions (the top 5 heavy and 21 others of the 150 slice), 3 slots, ctx_cap and the three TcMemo switches on in both runs.**

| Check | Result |
|---|---|
| vectors.txt, expected.txt, oracle_summary.json | 78 of 78 byte-equal; meta.json differs only in oracle_stamp (the config key moves it by design) |
| Runs and steps | 20,092 and 105,990,810 in both; per function equal |
| Judge verdicts | 26 of 26 equal (all PASS) |
| Script time, sum | 304.7 s to 101.4 s; prepare wall 122 s to 45 s |
| 8c09d738 | 121.0 s to 34.3 s (align 65.6 to 16.4, vectors 43.3 to 11.0) |
| 8c044ab0 | 57.2 s to 25.7 s (bound 11.8 to 3.5, vectors 29.3 to 9.1) |
| 8c051134, 8c010ece, 8c078d5c | 30.3 to 17.6 s; 20.6 to 7.3 s; 19.0 to 7.2 s (bound 11.7 to 3.6) |

- **Not proven.** The key on in an existing game's config (it moves every stamp: `tools/restamp_flags.py --scope oracle_decode_memo`); SH-2 (not wired). The JVM's hit counts print only at shutdown.

## Benchmark

`tools/bench_rawc.py` times the Raw C step (Ghidra prepare, translate, judge) on a fixed sample, so a change can be measured before and after on the same machine. It works on a copy of the workspace and writes only into its own run folder.

### How to run

On laptop2 or MAGNUS, never the main laptop. One run at a time, through jobreg, below-normal priority:

```
py -3.12 tools/jobreg.py run --why "<reason>" -- py -3.12 tools/bounded.py 1800 -- py -3.12 tools/bench_rawc.py --project <game>\decomp --sample @<sample.txt> --slots 5 --jobs 8 --kill-s 300 --sample-ms 10 --runner-n 12
```

- `--sample` is a file of function addresses, one per line or separated by spaces (`@` before the path is optional; no comma list). Keep the same file to compare runs.
- `--slots` is the Ghidra server count. jobreg's key ignores it, so a second slot count needs `--cross-check "<why>"`.
- `--sample-ms 0` turns off the TcServe stack sampler (pass and kind split). On costs about 7% (3.07 against 3.29 functions/min on 3 functions, one pair).
- Output: `<game>\decomp\.work\bench\<host>-<time>-s<N>\bench.json` and `bench.txt`. Ghidra copies go to `<game>\decomp\bench_ghidra\` for the run (Ghidra refuses a path element starting with `.`) and are deleted at the end.
- Each run checks itself: harnesses equal the project's (stamp and 4 files), and 0 files changed outside the run folder.

### Results, laptop2, 2026-11-28

The same 60-function TechRomancer sample, 300 s function limit, 8 judge jobs. Runs one after the other. Files: `docs/proofs/perf-bench-1128/`.

| Slots | Start-end | Functions/min | Prepare s | Judge s | Prepared / hit limit / error | Slot busy share | CPU (prepare) |
|---|---|---|---|---|---|---|---|
| 5 | 22:49:47-22:58:53 | 7.45 | 416 | 67 | 56 / 4 / 0 | 1.00 0.96 0.96 0.77 1.00 | 66.9% |
| 6 | 22:59:15-23:08:21 | 7.44 | 416 | 69 | 56 / 4 / 0 | 0.51 1.00 0.96 0.97 0.59 0.99 | 70.4% |
| 8 | 23:08:21-23:10:29 | not valid | 76 | 14 | 7 / 0 / 53 | - | - |
| 8, retry | 23:10:59-23:13:07 | not valid | 76 | 14 | 7 / 0 / 53 | - | - |

- 8 slots fails twice the same way: one server (slot 4, then slot 3) aborts with `ClassFormatError: Truncated class file` in HeadlessAnalyzer, and the rest are not tried. Likely 8 servers compiling the script bundle at once (inferred, not proven).
- 5 to 6 slots gains nothing: the wall time is set by the 4 functions that hit the 300 s limit (inferred from the slot timelines).
- Where prepare time goes (5 slots, seconds summed over functions): script 583, Ghidra open 107, of 1952 total. Inside the script: vectors 1213, set-up (decompile, prototypes, callees) 308, reach 82. By kind: emulation 919, script code 615, decompile 86.
- Hit the limit: 8c220a3c (vectors 208, reach 60), 8c2568a8, 8c22755a, 8c258718 (vectors about 268 each). Next slowest 8c26f53c, 122 s, nearly all vectors.
- Judge per function (median s): translate 0.79, compile 0.64, runner 5.63, rest 0.34, total 6.58.
- Runner replayed alone (median of 12): start 0.014, init 0.038, 16 MB resets 0.43 (96 vectors), vector parse 0.016, function 0.011, whole 0.51 s. The judge's in-run 5.6 s is ten times this; why is not measured yet.
- Bytes for 60 functions: harness 56 MB, judge scratch 61 MB, Ghidra copies 474 MB (temporary).
