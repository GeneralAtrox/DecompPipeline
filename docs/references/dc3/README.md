# Dance Central 3 decompilation, kept as an Xbox 360 reference

Read-only reference extracted for DecompPipeline's Xbox 360 target. Nothing here was run or built from the source.
Generated tables come from `.work/ref-dc3/gen.py` (kept outside git; the logic is described under "Data files").

| | |
|---|---|
| Source | https://github.com/rjkiv/dc3-decomp (Dance Central 3, Xbox 360, build of 2012-09-16, debug build, title ID 373307D9) |
| Commit read | `f3794a91c6a2f4973309e292d5015448c2d32ef1` (2026-12-04), shallow clone |
| Read on | 2026-12-05 |
| Licence | CC0 1.0 Universal: the repo's `LICENSE` is the CC0 legal code, copied here as `LICENSE-CC0.txt`. Grant (section 2): the affirmer "waives, abandons, and surrenders all of Affirmer's Copyright and Related Rights" for any purpose. |
| Not CC0, not copied | The repo vendors third-party code under its own licences: `src/system/{jpeg,zlib,oggvorbis,stlport,net/curl,synth/tomcrypt}`, soundtouch, and `src/binkxenon/bink.h` (taken from a public Bink 2 header, by the repo's own comment). None of that is copied here. Only the project's own `src/xdk` tree (headers it wrote from public documentation, plus 12 .cpp files) and generated tables are. A search of `src/xdk` for copyright or licence headers found none; `xaudio2/xapobase.h` holds the string "Copyright (C)2008 Microsoft Corporation" as game data, not as a header on the file. The project owner accepts the residual risk that a header written to mirror Microsoft's public SDK declarations carries Microsoft's rights, which CC0 from this repo cannot waive. |
| Reading note | Its README asks AI agents not to use it. The user was told and chose to read it as a reference. It was read passively: no issues, forks, contact. |

## What the source is, in one paragraph

A matching decompilation project (objdiff on relocatable objects) of one Xbox 360 game. It holds **no game bytes and no assembly**
(README: "does not contain any game assets or assembly"; `build.sha1` is a placeholder; `orig/` is empty). The user supplies
`default.xex`. What it does hold is names: the build was a **debug build with no LTCG and it shipped with a linker .map file**, so
every function has its real mangled name, size, scope and the translation unit (object file) it came from. Auto names: 0 of 46,588.
For us the value is that map-derived name set for XDK, CRT and middleware code, and the method for splitting a 360 executable.

## Toolchain and flags

- Linker: `X360/16.00.11886.00` (`configure.py` `config.linker_version`): the MSVC 16.00 (VS2010) Xbox 360 toolchain. Compilers are
  fetched as tag `20250812` of the decomp-toolkit compilers bundle; objdiff `v3.8.1`; compiled under wine/wibo on non-Windows.
- Flags (`config/373307D9/config.json`, copied as `build_flags.json`): base `/nologo /wd4355 /wd4351 /c /GR /O1 /Oi /EHsc`.
  Per library: xdk adds `/I src/xdk`; jpeg, tomcrypt `/TP`; curl `/TC /GS /D_XBOX360`; net_xbox `/TP /GS`; keygen_xbox.cpp `/Od`.
  Optimise for size (`/O1`) with intrinsics; RTTI and C++ exceptions on; no `/GL`.
- XDK build used: **not stated anywhere in the repo.** Only the linker version above. The map's library names (`xapilib`,
  `xboxkrnl`, `d3d9`, `xaudio2`, `xgraphics`, `xhv2`, `xnet`, `xonline`, `xmp`, `xbdm`, `nuiapi`, ...) are in the unit paths.

## How the executable is split and matched

1. `jeff` (separate repo, https://github.com/rjkiv/jeff, not read) parses the XEX and, per the FAQ, was made to split 360 games.
   The FAQ says it only works because this build has no LTO and came with the .map. The map gave function boundaries and names;
   `docs/dc_symbols.txt` is the demangled form of every map symbol (address and demangled text only, no sizes).
2. The project reuses decomp-toolkit's config layout: `config.yml` (object path, `symbols`, `splits`, and `add_relocations`
   entries that fix relocation targets the analysis missed, e.g. string literals referenced through lis/addi pairs),
   `symbols.txt`, `splits.txt`, `objects.json` (library, progress category, per-object `Matching`/`NonMatching`/`MISSING`).
3. `splits.txt`: a `Sections:` table (`.rdata .pdata BINKCONS RADCONST .text BINK RADCODE BINKBSS .data .XBMOVIE BINKDATA`, all
   `align:65536`), then one block per translation unit, each listing `start:/end:` address ranges per section. 2,215 units.
   A unit's `.text` range is contiguous, which is how a function maps to an object file.
4. Matching = compile the unit with the flags above, then objdiff the resulting object against the split original object.
   Code merging (COMDAT folding in the linker) appears as `merged_<addr>` symbols (4,621 plain names include some).

## symbols.txt format (decomp-toolkit)

`name = section:0xADDR; // type:function|object|label size:0xN scope:global|local data:string|4byte|... align:N`
- 153,252 rows: 46,588 functions (46,414 in `.text`, 154 `BINK`, 20 `RADCODE`), 23,300 labels, ~83,000 data objects (`.rdata` 59,004, `.data` 16,590, `.text` 7,620 jump tables, etc.).
- Real names: 46,588 of 46,588 functions (41,967 MSVC-mangled `?Name@Class@@...`, 4,621 plain C names such as `XMemAlloc`, `CloseHandle`, `main`). Import thunks appear as data `__imp_<name>`.
- Fields: address and section always; size on 129,945 rows; scope 140,559; `data:` 19,656; align 1,664. **No hash, no byte signature.**
- Samples:
  - `__imp_XNotifyGetNext = .rdata:0x82000600; // type:object size:0x4 scope:global data:4byte`
  - `?Update@Pose@@QAAXABVSkeleton@@@Z = .text:0x82528CA0; // type:function size:0x17C scope:global`
  - `isalpha = .text:0x8299EC98; // type:function size:0x1C scope:global` (CRT, unit `xdk/LIBCMT/_ctype.cpp`)
  - `??_C@_07MDNGLHME@b_start?$AA@ = .rdata:0x8202156C; // type:object size:0x8 scope:global data:string`
  - `0x82528ca0: public: void __cdecl Pose::Update(class Skeleton const &)` (docs/dc_symbols.txt, 119,544 rows)

## Library breakdown (function bytes by `symbols.txt` size; total 12,206,380 bytes, 46,588 functions)

| Group | Units (with code) | Functions | Bytes | Share of code |
|---|---|---|---|---|
| Game (`lazer`, `main`) | 158 | 4,782 | 1,283,768 | 10.5% |
| Milo engine (`system/*`, the game maker's own) | 685 | 25,123 | 5,564,748 | 45.6% |
| XDK (all `xdk/*` except CRT and ST) | 814 | 14,692 | 4,564,988 | 37.4% |
| CRT (`xdk/LIBCMT`) | 241 | 572 | 162,048 | 1.33% |
| `xdk/ST` (unidentified, 349 functions) | 16 | 349 | 228,140 | 1.87% |
| Bink (`binkxenon`) | 17 | 184 | 78,568 | 0.64% |
| Other third party (curl 62 units/464 fns/1.43%, oggvorbis 19/156/0.50%, jpeg 23/131/0.31%, zlib 9/33/0.19%, soundtouch 6/89/0.12%, tomcrypt 4/13/0.12%) | 123 | 886 | 324,120 | 2.66% |

Largest XDK pieces (units / functions / share): xgraphics 102/2,760/10.48%; nuispeech (Kinect speech) 237/5,592/10.39%;
d3dx9 41/1,410/6.29%; xaudio2 74/1,069/2.83%; d3d9i 36/1,200/2.64%; nuiapi 98/1,254/2.48%; nuiaudio 19/150/0.64%; xhv2 24/182/0.49%;
xapilibi (the Win32/xapilib layer) 129/430/0.48%; xlrc 11/156/0.16%; xonline 11/57/0.10%; xmic 8/46/0.10%; xjson 5/64/0.08%;
xinput2 3/29; xmcore 2/22; XBOXKRNL 1/183 (kernel import thunks); xsocial, xbc, xnet, xmp, xparty, xbdm, nuifitnessapi 1 to 40 functions each.
Per-unit figures: `units.tsv`. STLport is header-only in the repo (`src/system/stlport`); its instantiated code is inside engine units.

**Is library code decompiled?** No. `objects.json` marks 1,218 of 1,224 `xdk` objects `MISSING` (no source written), 4 `NonMatching`,
2 `Matching` (d3dx9 CArgument.cpp, CPool.cpp); Bink and `xdk/ST` are `MISSING`. The XDK is named and split but left as assembly.
Third-party libraries with source (curl, jpeg, zlib, ogg, soundtouch, tomcrypt) are mostly `Matching` because the source was public.

## Progress (derived from `objects.json` statuses weighted by symbol bytes; not decomp.dev's own figure)

Unit status counts: 784 Matching, 188 NonMatching, 1,081 MISSING (of the units with code). Matching units cover 39.0% of code bytes (engine 27.75%, game 8.88%, third party 2.39%, XDK 0.01%); NonMatching 19.8%; MISSING (no
source file yet) 41.1%, of which XDK 37.3%, `xdk/ST` 1.9%, CRT 1.3%, Bink 0.64%.
Not measurable from the repo: the matched share by function, only by unit.

## Data files

- `library_functions.tsv` (16,683 rows, 3.5 MB): every function in an XDK, CRT, `xdk/ST`, Bink or third-party unit. Columns: category
  (`XDK`, `CRT`, `XDK-ST`, `Bink`, `ThirdParty`), library, translation unit, mangled name, demangled name (from `dc_symbols.txt` joined by
  address; blank when the address has several entries, 781 rows), address (`0x8...`, DC3 XEX layout), size in bytes, scope.
  Built by assigning each `symbols.txt` function to the `splits.txt` unit whose `.text`/`BINK`/`RADCODE` range holds its address.
- `units.tsv` (2,215 units): unit, category, library, objects.json library, status, function count, bytes. This is the game and engine summary:
  the 30,000 game and engine functions are not listed one by one (their names are Harmonix class code, not useful for other games).
- `xdk_headers/` (139 files, 715 KB): the project's own `src/xdk` tree verbatim: about 2,000 prototypes and the struct layouts it
  inferred (offset-commented, e.g. `/* 0x0210 */ WCHAR CopyrightInfo[256];`) for xapilib/xbox, XAM, d3d9, d3dx9, xaudio2, xgraphics,
  xhv2, xnet, xonline, xparty, xsocial, xmic, xjson, NUI, `LIBCMT` and a 12-file `.cpp` set (d3dx9 shader classes, rtti, mmio, xboxheap).
  The prototypes are the useful part: real names, argument types and `__cdecl`/`__fastcall` shapes for kernel/XAM exports.
- `build_flags.json`: the compiler flags above. `LICENSE-CC0.txt`: the licence.

## How this fits our symbol stage (from reading our code)

- Our stage matches names to a game's functions **by code** (`pdb_names.py`: exact, shape, string, call and vtable tiers) from a
  build's PDB or MAP plus that build's own XEX. This repo gives names and addresses but no bytes, so it cannot be a signature set alone.
- With the DC3 XEX, `symbols.txt` could be turned into a MAP-shaped file (`MapSymbols` wants `seg:offset name RVA f lib:obj`), using
  the unit path as `lib:obj` and the category as the library filter (`--libs`), then used like any other `--map` set. Expect
  about 16,700 library functions (about 4.8 MB of code from XDK/CRT/middleware, 41.7% of this exe's code) as candidates.
- DC3 was built with a 2012 XDK (about 2.0.1xxxx build), 2005 to 2011 games use 5xxx to 21xxx builds. Static-library code changes between
  builds, so the exact tier will match little; shape and call tiers and string tiers will carry more. Not knowable from the repo.
- Ideas worth taking: see the answer given with this commit (a unit-level split table as a way to cut a debug build by object,
  objects.json statuses as a progress ledger, `add_relocations` for lis/addi string and table references, `merged_` names for COMDAT
  folded code, `.pdata`-aligned splitting at 64 KiB section alignment).
