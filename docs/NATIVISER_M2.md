# Nativiser milestone 2: the call path, registers and the stack

Status: design, 2026-11-24 (branch `nativiser-m1`). Nothing here is built. Parent document: `docs/NATIVISER.md` (the
audit in section 1, M1's results, the admission rules, the Decisions). The user, 2026-11-24, after the comparison with
an outside recompiler below: "Implement those into the design".

## 1. Where the ideas come from

Our own findings, from `NATIVISER.md`:
- The audit (section 1, rows 2, 4, 4b, 6): a guest call goes `tc_call` -> hooks -> glue lookup with a 24-word argument
  record; the stack and r8..r14 live in guest memory; an internal return writes ~25 state words and then dispatches;
  register state round-trips through globals at every call.
- M1 measured about 6% of game time (o2 about 5, ret_switch about 1.5). After the admission rules, the hottest
  functions (8c188422, 8c17f620, 8c18bf20) are not in the build, because `move_tables`, `sq_fast` and `tx_edits`
  rewrite them (Admission safety, point 3).
- An outside review ranked the remaining costs: constant-target calls, state sync at internal returns, stack slots as
  memory, register round trips. It also found that `rank` sorts by self time (`nativiser.py rank`, `share4`), so the
  cost paid in the call path is invisible to it.
- FPU mode switches (`sh4_fschg`) stay runtime calls.

The public MIT project **Xbox360XEXRecomp** (a static recompiler for Xbox 360 games) was read for ideas. Nothing was
copied: no code, no text. The approaches below were seen working there, and checked against our copies of its
`tools/recomp` and `runtime/cpu` sources, except where marked:
1. Register summaries per call: guest registers are locals; a direct call to a callee whose whole call tree is known
   stores and reloads only the registers that tree reads or writes; any unknown, indirect, import or overridden callee
   means "all"; the sets spread over the call graph to a fixpoint.
2. Direct C calls for known targets; indirect calls through a flat table indexed by code address.
3. Small callees (up to 64 instructions, exact summary) copied beside their callers so the compiler can inline them;
   built at -O2 with a raised inline threshold.
4. A compiler barrier on every backward branch, so a spin loop re-reads memory.
5. Hooks name the registers they use, and only those are stored around them.
6. XDK library functions found by signature, per XDK build. **Not verified:** our copies show only a per-XDK-build
   config include (`[xex] xdk = build`), not the matcher; the rest comes from the comparison notes.

Seen there and not taken: no judge (correctness rests on the recompiler alone), host estimates for some vector maths,
and exceptions only logged. One detail worth taking: at start-up their runtime stops if a function whose callers were
built against its summary has been replaced by host code the recompiler did not see. Our direct calls get the same
check (T1).

## 2. The rules every transform keeps

- Game-agnostic: each transform reads the CPU's code, the console's memory map and the translator's metadata, never a
  game's addresses. One game's special case is a work order.
- Generated, never edited by hand; one game.json `native` switch per transform; off builds exactly today's files.
- Judged on what the caller can see (`dp_judge.py --native`, strict first, `--caller-visible` only where needed),
  then proven by one replay with zero differing frames against off.
- Admission as now: a copy reaches a build only as the judged text, frozen with its sha256, with the judge's evidence.
- Order of work follows measured milliseconds (section 5), automation first.

## 3. The transforms

Each item: what it does; the analysis it needs; when it falls back to the safe form (today's code for that site); how
it is judged and what the replay must also cover; the audit cost it removes.

### T1 `direct_calls`: a C call for a known target

- **Does:** a `tc_call(CONST, &args)` whose target resolves at build time becomes a C call to the function the glue
  would pick (its native copy or its translator body), with arguments passed as C parameters, not a 24-word record.
- **Needs:** the call graph with constant targets (TcGraph/TcCalls), the build's pick per address (the same order the
  runtime uses: hooks and kit, native, readable, translator C, interpreter), and the build-time hook list.
- **Falls back when:** the target is not constant; the target is in overlay or slot RAM (Dreamcast `overlay_find_glue`,
  Saturn overlay rows guarded by `sat_resident`) or in an Xbox library boundary range or import; the pick can change at
  run time (a run-time switch, `--ovl-interp`, a feature flag); a call hook is registered on the callee (Dreamcast
  `call_hooks` can skip the call); the callee tree contains setjmp/longjmp or a C++ throw (Xbox `xb_jmp.h`, `xb_eh.h`
  walk the per-call record); a debug mode that reads the call record is on (Xbox `XB_ARGLOG`, trace, fault injection).
- **Hooks:** the hook list becomes a build input. At start-up the runtime checks every registered call hook against
  the list of directly called addresses and stops with the address if one is direct-called. A hook can never be
  skipped silently.
- **Instrumentation:** the direct call keeps the cheap counters inline, under their flags: `prof_call` (the
  fixed-clock counts rank needs), `work_add`, and `perf_push`/`perf_pop` (the sampler's call stack). A profile of a
  direct-call build still attributes time to callers.
- **Determinism:** anything in the call path that changes game state stays at the site. Saturn: the call count and
  the yield every 4096 calls (they give the slave CPU and interrupts their turns), the save-state check, and
  `tc_steps` charging in the `sat_steps` time model, which is saved in states. Xbox: the thread safe point
  (`xb_thread_safe_point` while `xb_suspends`). A save state taken mid-call must see the same guest state as off.
- **Judged:** the callee's text is unchanged; the caller's copy is judged as usual (the judge's call snapshots see the
  same target and arguments). The replay covers a scene where the kit's hooks fire. Saturn: also a scene with overlay
  loads and slave-CPU work, and `sat_check_report` showing no DIFFER.
- **Removes:** audit row 4 for constant targets: the glue lookup, the argument record and 3 of the 4 host calls.

### T2 `reg_summaries`: registers published only where they are read

- **Does:** guest registers stay C locals across a call. Before a direct call the caller publishes only the registers
  the callee tree reads; after it, it reloads only those the tree writes. State reaches the globals at a real exit
  only where the caller's own callers read it.
- **Needs:** per function, the set of registers (r0..r15, PR, T, MACH/MACL, FPUL, FPSCR, fr/xf; PPC r, f, CR, CTR, XER)
  its own body reads before writing and writes; the union over callees iterated to a fixpoint over the call graph; an
  unknown, indirect, overlay, import or hooked callee makes the caller "all". Hook register lists (section 6) narrow
  "all" for hooks.
- **Falls back ("all") when:** any callee in the tree is outside the nativised set or not resolved at build time; an
  observer can read register state mid-tree: an interrupt handler or the other CPU running on the same register
  structure (Saturn yields inside calls), a save-state point inside the tree, a hook without a register list; the
  function is written by another pass after the nativiser (excluded by section 4).
- **The summary is a claim about caller-visible state, so the judge checks it twice.** On the callee: the judge runs it
  with every register outside its read set poisoned (random values per vector) and must get the oracle's outputs, and
  every register outside its write set must leave as it came in. On the caller: call snapshots are compared on the
  callee's read set only, with the rest poisoned in the harness, so a caller that relied on a register the summary
  omits fails. A wrong summary fails the judge; it cannot pass by luck of equal values.
- **Replay also covers:** a save state made and loaded inside the scene.
- **Removes:** audit row 2's register round trips at calls (r8..r14 and the FPU bank to globals and back).

### T3 `local_returns`: internal returns as local edges

- **Does:** extends M1's `ret_switch`. A `bsr` into the same body and its `rts` become a C switch on the return site
  with no state written; the ~25 state words are written only at the function's real exits, under T2's rule.
- **Needs:** the translator's local-subroutine metadata (`bsrl`), the return sites per subroutine, T2's sets.
- **Falls back when:** PR escapes (stored to memory, or a computed return not among the known sites); an observer
  inside the subroutine reads state (a call to a non-summarised callee keeps its sync at that call).
- **Judged:** strict on exits; the function's exit registers and memory are unchanged by construction.
- **Removes:** audit row 4b: the 25 global writes and the compare chain per internal return.

### T4 `frame_locals`: stack slots promoted to locals

- **Does:** a stack slot (r15 or r1 plus a constant, inside the function's own frame) whose address never escapes
  becomes a C local. On Saturn each such access is today an out-of-line byte-swapped call.
- **Needs:** the frame's extent (the entry stack pointer and every adjustment, all constant), escape analysis: a slot
  escapes if its address is computed into a register that is stored, passed to a call, returned, or used with a
  non-constant offset; alias analysis against every other access through a base that could point into the frame.
- **Falls back when:** any slot's address escapes, so the whole frame stays memory (a slot-by-slot rule is a later
  step); the stack pointer is changed by a non-constant amount; a stack argument area is read by a callee
  (caller-visible, stays memory); setjmp, longjmp or an exception unwinds through the frame; another thread can see
  the frame (an Xbox overlapped I/O block or event on the stack escapes by the rule above); an interrupt handler on
  the same stack (it writes below the stack pointer only, so slots above it are safe; slots below it stay memory).
- **Judged:** caller-visible (Decision 2: the stack below the entry r15 is the function's own). The judge's address
  checks already catch an access that leaves the frame. The replay covers a scene with saves and loads mid-scene
  (Saturn: `check_call` fallback checks, which diff work RAM around the stack, run with the transform off only).
- **Removes:** audit row 2's stack traffic: 9,078 of 10,899 loads in PS2's sample, about half of DF's accesses.

### T5 `inline_small`: small callees within the nativised library

- **Does:** a callee with an exact T2 summary and a short body (start at 64 guest instructions, as seen working in
  Xbox360XEXRecomp; tune by measurement) is made available to the compiler beside its callers so it can be inlined.
- **Note:** nativised C is already built `/O2 /GL` with `/LTCG` (Decision 1), and LTCG inlines across files once the
  call is a direct C call (T1). The outside project copies bodies because it builds without whole-program optimisation.
  So T5 is built only if a profile after T1 shows hot small callees LTCG did not inline (`/d2inlinelogfull` or the
  map file answers it).
- **Falls back when:** as T1, and the callee is not exact under T2.
- **Judged:** nothing new to judge (the callee's text is its judged text); the replay as T1.

### T6 `call_table`: O(1) lookup for the remaining indirect calls

- **Does:** one flat table from code address to host function, built at link time, replaces the per-call search:
  Dreamcast's hashed glue cache and `glue_search`, Saturn's binary search `find`, Xbox's linear boundary scan plus the
  binary searches `find_fn` and `find_imp`. One slot per instruction position of the main image's code range; empty
  slots go to today's slow path (readable dispatch, host pointers, stops).
- **Falls back when:** the address is in overlay or slot RAM (the guarded lookups stay); the table would exceed a size
  cap (stated per console: Xbox's code range of tens of MB at 4-byte steps is the largest).
- **Judged:** no game text changes; a kit test checks the table against the old lookup for every address of the code
  range. The replay as T1.
- **Removes:** audit row 4's lookup cost for indirect calls (function pointers, vtables, jump tables of calls).

### T7 `fpu_fold`: known FPU mode changes folded (SH-4)

- **Does:** an `fschg` (or `frchg`) where the mode is known on both sides is a compile-time change; the translator
  already follows the mode statically, so the runtime `sh4_fschg()` call goes. FPSCR is written once at a real exit
  or before a callee whose T2 summary reads FPSCR.
- **Falls back when:** the mode on entry is not known (a callee "all"), FPSCR is stored to memory, or an observer reads it.
- **Judged:** strict; FPSCR is an exit fact. **Removes:** audit row 6 (32 and 65 runtime calls in the two hot functions).

## 4. M1's exclusion problem: the rewriting passes become the nativiser's input

Choice: `tx_edits`, `move_tables` and `sq_fast` run first, inside `nativiser apply`, in their build order, on the
judged file; the nativiser's transforms run on that output; the judge judges the final text; the build takes it frozen
as now. The passes themselves are reused unchanged (they are text functions); they stop writing their own copies for
functions the nativiser takes.

Why not the other way (keep the passes in the build and nativise "around" them): every pass after `select` is a
second writer of the text the compiler sees, which is the hole Admission rule 3 closed by exclusion. With the passes as
input there is one generated text per function, one sha, one judge verdict, and the hottest functions come back.

What the judge and the oracle need:
- **Moved tables:** the judge runtime takes the game's `move_tables` list and maps each `to` range onto the oracle's
  `from` range, so a read or write at `to + k` is the oracle's `from + k`. Counts (`g_move_count`) run at 0, which
  the pass defines as the original count. An access to the `to` range beyond `bytes` fails the judge.
- **tx_edits:** judged with the game's feature off, where each replacement computes what the original did (the
  pass's own rule); its prelude compiles in the judge (the lint fix of M1).
- **sq_fast:** the fast helpers keep the model's meaning for every address (`tests/test_sq_fast.py`); judged as is.
- What only the replay proves: the feature on (Power Stone 2's 8 fighters, `g_move_count` raised).

## 5. Ranking by milliseconds, the call path included (first step of M2)

`rank` today sorts translated functions by their self share of samples, so a function that is cheap itself but makes
thousands of calls ranks low, and the call path's own frames (`tc_call`, glue, `call_target`, `port_tx_enter`) rank as
kit. Required before any M2 transform:
- Per function, cost per tick = self time + calls per tick (fixed-clock counts, `prof_calls.c`) x measured cost per
  call of that kit's path, joined with the sampled time in the call-path frames attributed to the caller through the
  sampler's call stack (`perf_push` records the target; its parent is the caller).
- The cost per call comes from one micro-benchmark per kit (a constant-target call to an empty translated callee, by
  argument count), run once per kit build.
- Output is ms per tick, mean and p99 of the heavy scene, against 16.67 ms. Each M2 transform's predicted gain is the
  ms it removes from the ranked rows; work orders trigger on ms as before.

## 6. Small items

- **Hook register lists:** a call hook may declare the registers it reads and writes; T2 then stores and reloads only
  those around it, and the judge's poison run covers the hook's harness. A hook without a list stays "all".
- **Backward-branch barrier (M3, wait loops):** a compiler barrier on every backward branch inside a nativised body,
  so a loop re-reads memory each time round. It is the safety net that would let `volatile` go from plain accesses
  without hoisting a poll (one of the reasons `ram_access` was removed). It does not answer the two-views alias
  (0x8c... and 0xac...) or dropped stores; those stay reasons to keep `volatile` until M3's detector proves a loop.

## 7. Per console

Call paths read 2026-11-24. Dreamcast: `port/runtime/tx/tx_rt.c` `tc_call` (:356) -> `call` (:335) -> `call_target`
(:273, overlay glue, hashed `glue_of`). Saturn: `port/saturn/sat_call.c` `tc_call` -> binary search `find` (:138) ->
`run_frame`. GameCube: no port kit; translator C runs only in the judge runtime (`targets/gamecube_ppc/runtime/tc_rt.c`
`tc_call` :215 records the call). Xbox 360: `targets/xbox360_ppc/port/runtime/xb_call.c` (not `port/runtime/`):
`tc_call` (:434, debug checks) -> `tc_call_inner` (:493): a linear scan of the library boundary ranges, then the binary
search `find_fn` (:57) over the generated function table, else `find_imp` (:86) over imports, then `fn->fn(r, f, ...)`.
PlayStation 2: no target in this repository ("PS2" elsewhere in these documents means Power Stone 2).

| Transform | Dreamcast SH-4 | Saturn SH-2 | GameCube PPC | Xbox 360 PPC | PlayStation 2 |
|---|---|---|---|---|---|
| T1 direct calls | applies; not into overlay RAM; hooks checked | applies; keep call count, 4096-call yield, save-state check, `tc_steps`; not into overlays | when a kit exists | applies; not into boundary ranges or imports; keep safe point; not where setjmp/throw walk the record | n/a |
| T2 summaries | applies (r8..r14, fr12..15, FPU-whole) | applies; trees that can yield or save are "all" until those points move to the tick root | when a kit exists | applies (r14..r31, f14..f31, CR); guest threads are host threads, so no cross-thread register observer | n/a |
| T3 local returns | applies (ret_switch exists) | applies; the detector found no sites in DF's sample | when a kit exists | detector decides; none known | n/a |
| T4 frame locals | applies | applies; largest gain (out-of-line swapped accesses) | when a kit exists | applies; frames shared with other threads escape | n/a |
| T5 inline small | only if LTCG misses | only if LTCG misses | when a kit exists | only if LTCG misses | n/a |
| T6 call table | applies (main image) | applies (image rows; overlay rows keep the guard) | when a kit exists | applies (replaces 3 searches); size cap | n/a |
| T7 FPU fold | applies | n/a (no FPU) | n/a | n/a | n/a |

The PPC transforms are written once for the 32-bit PPC core the GameCube and Xbox 360 targets share.

## 8. Build plan

Each step is the smallest that can be proven alone. Proof means: `tools/merge_check.py` passing; judge on every changed
function; one replay with zero differing frames against off. A/B timing is paired and interleaved on laptop2 or MAGNUS;
the verdict is on the user's laptop. The next step goes ahead only if the ranked ms it would remove is larger than the
run-to-run spread and the game is still below, or near, the bar.

0. **Rank with the call path** (section 5) and the per-kit micro-benchmark. Proof: tests on synthetic profiles. Measure:
   ms per tick in the call path per game; this picks the game and decides whether steps 2-3 are worth doing.
1. **Passes as input** (section 4), with the judge's table mapping. Proof: tests; judge the 11 excluded functions;
   replay with the 8-fighter feature on. Measure: o2,ret_switch with the hot functions back (M1 suggests about 1.5%).
2. **T1 + T6** with full state published at every call (no summaries yet: behaviour equal by construction) and the
   start-up hook check. Proof: kit test of the table; judge of changed callers; replay. Measure: call-path ms removed.
3. **T2** with the judge's poison runs. Proof: tests that a deliberately wrong summary fails the judge; replay with a
   save and load mid-scene. Measure: round-trip ms removed.
4. **T3** (exit-only state). Proof: judge; replay. Measure: the two hot draw functions' share.
5. **T4** (whole-frame rule first). Proof: caller-visible judge; replay; Saturn fallback check with the transform off.
   Measure: stack-access ms; decides whether a slot-by-slot rule is worth building.
6. **T5** only if step 2's profile shows hot small callees LTCG left out. **T7** whenever `sh4_fschg` ranks in ms.
