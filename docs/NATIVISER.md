# The nativiser: from a judged translation to native speed

Status: design, 2026-11-24 (branch `nativiser-design`, not merged). Nothing here is built yet.

The user (2026-11-24): "We should have a structure and set of questions our translator should answer after completing
all functions [...] The answers should then be, where is the wastage." And: "This is where we need a nativiser tool,
that can reuse our benchmarking tool, give answers to these questions, and tell an agent what exactly it needs to do to
fix it, if automation hasnt been able to handle it." The benchmarker works "in priority order. Highest cost fixed first,
automation first if it makes sense". Automation is only for what is agnostic across a console's games (or all
consoles); one game's hard-coded function never gets automation of its own: it becomes a work order.

The nativiser sits after the judge. Its input is a game whose raw C (translator) and readable C are judged; its output is
a third codebase, nativised C, that keeps the same behaviour and pays less of the emulation's overhead.

## 1. What our translated code pays today (audit, 2026-11-24)

Static audit of the emitters and of sampled output: Power Stone 2 (SH-4, live core-kit tree, 10 functions including
the two hot ones, plus a 200-function sample for the stack figures) and Dragon Force (SH-2, `research/judge-df-a`, 8
functions plus a 60-function sample). Counts are occurrences in the source text, not executions.

| # | Overhead | Dreamcast (SH-4, translator C in the port) | Saturn (SH-2, translator C in the port) | Paid per | Agnostic fix |
|---|---|---|---|---|---|
| 1 | Memory access | Inline (`port/runtime/tx/tc_rt_inline.h:84`), guest pointer = host pointer, no swap; but every access is `volatile` and pays 2 range compares (`TCX_ABSENT`, :69) plus a spin-mask test on `rd32` | Out-of-line call per access (`port/saturn/sat_mem.c:297`, :336): read ring write, poll counter, cache-through fold, 2 range compares, `bswap` | instruction | Yes: inline fast path (DC precedent gave 28%, `perf_report.py` GAINS); drop `volatile` and checks for proven RAM bases (r15, globals) |
| 2 | Registers | C locals inside a body (good); r8..r14, fr12..fr15 (whole FPU where flagged) written to globals at every call and exit and re-read after; the guest stack is guest memory: PS2 sample 9,078 of 10,899 loads and 1,014 of 2,587 stores are `r15`-relative | Same model: `sh4_set_r(14,r14)` before / `r14 = sh4_r(14)` after each call; DF sample 840 of 1,711 loads and 471 of 1,027 stores are `r15`-relative, each a swapped out-of-line access | call; instruction (stack) | Yes: frame promotion (non-escaping stack slots to locals) and callee-saved sync only where a callee reads them |
| 3 | Flags, delay slots | `t` is a C local, set where the instruction sets it; dead sets are left to the compiler. Delay slots folded at translation. Not a runtime cost except `sh4_set_t` at exits | Same | none / exit | n/a |
| 4 | Calls | Every call, even to a constant target, is `tc_call` (`tx_rt.c:356`) -> `call` (:335: prof, work count, perf stack, hooks) -> `call_target` (:273: 12 global writes, overlay lookup, hashed glue cache :154) -> generated glue -> `fn_X` -> `port_tx_enter` (:99, a stack scan when args > 32 bytes) -> `body`. Args go through a 24-word `TcArgs` | `tc_call` (`sat_call.c:470`): save-state check, work count, a yield every 4096 calls, binary search `find`, task, logo, movie, menu and trace checks, depth stack, r8..r14 copy, feature hooks, `run_frame` writes the 8 stack words to guest memory | call | Yes: direct C call for a constant target whose callee is nativised (the glue's work done at build time); hooks stay as a build-time list |
| 4b | Local subroutines and computed returns | A `bsr` into its own body (hand-written asm) is `pr = ret; goto` and each `rts` becomes a full state sync (25 global writes) then a linear `if (pr == ...) goto` chain: 8c188422 has 1,722 compares over 82 return sites, 8c18bf20 1,344 (translate.py:721, :2131) | Not seen in the sample | call (internal) | Yes: return-site switch, state sync only on the real exit |
| 5 | Bookkeeping and guards | `work_add` / `g_work_on` counters, `g_prof_on`, `g_perf_on` and hook tests per call (cheap branches) | Per call: as row 4; per access: the poll counter. Overlay translations (off in the live build) start with `sat_resident` (4 guest reads, `sat_call.c:140`) and `find` re-checks duplicates | call | Partly: counters compiled out of a nativised body; guard once per overlay load, not per call |
| 6 | FPU modes | Modes followed statically; `sh4_fschg()` stays a runtime call on mode switches (32 in 8c188422, 65 in 8c18bf20); paired moves split in two; `/fp:strict` | No FPU | instruction (switches) | Yes for `fschg` pairs whose mode is known both sides |
| 7 | Wait loops | Only where named: `spin_waits` in project.json -> `tc_spin` (translate.py:380), `port_spin_word` (`tx_spin.c`) | A runtime guess: `sat_busy_poll` every 65,536 reads, `sat_poll_hint` on cache-through reads (`sat_mem.c:302`). DF live: the game polling a flag is 1.4-2.3 ms mean, 6.3-7.1 ms p99 per tick (U071 ana4) | tick | Yes: a detector over the code (loop with no stores, exits on a load) for every game |
| 8 | Build | Game C at `/O1 /fp:strict /arch:SSE2`, 32-bit (`port/CMakeLists.txt:34`, :46 `PORT_GAME_O2` OFF); kit at `/O2`; no `/GL`/LTCG, no PGO, no cross-TU inlining (one TU per function) | Same flags | all | Yes: `/O2` + LTCG for nativised C (judge stays `/O1`) |
| 9 | Readable C | Real pointers, structs, direct C calls, host frames: removes 1, 2, 4 and 4b for what it covers; still `/O1`, 32-bit, and a translated callee still goes through glue. PS2's hot two are translator C | Big-endian `be_get`/`be_set` (`runtime_rd/rd_be.h`): an inline swap, no call | - | Readable C is the end state per function; the nativiser covers what it does not |

Three findings carry most of the weight:

1. **Calls are the dearest unit.** A guest call costs four out-of-line host calls, ~60-80 memory operations of
   argument and state shuffling, and on Saturn a dozen feature tests and a binary search. PS2's 200-function sample makes
   987 calls; DF's 60 make 418. None of this is behaviour: it is the judge's call model kept in the play path.
2. **The stack and the callee-saved registers live in guest memory.** Half (DF) to most (PS2 sample) of all memory
   operations are `r15`-relative spills; on Saturn each is an out-of-line, byte-swapped call. PS2's two hot draw
   functions also pay a full 25-word state sync and up to ~90 compares at every internal return.
3. **The Saturn memory path is where the Dreamcast was before its accessors were inlined** (the change that gave 28% of
   a heavy frame). Dragon Force's live tick is dominated by the interpreter and by polling, which no change to translator
   C touches: those are taxonomy rows 1 and 2 below, not memory overhead.

## 2. The report every game answers once translation completes

One fixed report, `nativiser report`, written to the game's `.work/nativiser/<date>/REPORT.md` and `.json`. The first
line is the coverage line ("Raw C and readable C both 2,731 of 2,731"); each later answer names its data source.

### A. Can we measure it
| Question | Source | Exists? |
|---|---|---|
| Is the exact build identified (disc hash, exe sha, kit and game commits)? | game log header; `live.json` | yes |
| Does a saved state open and reach a named scene, for each standard scene (front end, play, heavy play)? | `perf.py template` / `check`; scene states | yes (per game by hand) |
| Is each scene found by a rule that survives a rebuild (a log line or guest address, not a blank number)? | template `--end-at-log` | partly |
| Which call is the game's own update, on which thread, how often per blank? | fixed-clock call counts (`perf.py all`'s profile pass), `prof_calls.c` | partly: the root is not named |
| What marks one tick from the next and which clock is game time, so a pause or load is not a lost tick? | `run.ticks.csv` tick rows | yes |
| Can anything else change memory we rely on (interrupts, second CPU, DMA, overlays, self-modifying code)? | `written_code`, overlay table, slave-CPU call counts, `sat_check_report` | scattered; no single answer |

### B. Where does each tick go
| Question | Source | Exists? |
|---|---|---|
| p50/p99 make time per scene against the bar (60 fps now) | `perf.py segment` | yes |
| Tick split: game code (translated / readable / interpreted), kit parts (video, audio, disc), waits, system | `run.ticks.csv`, `late-*.json` | yes |
| Top functions by inclusive and self time, with call counts | sampler + `perf_map.py` + fixed-clock counts | yes |
| Per function: which codebase runs it (readable, translator, interpreter, stub) | `tx_port.py` pick, `gen_saturn` table, interpreter address list | yes, not joined |

### C. Where is the waste, and of which kind
| Question | Source | Exists? |
|---|---|---|
| For each top-N function: its waste kinds (taxonomy, section 3) and the share of its cost each explains | static scan of its C + per-function counters | **no** (new: `nativiser scan`) |
| Per-call overhead per function: calls/tick x measured cost of the call path | fixed-clock counts + a micro-benchmark of `tc_call` per kit | **no** (new) |
| Memory operations per tick, and the share that are stack-relative | per-function static counts x call counts | **no** (new) |
| Time in interpreted code, by address, and its idle share | interpreter profile (`Dragon Force/.work/interp-prof`, in progress) | being built |
| What a fix would give back, as a range with its precedent | `perf_report.py` GAINS + the transform ledger (section 4) | partly |

### D. How well do we know the code (difficulty rating)
| Question | Source | Exists? |
|---|---|---|
| Functions/globals/structs with names and types: count and share of the tick | readable registry (`state/readable.json`), headers | yes |
| Is the call graph complete from the update root? Unknown targets | TcGraph/TcCalls + `dispatch_report` ("by argument words", "no host function") | yes, not summarised |
| Can indirect calls be followed (tables, callbacks, stored pointers)? | `dispatch_report`, translator switch tables | partly |
| Is there readable C to confirm meaning for each top-N function? | `state/readable.json` | yes |
| Is each replaced function proven for this exact build (judge PASS with sha) and can the tool find it again after a rebuild (byte signature, not address)? | judge results rows (sha256), TcSig/TcSigs | yes / partly |

The rating is a letter per game (A: named, typed, complete graph, readable C for the top 20; D: none) and per top-N
function, so a work order says how much an agent must discover before it edits.

## 3. Waste taxonomy and detectors

| Kind | Detector (benchmark + static) | Automatic fix | Agnostic? |
|---|---|---|---|
| Interpreter fallback | sampler time in the interpreter; interpreter address list | Translate the code (overlay translation with guards) | Yes (per CPU) |
| Idle / poll loops | Static: a loop whose body has no stores and no calls and whose exit tests a load (or a hardware read); dynamic: `wait_poll` share, the same address read N times unchanged | Wait for the event (blank, interrupt, other CPU's write) in place of the spin, as `tc_spin` | Yes (per CPU; the event per console) |
| Copy / fill loops | Static: a loop that only loads from p, stores to q, steps both (or stores a constant); dynamic: self time in it | `memcpy`/`memset` with the byte-order and alias rules kept (overlap and mirror views checked) | Yes |
| Math helpers | A call to a known runtime routine (SHC divide, multiply, sqrt) by signature | Inline native expression with the guest's exact results | Per toolchain (signature list), not per game |
| Hot tiny callees | Fixed-clock count high, body under ~20 instructions, constant call sites | Direct call (or inline) skipping the call path | Yes |
| Call-path overhead | calls/tick x path cost; `tc_call` share in samples | Direct C calls with build-time glue; state handed in locals | Yes |
| Internal returns (local subroutines, computed PR) | `if (pr == ...)` chains, `bsrl` in translator metadata | Return-site switch; sync only at the real exit | Yes |
| Memory-access overhead | Accessor self time; static count x calls | Inline accessors; no checks or `volatile` for proven RAM bases | Yes (per console's memory map) |
| Register and stack spills | `r15`-relative share; callee-saved syncs per call | Frame promotion: stack slots whose address never escapes become locals; callee-saved state passed only where read | Yes |
| FPU mode switches | `sh4_fschg` per tick | Fold switches whose both sides are known | Yes (SH-4) |
| Emulated hardware in the play path | Kit parts in the tick (VDP1, VDP2+compose, sound CPU) | None here: kit work (a native renderer or HLE), handed to the kit's owner | Shared per console, outside the nativiser |
| Heavy game logic (genuine work) | High self time with little of any kind above | None: work order for a native rewrite proven by replay | Per game: work order only |

A kind is "automatic" only if its detector and transform know nothing of one game: they read the CPU's code, the
console's memory map and the translator's metadata. Anything matched by address goes to a work order.

## 4. The pipeline

```
perf.py segment (per standard scene)  ->  nativiser rank   (functions and kit parts by measured ms/tick, highest first)
                                       ->  nativiser scan   (static kinds per function, section 3)
                                       ->  nativiser judge  (apply where out of date, judge the hot set raw and as built,
                                                             record, report section: see "The judge built in")
                                       ->  one replay per transform, off = identical
                                       ->  perf.py segment again (A/B, interleaved, same machine)
                                       ->  nativiser orders (work orders for what is left over a threshold)
```

- **Rank** joins `late-*.json` / sampler rows with the fixed-clock call counts and the codebase of each function.
  Order is by ms per tick at p99 of the heavy scene; ties by the share of late frames.
- **Classify** each ranked item with the detectors; an item can carry several kinds, each with its estimated share.
- **Apply** runs only transforms on the transform ledger (`docs/NATIVISER_TRANSFORMS.md`, new): each row names the
  transform, the consoles it applies to, its switch, its proof, and the gains measured on each game so far. A transform
  is added to the ledger only when it is agnostic (section 3).
- **Re-benchmark** keeps a transform only if the A/B difference is outside the run-to-run spread.
- **Work orders** (`orders/<rank>-<addr>.md`), one per item still above 2% of the tick: function and scene, measured cost
  (ms/tick mean and p99, calls/tick), its kinds and why automation declined each one (no agnostic transform; transform
  refused, with the refusal; transform made no measurable gain), the difficulty letter, what readable C exists, and the
  proof needed (judge vectors for the function, one replay with zero differing frames, the A/B benchmark).
  An agent works the orders in rank order; each order ends with its measured gain written back.

## 5. The third codebase

- **Where:** `decomp/main/native/` in each game's workspace, beside `harness/`, `translated*/` (raw C) and `readable/`.
  Generated files are never edited by hand: `native/gen/ADDR.c` comes from `nativiser apply`, `native/src/ADDR.c` is
  an agent's work order result, and `native/state.json` holds per file: source sha (the judged raw or readable file it
  came from), transforms applied, the judge verdict of the nativised file, its gain.
- **Regenerated** whenever its source's sha changes (a re-judge), like `tx_sqfast.py`'s copies today: the judged file is
  never touched; the build includes the nativised copy only when its row says PASS and the sha matches.
- **Switchable:** one game.json switch per transform (`native: {"direct_calls": true, ...}`) and one master switch;
  off builds exactly today's files. The pick order per function becomes: hooks and kit, then native (if on and PASS),
  then readable, then translator C, then interpreter.
- **Proven:** every nativised file passes the judge on the function's existing vectors (the judge already runs any C
  against the oracle); one replay of the heavy scene shows no differing frame with the transform on versus off; the
  Saturn fallback check (`sat_check_report`) and the Dreamcast lockstep stay available as answer keys.
- **Agnostic layering:** shared across consoles: rank, report, work orders, the C-level transforms that only rewrite
  the raw-C form (direct calls, internal returns, frame promotion, copy/fill, hot callees). Per CPU: the decoder-level
  detectors (poll loops, local subroutines, math helpers by signature), the memory map for proven-RAM bases, the FPU
  mode fold. Per console kit: the call path and its glue, the wait-for-event primitive. Per game: nothing but its
  game.json switches and its work orders.

## 6. First milestone (M1) and the next three

**M1: the call path and the accessors, on Power Stone 2 and Dragon Force (translated code only).**

1. `nativiser rank` + `report` (sections A-D, with C's rows from a first `scan`) for both games from existing
   `perf.py segment` runs: one fight state (PS2) and the map state (DF); the scan reuses the counts made for this audit.
2. Three transforms, both consoles: (a) inline memory accessors with the checks removed for `r15` and constant RAM bases
   (Saturn: the DC `tc_rt_inline.h` pattern with `bswap`); (b) internal-return switch and exit-only state sync (SH-4
   translator output; the SH-2 detector reports zero sites if none); (c) `/O2` for nativised files (the
   `PORT_GAME_O2` switch already exists).
3. Proof per transform: judge vectors on every changed function, one replay each game, off = identical.

Expected gain, from section 1's numbers and the measured precedents (estimates until the A/B runs):
- PS2: translated code is ~60% of a fight tick (p99 4.8-6.8 ms on the user's laptop); the two draw functions are 21.5%.
  The return chains and syncs are a fixed tax on every internal return in those two; with (a) and (c) a 10-25% cut of
  translated time is plausible: about 0.3-1.0 ms off p99.
- DF: game code is 3.6-4.4 ms mean / 8.3-9.5 ms p99 per tick, mostly interpreted. M1 touches only the translated share;
  the out-of-line accessors are the same case that gave the Dreamcast 28%. Expect a small gain (0.2-0.6 ms) now, and
  the full one when the overlays leave the interpreter (card `ovl`).

**M2: the call path, registers and the stack.** Designed in full in `docs/NATIVISER_M2.md` (2026-11-24): ranking that
counts the call path in ms first; the rewriting passes become the nativiser's input, so M1's hottest functions come
back; then direct calls and an O(1) call table, register summaries checked by the judge, internal returns as local
edges, stack slots as locals, small-callee inlining only if LTCG misses, and the SH-4 FPU mode fold. Each transform is
switchable, with its fall-backs and a per-console table. The largest static tax in section 1.

**M3: the poll-loop detector** in translator and interpreter for every game: DF's 1.4-2.3 ms mean / 6-7 ms p99 polling
is the target number; Dreamcast games lose their hand-named `spin_waits`. A compiler barrier on every backward branch
is the safety net for dropping `volatile` (`NATIVISER_M2.md`, section 6).

**M4: work orders** for what is left: PS2's model and shadow draw if still over 2% each, and the kit's emulated video
(DF VDP2+compose 2.1-4.0 ms, VDP1 1.5-3.1 ms mean per tick) handed to the kit as hardware work, not translator work.

## 7. Reuse and new

Reused as they are: `perf.py segment` / `all` / `report` and `perf_report.py` GAINS; `perf_map.py`; the fixed-clock call
counts (`prof.c`, `prof_calls.c`); `work_count.h`; `dispatch_report`, `port_stub_hot`; the judge (`dp_judge.py`,
`regress.py`) and `cfgcheck`; `simplify.py`'s switchable passes (the pattern for transforms); `tx_sqfast.py` and
`tx_edits.py` (the pattern for a generated copy of a judged file); `sat_check_report` and the DC lockstep (answer keys);
TcSig/TcSigs (signatures that survive a rebuild); `readable.json` and TcGraph (difficulty).

New: `port/tools/nativiser.py` (rank, scan, report, orders; it reads, it never runs a game itself: runs go through
`perf.py`), the transform ledger `docs/NATIVISER_TRANSFORMS.md`, the `native/` workspace folder and its state file, the
three M1 transforms (as passes beside `simplify.py`, one per CPU where the C differs), and one micro-benchmark of each
kit's call path. Nearest existing for the tool: `perf_report.py`, which ranks by tier but knows nothing of waste kinds
or the code; extending it past its cap would mix static analysis into the sampler's reader, so the scan is a new module
that `perf_report.py`'s output feeds.

## M1 results, admission rules, ram_access

Moved to `docs/NATIVISER_M1.md` (2026-11-25): M1's measured gains (o2 about 4.9% and ret_switch about 1.5% of Power Stone 2's game time), the judge running the copy as built, ram_access tried and removed, and the five admission rules.

## The report (`nativiser report`, 2026-11-25)

The user, 2026-11-25: "The purpose of the tool is to highlight what should be fixed and how as well, not just
auto-fix", and "we should be checking if these still happen / exist, that would help understand if the tool is
working". So the report is judged by whether it finds waste known by counting, not by a frame rate.

`py -3.12 port/tools/nativiser.py report --seg NAME=DIR [--calls NAME=FILE] --map EXE.map --c-dir DIR ... --console C
--game-json FILE --out DIR` writes `REPORT.md` and `report.json` (code: `port/tools/nativiser_report.py`).

- **Input:** one perf.py segment per scene, kept with `--keep`, and optionally the kit's `--prof-calls FILE` from a
  run of the same scene (calls counted by caller and target). Saturn's kit has both; `--prof-calls` and the
  interpreted shadow stack are switchable, and with them off the build is identical (live vs branch vs branch with
  `--prof-calls`, Dragon Force fixed-clock replay of 9,307 frames: 0 frames, 0 of 16 RAM dumps and the sound differ).
- **Per scene:** tick mean, p99 and worst against 16.67 ms per tick part, naming the machine. MAGNUS and laptop2
  rank only.
- **Per guest function:** ms per tick, self and inclusive. A sample is put in one bucket from the kit's section and
  the exe function it was in, and charged to a guest function from the sampler's stack, which includes the
  interpreter's frames. Call-path time goes to the caller in proportion to its counted calls (without counts, to the
  frame under the callee, and the report says so).
- **Waste class with evidence:** the bucket for time outside the function's own body (interpreter, call dispatch,
  memory helpers, time model, hardware, library, native, resume). For time in its own body, a class from its
  generated C:
  - a wait/poll loop: a loop with reads and no stores or calls, when such loops are all the function's loops or
    the function is small;
  - a math helper: a function whose only work is the CPU's divide unit (SH-2: `ffffff00`-`ffffff1f`);
  - otherwise genuine game logic.
  The rules read the CPU's code and the console's memory map only. A poll's reads and a divide's unit accesses count
  as that class, not as memory or hardware.
- **Fix:** an existing transform, a designed one (section 3, NATIVISER_M2), kit work, or a work order. A work order
  is raised when a function's `heavy`, `native` and `library` time together pass `--order-ms` (0.25 ms per tick).
- **Closing sections (2026-11-25, `port/tools/nativiser_priority.py`):** "Top priority for performance (left
  alone)" and "Automation: what is left to build", with a summary line under the heading; work orders are printed only
  with `report --orders on` (see the current focus below). `nativiser_priority.py rerender --json` renders a saved report.
- **Totals per scene:** what automation could remove, what work orders cover, and what is not CPU game code (kit
  chips, time model, system, resume). Polling and pacing are shown apart: freeing a wait shortens nothing until the
  wait becomes an event.

**Measure from a replay from boot at a fixed clock** (`--fixed-clock 1 --present tick`). After a state load the
Saturn kit runs the frames that were open in its interpreter until they return (`sat_interp_resume`). A game's main
loop never returns, so a segment started from a state shows several ms per tick of "interpreter" that the play
path never pays. The report names this `resume` and counts it outside game code. Real-clock replay segments drifted
off the recording (Dragon Force ended in a different scene), so they were not used.

Dragon Force (map and battle, MAGNUS, 2026-11-25) against counted ground truth: `docs/proofs/2026-11-24-nativiser-report/`.

**Every guest thread (Xbox 360, `--console xbox360`, 2026-11-25).** A kit with no game-thread sections samples every
guest thread (base `perf.c`); the report then has per-thread tables led by the **critical path** (the game thread,
`PERF_GAME`: its ms are frame time) beside the sum over threads (not frame time), and the threads busy while the game
thread waited (`port/tools/nativiser_threads.py`). Add `--stretch NAME=V0:V1` (vertical blanks), `--calls
NAME=FILE` from `XB_PROF_CALLS=FILE@BLANK` (guest calls by caller, target and host thread), `--verdicts` and
`--machine`. The sampler keeps four host callers per sample (`perf_where.c perf_callers`), so C library time is split
by caller and drawing by kit object, kit function and the driver under it. Rules added, all game-agnostic:
- an emulated vector instruction (a translator helper `xv_*`) is its own class; a helper, or code the linker kept one
  copy of for many functions (identical-code folding: one address, many objects in the map), is charged to the guest
  function running it (the stack top), never to the object the map happens to name;
- a translator helper for one CPU instruction (an FPU op), and the C library it calls, are a math helper;
- the hot set (80% of translated time) is checked against the judge's verdicts and the unjudged ones listed.
Too Human (MAGNUS, 2026-11-25): `docs/proofs/2026-11-25-nativiser-report-x360/`.

## The judge built in (`nativiser judge`, 2026-11-25)

The user, 2026-11-25: "Shouldnt the nativiser have the judge built in?" Until then an agent ran apply, dp_judge and
record by hand for each variant, and a judge runtime that changed after the last judge left a build admitting nothing
(Power Stone 2's "on" build at the 2026-11-25 merge took 0 functions until someone judged again by hand).

`py -3.12 port/tools/nativiser.py judge --game PORT_DIR (--report DIR | --funcs a,b|@FILE) [--ws JUDGE_WS]
[--transforms T,..]` (code: `port/tools/nativiser_judge.py`) does, for the hot set (a report's report.json: the
functions holding 80% of translated time in each scene; or a list):
1. **Raw C:** every hot function with no current raw verdict (Dreamcast: no PASS or FAIL row for its file in
   game.json translator_c) is judged in raw form (dp_judge --sp-input, with the RawPass memo). The verdict is for the
   report only: the port still takes raw C from translator_c's judged rows, so off stays today's build.
2. **Nativised:** with transforms (game.json native, or --transforms), each hot judged function's copy is made where it
   is missing or out of date (transforms, source sha, copy sha), and judged as built (dp_judge --native at the level natc
   compiles it; strict, then caller-visible for a strict FAIL) wherever its row has no verdict or its evidence is stale
   (why_stale: a changed judge runtime, tc_rt_inline.h, harness, level or vector count). Stale evidence is cleared and
   judged again, never left for a build to drop silently. Rows with current evidence are kept, not judged again.
   `--ws` names a judge workspace with the vectors when the game's own harness is slim (meta.json only); each judged
   function's harness folder is brought into the game's workspace where it differs, so the build's fingerprint sees the
   vectors the judge saw.
3. **Raw control:** a copy that fails is judged again in its judged raw form, byte for byte at /O1 on the same harness.
   If that fails too, the report says translator_c's PASS is stale (judged on an older harness or judge), not that the
   transform broke it. The control's verdict is kept in the row for its source sha. A control that fails is then
   translated afresh (today's translator, the same harness): a PASS there makes the work order "regenerate the
   translator_c row", a FAIL a translator fix or a rewrite. Power Stone 2's 9 such failures (2026-11-25,
   `docs/proofs/2026-11-25-judge11.md`) were rows translated before the harness gained TcOut/TcTflag exports.
   A judge row that compared nothing (0 of 0 vectors: the judge workspace's harness has none) is NOVECTORS, cannot
   judge, not a FAIL.
   Every judge run passes `--all`: without it dp_judge judges only the workspace's `matched/` functions, which is why
   the M1 job left 5 of its 39 with no verdict.
4. **Results:** `judge.json` (in `native/judge/`) and, with `--report DIR`, a section in REPORT.md and report.json
   (`nativiser report --judged judge.json` adds the same section when a report is made): per hot function PASS, FAIL or
   cannot judge with the reason (no harness, did not translate, the judge's error), failures as work orders, and the
   share of the hot set's ms per tick the passes cover.

A copy that fails is never admitted: `select` takes only a PASS with current evidence, and the build's `native` line
now gives the judge's reason (`judge verdict FAIL: compare; r0 ...`, or `not judged: run nativiser judge`).

**Consoles (one interface, `nativiser_judge.JUDGES`):** Dreamcast in full. Saturn and Xbox 360: raw C only (their
dp_judge `--all --only`; Xbox 360 `--tag nat`), with `--ws`, `--out` and optionally `--verdicts` in place of `--game`. Their
nativised form is not wired: their dp_judge translates afresh and has no `--native` (judge a given file byte for byte),
`--cl-opt` or `--caller-visible`, its rows carry no judge evidence (sha256 of the C, level, mode, vectors, fingerprint;
Xbox 360 keeps a 16-digit c_sha256), and their ports (gen_saturn, gen_xbox) have no nativiser select. The judge
self-check (one wrong function first) is not on master, so the command does not run it.

Proof on Power Stone 2 (`docs/proofs/2026-11-25-nativiser-judge.md`): from no evidence, one command (337 s on laptop2)
judged the 39, 28 PASS, and the o2,ret_switch build took 18 (M1's 16 plus two M1 never judged); replays on vs master off
and off vs master off: 0 of 15,948 frames differ; a broken copy was refused with its failing fact in the build line.

## Wait loops (`wait_loops`, Saturn 2026-11-25; Dreamcast and Xbox 360 2026-12-09)

Taxonomy row 7, the report's `wait_poll` class. Code: `port/tools/nativiser_wait.py` (detection, generation, report
section), `port/saturn/sat_wait.c` (the kit's pass skip). Switch: `game.json` `"native": ["wait_loops"]`, read by
`gen_saturn.py`; without it the generated C is byte-identical (Dragon Force: 131 of 131 files).

- **Detection reads the translated C only, no addresses from a list.** A candidate is a `do { } while` or a label with a
  backward `if (c) goto` whose body reads and has no store or call. It is taken when one pass is straight-line, its
  statements are only register and T assignments and `tc_steps`, no register is carried from one pass to the next, every
  read address is a constant or a register the loop never sets, a constant address is plain RAM by the console's memory
  map (Saturn: work RAM, not the cache-through mirror or hardware), and the exit test depends on a read. Everything else
  is refused with its reason. `py -3.12 port/tools/nativiser_wait.py scan --c-dir DIR ... [--console C] [--json OUT]`
  lists them for any console (`--console saturn|dreamcast|xbox360`).
- **The transform keeps what the game sees.** After a pass that goes round again the loop calls `sat_wait_pass`, which
  adds the counts of the further passes that cannot reach an event (a spin at a multiple of `SAT_STEP_Q` steps, a busy
  poll at a multiple of 65,536 plain reads): the steps, the read count and the ring of last reads. The next real pass
  reaches the event at the same count from the same code point. A skip follows only a clean pass (exactly one pass's
  counts since the loop's last call, no boundary crossed), because an event can come inside a pass after its read and
  change the value that pass already took. The kit checks at run time that every address is plain RAM.
  `--wait-loops off` runs every pass in a switch-on build.
- **The report** (`nativiser.py report ... --before OLD/report.json`) shows each scene's work, game and wait_poll ms
  and the polling class before and after, each loop's passes per tick (real and skipped, from the kit's log), and raises
  a work order for a refused loop in a function at or above `--order-ms`.

- **Dreamcast and Xbox 360** (`port/tools/nativiser_wait_flow.py`): their kits wait for the event instead of counting
  passes, so a loop may also have exits (`if (c) { ...; return; }`), side paths (`if (c) { ... }` that fall through,
  calls allowed), stack spills and the `for (;;)` / `while` forms; it is taken when the pass itself carries no register,
  reads plain RAM or loop-invariant addresses, and an exit test depends on a read. The loop hands the kit the values its
  tests read. Dreamcast (`port/runtime/dc_wait.c`, `dc_wait_pass`): 64 passes with the same values within one vertical
  blank wait for the next one, the rule `tx_spin.c` keeps for a word a game names by hand, found from the C; built by
  `gen_port.py` (`tx_edits.passes`, copies in `tx_wait/`, before `move_tables`; a nativised copy is not taken for a
  function the pass rewrites). Xbox 360 (`targets/xbox360_ppc/port/runtime/xb_wait.c`, `xb_wait_pass`): guest threads
  are host threads, so after 16 unchanged passes each one is followed by 1, 4 then 16 pause hints, never giving the core
  away (SwitchToThread woke Full Auto's waiter a time slice late: race p99 35 to 59 ms against 27 to 29); built by
  `gen_xbox.py build` from copies in `out/wait/fn_ADDR_w.c` (their own objects: off links gen/'s again). A pass whose values change never pauses or waits. Switch: `game.json` `"native": ["wait_loops"]`;
  `--wait-loops off` keeps every pass as before, with the counts still logged (`wait loop FN#L: P passes went round,
  Q passes paused|waited ...`).

Full Auto (Xbox 360, main laptop, 2026-12-09, fixed-clock Gauntlet drive replay to blank 6680): 2 of 21,441 loops taken,
`82190328#1` (the main thread's wait on 826f8db0) the only one run. The Gauntlet gate and frame audit pass with it on
(0 STOPs, 0 unconverted skips). Pausing cuts the loop's passes from 4.70 billion to 0.45 to 0.58 billion per run, but the
race does not get faster: 41.7 and 41.5 fps (p99 31.4 / 33.0 ms) on against 43.0 and 43.8 (p99 32.6 / 26.8 ms) off, the
same within the machine's noise. The main thread waits about 115 s of the run whatever it does: the time is the other
thread's work, not the spin. So Full Auto's game.json leaves it off; the time goes to the thread it waits on. Hydro
Thunder (Dreamcast): 1 of 2,155 loops taken (8c1b5aa0, a wait for the counter at 8c3cf3c8 to move). Not yet switched on
or replayed there.

Dragon Force (MAGNUS, 2026-11-25): 105 of 610 loops taken; replay of 9,307 frames with the switch on gives 0 differing
frames, 0 of 16 RAM dumps and the same sound as live. wait_poll went from 0.23 to 0.00 ms per tick (map) and from 0.31 to
0.00 ms per tick (battle). Saturn Bomberman's C: 11 of 341 taken. Proof: `docs/proofs/2026-11-25-wait-loops.md`.

## Finishing the nativiser (automation only, 2026-11-25): the current focus

The user, 2026-11-25: "Can we focus on solely automation only improvements, so time is spent finishing the nativiser,
not working on extended scope? I am happy for functions to be left alone, but noted as "the top priority for
performance"". And on its scope: "No this isnt a global rule, its just an instruction for you today until nativiser is
completed." So until the build list below is empty, performance cards build game-agnostic transforms only; what no
transform fixes is listed in the report as "Top priority for performance (left alone)" and not worked (the report's
default; `--orders on` prints work orders as before). The ledger the report uses is `LEDGER` in
`port/tools/nativiser_priority.py`; this table is built from it and from three reports: Dragon Force (MAGNUS,
fixed-clock replay from boot, `report_r` re-rendered), Too Human (MAGNUS gameplay, critical path; its report.json was not
saved, so the figures are read from its REPORT.md and a re-render needs a rerun on MAGNUS) and Power Stone 2 (M1,
laptop2, `docs/NATIVISER_M1.md`). Ms are per tick or frame on the critical path; MAGNUS and laptop2 rank only.

Wired: D the report measures its class, T the transform exists, J its copies are judged as built; - none. GameCube has
no port kit (its translator C runs only in the judge), so nothing is wired there; the PowerPC transforms are written
once for the core it shares with the Xbox 360.

| transform | taxonomy row | status | Saturn | Dreamcast | Xbox 360 | Too Human | Dragon Force (map / battle) | Power Stone 2 |
|---|---|---|---|---|---|---|---|---|
| direct_calls (T1) + call_table (T6) | Call-path overhead, hot tiny callees | designed | D | D | D | call dispatch 4.05 (24.30 all threads, 0.101 us/call) | 0.33 / 0.19 | not measured (M2 step 0) |
| math_helpers | Math helpers | designed | D (divider) | - | D (FPU helpers) | 2.95 (fma_single; 51.03 all threads) | 0.08 / 0.00 (0.84 from a state load) | - |
| reg_summaries (T2) | Register and stack spills | designed | D | D | D | 2.46 | 0.00 | not measured |
| inline_accessors | Memory-access overhead | designed (Dreamcast: inline in the kit) | D | built in kit | D (runtime helpers) | 1.77 | 0.05 / 0.06 | - |
| vector_native | Math helpers (emulated VMX) | designed | - | - | D | 0.76 (41.03 all threads) | - | - |
| wait_loops | Idle / poll loops | built | DT | DT | DT | 0.44 | 0.53 / 0.76 off; 0.00 on (proven) | hand-named spin_waits |
| frame_locals (T4) | Register and stack spills (stack) | designed | D | D | - | not split | 0.17 / 0.18 | not measured |
| o2 | Build | built | - | TJ | - | - | - | 0.13 (4.9% of 2.74 ms game) |
| ret_switch, then local_returns (T3) | Internal returns | ret_switch built; T3 designed | D (none found) | DTJ / D | - | - | - | 0.04 (1.5%) |
| fpu_fold (T7) | FPU mode switches | designed | n/a | - | n/a | - | - | not measured (no class yet) |
| inline_small (T5) | Hot tiny callees | designed, only if LTCG misses | - | - | - | - | - | - |
| copy_fill | Copy / fill loops | not designed | - | - | - | no detector | no detector | no detector |
| translate | Interpreter fallback | built (translator, onboarding) | DT | - | - | - | 0.01 | - |

Prerequisite for every transform on Saturn and Xbox 360: nativised judging (their dp_judge has no `--native`, `--cl-opt`
or `--caller-visible`, rows carry no evidence, and gen_saturn / gen_xbox have no select: "The judge built in").

**Build list** (highest measured ms first, cross-console before single-console):
1. direct_calls + call_table: 4.05 (Too Human), 0.33 / 0.19 (Dragon Force); Saturn, Dreamcast, Xbox 360.
2. math_helpers, PowerPC FPU part first: 2.95 (Too Human); SH-2 divider 0.08 (Dragon Force); Xbox 360 (GameCube's core), Saturn.
3. reg_summaries: 2.46 (Too Human); Saturn, Dreamcast, Xbox 360 (after item 1: it needs direct calls).
4. inline_accessors: 1.77 (Too Human runtime helpers), 0.05 / 0.06 (Dragon Force); Saturn, Xbox 360.
5. frame_locals: 0.17 / 0.18 (Dragon Force); Saturn, Dreamcast.
6. wait_loops primitive for Xbox 360 and Dreamcast: 0.44 (Too Human); Dragon Force: switch it on (0.53 / 0.76 to 0.00).
7. o2 wired for Saturn and Xbox 360: Power Stone 2's 4.9% precedent (0.13 ms).
8. vector_native: 0.76 critical (41.03 all threads); Xbox 360 only.
9. local_returns: 0.04 precedent; Dreamcast only. Then fpu_fold, inline_small, copy_fill once a detector measures them.

**Card 1: direct_calls + call_table (M2 step 2, after step 0's call-path rank on Power Stone 2).** Recognises: a
`tc_call` with a constant target whose pick is fixed at build time (not overlay or slot RAM, not an Xbox boundary range
or import, no call hook, no setjmp/throw in the callee tree, no run-time pick switch); for T6 every code address of the
main image. Emits: a direct C call to the picked body with the counters (`prof_call`, `work_add`, `perf_push/pop`) and
every state-changing step of the call path kept at the site (Saturn: call count, 4096-call yield, save-state check,
`tc_steps`; Xbox: the thread safe point), full state published (no summaries); one flat address table in place of
`glue_of`/`find`/`find_fn`+`find_imp`; a start-up stop if a registered hook is on a direct-called address. Off:
game.json `native` without `direct_calls`/`call_table` builds today's files. Proof: judge on every changed caller
(`nativiser judge`; the callee's text is unchanged), the table checked against the old lookup for every code address
(a built-in check at start-up in a check build), one replay with 0 differing frames against off over a scene where
hooks fire (Saturn: overlay loads). Machine: laptop2 on Power Stone 2 first (Dreamcast is the console with nativised
judging), then MAGNUS on Too Human once its judging is wired. Reuse: TcGraph/TcCalls, `nativiser.py apply/select` and
state.json, `dp_judge --native`, `nativiser_judge.py`, `prof_calls.c`/`XB_PROF_CALLS`, the report's call_dispatch class.

**Card 2: math_helpers for the PowerPC FPU.** Recognises: a translator helper for one FPU instruction (`tc_ppc.c`
`fma_single` and its siblings) that saves, sets and restores the rounding mode and tests inexact on every op, as the
report charges it (math helper, with the C library under it). Emits: the same op as a native correctly rounded host
operation (`fmaf` and the like) when the guest rounding mode is round-to-nearest, keeping the FPSCR sticky bits exact
(the inexact test stays unless no code in the image reads FPSCR, found by a scan of the translated C); any other mode
takes today's helper. Off: game.json `native` without `ppc_fpu`. Proof: the hot set's judged functions that use it keep
their PASS on their vectors with it on (the Xbox 360 raw judge, `nativiser judge --console xbox360`); a check build that
runs both helpers on every op and stops on the first difference, over one replay; then one replay with 0 differing
frames. Machine: MAGNUS. Reuse: `tc_ppc.c`, the report's helper split (nativiser_threads.py), perf_split's verdicts.

**Card 3: reg_summaries (M2 T2).** Recognises: per function the registers its body reads before writing and writes
(SH: `sh4_set_r`/`sat_set_r` syncs; PowerPC: `a.r[]`/`a.f[]` sync, r14..r31, f14..f31, CR), joined over direct-called
callees to a fixpoint; an unknown, indirect, overlay, import or hooked callee, or a yield or save point in the tree,
makes it "all". Emits: around a direct call (card 1), publish only the callee tree's read set and reload only its write
set. Off: `native` without `reg_summaries`. Proof: the judge's poison run (registers outside the read set random per
vector, outside the write set unchanged), so a wrong summary fails; one replay with a save and load mid-scene, 0
differing frames. Machine: laptop2 (Power Stone 2), then MAGNUS (Too Human). Reuse: `scan_c` reg_sync and `scan_ppc`
ARG_SYNC counts, TcGraph, M2 section 3 T2.

## Decisions (the user, 2026-11-24)

The three open questions below were answered on 2026-11-24, with two more decisions the same day:

1. **Full optimisation, with whole-program optimisation.** Nativised C compiles at `/O2` with `/GL` and links with
   `/LTCG`; it is judged at `/O2` on the oracle's vectors (`dp_judge.py --native DIR --cl-opt /O2`). The user: "Yes full
   optimization. That would allow the compiler to fix a lot of our problems". So the compiler's gain is measured first,
   alone, before any transform is written by hand.
2. **Judged only on what the caller can see.** Stack slots may become locals: `dp_judge.py --caller-visible`
   (`core/compare.caller_visible_lo`) treats the whole stack below the entry r15 as the function's own; memory under
   the stack, named globals, calls (targets, arguments, call snapshots), the exit registers and the return value are
   compared as before. The user: "Yes". A copy is judged strict first; the caller-visible rule is used only for those
   that need it, and `native/state.json` records which.
3. **Work orders are triggered by milliseconds against the 60 fps bar (16.67 ms), not by a percentage.** The user: "Yes
   milliseconds".
4. **Readable C is not a required stage;** it is made on demand for functions picked for rewrite.
5. **The bar is 60 fps** and covers existing games too (`docs/RUNTIME_TARGET.md`); 144 fps is the later aim.

Standing direction (the same day): automation is game-agnostic (console-wide or cross-console); a hand-coded transform
for one game's function is never automation, it becomes a work order. Highest measured cost first, automation first.
Raw C and readable C stay the judged record; nativised C is a third, generated codebase (`decomp/main/native/`), every
transform switchable, off = identical.

## Open questions for the user (answered: see Decisions)

1. Nativised C is compiled at `/O2` with LTCG and judged on the oracle's vectors at that level, not at the judge's
   `/O1`. Acceptable, given every transform is switchable and proven by replay?
2. Frame promotion changes what a function writes to its own stack below its entry r15. The judge compares the write
   set today; should nativised code be judged on the caller-visible writes only?
3. Work-order threshold: 2% of the heavy scene's tick, or a fixed ms figure against the 60 fps bar?
