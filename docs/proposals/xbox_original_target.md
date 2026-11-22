# Original Xbox target: notes (not started)

The user, 2026-10-29: "We should target Xbox Original. Make some notes, but we dont work on Xbox Original target yet."
Nothing below is built. It is the starting point for when the user says go; until then no round, branch or job
works on it (Dreamcast first, then the other consoles in spare slots).

## In short
A new target, `targets/xbox_x86/`, built like the others: unpack the disc, find the functions, make test inputs,
translate each function to C and prove it against the original, then readable C and a native port on the shared
kit. The CPU is a 733 MHz Intel Pentium III (32-bit x86 with MMX, SSE and the x87 floating-point unit); the GPU is
NVIDIA's NV2A; the program is an XBE file on an XISO disc image.

## What is new compared with the existing targets
- **x86 is a variable-length instruction set.** Function finding cannot assume fixed-width instructions (SH-4 and
  PowerPC can). Jump tables, code mixed with data and tail calls need their own care in the catalog.
- **x87 floating point.** The x87 unit computes in 80-bit precision by default, and the game's control word picks
  the precision and rounding. The judge must model what the console does (like the SH-4 fmac and X360 fma choices),
  not the PC's SSE maths; the C runtime needs the same behaviour, or results drift.
- **Calling conventions.** Xbox code mixes `__stdcall`, `__cdecl`, `__fastcall` and `__thiscall` (C++ games), so a
  function's parameters and who cleans the stack differ per function; the signature step must find them.
- **XBE loader.** Sections, the kernel import table (thunks by ordinal) and the library versions (the XDK build
  number) come from the XBE header.
- **Kernel and XDK libraries.** Games call the Xbox kernel by ordinal and link Microsoft's XDK libraries (D3D8,
  DirectSound, XAPI, the file system). Like Dreamcast's SDK functions, these are recognised (signatures per XDK
  version) and replaced by the kit, not translated function by function.
- **Shared kit pieces** (per the shared-technology rule, game-free in `port/`): XBE loading, kernel calls, FATX saves,
  controllers, the NV2A/D3D8 renderer, DirectSound/audio, movies.

## What exists already (reuse first)
Paths below are relative to the projects folder (DP's parent, config `projects_dir`).
- The user's original Xbox ports, built outside DP: `Xbox/PhantomCrash`, `Xbox/Deathrow`, `Xbox/NHL Hitz 2003`
  (their own research tools and port code). Before any DP piece is written, check whether one of them already has
  it, and move it into the kit instead of rewriting it.
- `github.com/GeneralAtrox/xemu_decomp` (`Xemu/xemu_decomp`): xemu plus `-automation` (virtual
  controller, QMP screenshots and input). The reference emulator for the original Xbox, as Flycast is for Dreamcast,
  so the divergence finder could run against it.
- The XDK copies in `Xbox/XDK-tools` and the SDK folders beside it: library names and versions for the
  signature step.
- Discs on hand: PhantomCrash, Deathrow, NHL Hitz 2003, MechAssault, Jet Set Radio Future.

## Outside work to read (reference only; never copied, vendored or linked into DP)
- **Project Gauntlet** (`git.8gramlabs.com/8gramlabs/Project-Gauntlet`, 8gram Labs, **no licence: all rights reserved**,
  read 2026-11-21 at 0.2.1). It is a static recompilation of Gauntlet: Dark Legacy (Xbox), playable start to finish, and
  is the closest match to this plan:
  - `recomp/lift.py` lifts about 228k x86 instructions to C, with the x87 FPU modelled.
  - A differential oracle checks lifted functions against an emulator run on the original bytes.
  - `runtime/` holds the kernel, file system, threads, software DirectSound and an NV2A push buffer to D3D11 renderer.
  - It is built on the player's PC from their own disc, for Windows, Linux (DXVK) and Android.
  - Limits against our target: it is locked at 60 fps (it says the logic counts whole 60 Hz ticks, so 120/144 Hz is
    unsupported), and its menus are pillarboxed.
  - The user's EU disc of the game and a 2002-03-25 PDB build are on hand as **reference only, not a port** (the user,
    2026-11-21), for answering questions for the Phantom Crash, NHL Hitz 2003 and Deathrow projects. The disc is in
    `Tools\Xbox\reference\discs\Gauntlet Dark Legacy (Europe)`, next to the PDB set in `Tools\Xbox\reference\symbols`.
    See `Integrations\Xbox\LOCATIONS.md`.
- **XboxLLR** (`github.com/mstan/xboxllr`, GPL-3.0) and **BlinxRecomp** (`github.com/mstan/BlinxRecomp`) by Matthew
  Stanley: an ahead-of-time x86 recompiler for original Xbox games with native console services (kernel, FATX
  storage, input, D3D11 graphics, audio) and a launcher; Blinx is its only supported game (playable through World 2,
  2026-10-29). Its output is fast generated C++, not readable C, and it checks by play, not per function. Worth
  reading for how it handles the kernel, the XBE, x87 and the hardware, not for its method.
- **bw1-decomp** (`github.com/openblack/bw1-decomp`, CC0; read 2026-11-22): Black & White, MSVC 6.0. An openblack fork of
  decomp-toolkit splits the PE executable into relocatable objects (`config.yml`, `symbols.txt`, `splits.txt`). Units are
  rewritten one at a time, checked per function with objdiff against the original MSVC compiler, and linked back in. The
  relinked build's PDB names the functions and class layouts. The user, 2026-11-22, agreed to use this route here when the
  target starts:
  - split the XBE with that fork (an XBE is close to PE but not the same, so it needs converting or a small loader first);
  - use objdiff's per-function scores as an extra check beside the judge;
  - get a real PDB, either from the relinked build or written from the catalog with `llvm-pdbutil yaml2pdb`.

  DP's GameCube target already uses upstream decomp-toolkit and objdiff (`targets/gamecube_ppc/README.md`), so reuse its
  wiring (`config.local.json` keys `dtk`, `objdiff_cli`).
- A JSRF recomp build on the same base is in `JSRFRecomp-windows-x64-2026.10.26.2`.
- xemu's source (NV2A, the kernel, the APU) for hardware facts.

## First steps, when the user says go
1. A pilot game: a small one first (to pick with the user), as Mega Man 10 is for Xbox 360.
2. XISO + XBE reading and the kernel import list; the function catalog on Ghidra's x86 analysis.
3. The x87 and calling-convention decisions for the judge (each one the user's yes, as for the other targets).
4. A 50-function pilot through the translator and the judge, then the usual onboarding (docs/NEW_GAME.md).
