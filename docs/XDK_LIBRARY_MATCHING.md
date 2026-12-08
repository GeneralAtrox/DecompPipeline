# Naming library code in Xbox and Xbox 360 games: what we measured

Written 2026-12-05. Facts only, from measurements made that day on the games and kits we hold. Nothing here is copied
from a disc, a kit or a prototype: only counts, build numbers, library names and dates. The bulk data sits in tab-separated
files beside this page, in `docs/references/xdk/` (how each was made and what each column means: `README.md` there).

## What the method is, in plain words

Every Xbox game links Microsoft's own code into itself: Direct3D, sound, input, networking, the C runtime. That code is the
same in every game that uses the same kit (the "XDK", the developer kit). The kit ships the code as `.lib` files with every
function named.

1. **Fingerprint the kit's library functions.** Each function in a `.lib` gets a fingerprint: its machine code with the
   address fields blanked out. The linker fills those fields in differently in every game, so they are the only bytes that
   vary. The library files also say which bytes those are (relocation records), so the blanking is exact.
2. **Look for the fingerprints in the game.** Where the blanked bytes match, we know the function's name. A fingerprint
   found at one place is "unique"; one found at several places is "ambiguous" (short functions look alike). A function whose
   only match is settled by what it calls is "by calls".
3. **Take names from a prototype's map file as an extra source.** A linker map lists every function's name and which
   library it came from. We use one as a second set of fingerprints and, where the program is held, as an answer sheet.

What it cannot do: recognise code the kit does not hold, or library code the compiler merged into the game's own functions
(the "LTCG" libraries, below). Fingerprints derived from Microsoft's libraries stay out of git.

## Why each kind of file is useful

Newcomers: each file kind below was collected for one specific part, named here.

**1. A kit installer** (`XDKSetupXenon<build>.exe` for the 360; the SDK archives for the original Xbox).
- *What it is:* the developer kit as Microsoft shipped it.
- *The useful part:* the `lib` folder. The `.lib` static libraries are the exact machine code the linker copied into every
  game, with every function's name, and relocation records that say which bytes vary between games. Then the `include`
  headers: function signatures, structure layouts, constant names, calling conventions. They are needed to write correct
  replacements for Direct3D, sound and input, and to name arguments. For the 360 the libraries also carry the compiler and
  linker versions. Not useful: samples, documentation, tools, media.
- *What we do with it:* fingerprint the libraries and find them in games.
- *What it cannot give:* anything the game did not link, and LTCG libraries (their `.lib` holds compiler intermediate code).
  None of our kits holds a `.pdb` for a library: the kits' `.pdb` files are system modules (see 2).
- *Example:* Too Human with its own kit (6995): 6,296 functions named, 22.7% of the code. With the 6534 kit: 1,183 (0.9%).

**2. Console recovery files and "with symbols" archives** (`XDKRecovery...`, `*_Recovery_with_Symbols`, and the
`symbols/<build>` folders that hold `xbdm` and `xboxkrnl`).
- *The useful part:* PDBs for the console's own kernel and system modules: names and signatures of the kernel functions
  that games import (they are not code inside games).
- *What we do with it:* name and specify kernel imports when writing host-call replacements.
- *What it cannot give:* any help recognising code inside a game.
- *Example:* our five original Xbox games import 110 to 157 kernel functions each (Robot Wars ED 110, Deathrow 131,
  MechAssault 149, NHL Hitz 2003 157). The 5344 kit's `symbols` folder has one folder per build from 3944 to 5233 plus `Latest`;
  each holds `xbdm.pdb` (the console's debug service), and `xboxkrnl.pdb` is in `3944`, `4039` and `Latest`. No library code.
  We did not collect these archives for the 360. They exist in the archive.org items named in `XBOX_BUILD_VERSIONS.md`
  (the `*_Xenon_Recovery_with_Symbols` archives) if kernel import naming is ever needed.

**3. A prototype or debug build with a PDB** (ATV3 Lawless, Prodigal).
- *The useful part:* the PDB. It gives every function's name and address for the whole program, which library and object it
  came from, plus types and data symbols.
- *What we do with it:* an answer sheet to measure the matcher's accuracy and recall; names for library code built with
  link-time optimisation, which cannot be fingerprinted from `.lib` files (a PDB from a game linked with `d3d9ltcg` or
  `d3d8ltcg` shows where those functions sit and what they look like once the compiler has merged them); examples of how the
  compiler lays code out for that kit.
- *What it cannot give:* functions the program did not link, and the kit's own code for other games.
- *Example:* Prodigal's PDB checked the 360 matcher: 5,988 matches with a PDB entry, 5,984 agree.

**4. A game with a linker map** (`.map`: the FIFA Soccer 2003 prototype, Crusty Demons and others).
- *The useful part:* the "Publics by Value" table: name, address and `lib:object` origin of every function.
- *What we do with it:* a substitute signature source for a kit we cannot obtain, and a second answer sheet.
- *What it cannot give:* types, or anything beyond the functions that game linked. It must match the executable beside it.
- *Example:* the FIFA prototype's map names about 1,400 library functions of kit 4721 and added up to +22 recognised sites
  to a game (section "Original Xbox").

**5. Reference decompilations** (Halo 3, Dance Central 3, Scarface).
- *The useful part:* names, build flags and unit (object file) boundaries for particular kits.
- *What we do with it:* read them for facts. They are tied to their own executables; nothing is copied.
- *Licences:* Dance Central 3 is CC0 1.0 (its `LICENSE` is copied under `docs/references/dc3/`; see its `README.md`). We hold
  no file in this repository that states the licence of the other two, so none is claimed: treat them as ideas only.
- *Example:* Dance Central 3's linker version, 16.00.11886, is the 360 toolchain build that Renegade Ops also records.

**6. The games themselves.**
- *The useful part:* the library table in the XBE or XEX header: which kit, which libraries, which are LTCG, the link date.
- *What we do with it:* it told us which kits to look for and which kit to match each game with.
- *Example:* Soulcalibur IV lists libraries at 6534 but kernel imports at 6690: linked against a 6534 library set and a
  6690 system. Kameo's 2099 kit is a mix of fix levels (3, 6, 7, 9).

## Original Xbox (measured 2026-12-05)

The five games and their kits (from the XBE library tables; `games.tsv`):

| Game | Kit build | Link date | Libraries worth noting |
|---|---|---|---|
| NHL Hitz 2003 | 4531 | 2002-07-31 | XAPILIB, D3D8, D3DX8, XGRAPHC, DSOUND, LIBCMT |
| Deathrow | 4721 | 2002-09-08 | D3D8LTCG instead of D3D8; WMVDEC, XNETS |
| Phantom Crash | 4721 | 2002-10-16 | plain D3D8 |
| MechAssault | 4831 | 2002-10-13 | XONLINES, XVOICE, LIBCPMT |
| Robot Wars ED | 4928 | 2002-10-16 | CalcSig, DMUSIC |

We hold kits 4361, 4627, 5344 and 5849. None is a game's exact kit, so every row below is a neighbouring-kit match.

**Functions recognised per game: unique sites with each kit alone, and with the union (LIBS3).** One count per address
with a single matching fingerprint.

| Game (kit it links) | 4361 | 4627 | 5344 | 5849 | Union of four | Best single kit |
|---|---|---|---|---|---|---|
| NHL Hitz 2003 (4531) | 2,700 | 2,669 | 2,277 | 1,829 | 2,857 | 4361 |
| Deathrow (4721) | 1,641 | 1,899 | 1,444 | 1,091 | 1,928 | 4627 |
| Phantom Crash (4721) | 1,382 | 1,582 | 1,266 | 1,036 | 1,591 | 4627 |
| MechAssault (4831) | 1,726 | 2,382 | 2,450 | 1,848 | 2,772 | 5344 |
| Robot Wars ED (4928) | 1,050 | 1,287 | 1,207 | 973 | 1,396 | 4627 |

The union gains most where the game sits far from both older kits: +183 sites for NHL Hitz 2003 and +198 for MechAssault,
over the union of 4627 and 5849 alone. Names that disagree at one address across kits are rare (3 to 7 per game after
stripping decoration) and are renames between kits or identical short functions, not wrong matches. Per library and kit:
`game_library_matches.tsv`.

**The FIFA Soccer 2003 prototype (kit 4721, LIBS4).** Its optimised build's map names 1,470 library functions at 1,397
addresses (about 1,400 functions, 1,327 long enough to search). Its gain over the four kits is small: +0 NHL Hitz 2003,
+21 Deathrow, +22 Phantom Crash, +17 MechAssault, +4 Robot Wars ED sites, nearly all in `dsound` and `xapilib`. Neighbouring
kits 4627 and 5344 already cover the 4531, 4721, 4831 and 4928 era, so a missing exact kit costs little. Its names match
the 4361 and 4627 kits' names in every disagreement case listed.

**Accuracy check (ATV3 Lawless, kit 5849 exact, LIBS3).** Of 1,388 unique sites the 5849 kit found in the game, 1,382
agree with names in the game's own map, 0 disagree and 6 have no map function at that address. Recall: 1,372 of the 1,836
map functions that come from kit-library objects were found (74.7%).

**The union call list (CALLS).** Named kit functions that game code calls, distinct, across the five games: d3d8 153,
d3dx8 72, dsound 92, xgraphics 32, xapilib 108, xnet 4, xonline 9, xacteng 7, crt 115. Of these, 12 d3d8, 25 dsound and 25
xapilib functions are called by all five games. These are the functions a host replacement must provide first.

**Inline Direct3D state leaks past the function boundary (LEAK).** A game can write Direct3D's state arrays and push
buffer directly instead of calling the library, so replacing the library at its function entries is not enough.

| Game | Verdict | Inline share of D3D sites |
|---|---|---|
| MechAssault | function boundary is enough | 0% |
| Robot Wars ED | no, barely | 7% |
| NHL Hitz 2003 | no | 21% |
| Phantom Crash | no | 26% |
| Deathrow | no | 40% |

Remedy: read the lazy render and texture state at draw time (needed by four games), and for Deathrow also read device fields
and point the push buffer at a discard buffer. No push-buffer decoder is needed on this evidence. The share counts static
sites, not run-time frequency.

**The D3D8LTCG gap (Deathrow).** Deathrow links `d3d8ltcg.lib`, whose members are compiler intermediate code, so none of its
Direct3D can be fingerprinted from a kit: 10.4% of its D3D section was recognised, against 90.5% for Phantom Crash. 116 of
the 117 recognised D3D8 functions are in the `D3D` section. XbSymbolDatabase names 99 D3D8LTCG functions; the PDB sets match
only 11 of them. Game code calls 5 register-convention clones and 14 unnamed D3D entries (138 call sites in 77 functions).

**How far a neighbour kit can be trusted.** `kit_library_diff.tsv` counts, for every library and every pair of consecutive
kits, functions identical, changed, added and removed. Recognition falls with build distance: Phantom Crash's D3D section is
90.5% recognised from 4627 and 26.7% from 5849. Between consecutive kits, `d3d8.lib` keeps 781 of 1,173 functions
identical from 4361 to 4627 and 840 of 1,195 from 4627 to 5344, but only 96 of 1,206 from 5344 to 5849 (1,105 changed).

## Xbox 360 (measured 2026-12-05)

Each game's kit build, link date and LTCG libraries (SDK_BUILDS; `games.tsv`):

| Game | Kit (XAPILIB) | Link date (UTC) | LTCG libraries |
|---|---|---|---|
| Kameo | 2099.9 (qfe mix 3, 6, 7, 9) | 2005-10-17 | D3D9LTCG, XAUDLTCG, X3DAUDL, XACTLTCG |
| Full Auto | 2417.0 | 2005-12-21 | D3D9LTCG, X3DAUDL, XACTLTCG |
| Viva Pinata | 3529.0 | 2006-10-21 | D3D9LTCG, XAUDLTCG, XUIRUNL, XUIRNDRL, X3DAUDL, XACTLTCG |
| Soulcalibur IV | 6534.1 (imports 6690) | 2008-06-30 | none |
| Too Human | 6995.1 | 2008-07-22 | D3D9LTCG, XAUDLTCG |
| Puzzle Quest 2 (XBLA) | 11164.0 | 2010-05-24 | none |
| Renegade Ops (XBLA) | 20764.0 (LIBCPMT and toolchain 11886) | 2011-09-05 | none |

Puzzle Quest 2 and Renegade Ops also list their compiler records (LINK, C1, C2: 10224 and 11886).

**The matcher's per-game numbers (ALL_GAMES; kit with the game's own build).**

| Game (kit) | Code bytes | Named (unique / by calls) | Ambiguous places | Code covered |
|---|---|---|---|---|
| Kameo (2099.11) | 6,486,196 | 4,088 (4,059 / 29) | 719 | 27.6% |
| Full Auto (2417.4) | 6,112,880 | 6,983 (6,847 / 136) | 1,733 | 53.0% |
| Viva Pinata (3529) | 6,288,324 | 3,535 (3,488 / 47) | 738 | 25.3% |
| Soulcalibur IV (6534.4) | 6,306,268 | 2,122 (2,085 / 37) | 709 | 10.6% |
| Puzzle Quest 2 (11164.3) | 9,732,980 | 12,300 (12,227 / 73) | 11,409 | 40.8% |
| Renegade Ops (20764.6), before the fix | 9,275,624 | 2,310 (2,285 / 25) | 1,049 | 8.3% |
| Prodigal (4929) | 8,718,784 | 6,001 (5,895 / 106) | 1,777 | 38.5% |
| Too Human (6995) | n.r. | 6,296 | n.r. | 22.7% |

Each run took 2 to 23 seconds. Per-library rows: `game_library_matches.tsv`.

**Version sensitivity (Too Human, 2026-12-05).** The kit's build matters a great deal.

| Kit used | Functions named | Share of code |
|---|---|---|
| 6995 (its own) | 6,296 | 22.7% |
| 7645 | 5,685 | 17.4% |
| 6534 | 1,183 | 0.9% |

The same holds between kits: `d3dx9.lib` keeps 4,422 of 9,425 functions identical from 6534.4 to 6995, but 9,136 of
9,425 from 6995 to 7645 (`kit_library_diff.tsv`).

**Accuracy check (Prodigal PDB, kit 4929).** 6,001 matches: 5,988 have a PDB entry and 5,984 agree (99.93%); 4 disagree (trivial
bodies where identical-code folding or an alias is likely); 9 fall at addresses the PDB lacks. The PDB holds 22,972
functions, 7,778 of them from SDK libraries; 5,968 were named at the right address: recall 76.7%. Libraries built without
link-time optimisation: 5,470 of 6,788 (80.6%). LTCG libraries, found through their plain twins: 498 of 990 (50%).

**Known gaps.**
- LTCG libraries (`*ltcg.lib`) cannot be fingerprinted. The matcher tries the plain build of the same library as a "twin";
  that measured 50% against 80.6% above.
- Library-selection gaps, found 2026-12-05 and fixed on branch `x360-libmatch` (commit 0734e068, not merged): Kameo has no file
  for XAPILIB in kit 2099.11; Renegade Ops lists LIBCPMT 11886 (no kit for that build) and LIBCMT 20764 (no file carries the
  name); Puzzle Quest 2 lists XAUDIO2 with no file; Viva Pinata's D3DX9 and XGRAPHC name only 43 and 24 functions of about
  9,300 and 11,700. Causes are in the re-run section below.
- The names are not yet wired into the translator's skip list.

**Re-run after the library-selection fix (2026-12-05; branch `x360-libmatch`, commit 0734e068, not merged).**

| Game | Named before | Named after | Share of code bytes after |
|---|---|---|---|
| Renegade Ops | 2,310 | 2,521 | 9.13% (was 8.32%) |
| Kameo | 4,088 | 4,088 | 27.64% |
| Full Auto | 6,983 | 6,983 | 53.02% |
| Viva Pinata | 3,535 | 3,535 | 25.32% |
| Soulcalibur IV | 2,122 | 2,122 | 10.59% |
| Puzzle Quest 2 | 12,300 | 12,300 | 40.83% |
| Prodigal | 6,001 | 6,001 | 38.51% |

Only Renegade Ops moved. `games.tsv` carries its new total (the unique and by-calls split and the per-library rows are not
re-recorded; the per-game reports are in the git-ignored `.work` run folders). The causes found:
- Renegade Ops: its C runtime files are stamped 11886 inside kit 20764.6, so no 11886 kit is needed.
- Kameo: its XAPILIB was already searched under another record, so nothing new was there to find.
- Viva Pinata: it links little D3DX9 or XGraphics. Kits 3424, 3529 and 4025 give the same result, so a different kit does not
  help.

**Later results (2026-12-05).** Branches named here are not merged.
- *Function-start census.* Checked against Prodigal's PDB: 91.6% of 22,972 true function starts were found before, 99.2%
  after the fixes on branch `x360-census-fix` (commit f750f769). Wrong starts fell from 106 to 0. Too Human's census rows
  went from 88,270 to 93,558.
- *Matcher in the pipeline.* The matcher is now wired into the 360 symbols stage on branch `x360-libmatch`. Too Human: 6,260
  functions named on the census starts, with identical verdicts on 330 functions. Both branches are being combined and
  proven before any merge.
- *LTCG measured on Prodigal* (a plain-library twin against the same-named function in the game):

| Library | Functions | Identical after masking | Nearly identical | Restructured | No counterpart |
|---|---|---|---|---|---|
| d3d9ltcg | 579 | 428 | 12 | 138 | 1 |
| xaudioltcg | 411 | 228 | 38 | 127 | 18 |

  A second pass that compares function shape reached 96.6% precision (97.9% with an extra rule) at about 20% recall. It is
  not enabled: the bar is 98% and it was tuned on one game.
- *Original Xbox translator.* A first slice exists on branch `xbox-x86` (design in `docs/XBOX_X86_TARGET.md` there). On ATV3
  Lawless it translated 3,854 of 7,043 functions, 3,008 were judged and none failed, with a caveat that the judge is weak
  there.

## What we hold

Kits (folder under the Phangrade folder; every library, size and hash: `kit_libraries.tsv`; per kit: `kits.tsv`):

| Console | Kits |
|---|---|
| Original Xbox (`Tools/Xbox/XDK-tools/<build>`) | 4361, 4627, 5344, 5849 |
| Xbox 360 (`Tools/Xbox360/XDK-tools/<build>`) | 2099.11, 2417.4, 2638, 2920, 3215.1, 3424, 3529, 4025, 4314, 4929, 6534.4, 6995, 7645, 11164.3, 20353, 20764.6 |

Prototypes and sets with symbol files (`symbol_sources.tsv`):

| Name | Console | Kit | What it is good for |
|---|---|---|---|
| ATV3 Lawless | Xbox | 5849 | PDB and map for an exact-kit accuracy check |
| FIFA Soccer 2003 prototype | Xbox | 4721 | map of an optimised build: substitute signatures for 4721 |
| Prodigal | 360 | 4929 | PDB for the 360 accuracy check and LTCG examples |
| Kelly Slater's Pro Surfer, Halo, Gauntlet | Xbox | 4627, 3911, 4242 | older PDB sets (`XBOX_BUILD_VERSIONS.md`, Sets) |

**Still missing.** Original Xbox kits 4531, 4831 and 4928 (4721's names are partly covered by the FIFA map; the other kits
neighbour them). Xbox 360 kit 11886 is not needed after all (Renegade Ops' runtime files sit inside kit 20764.6). Original Xbox kits 5788 (Sphinx), 5558 (Wrath Unleashed) and 5233 debug (Xyanide) are not held; their maps were read instead.

### Eight more original Xbox games (measured 2026-12-05)

Eight games were read for kit build and symbol files, by streaming the discs and keeping only the byte ranges wanted; a map
buried in a game archive was carved out by pattern. Per-game rows: `games.tsv` and `symbol_sources.tsv`.

| Game | Build | Symbol files | Matches its XBE |
|---|---|---|---|
| Xyanide (2003 prototype) | 5233 debug | map and PDB, with the executable | library sections only |
| Miami Vice | 5849 | map inside `Data1.AIF` | fully |
| The Red Star (prototype) | 5849 | map | fully |
| Sphinx | 5788 | map | fully |
| Wrath Unleashed | 5558 | map | fully |
| Predator: Concrete Jungle | 5849 | map | fully |
| X-Men: The Official Game | 5849 | map inside a `.ZPK` archive | no: it is for a different program, so it was not used |
| Crusty Demons | 5849 | map, PDB, executable | library sections only |

For Xyanide and Crusty Demons the map was linked hours before the XBE (incremental links), so the game code does not line up,
but the library sections do (equal lengths), and only those were used. Seven maps (all but X-Men) were added to the five
existing sources.

**Gain, sites per game with all sources added** (new sites, which library):

| Game | Five existing | With all seven | New | By library |
|---|---|---|---|---|
| Deathrow | 1,949 | 1,970 | 21 | d3d8 2, xgraphics 19 |
| NHL Hitz 2003 | 2,857 | 2,879 | 22 | dsound 1, xapilib 1, xgraphics 20 |
| Phantom Crash | 1,613 | 1,633 | 20 | d3d8 1, xgraphics 19 |
| MechAssault | 2,789 | 2,810 | 21 | xgraphics 20, xonline 1 |
| Robot Wars ED | 1,400 | 1,415 | 15 | d3d8 1, dsound 8, xgraphics 6 |

Nearly all of it comes from Xyanide alone (+14 to +21 per game): its 5233 debug libraries are the only copy of those
xgraphics objects. Each of the other six adds at most 2 sites on its own and none on top of the rest. Where a new source and
the existing ones name the same address differently, the differences are mostly decoration or a renamed function between
builds (for example `MedianOf3` against `medianof3`).

**D3D8LTCG.** No archive links it: none of the eight XBEs has a D3D8LTCG record and no map holds such an object, so these
sources name no D3D8LTCG function and none is found in Deathrow. The Deathrow gap stays open.

**Conclusion.** More original Xbox kits or map-bearing games are unlikely to add much: seven maps added about 20 sites per
game, and six of them nothing. The open gap is link-time-optimised graphics code (D3D8LTCG on the Xbox, D3D9LTCG and
XAUDLTCG on the 360).

## The data files

| File | One row per | Rows |
|---|---|---|
| `kits.tsv` | kit | 20 |
| `kit_libraries.tsv` | `.lib` file in each kit: size, SHA-1, version stamp, members, functions, fingerprintable functions, code bytes, variant, identical copy in another kit | 1,881 |
| `kit_library_diff.tsv` | library and consecutive kit pair: functions identical, changed, added, removed | 1,382 |
| `games.tsv` | game: libraries, kit, link date, import versions, matcher result | 25 |
| `symbol_sources.tsv` | prototype or symbol set: files, kit, per-library function counts, use | 19 |
| `game_library_matches.tsv` | game, library and kit: functions matched unique, by calls, ambiguous | 637 |

## Rules for using this material

- Kits and prototypes are untrusted data. They are parsed, never run.
- Fingerprints derived from Microsoft's libraries stay out of git. So do library function names beyond the counts here.
- Names and facts only. No copied code.
- Archive.org items are named by identifier only; we do not link direct downloads. Agents do not download.

## Open questions and next steps

- **A method for LTCG libraries.** Their `.lib` holds compiler intermediate code, not machine code. A PDB from a game that
  links them (Prodigal) shows what the code looks like after the game's own link; whether that can become fingerprints is
  not tried.
- **Wire the names into the pipeline.** The 360 matcher is wired into the symbols stage on branch `x360-libmatch` (`tools/libmatch.py`, `xdklib.py`,
  `xdkfp.py` under `targets/xbox360_ppc/tools`); it is not merged (combined with `x360-census-fix` and being proven first). Its names are not yet in the translator's skip list.
- **An x86 translator.** The original Xbox numbers here are measurements only. A first slice exists on the unmerged branch
  `xbox-x86`; using the names needs it to mature.
- **LTCG graphics code is the open gap on both consoles.** The shape-based second pass (96.6% precision) stays off until it
  reaches the 98% bar on more than one game.
- Merge `x360-libmatch` and `x360-census-fix` once combined and proven.
