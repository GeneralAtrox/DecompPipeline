# Target: dreamcast_sh4

Dreamcast main binaries (1ST_READ.BIN-style, loaded at 0x8c010000) on the SH-4. Ghidra language
`SuperH4:LE:32:tcfix`: install it once with `python ghidra_lang/install_lang.py <ghidra_home>`.

Getting the binary off a disc image (Redump `.cue` or `.gdi`; read-only on the image):

```
python tools/gdrom.py info    <image>             # IP.BIN: title, product, boot file, peripherals
python tools/gdrom.py list    <image> out.tsv     # every file: size, LBA, path
python tools/gdrom.py extract <image> <new_dir>   # the boot file named in IP.BIN (or NAME ...)
```

It reproduces Toy Commander's `1GUTH.BIN` byte for byte from both its `.gdi` and its `.cue`. That includes the
225-sector pregap Redump keeps in every high-density track after the first.

## Ghidra fixes

Stock Ghidra 12.1.2 emulates some SH-4 instructions wrongly. Every one of these would have produced a wrong expected result.
The patched language adds files beside the stock ones and leaves those untouched:

1. `fschg` did not flip FPSCR.SZ, so paired moves were emulated as single moves.
2. `frchg` did not swap the FR and XF banks, so matrix loads never reached XMTRX.
3. `fpchg` did not flip FPSCR.PR.
4. `bsr` never set PR, so every `bsr` callee returned to the caller's caller.
5. `fipr`/`ftrv` read FV vectors in pair-swapped order (fr1, fr0, fr3, fr2) in little-endian mode.

`pref` (a cache hint) and `movca.l` (emulated as a plain store) no longer exclude a function.

## Census: where functions start and end

The catalog fixups (`core/catalog_fixups.py`) run on the master project before TcCatalog. With `"catalog_entry_fixups": true` in `target.json` three more scripts run:

- **TcEntries** (after TcOrphans, repeated until nothing changes; writes `state/entry_fixes.tsv`):
  - *calls*: the target of a `jsr`/`bsr`/`bsrf` that is an instruction inside another function becomes a function of its own. TcSeed could not make one where an instruction already stood, so a callee reached through a `mova` table or a mirror address was missing from the catalogue and its caller's packet inlined it.
  - *consts*: a `jsr @rN` or `jmp @rN` whose register holds a constant (literal pool, `mova`, a copy, the function's own pool through a base register) gets its reference, mirrors folded to 0x8c; the target is decoded and becomes a function when it is in none. TcSeed does this too, but before TcDead, TcRuns and TcOrphans make their functions.
  - *fall-ins*: an entry no call opcode reaches, that the function above falls into and that pops registers it never pushed, or that sits in a delay slot, joins the function above.
  - *free*: code in no function that a function branches or falls into joins that function, or becomes a function when it starts with a prologue.
- **TcSled** (after TcSwitch; `state/branch_sleds.tsv`): `shll2 rN; braf rN` followed by 4-byte `bra` slots is a switch with no bounds check; its slots get references and join the body.
  The translator reads the record (`sh4translate/jumptab.py`): a sled nothing in the code bounds is a switch over its
  slots, and an index outside them stops the run (`tc_halt`), never a call of the slot's address. Its width analysis
  no longer keeps a register a callee is recorded to change (meta `r_live`, `r_out`) across the call: a `mov #0,r9`
  before the clip-code helper had made the six sleds of Dynamite Cop a table of their first slot alone.
- **TcPools** also removes an entry in the upper half of a pool word other functions load (Dynamite Cop 8c0a351e: the
  word's bytes decode as `bra` with the real function's first instruction, `frchg` at 8c0a3520, in its delay slot).
  The real function starts after the word, and the function Ghidra began behind the swallowed instruction (8c0a3522),
  which nothing refers to, is part of it again.
- **TcBodyCheck** (last, read-only; `state/outside_transfers.tsv`): the built-in check. Every transfer out of a function's body is listed by kind; the first line carries the totals. Fault kinds (`entry_noncode`, `entry_slot`, `noncode`, `mid_instruction`, `free`, `call_noncode`, `call_no_entry`) are census errors and should be 0; `tail`, `run_on`, `slot` and `open` (a register jump nothing resolved) are information. Onboarding's census verdict reports the fault count as "out-of-body faults".

**The census is a fixed point (TcCensus, `"catalog_settle": true`).** The fixups are separate scripts in a fixed order and each acts on what the others make: TcDead and TcRuns start from the ends of the functions that exist when they run, and TcOrphans and TcEntries, after them, make more. One pass stopped part way, so a second `decomp.py catalog` added functions with no rule changed (PenPen 616 after setup, then 46; Dynamite Cop 25, then 3). TcCensus runs the whole list, in its order, round after round until a round ends in the state it began in (entries, bodies, decoded code, reference counts), and writes `state/census_rounds.tsv`: first line `# census settled in N rounds`, then what each script changed in each round. Ghidra's analysis of each script's changes runs inside the round, and TcSeed is first in each round for a project with `seed_functions` (after the fixups it found 23 more functions in Dynamite Cop), so `setup`, `catalog` and `seed` all end in the same state. A run on a settled project changes nothing. `ROUNDS` (8, `core/catalog_fixups.py`) bounds it; reaching the bound, or a fixup script that throws, is an error: `setup`, `catalog` and `seed` stop with "the census did not settle" (`require_settled`), and onboarding's census stage fails and names the scripts. The verdict reports "census settled: in N rounds". The change logs (`dead_functions.tsv`, `entry_fixes.tsv`, ...) hold every round's lines, a `# census round N` line between them.

TcPrune also removes a function whose code needs something that is not code (a missing delay slot, a static branch into data, a fall into data before any call), whatever refers to it, and repeats until nothing changes. The straight line is followed through a `bra`; a function nothing outside it branches to, holding a delayed branch whose slot decodes as no instruction, goes whole; and a table word that code reads as data, made a function by a `jsr @rN` reference Ghidra guessed, goes with that reference. These were PenPen's last four out-of-body faults: the float-table words 8c088e0c, 8c0879d8, 8c086f38, 8c087d6a and 8c087d6e, each kept by a branch from the one before, and 8c23d4a0, the first word of a constructor table. TcOrphans keeps no table entry that cannot run (`TcPrune.decodes`): it made ten in PenPen for TcPrune to remove, in every run.

`decomp.py catalog` on an existing project and `setup --force` both settle, and a second run of either changes nothing. They gave the same list on PenPen and lists two entries apart on Dynamite Cop: 8c087dba and 8c08b032, the heads of loops closed by a far `jmp @rN` inside 8c085b9e and 8c089544, which a census from setup makes entries (the jump is resolved before the body reaches the target) and the older project keeps inside their functions. Neither is a fault of the body check. A project of one kit version always gives one list; `setup --force` is the route when an old project must equal a new onboarding.

**Bringing an existing workspace to a new census** needs the census stage only: keep a baseline (`state/ghidra_scripts/<target>/*.java`, `catalog.json`, `code_ranges.txt`, `function_bodies.txt`), run `decomp.py --project W catalog`, then `tools/census_diff.py --project W --old BASELINE --out LIST` and `tools/selective_restamp.py --project W --old-scripts BASELINE --change none --list LIST --every-harness` (phases `sample`, `refresh`, `must`). Remove `state/stamp_refresh.json` and `state/stamp_refresh/` left by an earlier, finished refresh first: the sample phase resumes the sample that record names. Harnesses, packets, matched C and the ledger stay. Only new functions, functions whose body changed, their callers and the owners of newly resolved jumps are prepared and judged again; every other harness is proven unchanged on a sample and has its stamp refreshed, so its verdict is reused.

## RAM mirror (0x0c...)

With the MMU off, main RAM is the same bytes at 0x8c... (P1) and 0x0c... (P0) (and 0xac..., 0xcc..., and through the
ignored top address bits). Some games (Spawn) are linked against the 0x0c... form while their binary loads at
0x8c010000. Everything folds a 0x0c... address to its 0x8c... form (`TcBase.fold`, `tcrt_fold`). Only P0 folds: no code
uses the other segments, and folding them made random input pointers (0x2c..., 0x4c...) valid far more often:
- `TcSeed` (`seed_functions`, written for every new Dreamcast game; an older workspace keeps its setting) moves references auto-analysis recorded against unmapped 0x0c... addresses to
  0x8c..., and adds call references for constant calls through such an address. `decomp.py seed` runs only for a
  project with it on (else it says there is nothing to seed and changes nothing), without a new whole auto-analysis,
  and with the census loop (TcSeed first in each round), so a settled census with nothing new is left as it is;
- `TcCatalog`, `TcGraph`, `TcPrepare` fold pool values (globals, callees, the packet's annotations);
- `TcOracle` wraps the emulator's RAM bank so every access folds, folds the PC after a jump, and folds the write set;
- `tc_rt.c` folds every access, call target and poke; `runtime_rd` maps one RAM section at both 0x8c000000 and
  0x0c000000 (page guards set on both views) and logs call targets in their 0x8c... form;
- `target.json` `address_mirrors` (`{"0c": "8c"}`) tells the tooling the same: `tools/retire.py` and `tools/doctor.py`
  treat a readable names key in the 0x0c... form as that function's name (reported: key it by the 0x8c... form), not
  as an orphan.
For a game without mirror addresses (Toy Commander) only one thing changes: a random input pointer that happens to
fall in 0x0c... now reads RAM, as on hardware, instead of faulting and being redrawn. In a 40-function regression
sample, 3 harnesses changed that way; every matched function still passed.

## Prototypes (TcBase.prototypeOf)

The game is single-precision, but Ghidra's SH-4 model often types two single floats as one 8-byte pair: a
parameter in `drN`, a result in `dr0` (or `fr1`). Such a prototype is rebuilt from the code instead of skipped:
the result is the f32 in fr0; integer and stack parameters stay; every float register that some path reads
before writing becomes an f32 parameter named after its register (`param_fr4`; integer ones become `param_r4`).
Ghidra's own float parameters are dropped: the SZ=1 path of a plain `fmov.s fr4,@r3` is enough for it to type
fr4 as `dr4`, and splitting that gave a phantom fr5. Still skipped: such a function that reads fr0..fr3 or
fr12..fr15 at entry (the C runner passes only fr4..fr11, so its tests would be degenerate) or that switches FPU
modes (`fschg`, `frchg`, `fpchg`).

Every other prototype also keeps only the float parameters the code reads or passes on: Ghidra's stored signatures
can name registers a function never touches (8c021474 had an integer `param_1` in fr5), and callers were then
compared on a register they never set. Functions that switch FPU modes keep Ghidra's floats (unsafe masks there).

**Entry reads.** The function under test must not read r0..r3, fr0..fr3 or fr12..fr15 before writing them: the C
runner cannot pass them, so the original would run on whatever the emulator left there and the match would be
degenerate. That reason wins over Ghidra's own (the SHC divide helpers take r0..r2; the vector helpers work on fv12).
Prologue saves (`fmov.s fr12,@-r15`, also in a delay slot) are not reads.

**Pass-through arguments.** A function may hand its caller's r4..r7 or fr4..fr11 to a callee without touching
them (`mov #1,r6; jsr` forwarding its entry r4 and r5). The judge compares those registers at the call, but Ghidra
only sees them as inputs if it knows the callee takes them, so the C code had no way to read them. Every prototype
now also gets, as `param_rN`/`param_frN`, each argument register that reaches a call (or tail jump) unwritten
and that the callee's prototype takes. Callee prototypes are looked through `PASS_DEPTH` (3) levels deep, and
TcPrepare compares each callee with the same prototype the caller's analysis used.

**Saved and restored arguments (TcKept).** `fmov.s fr4,@-r15 ... fmov.s @r15+,fr4; jsr` hands the entry fr4 to the
callee: the push is no read and the pop looked like a write, so fr4 was no parameter and the callee was compared on
a register the C could not set (8c0a6430). The flow now carries, beside "defined", "still holds its entry value" for
r4..r7 and fr4..fr11: a save keeps it, a restore of a saved one gives it back, any other write ends it.
The callee there, 8c0ade22, switches FPU modes, and a mode-switching function kept Ghidra's float parameters only
(none): **TcPreMode** adds the fr4..fr11 it reads before its first switch or call, where the masks are still safe.
Its own harness does not change (the whole FPU is its state); its callers now compare and pass those registers.

The dataflow lives in `TcFlow.java`, a must-define pass over basic blocks with the r0..r7 and fr0..fr15 bits.
Ghidra merges a delay slot's operands into its branch; the branch itself only counts its target register.
It ignores the 8-byte operands of the PR=1/SZ=1 path that the patched SLEIGH lists beside the real ones, treats a
call (after its delay slot) as clobbering r0..r7 and fr0..fr11, and takes `fipr`/`ftrv`/`fsca` operands from the
instruction text.

## Console behaviour: the user's decisions (2026-11-23)

The user chose, for every point where exact maths and the Dreamcast differ, to match the console: native code must
match the game's behaviour (docs/RUNTIME_TARGET.md). Where the console's result comes from is named per point. Three
kinds of source exist: the SH-4 software manual (Renesas), Flycast's source (upstream `flyinghead/flycast` master,
read 2026-11-23: `core/hw/sh4/interpr/sh4_fpu.cpp`, `sh4_opcodes.cpp`, `sh4_core.h`, `dyna/shil_canonical.h`; read
only, none of its code is here) and a measurement on a real Dreamcast. The project has no Dreamcast hardware and
no hardware measurement of any point below.

| Point | The console, and the source | DP today | State |
|---|---|---|---|
| `fsrra` (about 179 functions) | The manual defines it as an approximation of 1/sqrt within an error bound; it does not give the bits. Flycast computes `1.f / sqrtf(x)` (interpreter and dynarec, no NaN fix-up). **No source settles the bits**: only a hardware measurement can. | 1/sqrtf rounded once (TcRound, `sh4_fsrra`, xemu), as Flycast | Kept. Flycast's result is the best known model; to be replaced if a measurement is made. |
| `fipr`/`ftrv` (about 587) | The manual: one inner product per result, no rounded intermediate values; it does not give the bits. Flycast (`innerProduct`): each product and the sum in double, element order 0..3, one conversion to single, then the NaN fix-up. **No hardware measurement**; Flycast is the only bit-level model. | Identical to Flycast (TcRound.fipr, `sh4_fipr`/`sh4_ftrv` in tc_fpu.c, xemu) | Already matches the best source; no change. |
| NaN made by an operation | The manual: the SH-4's qNaN has the top fraction bit 0 (the reverse of x86), and an invalid operation gives 0x7fbfffff. Flycast's `fixNaN`/`fixNaN64` (STRICT_MODE) give 0x7fbfffff and 0x7ff7ffffffffffff ("The SH4 sets the signaling bit to 0 for qNaN"). **Settled** by both. | The reference (Ghidra) makes 0x7fc00000; `f_bits` and `nan_stores` copy it; aligned float words compare any NaN as equal | To change: the oracle (TcFpu), the translator's `f_bits` and the functions using it re-prepared and judged together. |
| `fcnvsd` and FPSCR.PR=1 | Flycast: `fcnvsd` is the exact widening `(double)f`, `fcnvds` a rounding `(float)d`; its interpreter leaves `fsrra`, `fipr`, `ftrv` with PR=1 unimplemented (the manual: undefined). NaN of a double result: 0x7ff7ffffffffffff as above. | TcRound: the same conversions; the translator refuses PR=1 code (DP's raw C is f32 only) | No harnessed function takes the PR=1 path (0 refused today). The double NaN pattern goes with the NaN change. |
| Judge compares MACH, MACL, FPUL; NaN and infinity inputs | Not a console fact: a judge decision. | Not compared at exit or at calls; inputs are ordinary floats | To change: oracle lines, runtime report, `core/compare.py`, and the translator keeping them as state; every DC harness re-prepared. |
| `mov.x Rm,@-Rn` with m == n (1 TC function) | The manual's description computes the address into a temporary, writes Rm, then sets Rn: the value **before** the decrement is stored. Flycast's `mov.b/w/l Rm,@-Rn`: `addr = r[n] - s; Write(addr, r[m]); r[n] = addr` (the same). **Settled**. | Ghidra's SLEIGH, the translator and xemu store the decremented value (they agree) | To change: the patched SLEIGH (install_lang.py), the translator, xemu, and that function re-prepared. |

"About" counts are from the 2026-11-23 gap list (`.work/dc-finish/GAPS.md`, card dc-finish).

## Branch sleds, code mirrors and cap mode in the oracle

- **TcSledRun.** A sled (`shll2 rN; braf rN`, TcSled) has no bounds check, so a random index left the body ("executes
  outside its body"). When the index register is set by a mocked callee, its live delta (TcLive, line K) is drawn
  from 0..slots-1 instead of anything; when it comes from the inputs, a run that takes the `braf` past its last slot
  is an invalid vector and the input word that held the index is redrawn inside the sled.
- **TcMirror.** A code address is folded wherever the oracle resolves one (after every jump, at a call): to the
  0x8c... form when its 29-bit physical address is in RAM *and an instruction of the program stands there*
  (0xac..., 0x0c..., 0xcc..., 0x2c...). Data addresses keep `TcBase.fold` (P0 only), so random pointers are no more
  often valid than before, and a jump to RAM that holds no code is still a fault. A mirror address that only the
  inputs gave (no constant of the body, not code of the body) is not folded: it stays the call target from the inputs
  it was (TcCalls), so a function no mirror concerns keeps its harness bytes. `tcrt_code` (runtime/tc_live.h) folds a
  call target the same way in `tc_rt.c`, and `rd_code` (rd_mem.c) in `runtime_rd`.
- **Cap mode (TcCap, runtime/tc_cap.h, core/cap_mode.py).** A function no vector of which ends (a task's main loop,
  a loop only a callee's result ends) is compared when its 256th call has been made and mocked: `HALT CAP n` in
  expected.txt, line `c n` in vectors.txt, `cap_vectors` in oracle_summary.json. Calls so far, memory so far and the
  compared state are judged exactly as at a halt. The pass runs only when every other pass left a set short, so
  every other harness is unchanged. The verdict is **PASS at cap**, never PASS: nothing is recorded as matched.
  Only calls can be a cap (an instruction count has no counterpart in C); a run at the step limit is capped at the
  last call inside a tenth of the limit; a loop that makes no call stays untestable.

## Known limits

- Sampled testing: a difference only at an exact boundary (`>` vs `>=` on random floats) can pass.
- Functions touching hardware registers or system instructions (153) are excluded.
- A vector making more than 4096 calls is rejected (`TcOracle.CALL_LIMIT`, equal to `MAX_CALLS` in tc_rt.c): its
  loop waits on a callee result the mocks never give. Logging those calls ran Ghidra out of heap.
- `frchg` bank swaps that leave entry fr0..fr15 in XMTRX (8c0613b8) are not detected as entry reads yet; such
  functions fail instead of being skipped.
- R8 (no reads of machine code): a random input pointer that leads the original to read a code address as data is
  an invalid vector, repaired like a fault (8c01c0e8, a bytecode interpreter).
- Call targets from the inputs (TcCalls, batch 28): a mocked call to a target outside guest RAM that is no constant
  of the body (a function pointer the function reads from its inputs, a register or a call result) is an invalid
  vector, and the word holding it becomes a fresh chunk pointer. On the Dreamcast such an address has no memory; in
  the 32-bit readable runner it can be a host DLL's code, run natively (8c08d48c called 0x76386e41 and crashed).
  NULL stays a valid target: both judges trap a call to it.
- `fmac` rounds once, as the SH-4 software manual says (6.4; 9.36 normal_fmac: the exact product, one conversion).
  The p-code rounds twice: TcFpu checks it with two roundings, then replaces the result with TcRound.fma's in the
  live FPSCR.RM, for every game. The C uses `sh4_fmac` (tc_rt.c, rd_sh4.c, the port's sh4_rt.c; xemu calls it):
  SSE2 only, exact in both rounding modes. The manual's pseudo-code gives 0 + 0 the sign
  s0^sm^sn; its special-case table and IEEE (which both sides follow) do not. An exact value in
  [2^-126 - 2^-150, 2^-126) rejects the vector: the manual rounds it onto the denormal grid before the DN flush
  (2^-126 stays), SSE's FTZ judges it after rounding to 24 bits.
- Paired 64-bit FPU moves (`fschg` + `fmov` on DRn) in little-endian mode are not yet verified against hardware.
- The oracle assumes FPSCR PR=0, SZ=0 at entry (true for all game code; only the SDK changes FPSCR).
- `fsca` takes its sine and cosine from the hardware's table (`core/fsca.py`); `fsrra` uses exact maths (1/sqrtf), as
  Flycast does, not the hardware's approximation, whose bits no source gives (see Console behaviour above).
- Ghidra's float encoder turns results with 2^-150 < |x| < 2^-149 into ±0 where IEEE (every C build) gives
  ±2^-149. TcOracle checks each fmul/fdiv/fmac/fipr/ftrv exactly and rejects such runs as test vectors.
  (Real hardware runs with FPSCR.DN=1 and flushes all subnormals; neither the oracle nor C models that.)

## Readable C (runtime_rd)

The readable stage turns matched raw C (`rd32`/`tc_call` on u32 addresses) into C with structs, pointers, named
globals and calls by name, and judges it on the same vectors (`core/readable_check.py`, rules in
`core/readable_lint.py`, registry and headers in `core/readable.py`). The runner is a 32-bit build
(/LARGEADDRESSAWARE) that maps the guest RAM at 0x8c000000, so a guest pointer is a host pointer and structs have
the SH-4 layout:

- Calls: in the verification `game.h` every other function's name is a pointer to its guest address. Guest RAM
  is not executable, so the call faults; a vectored handler logs it (cdecl stack arguments placed in the SH-4
  registers the prototype gives them), and resumes in a trampoline returning the scripted value (in ST0 when the
  prototype returns f32; for an unknown pointer target, when the caller pops ST0 after the call). Calls through
  function pointers work the same way.
- Globals: `#define g_name (*(T *)0x8c...)` from the registry.
- Writes: memory diff against a snapshot taken just before the run (final contents, as `check.py` compares).
- R8: pages holding machine code are inaccessible during the run; data accesses there are single-stepped and a
  read of an instruction byte is reported. Pages past RAM fault; the system area below the image (0x8c000000..
  0x8c00ffff) is memory, as in the oracle and the raw runtime (TcBase.MEM_LO, TCRT_MEM_LO).
- Stack arguments: locals live on the host stack, so an argument the original points into its own frame
  (0x8cff0000..0x8d000000) matches a host-stack pointer, as long as the pairing is one-to-one within the vector.
  The mocked callees never read or write through those pointers, so which slot is passed is only tested through
  what the function itself later reads (true of the raw judge as well).
- Regression of the runtime itself: all matched raw C passes when built against it (`check_raw`), and the
  broken control fails with the same count (11/96).
- The function under test's own address: its name is a host address (it is compiled, not mocked). The thunk
  names it to the runtime (`rd_set_self`), and a stored word, a call argument or the result equal to it is reported
  as its guest address (8c06dc28 stores its own address in a hook table).
- x86 returns f32 through the x87 stack, which quiets signalling NaNs; the judge already treats all NaNs alike.
