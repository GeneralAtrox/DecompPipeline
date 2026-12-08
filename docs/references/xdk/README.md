# XDK kit and library-matching data (2026-12-05)

Tab-separated tables behind `docs/XDK_LIBRARY_MATCHING.md`. They hold counts, sizes, hashes, build numbers and library names
only: no code, no function names, no fingerprints. Paths are relative to the Phangrade folder. `pending` marks a row for
a game not measured yet (Jet Set Radio Future, Halo CE). `n.r.` means not
recorded in any file we hold. A blank cell means not applicable.

## How they were made

| File | Made by |
|---|---|
| `kit_libraries.tsv`, `kit_library_diff.tsv` | `xdk_data.py` in this folder: `scan` once per kit, then `assemble`. Readers: `xdklib.py` and `xdkfp.py` (branch `x360-libmatch`, `targets/xbox360_ppc/tools`, for the 360) and `coff.py` (i386, original Xbox; the pipeline's measurement script of 2026-12-05). Copy the readers to a scratch folder and pass it as `--readers`. Run `py -3.12 -I`, below-normal priority; the whole set took under 10 minutes. The kit files are parsed as bytes, never run. |
| `kits.tsv`, `games.tsv`, `symbol_sources.tsv`, `game_library_matches.tsv` | compiled once from the 2026-12-05 measurement notes and a direct read of the kit folders, map files and the games' XEX and XBE headers: census, LIBS (PDB sets), CALLS, LEAK, XDK_LIBS, LIBS3, LIBS4, SDK_BUILDS, ALL_GAMES and each game's matcher report (`xdk_report.json`). Those notes live in git-ignored `.work` folders; the numbers in them are the source of truth. To regenerate a row, rerun the named measurement and copy its figures. |

## kits.tsv (one row per kit)

`console` (xbox, xbox360); `kit_build` (folder name: build and qfe); `release_month` (n.r. where no file we hold states it);
`installer_file` (name as listed in `docs/XBOX_BUILD_VERSIONS.md`; "listed name pattern" = the pattern the listing uses, the
exact name is not recorded); `archive_org_item` (identifier of the item whose listing names it; not confirmed from the file
we hold except where the kept folder carries the same name); `folder`; `size_mb_kept` (whole kit folder, MiB);
`lib_files`, `lib_pdb_files` (a `.pdb` beside or for a library: none in any kit), `all_pdb_files` (all PDBs: system modules
under `symbols/`), `header_files` (`.h` under `include`); `ltcg_variants` and `ltcg_lib_files` (`*ltcg*.lib` libraries);
`games_exact` (our games linking this exact build) and `games_neighbour` (games whose build has no exact kit and which sit
next to this one, with their builds); `useful_parts`: which of lib, include, library PDBs and kernel/system symbols this kit
actually holds.

## kit_libraries.tsv (one row per `.lib`, every kit)

`console`, `kit`, `path` (inside the kit folder); `size`; `sha1`; `stamp` (most frequent build-record name and build inside
the library, "(+N other)" when more records exist; blank for LTCG libraries and for x86 host libraries); `arch` (ppc,
x86, ltcg = only compiler-intermediate members, other); `variant` (retail, debug `d`, profile `i`, ltcg, combinations),
judged from the sibling file names; `members` (archive members) and `members_object`, `members_import`, `members_ltcg`,
`members_other`; `functions` (named code functions in object members); `fingerprintable_functions` (the matcher's rule: at
least 4 words, at least 12 bytes no relocation touches, and 4 leading words the generic mask can describe; for the Xbox the
rule is 16 bytes or more with 8 consecutive unmasked bytes); `code_bytes` (summing `functions` over the retail libraries of the four Xbox kits gives 29,092, 32,769, 37,126 and 41,583; the LIBS3 notes give 29,084, 32,761, 37,118 and 41,583, a few functions of a library the notes left out); `pdb_beside` (a PDB of the same name beside it);
`same_as` (earliest other kit, in build order, holding a file with the same SHA-1, as `kit:path`) and
`same_in_other_kits` (how many other kits hold it). x86 host libraries of the 360 kits (`lib/win32`) are counted by member
only: their functions are not read.

## kit_library_diff.tsv (one row per library and consecutive kit pair on one console)

`library` (path inside the kit), `kit_a`, `kit_b`, `in_a`, `in_b` (1 if the kit holds it), `same_file` (equal SHA-1),
`functions_a`, `functions_b`; `identical` (same name and same bytes with relocated fields cleared), `changed` (same name,
different bytes), `added` (only in b), `removed` (only in a). A function is keyed by name, with the object file added for a
file-local name. A library in only one kit counts all its functions as added or removed.

## games.tsv (one row per game)

`console`, `game`, `region_version`, `title_id`, `executable`, `link_date`, `original_pe_name`, `pdb_file_name` (file name
only), `main_kit_build`, `static_libraries` (every library record with build and qfe), `ltcg_libraries`,
`compiler_linker_records` (LINK, C1, C2), `import_libraries_version_min` (360: `xam.xex` and `xboxkrnl.exe` as
version/minimum), `code_bytes` (360: the matcher's code size; Xbox: bytes decoded by the census, P3 estimate),
`functions_census` (Xbox census, P3 estimate), `matcher_kit`, `named_unique`, `named_by_calls`, `named_total`,
`ambiguous_places` (places minus named), `code_share_named`, `places`, `source`. The Xbox rows' `named_unique` is the union of
four kits' unique sites (a different count from the 360's function starts: compare within a console only).

## symbol_sources.tsv (one row per prototype or symbol set)

`console`, `name`, `build_date`, `kit_build`, `symbol_files` (names and sizes in bytes), `kind`, `matches_executable_beside`,
`optimised_or_debug`, `ltcg_libraries_linked`, `library_functions_by_library` (counted from the map, or as the notes
state them for a PDB), `folder`, `used_for` (accuracy result or signature gain), `useful_parts` (program PDB, linker map,
executable, reference decompilation).

## game_library_matches.tsv (one row per game, library record and run)

`game`, `run` (which measurement), `record_name_or_library` (the game's library record, or `(total)`), `kit` (folder or kit
set), `library_file`, `role` (plain, ltcg, twin), `kit_functions` (functions in that library), `searched` (long enough
to search), `unique`, `by_calls`, `ambiguous`, `not_found`, `matched_bytes`, `kit_library_code_bytes`. The Xbox rows from
LIBS3, LIBS4 and LIBS5 carry unique sites only (the LIBS5 rows give the total with all seven new maps added, then the new sites by library). The extra Too Human rows are the version check (kits 6534 and 7645 forced).
