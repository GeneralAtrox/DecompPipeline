# Performance review: Boot to main menu and playtest builds (measured, 2026-11-29)

Shortened record of a measured review. Measured before the fixes; what landed is in "Landed 2026-11-29" at the end. The full
brief (612 lines, with the fix brief, the file and line references and the row-by-row tables) is in
`.work\checklist-1129\boot-build-review.md` on the main laptop (not committed). Reasoned items are marked **(inferred)**;
everything else is a number from a run named in A. The checklist rows that use these numbers are in
[the Boot rows](PERFORMANCE_CHECKLIST_STEPS_ONBOARD_BOOT.md) and [the Playtest rows](PERFORMANCE_CHECKLIST_STEPS_NATIVISER_PLAYTEST.md).

## A. How it was measured

- **Machine:** laptop2 (20 threads, about 48 GB, NVMe), in a private work folder with `TEMP` and `TMP` inside it. Nothing
  ran on the main laptop. MAGNUS was unreachable. Kit: branch `game-monitor`, commit `a9e56d28`.
- **Boot step:** PenPen (Dreamcast, translator-only, 5,649 harnesses, 4,519 judged translated functions), a private copy
  with the workspace and the full harness for a sample of 300 functions (the whole harness is 5.69 GB, over the 5 GB limit).
- **Build and replay compare:** Power Stone 2, a clone of its live line built with `--engine` as the launcher builds it.
  Recording `20261031-232451.ptrec` (5,855 vertical blanks, 5,823 frames).
- **Every heavy run** went through `tools/jobreg.py run` and `tools/bounded.py`, one at a time. Time was split without
  changing pipeline code: wrappers that time each child command of `build.py`, `.ninja_log` for every compile, archive
  and link, wrappers around `dp_judge.py` and `replay_compare.py`, and `cProfile` on `gen_port.py`.
- **Noise:** PenPen no-change build 10.8, 11.3, 12.4 s; `gen_port.py` on PenPen 9.8 to 11.3 s in 11 runs; PenPen full
  compile at 20 jobs 103.3 and 104.3 s; `gen_port.py` on Power Stone 2 29.2 to 30.1 s in 7 runs. The digest of all frame
  hashes was the same in all 15 hash-mode and all 3 PNG-mode replays.
- **History from laptop2's job registry** (2,512 jobs): 100 `build.py` jobs, 21,868 s, median 84 s, longest 2,524 s; 41
  `replay_compare.py` jobs, 15,088 s, median 166 s, longest 2,840 s, 21 ended non-zero; 60 port-form judge jobs, 14,209 s,
  median 15 s, longest 3,602 s; 3 boot jobs, none ok. Go-lives: Power Stone 2 209 on 23 days, Toy Commander 324 on 27,
  Spawn 372 on 24.

## B. Boot to main menu: time per sub-step (PenPen, laptop2)

The stage (`onboard_dc_boot.Boot.run`) was not run as one piece; each part was run and timed by itself.

| Sub-step | First boot (fresh folder, nothing judged in port form) | Repeat with new harnesses (4,547 rows, 1,102 new) | Repeat, nothing changed |
|---|---|---|---|
| Any harness without a row? | 0.6 s | 0.6 s | 0.6 s, then the judge is skipped |
| Port-form judge: copy of the harness | about 40 s and 7.8 GB **(scaled from 2.14 s and 0.413 GB for 300)** | about 18 s **(scaled from 0.98 s)** | 0 |
| Port-form judge: the functions (13 jobs) | about 885 s **(scaled: 0.157 s a function; 300 took 47 s)** | about 330 s **(scaled: 4,547 kept at 0.033 s, 1,102 new at 0.157 s, 23 FAIL rows again)** | 0 |
| `gen_port.py` | 12.2 s | about 11 s | 9.9 to 11.1 s |
| Visual Studio environment | 1.0 s | 0 (cached) | 0 |
| CMake configure (vcpkg binary cache) | 10.4 s | 0 | 0 |
| Compile and link (20 jobs) | 103.3 s: 4,798 commands, 1,851 s summed, 17.9 at once; archive 5.1 s, link 1.0 s | about 30 s **(inferred: 1,102 objects at 0.36 s summed, archive 5.2 s, link 0.9 s)** | 0.14 s: one command (CMake's file-list check), 0 compiled, no link |
| The 20 s headless run | 0.17 s (PenPen faults at its first call, as its live build does). A game that runs uses the whole 20 s (Power Stone 2: 20.16 s, 6,468 vertical blanks) | same | 0.08 s |
| `symbolize.py`, Python start, job registry | 5.8 s | about 0.7 s | 0.7 s |
| Launcher files, input check, gap report, copy back | not timed | not timed | not timed |
| **Total** | **about 1,060 s (17.7 min)**, 83% of it the port-form judge | **about 390 s** | **11 to 12 s** (30 to 32 s for a game that runs), 90% of it `gen_port.py` |

Measured parts add to 134.0 s (first build and run), 10.8 to 12.4 s (repeat), 52.6 s and 14.1 s (judge on 300, cold and kept).

## C. Builds and one replay compare

### C.1 Build per fix

| Case | PenPen (4,519 translated functions) | Power Stone 2 (6,607, `--engine`) |
|---|---|---|
| Clean, fresh folder | 134.0 s: gen 12.2, configure 10.4, compile+link 103.3 | 873.0 s: gen 30.1, configure 9.0, compile+link 761.1, packs 48.4, 20 s run 20.2 |
| No change | 10.8 to 12.4 s: gen 9.9 to 11.1, ninja 0.14 | 30.3 s: gen 29.3, ninja 0.16 |
| One translated function | 18.8 s: gen 11.3, compile 0.3, archive `txc.lib` 5.2, link 0.9 | 41.3 s: gen 29.2, compile 0.2, archive 9.7, link 1.5 |
| One game source file | none in PenPen | 31.8 s: gen 29.5, compile 0.1, link 1.4 |
| One kit runtime file | 12.3 s: gen 9.9, compile 0.4, link 1.0 | 32.3 s: gen 29.2, compile 0.4, link 1.5 |
| `game.h` changed | 12.8 s: gen 9.8, 70 commands in 2.0 s | 33.8 s: gen 29.2, 135 commands in 3.7 s |

Where a clean compile goes:
- **PenPen.** 4,519 translated-function objects take 1,604 s of 1,851 s summed (87%); kit and glue 251 objects 231 s; two
  archives 5.1 s; link 1.0 s. Per object: median 0.31 s, 90% under 0.48 s, 29 over 5 s, slowest 65 s.
- **Power Stone 2.** 6,954 commands, 5,196 s summed, but only 6.8 at once on average over 761 s, because **one object,
  `tx_8c188422.c`, took 519 s on one thread**, started 216 s in; the compile ended 26 s after it. Everything else (4,677 s
  summed) was done by about 250 s. Next slowest object 48 s. The same object took 425, 613, 813, 1,196 and 1,395 s in five
  earlier fresh folders on laptop2. Spawn has one like it (`tx_8c05fec2`: 480 s once, 24 to 115 s in six others).
- **Trial: seeding the fresh folder's `.ninja_log` from the first build** (job `093319-cbbac730`): the object still started
  205 s in (216 unseeded) and took 485 s; compile+link 713.2 s against 761.1 s; the 48 s is noise, not an effect. Seeding
  the log does not change ninja's order. Starting the object at second 0 would save about 210 s; how to make ninja do it
  is not proven.
- No whole-program optimisation in either build; link 1.0 to 1.5 s. Machine CPU in the compile: 90% (PenPen), 44% (Power Stone 2).

Job count, PenPen full compile (compile+link s): 8 jobs 148.6, 12 jobs 122.5, 16 jobs 110.1, 20 (default) 104.3, 28 99.8
(summed 1,141, 1,383, -, 1,871, 2,430). Unoptimised (`build.py --checked`, `/Od /RTC1`), PenPen fresh folder: compile+link
57.1 s against 104.3 s; translated objects 796 s summed against 1,623 s.

`gen_port.py`, profile of a no-change run (the profiler adds about a quarter):
- Power Stone 2 (29.3 s plain, 42 s profiled): `fn_values.header_macros` 10.6 s (9.9 million `re.findall` calls from one
  line, `fn_values.py:92`); translator glue `tx_port.inbound` 12.9 s; 70,424 file opens 5.0 s and 59,004 stats 3.6 s (each
  harness `meta.json` read up to four times); `tx_port.judged` 1.5 s (SHA-256 of 6,896 files); `write_if_changed` 1.5 s.
- PenPen (10 s plain, 13.3 s profiled): `translator_c` 6.8 s, file stats 2.5 s (41,745), file opens 2.5 s (36,593).
- The launcher already skips `gen_port.py` when its inputs are unchanged (stamp, then `--no-gen`). `build.py` run by an
  agent or the boot stage has no such skip.

### C.2 One replay compare (Power Stone 2, same build both sides, 5,855 vertical blanks)

| Run | Seconds | Peak disk | Note |
|---|---|---|---|
| Stock `replay_compare.py` (a PNG per frame) | 173.9 | 82 MB, 115 files | ALL SAME; 5,823 frames a side, 5,359 distinct |
| Same arguments, PNG mode, two sides, my runner | 156.1 | 95 MB | each side writes and reads back 2,091 MB of PNG |
| PNG mode, one side | 145.4 | 49 MB | |
| Kit's `--dump-hashes`, two sides | **59.6** | 35 MB, 8 files | no image files |
| `--dump-hashes`, one side | 56.2 | 17 MB | |
| `--dump-hashes`, 4 and 8 at once | 69.4 and 85.5 | 69 and 139 MB | 8 in turn would be 449 s |
| No frame dump, two sides / one side | 24.3 / 21.9 | 33 MB | the game alone: 267 vertical blanks a second |

Per frame: PNG path 21.2 ms, in-game hash 5.9 ms, the game itself 3.75 ms per vertical blank. Past compares in laptop2's
result files ran at a median of 23 frames a second (6 to 39); this one ran at 34.

## D. The leads

- **a. `gen_port.py` on every boot may force full recompiles: half confirmed, half refuted.** It runs on every `build.py`
  run and costs 9.9 to 11.3 s (PenPen), 29.2 to 30.1 s (Power Stone 2). It forces no recompile: it writes a file only when
  its text changed, and a no-change run compiled 0 files, ran 1 ninja command (0.14 s) and did not link. It is 90% and 97%
  of that second run (10.8 to 12.4 s; 30.3 s).
- **b. No per-step timings in the boot route: confirmed.** `build.py` prints none; the verdict holds the stage total only.
- **c. A second judge pass in port form: confirmed, with its price.** Cold, 300 functions took 52.6 s at 13 jobs (554 s
  summed, 1.85 s a function), about 885 s for 5,649 **(scaled)**. With every PASS kept the same 300 took 14.1 s (each is
  still translated again to make the key; the one FAIL row was judged again, 4.1 s; harness copy 0.98 s). All 4,481
  functions the translate stage matched also passed in port form, 0 disagreements, but the port-form C is different text
  and the port compiles a file only if that exact text was judged, so the translate verdict is a prediction, not a proof.
  Dropping the pass would weaken the proof; the repeat cost can go. The pass keeps a second copy of the harness: 0.413 GB
  for 300, about 7.8 GB for PenPen **(scaled)**.
- **d. The 1,292 s build with no compiler cache: not reproducible, and a different picture on Dreamcast.** That figure is
  Xbox 360 Too Human on MAGNUS (unreachable). On laptop2, Dreamcast: clean compile 103 s (PenPen) or 761 s (Power Stone 2,
  519 s of it one function); no-change rebuild compiles nothing; one-function rebuild 6.6 s (PenPen) or 11.5 s (Power
  Stone 2) after `gen_port.py`, mostly re-archiving `txc.lib` (5.2 and 9.7 s). No `/GL` or `/LTCG` step. 20 jobs is within
  4.3% of the best count tried (28). No compiler cache on laptop2: five fresh Power Stone 2 folders in two days each paid
  425 to 1,395 s for the one slow object alone.
- **e. Replay compare dumps every frame and plays both sides: confirmed.** `--dump-every 1` as PNG, both sides always run,
  frames compared only after both end. 173.9 s, 82 MB peak, 2,091 MB of PNG written and read back per side. The kit
  already has `--dump-hashes FILE` which no Python tool uses; with it the same compare is 59.6 s. Reusing the live side's
  result saves 3.4 s after hashing (28 s before).
- **f. `gm_golive.py` runs the replay compare only on the main laptop: confirmed by reading (not run).** The command
  refuses any other machine, and the compare plus launcher check run under `MAIN_LAPTOP_OK=launcher-check`.
- **g. Fault found on the way.** A second `build.py` run in the same folder stops with "no project" unless
  `DECOMP_PROJECT` is set or the current folder holds a `project.json` (`build.py:167` through `core/run_consts.py:39`).
  Seen twice (jobs `083438-683144a4`, `083449-9b8981ed`).

## E. Options, ranked by time saved over a whole game

Counts used per game (**assumed, not counted from one game start to finish**): 300 go-lives (209, 324 and 372 so far on
three games; a floor), 30 fresh build folders **(inferred)**, 10 boot attempts **(inferred)**.

| # | Option | Saves per occurrence | Per game | Risk | User's decision? |
|---|---|---|---|---|---|
| 1 | Replay compare reads the kit's in-game frame hashes (`--dump-hashes`) | 114 s of 174 (66%); disk per side 2,091 MB to 17 MB | 300 x 114 s = **9.5 h** | Low: same pixels compared; hash is two 64-bit FNV-1a values | No |
| 2 | Compiler cache across build folders | up to about 745 s of 761 (Power Stone 2), about 95 s of 103 (PenPen) per fresh folder **(inferred: nothing installed to try)** | 30 x 745 s = **6.2 h** on a game with a slow object, 0.8 h otherwise | Medium: a tool to install and trust with MSVC | **Yes** (installs a tool) |
| 3 | `gen_port.py`: skip when nothing it reads changed; cheaper when it must run | 29.3 s (Power Stone 2) or 10 s (PenPen) skipped; about 17 s when it must run **(inferred)** | 300 x 17 to 29 s = **1.4 to 2.4 h**, plus the main laptop's launcher build (not measured) | Low: generated folder byte-identical | No |
| 4 | Faster in-game frame hash | up to about 30 s per compare (59.6 to about 28) **(inferred: read-back and hash are together 34 s of 56, not split; no variant built)** | 300 x 30 s = **2.5 h** | Low; hash values change, both sides need the same kit | No |
| 5 | Start the slowest objects first in a fresh folder | about 210 s of 713 to 761 on Power Stone 2 **(inferred)**; 0 on PenPen. How is not proven: seeding the log failed | 30 x 210 s = **1.75 h** on a game with one such object | Low; one replay proves it | No |
| 6 | Lower optimisation for the one pathological function, or `/Od` for boot-check builds | up to about 500 s per fresh Power Stone 2 folder **(inferred)**; 47 s per fresh PenPen folder (measured with `--checked`) | up to 4 h | Not the judge's flags; an `/Od` exe is not one to play | **Yes** |
| 7 | Port-form judge on a repeat boot: do not translate kept functions again, do not judge an unchanged FAIL again | about 130 s of 150 for 4,547 kept rows **(inferred)**, plus 4 s per FAIL row | 10 x 130 s = **0.4 h** | Medium: the kept-PASS key is judge evidence (checker rule applies) | No |
| 8 | Link translated objects without re-archiving `txc.lib` | 5.2 s (PenPen), 9.7 s (Power Stone 2) less about 1 s more link **(inferred)** | 100 x 8 s = 0.2 h **(count inferred)** | Low; one replay proves it | No |
| 9 | End the boot run at the pass line | 19 s per boot of a game that runs (600 vertical blanks reached in 0.8 s) | 10 x 19 s = 3 min | Stub list gets shorter (Power Stone 2's 20 s found 19 stubs over 6,468 blanks) | **Yes** (weakens the gap report) |
| 10 | Keep the live side's frame hashes per (live build, recording) | 3.4 s after item 1 (28 s before); half the CPU | 17 min | Low to medium: key must cover everything a run reads | No |
| 11 | Compare while both sides run, stop at first differing frame | the rest of a failing compare (21 of 41 past jobs ended non-zero, median 166 s) | not known | Low | No |
| 12 | Several recordings at once | 8 at once 85.5 s against 449 s in turn | proofs with many recordings | Low | No |
| 13 | Record step seconds in `build.py` and the boot verdict | 0 | - | None | No |
| 14 | Run the Go live compare on laptop2, not the main laptop (lead f) | no wall time; 174 s of two game processes per go-live off the main laptop | 14.5 h of main-laptop load | Route change: builds' place on laptop2 must be recorded first | **Yes** (the launcher check stays on the main laptop) |
| 15 | Another job count | 4.5 s at best (28 against 20) | 2 min | - | Nothing to do |
| 16 | Fix the fault in D.g | - | every second `build.py` run outside a project | Low | No |

Not offered: dropping the port-form judge because the translate verdict predicted it 4,481 times of 4,481; it would let
unjudged text into a build. Decisions needed from the user: items 2, 6, 9 and 14.

**Update 2026-12-01 (main laptop, Toy Commander `--engine`, kit master df55528d, gen_wrap scan on; E.3, E.7, E.12 are rows of this table).** E.3 repeat boot, nothing changed: gen 3.7 to 4.3 s of 3.9 to 4.5 s (95%), build 0.1 s. One-function body change: gen 3.7 s, build 0.5 s, total 4.3 s (gen 86%; it was 14.5 of 15.4 s before the scan). Fresh folder: gen 6.5 s, configure 2.4 s, build 35.6 s, total 44.7 s. Gen is still the biggest step of a repeat boot, so the Boot rows citing E.3 and E.7 stay open. The figures in this review for gen (10 to 30 s, 90 to 97% of a no-change build) are laptop2 numbers from 2026-11-29 and are stale. E.1 (114 s per go-live) is stale too: the hash-v2 compare is 4.2 to 4.7 s on Toy Commander, game run 3.0 s, read-back plus hash 1.1 s. Master kit df55528d does not build Toy Commander on this laptop's compiler without `_CL_=/wd4706` (C4706 under /W4 /WX in 7 kit files); the build here added it to the cached build environment only, no code change.

## F. The eight stages (no decision needed), in order

Order: 1, 2, 3a to 3c, 4, 5; then 6, 7 and 8 in any order. Each is its own commit with its own proof (generate-side stages:
generated folder byte-identical switch off and on, on both games; exe or compare stages: one replay, 0 differing frames,
and a planted difference exits 4). Switches default off, proven identical, then flipped in a commit of their own.

1. **Step seconds in `build.py` and the boot verdict.** `run` and `run_live` note step, seconds, exit; one summary line and
   a row in `build/<dir>.steps.jsonl`; the boot stage puts judge, gen, compile and run seconds into its numbers. No switch.
2. **Replay compare on the kit's frame hashes** (`--frame-hashes`, 114 s per go-live). Mode goes into the pair key; a side
   whose hash file lacks lines exits 7. Expect 173.9 s to about 60 s, peak disk 82 MB to 35 MB.
3. **`gen_port.py`.** 3a: build the set once per macro at `fn_values.py:92` (about 7 s on Power Stone 2, inferred). 3b: read
   each harness `meta.json` once per run (3 to 5 s, inferred). 3c: write `gen_inputs.json` and skip the run when nothing it
   reads changed (30.3 s to about 2 s, 11 s to about 1.5 s, inferred), behind `--gen-stamp`, with a built-in re-check.
4. **The "no project" stop** of a second `build.py` run: set `DECOMP_PROJECT` from game.json's folder in `build.py`.
5. **Slowest objects first in a fresh folder.** Write objects over 30 s to a file beside `game.json`; `CMakeLists.txt`
   puts them first in the `txc` list behind `PORT_TX_SLOW_FIRST`. Proof: slow object starts under 5 s, compile at least
   150 s shorter. Stop and report if the object still starts late.
6. **Keep the live side and compare as hashes stream** (after 2): `--keep-sides DIR`, `--stop-early`; 59.6 s to 56.2 s.
7. **Port-form judge on a repeat boot** (the checker rule applies): keep a row under a cheaper key without translating
   again; keep an unchanged FAIL; a built-in 1-in-50 full-path check. Target under 20 s against about 150 s **(inferred)**.
8. **No re-archive of `txc.lib`:** `PORT_TX_OBJECTS` option makes `txc` an object library; 5.2 s (PenPen) and 9.7 s (Power
   Stone 2) gone per changed translated function, less link growth **(inferred: not tried)**.

## G. Checklist rows

Applied to the Boot and Playtest rows with a stricter rule than the review used: a row is ticked only when a measurement
shows no gain left or a concrete reason rules it out. Rows the review proposed as verified but marked "(inferred)", rows
with a measured bound of gain left (however small), and rows that wait on a stage stay open.
- **Boot:** review proposed 22 verified (5 already ticked); now 11 ticked, 34 open. Held back 11: Multiprocessing and
  Asynchronous (13 s bound), Task partitioning (13 s), Precomputation (10 s), Lock contention (0.7 s), Scaling efficiency
  (4.5 s), CPU cache locality, Memory bandwidth, Prefetching, Memory throughput (all inferred), Compression (only sizes
  measured). Newly ticked 6: SIMD, Memory-mapped files, CPU and GPU utilisation, Cache hit/miss, I/O throughput, Amdahl.
- **Playtest:** review proposed 18 verified (3 inferred); the document had SIMD ticked, which goes back to open. Now 12
  ticked, 33 open. Held back 6: Prefetching, Compression, Lock contention (inferred), Batch processing (under 0.8 s a side),
  Task partitioning (3.4 s), Scaling efficiency (4.5 s). Profiling and Execution time stay open until stage 1 lands.

## H. Not verified

- **The boot stage was not run end to end;** B is put together from its parts. Whole-game judge figures are scaled from 300
  functions. Launcher files, entry choice, input check, gap report and the copy back to the main laptop were not timed.
- **Nothing on the main laptop was measured:** launcher check, the launcher's build after a go-live, `live_push.py`
  (its `rows.tar` for Power Stone 2 is 14.9 MB, 13,566 files). A go-live's full length is not known.
- **MAGNUS** was unreachable; the 1,292 s Xbox 360 build was not reproduced. Other consoles' boots (Saturn with seed rounds,
  GameCube, Xbox 360) and whole-program builds (`/GL`, `/LTCG`, nativised `o2` files) were not measured.
- **Not tried, so inferred:** a compiler cache (E.2), a faster frame hash (E.4), a way to start the slow object first (E.5;
  the one way tried failed), lower optimisation for the slow function (E.6), the judge changes (E.7), the object library
  (E.8), and the seconds stage 3 saves when `gen_port.py` must run. Why ninja ignored the seeded log is from memory of its
  design, not read from its source.
- **The scanner's share** of build and PNG time on laptop2, and **peak RAM** of a build, were not measured.
- **Power Stone 2 was built with the kit under review (`a9e56d28`),** not the kit its live line pins (`ec6e8e51`). The
  recording logs "out of step at pad read 631" on this build; every run still gave the same frames (15 runs, one digest).
- **The per-game counts** (300 go-lives, 30 fresh folders, 10 boot attempts, 100 one-function builds) are assumptions from
  the registry and the live branches, not counts of one game start to finish.

## Landed 2026-11-29

Fixer's proof on laptop2; commits checked on private master by the coordinator. No row was newly ticked (see G): each
needs a measurement showing no gain left, and every item below has a gain left or an unmeasured part.

- **Step seconds recorded** by `build.py` and in the boot verdict (d15faa35). New module `port/tools/build_steps.py`.
- **"No project" stop fixed** (89777a90): a second stand-alone `build.py` run, old kit exits 1, new kit's two runs exit 0.
- **`gen_port.py` skipped when nothing it read changed** (`--gen-stamp`, default on in 77b154e5; `--no-gen-stamp` or
  `DP_GEN_STAMP=0` turns it off; 73b3c62f, f51f6179, e56b8338). Generated folders byte-identical (PenPen 4,593 files,
  Power Stone 2 8,062); the forced check never fired. No-change build: PenPen 10.3 to 1.7 s, Power Stone 2 27.8 to 1.8 s.
  One-function build: PenPen 16.3 to 13.3 s, Power Stone 2 38.3 to 31.8 s (`gen_port.py` still runs because an input
  changed; gain left).
  **2026-12-01 (kit b78a696e, MAGNUS, Toy Commander):** the stamp and the whole-game keep missed on every `build.py` run
  (`DP_RUN` in `gen_whole`'s key; every environment variable and the fsca table's time in the stamp). Fixed; with
  `DP_WHOLE_NAMES` a body-only change in the game's own C keeps the region. No-change boot 8.3 to 0.74 s (gen skipped),
  body-change gen 8.1 to 2.0 s; byte-identical in 10 cases, replay 0 differ. A definition or header change still runs
  the region (7.9 to 8.2 s on MAGNUS).
  **2026-12-01 (kit b78a696e, main laptop, Toy Commander `--engine`):** cold gen 45.3 s, total 72.9 s. No-change repeat
  boot: gen skipped, total 0.6 s (1.5 s gen on the first repeat, which writes the stamp). Body-only change: gen 3.9 to 4.2 s,
  total 5.2 to 5.5 s (3 runs). About 4 s of gen is left here, not under 1 s, so no Boot row is ticked. The two switches are
  on by default; no C4706 error here.
  **2026-12-01 (kit 85645161, main laptop, Toy Commander `--engine`):** the 3.9 s body change was in readable C
  (`decomp/readable/src`), which the region reads as a real input, so it reruns; a body change in the game's own C keeps
  the region (gen 1.28 s). `retire.mirrors` re-read project.json and target.json 2,720 times per region (1.3 s); now
  memoised on their size and time (`DP_MIRRORS_MEMO`). Readable body change: gen 3.84 to 2.9 s; byte-identical in 10
  cases. About 1 s more could go with per-file keeps of fn_values spans and gen_wrap words and a keep of
  raw_declarations. Still over 1 s, no tick.
  **2026-12-01 (kit game-monitor, `DP_GEN_SRC_KEEP`, main laptop, Toy Commander `--engine`):** the region read every
  readable file three times (fn_values spans, gen_wrap words, no_pch first line). `port/tools/src_keep.py` keeps the three
  answers per file by size and time (1 in 20 re-read to check). Readable body change: gen 4.4 to 3.7 s (14 paired runs,
  this laptop under load that day); byte-identical on and off in 10 cases, 198 files. Rows Algorithmic complexity,
  Memoisation and Resource utilisation ticked. Next if wanted: a per-file keep of `raw_declarations`' data-function words
  (about 0.4 s).
- **Replay compare on the kit's in-game frame hashes** (`--frame-hashes`, default on; `--png-frames` is the old route;
  784f6c41, 1fc584b1). Same build both sides: both routes ALL SAME, 5,823 frames. Planted difference (new side at
  320x240, 1,500 frames): both routes exit 4 on the same 1,475 frames; the hash route saves the first differing frames
  as pictures. One compare: 152.9 s and 87 MB peak to 55.8 s and 35 MB. Not proven on a second game (PenPen has no
  recording on laptop2). An exe built before the kit had `--dump-hashes` gets exit 7 with a hint to use `--png-frames`.
  **DONE 2026-11-29 (game-monitor e987ffb7; not run end to end):** the Game Monitor's Go live (`tools/GameMonitor/app/gm_golive.py`) now runs the compare once more with `--png-frames` on exit 7 and tells the user; exit 7 is never a pass.
  (Before: it did not retry, so Go live on an older live build stopped with exit 7.)
- **Kept live side** (`--keep-sides`, default OFF, 6159d478): 52.8 s and 17 MB; `--verify-kept` not run.
  Compare-as-hashes-stream removed (b67baf28): it had no effect because the kit buffers `frames.txt`; it needs a
  one-line kit change, not made.
- **No re-archive of `txc.lib`** (`--tx-objects`, landed but OFF, cccc9b0a): compile-and-link part 5.8 to 1.7 s (PenPen),
  10.6 to 2.6 s (Power Stone 2); one-function build 10.7 s and 24.8 s with it. Not flipped: turning it on recompiles every
  object once (696 s Power Stone 2, 83 s PenPen) and `port.map` symbol sets differ (21,561 against 21,588) in
  compiler-derived names; whether translated function names match is not proven.
- **Slowest objects first: NOT landed, no gain** (compile 707.1 to 684.6 s against a 150 s target; the slow object ran
  662 s alone instead of 481 s).
- **Port-form judge on a repeat boot (stage 7): not built, not measured.**
- **Clean Power Stone 2 build 825.5 to 809.2 s** (unchanged in practice; one object of about 480 to 660 s bounds it; the
  user's decision items, compiler cache and lower optimisation for that file, remain).
- **Still unmeasured in the Boot and Playtest steps:** the repeat boot, the launcher check and the live push. For that
  reason Profiling and Execution time stay open in both steps although step seconds are now recorded.
