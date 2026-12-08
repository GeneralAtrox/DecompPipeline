# Raw C, Ghidra side: what the per-request costs really are (review and landed fixes, 2026-11-29)

Part of the [performance checklist](PERFORMANCE_CHECKLIST.md). The review (sections A to E) is a read-only reviewer's work at private master ab05e363; the coordinator did not re-run it. "Landed 2026-11-29" holds the fixer's results on laptop2, whose commits and defaults the coordinator checked on master without re-running the trials. Statements marked **(inferred)** were reasoned, not measured.

Sources of the review's numbers: the 60-function Tech Romancer sample (bench runs b4, b8, b10, w8, w8r; 5 ms sampler, ctx cap and step memo on, before `serve_hold_prepare`; steps equal in b4 and b8) and one light read of laptop2's PenPen `prepare_timing.jsonl` (5,767 ok records) and 1,600 harness `meta.json` callee lists.

## A. What the two costs are

### Option 5, "open + project + program per request, 1.45 s": not per request, and counted twice

- The phases come from `core/prepare_timing.py`. `open` runs from Ghidra's "Headless startup complete" to the first "TcServe: begin"; `project` and `program` are its two halves. They are printed once per JVM, so only the request that starts a server carries them (b8: 8 starting requests carry open 123.2 s, the other 52 carry 0.0).
- `tools/bench_rawc.py` summed every phase key, so `open` and both halves were added: "open + project + program" was 2 x open. The real figure is 5.4 to 5.7 s per server start, 0.72 to 0.75 s per function in a 60-function sample **(inferred from the arithmetic)**.
- In it: project (HeadlessAnalyzer opens the slot's read-only project; w8 4.3 s, PenPen 2.4 s) and program (program database and SH-4 language open, script bundles built or loaded, `TcServe.resetStatics`; w8 1.9 s, PenPen 0.8 s; b8 10.2 s with 8 servers compiling the same new bundle at once).
- It is done once per server life, so the cost is how often a server starts:

| Where | Requests per server life | Start (jvm + startup + open) | Start share per function |
|---|---|---|---|
| 60-function bench, 8 slots (`warm_first` on) | 7.5 | 21.8 s (about 9.7 s of it warm-gate waiting) | 2.9 s |
| 60-function bench, 4 slots | 15 | 16.5 s | 1.1 s |
| The design (`max_requests` 200) | 200 | 7 to 22 s | 0.035 to 0.11 s |
| **PenPen production, laptop2 (measured)** | **mean 32, median 19, max 200** (178 starts in 5,730 requests) | 7.0 s | **0.22 s** |

- The bench overstates the start share 27 times against the design, and production lives are 6 times shorter than the design. The code closes a server on a failed, timed-out or stopped request, a contested lease (`give_back`), 120 s idle, a changed key or 200 requests, and at the end of each run. Before 2026-11-29 no close wrote its reason.

### Option 6, "callees decompiled again per caller, 1.0 s": three separate costs

Sampler seconds under `DecompInterface.*`, 60 functions:

| What | 4 slots | 8 slots | Per function | Needed every request? |
|---|---|---|---|---|
| A new decompiler process and its registration (`TcPrepare.java` lines 115 to 116, killed at 206) | 13.05 s | 13.92 s | 0.22 to 0.23 s | No: same program for the server's life |
| Prototype decompiles (the function, and each direct callee at depth 2, through `TcBase.ghidraProto`) | 36.39 s | 54.49 s | 0.61 to 0.91 s | Own: yes. A callee's: once per program, not once per caller |
| The function decompiled a second time for `ghidra.c` (line 171) | 1.91 s | 2.81 s | 0.03 to 0.05 s | No |
| Dispose, constructor | 0.05 s | 0.10 s | 0.001 s | |
| Total | 51.4 s | 71.3 s | 0.86 to 1.19 s | |

- Callees repeat because the memos (`TcBase.ghidraMemo`, `TcSig.memo`) are fields of the script instance, and `TcServe` makes a new TcPrepare per request.
- A kept prototype is safe: `ghidraProto` reads only the read-only program, and the server's key restarts it when scripts or catalog change.
- How much repeats (PenPen, first 1,600 functions by address): 731 have no callee; 2,582 callee records, 1,114 distinct; at least 4,182 prototype decompiles today. On 8 JVMs with 200-request lives 678 (16%) repeat one the same JVM already made; a store shared by all JVMs would reuse at least 1,468 (35%) **(inferred beyond the first 1,600)**.

## B. Cheapest removal, each

### B.5 Server lives

- Nothing to remove per request. Make lives reach 200: first record why each ends, then stop the avoidable closes. Saving (PenPen): start share 0.22 to 0.035 s plus warm-up share 0.14 to 0.49 to 0.03 to 0.12 s: **0.3 to 0.55 s per function**, 4.7 to 8.5 min of wall per 7,461-function game at 8 slots.
- Step 1 (a report, no behaviour change): `Server.close` takes a reason, one line per close (slot, requests served, seconds alive, reason). A close with no reason raises. Step 2 waits on step 1: candidates are `max_requests` above 200, a longer `yield_idle_s`, and keeping the server after a clean script error (today a failed request kills it because TcPrepare may leave its decompiler or emulator behind).

### B.6a Kept callee prototypes, outside the stamped folder

- `TcServe` fills the TcPrepare instance's `ghidraMemo` from a JVM-wide map before running, and copies new entries back after an ok request. No stamped file is edited, so no stamp moves. Expected saving 0.10 to 0.15 s per function at 200-request lives **(inferred)**. Switch `serve_hold_proto`, default off, trial hook `DP_SERVE_PROTO=1`; built-in check compares every `Proto` field on first use and turns the switch off for that JVM on a difference.

### B.6b One decompiler per server life, and no second decompile (after the restamp route exists)

- Keep the `DecompInterface` for the JVM's life and write `ghidra.c` from the result line 244 already had. Saving 0.25 to 0.28 s per function, 3.9 to 4.4 min per game at 8 slots. Medium risk: `TcPrepare.java` is in the stamped folder, so the key moves every stamp (4.9 h re-prepare per game without the restamp route). Switch `oracle_decomp_hold`, default off. Not built.

## C. The +43% script code and +49% decompile at 8 slots

b8 against b4, same functions (60 in all):

| Subset | n | Script code | Decompile | Emulation |
|---|---|---|---|---|
| All | 60 | 1.32 | 1.39 | 1.07 |
| First or second request on its JVM in both runs | 8 | 1.68 | 1.49 | 1.89 |
| Both JVMs 20 s old, 6 or more busy at 8 slots | 31 | 1.47 | 1.25 | 1.39 |
| Both JVMs 20 s old, fewer than 6 busy (long functions) | 5 | 1.08 | 1.39 | 1.04 |

- The excess followed how many JVMs were busy, not the request's place on its JVM. Warm-up is also real: PenPen script seconds (median) fall from 2.02 at request 1 to 1.07 at 4 to 7, 0.84 at 16 to 31, 0.75 at 32 to 63, 0.58 at 64 to 127 and 0.56 from 128. A JVM is not warm before about request 64 **(function mix not controlled)**.
- The review's settling measurement: one fixed list of 800 PenPen functions at 8 slots then 4, compared over functions that were request 64 or later on their JVM in both runs. At or under 1.10 the excess was warm-up; at or over 1.30 it is steady crowding. The result is under "Landed 2026-11-29".

## D. Other per-request waste seen while reading

| # | What | Size |
|---|---|---|
| 1 | Short server lives (B.5) | 0.3 to 0.55 s per function (PenPen) |
| 2 | A restart at 200 requests throws away a JVM that only became warm near request 64 | 0.07 to 0.23 s per function; 0.01 to 0.05 s at 1,000 requests. Needs the heap figures of one long life |
| 3 | Python side of each request: `sync_scripts` hashes every script, `write_facts` twice, `key_of` and `oracle_stamp.stamp` stat the scripts again | 0.07 to 0.16 s per function |
| 4 | The fsca table read and unpacked per request (1 MB, 262,144 ints, a 65,536-entry boxed map; in a stamped file) | 0.01 to 0.03 s per function |
| 5 | Set-up script code (TcTail.callPr and friends, `TcOut.prepare`, `TcLive.of`) | 2.2 to 3.3 s per function; the tail and small memos cut most of it and are still off by default |
| 6 | Bench artefact: the warm gate's wait sat in "jvm" (about 70 s per 60 functions) and `phases_sum` double counted open | a measuring fault, fixed (see below) |

## E. Not verified in the review

- Why PenPen lives ended at a median of 19 requests (answered in part below: failed requests).
- The split of the 0.61 to 0.91 s between the function's own decompile, its callees, and first-call costs of a new decompiler process.
- Tech Romancer's callee repeat rate (PenPen's 16% was used) and the rate at real life lengths.
- Whether `Proto` or `Param` objects are changed outside `TcBase`, `TcSig`, `TcPrepare`. Saturn and GameCube scripts were not read.

## Landed 2026-11-29

Fixer results on laptop2. The coordinator checked the commits and defaults on master and has not re-run the trials.

- **`slot_share` config key, default 0.6 (e3dc0cc5).** On laptop2 0.9 changes nothing: the Ghidra broker cap (`ghidra_broker` `max_jvms`, cores // 4 = 5) holds the slots at 5. Side trial, prepare with a judge loop beside it:

| Slots | Judge jobs | Script seconds | Function seconds | Judge backlog | Harnesses equal |
|---|---|---|---|---|---|
| 5 | 9 | 565.8 | 1286.7 | 0 | 58 of 58 |
| 8 (cap lifted for the trial) | 6 | 644.6 | 1463.4 (+14% per function) | 0 | 58 of 58 |

  Estimated +41% functions/min at full load with 8 slots **(inferred)**. The cap was raised 2026-12-01 (kit master 25168812): `max_jvms` 0 follows the slot plan (8 on laptop2), -1 restores cores // 4.
- **Warm-up or crowding (PenPen, 800-function list, 8 slots then 4).** On the 119 functions that were request 64 or later on their JVM in both runs: script seconds 336.4 at 8 slots against 226.4 at 4 = 1.49 summed (median 1.34). That is over 1.30: **STEADY CROWDING, not warm-up.** Steady state 162 functions/min at 8 slots, 121 at 4. 5 slots not run. Steps were not compared per function in this pair; the 8-slot run wrote no `bench.json` (outer limit), so the figures come from `prepare_timing.jsonl`.
- **Close reasons logged** (`state/ghidra_serve_closes.log`; a close with no reason raises). Bench runs close at "end of run" (lives 134 requests at 8 slots, 168 at 4). PenPen production, read only: **230 of 302 server lives (76%) ended on a failed request, which kills the server**; only 4 reached 200 requests. Nothing fixed yet: keeping a server alive after a failed request is the open item (B.5 step 2).
- **`serve_hold_proto` (B.6a; `core/ghidra_serve/TcProto.java`, `DP_SERVE_PROTO`, default off).** Outputs identical (packets 468 of 468, harness files 620 of 620, steps 12,857,529, runs 48,802) but **no gain**: 600.2 s off, 606.6 s on (+1.1%, noise). Kept and reused counts could not be read. Stays off.
- **Bench double count fixed.** "project" and "program" are reported apart from "open"; warm-gate and broker waits are out of the function-seconds headline; close reasons and each request's place on its JVM are reported. The earlier "open + project + program 1.45 s per function" figure is withdrawn: it was counted twice and occurs only at a server start (5.4 to 5.7 s per start).
- **Failed requests on PenPen are all time-outs (fixer's proof on laptop2; the coordinator has not re-run it).** 231 failed records (161 at the 60 s limit, 70 at 300 s); 219 functions in `prepare_refusals.json`; 0 script exceptions, crashes or out-of-memory. So "keep after a script error" was not built. The waiting alone is 161 x 60 + 70 x 300 = 30,660 worker-seconds (8.5 hours) on PenPen; cutting it (shorter limits, sooner loop cut) changes what is judged and is the user's decision.
- **Worker cap, same 640 PenPen functions, 60 s limit (fixer's proof on laptop2; not re-run by the coordinator).** 5 slots 88.6 and 85.7 functions/min (two runs), 8 slots 103.8 (+21% on the repeat); script seconds per function at request 64+ median 0.56 at 5 against 0.71 at 8; server starts 9 and 11 against 19; killed 5 and 7 against 13; peak RAM 28.3 against 30.3 GB; whole-machine CPU about 40% against 62.7%; other processes 12.3% against 14.3%. An earlier 800-function 8-slot run on another list: 129.7 functions/min. `ghidra_broker.max_jvms` already overrides cores // 4, but `config.local.json` merges one level deep, so a machine's file must carry the whole `ghidra_broker` block. laptop2's cap is NOT changed: waiting on the user (his machine, another person uses it).
- **Soft time-out (`serve_soft_timeout`; `core/ghidra_serve/TcSoft.java`, `core/ghidra_soft.py`, `core/ghidra_env.py`; bd679572 and the default-on commit 4b02b2a0; fixer's proof on laptop2, not re-run by the coordinator).** On a time-out the request is cancelled and the JVM kept if it answers. PenPen, 150 functions with 12 known time-outs, 5 slots: server starts 19 to 5; time-outs 14 all killed to 13 all kept, 0 killed; 136 of 136 good functions' harness and packet files byte-identical; good-function script seconds 337.9 to 306.4 (-9.3%); prepare wall 290.6 to 261.1 s (-10.2%); oracle stamp did not move; the judge's stamp moves once. One refusal differed (8c0f0930): a function at the 60 s limit that finished at 57.6 s on a kept warm JVM and prepares fine in production; no output byte differed. Default on by the coordinator's decision 2026-11-29. Not run on a whole game.

## F. The first cold server start (2026-12-03): proposal, nothing changed

Seen: the first fresh run's first served Ghidra was ready at 85.6 s; the others, held by `ghidra_serve.warm_first`
(`core/ghidra_server._warm_gate`), at 91.7 and 92.0 s; first prepare done at 98.8 s. A warm start takes 1.7 to 8 s
(section A: 5.4 to 5.7 s on laptop2, project 2.4 to 4.3, program 0.8 to 1.9). So the gate costs about 6 s; about
80 s is what a cold first start does that a warm one does not.

What a server start does, in order, from the code (`core/ghidra.py _prepare`, `core/ghidra_server.py`,
`core/ghidra_serve/TcServe.java`, `TcHold.java`):
1. `paths.sync_scripts()`: the oracle scripts assembled into a folder named by their content (new content, new path).
2. A broker lease (`core/ghidra_broker`), then `analyzeHeadless` as a new JVM: Ghidra's class loading and start-up.
3. HeadlessAnalyzer opens the slot's read-only project (writing the 47.5 MB `.ps` buffer) and the program.
4. `-postScript TcServe.java`: Ghidra builds the OSGi bundle of `core/ghidra_serve` (once per kit path per machine).
5. `TcServe.run` -> `resetStatics` -> `TcHold.prepare` -> `loadClass(TcPrepare)`: Ghidra compiles the scripts
   folder's bundle with javac in the JVM (once per scripts path per machine: `compiled-bundles` keeps it), then
   initialises every top-level class of every script. Then "TcServe: ready".
Steps 2, 4 and 5 are the cold-only ones: a cold file cache (Ghidra's jars, the JDK), two bundle compiles with a cold
JIT, all at 88% RAM. The code cannot split the 80 s between them; the start lines and Ghidra's `application.log`
(timestamped) on that machine can.

Options, none landed:
- **Compile once per workspace: already so.** The bundle is built once per scripts path and machine and reused by
  every later start and run (the warm 1.7 to 8 s). What is left is moving that one compile out of the first prepare.
- **Start slot 1's server while the run's earlier steps go** (prepare_list: catalog read, kill limits, the reuse
  batch's oracle stamps, the `reusable` scan of every function). Saves up to the shorter of that scan and the cold
  start, once per run. Needs a start-without-request entry in `core/ghidra_server.py` with exactly the key
  `_prepare` would use (project, `sync_scripts()` path, `_stamp()`, `_env(cfg)`; any difference closes it as stale),
  the slot (`ghidra.slot`) and a lease held during the scan, and the slot copy refreshed first (`_refresh_copy`
  stops servers). A core change (judge stamp: re-judge class); first measure the scan's length in a run log.
- **Build the scripts bundle at onboarding**, in a whole-program Ghidra run that already happens (setup, seed), so
  the first prepare finds it built. Same bundle, same classes; it moves the compile, it does not remove it.
- **Let slots 2..N start beside slot 1 and wait only for the bundle:** at most the gate's 6 s here. Not safe without
  more: the `core/ghidra_serve` bundle (step 4) is shared too, and parallel builds of one bundle are the
  `ClassFormatError` of 2026-11-29 that the gate fixed.
Proof for any of them (under 15 min): one prepare_list of 5 functions on a workspace with its compiled bundle
deleted, old and new, comparing the first "TcServe: ready" time and the harness bytes.

## What each machine holds

Main laptop: this file and the review source in `.work`. laptop2 and MAGNUS: nothing from the review.
