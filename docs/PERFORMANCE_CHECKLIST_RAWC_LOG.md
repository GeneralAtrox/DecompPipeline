# Performance checklist: Raw C log

Dated studies, trials and benchmark results behind the Raw C tables in [PERFORMANCE_CHECKLIST.md](PERFORMANCE_CHECKLIST.md). Nothing was dropped from the entry page; sections are in the order they were written.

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
- **Tool note.** `tools/bench_rawc.py --sample` reads a file only (the "How to run" text now says so).

### Ghidra-side battery, 2026-11-29

One agent, laptop2 (i9-13900H: 6 performance cores with 2 threads each and 8 efficiency cores, 20 threads, 47.6 GB), the
Tech Romancer 60-function sample of `memo/on60`, 300 s kill, 5 ms sampler, 8 judge jobs, `DP_GHIDRA_CTX_CAP=1` and
`DP_ORACLE_STEP_MEMO=1` unless stated. Every run's harnesses equal the project's (58 of 58: stamp, vectors.txt,
expected.txt, oracle_summary.json, meta.json; 6 of 6 in the six-function runs) and nothing changed outside the run
folder. Each run's bench.json: `.work/battery-g/<run>/` in the main checkout. Commits on master: e3422c81 (bench
`--set`, RAM peak, per-function end time), ead1db75 and 6a5da525 (`warm_first`), and the ParallelGC default.

**Sampler marks.** `PseudoInstruction.getPcode` now counts as generation: 97.5 to 98.3% of emulation samples are
marked in every 60-function run (was 95.3%).

**a. The config route.** With `ghidra_ctx_cap` and `oracle_step_memo` true in the copy's project.json and the
variables unset, six functions: harness content 6 of 6 byte-equal, stamps 0 of 6 equal (by design: both are "flags"
stamp scopes), script time 137 s against 258 s with both off (1.88 times; 8c26f53c 100,100 to 208,200 steps a second).
To enable both, a game owner adds `"ghidra_ctx_cap": true, "oracle_step_memo": true` to the game's project.json. Every
harness's stamp then changes, so every function is re-prepared on its next prepare (no `selective_restamp.py --change`
exists for these two scopes; one that proves a sample and restamps the rest would avoid the full re-prepare).

**b. Workers.** 60 functions, both switches on:

| Slots | Functions/min (run) | Script s (sum) | Function s (sum) | Steady functions/min | CPU | RAM in use, peak | Java RSS peak |
|---|---|---|---|---|---|---|---|
| 4 | 9.15 | 979 | 1,052 | 13.7 | 36.7% | 22.0 GB | 3.5 GB |
| 5 | 9.47 | 1,029 | 1,125 | 16.0 | 39.0% | 22.8 GB | 4.4 GB |
| 6 | 9.24 | 1,099 | 1,222 | 17.7 | 41.1% | 23.3 GB | 4.8 GB |
| 8 | 9.33 | 1,136 | 1,322 | 21.8 | 43.7% | 24.5 GB | 6.2 GB |
| 10 | 9.19 | 1,274 | 1,551 | 23.2 | 45.5% | 25.5 GB | 7.1 GB |

- The run's own functions/min does not move: its wall is the longest function (8c22755a, 273 to 283 s) plus its
  start. Steady functions/min (slots x 60 / mean function time) is what a full queue gets, where the tail is negligible.
- Same steps in every run (132,136,038), yet script time per function rises 30% from 4 to 10 slots: contention for a
  shared resource (memory bandwidth, last-level cache, turbo clock or efficiency cores; which one is not separated,
  inferred). It fits t(N) = t(1) x (1 + 0.06 (N - 1)) within 4% at every point.
- Amdahl: the serial part of a run is 0.6 s (prepare wall minus the functions' span) plus 0.2 s set-up, under 0.3% of
  this run and nothing on a full one. Scaling stops because each function slows, not because of a serial part.
- Best count: 8. Ten adds 6% steady throughput, inside the 25% run-to-run noise; 8 is 36% over 5. RAM is not the limit
  (under 1.1 GB per JVM against a 2 GB heap; 25.5 GB in use at 10 slots, about 18 GB of it other programs).
- `tools/machine_size.py` unchanged: CORES_PER_SLOT 1.0 matches the measured 1.1 threads per busy slot, SLOT_CAP 8 is
  the best point, and its plan on laptop2 was 6 slots and 7 jobs (3 cores busy with other work at the time). The bench
  runs prepare and judge one after the other, so it does not test the plan's overlap share; changing it is not
  supported by this data.
- **The 8-slot start-up failure, found and fixed.** At 8 slots 3 of 5 runs stopped at start with `ClassFormatError:
  Truncated class file` or `Incompatible magic value 0 in class file TcOut` in HeadlessAnalyzer: every server compiles
  the run's new scripts bundle into the same `AppData\Roaming\ghidra\ghidra_12.1.2_PUBLIC\osgi\compiled-bundles` folder
  at once, and one reads a class file another is still writing. Fix: `ghidra_serve.warm_first` (core/ghidra_server.py):
  until one server on a scripts folder is ready, the others wait to start. With it: 9 of 9 runs at 8 slots started in the
  check, and so did every later 8-slot run of this battery, harnesses equal, no wall-time cost (338 s against 336 s). On by default in config.json. The fix is per process: two
  separate prepare processes starting at once on a new scripts folder could still race (not seen).

**c. JVM settings**, one at a time at 8 slots with `warm_first`, through `GHIDRA_HEADLESS_JAVA_OPTIONS` and
`GHIDRA_HEADLESS_MAXMEM` (analyzeHeadless puts them after its own `-XX:ParallelGCThreads=2 -XX:CICompilerCount=2`).
G1 baseline script time: 1,136, 1,164, 1,191 s (mean 1,164, spread 2.4% each way). GC is 1.4 to 1.6% of script time.

| Setting | Script s | Against G1 | Verdict |
|---|---|---|---|
| -XX:+UseParallelGC | 1,078, 1,095, 1,113 | -5.9% | gain: all three below every G1 run; GC 10.9 s against 16 to 18 s. **Now the default** (config.json `ghidra_jvm_options`) |
| -XX:+UseSerialGC | 1,112, 1,133, 1,131 | -3.3% | smaller than ParallelGC, inside the G1 spread; not kept |
| ParallelGCThreads 1 / 4 | 1,160 / 1,177 | 0 / +1% | none |
| -Xmx 1G / 4G | 1,193 / 1,189 | +2% / +2% | none; no JVM came near 2 GB |
| CICompilerCount 12 (about the JVM's own default for 20 threads, inferred) | 1,237 | +6% | worse: Ghidra's 2 is right |
| -Xshare:auto | 1,175 | +1% | none. Off is Ghidra's choice: its own class loader disables class data sharing and the JVM warns (launch.properties); a server starts 8 times a run, so start-up is not where the time is |
| -XX:TieredStopAtLevel=1 | 613 (3 functions killed, half the steps) | much worse | interpreter-grade code: emulation about half the speed |

The ParallelGC default is proven by three 60-function runs plus one six-function run through config.json alone (no
environment), whose JVM arguments carry it. Expected on a full Tech Romancer run: about 1.2 s less work per function,
2.4 worker-hours, about 18 minutes of wall time at 8 slots (inferred from the sample).

**d. Thread affinity.** Each of the 8 JVMs pinned to its own core (the six performance cores, then two efficiency
cores; logical CPU numbering inferred): script time 1,133 s, function time 1,381 s, against 1,136 to 1,191 and 1,322
to 1,373 unpinned. No gain. Placement does matter per function: pinned, 8c26f53c ran at 170,600 steps a second and
8c258718 at 87,400 (unpinned 113,000 to 133,000 both), so a function's time depends on which core it gets (inferred).

**e. Load balancing and scheduling.** Replaying the recorded function times (b5) through the queue reproduces the
run's span to 0.1 s (332.5 against 332.6). Longest first would end the sample at 274.4 s, the longest function
itself: 58 s (17%) less here. On a full run (7,461 functions drawn from these times, 20 draws) longest first saves 98 s
at 5 slots and 130 s at 8 of 7.8 and 4.9 hours: under 1%, about 0.015 s a function. Putting the known slow class last
saves nothing against first-in first-out (94 and 116 s still left). Longest first needs a cost estimate before the
prepare; none exists.

**f. Waits.** Per function: 0.017 s between one function's end and the slot's next start (1.0 s per 60), 0.13 s of
request overhead outside the script, 17.8 s per server start (once per slot, then every 200 requests: 0.09 s a
function), lock frames 10 samples in 170,584 (0.05 s in all). The broker queue is not on the path (a server holds its
lease). Not on the path: the ledger lock, which the judge takes; the judge's "rest" (0.35 s median a function)
bounds it.

**g. Memory and measurement rows.**
- GC and allocation: 14 to 18 s of GC per 60 functions (0.25 s a function, 1.5%); allocation-heavy innermost frames
  4.1% of samples, nearly all Ghidra's decoder (HashMap.putVal, SleighParserContext and PcodeEmitObjects
  construction, inside decode and generation); our own (TcFpu maps) about 0.1%. What is left is inside the decode a
  cache would remove (the user's decision). Heap size changes nothing.
- Cache locality and memory bandwidth: see b, a 30% per-function slowdown from 4 to 10 workers with identical work,
  unexplained between cache, bandwidth, clock and core type. Hardware counters can be read on laptop2 (admin, xperf
  with InstructionRetired, TotalCycles, LLCReference, LLCMisses): one 30 s capture was taken, but its counters are per
  processor and were paired per thread, so its figures (instructions per cycle about 1.6, last-level misses about 25%
  of references for Java threads) are not trusted. Settling it needs per-processor pairing of the same capture.
- I/O: 1.2 MB of harness and packets and 1.8 MB of judge scratch per function; writing the harness 0.011 s a function.
  Real disk frames are file-attribute and open calls, 2.5% of samples: TcServe asking Ghidra for TcPrepare twice per
  request, and each time Ghidra re-checks every script file's date (resetStatics and runPrepare, 0.37 s a function,
  46 minutes of work on a full run). The server already restarts when a script changes (core/ghidra_server.key_of), so
  keeping the loaded class for the server's life would remove it with identical results; not built. The decompiler's
  answers arrive over a pipe (FileInputStream.readBytes under decompileFunction, 0.52 s a function): that is
  decompile.exe working, not disk.
- Litter found: laptop2's compiled-bundles folder holds 795 bundle folders, one per benchmark copy's scripts path,
  never removed (this battery added about 30). Ghidra does not clean them.

**What is left, by size on a full run:** per-function contention (30% at 10 slots; counters needed); the decode on
every step (user's decision); the TcServe script-date checks (0.37 s a function, not built); callees decompiled again
for every caller (decompile 1.0 s a function, a cross-request cache not built); TcTail set-up (another reviewer).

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
- **What.** `core/ghidra_shared/emu/TcDecode.java` (`DP_ORACLE_DECODE_MEMO=1`) swaps each emulator's pseudo disassembler for a subclass that keeps each decoded block and its p-code per language and address with the bytes it came from, given back only while those bytes are unchanged. First hit of each block: the old decode runs too and is compared; a difference prints "TcDecode: disabled". Called from `TcStrict.of` before TcCtxCap. Stamp scope `oracle_decode_memo` (first).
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
- `--set '<json>'` merges keys into the copy's project.json only, e.g. `--set '{"ghidra_ctx_cap": true, "oracle_step_memo": true}'` for the config route (moves every stamp by design; the harness files are what to compare).
- JVM settings: `GHIDRA_HEADLESS_JAVA_OPTIONS` and `GHIDRA_HEADLESS_MAXMEM` in the environment reach every server (an environment value wins over config.json `ghidra_jvm_options`, default `-XX:+UseParallelGC`); bench.json records them under `jvm_env`.
- 8 slots and over need `ghidra_serve.warm_first` (on by default): without it servers compile the same scripts bundle at once and one fails to start.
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

- 8 slots fails twice the same way: one server (slot 4, then slot 3) aborts with `ClassFormatError: Truncated class file` in HeadlessAnalyzer, and the rest are not tried. Cause, proven on 2026-11-29: every server compiles the new scripts bundle into the same `compiled-bundles` folder at once; fixed by `ghidra_serve.warm_first` (see "Ghidra-side battery, 2026-11-29").
- 5 to 6 slots gains nothing: the wall time is set by the 4 functions that hit the 300 s limit (inferred from the slot timelines).
- Where prepare time goes (5 slots, seconds summed over functions): script 583, Ghidra open 107, of 1952 total. Inside the script: vectors 1213, set-up (decompile, prototypes, callees) 308, reach 82. By kind: emulation 919, script code 615, decompile 86.
- Hit the limit: 8c220a3c (vectors 208, reach 60), 8c2568a8, 8c22755a, 8c258718 (vectors about 268 each). Next slowest 8c26f53c, 122 s, nearly all vectors.
- Judge per function (median s): translate 0.79, compile 0.64, runner 5.63, rest 0.34, total 6.58.
- Runner replayed alone (median of 12): start 0.014, init 0.038, 16 MB resets 0.43 (96 vectors), vector parse 0.016, function 0.011, whole 0.51 s. The judge's in-run 5.6 s is ten times this; why is not measured yet.
- Bytes for 60 functions: harness 56 MB, judge scratch 61 MB, Ghidra copies 474 MB (temporary).

### Held prepare class (serve_hold_prepare), 2026-11-29

Fixer's proof on laptop2; the coordinator has not re-run it.

- **Cause.** Our own TcServe asked Ghidra for TcPrepare twice per request, and each ask re-checks every script file's date.
- **Fix.** `core/ghidra_serve/TcHold.java` holds the class; a background thread looks at the scripts folder every 2 s and the next request reloads after an edit. Config key `serve_hold_prepare`, default on (1c611247, 602c20ef); `DP_SERVE_HOLD=1` is the trial hook. The oracle stamp does not move.
- **Identity.** 58 of 58 harnesses equal, runs_sum 27,208, steps_sum 132,136,038.
- **Sampler.** Script-load time 29.52 s to 0.92 s summed over 60 functions (about 0.48 s a function; about 7.5 minutes of wall per 7,461-function game at 8 slots, computed).
- **Whole run NOT faster in the one pair:** 12.41 functions/min off, 12.07 on. The untouched emulation and decompile stages were about 8% slower in the on run, so a whole-run gain is not shown. Run-to-run noise on laptop2 is being measured.
- **Mid-run edit** noticed within 2.5 s; the reload took 0.97 s.
