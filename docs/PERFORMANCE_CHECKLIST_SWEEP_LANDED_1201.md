# Performance checklist: results of 2026-12-01 (Raw C, Boot, Playtest loop)

Companion to [PERFORMANCE_CHECKLIST.md](PERFORMANCE_CHECKLIST.md), same pattern as [the 1130 night file](PERFORMANCE_CHECKLIST_SWEEP_LANDED_1130_NIGHT.md). Scope: only the three "worth it" steps (Playtest loop, Raw C, Boot). The coordinator did not re-run these; each is the fixer's or measurer's proof. Tick rule (the user, 2026-11-28): a row is ticked only when its concept was measured and either the remaining gain is proven negligible or the fix is landed and proven; otherwise it gets a note and stays open.

## Raw C

- **E-J1 (kit private master ebdd3950): the judge's junk-RAM pass leaves out the oracle's fault vectors.** 8c038028: 123 s to 3 s, same verdict. Regress gate on Toy Commander: 191 items identical against master; merge_check passed.
- **Open judge leniency issue (not caused by E-J1):** `rd-fipr-8c0612f4.fail` gets PASS 0/96 on master too. Needs its own card.
- **Timed slice (150 Toy Commander functions, `bench_rawc`, switches on).** Prepare 198 s (42 functions/min), judge 15 s. Slot time of prepare: oracle run 74% (vectors 47%, align 16%, bound 11%), Ghidra set-up 14%, JVM 7%; judge compile 2%, C run 1%; harness generation under 0.01 s per function. The top 4 functions take about 50% of slot time; `8c09d738` alone 107 s. With the four oracle speed switches off, prepare took 466 s (2.35 times slower), so the switches earn their keep.
- **Earlier in flight (both now landed, see above):** a switch audit and cost-ordered first prepare (expected 198 s to about 130 s); an align/bound memo extension (expected 3 to 5 min per game).
- **Landed since (second batch, all proven, no row ticked):**
  - **f2ff9611 (master, on by default): cost-ordered first prepare** (heaviest first when there are no timing records). 150-function Toy Commander slice: prepare 198 and 205 s to 144 s, slots busy 88, 88 and 99%; verdicts and judged C byte-identical. The game_setup route now turns on the 4 Dreamcast oracle speed switches (it had them off; off is 2.4 times slower); existing games' project.json unchanged (Toy Commander still off).
  - **23af55a7 (master, on in both onboarding routes, off in config.json): TcDecode decode memo** keeps Ghidra's per-step decode and p-code with a first-hit self-check. 26 functions: prepare wall 122 to 45 s; `8c09d738` 121 to 34 s, `8c044ab0` 57 to 26 s. Vectors, expected and oracle_summary byte-identical (78 of 78), run and step counts identical, 26 of 26 verdicts. Existing games need `restamp_flags.py --scope oracle_decode_memo`. The 3,601 align runs on `8c09d738` are correct behaviour (address-error vectors), not waste. This replaces the in-flight align/bound memo extension below.
- Rows: none ticked (each still has a stated gain left). Notes added to Algorithmic complexity, Memoisation and Precomputation.

## Boot

- **Huge function (kit a879f7f4, `DP_TX_HUGE_FN`, off by default).** Power Stone 2 `8c188422` compile 588 s to 20.6 s with `/d2ReducedOptimizeHugeFunctions` on that object only. Replay: 0 differing frames. Frame time within noise from one paired run. The variant without force-inlined helpers built in 52 s but cost about 0.09 ms per tick: rejected. Splitting files is impossible (one function per file). The compiler cache (a768fab4) covers repeat builds. Open: the default stays off until more frame-time runs are done.
  - **Measured again, kept off:** 4 paired runs, 0 differing frames, frame time within noise; `8c188422` is below 0.004 ms per tick in the front-end recording (the earlier 0.35 ms is not reproduced, cause unknown). Default-on waits for a gameplay-recording check.
- **E-5 parallel boots (kit 46ab087d, `DP_BOOT_SPLIT`, off by default).** The gating boot takes 1.8 s instead of 20.5 s on Toy Commander, same verdict, identical gap list (empty for Toy Commander). The 20 s gap boot runs in the background. Needs the user's yes before going on: a run killed without an EXIT line after 600 vblanks would now pass the gate.
- Rows: none ticked. Notes added to Compiler optimisation, Scheduling, Early termination, Resource utilisation and Memoisation.

## Playtest loop

- **Go-live timing (Toy Commander).** Replay compare 12.2 s (in-game hashes; the PNG route was 39.8 s); launcher check 11.8 s game run plus 0.4 s ssh; push about 25 to 32 s (from logs). Every go-live route already uses hash compare; Power Stone 2's exe predates hash support until its next Start Game.bat build.
- **Go-live compare on frame hash v2 (game-monitor 40f641e7).** Toy Commander 12.1 s to 4.7 s, 3443 frames ALL SAME, a planted difference (21:9) is still caught. Falls back to v1 for exes without `--dump-hash-v`; each game gets v2 after its next rebuild.
- **Landed in the play repo:** abaf4ff (the launcher's laptop2 root was wrong, so Start Game.bat built stale source; fixed, proven on Toy Commander); 26faa3e (`gen_key.py` keeps gen output when only function bodies change: 18 to 74 s saved per go-live, 197 files identical to a full gen).
- **Branch `golive-cut-push` 2802241, not installed on laptop2, waits for the user's yes:** `live_push --dry-run`, `rows.sig` skip (2 to 2.7 s per push saved), no-op push skip.
- Rows ticked: Profiling and hotspots, Execution time and throughput (their only stated blocker was the unmeasured launcher check and push; every go-live step now has seconds). The push is the biggest measured step and its cut is not installed; that gain is tracked in other rows (Pipelining, Early termination). Notes added to Multiprocessing, Memoisation, Compiler optimisation, Scheduling, Early termination and Pipelining.

## Coordinator's decisions, fourth batch

- **Ticked:** Boot Scaling efficiency, Playtest Scaling efficiency (jobs 24/34/48 = 32.3/32.3, 32.6/32.1, 32.3/33.0 s on the main laptop; default already os.cpu_count()), Playtest Multiprocessing (`gen_wrap` scan on by default, 03085cba; 15.4 to 4.8 s, 198 of 198 identical, 0 differing frames).
- **Not ticked:** Raw C Memoisation (waiting on the user: seeding vectors from code bytes), Raw C Batch processing (`DP_JUDGE_CRT_DLL` about 0.03 s per function, link still about 0.064 s), Boot Batch processing (about 7 s of cl start-up in a 32 s build, no /MP).

## Fifth batch: rows a short measurement settles (2026-12-01, main laptop)

- **Ticked:** Boot Distributed computing (laptop2 plus MAGNUS 1059 s against 187.6 s alone) and Thread affinity (P core 9.82 s, E core 11.66 s, unpinned below-normal 9.92 s on P cores); Playtest Multicore (every phase full, parallel or serial), SSD / NVMe storage (Micron NVMe, 0.13 ms a small file with the scanner on, build flat from 24 to 48 jobs) and Compression (gzip level 3 on 25.2 MB: 0.41 to 0.46 s against 0.34 to 0.35 s plain, 27.3 to 3.3 MB).
- **Noted, open:** Boot Multicore and Pipelining; Playtest Asynchronous processing (check beside compare, up to 4.2 s), Pipelining (about 6 to 7 s a go-live), Memory allocation (no build tree here, not run) and Network optimisation (`golive-cut-push`, 2 to 2.7 s a push).
- Counts: Boot 33, Playtest 36, first tier 190 ticked and 125 open.
