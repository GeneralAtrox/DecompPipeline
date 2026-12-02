# Too Human: where a gameplay frame goes (x360-perf, 2026-11-24)

Question: is Too Human a fit for nativiser milestone 2 (direct calls, registers as locals, real returns)? Only if a large
share of its frame is translated game code and call dispatch rather than drawing.

## How it was measured

- Build: DP `x360-perf-live` (785271787 = `x360-perf` 8b62c970b + `x360-th-drawcut`, i.e. the live kit plus the
  multi-thread sampler), on MAGNUS, exe sha256 be4cd65f1919. MAGNUS is slower than the user's laptop: these numbers
  give the split, not a pass or fail against 16.67 ms.
- Run: no window, 2560x1600, real clock, the user's save, `START@40` and `XB_AUTO_A` to tick 2200 (the route the
  th-lead profiles used). Sampler: `--perf-sample 2500 --perf-from 200`, every guest thread (18 of them got a slot,
  none was refused), 30,823 passes.
- Stretches from the game log's own markers: menu = ticks 333-506 (after the class-selection load, to
  `StopAndFade`); gameplay = ticks 845-2200 (after the `valkyrie.bnk` load ends at 815), 1,355 frames.
  Streaming loads inside gameplay (xma audio) stay in; 933 frames of gameplay lie outside them (74.8 s).
- Method per number: the part split, top functions and the 80% count come from **sampling** (thread suspend +
  context + the kit's guest call ring); the call counts come from **instrumentation** (a per-thread counter in
  `tc_call_inner`, only while the sampler is live). Sampler on vs off, gameplay frames outside loading:
  make p50 51.76 vs 52.15 ms, so the sampler does not move the median (p99 88.1 vs 74.8 ms).
- Analysis: `port/tools/perf.py threads --a OUT --exe xbox_run.exe --run RUN/prof --stretch gameplay:845:2200
  --stretch menu:333:506 --verdicts <ws>/state/translator_verdicts.json`. Output: `threads-gameplay-menu.md` here.

## Gameplay, game thread (the frame's critical path: busy 50.9 of 55.2 ms a frame)

| Part | ms/frame | share |
|---|---|---|
| graphics: command-buffer replay, draw submission, driver | 31.15 | 56% |
| C runtime and libraries (memcpy and the like) | 6.87 | 12% |
| translated game code | 5.23 | 9% |
| call dispatch (lookup by address) | 4.49 | 8% |
| other translated-code runtime (memory, FPU) | 2.30 | 4% |
| present, waiting, idle | 2.59 | 5% |
| ready but not run by Windows | 1.61 | 3% |
| kernel/system calls 0.54, other kit 0.37 | 0.91 | 2% |

Other threads: four workers (entry 82a78630, under fn_829b89e8) busy 28-31 ms a frame each, ~15 ms translated and
~5-6 ms dispatch each, running beside the game thread (it waits only 2.6 ms a frame). One more thread (thread 19) is
busy 54 ms a frame: 15 ms translated, 36 ms in a library, with fn_826c7938 the top self function (29 ms a frame over
all threads), which looks like a spin wait rather than work.

Dispatch calls (whole sampled run, ticks 200-2199): the game thread makes 31,300 translated calls a tick
(4.49 ms, about 140 ns a call); all threads 221,609 translated calls, 10,318 import calls and 5,045 library
entries a tick (28.6 ms a frame of dispatch summed over threads).

Translated functions seen in gameplay: 1,014; 56 hold 80% of translated time. Of those 56, none has a judge
verdict (`translator_verdicts.json` holds 533 verdicts, 505 PASS, none of them hot).

## Verdict

Milestone 2 could reach at best translated + dispatch + runtime on the game thread, 12.0 ms of 55.2 (22%), and
realistically the dispatch share (4.5 ms, 8%) plus part of the rest. Drawing (31 ms) is out of its reach; library time (7 ms) was
not split by caller in this run, so whether it sits under drawing or under game code is not measured. Too Human is a poor milestone 2 candidate on this split, and none of
its hot functions is judged, so the nativiser could take none of them today.
