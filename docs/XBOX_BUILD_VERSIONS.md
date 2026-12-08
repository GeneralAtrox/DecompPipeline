# Original Xbox symbol sets: where to find which versions

A lookup table of the 5 original Xbox development symbol sets we hold (PDB, MAP and debug executable sets: Halo three times, Gauntlet Dark Legacy, Kelly Slater's Pro Surfer), so you can find the sets that match your game's XDK build and middleware, and that hold the data you need. Made with `targets/gamecube_ppc/tools/symbol_inventory.py --console xbox` (readers in `tools/symset_xbox.py`, table writer in `tools/symset_consoles.py`) on 2026-11-19. Below the table is an **Our ports** section: the retail build of every Xbox game we port, with where each fact came from.

**What this is made from.** Only facts read from the contents of the files: the library version records in each XBE header, the PDB and MAP contents, PE (Rich) header tool builds, library and object names, symbol counts, and middleware strings. Nothing is taken from file names except the set's own name. A field that could not be read says "not known" or "n/r". **It contains no symbol files, no name lists and no game code, and nothing from an XBE certificate except the title ID and version** (the signing and LAN keys are never read). The same facts are published as `XBOX_SYMBOL_SETS.csv` and `XBOX_SYMBOL_SETS.json` (stable field names, one row per set).

**The numbers.** 5 sets; 5 give an XDK build (read from XBE library records), 4 give function names (3 PDBs: Halo 2001-01-14, Gauntlet, Kelly Slater; and the Halo 2001-09-25 MAPs, 10,884 names without sizes), and the 3 PDBs carry sizes, types, locals and line numbers. Two PDBs (Halo 2001-01-14, Kelly Slater) match the executable in their folder by build id; Gauntlet's does not (see the notes after the table).

## How to use it

1. Read your game's XDK build from its `default.xbe` (next section): the build number of the `XAPILIB` record is the XDK build.
2. Find that number in "By XDK build" at the end. Sets on the same number link the same XDK libraries; the "Other XDK libs" column shows libraries stamped with a different number (Halo links Direct3D 3925 or 3948 against XAPILIB 3911).
3. In the table check what each set can give: **Fn names**, **Sizes** (the PDB gives a size per procedure; the MAPs do not), **Code** (the set holds the executable the symbols describe: `build id` means the PDB's id is found in it), **Lib/obj**, **SDK fns**, **CRT**, **Data**, **Debug**.
4. For middleware use the index at the end. A library name such as `binkxbox.lib` counts as a middleware hit; so does a version string in the image.

## Reading your own game's XDK build (no tool needed)

Every XBE header lists the XDK libraries the game was linked with, as 16-byte records. Read the count at `0x160` and the table address at `0x164` (addresses are virtual: subtract the base address stored at `0x104` to get a file offset). Each record is an 8-byte name, then major, minor and build as three 16-bit values, then a 16-bit flags word (the low 13 bits are the QFE number; `0x8000` marks a debug library):

```
XAPILIB  1.0.3911  QFE 1      D3D8  1.0.3925  QFE 1      DSOUND  1.0.3936  QFE 1
```

- `XAPILIB`, `XBOXKRNL`, `LIBC`/`LIBCMT` are the base libraries: their build number is the XDK build. Others (D3D8, D3DX8, DSOUND, XNET, WMVDEC, XGRAPHC, ...) can be newer when a game picked up a later fix for one library.
- The link time is at `0x114` (seconds since 1970), the debug path of the `.exe` at `0x14C`. A game with a PDB has an `NB10` record (the PDB's time stamp and age) in its PE or XBE: a PDB belongs to an executable when both match.
- The compiler is not stated in an XBE. A PE `.exe` carries a "Rich" header with the Microsoft tool builds (compilers, assembler, linker); a PDB's compile records here name only the assembler.

## Example

Your `default.xbe` lists `XAPILIB 3911` and `D3D8 3925`.
- **Same build:** "By XDK build" lists the three Halo sets at 3911 and the 2001-09-25 MAP set; the debug executables set (2001-10-12) carries no symbols but is the same XDK.
- **Nearest builds either side:** 4242 (Gauntlet Dark Legacy) and 4627 (Kelly Slater), both PDB sets with sizes, types and line numbers. Check them next: they are later, and every library in them carries the same build number.
- **Middleware:** if your game uses Bink (`binkxbox.lib`), the index lists the four sets that link it.

## Columns and legend

- **Set**, **Has** (file types, with a count when there is more than one), **Title ID** (from the XBE certificate).
- **XDK build (link date):** the `XAPILIB` build number and the XBE's link date. **Other XDK libs:** libraries whose build differs, with the number.
- **Compiler:** from a PE Rich header when the set holds an `.exe` (build number of the compiler products, number of objects, linker version), and the assembler the PDB names (MASM 6.15.8803). Where only a PDB is held the C/C++ compiler is not named in it: "not known".
- **Middleware:** library names and strings read from the images (a version where the string has one).
- **Fn names** `yes N`: N distinct function names (from the PDB's procedure records, or the MAP's function-marked entries). **Sizes:** yes when the symbols carry a size (a PDB procedure record); an MSVC link map gives only addresses, so it reads no.
- **Code:** `build id` the set holds the executable the PDB describes (its `NB10` time stamp and age are found in it); `same folder` a MAP and its XBE sit together (no build id proof); `no` nothing in the set to match against. **Lib/obj:** `lib+obj` the symbols say which library and which object each function came from.
- **SDK fns:** functions from the XDK libraries (xapilib, d3d8, d3dx8, dsound, xnet, xboxkrnl, xgraphics, xmv, wmvdec and so on). **CRT:** functions from the C/C++ runtime libraries (libc, libcmt, libcpmt, oldnames). **Data:** data symbols named. **Debug:** type records, local-variable records and the number of modules with line numbers. A MAP-only set reads `n/r` for the fields that need a PDB.

## Sets

<!-- sets -->
| Set | Has | Title ID | XDK build (link date) | Other XDK libs | Compiler | Middleware | Fn names | Sizes | Code | Lib/obj | SDK fns | CRT | Data | Debug |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Halo_2001-01-14_PDB | exe pdb xbe | 4D530004 | 3911 (2002-01-14) | D3D8 3948; DSOUND 3936; DSOUNDH 3937 | Rich header: build 9254 (706 objs), linker 7.00; MASM 6.15.8803 | bink; zlib | yes 2,854 | yes | build id | lib+obj | yes 1,947 | yes 897 | yes 105 | types 11,659, locals 7,039, lines in 284 of 833 modules |
| Halo_2001-09-25_MAP | exe mapx2 xbex2 | 4D530004 | 3911 (2001-09-25) | D3D8 3925; DSOUND 3936; DSOUNDH 3937 | Rich header: build 9254 (705 objs), linker 7.00 | bink; zlib | yes 10,884 | no | same folder | lib+obj | n/r | n/r | n/r | no |
| Halo_2276_2001-10-12_debug_executables | txt xbex3 | 4D530004 | 3911 (2001-10-12) | D3D8 3925; DSOUND 3936; DSOUNDH 3937 | not known | bink; zlib | no | no | no | no | n/r | n/r | n/r | no |
| GauntletDarkLegacy_2002-03-25_PDB | pdb xbe | 4D57000E | 4242 (2002-03-22) | none | MASM 6.15.8803; C/C++ compiler not named in the PDB | zlib | yes 6,992 | yes | no | lib+obj | yes 1,924 | yes 830 | yes 1,422 | types 21,836, locals 19,093, lines in 433 of 499 modules |
| KellySlaterProSurfer_beta_2002-07-14_PDB | pdb xbe | 027A27C2 | 4627 (2002-07-14) | none | MASM 6.15.8803; C/C++ compiler not named in the PDB | bink; ngl_xbox lib; nsl_xbox lib; nvl_xbox lib | yes 10,612 | yes | build id | lib+obj | yes 1,433 | yes 632 | yes 1,354 | types 65,166, locals 21,955, lines in 299 of 404 modules |
<!-- /sets -->

Notes on single sets, read from the files:
- **Halo 2001-01-14:** the set's folder name says 2001-01-14, but the XBE's link date and the PDB's time stamp both read 2002-01-14; the PDB's build id is found in both `cachebeta.exe` and `cachebeta.xbe`.
- **Gauntlet Dark Legacy:** `shell3D.pdb` (linked 2002-03-23) does not carry the build id of the `Default.xbe` (linked 2002-03-22) in the folder; both name `shell3D.exe`. It is a neighbouring link of the same program, not the PDB of that XBE.
- **Halo 2001-09-25 and 2001-10-12:** XDK builds are read from `cache.xbe`/`cachebeta.xbe` (and `final.xbe`); the 2001-10-12 set holds only executables (no maps), so it reads no symbols.
- **Other folders in the same reference folder** (not Xbox sets, not in the table): two GameCube NHL Hitz 2003 ELFs (USA and Europe) with function names and sizes (about 6,750), object names, no SDK build string (the older `Dolphin OS $Revision: 54 $` only) and no DWARF, which belong in the GameCube table's family; one PS2 NHL Hitz Pro set (a 25 MB ELF and an ELF.MAP) not surveyed here.

## Indexes

<!-- indexes -->

### By XDK build (XAPILIB build number)

| Key | Sets |
|---|---|
| XAPILIB 3911 | Halo_2001-01-14_PDB; Halo_2001-09-25_MAP; Halo_2276_2001-10-12_debug_executables |
| XAPILIB 4242 | GauntletDarkLegacy_2002-03-25_PDB |
| XAPILIB 4627 | KellySlaterProSurfer_beta_2002-07-14_PDB |

### By middleware

| Key | Sets |
|---|---|
| bink | Halo_2001-01-14_PDB; Halo_2001-09-25_MAP; Halo_2276_2001-10-12_debug_executables; KellySlaterProSurfer_beta_2002-07-14_PDB |
| ngl_xbox lib | KellySlaterProSurfer_beta_2002-07-14_PDB |
| nsl_xbox lib | KellySlaterProSurfer_beta_2002-07-14_PDB |
| nvl_xbox lib | KellySlaterProSurfer_beta_2002-07-14_PDB |
| zlib | GauntletDarkLegacy_2002-03-25_PDB; Halo_2001-01-14_PDB; Halo_2001-09-25_MAP; Halo_2276_2001-10-12_debug_executables |
<!-- /indexes -->

## Where XDK releases and symbol-bearing builds can be found

Hand-kept (not generated). Checked 2026-12-05 by reading listings and documentation pages only; nothing here was
downloaded by an agent. The user fetches files himself; agents do not download from these sites.

### What we hold

- XDK libraries and headers for builds **4361**, **4627**, **5344** and **5849**: `Tools/Xbox/XDK-tools/<build>` in the Phangrade folder (main laptop; a copy of 4627 and 5849 on laptop2 under the same folder on its D: drive). MAGNUS has none. 4627 and 5849 also carry Function ID databases. Every library, size, hash and version stamp: `docs/references/xdk/kit_libraries.tsv`; what changed between kits: `kit_library_diff.tsv`; per kit: `kits.tsv` (see `docs/XDK_LIBRARY_MATCHING.md`).
- The 5344 kit's `symbols` folder has one folder per build from 3944 to 5233 and `Latest`. They hold only the console's debug service `xbdm.pdb` (and `xboxkrnl.pdb` in `3944`, `4039` and `Latest`): kernel and system symbols, no library code.
- Prototypes with symbol files: ATV3 Lawless (PDB and map, kit 5849) and the FIFA Soccer 2003 prototype (maps, kit 4721): `docs/references/xdk/symbol_sources.tsv`. Prodigal (Xbox 360, PDB) is listed there too.
- Eight more games read for symbol files (2026-12-05): maps in `Integrations/Xbox/<Game>/symbols` for Xyanide (5233 debug, with PDB), Miami Vice, The Red Star, Sphinx (5788), Wrath Unleashed (5558), Predator: Concrete Jungle and Crusty Demons (with PDB); X-Men's embedded map is for another program and was not used. Together they add about 20 recognised sites per game, nearly all from Xyanide: `docs/XDK_LIBRARY_MATCHING.md`.
- The toolkit and a built XbSymbolDatabase CLI: `Tools/Xbox/xbox-re-tools` in the Phangrade folder (the Phantom Crash docs still name an older folder for it).
- Our five games need **4531** (NHL Hitz 2003), **4721** (Deathrow, Phantom Crash), **4831** (MechAssault), **4928** (Robot Wars). None is held; the nearest held kits are 4361, 4627 and 5344, and measured recognition with them is in `docs/XDK_LIBRARY_MATCHING.md`.

### The archive.org item `xbox-sdks` (https://archive.org/download/xbox-sdks)

Its own description: "A collection of (mostly) all the publicly released Xbox XDK files", "still far from complete and
missing many releases". "(stripped)" means the installer's signature was removed. No licence is stated. All 24 archives
are original Xbox; it has no Xbox 360 SDK.

| Date | Build | File | Size | Note for us |
|---|---|---|---|---|
| 2000-06 | Alpha 0526 | `2000-06 - Alpha '0526' - RecoveryBIN+CUE.7z` | 710 MB | too early |
| 2000-10 | Alpha 2 | `2000-10 - 'Alpha_2' - RecoveryISO, SDK-BIN+CUE.7z` | 724 MB | too early |
| 2000-12 | 3146.3 | `2000-12 - 3146.3 - RecoveryISO.7z` | 1.4 MB | recovery only |
| 2001-02 | 3223.1 | `2001-02 - 3223.1 - RecoveryISO, SDK.7z` | 142 MB | too early |
| 2001-04 | 3424 | `2001-04 - 3424 - RecoveryISO, SDK.7z` | 448 MB | too early |
| 2001-05 | 3521.1 | `2001-05 - 3521.1 - RecoveryISO, SDK.7z` | 283 MB | too early |
| 2001-07 | 3729 | `2001-07 - 3729 - RecoveryISO, SDK.7z` | 547 MB | too early |
| 2001-08 | 3823.1 beta | `2001-08 - 3823.1 beta - RecoveryISO, SDK.7z` | 486 MB | near Halo's 3911 |
| 2001-08 | 3911.1 | `2001-08 - 3911.1 (alt) - RecoveryISO, SDK-ISO.7z` | 488 MB | Halo CE and launch games |
| 2001-08 | 3911.1 | `2001-08 - 3911.1 - RecoveryISO.7z` | 79 MB | recovery only |
| 2002-03 | 4361 | `2002-03 - 4361 - SDK.7z` | 155 MB | **wanted**: nearest below 4531 |
| 2002-03 | 4361.1 | `2002-03 - 4361.1 - RecoveryBIN+CUE.7z` | 100 MB | recovery only |
| 2002-06 | 4627 | `2002-06 - 4627 - Dash files, SDK.7z` | 244 MB | held |
| 2002-10 | 5028 | `2002-10 - 5028 - RecoveryBIN+CUE.7z` | 111 MB | recovery only; libraries not expected (unchecked) |
| 2003-02 | 5344 | `2003-02 - 5344 - Extracted SDK.7z` | 284 MB | **wanted**: nearest full SDK above 4928 |
| 2003-04 | 5455 | `2003-04 - 5455 - RecoveryBIN+CUE.7z` | 172 MB | recovery only |
| 2003-06 | 5558 | `2003-06 - 5558 - RecoveryISO+EXE, SDK (stripped).7z` | 685 MB | later than our games |
| 2003-06 | 5558.2 | `2003-06 - 5558.2 - SDK.7z` | 361 MB | later than our games |
| 2003-08 | 5659 | `2003-08 - 5659 - RecoveryISO, SDK (stripped).7z` | 572 MB | later than our games |
| 2003-11 | 5788 | `2003-11 - 5788, RecoveryISO+EXE, SDK (stripped).7z` | 753 MB | later than our games |
| 2003-12 | 5849 | `2003-12 - 5849 - RecoveryISO+EXE, SDK (stripped).7z` | 755 MB | held (as 5849.17) |
| 2004-02 | 5933 | `2004-02 - 5933 - RecoveryEXE, SDK (stripped).7z` | 577 MB | an unofficial build, older than 5849.6 |
| 2005-02 | 5849.6, 5849.15 | `2005-02 - 5849.6, 5849.15 - RecoveryISO+EXE, SDK (stripped).7z` | 785 MB | near held |
| 2005-03 | 5849.6, 5849.17 | `2005-03 - 5849.6, 5849.17 - RecoveryEXE, SDK.7z` | 551 MB | held |

Not in the item: 4039, 4134, 4242, 4400, 4432, 4531, 4721, 4831, 4928.

Measured 2026-12-05 (`.work/xdklibs/XDK_LIBS.md`): recognition falls quickly with build distance (Phantom Crash D3D
section 91% from 4627, 27% from 5849), so the exact builds, then 4361 and 5344, are the ones worth having.

### Release names of the builds we need (original Xbox)

From a community version list (codeasm.com "Kernel_Dash_versions", page v2.8 of September 2020, and an older text copy
the user supplied 2026-12-05). It gives names and dates only: no installer file names for these builds. It cites an
official "Release History" table for the hotfix builds. Dates are month/day/year as that list writes them.

| Build | Date | Release name | The list's note on files |
|---|---|---|---|
| 4361 | 02/28/2002 | March 2002 XDK | SDK held by the list's author |
| 4432 | 03/29/2002 | April 2002 XDK | |
| **4531** | 04/28/2002 | **May 2002 XDK** | none (NHL Hitz 2003) |
| 4627.1 | 06/05/2002 | June 2002 XDK | held by us |
| **4721** | 06/26/2002 | **July 2002 XDK** | none (Deathrow, Phantom Crash) |
| **4831** | 07/31/2002 | **August 2002 XDK** | none; hotfix builds 4831.5, .6, .8, .9 (to 10/18/2002) (MechAssault) |
| **4928** | 08/28/2002 | **September 2002 XDK** | "parts"; hotfix builds 4928.2, .3, .4, .7 (Robot Wars) |
| 5028 | 10/04/2002 | October 2002 XDK | hotfix 5028.3, 5028.4 |
| 5120.1 | 10/31/2002 | November 2002 XDK | |
| 5233.1 | 12/12/2002 | December 2002 XDK | |
| 5344.1 | 02/04/2003 | February 2003 XDK | |

A hotfix build ("... XDK with Integrated Hotfixes", for example 4831.9) is as good as the base build for library
matching: check the build number inside each `.lib`.

### Xbox 360 XDK installers the same list names

SDK installer file names it lists: `XDKSetupXenon6274.exe`, `XDKSetupXenon6534.exe`, `XDKSetupXenon7645.1`,
`XDKSetupXenon8276.exe`, `XDKSetupXenon9328.9.exe`, `XDKSetupXenon11164.1`, `XDKSetupXenon11164.3.exe`,
`XDKSetupXenon11427`, `XDKSetupXenon11511`, `XDKSetupXenon11626`, `XDKSetupXenon20871.2.exe`,
`XDKSetupXenon21076.11.exe`. Files named `XDKRecoveryXenon...` and `..._Xenon_Recovery.iso` are console recoveries,
not the SDK; the list warns that one leaked `9328.9` recovery ISO was tampered with. We hold no Xbox 360 XDK
libraries (unchecked beyond the three machines' project and tool folders).

Which would match our Xbox 360 games: Puzzle Quest 2 links SDK 11164 (read from its XEX), so `XDKSetupXenon11164.x`
is an exact match; Too Human is near 6995, between 6534 and 7645. The other five games' SDK builds are to be read from
their XEX headers before anything is looked for.

### Where Xbox 360 XDK installers are catalogued (listings read 2026-12-05; nothing downloaded)

Only `XDKSetupXenon<build>.exe` is the PC-side kit with the `lib` folder. `XDKRecoveryXenon*.exe`, `*_Xenon_Recovery.iso`
and `*_Xenon_Recovery_with_Symbols.rar` are console system software: not needed for library signatures.

| archive.org item | Size | XDKSetup installers it lists |
|---|---|---|
| `xbox-360-xenon-recovery-xdk-setup` ("Xbox 360 Development - Recovery and XDK Collection", 76 files) | 33 GB | 6132.2, 6274, 6534.4, 7645, 7776, 7978, 7978.3, 8276, 9328, 9328.9, 11164.3, 11511, 11626, 11775, 11775.3, 20209, 20209.3, 20353. Recovery only: 5426, 5632.5, 7776.1, 9328.5, 11626.1, 11775.1, 20353.2 |
| `xdkcollection` ("Xbox 360 XDK Collection", about 275 files) | 124 GB | 2099.11, 2135.2, 2417.4, 2571.2, 2638, 2732, 2920, 3215.1, 3424, 4025, 4314, 4802, 4929 (.1, .7), 5426, 5632, 6132, 6274, 6534, 6534.4, 6995, 7645, 7645.1, 7776, 7978, 11164.3, 11511, 11626, 20871.2, 21076.11. Recovery only: 11164.1 |
| `xenon-sdks` ("Xenon (Xbox 360 alpha) SDK collection") | n.r. | 7z bundles of recovery plus SDK: 431, 530, 634, 1141, 1242, 1332, 1434, 1529, 1538, 1640, 1838, 1873 (615 recovery only) |
| `xdksetup-xenon-21256.17`, `xbox-360-sdk-21256.3` | n.r. | seen in search results, not opened |

Not catalogued anywhere found: 1861, 1888 (a bootloader folder only), 2241, 21173, 21250.
Original Xbox 4531, 4721, 4831 and 4928 (and their hotfix builds), 4432, 5120 and 5233 were searched for by release
name and not found on archive.org, Hidden Palace, RetroReversing, BetaArchive or ObscureGamers. XbSymbolDatabase's
source tables mention 4531, so its authors held those libraries; the libraries themselves are not published.

### Builds documented to contain symbols (not held unless marked)

| Game | Platform | Build | Symbols the page states | Documented at | Note |
|---|---|---|---|---|---|
| Prodigal | Xbox 360 | 2007-05-31 debug prototype | PDB beside the .exe | Hidden Palace | Pseudo Interactive (Full Auto's studio): **wanted** |
| Divided City | Xbox 360 | 2007-06-01 A prototype | PDB beside the .exe | Hidden Palace | same studio |
| Dance Central 3 | Xbox 360 | 2012-09-16 debug | linker map (names in `docs/references/dc3`) | rjkiv/dc3-decomp (CC0) | program not held; 2012 XDK |
| Fight Night Champion | Xbox 360 | 2010-05-18 | PDB and map per xex (search summary only) | Hidden Palace | later than our games |
| Hitman: Absolution | Xbox 360 | 2012-06-12 | map and PDB per xex (search summary only) | Hidden Palace | later than our games |
| ATV: Quad Power Racing 3 "Lawless" | Xbox | beta | Default.pdb, Default.map | Retro Reversing, "Xbox game debug symbols" | XDK not stated; late 2002: **wanted** |
| Buffy the Vampire Slayer | Xbox | not stated | final.map | Retro Reversing | mid 2002 |
| Xyanide | Xbox | not stated | several PDBs; map dated 2003-05-07 | Retro Reversing | |
| Crusty Demons | Xbox | not stated | Crusty.pdb, Crusty.map | Retro Reversing | 2006, near held 5849 |
| Gauntlet Dark Legacy | Xbox | 2002-03 | shell3D.pdb | Retro Reversing | held (see Sets) |
| Miami Vice, Predator Concrete Jungle, Sphinx and the Cursed Mummy, The Red Star, Wrath Unleashed, X-Men The Official Game | Xbox | not stated | map files | Retro Reversing | versions unchecked |

No symbol-bearing build is documented for Too Human, Kameo, Viva Pinata, Full Auto, Soulcalibur IV, Puzzle Quest 2,
Renegade Ops, Deathrow, MechAssault, NHL Hitz 2003, Phantom Crash (its 2002-09-28 prototype lists none) or Robot Wars.
The Cutting Room Floor's symbol categories were not read: that site serves text meant to deter AI agents, so a person
has to check it.

## Our ports

<!-- ports -->
Retail builds of the games we port (paths are under `C:/Projects/Phangrade`). **Source** names where each fact was read: a project's own docs, or a header or string read of the game's executable on our disk. "n.r." means not recorded anywhere we looked; no value is guessed. Nothing here is copied from a disc: only version numbers, build dates and library names.

| Game | Retail build | SDK build | Compiler | Middleware | Source |
|---|---|---|---|---|---|
| Deathrow | Europe disc; XBE linked 2002-09-08, debug path name `BlitzFinal.exe` | XDK 4721 (XAPILIB, D3DX8, XGRAPHC, DSOUND, XNETS, LIBCMT, D3D8LTCG, WMVDEC, XBOXKRNL) | n.r. (`d3d8ltcg.lib` is the link-time-code-generation build of Direct3D) | WMV and WMA decoders from the XDK; no third-party name found | `Integrations/Xbox/Deathrow/docs/GHIDRA_TOOLING.md` (the XBE links XDK 4721); XBE header read of `Integrations/Xbox/Deathrow/artifacts/europe/files/default.xbe` |
| NHL Hitz 2003 | Europe disc; title ID 4D57000B, XBE linked 2002-07-31 | XDK 4531 (XAPILIB, D3D8, D3DX8, XGRAPHC, DSOUND, XBOXKRNL, LIBCMT) | n.r. | WMADEC and a DOLBY section; no third-party name found | XBE header read of `Integrations/Xbox/NHL Hitz 2003/artifacts/europe/files/default.xbe`; `Integrations/Xbox/LOCATIONS.md` |
| Phantom Crash | Europe disc; title ID 504C0001, version 4, XBE linked 2002-10-16, release build with no PDB | XDK 4721 (XAPILIB, D3D8, D3DX8, XGRAPHC, DSOUND, XBOXKRNL, LIBCMT) | n.r. | CRI ADX and Sofdec for Xbox (ADXT 8.11, MWSFD 2.16, SFD 1.802, built July 2002), IJG libjpeg, libpng, zlib, a DOLBY section | `Integrations/Xbox/PhantomCrash/docs/EUROPE_BASELINE.md`; XBE header read of its `default.xbe` |
| MechAssault | `MechAssault.xiso.iso`; XBE linked 2002-10-13, title ID 4D530017; region and version n.r. | XDK 4831 (XBOXKRNL, XAPILIB, XONLINES, LIBCMT, XVOICE, D3D8, D3DX8, XGRAPHC, DSOUND, LIBCPMT) | n.r. | Bink (RAD Game Tools 1994-2002 string), WMADEC | XBE read from inside `Integrations/Xbox/MechAssault/MechAssault.xiso.iso`; `Integrations/Xbox/LOCATIONS.md` |
| Jet Set Radio Future | USA, title ID 5345000A, XBE linked 2002-01-28 | XDK 4134 (XAPILIB, D3D8, DSOUND, LIBCMT, LIBCPMT, XGRAPHC, XBOXKRNL) | n.r. | CRI ADX (ADXT/XB 7.49, built Dec 10 2001), a DOLBY section | XBE header read of the `default.xbe` in `Research/Xbox/JSRFRecomp-windows-x64-2026.10.26.2/data/discs/`; `Integrations/Xbox/LOCATIONS.md` |
| Halo CE (OpenCE) | USA Rev 2, build 01.10.12.2276 | XAPILIB 3911, D3D8 3925, DSOUND 3936 | Rich header: compiler build 9254, linker 7.00, MASM 6.15.8803 (from the matching debug `.exe` in the 2001-09-25 set above) | Bink, zlib 1.1.3 (in the table above) | `Integrations/Xbox/LOCATIONS.md`; this document's Halo rows |

No Xbox game's compiler version is written in a retail XBE; only a PE `.exe` with a Rich header (the Halo debug builds) gives one. What would give it for the others: the runtime library's object strings inside `.text`.

<!-- /ports -->
