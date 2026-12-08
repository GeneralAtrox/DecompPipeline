# Original Xbox (x86-32) target: design and first slice

Target folder: `targets/xbox_x86`. Status 2026-12-05 (fourth session): integer, string, indirect-call, kernel-import,
SSE1 and x87 code translates and is judged through the kit's own prepare, check, ledger and summary commands; the
console is onboarded by `tools/AutoOnboard` (disc to summary, no Ghidra needed) and is a row of the Game Monitor's
server queue; XDK library functions are named from the kits' own `.lib` files. MMX and the transcendental x87
instructions are not built. Four games have been run whole (section 11); `docs/XBOX_X86_QUEUE.md` is the queue and Linux state.
Everything here is decided from measurements. Where a fact is not measured yet, it says so.

Sources: the census of five retail games (`.work/xboxcensus/CENSUS.md`), the library measurements
(`.work/xboxlibs*/`, `.work/xboxleak/LEAK.md`), and the first slice's own run on ATV3 Lawless (a 2005 prototype with
its linker map, XDK 5849). Lessons taken from `docs/LESSONS.md` ("Judge and oracle", "Translators"),
`targets/xbox360_ppc/DESIGN.md` and `docs/NEW_GAME.md`.

## 1. Measured state (ATV3 Lawless, 7,043 functions)

| Measure | First slice | Judge work | Integer coverage | SSE1 | x87 (now) |
|---|---|---|---|---|---|
| Translated to C | 3,854 (54.7%) | 3,854 | 5,279 (75.0%) | 6,164 (87.5%) | 6,736 (95.6%) |
| Judged (at least one valid vector) | 3,008 | 3,738 | 5,006 | 5,830 | 6,315 |
| PASS / FAIL / reference disagreement | 3,008 / 0 / not measured | 3,738 / 0 / 0 | 5,006 / 0 / 0 | 5,830 / 0 / 0 | 6,315 / 0 / 0 |
| Could not test | 846 | 116 | 273 | 334 | 421 |
| PASS with every instruction run | 1,938 | 3,282 | 4,155 | 4,787 | 5,042 |
| PASS on fewer than 3 vectors | 442 | 22 | 35 | 48 | 54 |
| Vectors | 12 per function | 55,494 | 79,884 | 99,660 | 117,517 |

By origin now: game 1,223 functions, 1,190 translated, 1,105 PASS; middleware 3,671, 3,505, 3,370; XDK library
2,149, 2,041, 1,840. No FAIL and no reference disagreement is open. 574 of the judged functions use x87.

Could not test (421): 233 read outside the regions after 12 repair rounds, 87 leave the body, 32 write outside,
32 pass the call limit, 12 the step limit, 12 read an undefined flag, 9 x87 cases (undefined condition bits, a
stack fault at a mocked call, an unmasked exception).

Time per function: translate 0.60 ms; choose vectors 103 ms (70 s wall on 10 processes for all); C build 2.9 ms,
C run 0.3 ms; xbref reference 0.6 ms; Ghidra answer key 10 ms (63 s wall, 6 processes on laptop2).

A PASS means: no difference on every vector both references run, bit for bit, in registers, flags (AF included),
calls, written memory and xmm lanes. The kit route gives the same verdict per set (section 6).

Faults the stronger judge found, all fixed: `sar` after `lea` folded by MSVC (now unsigned arithmetic only); the
Ghidra oracle's scratch array leaking between vectors; a jump table decoded as code (`C6 /3` is refused).

## 2. XBE loading

- `translator/xbx86/xbe.py` reads the header, sections, library table and kernel thunk table. Moved from the census.
- The entry point and thunk address are XOR-hidden. The key (retail or debug) is the one that puts the entry inside
  the image. ATV3 is debug-keyed. No certificate key is read.
- The loaded image is `image_size` bytes from the base (0x10000): header, then each section's raw bytes at its
  address, zero elsewhere. `tools/catalog_inputs.py` writes it as `image.bin`, with `image.json`.
- Section flag X does not mean code: it is set on `.data` and on library sections (census). Code is defined by
  function starts, not by flags.
- Library sections are writable and executable (census). The image is one flat guest memory; code bytes are data to
  the port and are never run.
- An XBE is parsed only. Nothing executes it.

## 3. Function discovery

Three sources, in order of trust. Each start records its source.

| Source | Gives | State |
|---|---|---|
| Linker map (and PDB) | every start, name, `lib:object` origin | built (`mapfile.py`); PDB sizes not read yet |
| Kit library fingerprints (`tools/libmatch.py`) | XDK library names without a map | built, in the symbols stage (`docs/XBOX_X86_QUEUE.md`); names only, starts still come from the map or the census |
| Census passes (`tools/census_starts.py`) | starts of unnamed code | built, the onboarding census when no map binds |

Map binding checks, built in: the map's timestamp equals the XBE's linked-image timestamp; the map's entry is the
XBE's entry; every function's address offset from the map's `Rva+Base` is one constant. Segments bind by position,
not name: XBE names are cut to 8 characters (ATV3 has four `BINKYUY2`).

How split errors are avoided (Dreamcast's were bodies guessed from where bytes end; see `docs/NEW_GAME.md`,
`docs/HANDOVER_CHECK.md`, `core/mid_entries.py`):

- A body is the instructions reached from the entry by direct jumps. It is never "bytes up to the next start".
- The next known start is only an upper limit. A walk that crosses it is a blocker (`runs out of its body`, 4 on
  ATV3), never a silent merge.
- A jump leaving the body is a tail call only if it lands on a known start. Otherwise it is a blocker (10 on ATV3).
- Jump tables are followed only when their bounds are proven: a `cmp reg, N; ja` guard (also through a byte index
  table). They become a C `switch` on the value read, whose default is a loud stop. Unproven ones block (56).
- A start found only by prologue scan is a candidate, not a function, until something calls or points at it.
- Without a map the census's starts are used; candidates (prologue only) are kept apart and never translated.

## 4. The C model of x86 state

One form for every function: `void xb_fn_ADDR(XbCpu *c)` (`runtime/xb_rt.h`).

| Item | Decision | Reason |
|---|---|---|
| Registers | `XbCpu` at function edges and calls; C locals inside | The host compiler keeps locals in registers. No calling convention has to be known to translate. |
| Arguments | Stay on the guest stack | LTCG libraries pass in arbitrary registers (ATV3 links `d3d8ltcg`, `xgraphicsltcg`). One form covers cdecl, stdcall, fastcall, thiscall and LTCG. |
| Stack | Guest memory, exact, including the return address word | Code takes addresses of stack slots. Exact bytes let the judge compare the stack too. |
| `ret N` | `esp += 4 + N` | The callee removes its own arguments, as on the console. |
| Flags | Eager, exact, one C local per flag (CF PF AF ZF SF OF) | See below. |
| Memory | `rd8/16/32`, `wr8/16/32`, little-endian, u32 addresses | Same shape as the other targets' runtimes. |
| Calls | `xb_call(c, target)`; the caller writes the return address first | Mockable by the judge; direct in a port. |
| Backward jumps | `XB_TICK()` | Bounds a judge run. Defined away in a port. |

Flags: eager and judged exactly.

- Every flag an instruction defines is computed at that instruction, into a local. The C compiler deletes the ones
  nothing reads. No lazy-flag state machine exists, so there is nothing to get subtly wrong and nothing to judge twice.
- Flags are live at function exit and at calls in raw C. Library and LTCG code may return a flag. The nativiser may
  later drop exit flags as a switchable transform.
- Undefined flags (AF after logic ops, OF after multi-bit shifts, SF ZF PF AF after multiplies) keep their old value in
  C. The judge does not compare them. A vector whose original reads one is invalid. The Pentium III's real values
  are not modelled until a game is shown to depend on one.
- A shift or rotate by CL with a zero count changes no flag. Both sides honour that.

x87 (built; ATV3: 677 functions hold x87 instructions, 574 are judged and pass).

- **Decision: one software model of the 80-bit format, exact at every precision, in both the reference and the
  runtime.** A value is its 80 bits. Every operation is done in integers and rounded once, to the precision field
  (24, 53 or 64 bits) and the rounding field of the control word in force. No host `double` or `long double` is
  used anywhere, so the translated C gives the processor's bits whatever the host compiler does.
  - xbref (`xbref/x87.py`, `fpu.py`): Python integers, a value is m * 2^e. Judge only.
  - Runtime (`runtime/xb_x87.c`, `xb_x87_num.c`, `xb_x87_conv.c`): 64-bit limbs, 128 bits plus a sticky bit.
    State in `XbCpu`: eight `XbF80` registers, top index, an empty bit per register, control word, status word.
  - Cost: every x87 instruction is a call. A host-double fast path for functions proven to run at 53 or 24 bits
    is left for the nativiser as a switchable transform; it is not needed for correctness.
- The stack is a real stack with a moving top and a tag per register; overflow and underflow are stack faults.
- Built: `fld`/`fst`/`fstp` (32, 64, 80 bit and register), `fild`/`fist`/`fistp` (16, 32, 64), add, sub, mul, div
  with the reversed, popping and integer forms, `fxch`, `fchs`, `fabs`, the `fcom` family with `fnstsw`/`sahf`,
  `fcomi` family, `ftst`, `fxam`, `fldcw`, `fnstcw`, `fnclex`, `fninit`, `ffree`, the seven constants, `fsqrt`,
  `frndint`, `fprem`. `wait` is a no-op (every exception is masked).
- Constants are the true value rounded by the rounding field, as the processor does; they are computed by integer
  series and asserted against their known nearest values.
- What stops loudly instead of being approximated (an invalid vector in the judge, `xb_x87_stop` in a port): a
  stack fault, a control word that unmasks an exception or holds the reserved precision, an unsupported 80-bit
  encoding, two NaNs differing only in sign, a denormal operand together with a NaN or an invalid operation,
  `fprem` by infinity or across an exponent difference of 64 or more.
- Condition bits the manual leaves undefined keep their value in both; a vector that reads them is invalid.
- Mocked calls: a callee's effect on the x87 stack is read from its own walk (`func.fdelta`); a float return is
  scripted. An unknown callee is guessed (+1 on underflow) by all executors alike.
- **Not translated: "needs transcendental model"** (`fsin`, `fcos`, `fptan`, `fpatan`, `fyl2x`, `f2xm1`,
  `fscale` and the rest). They are not IEEE-exact on the Pentium III; each needs a model judged by recorded
  results. Functions blocked: ATV3 fsin 56, fcos 48, fyl2x 10; Predator fsin 212, fcos 208, fpatan 150, fyl2x 17.
- **Measured (`tools/x87_probe.py`): Ghidra's x87 model ignores the control word** (precision and rounding), and
  rounds `fistp` of 2.5 to 3. So x87 functions are judged by xbref alone (574 on ATV3) and Ghidra is not asked.
- **Precision in use, measured on ATV3 (`tools/x87_precision.py`, static):** of 677 x87 functions 26 write the
  control word; none loads a constant 64-bit-precision word. The rest run at what the thread started with, set
  outside the XBE. Every x87 function is judged at 24, 53 and 64 bits and all four rounding modes, so the answer
  matters only for the later fast path.

MMX and SSE1:

- SSE1 is built (`lift_sse.py`, `runtime/xb_sse.h`): moves, logic, shuffles, unpacks, add/sub/mul/div/min/max/sqrt
  scalar and packed, `comiss`/`ucomiss`, `cmpss`/`cmpps`, `cvtsi2ss`, `cvtss2si`, `cvttss2si`, `movmskps`.
- Eight registers in `XbCpu` as four u32 lanes. Arithmetic is host `float` under `/fp:strict`; the processor's own
  rules are written out: a NaN operand comes back quieted, first operand first; an invalid operation gives
  0xFFC00000; min and max return the second operand on a NaN or two zeros; a conversion out of range gives 0x80000000.
- MXCSR is state and is compared. It is assumed to stay at its reset value 0x1F80 (round to nearest, all masked):
  `ldmxcsr`, `stmxcsr`, `rcpps`, `rsqrtps` and the MMX conversions are blockers, so no translated function can
  break the assumption. A game that sets flush-to-zero needs MXCSR-aware arithmetic first.
- MMX registers are their own eight u64 values, not aliased onto the x87 stack, until code is found that relies on
  the aliasing. `emms` sites mark where that matters. Not built (about 40 functions).
- No SSE2 exists on this console (census: 0).

Segments: `fs:` reaches the kernel's per-thread block. Built: `fs` base is a field of `XbCpu`; `fs:[x]` is an
ordinary guest read at base + x. The port's kernel layer owns what lives there. `gs:` is a blocker.

Indirect control flow (built):

- `call [reg+disp]`, `call reg`, `call [absolute slot]`: `xb_calli(c, value, site)`. The port dispatches through
  the function table; an unknown target is a loud runtime stop, never a guess.
- `call [kernel import]`: the slot is in the thunk table, so the ordinal is known at translation time. It becomes
  `xb_k_Name(c)`, a named host call; all 337 code exports have a loud stub (`runtime/xb_kernel_stubs.c`). Names,
  ordinals and stack purges are generated by `tools/gen_kernel.py` from the XDK's own `xboxkrnl.lib` (import
  records give ordinal and decorated name; `@N` is the purge). No other project's table was used.
- Callee stack purge: a direct callee's `ret N` is read from its own walk. For an indirect site the judge guesses
  it from the caller (0 when the caller cleans up after the call, else the bytes pushed) and all three executors
  use the same guess; a port does not need it, the callee runs.
- Self-relative data: XBEs carry no relocations and load at a fixed base. Absolute addresses in code are final.

## 5. Library code, kernel imports and the replacement boundary

The approved kit design decides this; the translator's part is small.

| Code | How the translator sees it |
|---|---|
| Game and middleware | Translated. |
| CRT, D3DX8, XGRAPHICS, most XAPILIB | Translated like game code. Known by map origin or fingerprint. |
| D3D8, DSOUND, XInput entry points | Not translated. A call to one is an `xb_call` whose target the port binds to hand-written code on Direct3D 11. |
| Kernel imports | Host calls by ordinal. Unimplemented ones are loud stubs. |

- The boundary is a list of addresses per game, produced by discovery (map origin, or fingerprints). The translator
  only needs to know "do not translate; here is the stack purge".
- Inline D3D code in game functions (LEAK.md: state-array writes and dirty flags in four of five games) is ordinary
  translated code writing ordinary guest memory. The port reads those arrays at draw time. No translator feature.
- LTCG library builds (Deathrow, ATV3) have per-function register conventions. The one-form ABI absorbs them.

## 6. Wiring to the kit

| Kit interface | State |
|---|---|
| `target.json`, `translate.py` contract (exit 0 / 3) | written |
| Workspace as a kit project | `catalog_inputs.py` writes `project.json`; `core/paths` and `core/ccdriver` load it |
| Judge compiler | the kit's (`core/ccdriver`, `/O1 /fp:strict /W4 /WX`) |
| Heavy jobs | every answer-key run goes through `tools/jobreg.py` on laptop2 |
| Catalogue (`tools/kit_catalog.py`) | `catalog.json`, `code_ranges.txt`, `function_bodies.txt` in the kit's keys, without Ghidra |
| Function starts without a map (`tools/census_starts.py`) | calls, pointers, vtables, immediates, tail jumps; candidates kept apart |
| Disc reading (`tools/disc_xbe.py`) | the main executable and its library table out of an XISO |
| `decomp.py prepare`, `tools/prepare_list.py` (`hooks.py` prepare, prepare_batch; `xb_prepare.py`, `tools/kit_harness.py`) | packet and harness without Ghidra: dev and hidden vectors, xbref's record, the Ghidra key where a machine has one; the kit's oracle stamp covers xbref, the walk and the slice tools (`hooks.oracle_files`) |
| `decomp.py check` (`hooks.py` run_check, `xb_check.py`, `tools/xb_build.py`) | per set: valid vectors, failing count and ids; REFDIS and too few vectors never PASS; MSVC or clang (`DP_JUDGE_CC`), runtime objects cached |
| Queued run (`tools/wave.py run --game WS --stop-after translate`, `translate_backlog.py`) | ledger rows through `core/job.finish`; `tools/batch_summary.py` reads them |
| Planted faults (`tools/mutation_check.py`; `--planted` from `tools/xb_plants.py`) | the kit's generic mutants and the target's plants, on the kit's harnesses |
| `core/strict_judge.facts_lines` | accepts `exit_state` for xbox_x86 as well as xbox360_ppc |

The kit path (2026-12-05): three hooks in `core/target_hooks` (prepare, prepare_batch, oracle_files); `core/ghidra.prepare`
asks the first, `tools/prepare_list.py` calls the second once with its list, `core/oracle_fresh.Stamper` hashes the
third into the stamp. A target without them runs as before. The dev set is the vectors xbref chooses from the kit's
seed; the hidden set is the same choice from seed xor 0x48494445, so a PASS holds on vectors nobody chose with the C
in view. A walk the translator refuses is NOTRANSLATE with its blocker; a reference disagreement is a FAIL whose
run_error names the judge fault; no valid vector is NOVECTORS, then NEEDS_INPUTS after one wider try. Never PASS.
Proof, 60 ATV3 functions through `tools/wave.py run --game WS --stop-after translate --only @LIST`: 53 PASS, 1
NOTRANSLATE, 3 NEEDS_INPUTS of the 57 in scope; MSVC and clang equal; equal to the removed batch judge
(`kit_judge.py`) except one function that had passed it on a single vector. Prepare 0.09 to 0.12 s a function,
translate and judge 0.05 s (300-function sample, this laptop).

The Ghidra answer key: target.json `xb_ghidra_key` "auto" and a machine with `ghidra_home` run `tools/answer_key.py`
once per prepare batch over the non-x87 functions; the harness then holds `expected_ghidra.txt`. Without Ghidra the
references are xbref alone, and oracle_summary.json says so. Shown on laptop2 through the queue (`docs/XBOX_X86_QUEUE.md`).

Plants through `tools/mutation_check.py --planted` (list from `tools/xb_plants.py`), 300-function ATV3 sample, caught
of holding: comiss-nan 14/18, jl-as-jle 17/24, lea-scale 31/48, movss-upper 48/50, movsx 2/3, sar-as-shr 1/2, x87
fst-as-fstp 7/8, x87 sub-order 8/8. `add-cf` (carry as `r <= a`) 2/104 measures the code, not the judge: it changes
only an add of 0; of its 102 uncaught holders 75 cannot fire (72 a non-zero constant, 3 a divisor or loop count) and
27 overwrite CF before any read or exit or carry it only to a mocked call; none has a visible carry that a zero
operand missed (each uncaught holder replayed in xbref). `add-cf-wrap` (carry dropped when the sum wraps to zero)
can fire at any add: 6/104; the rest are adds on a just-dereferenced pointer. Generic mutants: 105 of 142 killed.

No-change proof for the shared edits (laptop2, PenPen, 50 functions, 4,814 vectors, branch 52d64df4 against join4
11f71c15): 50 of 50 verdicts, every harness file (meta.json with its stamp) and the C identical. The onboarding
dry-run of dreamcast, xbox360, saturn and gamecube is byte-identical. **Not run: the same 50-function proof on an
Xbox 360 workspace** (laptop2 holds none; MAGNUS, which does, was kept free for timing runs).

Not built: the coverage gate (oracle_summary.json counts instructions, not blocks); PDB reading.

## 7. The judge

Three executors run one job file (`job.txt`): the translated C (`runtime/xb_runner.c`), Ghidra's p-code emulator
(`ghidra_scripts/XbOracle.java`, on laptop2) and xbref, our own reference interpreter (`targets/xbox_x86/xbref`,
Python, judge only, nothing of it ships). The rules are in `tools/slice_compare.py`.

| Rule | Slice judge |
|---|---|
| Vectors | Chosen per function by running the original in xbref: 12 seeded starts, then repair and edge vectors, up to 48. |
| Pointer repair | A vector that faults outside the regions is changed, not dropped: the faulting base or index is traced to the input it came from (a register, stack word, scripted call result or a memory word) and that input becomes a scratch pointer or a small index. A memory word is set by a poke line, which is how a global holding a pointer gets set. Up to 12 rounds. The Dreamcast judge's idea (TcRepair), written fresh. |
| Edge vectors | Each instruction names the edges of its operands (equal, one below, one above, zero, carry out, overflow, negative, shift count 0/1/31, every value of a small `cmp` bound, zero-length `rep`, float NaN/infinity/zero/equal). A vector is kept only when it reaches an edge no kept vector has. |
| Memory | Image, 64 KB scratch, 16 KB painted stack. Any other access makes the vector invalid. |
| Compared, bit for bit | Eight registers; every defined flag and DF; every call in order (target, registers, return address, eight stack words); final bytes of every address written; xmm lanes and MXCSR. |
| Calls | Mocked in all three: scripted eax, edx, ecx; flags cleared and undefined; return address and arguments removed. |
| References disagree | REFDIS: a judge fault, reported with what differs, never PASS. Open now: 0. |
| No valid vector | "Could not test". Never PASS. |

Where Ghidra does not model the processor, measured, xbref alone is the answer key and the vectors are counted:

| Case | Vectors (of 99,660) | Measurement |
|---|---|---|
| AF | 1,144 that read it; AF compared on all | Ghidra does not maintain AF. xbref computes it and the C matches on every vector. |
| NaN results | 1,750 | Ghidra returns one fixed NaN (0x7FC00000); the processor keeps the operand's payload and sign. |
| Denormals | 1,421 (most with a NaN too) | Ghidra returns zero where the processor returns a denormal. |
| Conversion out of range | 98 | `cvtss2si`/`cvttss2si` differ from the processor's 0x80000000. |
| `minps` | 32 | No p-code: Ghidra stops. |
| OF after a CL shift by one | 8 | The job's static flag table calls it undefined; xbref knows the count. |

For the float rows the C runs on a real x86 processor in host floats, so its agreement with xbref on every one of
those vectors is independent evidence that xbref has the processor's rule. 4 vectors are valid in xbref only (Ghidra:
3 read faults, 1 leaves the body); not explained yet, and not counted.

x87 is judged by xbref alone, so xbref itself is checked by a second oracle written another way
(`xbref/x87_check.py`: Python `Fraction`s, rounding by comparison of rationals, `struct` and `decimal` for the
formats). `slice_judge.py selfcheck 3000`: add, sub and mul 35,952 cases each, div 35,856, sqrt 17,136, each
store width 11,280, `fist`/`frndint` 12,000 per width, loads, `fild`, compares and `fprem` about 3,000 each, 20
constants, across the three precisions and four rounding modes: 0 disagreements. A short run of it starts every
`slice_judge.py ref`. Writing it found two faults in the check itself and none in xbref.

Planted wrong translations: section 6 has the kit route's numbers. On the whole of ATV3 (third session, vector
pools of up to 240): of the functions where any pool vector can show the fault, caught 82 of 83 (`add` carry), 28
of 30 (`sar` as `shr`), 357 of 387 (`jl` as `jle`), 600 of 643 (`lea` scale), 56 of 56 (`movsx`), 146 of 154
(`comiss` NaN), 648 of 655 (`movss` upper lanes), 84 of 85 (x87 `fsub` order). The low caught-of-holding shares of
`add` carry and `sar` are faults that cannot fire on most holders (a non-zero constant; a never-negative operand).

Licence position: Ghidra (Apache 2.0) is a development tool already used by the kit; nothing of it ships. xbref
is our own. `tools/check_decoder.py` may use the capstone Python package when a machine has it: developer-only,
never imported by anything that ships, not in `requirements.txt` (decided 2026-12-05).

## 8. Staged plan

Gates are shares of ATV3's 7,043 functions unless said otherwise. "Judged" means at least one valid vector.

| Stage | Work | Gate |
|---|---|---|
| 1 (done) | XBE and map, decoder, integer subset, slice judge | translated 54.7%, judged 42.7%, FAIL 0 |
| 2 (done, except the kit ledger) | Own reference, pointer repair, edge vectors; indirect calls, kernel imports, string ops, `div`, `lahf`/`sahf`, jump tables, `fs:` | translated 75.0%; judged 94.8% of translated; plants in section 7 |
| 3 (SSE1 done) | SSE1 scalar and packed; x87 with the precision decision | translated 87.5% with SSE1; x87 control-word question answered: Ghidra ignores it |
| 3b (done) | x87 in xbref, the lifter and the runtime; second oracle | translated 95.6%; the rest of the 97% gate is the transcendental model |
| 4 | MMX, rare integer ops, MXCSR writes | translated 99.5% |
| 5 | Discovery without a map (fingerprints, census), on the five retail games | starts agree with ATV3's map at the fingerprint rates measured; no split blocker hidden |
| 6 (wiring done) | Kit judge wiring (section 6), then the port kit boundary: function table, kernel host calls, D3D8/DSOUND/XInput binding | kit ledger verdicts; a title boots to its first D3D call |

Deferred on purpose: PDB type and size reading; nativiser transforms (flags dead at exit, direct calls);
self-modifying code (stores into code sections exist in the census: 227 to 2,069 per game, not yet classified);
exceptions and `longjmp`; anything that needs a running title.

## 9. Questions answered, and still open

1. Does Ghidra's p-code honour the x87 precision-control field? **No** (section 4). xbref is the x87 answer key.
2. AF: **compared**, against xbref, on every vector.
3. capstone: **stays an optional developer-only cross-check**, not a requirement.
4. x87 precision: **answered for correctness** (exact at all three; section 4). Open only for the fast path:
   the word each thread starts with. Open: whether any game writes MXCSR.
5. Open: the 3 vectors valid in xbref but not in Ghidra.
6. The host compiler fault (section 11): **`/O1` stays; the emitter avoids the pattern; the judge is the check
   against a repeat**, and it builds with clang as well (`DP_JUDGE_CC=clang`).

## 10. Next work order (ATV3: 307 not translated, 421 not testable; counts are functions, ATV3 / all four games)

| # | Work | ATV3 | Four games |
|---|---|---|---|
| 1 | Transcendental model (`fsin`, `fcos`, `fpatan`, `fyl2x`, `fptan`), judged by recorded results | 83 | 568 |
| 2 | MMX (`movq`, `movd`, unpacks, arithmetic, shifts, `emms`) | 40 | 266 |
| 3 | Functions with no return reached (noreturn tails, endless loops) | 31 | 530 |
| 4 | Jump tables whose bounds are not proven by `cmp; ja` | 56 | 350 |
| 5 | Judge: read and write faults left after repair (two-level pointer chains, table indexes) | 265 | 1,387 |
| 6 | Judge: "leaves the body" vectors | 87 | 1,157 |
| 7 | `int3` paths as a loud stop | 47 | 181 |
| 8 | Kit: lost rows in `wave_game_translate.tsv` (section 11); the 360 no-change proof; whole-game Ghidra key | | |
| 9 | Judge: call and step limits; x87 undefined condition bits; callee x87 stack effect | 63 | 454 |
| 10 | Jumps out of the body and bodies that run on (starts found without a map); then `rdtsc`, MXCSR writes | 16 | 213 |

## 11. Four games, whole, on the kit route (2026-12-05, fifth session, no game-specific code)

Main laptop, xbref alone, through the onboarding translate stage; kit scope is the whole catalogue.

| Game | Starts from | Functions | C produced | PASS | FAIL | No C | Could not test | Third slice: PASS / FAIL / could not test |
|---|---|---|---|---|---|---|---|---|
| ATV3 Lawless (5849) | map | 7,043 | 6,736 | 6,341 | 0 | 307 | 395 | 6,315 / 0 / 421 |
| MechAssault (4831) | census | 19,535 | 19,117 | 18,416 | 0 | 418 | 701 | 18,376 / 1 / 740 |
| Predator: Concrete Jungle (5849) | map | 17,097 | 16,306 | 15,843 | 0 | 791 | 463 | 15,808 / 0 / 498 |
| The Red Star prototype | map | 35,889 | 35,090 | 33,760 | 0 | 799 | 1,330 | 33,707 / 0 and 1 REFDIS / 1,382 |

- C produced is the same as in the third slice in every game. Every moved verdict is could-not-test turned PASS
  (+26, +40, +35, +53): functions that get a valid vector only from the kit's wider re-prepare; plus the two below.
- How it was run: one whole pass (6.6, 16, 13 and 85 minutes, in chunks under 15 minutes), which found two wiring
  faults, then a second pass over the 5,835 functions they touched. The other functions' rows are from the first
  pass; a control of 300 of them re-prepared after the fixes kept all 300 verdicts. The faults: the catalogue
  marked kernel-import callers as system code, so the kit's tiers left 504 to 1,019 functions a game out of scope
  (`kit_catalog.py`: `sys_ops` 0, the count under `kernel_calls`); and a wider re-prepare redrew instead of adding,
  losing valid vectors in 12 to 41 functions a game (`xb_prepare.py`: the first draw is kept, asserted on all 2,990
  widened functions).
- Still could not test: no valid vector in either set 350 / 544 / 408 / 1,158 (ATV3, MechAssault, Predator, Red
  Star: reads outside the regions, leaving the body, the call limit); valid in one set only 45 / 155 / 55 / 170.
- Ghidra key, laptop2, a spread sample per game (run before the two wiring fixes): ATV3 340 functions, 295 PASS on
  both references, 28 x87 PASS on xbref alone, 17 no valid vector; MechAssault 334: 302, 21, 11; Predator 337: 289,
  36, 12; Red Star 334: 276, 34, 17 and 7 no C. 0 FAIL, 0 disagreements, no key failure.
- **MechAssault 0x0015d9a0 (the third slice's FAIL): PASS on xbref and Ghidra, 41 dev and 41 hidden vectors.** The
  cause was MSVC 19.38.33145 x64 at `/O1`, not our C: u32 arithmetic only, PASS at `/Od`, `/O2` and clang 19
  `-O0/-O1/-O2`, no UBSan trap. MSVC turns a one-bit `and` into `btr` and jumps into a tail shared with another
  `and` whose `sete` reads ZF, which `btr` does not set. The emitter now writes ZF of a logic op with a one-bit
  immediate as `((r-1)&~r)>>31`. Reproducer (`cl /O1` gives zf=1 for `f(1,0)` with the global 0x200001; right is 0):
  ```c
  __declspec(noinline) unsigned f(unsigned sel, unsigned set) { /* rd, wr: noinline load and store of a global */
      unsigned zf = 0, r;
      if (sel == 0) { unsigned v = rd(); if (set) { r = v | 2u; zf = (r == 0); } else { r = v & 0xfffffffdu; zf = (r == 0); } wr(r); goto out; }
      if (sel == 1) { unsigned v = rd(); if (set) { r = v | 0x200000u; zf = (r == 0); } else { r = v & 0xffdfffffu; zf = (r == 0); } wr(r); goto out; }
      r = 0;
  out: zfo = zf; return r; }
  ```
- **The Red Star 0x003a3793 (the third slice's disagreement): PASS on xbref and Ghidra, 29 dev and 28 hidden.**
  xbref and the C were wrong: a shift or rotate whose masked count is 0 changes no flag, but its memory operand is
  still written back (access-checked as a write whatever the count; Ghidra's p-code stores). Both now write back.
- Known and not fixed (kit, all consoles): worker log lines can interleave with a row in `translate_backlog.py`, so
  about 10 rows in 5,835 miss `wave_game_translate.tsv`; the ledger and `translator_verdicts.json` hold them.
- The judge does not compare flags at a call (the call record has none; the mocked callee clears them).

## 12. Onboarding, library names, the queue and Linux

In `docs/XBOX_X86_QUEUE.md`: the onboarding stages, XDK library names against three maps, the queue stand-in proofs
and the Linux cross-compile. The first-server steps are in `docs/XBOX_LINUX_CHECKLIST.md`.
