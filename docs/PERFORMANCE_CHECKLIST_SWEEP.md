# Performance checklist: the row-by-row sweep of 2026-11-29

Three read-only sweeps went through every open row of the last six route steps and sorted each into a bin. This page keeps what they found in one place: the counts, the measurements still to run (batched), the fixes ranked, and the decisions that are the user's. The sweeps' reports are in the coordinator's `.work\checklist-1129\` (`sweep-onboard-boot.md`, `sweep-nativiser-playtest.md`, `sweep-fps-release.md`). The coordinator has not re-checked every reason; the strict tick rule of [PERFORMANCE_CHECKLIST.md](PERFORMANCE_CHECKLIST.md) was applied again when ticking (see "What was ticked"). Rows live in [onboard and boot](PERFORMANCE_CHECKLIST_STEPS_ONBOARD_BOOT.md), [nativiser and playtest](PERFORMANCE_CHECKLIST_STEPS_NATIVISER_PLAYTEST.md), [60 fps and release](PERFORMANCE_CHECKLIST_STEPS_FPS_RELEASE.md) and [the second tier](PERFORMANCE_CHECKLIST_TIER2.md); each open row now ends with a "Next:" note.

**Bins.** A: closes by a stated reason. B: closes by a measurement that already exists. C: needs one cheap measurement. D: gain left, no decision needed, so it is a fix. E: the user's decision.

**IDs.** Onboard and Boot items keep the sweep's own IDs (`M1`..`M9`, `MB1`..`MB11`, `D-O1`..`D-O5`, `B-D1`..`B-D7`, `E-1`..`E-5`). Nativiser and Playtest items are prefixed `NP-` (`NP-M1`..`NP-M5`, `NP-P1`..`NP-P3`, `NP-D1`..`NP-D10`, `NP-E1`..`NP-E6`). The 60 fps check and Release items are prefixed `FR-` (`FR-C1`, `FR-C2`, `FR-M1`, `FR-M2`, `FR-D1`..`FR-D8`, `FR-E1`..`FR-E6`).

## Counts per step

First-tier and second-tier rows together, as binned. "Ticked" is what this sweep closed (bins A and B that named a file, line or number). Rows left open for any bin carry a "Next:" note.

| Step | A | B | C | D | E | Rows binned | Ticked by the sweep |
|---|---|---|---|---|---|---|---|
| Onboard (other stages) | 3 | 1 | 27 | 8 | 3 | 38 + 4 second tier | 4 |
| Boot to main menu | 0 | 4 | 18 | 13 | 3 | 34 + 4 second tier | 4 |
| Nativiser and benchmark | 2 | 0 | 36 | 1 | 4 | 39 + 4 second tier | 2 |
| Playtest loop builds | 2 | 1 | 16 | 13 | 5 | 33 + 4 second tier | 3 |
| 60 fps check | 1 | 0 | 24 | 5 | 5 | 31 + 4 second tier | 1 |
| Release | 1 | 1 | 6 | 5 | 7 | 16 + 4 second tier | 1 |
| Total | 9 | 7 | 127 | 45 | 27 | 215 (191 first tier, 24 second tier) | 15 |

The Release A count includes the second-tier "Hardware performance counters" row, which was refused (see below). After the sweep: Onboard 11 of 45 ticked, Boot 15, Nativiser 8, Playtest 15, 60 fps check 15 (18 after the report-stage measurements below), Release 30; the second tier stays at 0 of 28.

## What was ticked, and what was refused

Ticked (15), each with its file, line or number written into the row:

| Step | Row | Bin | Reason in one line |
|---|---|---|---|
| Onboard | Distributed computing | A | stage chain `onboard_stages.py:395-415`; census is 88% in one `analyzeHeadless` process (`core/ghidra.py:152`) |
| Onboard | Asynchronous processing | B | only 0.1 s (project) and 0.0 s (machine) run before the disc stage |
| Onboard | Early termination | A | a passing decode check must compare all 489,024 instructions |
| Onboard | Load balancing | A | one stage process at a time (`autoonboard.py:503-544`) |
| Boot | Compression | B | build writes 0.133 GB in 103 s, about 1.3 MB/s, CPU-bound at 90% |
| Boot | Load balancing | B | 17.9 of 20 jobs at once, 90% CPU (PenPen) |
| Boot | Lock contention | B | no job waited on a lock; 0.7 s is registry, wrapper and Python start |
| Boot | Memory throughput | B | largest copy is 193 MB/s over 3,043 files, file-bound |
| Nativiser | Asynchronous processing | A | each stage reads the last one's output (`nativiser_judge.py:139-149`, `:187-191`) |
| Nativiser | Network optimisation | A | main laptop, local files only (`gm_nativiser.py:54,112-113`); reopens if NP-E1 moves it |
| Playtest | Load balancing | A | one recording per go live (`gm_golive.py:74-75,125`) |
| Playtest | Lock contention | A | separate processes, own hash files (`gfx_capture.c:47`) |
| Playtest | Synchronisation overhead | B | 173.9 against 156.1 s was the PNG route; stock hash-mode compare 55.8 s against 56.2 s |
| 60 fps check | Prefetching | A | one sequential whole-file read each (`perf_report.py:57`, `perf_late.py:36`); replay file 0.5 to 65 KB |
| Release | Memory throughput | B | hashing 430 MB/s, deflate 42 MB/s, stored write 580 MB/s |

Refused (1): **Release, second tier, Hardware performance counters** (bin A). The sweep's reason is that all local work is library code (zlib deflate, OpenSSL or `Get-FileHash` hashing) and the two levers are measured under Compression and Multicore, but it names no file, line or number. The row stays open with that note; it ticks once a file or figure is written in. No other bin A or B row was refused.

## Batched measurement plans (bin C)

Every run goes through `tools/jobreg.py` and `tools/bounded.py`, in a card's `.work` folder with `TEMP` and `TMP` inside it, output under 50 MB and deleted after the verdict. All laptop2 runs wait until its current timing run ends. Several steps share one capture, so run those once for all.

### laptop2 (no approval needed)

| Batch | Steps | What one run does | Rows it answers | Minutes |
|---|---|---|---|---|
| M1 | Onboard | One PenPen census wrapped: core use, peak RAM, GC log, Java flight recording, broker stamp, second launch for bundle reuse | Multicore, Memory allocation, Data structures, Compiler optimisation, Lock contention, Resource utilisation, CPU and GPU utilisation, T2 Compile once | 7 |
| M1b | Onboard | Census pinned to P cores, and on 8 threads | Thread affinity, Scaling efficiency | 5 |
| M2 / MB2 / NP-M5 / FR-C1 (counters part) | Onboard, Boot, Nativiser, Playtest, 60 fps | The Raw C review-2 counter capture (instructions, cycles, last-level cache, TLB, branches) over one census, one scan, one `gen_port`, one `cl` compile, one judge runner, one hash-mode replay, one `--report`. Run once; first check `wpr -profiles` and counter support, no downloads | cache locality, bandwidth, throughput, cache hit/miss, T2 counters, in five steps | 15 to 20 |
| M3 | Onboard | Scan and extract I/O cold against warm; buffered and mmap variants in a scratch copy | Zero-copy, Buffering, Prefetching, Memory-mapped files, I/O throughput | 5 |
| M4 | Onboard | Census with Constant Reference off, then Switch off; outputs compared by hash | feeds decision E-1 | 5 |
| M5 | Onboard | Read-only share of functions past `game_end` from finished DC catalogs | Precomputation | 3 |
| M6 | Onboard | `jobreg.py list`: count census runs per workspace | Incremental computation | 1 |
| M7 / MB7 / NP-M4 (laptop2 part) | Onboard, Boot, Nativiser, Playtest | `Get-MpPreference` exclusions on laptop2; `Get-PhysicalDisk` on MAGNUS | SSD / NVMe storage in four steps | 3 |
| M8 / MB8 | Onboard, Boot | One first-run `autoonboard --host laptop2` sync of PenPen (stopped after `disc`), one remote `--only boot` with no change, a zstd -1 ratio of the image | Compression, Network, Synchronisation overhead (Onboard); Network, Synchronisation overhead (Boot) | 10 |
| MB1 | Boot | One repeat `--only boot` with new harnesses, peak RAM sampled, read `boot.json` step keys | Memory allocation, Profiling, Execution time | 7 |
| MB3 | Boot | Re-profile `gen_port` on Power Stone 2 after `73b3c62f`, cold and warm | Data structures, Buffering, Prefetching | 3 |
| MB4 | Boot | Fresh-folder configure with `cmake --profiling-output`; 100 empty compiles with the port's flags | Precomputation, Batch processing | 3 |
| MB5 | Boot | MAGNUS, read only: Saturn boot verdicts and logs per variant | Distributed computing | 2 (MAGNUS) |
| MB6 | Boot | CPU samples during a translate pass's judge (or the Raw C review-2 CPU record) | Pipelining | 3 |
| MB9 | Boot | `tx_8c188422.c` compiled alone, on one P core then one E core, 1,000 s bound each | Thread affinity | 17 |
| M9 + MB11 | Onboard, Boot | Desk work: floors from M1, M2 and MB1 numbers | both T2 Theoretical floor rows | 20 |
| NP-M1 | Nativiser, Playtest | Power Stone 2 card copy: natc build off and on, link seconds, peak RAM, one copy changed, off then on, compare while a third variant builds, one benchmark segment, repeat at `-j 28` | 13 Nativiser rows, Playtest Memory allocation | 35 |
| NP-M2 | Nativiser | `nativiser judge` on 38 copies at 6, 12, 20 jobs with phase stamps, pinned run, unchanged rerun under cProfile, `report` under cProfile | 15 Nativiser rows | 25 |
| NP-M3 | Nativiser | `8c063e26` alone at `/O1` and `/O2`; read dp_judge dispatch order and who writes `raw_memo.jsonl` | Load balancing, Task partitioning, Scheduling, Lock contention; informs NP-E2 | 10 |
| NP-P1 | Playtest | `wpr -start CPU` stack sampling of one hash-mode replay; exe start to first frame; compare pinned to P cores | cache locality, bandwidth, Buffering, Batch processing, Thread affinity; sizes NP-D1 | 15 |
| FR-C1 | 60 fps check | Synthetic run folder at the 5-minute and cap sizes; time `--report` three times each, cProfile, `tracemalloc`, `read_samples` against mmap, `perf_map.Map()` | 11 rows of the check and two T2 rows | 15 |
| FR-C2 | 60 fps check | Call pass twice default and twice pinned to P cores | Thread affinity | 5 |
| NP-P3 | Playtest | Read the next real go-live's push and pack seconds (a measuring run would publish, so none is made) | Compression, Network, Profiling, Execution time | 0 extra |

About 230 minutes of laptop2 in all (Onboard and Boot about 100 including 20 of desk work and 4 of MAGNUS, Nativiser and Playtest about 105, 60 fps check about 25), less where one capture serves several steps. Suggested order: counters once (M2), then the census (M1, M1b, M4), then the build and judge runs, with the two long ones (MB9 17 minutes, NP-M1 35 minutes) last.

### Main laptop (needs the user's yes each time)

| Session | Mark | What | Minutes | Rows it answers |
|---|---|---|---|---|
| Launcher check | `MAIN_LAPTOP_OK=launcher-check` | `launcher_check.ps1` once, read its `seconds` line (NP-P2) | 5 | Playtest Multicore, Asynchronous, Pipelining, Profiling, Execution time, T2 Floor |
| One real 60 fps check | `MAIN_LAPTOP_OK=final-timing` | The Game Monitor's own command on a current-kit build, shortest recording (about 20 s), headless; then read file mtimes, sizes, `segment.json` `others` and the kit's "held ... ms" line (FR-M1). Needs such a build to exist on the main laptop; if none, build it on laptop2 and sync, never build here | 6 | 60 fps Pipelining, Memory allocation, Buffering, SSD, Compression, Scheduling, Resource utilisation, Profiling, CPU and GPU utilisation, I/O, Execution time, T2 Floor; Release SSD |
| Disk-type query | read only | `Get-PhysicalDisk` (NP-M4, FR-M1), seconds; serves Nativiser, Playtest, 60 fps and Release SSD rows | 0 | four SSD / NVMe rows |
| After his own presses | read only | FR-M2: Game Monitor run log start and end and zip size after his next "Check the release first" and next real release. Agents never run these; only his key signs | 0 | Release Resource utilisation, Profiling, I/O, Execution time, T2 Floor |

About 11 minutes of main-laptop run time in two asks (launcher check, final timing), plus read-only queries. A copy of the 60 fps run folder then goes to laptop2 for a `--report` under cProfile (real data, no main-laptop load).

## Ranked fixes (bin D)

Ranked by seconds saved per occurrence. Every fix is behind a switch, default off, proven identical and flipped in its own commit; each proof fits ten minutes. Items that appear in two sweeps are one fix.

| Rank | Fix (IDs) | Size | Steps | Proof |
|---|---|---|---|---|
| 1 | B-D1 slowest objects first: `build.py` writes objects over 30 s beside `game.json`, `port/CMakeLists.txt:135-144` moves them to the front of `txc`, option `PORT_TX_SLOW_FIRST` | about 210 s per fresh Power Stone 2 folder (about 1.75 h a game at 30 folders) | Boot (Multicore, Scheduling, Resource utilisation) | PenPen clean build with the switch on: `.ninja_log` start under 5 s, same objects, one replay 0 differing frames. Seeding the log failed, so the order comes from the source list |
| 2 | B-D2 port-form judge on a repeat boot: a cheap key (translator stamp, `tree_sig`, flags, file SHA-256) before translating; keep unchanged FAIL rows (`dp_judge.py` `one`, 207-243) | about 130 s per boot with new harnesses, plus 4.1 s per unchanged FAIL | Boot (Algorithmic, Memoisation, T2 Work) | `sample300` rows identical off and on, cold and kept, at 1 and 13 jobs; then the checker rule in AGENTS.md |
| 3 | FR-D1 warn before a check that cannot count (`gm_timing.py` `eligibility`/`extra`, setting `warn_stale_build`) | a whole check per stale press: 80.9 to 93.9 s on laptop2 | 60 fps (Early termination, T2 Work) | `extra(game)` shows the warning on a folder with an old-line log, not on a current one; `command()` byte-identical |
| 4 | NP-D3 skip the re-benchmark when the build's copy shas equal the last timed build's (`perf.py` or `gm_timing.py`, key in `segment.json`) | about 69 s per round with unchanged copies | Nativiser (T2 Work) | same sha set returns the stored result; a changed sha re-runs |
| 5 | NP-D3b unbuffer the kit's `frames.txt` and re-land stop-early (`replay_compare.py`) | up to about 55 s per failing compare (half of past compares failed) | Playtest (Early termination) | planted difference stops at the same frame and exits 4 |
| 6 | B-D4 hard-link the judge's harness copy (`dp_judge.mirror` `:82-90`, same volume; first read whether the judge writes inside the harness, `:61`) | about 40 s and 7.8 GB per first boot, about 18 s per repeat | Boot (Zero-copy) | `sample300` rows identical; mirror under 1 GB |
| 7 | NP-D1 word-wide frame hash and no per-frame flush (`port/runtime/gfx/gfx_capture.c:164`); NP-P1 sizes the split first | up to 34 s per compare (about 2.8 h a game at 300 go-lives) | Playtest (Multithreading, SIMD, Zero-copy) | one compare ALL SAME; planted difference exits 4 |
| 8 | NP-D2 = B-D3 `gen_port.py` regenerates only what the changed input touches; `header_macros` set built once (`fn_values.py:92`); `meta.json` read once | 29 s per one-function build on Power Stone 2, 11 s PenPen (about 2.4 h a game) | Playtest (Multiprocessing, Algorithmic, Prefetching, Incremental), Boot (Multithreading, Incremental) | generated folder byte-identical (SHA-256 list) on both games |
| 9 | FR-D2 reuse `calls.txt` for the same exe and recording (`perf_late.py:366-369`, `--reuse-calls`) | 2.6 to 41.6 s per repeat press on his laptop (487 s at the one-hour cap) | 60 fps (Incremental, T2 Work) | two `segment` runs on laptop2, second skips the pass (about 6.9 s), timed `cmd` identical |
| 9a | FR-D7 one shared report speed-up (`perf_report.read_samples`, `perf_late.category`, `perf_late.WAIT_KINDS`), switch `DP_PERF_FAST_REPORT`, default off | 6.0 s a 60 fps check at 5 minutes down toward 1 s (bound), 14.4 s and 1.8 GB at the cap; about 2.4 s of the 5.6 s nativiser report | 60 fps (Multicore, Multithreading, SIMD, Pipelining, Memory allocation, Data structures, Memory throughput), Nativiser (Multithreading, Data structures, Algorithmic) | `late-*.json` identical both ways on the made-up folders, under 3 min |
| 10 | D-O1 disc scan off the critical path (`onboard_dc.Disc` keeps the IP.BIN check, starts `gdrom.scan` as a child, census joins it); also closes the Task partitioning and Scheduling rows | 5.6 s PenPen, 14.9 s Power Stone 2 a game | Onboard (Multiprocessing, Task partitioning, Scheduling) | `disc_scan.tsv`, `disc.log` and census outputs byte-identical on PenPen |
| 11 | B-D6 start the kit compile during the judge (`onboard_dc_boot`, `cmake --build --target <kit libs>` after configure) | at most 13 s per first boot; CHECKED 2026-12-01, not worth it: no kit library target exists (kit sources compile inside `port`, `port/CMakeLists.txt:216`); configure needs `gen_port.py`'s output, which reads the judge's output folder (`--tx`), so starting it during the judge races the judge's files; kit objects include `gen/include/game.h`, which declares every judged function (`gen_port.py:241-249`), so the about 70 objects that include it recompile after any judge that adds functions; a fresh folder's gen 12.2 s plus configure 10.4 s (PenPen) already fill most of the judge's 9 to 30 s tail before a kit object could start, the judge sizes its jobs to the machine, and after a full pre-warm the boot judge does not run at all. Net gain under the 5 s bar; no switch built, no first-boot run made (PenPen's workspace is only on laptop2). | Boot (Multiprocessing, Asynchronous, Task partitioning) | exe byte-identical or one replay; first-boot seconds |
| 12 | NP-D4 = B-D5 flip `--tx-objects` (`txc` as an object library, `PORT_TX_OBJECTS`) once `port.map` translated names are shown equal | 7 s per one-function build on Power Stone 2 (31.8 to 24.8 s), 2.6 to 5.2 s PenPen; costs one full recompile per folder | Playtest, Boot (Incremental) | one replay 0 differing frames; map translated symbols equal |
| 13 | NP-D6 report memo keyed on samples, map and translated C shas (`nativiser_report.py`) | 5.6 s per unchanged re-click | Nativiser (T2 Work) | `report.json` byte-identical with memo on and off |
| 14 | D-O3 decode check inside the setup launch (`core/ghidra.py:137-156`), LANDED c7c473da 2026-11-30 | about 5 s a game; measured 10.5 to 11 s | Onboard (Batch processing) | PenPen census: `catalog.json` and `decode_check.tsv` byte-identical |
| 15 | B-D7 = NP-D8 default compile jobs 1.4 x cores in `build.py` | 4.5 s per clean PenPen build (about 2 min a game) | Boot (Scaling efficiency), Playtest (Scaling efficiency) | timing only, outputs unchanged |
| 16 | NP-D5 flip `--keep-sides` after one `--verify-kept` run | 3.0 to 3.4 s wall and half the CPU per go-live | Playtest (Memoisation, Precomputation, Task partitioning) | `--verify-kept` match, planted difference exits 4 |
| 17 | D-O2 numpy counts in the scan (`gdrom.py:138-172`) | 3 to 4 s of CPU a game; 0 of wall time once D-O1 lands | Onboard (Multithreading, SIMD) | stdout and tsv SHA-256 equal on both discs |
| 18 | D-O5 census after the boot file alone (extract overlap landed 3fbc7020, median 0.35 s; the census join not built) | 1.7 to 5 s a game | Onboard (Pipelining) | catalog identical; `game-data` file count |
| 19 | FR-D6 resident PowerShell (sweep recommends leave: the bounded separate process and its own log are worth more) | 0.2 to 0.3 s a press | Release (T2 Compile once) | none proposed |
| 20 | FR-D5 per-entry parallel deflate (sweep recommends leave: needs a raw-entry zip writer) | 0.09 s a release | Release (Multicore, Multithreading, CPU and GPU utilisation) | none proposed |
| 21 | FR-D3 dropped (2026-11-29): the extra copy costs 0.004 s at the cap and `mmap` is 0.03 s slower | 0 | 60 fps (Zero-copy, Memory-mapped files, both ticked) | none |
| 21a | FR-D8 cache the parsed `.map` by its stat (`perf_map.Map()`) | 0.2 to 0.28 s a check | 60 fps (T2 Compile once) | `late-*.json` identical both ways |
| 22 | FR-D4 stream the zip hash (`package_release.py:80`, `hashlib.file_digest`) | 0.002 s at 3.7 MB; peak memory drops by the zip size | Release (Memory allocation) | SHA256SUMS byte-identical on PenPen's zip |
| 23 | D-O4 census script seconds into `game_setup.json` (`core/ghidra._headless`) and NP-D10 phase seconds from `nativiser_judge` and `report` | 0 s; they make per-script and per-phase cost visible and close measuring rows | Onboard Profiling; Nativiser Profiling | PenPen census keys sum to `ghidra_setup.seconds` within 10 s; output unchanged apart from the new field |

Seen on the way, not a row: `perf_trace.c:124-131` opens and writes the ticks file but never calls `fclose`, so a run ended by `TerminateProcess` (the tool's timeout) loses its tail. A one-line fix to land with the FR-D items. Also, 2c7fbdc6 (release checks once) and 37428359 (300 s sample warning) are on `private/game-monitor` only, not on `private/master`.

## The user's decisions (bin E)

Sixteen distinct decisions in this first table (18 sweep IDs; E-3 and NP-E5 are one decision, E-4 and NP-E6 are one). Sizes are per occurrence.

| # | Decision in one sentence | Saving | Rows it closes |
|---|---|---|---|
| E-1 | Should the census switch off Ghidra's Stack analyzer, which on PenPen gave identical census outputs (and Constant Reference and Switch analysis too, if M4 shows identical outputs)? | 19.2 s a game now; up to about 44 s more | Onboard Algorithmic complexity, T2 Work |
| E-2 | Should design days be spent reusing census results across games, when at most 6.8% of the bytes repeat? (sweep recommends no) | at most about 9 s a game | Onboard Memoisation |
| E-3 = NP-E5 | May a compiler cache (sccache-style) be installed and trusted with MSVC on the build machines? | up to about 745 s per fresh Power Stone 2 folder, about 95 s PenPen | Boot T2 Compile once; Playtest Scheduling, Resource utilisation, T2 Compile once |
| E-4 = NP-E6 | May boot-check builds, or the one pathological function, be compiled at a lower optimisation than the play build? | up to about 500 s per fresh Power Stone 2 folder, 47 s PenPen (measured 2026-11-29: the one slow file alone takes 499 s and gates the build's end even with slow-first on) | Boot Compiler optimisation; Playtest Compiler optimisation |
| E-5 | May the headless boot run end at the 600-vertical-blank pass line instead of 20 s, at the cost of a shorter STUB list (Power Stone 2 found 19 stubs in 20 s)? | 19 s per boot | Boot Early termination |
| NP-E1 | Should the Nativiser button and the Go live compare run on laptop2 instead of your laptop (only the launcher check stays on yours)? | about 56 s of game load per go-live off your laptop; lets variant builds run side by side | Nativiser and Playtest Distributed computing **Answered 2026-12-02: "On this laptop" (no move).** |
| NP-E2 | Should the nativiser judge give each function its own time limit, shorter than the whole run's 40 minutes? | most of a stuck function's time (one ran past 270 s) | Nativiser Early termination **Answered 2026-12-02: "YEs".** |
| NP-E3 | Should the judge keep a passed copy when only parts of its runtime that the copy does not use have changed? | about 1 s per copy re-judged after each runtime change (about 40 s for 39) | Nativiser Memoisation **Answered 2026-12-02: "No".** |
| NP-E4 | May the game's build use profile-guided optimisation, proven by replay only, since the judge cannot compile that code? | unknown until tried | Nativiser T2 Compile once |
| FR-E1 | Should the 60 fps check time only the game's heaviest section (a template cut from the recording) instead of the whole recording from the start? | up to 5.1 min a check on repo recordings | 60 fps Algorithmic complexity, Precomputation |
| FR-E2 | Should the call-counting pass (for the nativiser only) run on laptop2 instead of your laptop? | 2.6 to 41.6 s of your laptop per check (8 min at the one-hour cap) | 60 fps Asynchronous processing, Task partitioning |
| FR-E3 | When you press the check again on an unchanged build and recording, should it show the kept result instead of timing again? | a whole check per repeat press; cost: run-to-run noise no longer seen | 60 fps Memoisation |
| FR-E4 | Should the release zip use faster, lighter compression (level 1)? | 0.61 s a release, zip 2.0 MB larger | Release Compression |
| FR-E5 | Should the publish and signing scripts be changed: hash once, ask GitHub once, find the draft from the create command's output, keep the dry run offline? | 0.027 to 0.054 s + one round trip + 0 to 30 s a release | Release Algorithmic, Memoisation, Precomputation, Network, Synchronisation overhead, T2 Work |
| FR-E6 | Should the 60 fps report use a coarser sample rate (halve the samples), trading ranking resolution for report time? | 2.7 s a check per halving (6.0 s at 5 minutes against 3.4 s at half) | 60 fps Reduced precision |
| E-J1 | Should the judge's C junk run take only the fit vectors (`judge_junk_fit_only`, about 20 lines in `core/junk_ram.py` plus 2 in `dp_judge.py`)? It is a judge change (`docs/LESSONS.md:19`): PASS can become FAIL on functions with 5 or more hangs (more vectors judged), one output-cap artefact FAIL can become PASS, and the judge stamp moves, so every game is re-judged once. | PenPen 8c0e0634 306 s to about 5 s (expected, not measured) | Raw C Memoisation, T2 Work |
| E-J2 | Should FAIL rows be kept in the judge memo (`docs/LESSONS.md:17`, "A FAIL is never kept")? Needs a self-check bypass and never keeping time-out FAILs. | 0.98 s per unchanged FAIL on PenPen (22.5 s for 23) | Boot T2 Work |
| E-J3 | Should the judge shorten a long function (Power Stone 2 8c038028: 123 s, 95% of the strict phase) by splitting its vectors across several runners, or by keeping the junk answer key (`build/junk_ram`) between judge runs? Both are judge changes (mutation and regress gates; any `core/*.py` edit moves the judge hash and re-judges every game's kept PASSes once). The pass overlap itself is ruled out by code (`core/check.py:370`). | up to about 58 s a run on that game (not measured) | Nativiser Multicore, Scaling efficiency, Amdahl and Gustafson |

Seven more questions were found written in rows but missing from this table (2026-11-30, from the closable-rows read; the count above is unchanged). Each is a user decision; the rows named stay open until it is answered.

| # | Decision in one sentence | Saving | Rows it closes |
|---|---|---|---|
| E-C1 | May agents use laptop2's elevated ssh session for `xperf -pmcsources` kernel counter captures (processor counters need administrator rights; the session already has them)? | unknown until captured | the 13 counter rows: Boot CPU cache locality, Memory bandwidth; Nativiser CPU cache locality, Memory bandwidth, Memory throughput; Playtest CPU cache locality, Memory bandwidth; 60 fps CPU cache locality, Cache hit/miss rates; second-tier counters for Raw C, Boot, Nativiser, Playtest |
| E-G1 | May Ghidra's scratch project live in a folder outside `.work` (it refuses a path containing `.work`, and a `subst` drive is resolved back to the real path)? | unblocks the Onboard census batches | three Onboard second-tier rows, M1, M1b, M4 |
| E-G2 | May the Ghidra broker cap on laptop2 go from 5 to 8 (PenPen 640 functions: 88.6 and 85.7 a minute at 5 against 103.8 at 8, +21%)? | about 21% of prepare time on laptop2 | Raw C Multicore, Pipelining, Resource utilisation |
| E-R1 | Should a decode cache be built (decode 45.1% and p-code generation 30.4% of 103,982 emulation samples; it changes what the engine consults)? | up to 7.2 s a function | Raw C Algorithmic complexity, T2 Floor, T2 Compile once |
| E-S1 | May the 47.5 MB `tmpNNNN.ps` buffer Ghidra writes per server start be accepted as not removable without patching Ghidra, and may judge scratch on laptop2 get a virus-scanner exclusion (0.035 to 0.045 s a function)? | 0.035 to 0.045 s a function; 47.5 MB written per server start | Raw C I/O throughput and latency |
| FR-E7 | May a 60 fps check stop once pass or fail can no longer change (a run that is clear at minute 1 now plays to the end)? | up to most of a check | 60 fps Early termination |
| E-O1 | Should the four oracle switches (`ghidra_ctx_cap`, `oracle_step_memo`, `oracle_tail_memo`, `oracle_small_memo`) be turned on for existing ports? Each game's stamp moves once, so each needs a restamp (`tools/restamp_flags.py`). | prepare 77.0 to 36.4 s a function on the Tech Romancer sample | Raw C Incremental computation; every existing port. **Answered 2026-11-30: yes**, see [the night file](PERFORMANCE_CHECKLIST_SWEEP_LANDED_1130_NIGHT.md), "Oracle switches on for existing ports" |

Rows closed by the same decision stay open together until it is answered.

## Measured 2026-11-29 (Boot, Onboard)

A measurer's runs on PenPen on laptop2, each once, not re-run by the coordinator; the report is `.work/checklist-1129/boot-rows-measured.md` (not committed). The boot ran on a slim copy without harness `.txt` files, so it was not a clean PenPen build (7 harnesses made the judge run).

- **Ticked, Boot (4):** Profiling and hotspots and Execution time (boot.json keys are 96.1% of a 399.5 s wall), Memory allocation (1.85 GB tree peak, 8.7 GB worst compile bound, 22 GB free), Prefetching (126 reads, 5.9 MB, about 0.02 s; most inputs were still in the OS cache).
- **Ticked, Onboard (3):** Incremental computation (one census per real game project on laptop2; the main laptop and MAGNUS registries not read), Prefetching (cold scan costs 0.11 to 0.27 s), I/O throughput (153 MB cold in at most 0.27 s extra).
- **Left open with a size:** Boot Data structures and Buffering (about 4 s file handling plus 1.5 s regex per `gen_port.py` run, under B-D3); Batch processing (at most 12.7 s per clean PenPen build, about 18 s Power Stone 2); Pipelining (up to about 885 s per first boot, from the Raw C CPU record, not run today); Precomputation (configure 6.6 to 7.7 s per fresh folder, vcpkg split not taken); Algorithmic complexity (the repeat boot's judge took 366 s against the 130 s estimate, possibly overstated by the missing `.txt` files; B-D2 keeps or gains rank). Onboard Buffering and Memory-mapped files (about 0.5 s a game), Zero-copy (about 0.3 s a game), Precomputation (needs FID match counts; the catalog has 0 functions past game_end).
- **Blockers:** the Onboard census batches (M1, M1b, M4 and the rows they cover) could not run: Ghidra refuses a project path containing `.work`, and the pipeline resolves a `subst` drive back to the real path. A scratch census needs a folder outside `.work` (for example `ghidra_dir` set to a scratch folder beside the repository): waiting on the user. Counter rows (M2, Boot cache locality, bandwidth, T2 counters) need the per-processor capture parser rebuilt. Remote-sync rows (M8, MB8: Compression, Network, Synchronisation) need the main laptop to drive `autoonboard --host laptop2`. SSD rows (M7, MB7) and Distributed (MB5) wait for MAGNUS (unreachable). Thread affinity (MB9) was skipped by the brief; M9 and MB11 (T2 floors) wait on M1, M2 and MB1.

## Measured 2026-11-29 (60 fps check, Playtest, Nativiser)

A measurer's runs on laptop2, each once, partly on made-up run folders (kit-format files at the 5-minute size and the cap), not re-run by the coordinator; the report is `.work/checklist-1129/pt-fps-rows-measured.md` (not committed).

- **Ticked, 60 fps check (3):** Memory bandwidth (the whole copy chain costs 0.067 s at the 128 MB cap), Zero-copy processing (the extra copy 0.004 s, `mmap` 0.03 s slower), Memory-mapped files (same). FR-D3 is dropped. No proposed tick was refused.
- **Report stage:** 6.0 s a check at the 5-minute size (59.5 MB), 14.4 s at the cap (128 MB), with a 1.8 GB peak of Python heap at the cap (about 850 MB at 5 minutes). It is linear, 5.0 to 5.6 us a sample, and runs on his laptop after the call pass.
- **New fix FR-D7** (one shared report speed-up for the 60 fps and nativiser reports): (a) decode samples in bulk and keep columns, about 2 s of the 6.0 s (decode 2.28 s, 6.87 s at the cap); (b) cache `category` by its inputs and precompile the wait patterns, about 3 s at the cap (inferred); (c) optionally split by time range across processes, up to about 4.5 s at 5 minutes (a bound); (d) lower the peak from 1.8 GB. It also takes 43% of the nativiser report (about 2.4 s of 5.6 s). Old FR-D3 is dropped. New FR-D8: cache the parsed `.map` (0.28 s a check).
- **NP-D1 (frame hash) measured**, Power Stone 2, 15,990-blank recording: replay 52.5 s plain, 125.6 s with frame hashes; read-back and hashing 73.1 s, 4.6 ms a frame; about 27 s a go-live on a 5,855-blank recording. The audio dump costs 0.8 s, not a gain.
- **New decision FR-E6:** halving the samples saves 2.7 s a check (see the decisions table).
- **Not reached, and blockers:** FR-C2 (no counter-capable Power Stone 2 build on laptop2); NP-M1 peak RAM, NP-P2 and NP-P3 (main laptop, or they would publish); Nativiser M1, M2, M3, M5 (out of time). No counter tool is installed, so every counter row stays blocked; `wpr` and the virus-scanner exclusions need admin; no PenPen recording and no kept nativiser data exist on laptop2 (the Nativiser button runs on the main laptop); main-laptop sessions wait for the user.


## Measured 2026-11-29 (Nativiser)

One measurer's runs on Power Stone 2 on laptop2, kit 21e97035, one run each, headless; the coordinator has not re-run them. The nativised build, the benchmark and the compare were NOT run (M1 not reached).

| Stage | Wall | Note |
|---|---|---|
| `nativiser report` | 5.6 s (10.7 s under the profiler) | `scan_c` is 8.55 of 10.6 s profiled, about 4.5 s real |
| `nativiser apply`, 49 copies | 1.53 s | 0.031 s a copy |
| judge fixed cost (nothing to run) | 2.05 s | 1.38 s is `tx_port.judged` hashing 6,710 translated C files |
| judge of 49 copies from nothing, `/O2`, 6 jobs, 300 s limit | 322 s, 548 MB peak | 27 PASS, 2 FAIL, 20 cannot judge (18 no harness, 2 timeout) |

- **Hot set is 50 functions, not 39** (49 without 8c063e26). 18 of the 49 have no harness in that workspace, so a run judges 31.
- **Three functions run past 300 s at /O2:** 8c063e26, 8c02e440, 8c039014. The 6-job wall is set by the 300 s cap. Next: the user's decision on a per-function limit.
- **FAULT:** the nativiser judge exits 0 when every function reports "cannot judge" (boot file missing at `<game>rtifacts\disc`, dp_judge stops in `mirror()` with FileNotFoundError).
- **Ticked (6), each by a number:** Lock contention (under 0.01 s a run), Buffering (report I/O 0.43 s profiled, 0 MB from disk), Prefetching (7.6 MB of inputs, 0 MB from disk), Memory-mapped files (open 0.19 s for 1,219 files), Compression (259 MB in 322 s), I/O throughput (under 1 MB/s). Buffering, Compression and I/O throughput leave a bound of 0.2 to 0.3 s, above the 0.1 s rule for C rows; they were ticked on the instruction to take the measurer's proposals, so the coordinator may want to reopen them.
- **Open, with next steps:** the `scan_c` regex fix (about 4.5 s a round); re-hashing 6,710 translated C files (1.38 s of the 1.95 s fixed cost); judge order is by address, not cost.
- **Groups not reached:** M1 (natc build, benchmark, compare), the 12, 20 and pinned job-count runs, the long function alone at /O1 and /O2.

## Landed 2026-11-29 (63471759)

Moved to [PERFORMANCE_CHECKLIST_SWEEP_LANDED_1129.md](PERFORMANCE_CHECKLIST_SWEEP_LANDED_1129.md) (no new ticks; Nativiser Buffering, Compression and I/O throughput were reopened there).

## Fixes tried 2026-11-29 (evening)

Fixers' proofs on laptop2; the coordinator checked the commits are on master and has not re-run the trials.

- **FR-D7 report speed-up: TRIED, NOT LANDED.** Bulk decode: 60 fps report 6.3 to 6.47 s at the 5-minute size (peak 938 to 1,210 MB), 15.0 to 12.7 s at the cap (1,972 to 2,546 MB); nativiser report 4.76 to 4.93 s and 11.6 to 9.9 s. Key cache: slower everywhere. Output byte-identical in every version. Cause: one 8-field tuple per sample that every consumer of `read_samples` relies on; what would help is column-shaped samples through `perf_late.analyse`, `nativiser_report.scene` and `nativiser_threads` (a bigger change), and about 2.4 s at the cap is `json.dumps(indent=1)`. Rows stay open.
- **Bench blank-line crash fixed** (db0c77c2). The "kit never closes the frame-timing file" note was wrong: `perf_trace.c` already closes it.
- **NP-D1 frame hash version 2 LANDED, opt-in** (489aa66a; `--dump-hash-v 2` / `--hash-v 2`; version 1 stays default). Power Stone 2, 5,855-blank recording, 5,823 frames: plain replay 20.62 s, v1 47.02 s, v2 27.04 s (hashing overhead 4.53 to 1.10 ms a frame, down 76%, about 20 s a side). v1 `frames.txt` byte-identical before and after; two v2 runs identical; v1 and v2 group frames alike (5,359 distinct each) and report the same 1,397 differing frames on an altered recording; a v1 side against a v2 side is refused (exit 7). Go live NOT switched to v2 yet (both the live build and the candidate must be built on 489aa66a or later). The 1a timer split did not print (exit path); split inferred: read-back at most 1.10 ms, copy plus v1 hash at least 3.43 ms.
- **From the code review** (`build-compare-fix-briefs`, worked out from code, not measured): slow-objects-first is buildable (cherry-pick of perf-boot plus a `build.ninja` order check), about 210 s per fresh Power Stone 2 folder; port-form judge should translate in processes (about 130 s per repeat boot, 170 s per first boot); the 366 s "repeat boot judge" figure recorded earlier is WITHDRAWN (the scratch copy lacked harness `.txt` files, so every memo key missed); hard links for harness and packets only (about 35 s and 7.8 GB once per game); `gen_port.py` partial redo not to be built as stated (the 29 s figure predates two fixes; narrow version 3 to 8 s per one-function build).
- **Frame hash v2 ASan proof attached** (empty commit e0ab75c9). Power Stone 2, Toy Commander (game d3118082, the parent of its live commit, because the live one needs a kit key not on master), Spawn and Robo Pit: plant caught on all four; 3,000-blank replays with hash v1 and v2 (Robo Pit: 3,000-frame route) with 0 ASan errors. An earlier Power Stone 2 ASan run that hit the watchdog showed 9 pre-existing stack-buffer-underflow reports in the watchdog's own logging (`port/runtime/main.c:110` and `:72`), not in the hash code: an open kit fault, not fixed.
- **Port-form judge translates in processes** (`--translate-procs`, on by default; 44ec53ba, 5f421339). PenPen 600-function sample, 12 jobs: kept run judge stage 16 to 5 s (22.7 to 10.4 s wall), cold run 130 to 120 s; 600 of 600 rows equal on every field but timings, 600 translated files byte-equal, memo equal. Smaller than the review's 130 to 170 s estimate; not measured on a real boot. Saturn, GameCube and Xbox 360 judges unchanged.
- **Slow objects first** (`--tx-slow-first`, default off; e575431e, dbf7ab43, 21e97035). Order proven on PenPen (listed objects at positions 0 and 1 of 4,519 with it on, 1069 and 658 off; link input set identical). **Measured on laptop2** (fresh Power Stone 2 build folders with `--engine`, kit 21e97035, one run each, noise unknown; the coordinator has not re-run it): switch off 766.5 s total / 734 s compile, `tx_8c188422` started at 211 s and finished at 711 s (499 s); switch on 740.9 s / 707 s, started at 0 s and finished at 684 s (684 s, because it shares the CPU with 19 other compiles). Gain about 26 s per fresh folder (3.5%), NOT the estimated 210 s. Order check line: "tx-slow-first: build.ninja starts txc with the 6 listed objects" (only 6 objects were listed in the on run). The one slow file still gates the end of the build: with the switch on, fewer than 4 compiles were in flight for 459 s in total. The remaining gain on a fresh Power Stone 2 folder is that one file (several hundred seconds); the levers for it (lower optimisation for that file, or splitting the function) are the user's decision or a translator work order. `--tx-slow-first` stays default off (gain inside unknown noise). A plain (non `--engine`) Power Stone 2 build at that game commit fails in `gen_port` ("game.json wide_cull 8c18bf20: no function the port declares there").
- **Judge harness and packets hard-linked, not copied** (`targets/dreamcast_sh4/translator/tools/harness_link.py`, on by default, `--no-link-harness` gives copies; 3633807c; fixer proof on laptop2, PenPen 600-function sample, the coordinator has not re-run it). Traced by reading: the Dreamcast runner opens `vectors.txt` read-only and writes only `actual.txt` in the build folder; `state` files and `project.json` stay copies. First set-up on 600 functions: copy 5.0 s and 0.642 GB, link 2.4 s and 0 GB (4,231 files); scaled to PenPen's 5,649 harnesses about 47 s / 6 GB to 23 s / 0 GB (estimate). Repeat set-up 1.0 vs 1.1 s (no gain from links; `tree_sig` now one stat per file: 1.16 to 0.37 s per side on 1,200 folders, about 22 to 7 s a whole game, estimate). Verdicts 600 of 600 identical (598 PASS, 2 FAIL), memo keys the same, all 4,276 source files' SHA-256 unchanged; built-in check after each run (caught a deliberate write through a link in a small local trial). Not run: the copy fallback across drives; a whole-game first boot. The judge's stamp did not move. Existing mirrors stay copies until deleted and remade.
- No row ticked: every one keeps a measured or inferred gain.

## Second list read 2026-11-29

A read of the code for the 14 rows "Work that need not be done" and "Compile once, reuse" (worktree game-monitor 9f10e75d; nothing run). The inventory is in each row of [the second tier](PERFORMANCE_CHECKLIST_TIER2.md); no row ticks (0 of 28). "Unconfirmed" means not read in code.

Laptop2 measurements still needed (eight, each 8 min or less; batch A about 36 min through jobreg and bounded):
1. Boot repeat with no change: does jobreg answer NOT RUN for the boot build command (`onboard_dc_boot.py:368`), and is the 20 s run repeated (3 min).
2. Port-form judge kept run with FAIL rows on the 600 sample, `--all --memo`: FAIL rows judged again and seconds (5 min).
3. One `perf.py segment`, fixed clock and headless, on PS2's kept copies: turns NP-D3's 69 s from a division into a timing (6 min).
4. `replay_compare --verify-kept` once on PS2: unblocks the NP-D5 switch (4 min).
5. Raw C rerun on the 58/60 sample with all PASS: translator and prepare invocations on the second pass (queue skip unconfirmed, `core/targets.py`) (5 min).
6. `restamp_flags.py` dry run (no `--apply`) on a whole Tech Romancer copy: stale count and refusals (5 min).
7. Runner compile share: 58 sample at 1 job, build ms with the harness side prebuilt by hand against not (8 min).
8. Batch B: split NP-M1's 35-min natc rebuild into natc off and on (8 min).
Blocked: M1 and M4 need a `ghidra_dir` outside `.work` (the user); NP-P2, NP-P3, FR-M2 and the launcher rebuild need the main laptop (his yes).

Three fix candidates, not in the ranked list above (each only after its measurement):
- Boot verdict kept when exe SHA-256, disc and run arguments equal the last boot's: about 20.9 s per no-change `--only boot` on PS2; about 30 lines in `onboard_dc_boot.Boot.run`; only if measurement 1 shows jobreg does not already skip it.
- Boot judge passes only `unjudged()` plus the memo, not `--all` (`onboard_dc_boot.py:303`): about 5 s at 600 scale, about 40 s at PenPen scale (scaled); about 15 lines; the kept rows must still be listed (check).
- Memo keeps FAIL rows under the same key (`verdict_memo.RawPass`): 4.1 s per unchanged FAIL; about 40 lines; the checker rule in AGENTS.md applies.
Smaller: `segment.json` records the exe and recording SHA-256 (about 10 lines at `perf_late.py:346`, the key for FR-D2 and FR-E3); onboarding writes the proven memo switches on for new Dreamcast games (about 10 lines, about 1.5 s a function; where project.json is written is unconfirmed).

## Second-list batch measured 2026-11-29 (night)

One measurer's single run on laptop2, under another user's load. Wall times are not comparable between runs; not re-run by the coordinator. Bench clone 3633807c, PenPen copy, every heavy run through jobreg.

- **M1, boot repeat with no change (PenPen copy):** baseline 153.3 s; repeat with nothing changed 2.9 s, jobreg `NOT RUN: this job already finished`, port.exe and port.log not rewritten. Build, run and symbolize are already skipped, so a "verdict kept" fix would gain nothing. A repeat with one translated `.c` changed (count the same) was also NOT RUN: a correctness gap, fixed below. The copy's port faulted at start (c0000005), so the 20 s run was not exercised.
- **M6, restamp dry run:** Tech Romancer's laptop2 workspace holds only the 58-harness sample, so no whole-game proof there. Whole PenPen, scope `ghidra_ctx_cap`: no refusal, 5,433 current with the switch off, 5,413 to restamp without a prepare, 119 stale for other reasons (5,552 counted of 5,649 meta.json; 97 not looked into). About 28.6 h of prepares not needed. The `--apply` half is not done: byte-equality on a whole game is unproven.
- **Not run:** port-form judge kept run with FAIL rows, raw C rerun on the sample, runner compile share and the Ghidra second-slot trace (out of the 45-minute budget). Segment reuse and `--verify-kept` on Power Stone 2: laptop2 holds no Power Stone 2 port build or kept copies, so they need another place.

### Fix that followed: the boot build's job key (fixer's proof, PenPen copy, laptop2, 3c2e7a7b)

The Dreamcast boot build's job key carried only the count of translated files (`tools/AutoOnboard/onboard_dc_boot.py`), so a changed translated `.c` with the same count reused the old exe and verdict. The key now carries `tx_key` (`tools/AutoOnboard/onboard_dc.py`): one stat per file (name, size, mtime-ns) of `port/game.json`, the `results_translated_sp_*.json` files and every `translated_sp/*/*.c`, via the judge's `harness_link.tree_sig`; 0.375 s for 4,544 files.

- No change: NOT RUN, 2.9 s, `reused: true`.
- One file's content changed, count the same: build ran, 29.9 s.
- Reverted: build ran again, 29.9 s (by design: the mtime is new and the build folder held the changed build).
- `boot.json` gains `reused` and `build seconds of`.
- Still not in the key: the readable C, the catalog and the registry that `gen_port.py` also reads (:281, :336). Next: decide whether they belong in it.
- Each existing game's first boot after this rebuilds once.
- The port on that copy faulted at start in every run (c0000005), so the roughly 20 s run stage was never timed.

## Second-list batch 2 measured 2026-11-29 (night)

One measurer's run on laptop2 at 3633807c, under another user's load (26 to 33% CPU busy); wall times are not comparable, only bytes, counts and summed per-function seconds are used. Not re-run by the coordinator. No tick; counts unchanged (138 of 177; second tier 0 of 28).

- Item 1, Raw C I/O (Tech Romancer, 60 functions, 5 slots): the second ~47 MB per slot is traced. The slot copy also copies the master's previous version `db.3.gbf` beside `db.4.gbf` (95 MB a slot, not 47.5), and Ghidra writes a 47.5 MB `tmpNNNN.ps` change buffer at each server start, deleted at close. Nothing is written per function. Row stays open. Next: slot copy without the superseded version file; whether the buffer can go without patching Ghidra.
- Item 2, restamp `--apply` (Tech Romancer, 58 harnesses): stamps 58/58; `vectors.txt`, `expected.txt`, `oracle_summary.json` byte-equal 58/58 against fresh prepares; only the 38 restamped `meta.json` differ (`oracle_refresh` note). Coordinator's decision: open, 58 harnesses is not a whole game. Next: one `--apply` on a PenPen copy.
- M2 (PenPen, 600 functions, two passes): the memo kept 571 of 571 PASS; the 23 FAIL rows were judged again at 0.98 s each (22.5 s summed; the 4.1 s quoted before is replaced); kept PASS rows were still re-translated (20.3 s summed); both passes hit the 230 s bound with 599 of 600 rows; the memo key includes the `--out` path. Open.
- Did not run: M7 (out of budget); M5 (needs a queue run twice on a copy, or a bench option to prepare twice).

## Slot copy fix 2026-11-29 (night)

The fixer's proof ran on laptop2 (landed as 69b56eff on `private/master`); the coordinator did not re-run it.

- Cause: `_refresh_copy` in `core/ghidra.py` copied the whole master, so each `~XXXXXXXX.db` folder came over with every `db.N.gbf`. On Windows Ghidra cannot delete the old version while it is still open after a save, so the master keeps the older file.
- Evidence that Ghidra reads only the highest `db.N.gbf`: Ghidra 12.1.2 source, `Database.scanFiles` ("keep current version only"; current version is the highest N) and the `LocalManagedBufferFile` constructor, which opens `getBufferFile(getCurrentVersion())`. A read-only open and dump of a full copy and a current-only copy gave byte-equal dumps (7,463 lines).
- Fix: switch `ghidra_slot_current_only` (on; `core/ghidra_slotcopy.py`) skips every `db.N.gbf` below the highest N. Off gives the full copy. A built-in check falls back to a full copy if the newest file is missing.
- Saved: about 47.5 to 49.7 MB per slot when the master holds an older version (about 238 MB per catalog change at 5 slots). Seconds not measured.
- NOT proven: a served-prepare run on a master that really holds an older version (only the direct read-only open and dump compare covered that; the bench master held one version, so it skipped nothing); the full-copy fallback.
- The 47.5 MB `.ps` change buffer per server start cannot be avoided without patching Ghidra: `LocalManagedBufferFile` lines 197-198 call `startPreSave()` on any update open, and `HeadlessAnalyzer.java:1187` opens the program with `getDomainObject(this, true, false, ...)`, an update open. `-readOnly` (`core/ghidra_server.py:87`) only stops the save. The only other way is a TcServe redesign that opens its program read-only (untested).
- Restamp on PenPen did not run: the tool's stamp scan of 5,649 harnesses ran past 300 s (itself a cost). Next: time the scan and see why.

## Slot copy proven, restamp on PenPen, judge memo review (2026-11-30, night)

Measured on laptop2 and by reading the code; the coordinator did not re-run any of it.

- Slot copy through the real served prepare (`prepare_list --serve --slots 5`, 20 functions, master holding `db.1.gbf` beside `db.2.gbf`): switch on vs off, 20 of 20 harnesses byte-equal (stamp, `vectors.txt`, `expected.txt`, `oracle_summary.json`, `meta.json`). Saved 49.7 MB a slot (248.6 MB at 5 slots). No missing-version, recovery or exception lines in the logs. The fallback to a full copy was seen working on a deliberately broken copy.
- Restamp `--apply` on whole PenPen, `ghidra_ctx_cap` only: 5,408 restamped, 119 stale for other reasons, 5 callers left stale, 0 refused (sample 20 of 20 identical). 60 of 60 fresh prepares of restamped functions were byte-equal on stamp, `vectors.txt`, `expected.txt` and `oracle_summary.json`; `meta.json` differs only by the tool's `oracle_refresh` note.
- The restamp scan costs 52.7 ms a harness (293 s on PenPen). 23.4 of 26.2 s profiled sit in `oracle_stamp.file_hash`, which re-checks the same ~87 script files (path resolves and stats); `stamp_of` recomputes `common()` and `scoped_hashes` for every stamp. Memoising `file_hash` for one scan measured about 11x faster (26.9 s for all 5,552) with the same results on the first 500. A fix is being built.
- Judge memo review (reading only), four items in the recommended order: (4) one of 600 rows is missing at the 230 s bound, so one function was still inside the judge when the run was killed; the likely step is the junk pass (worst case about 920 s for one row), unconfirmed, one `--jobs 1` run settles it. (1) Every kept PASS row is translated again (20.3 thread-s per 600, about 200 on PenPen): cause, nothing records what the translator was given; fix is a translation key file beside the memo with a built-in 1-in-50 re-check, no `core/` file touched. (2) All 23 FAIL rows are judged again (22.5 thread-s): the memo keeps PASS rows only. Keeping FAIL rows needs the user's decision, because `docs/LESSONS.md:17` says "A FAIL is never kept"; it also needs the self-check to skip the memo and timeouts never to be kept. (3) A different `--out` keeps 0 rows: the config's `binary_path` is in every key; fix is to hash the binary's bytes instead, which moves every judge stamp once, so it rides with the next `core/` change.

## Landed 2026-11-30 (night)

Moved to [PERFORMANCE_CHECKLIST_SWEEP_LANDED_1130_NIGHT.md](PERFORMANCE_CHECKLIST_SWEEP_LANDED_1130_NIGHT.md) (the 2026-11-30 night landings: c3d5d3d2, 5a4f7c13, a3059c77, 968fe188, 80be1828, d4aa3141, b15e8e07, 551c1777, boot pre-warm and the others; counts unchanged at the time).

## Limits

- Each figure is one run, mostly on laptop2, which is not a verdict machine. A C row ticks only when its measurement leaves under 0.1 s of gain, or moves to D with the size measured.
- The Onboard and Boot sweep rests on code at `private/master`; the Nativiser, Playtest, 60 fps and Release sweeps also read `private/game-monitor`. Nothing was run, built or published by the sweeps or by this page.
- Decompiling and game work stay on hold until every row in both tiers is ticked (the user, 2026-11-29).

## Batch Q1 and Go live v2 attempt (2026-11-30, night)

Both are runs on laptop2 by a measurer and a fixer, not re-run by the coordinator.

- **Prepare order (Q1).** The 120 longest re-prepared PenPen functions, 5 slots. Longest-first made the makespan slower: ON 138.8 and 142.7 s against OFF 134.2 s (one valid OFF run; OFF2 is excluded for a 100% load spike at its start). The last finisher, 8c0351f4 (about 28 s), waits on a 1.0 s callee, 8c030af8, which longest-first starts late. All runs end 13 to 21 s (10 to 15%) above a balanced finish. Harness files are byte-equal 480 of 480. The slots show 180 to 213 slot-seconds of idle gaps, and ON has an unexplained 23 s wait before the script of the last function. A critical-path ordering fixer is running and will set the default to the mode that is not slower than the original order.
- **Precomputation.** 25 of 25 server lives ended at the end of the run, the longest life 37 requests. A whole game is needed to reach 200.
- **Restamp scan after the memo.** 25.1 s (22.9 s CPU) against 293 s, counts unchanged (5,413 to restamp, 119 stale for other reasons). The 25 s is not broken down (the profile did not run), so Incremental computation and the second-list "Work that need not be done" stay open.
- **Go live v2.** Code written on local branch `golive-v2` (8e31f71a), not landed and not pushed. `tools/GameMonitor/app/gm_golive.py:125` runs `port/tools/replay_compare.py`; the capability is an exe that contains `--dump-hash-v`; the switch is `golive_hash_v2`; the fallback runs both sides again on version 1, so there is no exit 7. Not proven: PenPen does not boot on laptop2 (three builds exit 3 or fault at vertical blank 0, including the 2026-11-24 build) and no PenPen recording exists. A diagnosis is running.
- Counts unchanged: 138 of 177 and 0 of 28.

## Prepare order settled; PenPen boot fault (2026-11-30, night)

A fixer's and a diagnoser's runs on laptop2, not re-run by the coordinator.

- **Prepare order.** `ghidra_prepare_order` = fifo | longest | critical (4b8025e7; `ghidra_prepare_longest_first` is still an alias); default stays longest. Same 120-function PenPen list, warmed slots, no load spike: fifo 130.6 / 131.2 s (tail 15.2 / 15.0), critical 130.2 / 127.3 (tail 0.4 / 0.3), longest 129.1 / 127.8 (tail 1.9 / 2.3). fifo spread 0.6 s; longest beat fifo by 1.5 and 3.4 s. Critical ends all slots together, but starting long functions together adds 10 to 25 s of summed script time (crowding). The list sits at its balanced bound (summed total / 5 = 125 to 130 s). 480/480 harness files byte-equal.
- **No sleep or poll in the slot loop** (`tools/prepare_list.py:249`, `core/ghidra.py:273`, `:300`). Idle between records is 1.9 to 2.3 s per run; the earlier 180 to 213 s gap figure included the drain tail; the 23 s wait is the callees-first wait (`prepare_list.py:220`). Q1's "longest is slower" came from a single OFF run and is superseded.
- **Ticks:** Raw C Load balancing and Scheduling, by the coordinator's decision. Raw C 33 of 45, first tier 140 ticked and 175 open.
- **PenPen boot fault.** `dispatch_thunks` (`port/runtime/dispatch.c:168-191`) writes an x86 jump at every dispatch-table function address, assuming the bytes are never read as data (line 142). The census lists 8c23d4a0 as a 2-byte function, but it is PenPen's constructor table, so start-up reads the jump bytes as a pointer and faults at vertical blank 0. `--thunks off` gets past it to the next gap: a hardware register write at a05f7814 in `tx_8c063bc4.c` (G2 DMA block). Fix candidates: kit (do not thunk an address that holds data, plus an assert; about 10 to 20 lines of host C, needs the ASan landing proof) and census (stop promoting 8c23d4a0). PenPen has never booted on the main laptop.
- **Bin E, waiting on the user:** fix now or after the checklist (the next gap is game bring-up). Consequence: Boot and Playtest proofs that need a running PenPen, and the Go live v2 proof, have no booting game build on laptop2 at 489aa66a or later.

## Batch Q2 measured (2026-11-30, night)

A measurer's runs on laptop2 against master 07178010, not re-run by the coordinator. Full notes: `.work\checklist-1129\q2-measured.md`.

- **Boot, Zero-copy processing (ticked, coordinator's decision).** Measured on all 5,649 PenPen harnesses: the judge's mirror hard-links 39,753 files and copies 0 (first mirror 18.0 s); only state files and the binary are written (0.0037 GB), and those must be real copies because the judge writes them. The 8.3 s repeat mirror and 3.3 s source check are file-system walks, not copies; they stay with Incremental computation and Work that need not be done. Boot 20 of 45; first tier 141 ticked and 174 open.
- **Boot, Algorithmic complexity (open).** Left: non-PASS rows re-judged each boot (33.4 thread-s; waits on the user's E-J2). The memo key costs 5.2 ms a function (about 29 thread-s on a whole-game repeat boot, scaled, not run). A 600-function repeat boot ran in 15.5 s; re-translation is 0.15 s.
- **Boot, Precomputation (open).** vcpkg's manifest install is 5 to 6 s (about 62%) and 36 MB of each fresh-folder configure (9.3 / 8.3 s on, 3.3 / 3.3 s off, same build graph). A fix is being built; it is the Next step.
- The live PenPen workspace has 1,102 harnesses with no judge row, so its next boot judges 1,102 functions.
- PenPen's 11-24 generated folder predates the nativiser (needed an empty `native_files.cmake`).

## Batch Q3 measured (2026-11-30, night)

One measurer's runs on laptop2 (i9-13900H: 6 P cores = logical 0-11, 8 E cores = 12-19) against master 80be1828, not re-run by the coordinator. Full notes: `.work\checklist-1129\q3-measured.md`. Game: Power Stone 2 nativiser judge copy, 47 functions, `o2,ret_switch`; every run gave 45 PASS and 2 FAIL (8c02dca8, 8c03a17c: minss/maxss denormal under DAZ at /O2).

- **Set-up problems.** No Power Stone 2 `LOCATIONS.md` exists on laptop2 and no extracted disc is there (the boot file was copied from another card's folder). The first run exited 3 because 18 of the 47 harness folders held only `meta.json`; they were copied from `ws\recheck-ps2`. `nativiser_setup.py` is not a command: its checks run inside `nativiser judge`.
- **Multicore (open).** Wall 152.6 / 153.1 / 154.1 s at 6 / 12 / 20 jobs, so more job slots give 0 s. The strict phase (129.6 to 131.6 s) is 95% one function, 8c038028 (123 to 125 s): two CPU-bound passes of about 58 s, one after the other.
- **Scaling efficiency (open).** Speed-up 1.00 (6 to 12 jobs) and 0.99 (6 to 20). Summed per-function time rises 263 to 362 s; tree CPU stays 247 to 252 s.
- **Amdahl (open).** 152.6 s = 0.8 start + 129.6 strict (8c038028 123.2) + 5.4 caller-visible + 16.4 raw control + 0.4 end; about 92% serial. Next: the D item below.
- **Thread affinity (ticked, coordinator's decision).** Pinned to P cores 151.5 s against 152.6 s unpinned; the long function 123.0 against 123.2 s; inside the 2.5 s spread of unpinned runs. Affinity is inherited by the children.
- **Buffering (ticked, coordinator's decision).** Every file is read in one call; 0.05 to 0.06 s of reads profiled. The 0.2 to 0.3 s left is file opening and stat, booked to Batch processing / NP-D6, which stays open.
- **Compression (ticked, coordinator's decision).** The run is held by one CPU-bound function that writes 0 MB. About 130 MB goes to disk per run at about 1 MB/s (about 0.15 s of hidden disk time); compressing outputs cannot shorten a CPU-bound critical path.
- **I/O throughput and latency (ticked, coordinator's decision).** 2 to 2.4 GB read per run but only 1 to 6 MB from disk; nothing waits on the disk. The about 0.3 s file-open latency per pass is booked to Batch processing / NP-D6, which stays open and now carries those open/stat seconds.
- **Bin D item, nativiser judge 8c038028: overlap RULED OUT by code (fixer's read of `private/master` 80be1828, nothing changed, laptop2 not used; notes `.work\checklist-1129
at-overlap-fix.md`).** Pass 2 (junk RAM) runs only when pass 1 passed (`core/check.py:370`) and writes into pass 1's result (`core/junk_ram.py:360-384`), so it cannot start with pass 1. Raw control's list is known only after strict and caller-visible finish (`port/tools/nativiser_judge.py:270`, `:258`, `:262-266`), and a caller-visible PASS can clear a strict FAIL (`port/tools/nativiser.py:144`), so it cannot start with strict. Remaining options are judge changes, so they go to bin E as one new decision (E-J3): split one function's vectors across several runners, or keep the junk answer key between judge runs. Each needs the mutation and regress gates, and any `core/*.py` edit moves the judge hash and re-judges every game's kept PASSes once.
- **Later the same night, three more kit landings on private master** (fixers' proofs on laptop2, Power Stone 2 `ps2-card`; the coordinator did not re-run them; notes `.work\checklist-1129\ps2-three-proofs.md` and `ps2-two-fixes.md`). They supersede the line above saying the Go live hash v2 branch is not landed.
  - **33484297, Go live frame hash v2 (`golive_hash_v2`, on by default).** Compare of the same exe, 2,968 frames, 0 differing, sound same: v2 22.2 CPU s, v1 fallback (an exe without `--dump-hash-v`) 50.7, switch off 49.5, so v2 costs about 45% of v1 on this recording. CPU is the whole process tree (job object); wall times are not comparable on shared laptop2. One recording on one game; no go-live end to end through the Game Monitor.
  - **84f9df3b, `frames.txt` opened shareable and a clean tick file.** `gfx_capture.c` opens `--dump-hashes` with `_fsopen(_SH_DENYWR)`; before, MSVC `fopen_s` shared nothing, every other-process read failed with Permission denied and stop-early never fired (it fell back to a whole run, same verdict). The watcher now prints once, `stop-early: cannot read <path> while the game writes it (...): this compare runs to the end`; none seen in the proof runs. `perf_trace.c` now quotes the part names in the `run.ticks.csv` header: it was broken since 10bd9b73 (2026-11-19) because Dreamcast's `"sound tick (AICA mix, CD)"` has a comma (16 header fields against 15 per row, `int(None)` in `perf_late.read_ticks`). `read_ticks` asserts the field count. The 60 fps call reuse (d4aa3141) is now proven on a real run: 600-vblank segment, `calls.txt` identical in all three runs (SHA-256 6e520199a2700dfd), first 4.7 CPU s, reused repeat 3.5, `--no-reuse-calls` 4.3; report counts 579 frame rows and 599 tick rows. p99 8.4 ms is laptop2's real clock, comparison only.
  - **f29b5149 (84f9df3b + 9bf751a3), stop-early ON by default** (`--no-stop-early` turns it off). Same exe: exit 0, 2,968 of 2,968, identical on and off (22.0 and 22.9 CPU s). Induced difference (a new side playing another recording): off 24.2 CPU s over 2,968 frames, on 2.6 CPU s stopped at 221 of 279 (first differing frame_000125), saving 89%; 0 processes left in the job object after every run. ASan on four games (Power Stone 2, Toy Commander d3118082, Spawn 587fb299, Robo Pit 4f01518): the planted overflow (`DP_ASAN_PLANT=1`) was caught on all four, front-end replays to `--stop-at 3000` gave 0 errors (19 to 42 s each). `asan_landing.py check` and `merge_check.py` pass.
  - **No row is ticked by these.** Each is one recording on one game, so a gain is left (the live side is still played every compare, `--keep-sides` is off, and no second game was compared end to end). Numbers are in the rows: Playtest SIMD, Multithreading, Early termination and the 60 fps Incremental computation.
  - **New faults found, not fixed.** (1) `replay_compare` dies with a FileNotFoundError on a side's `port.log` when a side cannot start (an exe without its DLLs), instead of refusing cleanly with "could not run"; pre-existing, not from these changes. (2) Spawn's gitignored decomp files are missing from its main checkout; the ASan build copied them from `keycfg_land\game`. (3) `asan_landing.py` only turns result lines into the `ASan:` line; the runner `docs/proofs/asan/asan_m.py` is a one-off with old machine paths, so each landing rebuilds by hand (about 2,000 s of builds).
- Counts: Nativiser 15 of 45 (11 before); first tier 145 ticked and 170 open. Unchanged after the three landings above (no tick).

## Batches CTR-1, F1 and P-A measured (2026-11-30, morning)

One measurer's runs on laptop2 (kit private/master e194684d; test bed the PS2 card's folder in laptop2's `.work`, exe 45.1 MB, recording 0.2 MB, no rebuild), through `jobreg run`, headless, each process bounded; CPU seconds from the process handle or a job object. Not re-run by the coordinator. laptop2 was loaded 32 to 36% by another user's programs (`segment.json` "others": Atomfall_dx12.exe, RivalStarsHorseRacing.exe, parsecd.exe), and another card's job ran during P-A, so wall times are not comparable and CPU comparisons are under load. Full notes: `.work\checklist-1129\batches-f1-ctr-pa.md` (not committed).

- **Counters (CTR-1, first step; no capture run).** `xperf` exists on laptop2 (Windows Performance Toolkit), so the earlier "no counter tool on laptop2" was wrong. `xperf -pmcsources` works (rc 0, 18 sources including branch, cache and LLC counters; no TLB or false-sharing source) only because the ssh session is elevated (`High Mandatory Level`); a capture needs administrator rights. The 13 counter rows are therefore **bin C** (the user's yes to counter captures in the elevated session, E-C1 above), then B (parser rewrite about 10 minutes).
- **Ticked, 60 fps check (2), coordinator's decision.** Buffering (run files written once at exit after the timed span: 1.35 MB in 4.2 ms, 15.5 ms for 1.66 MB) and Compression (space only, 2.8 to 1; the report is not faster on compressed files, 0.86 to 0.92 against 0.67 to 0.88 CPU s).
- **Ticked, Playtest (1), coordinator's decision.** Batch processing (bare start 0.036 to 0.041 s; the rest of start to frame 1, about 0.13 s, is the game booting from power-on, which the two sides cannot share).
- **Left open with numbers.** 60 fps I/O throughput (1.66 MB in 15.5 ms a press, nonzero, held by the strict rule); 60 fps Incremental computation (0.125 s hashing the exe and recording left on every press); 60 fps Thread affinity (call pass 7.89 and 7.14 pinned against 7.50 to 10.09 unpinned, up to about 0.4 CPU s not ruled out) and Playtest Thread affinity (up to about 2 CPU s a compare not ruled out): both need a repeat on a quiet machine; Playtest Buffering (0.39 CPU s a side to file against `NUL`); Playtest Compression (not measured, the card copy had no mappings); Playtest Memory allocation and Algorithmic complexity (need a rebuild).
- F1 presses, `calls.txt` byte-equal in all three (SHA-256 0136435577e2be03): first 21.92 CPU s with a 7.61 s call pass, repeat 24.69 with the pass skipped, `--no-reuse-calls` 24.62 with a 10.09 s pass.
- Counts: 60 fps check 18 to 20, Playtest 15 to 16; first tier 148 ticked and 167 open (145 and 170 before).

## Landed 2026-11-30 (morning): onboarding turns on the proven oracle switches

- **1406e11d (private master; notes `.work\checklist-1129\memo-switch-onboard.md`, not committed).** `tools/AutoOnboard/onboard_dc.py` writes `ghidra_ctx_cap`, `oracle_step_memo`, `oracle_tail_memo` and `oracle_small_memo` into a new Dreamcast game's `project.json` at Extract, right after the workspace is made and before any prepare. A key already set is kept; an existing workspace is not touched; `config.json` is unchanged, so no other game's stamp moves. These are oracle (Ghidra prepare) switches, not judge memos.
- **Proof (laptop2, Tech Romancer, read only, 6-function sample):** prepare 77.0 to 36.4 s a function (461.9 to 218.2 s in all); steps, runs, vectors, expected and oracle summaries equal, judge PASS in both arms for 6 of 6, rows byte-equal; `meta.json` differs by the oracle stamp, by design. A full disc onboarding was not run. No checklist row is ticked by this.

## Batches 5, 6, 7 and the restamp scan (2026-11-30, noon)

A measurer's runs on laptop2 against `private/master` 1406e11d and 5ecac72e, one run each, not re-run by the coordinator. Notes `.work\checklist-1129\batches-5-6-7.md`, `restamp-modes-fix.md`, `redo-boot-pre-rawc-mp.md`.

- **Ticked: Raw C Multiprocessing.** 514 PenPen harnesses; one process x 10 jobs 345.8 s, 2.710 CPU s a function; two x 5 overlapping 328 s, 337.5 s, 2.723 CPU s a function (+0.5%); 514 of 514 rows identical. The first attempt did not overlap (the driver drained the second pipe only after the first ended).
- **Stays open, with numbers:** Onboard Lock contention (grant median 13.2 ms, about 0.04 grants a function, about 0.5 ms; coordinator held the tick); Onboard Compiler optimisation (98 classes compiled in the last census, cost not sizeable from 1 s stamps); Raw C Incremental computation (see Landed); Nativiser Zero-copy processing (no select step, no `out\native` on laptop2).
- **Boot Precomputation, D:** compiler checks are about 1.0 s of each 3.8 to 4.2 s fresh-folder configure; copying `CMakeFiles/4.4.4` does not skip them. Fix: keep compiler detection per toolset (cache entries too), up to about 1 s a fresh folder, about 30 s a game.
- **Stale row text fixed:** Raw C Multiprocessing (translator child landed 968fe188), Raw C second tier Work (restamp route), Boot Precomputation (vcpkg fix landed 80be1828), Boot Memoisation (translate half c3d5d3d2), Boot Multicore and Resource utilisation (B-D1 measured 26 s), Playtest Algorithmic complexity (73b3c62f), 60 fps Early termination and second-tier Work (d4aa3141), 60 fps Buffering, Compression and Thread affinity ("no build on laptop2").

### Landed 2026-11-30 (noon)

- **5ecac72e, restamp scan takes SZ facts and scoped `common()` once per Stamper** (`core/oracle_stamp.py`, `core/oracle_fresh.py`, `core/sz_entry.py`; fixer's proof on a PenPen slim copy, not re-run by the coordinator). Stamp loop 22.7 to 5.4 CPU s on 5,552 harnesses; `entry_modes` 22,208 to 4 calls; SHA-256 33,415 to 111 calls. Dry run and all 5,552 stamps byte-identical; `--apply` restamped 5,408, meta.json byte-equal on 60 of 60 picks. Oracle stamps unchanged. It edits `core/`, so every game's verdict memo key moves and memoised PASSes re-judge once.

### New fault, not fixed

- None of Toy Commander, Power Stone 2, Spawn, Vigilante 8 or PenPen has the four oracle switches on; only workspaces onboarded at 1406e11d or later get them. Asked as E-O1 in bin E. Answered 2026-11-30, see [the night file](PERFORMANCE_CHECKLIST_SWEEP_LANDED_1130_NIGHT.md), "Oracle switches on for existing ports".
- Counts: Raw C 33 to 34; first tier 149 ticked and 166 open.

