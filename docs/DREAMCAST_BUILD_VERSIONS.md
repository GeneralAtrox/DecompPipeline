# Dreamcast symbol sets: where to find which versions

A lookup table of the 7 Dreamcast development symbol sets we hold (ELF files with DWARF 1, Hitachi, GNU and CodeWarrior link maps, `.sym` files, and one Windows CE executable), so you can find the sets that match your game's Sega SDK build and middleware, and that hold the data you need. Made with `targets/gamecube_ppc/tools/symbol_inventory.py --console dreamcast` (readers in `tools/symset_sega.py`, table writer in `tools/symset_consoles.py`) on 2026-11-19. Below the table is an **Our ports** section: the retail build of every Dreamcast game we port, with where each fact came from.

**What this is made from.** Only facts read from the contents of the files: the library build stamps in the binaries, compiler and linker strings, the link-map kind, library and object names, symbol counts and section names. Nothing is taken from file names except the set's own name (which carries its date). A field that could not be read says "not known". **It contains no symbol files, no name lists and no game code.** The same facts are published as `DREAMCAST_SYMBOL_SETS.csv` and `DREAMCAST_SYMBOL_SETS.json` (stable field names, one row per set).

**The numbers.** 7 sets (the reference folder holds 7 set folders and 2 note files; the brief said 9). 6 carry Sega SDK stamps (Shinobi in all 6, KAMUI/KAMUI 2 in 5, Ninja or Nindows in 2); the seventh is a Windows CE executable (Heroes of Might and Magic III) with no Sega library stamps. 6 sets have function names (from a map, a `.sym` file or an ELF symbol table); 4 carry DWARF 1 with line numbers. The Shinobi builds seen are 1.42 (Apr 1999), 1.43 (Jul 1999) and 1.62 / 1.62zr (Aug 1999).

## How to use it

1. Read your game's Sega library stamps from its `1ST_READ.BIN` (next section). Note the Shinobi version and KAMUI (or KAMUI 2) version.
2. Find those versions in "By SDK library and version" at the end. Sets on the same Shinobi build link the same system library; then look at the nearest builds on either side.
3. In the table check what each set can give: **Fn names**, **Sizes** (an ELF symbol table gives a size per function; the maps and `.sym` files do not), **Data**, **DWARF**, **Lines**.
4. For middleware (CRI ADX and Sofdec, Dolby, Bink, Miles) use the middleware index.
5. The set's folder name is in the **Set** column exactly as it is named.

## Reading your own game's SDK build (no tool needed)

The Sega libraries stamp their name, version and build date into the executable as text. Search `1ST_READ.BIN` (or an `.elf`) with `strings` or a hex editor for `Ver` and `Build:`:

```
Shinobi Ver 1.62 Build:Aug 30 1999 ...          (system library)
KAMUI Ver 1.11 Build:...                          (graphics library; KAMUI 2 prints its own form)
Ninja Ver ...  /  Nindows Ver ...                 (Ninja model library; Nindows is its Windows CE flavour)
```

- Each library has its own stamp: `<Name> Ver <version> Build:<Mon> <D> <YYYY> <HH:MM:SS>`. Libraries are built at different times, so the dates differ within one game; the Shinobi stamp is the best single key.
- Other Sega libraries (`sy*`, `pd*`, `kd*`) and CRI's ADX, Sofdec and LSC libraries stamp themselves the same way; the table counts them in "Other libs" and the JSON lists them.
- The compiler is not stamped in the binary. Maps and objects show it: a Hitachi `H SERIES LINKAGE EDITOR` map with `SHC\INCLUDE` paths is the Hitachi SHC toolchain; a CodeWarrior `Link Map of` file with `MSL C++` paths is Metrowerks; a `GCC: (GNU) 2.9-SYSDEV-sh4p2` string in an ELF is the SN Systems GCC for SH-4.
- A Windows CE game is an SH-4 PE `.exe` (subsystem 9): its tool is Microsoft's, not Sega's.

## Example

Your `1ST_READ.BIN` says `Shinobi Ver 1.43` and `KAMUI Ver 1.10`.
- **Same build:** "By SDK library and version" lists the three sets on Shinobi 1.43 (Dragons Blood, Ecco the Dolphin, NHL 2K); Dragons Blood also carries KAMUI 1.10.0.1.
- **Nearest builds either side:** Shinobi 1.42 (NFL 2K, a GNU-linked map set) and 1.62 (Space Channel 5 and Crazy Taxi).
- **Middleware:** if your game uses CRI ADX, the index lists the four sets that link it.

## Columns and legend

- **Set**, **Has** (file types, with a count when there is more than one).
- **SDK libraries:** the Shinobi, KAMUI, Ninja and Nindows stamps with their version and build month. **Other libs:** how many further library stamps were read (all in the JSON).
- **Compiler:** compiler strings in the ELF or executable, else the toolchain the include paths show; "not stated" with the map kind where the files hold nothing more. **Maps:** the kind of link map.
- **Fn names** `yes N`: distinct function names from a map, a `.sym` file or an ELF symbol table, the largest of them. **Sizes:** yes when an ELF symbol carries a size. **Data:** data symbols named. **DWARF:** `DWARF 1` sections in an ELF (presence only). **Lines:** a line-number section.
- **Middleware:** found by strings in the files.

## Sets

<!-- sets -->
| Set | Has | SDK libraries (version, build date) | Other libs | Compiler | Maps | Middleware | Fn names | Sizes | Data | DWARF | Lines |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Crazy_Taxi_2000_04_28_MAP_SYM | abs binx2 gomi map mot none sym | KAMUI 1.11.0.1 (Jul 1999); Shinobi 1.62zr (Aug 1999) | +30 libs | not stated; map is Hitachi linkage editor 6.0 | Hitachi linkage editor 6.0 | cri adx; cri middleware | yes 4,229 | no | yes 1,885 | no | no |
| Dragons_Blood_2000_04_03_DWARF | elf | KAMUI 1.10.0.1 (Jul 1999); Shinobi 1.43 (Jul 1999) | +12 libs | CodeWarrior; Hitachi SH includes | none | none found | yes 7,431 | yes | yes 10,061 | DWARF 1 | yes |
| Ecco_the_Dolphin_Defender_of_the_Future_2000_06_01_DWARF_MAP | bin elf map txt | Shinobi 1.43 (Jul 1999); kamui2 16,3,2,4 (Jul 1999) | +17 libs | CodeWarrior | CodeWarrior link map | cri adx; cri middleware; dolby | yes 12,091 | yes | yes 8,765 | DWARF 1 | yes |
| Memory Card Utility (Jan 12, 1999 Dreamcast Version) | bin elf map txt | Ninja 01000072 (Nov 1998) | +22 libs | Hitachi SHC (include path) | Hitachi linkage editor 6.0A | none found | yes 1,164 | no | yes 727 | DWARF 1 | yes |
| NFL_2K_1999_12_27_MAP | binx4 map | KAMUI 1.06 (Feb 1999); Ninja 01000086 (Apr 1999); Shinobi 1.42 (Apr 1999) | +30 libs | not stated; map is GNU ld map | GNU ld map | cri adx; cri middleware; cri sofdec | yes 8,257 | no | no | no | no |
| NHL_2K_2000_01_04_DWARF | elf | Shinobi 1.43 (Jul 1999) | +17 libs | GCC: (GNU) 2.9-SYSDEV-sh4p2_final-991006a; GNU C++ 2.9-SYSDEV-sh4p2_final-991006a | none | none found | yes 4,404 | yes | yes 1,751 | DWARF 1 | yes |
| Space_Channel_5_1999_08_11_DWARF | elfx5 mapx5 | KAMUI 1.11.0.0 (Jul 1999); Nindows 01000078 (Jul 1999); Ninja 01100103 (Aug 1999); Shinobi 1.62 (Aug 1999) | +42 libs | Hitachi SHC (include path) | Hitachi linkage editor 6.0A | cri adx; cri middleware; cri sofdec | yes 3,275 | no | yes 1,555 | DWARF 1 | yes |
| Armada (USA) | dllx69 exex15 map pdbx81 | Windows CE (SH4 Windows CE link 6.01) | +9 libs | Microsoft (R) 32-bit C/C++ Optimizing Compiler Version 12.17.8370; Microsoft (R) 32-bit C/C++ Optimizing Compiler Version 11.00.8210 | Microsoft link map | cri adx; cri middleware; cri sofdec | yes 31,572 | yes | yes 2,495 | no | no |
| Floigan Bros. - Episode 1 (May 28, 2001 prototype) | bin elf | not known | +2 libs | GCC: (GNU) 2.9-SYSDEV-sh4p2_final-990902; GNU C 2.9-SYSDEV-sh4p2_final-990902 | none | none found | yes 3,355 | yes | yes 993 | DWARF 1 | yes |
| Heroes_of_Might_and_Magic_III_The_Restoration_of_Erathia_2000_08_11 | exe | Windows CE (SH4 Windows CE link 6.01) | none | Microsoft (R) 32-bit C/C++ Optimizing Compiler Version 12.17.8370 | none | bink; miles | no | no | no | no | no |
| Next Tetris, The - On-Line Edition (USA) | dllx69 exex15 | Windows CE (SH4 Windows CE link 6.01) | +1 libs | not known | none | cri adx; cri middleware; cri sofdec | no | no | no | no | no |
| Rune Jade (Japan) | dllx73 exex15 mapx3 | Windows CE (SH4 Windows CE link 6.01) | +6 libs | not stated; map is Microsoft link map | Microsoft link map | cri adx; cri middleware; cri sofdec | yes 652 | no | yes 73 | no | no |
| Spirit of Speed 1937 (USA) (En,Fr,De,Es) | dllx70 exex15 | Windows CE (SH4 Windows CE link 6.01) | +1 libs | not known | none | cri adx; cri middleware; cri sofdec | no | no | no | no | no |
| Taxi 2 - Le Jeu (France) | dllx68 exex15 pdbx81 | Windows CE (SH4 Windows CE link 6.01) | +1 libs | Microsoft (R) 32-bit C/C++ Optimizing Compiler Version 12.17.8370; Microsoft (R) 32-bit C/C++ Optimizing Compiler Version 11.00.8210 | none | none found | yes 32,354 | yes | yes 2,575 | no | no |
| Urban Chaos (USA) (En,Fr) | dllx70 exex23 mapx3 pdb | Windows CE (SH4 Windows CE link 5.10) | +1 libs | Microsoft (R) 32-bit C/C++ Optimizing Compiler Version 12.17.8370 | Microsoft link map | cri adx; cri middleware; cri sofdec | yes 697 | yes | yes 467 | no | no |
<!-- /sets -->

Notes on single sets, read from the files:
- **Crazy Taxi** and **NFL 2K** are map-and-binary sets: the maps give function names without sizes; Crazy Taxi's Hitachi list names about 1,900 data symbols as well.
- **Space Channel 5** holds five ELFs and five Hitachi maps; its ELFs have DWARF 1 and line numbers but no symbol table, so its names come from the maps.
- **Heroes of Might and Magic III** is a Windows CE SH-4 executable linked with Microsoft's tools (compiler 12.17.8370), not a Katana/Shinobi title.

## Indexes

<!-- indexes -->

### By SDK library and version

| Key | Sets |
|---|---|
| KAMUI 1.06 (Feb 1999) | NFL_2K_1999_12_27_MAP |
| KAMUI 1.10.0.1 (Jul 1999) | Dragons_Blood_2000_04_03_DWARF |
| KAMUI 1.11.0.0 (Jul 1999) | Space_Channel_5_1999_08_11_DWARF |
| KAMUI 1.11.0.1 (Jul 1999) | Crazy_Taxi_2000_04_28_MAP_SYM |
| Nindows 01000078 (Jul 1999) | Space_Channel_5_1999_08_11_DWARF |
| Ninja 01000072 (Nov 1998) | Memory Card Utility (Jan 12, 1999 Dreamcast Version) |
| Ninja 01000086 (Apr 1999) | NFL_2K_1999_12_27_MAP |
| Ninja 01100103 (Aug 1999) | Space_Channel_5_1999_08_11_DWARF |
| Shinobi 1.42 (Apr 1999) | NFL_2K_1999_12_27_MAP |
| Shinobi 1.43 (Jul 1999) | Dragons_Blood_2000_04_03_DWARF; Ecco_the_Dolphin_Defender_of_the_Future_2000_06_01_DWARF_MAP; NHL_2K_2000_01_04_DWARF |
| Shinobi 1.62 (Aug 1999) | Space_Channel_5_1999_08_11_DWARF |
| Shinobi 1.62zr (Aug 1999) | Crazy_Taxi_2000_04_28_MAP_SYM |
| kamui2 16,3,2,4 (Jul 1999) | Ecco_the_Dolphin_Defender_of_the_Future_2000_06_01_DWARF_MAP |
| not known | Armada (USA); Floigan Bros. - Episode 1 (May 28, 2001 prototype); Heroes_of_Might_and_Magic_III_The_Restoration_of_Erathia_2000_08_11; Next Tetris, The - On-Line Edition (USA); Rune Jade (Japan); Spirit of Speed 1937 (USA) (En,Fr,De,Es); Taxi 2 - Le Jeu (France); Urban Chaos (USA) (En,Fr) |

### By middleware

| Key | Sets |
|---|---|
| bink | Heroes_of_Might_and_Magic_III_The_Restoration_of_Erathia_2000_08_11 |
| cri adx | Armada (USA); Crazy_Taxi_2000_04_28_MAP_SYM; Ecco_the_Dolphin_Defender_of_the_Future_2000_06_01_DWARF_MAP; NFL_2K_1999_12_27_MAP; Next Tetris, The - On-Line Edition (USA); Rune Jade (Japan); Space_Channel_5_1999_08_11_DWARF; Spirit of Speed 1937 (USA) (En,Fr,De,Es); Urban Chaos (USA) (En,Fr) |
| cri middleware | Armada (USA); Crazy_Taxi_2000_04_28_MAP_SYM; Ecco_the_Dolphin_Defender_of_the_Future_2000_06_01_DWARF_MAP; NFL_2K_1999_12_27_MAP; Next Tetris, The - On-Line Edition (USA); Rune Jade (Japan); Space_Channel_5_1999_08_11_DWARF; Spirit of Speed 1937 (USA) (En,Fr,De,Es); Urban Chaos (USA) (En,Fr) |
| cri sofdec | Armada (USA); NFL_2K_1999_12_27_MAP; Next Tetris, The - On-Line Edition (USA); Rune Jade (Japan); Space_Channel_5_1999_08_11_DWARF; Spirit of Speed 1937 (USA) (En,Fr,De,Es); Urban Chaos (USA) (En,Fr) |
| dolby | Ecco_the_Dolphin_Defender_of_the_Future_2000_06_01_DWARF_MAP |
| miles | Heroes_of_Might_and_Magic_III_The_Restoration_of_Erathia_2000_08_11 |
<!-- /indexes -->

## More sources, found 2026-11-28

Written by hand. The seven folders copied off discs were read with the inventory tool on 2026-11-28 and have rows in the table above (14 sets now: the 7 development sets and these 7). Since the same day `tools/symset_ms.py` reads the PDB files (Microsoft PDB 2.00) and the `.lib` archives, so the Armada, Taxi 2 and Urban Chaos rows count their PDBs' names too. The `.lib` files sit apart from the set folders, so they are described below rather than given rows. Where they are is in the project's private locations file. As above: no symbol files, name lists or game code here, and none of it is committed.

**Where the pipeline stands.** Since 2026-12-06 AutoOnboard's symbols stage has a Dreamcast route (`tools/AutoOnboard/onboard_dclib.py`, `targets/dreamcast_sh4/tools/libmatch.py`, `liborder.py`, `librefs.py`): the library functions our named Dreamcast workspaces (Power Stone 2, Toy Commander, Spawn, Vigilante 8) already name, and the link maps under `Integrations\DreamCast\PDBs` (with code bytes where the program the map belongs to is held: the Memory Card Utility's `0VMSUTIL.MAP` and `.BIN`, Nov 1998 libraries; names and order only for Crazy Taxi `t.map`, whose `.BIN` does not fit it, Space Channel 5 and the Eurocom `NinjaX.FSY`; NFL 2K's `MAIN.MAP` names only Visual Concepts' own code and Sega's `akakage` peripheral object, and its `MAIN.BIN` fits it at no load base), become byte signatures with relocations masked. Names that different sources give one function are one alias group (the kit's name first, then a map's). A name is given on a unique full-length match whose callees agree, then by calls, then by library-object order between anchors (named places, or code unique on both sides) with one independent signal (masked similarity 0.9 or more with literal-pool displacements masked, an agreeing callee or caller, equal hardware register constants). Leave-one-out (each game's sources left out, its own registry the answer; names imported blind by `xproject.py` are not counted as answers): 627 right, 0 wrong over the four games at the default level (Power Stone 2 207, Toy Commander 96, Vigilante 8 121, Spawn 203); the next level (similarity 0.75) gives the first wrong name and is not used. Dynamite Cop (Kamui 1.03, ADX 5.42, syHw 1.04 like the Memory Card Utility's): 485 named (354 unique, 12 by calls, 119 by order), 516 places ambiguous, 36 refused, against 90, 501 and 37 before; 26 of its 114 hardware functions named (syG2FifoIsEmpty, syCblCheckCableType among them). Last, the api tier (`librun.py`, 2026-12-06) names a library object no source holds code of: a run of one library family in a map's order is laid along unnamed functions where every kit function of it reads no more argument registers than the kit prototype has (six exactly as many) and the sizes correlate 0.85; a stretch fitting twice, or a place given two names, names nothing. Leave-one-out it adds 30 right, 0 wrong. On Dynamite Cop it names the ADXF 5.42 object (29 functions, after the Crazy Taxi map), so the kit's `adxf` and `gdfs` (header-free since then: `port/sdk/sdk_types.h`) replace its disc layer. The order pass then also ranks a place between anchors whose counts differ by the one source row there whose code equals its own but for the literal pool (`liborder.py`): leave-one-out 636 right (9 more), and Spawn's two registry stand-in names Pd_GetPortInfo and Km_RunTextureService come out as the maps' pdGetPeripheralInfo and kmGarbageCollectTexture (the second's code equal to the Memory Card Utility's), counted wrong by the check only because the registry has no SDK name there; Dynamite Cop gets 533 library rows, syHwInit among them. `tools/sdk_fid.py` (Sega library files into Ghidra Function ID databases) is still called by no stage.

**Debug files found on retail discs and one prototype** (read from disc images; the images were only read):

| Source | Kind of game | Debug files | Code they describe |
|---|---|---|---|
| Armada (USA) | Windows CE | 81 `.pdb`; 1 linker map (`WSEGACD`, built Sep 1999) | 69 `.dll`, 15 `.exe` |
| Taxi 2 (France) | Windows CE | 81 `.pdb` | 68 `.dll`, 15 `.exe` |
| Urban Chaos (USA) | Windows CE | 1 `.pdb` (the kernel, `NK`); 3 kernel linker maps | 70 `.dll`, 23 `.exe` |
| Rune Jade (Japan) | Windows CE | 3 linker maps, for its network and lobby modules | 73 `.dll`, 15 `.exe` |
| Next Tetris On-Line Edition (USA) | Windows CE | none | 69 `.dll`, 15 `.exe` |
| Spirit of Speed 1937 (USA) | Windows CE | none | 70 `.dll`, 15 `.exe` |
| Floigan Bros. Episode 1 (prototype) | Katana | `GAME.ELF`, 15.6 MB: a symbol table, no `.debug_info` section | `1ST_READ.BIN` |

- The PDBs: all 163 read, none failed. Each holds its modules (object and library names), procedure records with code lengths, publics, data records and its own section headers (the two older builds, `ICCVID` and `SEG_ROCK`, on both Armada and Taxi 2, take them from the image beside them). Per set, counted over all its PDBs: Armada 31,572 function names, 15,137 with sizes, 2,495 data names; Taxi 2 32,354, 15,938 and 2,575; Urban Chaos (the kernel PDB) 601, 600 and 22. The functions without sizes are publics with no procedure record. The PDBs cover Microsoft's Windows CE and middleware DLLs as well as the games' own modules.
- The PDB reading was checked against files the reader does not use. The export tables of the 136 DLLs that have a PDB beside them list 2,157 exports: 2,135 are at an address where the PDB has a function, 2,062 under the same name. Urban Chaos's kernel map lists 670 function addresses: the PDB has a function at 601 of them (592 under the same name), none the map lacks, and every code length ends before the map's next symbol. Armada's `WSEGACD` map is from an earlier build than its PDB (Sep 21 against Sep 28 1999), so it cannot check it.
- 12 `.lib` files were also on four of these discs, read with the inventory's `one` command on each disc's folder. All are Microsoft COFF archives of SH-4 objects, not Sega's Katana libraries. Eleven hold the games' own compiled code, so they could feed byte matching later: Next Tetris 2 libraries (27 objects, 64,462 code bytes, 310 function names), Spirit of Speed 6 (80 objects, 278,332 bytes, 730 names), Urban Chaos 3 (80 members, 306,600 bytes, 1,033 names). The objects give no function sizes. Taxi 2's one library, `MAPLEDEV.LIB`, is an import library: 4 import members and 3 descriptor objects, no code.
- Six of the seven are Windows CE games. Their PDBs and maps describe Microsoft's Windows CE runtime and each game's own modules. Whether any of it can name code in a Katana game (Shinobi, KAMUI) is not known and should not be assumed: a Katana game does not link that runtime. They are a direct source for a Windows CE game.
- Floigan Bros. is the only new Katana-side source. Its ELF gives 3,355 function names, all with sizes, 993 data names, DWARF 1 and line numbers, built with SN Systems GCC (2.9-SYSDEV-sh4p2). No Shinobi or KAMUI stamp was found in the ELF or its `1ST_READ.BIN` (the stamps read are NexGenOS 1.2 and fmMng 1.04, Jan 2001), so which Sega library build it links is not known.
- The Microsoft link maps give function names without sizes: Rune Jade 652 (its lobby module, the largest of three maps), Urban Chaos 697 (the Windows CE kernel), Armada 216 (the `WSEGACD` module). `tools/symset_sega.py` reads this map kind as of this date.
- 169 `.map` files on Taxi 2 and Urban Chaos are level data, not linker maps. Test a `.map` by content, not by extension.
- `PowerStoneSymbols.txt` (read 2026-11-28): 363 address-and-name lines of hand-made reverse-engineering labels for Power Stone 1, nearly all data (tables, buffers, game state), about 3 functions and 7 CRI ADX error globals. Not official symbols, and the file does not say which build its addresses fit. No use for naming library code.

**Three dev-kit and text folders** (read from file contents on 2026-11-28; not in the table: the inventory tool does not count DWARF names in an ELF that has no symbol table, and does not read Hitachi `.FSY` symbol files):

| Source | What it holds | Use for naming code |
|---|---|---|
| Eurocom dev kit (a disk image, not opened, and the files recovered from it) | `Hydro.elf`, 26 MB, Hitachi SHC, Shinobi 1.34 (Dec 1998): no symbol table, DWARF 1 with about 4,800 distinct function names (2,753 with an address), 155 source file names and the Sega header types | The game's own functions only. The Sega library code in it carries no debug names |
| the same | `NinjaX.FSY`, a Hitachi linkage-editor symbol file of a Sega sample project (Dec 1998): 676 names with addresses, about 163 in Sega library style | A small library name-and-address list for one early Shinobi build; a match to a game must be proven on code bytes |
| the same | Three `kmtransform` C files (KAMUI transform helpers, Aug 1998); an NBA game's `1st_read.bin` stamped Shinobi 1.68 (Mar 2000), no names; game art and models | Source for a few KAMUI helpers; a Shinobi 1.68 binary to compare against |
| Agartha text folder | Scene scripts, asset lists and a disc header (Feb 2001) | None: no function names, addresses or code |
| Rage Software dev-kit backup (the project folder of UEFA Striker; Dreamcast prototype dated Sep 2000) | A zip of 419 PlayStation files (source, PSY-Q objects, a `.SYM`, a `.CPE` and two maps at PlayStation addresses), one small SH debug object, boot files stamped Shinobi 1.34 and 1.42, movies, sound drivers | Very little: the debug symbols in it are PlayStation ones; no Dreamcast library, map, `.sym` or PDB |

The ELF's size and stamp and the `.FSY` line count were read twice; the other counts are one reading.

**Sega's own SDK material, added 2026-11-28.**

- **Dreamcast SDK Release 9 Europe** (two disc images, Nov 1999; plain files). Disc 1: 54 `.lib` (25 Hitachi SYSROF, 21 ELF archives, 8 under utilities), 59 `.obj`, 75 GNU `.a` archives, 807 headers, samples. Disc 2: documentation and tools. Its `shinobi.lib` is **Shinobi 1.61 (Build Jul 23 1999 14:38:41)** and its `kamui2.lib` **16,3,3,0 (Sep 30 1999)**; the release note says its libraries use round-to-nearest floating point where earlier SDKs used round-to-zero. It is a different build from the English R9 the kit already uses (`sdk_fid.py`'s R9: Shinobi 1.43 of Jul 23 1999 16:13:51, kamui2 16,3,2,4). Toy Commander is stamped Shinobi 1.61 (Jul 23 1999), so this release is the first to try for it; the build time in Toy Commander's own binary has not been compared to the second yet. Not built into a Function ID database yet: `sdk_fid.py build` takes an `.iso`, the SYSROF libraries are its default format, the `.a` and ELF archives need a format check first.
- **KAMUI and Shinobi library source folders.** Already held: every `.lib` (32 and 64) and `.obj` (80) in them is identical by hash to the copies the kit's SDK folder holds. What they add beyond libraries is C source (about 563 and 75 files), 25 Hitachi link maps of KAMUI sample builds (names with addresses, about 1,200 per map) and compiler source listings. The 160 KAMUI sample ELFs have debug sections but no symbol table. Version strings seen: kamui2 16,2,0,0 (Mar 1999) and 16,3,5,x (Feb 2000); Shinobi modules of May 1999 to Mar 2000.
- **`cri_adxn.lib` (CRI ADX, the library the Marvel vs. Capcom 2 rebuild names).** Already held: it is in the Release 9 we unpacked earlier (`Libraries/cri_adxn.lib`, 182,531 bytes, 41 objects, plus a CodeWarrior `cri_adxn.elf.lib`), beside `cri_adxs.lib`. Release 10.1 and the Release 9 Europe discs carry only `cri_adxs`. Stamps in `cri_adxn.lib`: ADXT 5.67 (Sep 02 1999 11:29:37), ADXF 5.53 (Jun 07 1999 11:44:16), SJ 5.51 (Sep 02 1999), ADXENC 1.00. Against our games: Power Stone 2 Europe has ADXF 5.53 with the same build time to the second, ADXT 5.66 (Aug 26 1999) and SJ 5.50 (Jun 10 1999), so its ADXF part should match exactly and the rest is one week older; Tech Romancer Europe has the same ADXF 5.53 and SJ 5.50 and no ADXT (it uses CRI SFD 1.14 and DCT 1.17); Power Stone 1 Europe is far older (ADXT 5.32, Nov 1998). `cri_adxs.lib` in the same release is older still (ADXT 5.55, Apr 1999). Spawn was not checked. No matching against code bytes has been run.
- **Xbox 360 ports and PlayStation 2 Code Veronica X (read 2026-11-29).** (1) Sonic Adventure Xbox 360, 2010-08-01, `SonicApp.pdb` (104 MB): 23,635 function names, 94,081 type records, 51 `NJS_*` structures. `NJS_MESHSET_OLD` is 24 bytes: +0 type_matId (ushort), +2 nbMesh (ushort), +4 meshes, +8 attrs, +0xC normals, +0x10 vertcolor, +0x14 vertuv (all 32-bit pointers); the port's `NJS_MESHSET` adds +0x18 ext, 28 bytes. `NJS_MODEL_OLD` 40, `NJS_MODEL` 44. The `_OLD` layouts are the Dreamcast ones and apply to every Ninja game. Of its 125 nj/gd/sy/pd/km function names, 106 are already in our SDK libraries. (2) Crazy Taxi Xbox 360, 2010-08-18 (its source list includes the Dreamcast SDK's `kamui2.h`): 12,325 function names; 928 shared with the Dreamcast April 2000 `t.sym` once the leading underscore is removed. (3) Code Veronica X PS2: `SLUS_201.84` (2001-04-09) and `SLES_503.06` (2001-06-27), MIPS ELF with DWARF 1: 3,868 and 3,881 function names, 159 sources, 262 `nj` function names; the 2001-03-08 folder is only `TSNDDRV.IRX` (ECOFF debug, sound driver). No Dreamcast disc of Sonic Adventure or Code Veronica is held. Derived name and type lists are kept privately.
- **NHL 2K, March 21, 2000 prototype (checked 2026-11-29).** The lead was that later builds may also carry `DC00.ELF`. This one does not: 207 files on the disc, no `.elf`, `.map`, `.sym` or other debug file, only `1ST_READ.BIN` (1,453,512 bytes). The January 4 set stays the only NHL 2K build with names. The January 13 and 18 builds are not held and not checked.
- **Marvel vs. Capcom 2 arcade set (NAOMI, read 2026-11-28).** The mask ROMs hold leftover build text in the clear. (1) Pages of a Hitachi "H SERIES LINKAGE EDITOR Ver. 6.0A" map: lines `_name  H'0Cxxxxxx  ENT|DAT`, in `mpr-23053.ic22` (0x1d84ec to 0x603878), `mpr-23055.ic24` (0x11ddf to 0x63fb8f) and `mpr-23058.ic27s` (0x340040); 529 distinct name and address pairs recovered (441 ENT, 86 DAT; the project that found them reports 532), all 0x0C010000 to 0x0C3A0190 (NAOMI RAM base 0x0C, where the Dreamcast uses 0x8C). Names cover the game (`_pl20_main`, `_pl06_sp_gattai`), Ninja (`_nlDispPolygonMd`, `_nlSysEndPass`), GD file system (`_gdFsReqDrvStat`), memory card (`_vmsfs_fwrite`) and CRI (`_SJRBF_Error`). It is a floor: the map is in fragments. Link-map pages with section ranges and module names (`ic24` 0x11da0 on, `ic23s` 0x70710e) are not extracted yet. (2) CVS `Entries` text (`/pl_dmg.c/1.43/Thu Dec 09 11:57:04 1999//`) in `mpr-23057.ic26`, `mpr-23051.ic20`, `mpr-23052.ic21s`: 217 source file names (120 `.c`, 13 `.h`, the rest `.s`), dated 1999-12-08 to 1999-12-10. (3) Some raw C source text in `ic21s`. Header: "MARVEL VS CAPCOM2", CAPCOM.,LTD.; date bytes at 0x130 read 2000-02-25 (`epr-23085a.ic11`) and 2000-02-11 (`mvsc2u`), inferred. The recovered lists are kept privately. Use: this is the arcade build and no Dreamcast disc of the game is held, so the addresses apply to nothing we port; the names are a reference for Capcom's shared code and for library functions when matching Power Stone 2 and Tech Romancer.
- **Legacy of Kain: Soul Reaver, PlayStation, 1999-06-01 (read 2026-11-28).** `KAIN2.MAP` is a PSY-Q link map: 2,511 distinct names, 1,992 in .text (80012C18 to 800C5077) and 519 data. `KAIN2.SYM` (6.85 MB, header `MND\x01`, records address + tag + payload) names 362 source files and 104 objects and carries type information, but a quick parser held sync for only the first 2% and the pipeline has no PSY-Q `.SYM` reader (`tools/symset_sega.py` reads Saturn text only). MIPS addresses, so names and types only, for a Dreamcast Soul Reaver port; no such disc is held.
- The disc stamps were read twice; the counts and the hash comparison are one reading.

**Three more, added late on 2026-11-28, none useful for naming library code.** An MDK2 prototype disc (Jan 2000): game data only, no debug files; its `1ST_READ.BIN` is stamped Shinobi 1.43 (Jul 23 1999) and KAMUI 1.10.0.1 (Jul 09 1999), the same pair as the Dragons Blood set. A Ghidra string list of Castlevania Resurrection (3,390 strings with addresses, Shinobi 1.43 and kamui2 stamps, 74 source file names; no function names). DC Tonic, a hobbyist disc not built with Sega's libraries (notes read, image not opened). Two more after that: a hobbyist Quake port from July 2002 (GCC 3.1 on KallistiOS, both ELF files stripped, source included) and `FROGGER2.map`, which is a CRI CD Craft disc layout of Frogger 2, not a linker map. Neither holds names. Last, Sega's Memory Card Utility sample disc (Jan 1999) and a hobbyist Hexen II port (stripped, no names). The utility's map, ELF and binary sit on track 1 of its image and are now a row in the Sets table: 1,164 function names, but built on late-1998 libraries (Ninja 01000072, `kd`/`pd` 1.41, no Shinobi stamp), older than every game we port.

**Public name lists and decompile projects** (read from their own pages only; nothing downloaded; none shows a licence, so they are for reading names, and no source is copied):

| Project | Build it names | What it holds |
|---|---|---|
| `gibletto/mvc2-naomi-dc` | Marvel vs. Capcom 2 | `symbols_dc.txt` |
| `reshaped/sonic-adventure` | Sonic Adventure | `symbols.txt` files under `config/` |
| `Subarasheese/powerstone2-decomp` | Power Stone 2, USA T-1211N v1.000 | `functions.txt`, `symbols.txt`, `globals.txt`; about 5% of functions named, none of them Sega library names. Our disc is the Europe build, so addresses do not carry over |
| `consolesplayingconsoles/virtua-tennis-decomp` | Virtua Tennis, USA MK-51054 v1.001 | `functions.txt`, `symbols.txt` |
| `consolesplayingconsoles/illbleed-decomp` | Illbleed, Japan T45601M v1.003 | the same |
| `consolesplayingconsoles/zombie-revenge-decomp` | Zombie Revenge, Europe MK-5103850 v1.000 | the same |
| `consolesplayingconsoles/boku-doraemon-decomp` | Boku Doraemon, Japan T-41802M v1.003 | the same |
| `consolesplayingconsoles/crazy-taxi-decomp` | Crazy Taxi, Europe MK-51035 v1.000 | the same |

The five `consolesplayingconsoles` projects say they named Sega library code by matching against Sega's development-kit libraries. That is the same method as `tools/sdk_fid.py`, and the reason the Dreamcast route should match on code bytes with relocations masked, never on names or addresses from another build.

**Next.** Matching these sets (`dc-symbols`). Counting names is not matching: no name from any set in this document has been applied to a game yet; the names our own workspaces hold are (see "Where the pipeline stands").

## Leads checked against our own copies, 2026-11-28

Each came as a tip from outside research. All were checked by reading the files only: no game was run and no file was changed. "Read" means the offset was read a second time; "inferred" means a reading of the code, not a name from a map.

| Game and build | Lead | Result |
|---|---|---|
| Urban Chaos (USA), `FALLENDC.EXE`, image base 0x10000 | The cheat string `Y R R A B Y R R A B` | Read: once, file offset 0xE8834, address 0xFAA34 (the article's "listing offset" is the address). One literal of it at 0x3F244, loaded at 0x3F116 and 0x3F120, in the cheat-check function starting about 0x3EE3A. Inferred: 0x9B1B0 is `CONSOLE_text` (called with the reply text and 4000); the byte at 0xFA624 is `g_bCheatsEnabled` (set to 1 on this code). Neither name is in the maps or PDB on the disc: those cover the Windows CE kernel, not the game |
| Power Stone 2 (Europe), T-36812D-50 V1.000 20000815 | The widescreen patch's byte sequence ending `AB AA AA 3F` | Read: once, file offset 0x1E8F0, memory 0x8C02E8F0; the set is 12000.0 (far), 0.3 (near), 1.3333 (aspect, at 0x8C02E908). It is read in place by `mova` in `Render_SetupProjection` 0x8C02E89C and passed to `Proj_Perspective` 0x8C17C8A0; no pointer to it exists. Three more copies of the set: 0x8C02D768 (function 0x8C02D630, unnamed), 0x8C02EA38 (`Render_SetSplitView` 0x8C02E97C), 0x8C171264 (`HitEdit_Frame` 0x8C1710D6). A widescreen change has four places to cover |
| Toy Commander (Europe) | A breakpoint at 0x8C04C930; the string `ComputeBoundingBox` | 0x8C04C930 is not a function start: it is inside `Hqr_Expand` 0x8C04C928 (LZSS; called from `Hqr_ReadEntryData`, `Ghq_InitSysTextures`, `HqrFs_Open`, `HqrFs_LoadMalloc`), which is how `MENU.GHQ` entries are unpacked. "ComputeBoundingBox no collision in this object" is at 0x8C09FF54 in `1GUTH.BIN`, with one reference at 0x8C0436C4 in `MeshNode_ComputeBoundingBox` 0x8C0435D4; the grid collision functions sit around it (0x8C043490 to 0x8C047304). No breakpoint run was made: there is no headless break-on-address tool |
| Tech Romancer (Europe), T7009D50 V1.002 20000511 | A read watchpoint on 0x8C39173C during a fight | The address is outside the program image (0x8C010000 to 0x8C2984A4), so it is run-time data. 32 functions load it as a literal (first 0x8C21E5C4, last 0x8C27157C); neighbours 0x8C391708 (53 references) and 0x8C391734 (44). No watch run yet: the kit has a write watch only (`port/runtime/lockstep_watch.c`), and the game has no build yet |
| Tech Romancer (Europe) V1.002 | Cheat-code address 0x8C2E53B4, round timer, 8-bit | Read: run-time data, outside the image. Loaded as a literal in 7 places: 0x8C035260, 0x8C03691C, 0x8C05803C, 0x8C058F94, 0x8C087C00, 0x8C08A424, 0x8C08AF54. The neighbour 0x8C2E53A8 (12 bytes lower) has 552 references, so the timer may be a field of a large shared block (inferred) |
| Power Stone 1 (Europe), T36801D 50 V1.000 19990813 (reference only, not onboarded) | 0x8C7EB778 P1 health, 0x8C7F2A48 P2 health, stone power at +0x20 | One reading: build matches. No reference of any kind in the image, to the addresses, to +0x20 or to a nearby base, and no literal pair 0x72D0 apart. Reached through a pointer at run time; needs a write watch |
| Power Stone 1 (Europe) V1.000 | 0x8C7F352D, timer-related, 8-bit (from the same published code list) | Read: no literal anywhere near it (0x8C7F3100 to 0x8C7F3570) in the image. It sits 0xAE5 after the P2 health address, so it is probably in the same run-time block as the players (inferred). Needs a write watch |
| Spawn: In the Demon's Hand (Europe), T36816D 50 V1.000 20001209 | 0x8C4DFBCA P1 health, 0x8C503908 and 0x8C503508 ammo | One reading: no reference in the image or the 28 overlay files. Reached through a pointer at run time; needs a write watch (the kit has one: `lockstep.py --watch`) |
| Speed Devils (Europe), T17702D 50 V1.004 19991004 | 0x8C74031C turbo count, 0x8C16AA5C points; the lead names no revision | One reading: turbo has no reference (needs a write watch). Points is inside the image in a zeroed block; bases just below it are heavily used (0x8C16A9A4, 155 references, points = base + 0xB8), so it is probably a field of a global block (inferred) |
| Record of Lodoss War (Europe) | RetroAchievements Rich Presence file `3865-Rich.txt` (item IDs) | Not fetched: it only appears in a RetroAchievements emulator signed in to an account |

The eleven cheat-code addresses above come from published Europe Action Replay codes (gamehacking.org games 51548 and 52411, etherealgames.com), decoded by outside research: a code word `0Xaaaaaa` gives the address 0x8C000000 + aaaaaa, and X gives the width (0 = 8-bit, 1 = 16-bit). Published values: Tech Romancer timer 5; Power Stone health 0xEE, timer 0x63, stone power 0; Spawn health 0x1F4, ammo 6 and 0x14; Speed Devils points 0xFFFF, turbo 0x14. None has been confirmed in a running game.

## Our ports

<!-- ports -->
Retail builds of the games we port (paths are relative to the project folder). **Source** names where each fact was read: a project's own docs, or a header or string read of the game's executable on our disk. "n.r." means not recorded anywhere we looked; no value is guessed. Nothing here is copied from a disc: only version numbers, build dates and library names.

**Caution on the stamp source.** The Shinobi and KAMUI versions for Toy Commander, Power Stone 1 and 2, Spawn and Vigilante 8 below come from `Tools/DreamCast/reference/symbols/library_stamps_vs_symbol_sets.txt`; the project's locations file says that file was made from dc-redump extracted-data lists, and it does not say which region's disc was read. Our project discs are European. Re-read the strings in each project's own `1ST_READ.BIN` before relying on a version for a decompile.

| Game | Retail build | SDK build | Compiler | Middleware | Source |
|---|---|---|---|---|---|
| Toy Commander | Europe (En,Fr,De,Es), executable `1GUTH.BIN` | Shinobi 1.61 (Build Jul 23 1999), syStart 1.13, gdFs 1.08, pd 1.50; KAMUI 2 Ver 16,3,0,0 | Hitachi SHC | CRI ADX and Sofdec named in the project's SDK brief; none in the stamp list | stamp file (TC section); `Integrations/DreamCast/PowerStone2/port/PORT_PLAN.md`; `Integrations/DreamCast/ToyCommander/decomp/README.md`, `decomp/readable/SDK_BRIEF.md` |
| Spawn: In the Demon's Hand | Europe (Japan disc also held) | Shinobi 1.62 (Build Aug 30 1999), KAMUI 1.11.0.0 (Jul 1999), syStart 1.15, gdFs 1.08 | SHC runtime helpers (`Shc_*`); version n.r. | CRI ADXT 5.66, mwPly/mwSfd/mwMng 1.30, SFD 1.14, mwRna 1.26 | stamp file (Spawn section); `Integrations/DreamCast/Spawn In the Demon's Hand/RESUME.md`, `port/PORT_PLAN.md` |
| Power Stone 2 | Europe (Japan also held) | Shinobi 1.62 (Build Aug 30 1999), KAMUI 2 Ver 16,3,2,0, KAMUI-Darkness kmdk 1,3,0, syStart 1.15 | SHC helpers (`Shc_DivLs` and others); version n.r. | CRI ADXT 5.66, ADXF 5.53, mwRna 1.26 | `Integrations/DreamCast/PowerStone2/port/PORT_PLAN.md`; stamp file (PS2 section) |
| Power Stone 1 | Europe | Shinobi 1.42 (Build Apr 2 1999), syStart 1.07, gdFs 1.07, pd 1.46; KAMUI n.r. | n.r. | CRI ADXT 5.32, ADXF 5.30, mwRna 1.04 (ADX v3 data) | stamp file (PS1 section); `Integrations/DreamCast/PowerStone1/IMPORT_SURVEY.md` |
| Vigilante 8: 2nd Offense | Europe | Shinobi 1.43 (Build Jul 23 1999), syStart 1.04, gdFs 1.07, pd 1.46; the project's LOCATIONS names KAMUI 2 but the stamp list has no KAMUI line | n.r. | CRI mwPly 2.01, mwSfd 2.19, SFD 1.21, ADXF 5.53, SFA 5.67 | stamp file (V8 section); the project's locations file |
| Speed Devils | Europe (En,Fr,De,Es,It) | n.r.; LOCATIONS names the nearest symbol set as Shinobi 1.43 | n.r. | n.r. | the project's locations file |
| Record of Lodoss War | Europe | n.r. | n.r. | CRI Sofdec (13 movie files), ADX (121 files in `AXDSOUND.AFS`) | `Integrations/DreamCast/Lodoss/docs/EUROPE_BASELINE.md`, `docs/FORMATS.md` |
| Tech Romancer | Europe, product T-7009D-50, V1.002, disc header date 2000-05-11 (a Japan prototype of 1999-11-17, T1206M V1.003, is also held) | Shinobi 1.62 (Build Aug 30 1999 17:32:03), KAMUI 1.11.0.0 (Build Jul 26 1999 19:23:10), Ninja 01100103 (Build Aug 20 1999 17:40:18), syStart 1.13, gdFs 1.08, pd 1.50; 39 stamps in all | n.r. | CRI ADXF 5.53, SFD 1.14, mwPly/mwSfd/mwMng 1.30, mwRna 1.23 | read from the game's own `1ST_READ.BIN` and `IP.BIN` on 2026-11-28 |
| PenPen | Europe (also Japan Rev A) | n.r. | n.r. | n.r. | folder contents only; no notes |

**Tech Romancer's three Sega library stamps (Shinobi, KAMUI, Ninja) are identical to the second with those in the Space Channel 5 set**, so that set's maps and DWARF are the first source to try for naming its library code; a name still counts only when the code bytes match.

Not recorded: KAMUI versions for Power Stone 1, Vigilante 8, Speed Devils and PenPen, and the compiler of every game but Toy Commander. Read the `KAMUI Ver` / `kamui2 Ver` and `Shinobi Ver` strings of each game's `1ST_READ.BIN`, and look for Hitachi or GNU strings.

<!-- /ports -->

## Our ports: stamps read from our own Europe discs, 2026-11-29

Read straight from each project's European disc image, so the region is certain; this replaces the caution above for the seven games listed. "Exact" means the stamp string (version and build time) is identical to the second in that source. It does not prove the code bytes are identical: a name still counts only when the code matches. No executable carries a compiler string (no GCC, Hitachi or CodeWarrior text). Read by a study agent; the coordinator did not re-read the discs.

| Game | Product, version, date, boot file | Shinobi | KAMUI | Ninja | CRI and others | Best source per family |
|---|---|---|---|---|---|---|
| Speed Devils | T17702D 50, V1.004, 1999-10-04, `1ST_READ.BIN` | 1.43 (Jul 23 1999 16:13:51) | 1.10.0.1 (Jul 9 1999 11:27:46) | 01000086 (Apr 9 1999 19:34:49) | ADXF 5.52, SJ 5.45, SFD 1.12, mwPly 1.23, mwSfd 1.28, mwRna 1.20, gdFs 1.07, syStart 1.07, pd 1.46 | Shinobi exact: Dragons Blood, Ecco, NHL 2K sets. KAMUI exact: Dragons Blood. Ninja and CRI exact: NFL 2K map set |
| Record of Lodoss War | T7012D 05, V1.001, 2000-11-09, `1NOSDC.BIN` | 1.68 (Mar 2 2000 14:42:43) | 1.11.0.0 (Jul 26 1999 19:23:10) | 01100111 (Feb 23 2000 15:29:51) | ADXT 5.76, ADXF 5.55, SJ 5.53, SFD 1.31, mwPly 2.05, mwSfd 2.28, gdFs 1.09, syStart 1.17 | Shinobi exact: SDK 1.68 libraries only (no set). KAMUI exact: Space Channel 5, R10.1. Ninja exact: R10.1 only. CRI exact: R10.1 (Ecco has the ADXT and ADXF stamps) |
| PenPen | T15103D 50, V1.030, 1999-08-27, `1ST_READ.BIN` | 1.42 (Apr 2 1999 15:16:40) | 1.06 (Feb 25 1999 19:11:51) | 01000086 (Apr 9 1999 19:34:49) | same CRI set as Speed Devils | Every family exact: NFL 2K map set (R9 English also carries them) |
| Vigilante 8: 2nd Offense | T13002D, V1.000, 2000-01-07, `1ST_READ.BIN` | 1.43 (Jul 23 1999 16:13:51) | kamui2 16,3,2,4 (Jul 23 1999 11:31:35), kmdk 1,3,0,4 | no stamp | ADXF 5.53, SJ 5.51, SFA 5.67, SFD 1.21, mwPly 2.01, mwSfd 2.19, mwRna 1.26, syStart 1.04 | Shinobi and kamui2 exact: Ecco set, R9 English. CRI exact: R9, Space Channel 5, Crazy Taxi |
| Power Stone 2 | T36812D 50, V1.000, 2000-08-15, `1ST_READ.BIN` | 1.62 (Aug 30 1999 17:32:03) | kamui2 16,3,2,0 (Jul 23 1999 11:06:54), kmdk 1,3,0,0 | none in the main file | ADXT 5.66, ADXF 5.53, SJ 5.50, mwRna 1.26, syStart 1.15 | Shinobi exact: Space Channel 5 only. kamui2 exact: R9 Europe SDK only (Ecco has 16,3,2,4). ADXT and SJ exact: Crazy Taxi, R9 Europe |
| Power Stone 2, overlay `2_DP.BIN` (an older build) | same disc | 1.61 (Jul 23 1999 14:38:41) | 1.09 | 01100096 (Jun 22 1999) | mwPly and mwSfd 1.30, SFD 1.14 | Shinobi, KAMUI and Ninja exact: R9 Europe only |
| Spawn: In the Demon's Hand | T36816D 50, V1.000, 2000-12-09, `1ST_READ.BIN` | 1.62 (Aug 30 1999 17:32:03) | 1.11.0.0 (Jul 26 1999 19:23:10) | no stamp | ADXT 5.66, ADXF 5.53, SFD 1.14, mwPly and mwSfd 1.30, mwRna 1.26, syStart 1.15 | Shinobi, KAMUI, mwPly exact: Space Channel 5. ADXT, ADXF, SJ exact: Crazy Taxi |
| Toy Commander | MK-5102050, V1.021, 1999-09-28, `1GUTH.BIN` | 1.61 (Jul 23 1999 14:38:41) | kamui2 16,3,0,0 (Jul 28 1999 09:00:38), kmdk 1,3,0,0 | no stamp | syStart 1.13, gdFs 1.08, pd 1.50; no CRI stamps | Shinobi exact: R9 Europe only. kamui2: no exact source held (nearest 16,3,2,x of Jul 23 and 16,3,3,x of Sep 30) |

Not read: stamp styles other than `Build:` in the SDK libraries and sets; overlays without stamped files; the Eurocom kit's 4 stamped files. Overlay stamps were seen only in Power Stone 2 and Spawn (`2_DP.BIN`, `MAIGO.BIN`, `ASKLIBS.BIN`, `SG_DPLDR.BIN`).

