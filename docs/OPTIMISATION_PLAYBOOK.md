# Optimisation playbook: what we measured, what worked, what did not

This page is for an engineer or an agent working on any project, not only this kit. It sums up about a week of
performance work (2026-11-28 to 2026-12-02) on a pipeline that turns game machine code into C and builds it into a
native program. The pipeline runs long queues of small items: Ghidra prepares each function, a translator writes C,
a judge compiles and runs the C against an emulator's answer key, then builds, replay compares and timing checks
follow. Most lessons are about queues, caches, processes and measurement, so they carry over to other work.

Read the numbers with care.
- Every number below is quoted from the study named beside it. None is estimated here.
- Most are **one run on a shared machine, not re-run** by a second person. A figure the study calls estimated,
  scaled, inferred or a stand-in is marked so here too.
- "Main laptop" is the machine whose numbers decide a release. "laptop2" and "MAGNUS" are two slower
  secondary machines.
- The full record is in [PERFORMANCE_CHECKLIST.md](PERFORMANCE_CHECKLIST.md) and the studies it links (listed at the
  end).

## 1. The method

1. **Measure before choosing.** Profile the real step, then split its wall time into parts that add up. A guess about
   where the time goes was wrong often enough to matter (section 4). Write down the split, the machine, the commit
   and whether other load was running.
2. **Rank by total cost over the whole queue, not per run.** A saving is worth its per-item gain times the number of
   items, times how often the queue runs. 0.1 s on each of 80,000 items is 2.2 hours. Nothing is dropped for being
   small; it is dropped only for being small *in total*. The reverse holds too: a 300 s saving on a step that runs
   once a month ranks below a 3 s saving on every build.
3. **Know the noise before claiming a gain.** On a shared machine the same run varied by about 25% in wall time
   ([RAWC_LOG](PERFORMANCE_CHECKLIST_RAWC_LOG.md), the emulation rate). Summed per-item CPU seconds were
   far steadier: 0.13% to 0.37% between a pair of identical runs, against 1.5% to 1.6% for wall time and items per
   minute ([RAWC_REVIEW2](PERFORMANCE_CHECKLIST_RAWC_REVIEW2.md), "A. Noise"). So compare summed per-item time where
   you can, pair and interleave runs (A, B, A, B), and treat a difference inside the spread as no result.
4. **One change at a time, behind a switch.** Each change landed default off, was proven to give identical output with
   the switch on, and was turned on in its own commit. "Identical" means byte-equal outputs (verdict rows, generated
   files, stamps) or, for a built program, a replay with 0 differing frames. Off must stay exactly the old behaviour,
   so a fault can be switched away without a revert.
5. **A row is closed only on a measurement or a stated reason.** "In use" is not closed while a measured gain is left.
   "Not measured" is never closed. A stated reason must name a file, line or number, and a proposed close that did not
   was refused ([SWEEP](PERFORMANCE_CHECKLIST_SWEEP.md), "What was ticked, and what was refused").
6. **Record what was dropped and why,** with its numbers. Several ideas came back later. The record of the earlier
   measurement saved a second trial (section 3).
7. **Keep a benchmark that repeats.** It needs one command, a fixed sample of items and the same output shape every
   time: items per minute, time per phase, busy share and bytes written, kept per machine. Every later change is shown
   on it before and after. The benchmark itself had faults (section 4), so check that its numbers match the real
   tool's.
8. **Route heavy runs through a job registry.** It refuses a duplicate of a running job and a re-run of a failed one
   with the same limits, and points to a finished job's result. A repeat boot with nothing changed was answered "not
   run, already finished" in 2.9 s instead of a 153.3 s rebuild ([SWEEP](PERFORMANCE_CHECKLIST_SWEEP.md),
   "Second-list batch measured 2026-11-29 (night)").
9. **Cut work before adding hardware.** Order: remove work and fix the algorithm, then data layout, then the
   processor's instructions, then cores, then more machines; re-measure after each. One good core beat many poor ones.
10. **List every thread, task and process a run starts** before judging where its time goes, with CPU per thread.
    A review of another program sampled only the main thread and missed a network call made at every launch.
11. **In an app with a window, keep the window's own thread free,** and re-time start-up after any change to the
    start-up path. Not measured here: the operator app has two fixed polling sleeps (section 6).

The checklist applied 45 general fundamentals (parallelism, memory, computation, I/O, orchestration, measurement) to
each of seven steps (315 rows), plus 28 second-tier rows: theoretical floor, work that need not be done, hardware
counters, compile once.

## 2. What worked

Each entry gives the technique, the case here, the numbers, where the study is, and when it applies elsewhere.

**Restore only what a test changed, not the whole state.**
- Here: the judge's runner copied a 16 MB memory image back before each of about 96 test vectors, four runs per
  function. It now resets only the pages a vector wrote, and builds per-run constants once.
- Per function 1,263 to 500 ms at 1 job; 68.1 to 280.4 functions a minute at 8 jobs. The full-copy fallback was used
  0 of 22,636 times. Verdicts were identical.
- Study: [RAWC_JUDGE](PERFORMANCE_CHECKLIST_RAWC_JUDGE.md), "G. Landed: list reset and per-run constants".
- Applies when: a harness resets large state per case and memory bandwidth, not compute, is the cap. Time per case
  grew with parallel jobs because they shared the copy bandwidth.

**Memoise derived results that cannot change, inside a third-party engine, with a self-check.**
- Here: a profile showed instruction decode at 45.1% and p-code generation at 30.4% of emulation samples. A decode
  memo keyed on the instruction bytes was added. Its first hit is checked against the old path, and a difference
  turns it off.
- 26 functions: prepare wall 122 to 45 s, script time 304.7 to 101.4 s, outputs byte-equal.
- Study: [RAWC_LOG](PERFORMANCE_CHECKLIST_RAWC_LOG.md), "Decode memo, 2026-12-01"; whole-game figures in
  [the checklist](PERFORMANCE_CHECKLIST.md), Raw C, "Algorithmic complexity".
- Applies when: a profile shows most time spent re-deriving the same result from the same immutable input.

**Remove a hidden per-step cost the profiler exposes.**
- Here: Ghidra's emulator threw and caught an exception twice per decode, so it built a stack trace each time.
- One function's script time 97.5 s to 60.0 s; harness outputs equal.
- Study: [RAWC_LOG](PERFORMANCE_CHECKLIST_RAWC_LOG.md), "The per-step exception removed, 2026-11-29".
- Applies when: an exception, a stack walk or logging is the innermost frame in a large share of samples.

**Skip a whole stage when nothing it reads has changed, and make the key exact.**
- Here: a code generator ran on every build. A stamp of its inputs now skips it.
  - No-change build: 10.3 to 1.7 s on one game and 27.8 to 1.8 s on another.
  - Generated folders byte-identical (4,593 and 8,062 files).
  - A later check found the key holding a per-run id and a timestamp, so it never hit. Taking them out gave a
    no-change boot of 8.3 to 0.74 s.
- Study: [BOOT_BUILD](PERFORMANCE_CHECKLIST_BOOT_BUILD.md), "Landed 2026-11-29".
- Applies when: one serial step dominates an otherwise incremental rebuild. Test that the key both hits on no change
  and misses on a real change.

**Hash inside the producer instead of writing files to compare.**
- Here: the replay compare wrote a PNG per frame for both sides (2,091 MB a side), then compared them. The game now
  hashes each frame in memory, and a word-wide hash replaced a byte-wise one.
  - One compare: 152.9 s and 87 MB peak to 55.8 s and 35 MB.
  - Hashing: 4.53 to 1.10 ms a frame.
- Study: [BOOT_BUILD](PERFORMANCE_CHECKLIST_BOOT_BUILD.md), "Landed 2026-11-29"; [SWEEP](PERFORMANCE_CHECKLIST_SWEEP.md).
- Applies when: an artefact is written to disk only to be read back and compared.

**Stop at the first difference, and keep the side that does not change.**
- Here: the compare now stops at the first differing frame and keeps the reference build's hashes.
  - Planted difference: 24.2 to 2.6 CPU s.
  - The cost of playing the reference side went from 3.4 s to 0.5 s.
- Study: [STEPS_NATIVISER_PLAYTEST](PERFORMANCE_CHECKLIST_STEPS_NATIVISER_PLAYTEST.md), Playtest rows.
- Applies when: one side of an A/B check is fixed, and a failing check has nothing more to say after its first failure.
  The first try had no effect: the program buffered its output file and opened it unshared, so the early stop never
  fired. Check that a stream is really readable while it is written.

**Overlap independent steps.**
- Here: the launcher check now runs beside the replay compare. A go-live went from 30.3 to 18.45 s.
- Here: a judge now pre-warms in batches while the producer runs. Its final pass went from 162.4 to 15.7 s, and the
  producer slowed only inside its noise.
- Study: [the checklist](PERFORMANCE_CHECKLIST.md) (Playtest); [SWEEP_LANDED_1130_NIGHT](PERFORMANCE_CHECKLIST_SWEEP_LANDED_1130_NIGHT.md).
- Applies when: neither step reads the other's output and the machine has idle cores during one of them.

**Do not start work that cannot give an answer.**
- Here: one judge pass ran test vectors that had no reference result, and each ran to its time limit.
- Judge of 92 functions: 333 to 45 s, the same verdict on every row.
- Study: [STEPS_NATIVISER_PLAYTEST](PERFORMANCE_CHECKLIST_STEPS_NATIVISER_PLAYTEST.md), Nativiser rows.
- Applies when: a verifier has per-item time limits and some class of item can never produce a verdict.

**Treat one pathological item on its own.**
- Here: one huge generated function took 588 s to compile and gated the whole build. A compiler flag for huge
  functions, used only on that file, cut it to 20.6 s. The replay gave 0 differing frames, and frame timing stayed
  inside its run-to-run spread.
- Study: [SWEEP_LANDED_1201](PERFORMANCE_CHECKLIST_SWEEP_LANDED_1201.md), "Boot";
  [STEPS_ONBOARD_BOOT](PERFORMANCE_CHECKLIST_STEPS_ONBOARD_BOOT.md), Boot row "Compiler optimisation".
- Applies when: a critical-path chart shows one item running alone for minutes after everything else has finished.
  Reordering the queue did not fix it (section 3); treating the item did.

**Order the queue by recorded cost, heaviest first.**
- Here: a 150-function slice went from 198 and 205 s to 144 s, with verdicts byte-identical.
- Past cost predicted the next cost well: a rank correlation of 0.891. Code size predicted it poorly: 0.552.
- Study: [the checklist](PERFORMANCE_CHECKLIST.md), Raw C rows "Precomputation" and "Load balancing".
- Applies when: the queue's wall time is set by a long tail and past timings exist. Without records, size alone was
  worse than no ordering (section 3).

**Keep helpers alive instead of starting one per item.**
- Here: the translator now runs as a kept child process. Translate time went from 140 to 41 s on 514 functions, and
  the total from 2.896 to 2.712 s a function (6.4%).
- Here: Ghidra servers are now restarted less often. Server lives fell from 16 to 4, and start-up cost from 2.1% to
  0.7% of slot time.
- Study: [the checklist](PERFORMANCE_CHECKLIST.md), Raw C rows "Batch processing" and "Precomputation".
- Applies when: process or interpreter start-up is a fixed cost per item.

**Write shared state less often as it grows.**
- Here: the ledger save after every job was batched to at most once every 5 s. Saving went from 320 to 328 ms to
  16 ms a job, and the queue from 198.9 to 202.3 to 310.7 to 316.4 functions a minute
  ([RAWC_JUDGE](PERFORMANCE_CHECKLIST_RAWC_JUDGE.md), "H. Landed").
- Here: a results checkpoint now saves at intervals that grow with the run. On an 80,000-row **stand-in**, 801 saves
  costing 312.7 s and 11.22 GB fell to 11 saves costing 2.0 s. The final file was identical. It has not been checked
  on a real run of that size.
- Applies when: a whole file is rewritten per item, so the total cost grows with the square of the queue length.

**Remove repeated work inside one run.**
- A generator read every file once per wrapper, about 175,000 reads. A one-function build went from 15.4 to 4.8 s,
  with byte-identical output ([STEPS_NATIVISER_PLAYTEST](PERFORMANCE_CHECKLIST_STEPS_NATIVISER_PLAYTEST.md),
  Playtest row "Multiprocessing").
- A freshness check rebuilt the same inputs for every item. It now shares one set across the list: 9.0 ms to 0.74 ms
  an item, with the same decisions ([the checklist](PERFORMANCE_CHECKLIST.md), Raw C row "Incremental computation").
- A restamp scan went from 253.7 to 19.7 s of CPU, with identical stamps
  ([SWEEP_LANDED_1130_NIGHT](PERFORMANCE_CHECKLIST_SWEEP_LANDED_1130_NIGHT.md)).
- A job-start fingerprint over 26,941 files moved from walk-and-stat to one directory listing with its stat data:
  3.43 to 4.18 s became 0.97 to 1.72 s, over 10 runs each, with equal values. It landed as 85aca9ad.
- Applies when: a profile shows the same file read, parsed or hashed many times in one run.

**Use columns, not one object per sample, in analysis code.**
- A timing report went from 5.2 to 5.4 s to 3.5 to 3.6 s, and its peak memory from 896 to 417 MB, with byte-identical
  output. This was measured on a **made-up** run folder. On a real one it went from 1.9 to 1.5 s.
- Study: [STEPS_NATIVISER_PLAYTEST](PERFORMANCE_CHECKLIST_STEPS_NATIVISER_PLAYTEST.md), Nativiser row "Multicore".
- Applies when: analysis code loops over millions of small tuples or records.

**Raise parallelism only to the measured point.**
- Here: the cap on Ghidra workers went from 5 to 8, and throughput from 88.6 and 85.7 to 103.8 functions a minute
  (+21%).
- Study: [the checklist](PERFORMANCE_CHECKLIST.md), Raw C row "Multicore".
- Applies when: CPU and memory both have room at the current cap. On this pipeline, more slots stopped helping once
  one long item set the wall time.

**A compiler cache, keyed on the preprocessed source.**
- A fresh build folder on a warm cache took 185 s against 304 s uncached, with 5,124 hits of 5,124.
- The first key was wrong (section 4).
- Study: commit 4912ecf5 and [LESSONS.md](LESSONS.md), row 33.
- Applies when: many build folders compile the same sources. The key must cover every header's content.

**Run Python work in processes, not threads.**
- Python threads share one interpreter lock. Another program's 8 threads ran only 2.7 times faster than 1. Here the
  one-process judge's per-function work stretched 5 to 10 times at 8 jobs ([RAWC_JUDGE](PERFORMANCE_CHECKLIST_RAWC_JUDGE.md)).
- Applies when: parallel Python makes many small calls. Use processes, native code, or fewer and larger calls.

**Check that library routines use the processor's built-in instructions.**
- Evidence from another program of the same owner (2026-12, not this kit): its file hashing moved from a routine of
  its own to the operating system's SHA-256, which uses the CPU's SHA instructions: 567 to 2,120 MB/s per thread.
- Here it gave nothing, because it was already in use: Python's `hashlib` SHA-256 measured 4,184 MB/s on the main
  laptop and 2,228 on laptop2, level with Windows' own routine (4,053 and 2,298). MAGNUS's CPU lacks the
  instructions: 497 and 426. Measured 2026-12-03 on 64 MB in memory, best of 3, one thread.
- Applies when: hashing, checksums, compression or copying is a real share of a step and the routine is hand-written
  or old. Measure MB/s on each machine first. A small-file figure (430 MB/s on a 46 MB zip) is file overhead.

## 3. What did not work

**Splitting one run over several machines.** A 640-function list split between two machines took 1,059 s against
187.6 s on the faster machine alone. The slower machine's rate fell from 49 to 7.2 functions a minute on its share.
The faster machine's wall time barely moved, because a few long items set it. Every result from the second machine
carried a different engine stamp, so it would have been redone anyway. Run the whole job on the biggest free machine
([the checklist](PERFORMANCE_CHECKLIST.md), Raw C row "Distributed computing").

**JVM tuning.** Settings were tried one at a time against a baseline with a 2.4% spread each way:
- SerialGC -3.3% (inside the spread); GC threads 1 or 4: 0 and +1%; heap 1 GB or 4 GB: +2% each.
- A higher JIT compiler thread count: +6% worse. Stopping at the first JIT tier: much worse.
- Only ParallelGC came out ahead (-5.9%).
Defaults were close to best ([RAWC_LOG](PERFORMANCE_CHECKLIST_RAWC_LOG.md), "Ghidra-side battery, 2026-11-29").

**Pinning processes to cores.** Pinning to the performance cores made the summed script time 18.8% *slower*, and an
estimated saving was withdrawn ([RAWC_REVIEW2](PERFORMANCE_CHECKLIST_RAWC_REVIEW2.md), "Landed after the review").
Elsewhere pinning stayed inside the noise.

**Reuse across projects by content.** It looked like the largest possible win. Between two games, 1,025 of 9,650
functions had identical code with the addresses masked out. But 0 of 1,094 test harnesses were byte-identical,
because the test seed and metadata name the address ([the checklist](PERFORMANCE_CHECKLIST.md), Raw C row
"Memoisation"). Across five games, at most 6.8% of bytes repeat, about 9 s a game
([STEPS_ONBOARD_BOOT](PERFORMANCE_CHECKLIST_STEPS_ONBOARD_BOOT.md), Onboard row "Memoisation").

**Predicting slow items from their size.** Size ranked cost poorly: a rank correlation of 0.648 for bytes. Two of the
slowest functions were 28 and 38 bytes. Scheduling biggest-first was worse than address order: +93 s at 5 slots and
+49 s at 8 ([RAWC_REVIEW2](PERFORMANCE_CHECKLIST_RAWC_REVIEW2.md), "Row measurements"). Recorded cost worked
(section 2).

**Several judge processes instead of one.** A stand-alone estimate gave 696 functions a minute. The real tool on one
machine gave 263.6 to 348.0 at every split ([RAWC_JUDGE](PERFORMANCE_CHECKLIST_RAWC_JUDGE.md), "H. Landed"). On
another machine the same split later gained 30%. The answer depends on the machine, so measure it on the real tool
there.

**Slowest objects first in a build.** Estimated at 210 s a fresh folder, measured at 26 s (3.5%), with unknown
noise. The one huge object still finished last ([SWEEP](PERFORMANCE_CHECKLIST_SWEEP.md), "Fixes tried 2026-11-29
(evening)"). Treating that object fixed it (section 2).

**Caching a scan that was already cheap.** A report's scan step was recorded as 3.8 s a round, and a cache was written
for it. Measured on real input, the scan was 0.10 s of a 1.3 s report, and the cache was not landed (section 5).

**Using a second machine under someone else's load.** On a loaded secondary machine, a clean build at 20 jobs took
1,570 s against 1,015 s at 10 jobs when quiet. Free RAM reached 0 GB and swap grew by 3.7 GB
([SWEEP_LANDED_1130_NIGHT](PERFORMANCE_CHECKLIST_SWEEP_LANDED_1130_NIGHT.md), "Nativiser NP-M1 batch 2"). During one
release, that machine's builds timed out at 1,500 s, and the builds had to move to the main laptop.

**Memory-mapped files, compression and bigger buffers** where the cost was file count or CPU:
- mmap: 0.095 s against 0.067 s for a plain read; a large read buffer: 606 against 603 ms; a report read from
  compressed files was not faster ([STEPS_FPS_RELEASE](PERFORMANCE_CHECKLIST_STEPS_FPS_RELEASE.md); [the checklist](PERFORMANCE_CHECKLIST.md)).

**Reusing the emulator between test runs.** Building it was 3 s of 1,952 s, so there was nothing to save
([the checklist](PERFORMANCE_CHECKLIST.md), "Techniques beyond the list").

**A tighter kill limit.** Killing items at a multiple of their recorded time removed kills, but wall time was 9 to 16%
longer because the rescued items then ran to the end ([the checklist](PERFORMANCE_CHECKLIST.md), "Biggest open
items").

**A first report speed-up.** Bulk decoding and a key cache were slower or flat (6.3 to 6.47 s; the key cache was
slower everywhere). The cause was the data shape, one tuple per sample. The column rewrite in section 2 fixed it
([SWEEP](PERFORMANCE_CHECKLIST_SWEEP.md), "Fixes tried 2026-11-29 (evening)").

**Switching off an analysis pass.** It promised 19.2 s on one game. On a second game it was worth about 1 s; the rest
was an order effect between runs. It was left on ([STEPS_ONBOARD_BOOT](PERFORMANCE_CHECKLIST_STEPS_ONBOARD_BOOT.md),
Onboard row "Algorithmic complexity").

## 4. What the measurements got wrong, or nearly

**Stale numbers.** A figure is true for the code it was measured on.
- "114 s per go-live" for the compare was the old PNG route; the hash compare was 4.2 to 4.7 s
  ([BOOT_BUILD](PERFORMANCE_CHECKLIST_BOOT_BUILD.md), "E", update of 2026-12-01).
- A planned "heaviest section only" timing promised 306 s, but the whole check was 63 s. The 3.8 s scan above
  measured 0.10 s. Re-measure before building on an old number.

**Stand-ins instead of real runs.**
- A scratch copy lacked the harness text files, so every memo key missed. A 366 s "repeat judge" figure was withdrawn
  ([SWEEP](PERFORMANCE_CHECKLIST_SWEEP.md), "Fixes tried 2026-11-29 (evening)").
- The benchmark set an environment variable that slowed translation: 387 against 230 thread ms, so throughput read
  12% low ([RAWC_REVIEW2](PERFORMANCE_CHECKLIST_RAWC_REVIEW2.md), "Landed after the review").
- Report timings came from made-up run folders, and the 80,000-row figures from stand-in jobs.
A stand-in can prove identical output. It can only suggest a time.

**A cache key that missed an input.**
- The boot build's job key held the *count* of translated files, not their content. A changed file with the same count
  reused the old program and its verdict. The key now holds a stat of every file
  ([SWEEP](PERFORMANCE_CHECKLIST_SWEEP.md), "Fix that followed: the boot build's job key").
- The compiler cache's direct mode removed folder names from the command line, so two games' generated include folders
  looked the same. One game's build took 192 of another's objects, 21 of them with different code. Two failed to link,
  and the rest would have been silent. The key is now the preprocessed file, and a built-in check refuses objects made
  from another build's headers ([LESSONS.md](LESSONS.md), row 33).
- The opposite fault also happened: a key held a per-run id, so it never hit (section 2).
For every cache, test one input change of each kind and check that it misses.

**A merge that silently dropped work.** A go-live joined the live line and master by taking one side's files. That
dropped earlier fixes that existed only on the live line. It was caught and rolled back before anyone fetched it, then redone as
a true merge. Join lines with a real merge and diff the result against both parents.

**A replay compared against the wrong reference.**
- The compare for a go-live must be against the previous live pair, not an older build that happened to be installed.
- Two timing checks ran on builds too old to record the data, and failed after 80.9 and 93.9 s. They now stop at once
  with "no verdict" ([FPS_RELEASE](PERFORMANCE_CHECKLIST_FPS_RELEASE.md), "D. The seven faults").

**Tools that report success on failure.**
- A judge exited 0 when every function "cannot judge". A checklist row claimed each run recorded other processes'
  load, but the code never did ([FPS_RELEASE](PERFORMANCE_CHECKLIST_FPS_RELEASE.md), "D"). Read the code a claim rests on.

**Arithmetic and pairing.**
- "About 7,000 steps a second" counted killed functions' time but not their steps. The real rate was 40,000 to 60,000.
- A hardware-counter capture paired counts per thread, not per processor, and was redone ([RAWC_LOG](PERFORMANCE_CHECKLIST_RAWC_LOG.md)).

**Noise read as an effect.**
- "Longest first is slower" rested on one valid run under load. A quiet re-run reversed it
  ([SWEEP](PERFORMANCE_CHECKLIST_SWEEP.md), "Batch Q1" against "Prepare order settled").
- One census took 301 s one day and 121 s another ([ONBOARD_NATIVISER](PERFORMANCE_CHECKLIST_ONBOARD_NATIVISER.md)).

**Ticks taken back.** Nine closed rows of one step went back to open when the rule was tightened: their reason covered
only part of the step, or was false ([FPS_RELEASE](PERFORMANCE_CHECKLIST_FPS_RELEASE.md), "G"). Three more reopened
because a stated bound above zero is not "no gain left".

## 5. Using many LLM agents for review

Two kinds of review were run with many GPT agents working read-only. Every finding was then checked by hand and timed.
Cost is given in tokens. The records are [GPT_SCANS](PERFORMANCE_GPT_SCANS_1203.md),
[GPT_SHORTLIST](PERFORMANCE_GPT_SHORTLIST_1203.md) and [GPT_AUDIT](PERFORMANCE_CHECKLIST_GPT_AUDIT_1203.md).

**Line-level scan: each agent gets pieces of source and is asked for waste.**
- The Python tools: 717 pieces of 657 files, 4.77 M tokens. A hand spot-check of 24 findings found 4 real, 16 trivial
  and 4 wrong.
- The C runtime: 504 pieces, 3.48 M tokens. A spot-check of 20 found 3 real, 13 trivial and 4 wrong. About one in six was real.
- A sceptical second pass over all 2,528 findings took 128 agent runs and 6.65 M tokens, and kept 442. An independent
  read of 16 kept ones found 9 real, 5 trivial and 2 that the code shown could not settle. Of 6 rejected ones, 1 was
  real.
- The five rated highest were timed, and none was worth fixing. The agents marked nearly everything "high".
- The scans produced one fix: a judge gather loop. On 80,000 stand-in jobs it went from 157 to 16 s.

**Workflow-level review: each agent gets one stage of the workflow, with its code, and is asked what that stage does
that it need not.**
- 66 slices took about 1.7 M tokens with the second pass, and gave 59 findings.
- The sceptical second pass kept 18 (41 trivial, 0 wrong). The hand check of the 18 found 3 worth timing, and 1 that
  was wrong although the pass had said none were.
- Of the 3: two landed (the job-start fingerprint and the growing checkpoint in section 2), and one was already in
  place on the machine that runs it.

**Pilots with expected answers.**
- Each job first ran on a few items whose answers were known.
- The second pass's first prompt was "too ready to say wrong" (5 of 9). After a prompt fix it scored 9 of 9.
- Pilots that passed 7 of 7 still gave 4 wrong findings in 24 and 4 in 20.
- A known subtle lead (a folder deleted and recopied before the check that would have skipped it) was missed in both
  pilots. A pilot checks the prompt. It does not predict the hit rate.

**Patches in triplicate.** Nine agents wrote three independent attempts per fix, using 0.34 M tokens. For the
fingerprint, one attempt was used, one was rejected for no gain, and one declined for a reason kept in the module's notes.
The chosen patch was then edited by hand for layout and placement, timed, and proven equal before landing. The scan
cache patch gave identical output but was not landed, because the time it saved was not there.

**Verdict.**
- The workflow-level review (about 1.7 M tokens, plus 0.34 M for the patches) gave two landed fixes.
- The line-level scans (4.77 M + 3.48 M tokens, plus 6.65 M for their second pass; about 15.3 M for that day with the
  rows audit) gave one fix and a 442-row list whose top five were worth nothing.
- LLM review is cheap at finding code that does what the claim says. It is poor at saying whether fixing it pays. The
  agents also quoted stale line numbers, cited files that had moved, and repeated stale estimates from the docs.
- Review a stage rather than single lines, add a sceptical pass, read every survivor yourself, and time it before
  writing a fix.

## 6. Still open and unmeasured

- **No whole game has been timed end to end since these changes.** Each gain is measured on its own step, a slice or a
  sample. How they add up over one game, from disc to playable, is not measured.
- **The checklist is not finished.** First tier: 223 of 315 rows ticked, 92 open. Second tier: 3 of 28. Most open
  rows need a measurement on the main laptop or the owner's decision ([the checklist](PERFORMANCE_CHECKLIST.md)).
- **Proven on stand-ins only.** The growing checkpoint and the gather loop were not re-checked on a real judge run
  of that size, and the kept timing verdict was proven with a stand-in program.
- **A compiler cache question.** It is not established whether a build made before the key fix holds a wrong cached
  object.
- **An unexplained cost.** A warm compiler cache still spent 55% of the uncached compile time in one measurement
  ([STEPS_ONBOARD_BOOT](PERFORMANCE_CHECKLIST_STEPS_ONBOARD_BOOT.md), Boot row "Memoisation").
- **The floors are far off.** The judge's measured floor is 67 to 75 ms a function against 188 to 197 ms today
  ([TIER2](PERFORMANCE_CHECKLIST_TIER2.md), "Raw C"). Profile-guided optimisation has not been tried.
- **Hashing in the C runtime** has not been checked for the processor's instructions (section 2, last entry).
- **Leads found but not timed.** A second CPU's judge re-translates every function on every rerun. One judge removes
  and recopies each harness folder before the signature check that would skip it. Two fixed polling sleeps (30 s and
  10 s) in the operator app.

## Where the studies are

| Study | What it covers |
|---|---|
| [PERFORMANCE_CHECKLIST.md](PERFORMANCE_CHECKLIST.md) | The rule, the counts per step, the Raw C rows, ideas beyond the list, biggest open items |
| [RAWC_LOG](PERFORMANCE_CHECKLIST_RAWC_LOG.md), [RAWC_REVIEW2](PERFORMANCE_CHECKLIST_RAWC_REVIEW2.md), [RAWC_JUDGE](PERFORMANCE_CHECKLIST_RAWC_JUDGE.md), [RAWC_GHIDRA_REQ](PERFORMANCE_CHECKLIST_RAWC_GHIDRA_REQ.md) | Prepare, translate and judge: benchmark, noise, JVM battery, memos, reset, server lives |
| [STEPS_ONBOARD_BOOT](PERFORMANCE_CHECKLIST_STEPS_ONBOARD_BOOT.md), [ONBOARD_NATIVISER](PERFORMANCE_CHECKLIST_ONBOARD_NATIVISER.md), [BOOT_BUILD](PERFORMANCE_CHECKLIST_BOOT_BUILD.md) | Onboarding, boot build, generator, compiles, replay compare |
| [STEPS_NATIVISER_PLAYTEST](PERFORMANCE_CHECKLIST_STEPS_NATIVISER_PLAYTEST.md) | Nativiser judge and report, playtest builds, go-live |
| [STEPS_FPS_RELEASE](PERFORMANCE_CHECKLIST_STEPS_FPS_RELEASE.md), [FPS_RELEASE](PERFORMANCE_CHECKLIST_FPS_RELEASE.md) | The timing check and release packaging, seven faults |
| [SWEEP](PERFORMANCE_CHECKLIST_SWEEP.md), [LANDED_1129](PERFORMANCE_CHECKLIST_SWEEP_LANDED_1129.md), [LANDED_1130_NIGHT](PERFORMANCE_CHECKLIST_SWEEP_LANDED_1130_NIGHT.md), [LANDED_1201](PERFORMANCE_CHECKLIST_SWEEP_LANDED_1201.md) | Row-by-row sweep, ranked fixes, decisions, what landed when |
| [TIER2](PERFORMANCE_CHECKLIST_TIER2.md) | Floors, work that need not be done, hardware counters, compile once |
| [GPT_AUDIT](PERFORMANCE_CHECKLIST_GPT_AUDIT_1203.md), [GPT_SCANS](PERFORMANCE_GPT_SCANS_1203.md), [GPT_SHORTLIST](PERFORMANCE_GPT_SHORTLIST_1203.md) | The LLM reviews and what came of them |
| [LESSONS.md](LESSONS.md) | Faults that wasted time or gave wrong answers, and what guards them now |
