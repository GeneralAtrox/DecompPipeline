# Original Xbox: onboarding, library names, the queue and Linux

Part of `docs/XBOX_X86_TARGET.md` (its section 12), kept apart for the 400-line cap. State 2026-12-05, branch `xbox-x86`.

`tools/AutoOnboard/autoonboard.py --console xbox` (`onboard_xbox.py`, `onboard_xbox_code.py`), no Ghidra in any stage:

| Stage | What it does | Measured |
|---|---|---|
| disc | an XISO, a `.7z` holding one (unpacked where the stage runs) or a loose `default.xbe`; certificate, key, library table | Predator's 1.5 GB `.7z`: 75 s on laptop2 |
| extract | `catalog_inputs.py`: image, sections, kernel imports by ordinal | ATV3: 117 imports, 105 with a named stub, 12 data |
| census | a map that binds (beside the XBE, in `reference/`, or on the disc), else `census_starts.py`; `kit_catalog.py`; built-in checks: no start inside another body, every start in code | ATV3 7,043 (map) 3.5 s; MechAssault 19,535 (census), 2,410 candidates, 18 s |
| symbols | map names with `lib:object`, then XDK libraries (`onboard_xdklib.py`, shared with the 360; config `xbox_xdk_kits`) | below |
| translate, gaps | the shared stages (`tools/wave.py`); `DP_ONBOARD_SAMPLE=N` for a short proof | ATV3, 40 functions, this laptop: 37 PASS, 1 no C, 2 could not test; all stages 54 s |

XDK library names (`tools/libmatch.py`, `libselect.py`, `xdkfp.py`, `coff.py`, `libcheck.py`): masks come from the
libraries' own COFF relocations; the kit is the library table's build when held, else the nearest held build, and
then every name says `(neighbour kit N for M)`. Tiers unique, by calls, by order; ambiguous places are recorded with
their candidates and never named. Names go to `state/library_functions.json` (`tools/libclass.py`) and names.json;
a map's name wins; nothing is skipped or stubbed; summaries split game and library code.

| Game | Kit | Named (unique / calls / order) | Ambiguous | Against its map: agree / disagree | Recall of the map's library functions of 16+ bytes |
|---|---|---|---|---|---|
| ATV3 | 5849 exact | 1,428 (1,354 / 49 / 25) | 77 | 1,425 / 0 (earlier measurement: 1,382 of 1,388, 0) | 70.8%; 94.0% without the LTCG libraries |
| Predator | 5849 exact | 2,577 (2,322 / 96 / 159) | 241 | 2,571 / 5 | 85.1% |
| The Red Star | 5849 exact | 7,287 (6,583 / 440 / 264) | 464 | 7,271 / 13 | 90.3% |
| MechAssault | 4627 for 4831 (neighbour) | 2,388 (2,280 / 81 / 27) | 1,362 | no map | |

The 18 disagreements are byte-identical code: the game's own copies of D3D inline wrappers and small vector
operators equal the library's, and the library copy was not linked. Bytes cannot tell them apart.

Queue: `gm_srvcons.QUEUE` row `Xbox` (`.iso`, `.xbe`, `.7z`; bucket prefix `xbox/`, kits under `xbox/xdk-kits`).
Stand-in proof (headless Game Monitor on its own port, laptop2 as the queue machine, sample 35, one batch with a
Dreamcast game): Predator from its `.7z`, no hand step after Start, 4 min 37 s: send 22 s, disc 75 s, extract 3.5 s,
census 9.2 s (17,097 starts from the map on the disc), symbols 21.9 s (kit 5849 exact, 2,577 names), Raw C 77 s: 33
PASS, 0 FAIL, 2 no C (`fsin`); 30 judged by xbref and Ghidra, 3 x87 ones by xbref alone. Power Stone 2 in the same
batch: same stages and results as its earlier run (35 of 35 PASS). With no disc bucket the queue sends the one
kit the game needs (`onboard_xdksend.py`: the machine's own disc stage reports the build, `libselect` picks the kit
here, its `lib` folder goes by the route the archive takes). From a machine without the kit: `XDK kit 5849 (exact)
sent to laptop2: 56 files, 314 MB in 6 s`; queued again: `already there ... not sent again`; same numbers both times.
The machine check has this console's probe (`XBOX kits=N`, ghidra-x86 optional); not run on Linux.

Linux (`docs/XBOX_LINUX_CHECKLIST.md`): the judge builds through `core/ccdriver` with MSVC or clang (ATV3 every 20th
function: 311 PASS of 311 judged with each, output files byte-identical). Cross-compiled with zig's clang 21 for
x86-64 Linux at `-O1 -Wall -Wextra -Werror`: 341 of 341 units (335 functions, 30 with x87, 51 with SSE, the table,
the runtime) compile and link to an ELF. Nothing has run on Linux.

