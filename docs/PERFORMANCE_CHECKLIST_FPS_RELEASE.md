# Performance review: 60 fps check and Release (measured, 2026-11-29)

A measured review and audit of the 60 fps check (Game Monitor step 7) and Release (step 8), by a reviewer-measurer on laptop2, one run each. This is a shortened record. The full report (350 lines, every table) is `.work\checklist-1129\fps-release-review.md` on the main laptop; it is not committed. Nothing in the pipeline was changed by the review. The rows it led to are in [PERFORMANCE_CHECKLIST_STEPS_FPS_RELEASE.md](PERFORMANCE_CHECKLIST_STEPS_FPS_RELEASE.md); the entry page is [PERFORMANCE_CHECKLIST.md](PERFORMANCE_CHECKLIST.md). Marks: (scaled) = worked up from a measured figure, (inferred) = a reading of the code, (read, not run) = code read, not executed.

**laptop2's fps figures are not a verdict.** The verdict on 60 fps comes only from the user's main laptop. Both builds used also print the older verdict line.

## A. How it was measured

- **Machine:** laptop2 only (20 logical cores, Intel Iris Xe). Nothing ran on the main laptop except file reads. MAGNUS not used. Work folder `.work\fps-rev` on laptop2, deleted at the end (1,728 files, 105.3 MB).
- **Games:** private copies only. Power Stone 2: two builds (2026-11-25, 42 MB; 2026-11-14), recording `20261107-111340.ptrec` (3,061 vertical blanks), Europe disc read in place. PenPen (`port\build\onboard`, 12 MB) was used for packaging only; it faults at boot on laptop2 (see H), so it gave no timing run.
- **60 fps check:** the Game Monitor's exact command (`gm_timing.py:70-72`), once per build, through `tools/jobreg.py run`, headless (`--no-window`). Parts timed from file creation and last-write times in the run folder and the game log's END line. One run per build, no repeats: run-to-run noise is not known.
- **Release:** only `package_release.py`'s zip and hash steps and PowerShell's `Get-FileHash` were run. `publish-release.ps1`, `sign-release.ps1`, `check-port.ps1` and every `gh` call were read, not run. The key and `config.local.json` were not opened.
- Six jobs went through the registry on laptop2 (two failed PenPen recordings, two disc trials, two check runs).

## B. 60 fps check

The button runs `perf.py segment --replay REC --from 0 --size 2560x1600 --keep --calls ... --no-window --stop-at STOP` (`gm_timing.py:57-74`), main laptop only, `MAIN_LAPTOP_OK=final-timing`, tool limit 3 h. STOP is the recording's blanks capped at the first hour; timeout is 1.5 x STOP/rate + 300 s. In `perf_late.main` (`perf_late.py:328-399`): (1) timed run, real clock, above-normal priority, `--play-summary on --play-frames --perf-sample 500 --perf-samples`; (2) call-counting pass, same replay, `--headless --fixed-clock 1 --prof on --prof-calls`; (3) `segment.json`; (4) report stage; (5) the Game Monitor reads the verdict from `run.log` (`gm_timing.py:99-106`, `:149-176`).

### Time split of one check (laptop2, Power Stone 2, 3,061 blanks)

| Part | Build of 11-25 | Build of 11-14 | Share (11-25) |
|---|---|---|---|
| Python start to exe start | 0.4 s | 0.5 s | 0.5% |
| Timed run (game's own END line: 72 s and 85 s) | 72.7 s | 85.5 s | 89.9% |
| Hand-over to the call-counting pass | 0.3 s | 0.4 s | 0.4% |
| Call-counting pass | 6.9 s | 6.8 s | 8.5% |
| `segment.json`, report attempt, exit | 0.6 s | 0.7 s | 0.7% |
| **Total** | **80.9 s** | **93.9 s** | |
| Report stage | not produced | not produced | |

- **The timed run is the recording's length by construction.** laptop2 could not keep 60 blanks a second at 2560x1600 (42 a second, `tick_ms` p99 100 ms), so 3,061 blanks took 72.5 s instead of 51 s. On the user's laptop it is blanks / rate: 20 s to 5.1 min for the repo's recordings (1,174 to 18,471 blanks), 60 min at the cap. (scaled)
- **Call-counting pass: 2.25 ms a blank** (6.9 s / 3,061), 13.5% of the recording's real length at 60 a second: 2.6 s for 1,174 blanks, 41.6 s for 18,471, 487 s for the one-hour cap. (scaled) Neither build has the counter, so no `calls.txt` was written and the counter's own cost is not in the figure.
- **First stamped log line 0.33 s after start, at blank 17:** disc open and boot are inside the first 0.4 s.
- **Game Monitor side:** exe SHA-256 0.099 s for 42 MB (`gm_recs.py:44-50`, cached); `parse_summary` 0.0002 s on a 38 KB log; recordings 0.5 to 65 KB each.
- **Both runs ended with exit 1** "no frame rows": these builds write no `--play-frames` rows, no samples, no `calls.txt`. The run folders held only `run.log` 38 KB, `run.out.txt` 38 KB, `calls.log` 32 KB, `calls.out.txt` 32 KB, `segment.json` 1 KB. See fault 1.
- **Not producible on laptop2:** the report stage's time and the kept files' sizes (`run.frames.csv`, `run.ticks.csv`, `run.samples.bin`, `calls.txt`). Bounds from the code: samples at most 128 MB a run (`port/base/perf.c:25`), frame ring 262,144 rows (`port/base/perf_trace.c:20`). (read, not run)
- **The main laptop holds no kept run of the button's command:** 0 `segment.json` files under `Integrations\*\*\.work` (file listing only).

## C. Release

Both buttons run only `publish-release.ps1` (`gm_release.py:75-84`; route `gm_routes.py:112-128`), limit 1,800 s, with `-Files <zip>,<SHA256SUMS> [-Prerelease] [-DryRun]`. **No button runs `package_release.py` or `check-port.ps1`**; the checklist's map listed them as stages 2 and 3, but an agent job does them outside the button (`gm_release.py:6`, `:21-22`, `:95`; fault 6).

| Part | Where | Time | How |
|---|---|---|---|
| Zip, Power Stone 2 (7 files, 46.3 MB: exe 42.8, DLL 2.0, PNG 1.4) | `package_release.py:72-74` | 1.10 s, zip 11.2 MB | measured |
| Zip, PenPen (2 files, 14.47 MB) | same | 0.35 s warm, 0.76 s first call, zip 3.70 MB | measured |
| Whole-zip read + SHA-256 + record | `package_release.py:88-93` | 0.011 s at 3.7 MB | measured |
| SHA-256 of the zip, one pass (Python) | `:88` | 0.027 s at 11.2 MB, 0.108 s at 46.3 MB (430 MB/s) | measured |
| PowerShell start | button's `pwsh` | 0.20 to 0.28 s | measured |
| `Get-FileHash`, one pass, 3.7 MB | `publish-release.ps1:73`, `sign-release.ps1:132` | 0.019 s | measured |
| List releases (`gh api`) | `publish-release.ps1:60` | network | (read, not run) |
| Sign: key read, tag lookup, hash again, ECDSA sign and verify | `sign-release.ps1:115-157` | network + ms | (read, not run) |
| Create the draft with assets | `publish-release.ps1:93` | upload | (read, not run) |
| Find the draft | `:96-100` | 0 s if listed at once; 3 s per further try, 30 s at most | (read, not run) |
| Compare digests, make public, fetch again | `:103-119` | 2 `gh api` calls | (read, not run) |

- **Local work is about 1.5 s a release** at Power Stone 2's size (zip 1.10 s, three hash passes 0.08 s, PowerShell start 0.2 to 0.3 s). The rest is 6 `gh` calls a release and 2 a dry run; none was measured.
- **Three hash passes over the zip** (`package_release.py:88`, `publish-release.ps1:73`, `sign-release.ps1:132`), 0.027 s each at 11.2 MB.

Compression, measured (Power Stone 2 files, laptop2):

| Setting | Zip time | Zip size | SHA-256 pass |
|---|---|---|---|
| Stored | 0.08 s | 46.3 MB | 0.108 s |
| Deflate 1 | 0.49 s | 13.2 MB | 0.031 s |
| Deflate 6 (in use) | 1.10 s | 11.2 MB | 0.027 s |
| Deflate 9 | 2.56 s | 11.0 MB | 0.026 s |

PenPen: stored 0.024 s / 14.47 MB, level 1 0.157 s / 4.28 MB, level 6 0.351 s / 3.70 MB, level 9 0.754 s / 3.65 MB. No texture pack above 1.4 MB was found (main laptop: two packs of 1 MB), so stored against deflated PNG is not measured at pack size.

## D. The seven faults

1. **A valid check ends as a failed tool run on a build without frame rows.** `perf_late.py:375-376` exits 1 with "no frame rows" after the timed run and the call pass have both finished and the log holds a verdict. Measured twice (80.9 s and 93.9 s spent). The Game Monitor then holds exit 1 beside a verdict it reads as real (`gm_timing.py:99-106`). The same builds print the older verdict line, which `gm_timing.py:169-170` never counts: the run was known to be useless before it started.
2. **The check records no machine load.** `perf_late.py` never uses `perf_machine`; only `perf.py`'s bench and report do (`perf.py:40`, `:177-180`). `docs/PERF_TOOLKIT.md:170-173` and three checklist rows (Scheduling, Resource utilisation, CPU and GPU utilisation) say each run records the other processes' share. A verdict taken on a busy laptop is not marked.
3. **One hour allowed, five minutes of samples kept.** `gm_timing.py:26` allows 3,600 s; the sample buffer holds five minutes at 2,000 samples a second (`perf.c:25`, `perf_late.py:335`), then drops samples with only a log line (`perf.c:342`). The frame ring holds 262,144 rows (`perf_trace.c:20`, `:120`). The longest repo recording is 5.1 minutes, at the edge. (read, not run)
4. **The dry run reaches GitHub twice.** `publish-release.ps1:18` and `release-signing.md:22` say `-DryRun` does not touch GitHub, but `gh api` is called at `publish-release.ps1:60` and `sign-release.ps1:117` before the dry-run return at `:86-91`. "Check the release first" needs the network and a signed-in `gh`, and stops offline at `:61`. (read, not run)
5. **A passed SHA256SUMS is never compared with the zip.** `publish-release.ps1:66` only checks the name; `sign-release.ps1:129-136` hashes each file by itself, so a stale sums file would be signed and published. Nothing ties the zip to the build that passed step 7: the record has no exe hash (`package_release.py:90`, `gm_release.py:47-61`), though `gm_recs.py:44-53` computes one. (read, not run)
6. **Route gap: the Release buttons stay off until someone packages by hand.** No button writes `.work/release/record.json` (`gm_release.py:95`: "nothing writes it yet").
7. **`package_release.py:10` prints a SyntaxWarning on every import** under Python 3.12 (`fonts\ beside` in a non-raw docstring). It becomes an error in a later Python.

## E. Options, ranked by seconds saved

Assumed counts: 10 checks a game and 20 releases a game (the signing doc lists games at preview.21 and v0.5.22).

| # | Option | Saved per occurrence | Per game | Risk | User's decision? |
|---|---|---|---|---|---|
| 1 | Time only the heaviest section (a template) instead of the recording from blank 0 | recording minus section: up to 5.1 min on repo recordings (inferred) | up to 51 min | changes what the verdict covers | yes: how it is judged |
| 2 | Warn before the run when the build's last log has the older verdict line or predates frame rows | a whole check: 80.9 to 93.9 s measured | 1.3 to 3.1 min | low: a warning, never a block | no |
| 3 | Run the call-counting pass on laptop2, or reuse `calls.txt` for the same exe and recording | 6.9 s per 3,061 blanks; 41.6 s at 18,471 (scaled) | 69 s to 6.9 min of main-laptop time | low (exact counts on a fixed clock) | yes: moves work between machines |
| 4 | Record machine load with the run (fault 2) | 0 s; avoids one repeat when a busy run is doubted | at most 1 check | low | no |
| 5 | Reuse a kept verdict for the same exe and recording | a whole check per repeat press | unknown: repeats not counted | hides run-to-run noise | yes: how it is judged |
| 6 | Sampler off in the verdict run, kept for a ranking run | not a saving; settles whether the verdict is distorted | 2 runs once | changes the timed run | yes |
| 7 | Deflate level 1 for the release zip | 0.61 s packaging, zip 2.0 MB larger | 12 s | changes the published package | yes |
| 8 | One `gh` lookup fewer (publish `:60` and sign `:117` ask the same) | one round trip (not measured) | 20 to 40 round trips | touches the signing script | yes |
| 9 | Find the draft from the create command's own output | 0 to 30 s | 0 to 10 min | not checked what `gh` prints | yes: publish script |
| 10 | One hash pass instead of two in the button | 0.027 s at 11.2 MB | 0.5 s | touches signing | yes |
| 11 | Compute the release checks once per page (`gm_release.py:129-130` runs `_checks` twice) | milliseconds (parse 0.2 ms per 38 KB log) | under 1 s | none | no |
| 12 | Raw docstring (fault 7) | 0 s; removes a warning | - | none | no |

No-decision items a fixer is building (not landed when this was written): F1 raw docstring (`package_release.py:1`); F2 record machine load and exe/recording size and time in `segment.json` (`perf_late.py:350-362`, reusing `perf_machine`; a note, never a block); F3 warn before a check that cannot count (`gm_timing.py:39-49`, `extra` `:188-191`); F4 release checks computed once (`gm_release.py:87-96`, `:127-139`). Left out as small against proof cost: skipping the call pass on builds without the counter (6.9 s; F3 warns first), reusing `calls.txt` across runs, a note when samples were dropped (fault 3: no build on laptop2 writes samples), and everything inside `publish-release.ps1` and `sign-release.ps1` (the user's decision).

## F. What needs the main laptop

- **One real check on a current-kit build** (writes frame rows, samples and `calls.txt`): gives the true split, the report stage's time, the kept files' sizes, whether samples were dropped (fault 3; the kit logs it at `perf.c:342`) and a counted call pass.
- **A with/without-sampler pair** (`MAIN_LAPTOP_OK=final-timing`, two runs): settles whether the sampler distorts the verdict (option 6).
- **A disk-type read** for both steps (the SSD / NVMe rows).
- **Machine load and thread affinity** on the real run (the Scheduling, Resource utilisation and Thread affinity rows).
- **A release dry run that signs with the user's key:** times the network parts, shows what the create command prints, and the real upload cost. Only the user's key may do this.

## G. Row audit, summary

Under the strict rule (a tick needs a measurement showing no gain left, or a concrete reason written in the row; "(inferred)" never ticks) every row of both sections was audited; the per-row result is in [PERFORMANCE_CHECKLIST_STEPS_FPS_RELEASE.md](PERFORMANCE_CHECKLIST_STEPS_FPS_RELEASE.md).

- **60 fps check: 23 ticked before, 14 after (31 open).** Nine went back to open because the reason was false, too vague, or covered only the timed run (89.9% of the check): Multicore, Multithreading, SIMD / vectorisation, Pipelining, CPU cache locality, Memory bandwidth, Data structures, Reduced precision, Task partitioning. Two ticks stand by measurement (Synchronisation overhead, Amdahl and Gustafson); 12 stand by a written reason.
- **Release: 29 ticked before, 29 after (16 open).** All 29 had a sound reason; five had it written in this pass (GPU, Memory alignment, NUMA, Reduced precision, Hardware acceleration). Memory allocation was proposed as measured up to 46 MB, but 0.002 s is still left and larger zips are not measured, so it stays open with the number.

## H. Not measured

- The report stage's time and the sizes of frame, tick, sample and call files (no build that writes them within reach on laptop2).
- The call-counting pass with a counting build: 2.25 ms a blank comes from builds without the counter.
- Run-to-run noise (one run per build).
- Anything on the main laptop: the true split, the sampler's cost, disk type, affinity, machine load.
- Every network part of Release, what the create command prints, upload speed, and `check-port.ps1` (read by line count only).
- Whether Phangrade reads SHA256SUMS at install (fault 5's effect on a player).
- Faults 3, 4 and 5 come from reading; none was triggered.
- How the Game Monitor page shows a run with exit 1 beside a readable verdict (fault 1): the web side was not read.
- Seen on the way, outside this review: PenPen's `Start Game.bat` on laptop2 looks for the disc beside itself while the discs sit two folders down, and its `port\build\onboard\port.exe` stops with `FAULT c0000005 at e894dee9` 0.8 s after start. Power Stone 2 faults with the Japan `.gdi` and boots with the Europe `.cue`.

## Landed 2026-11-29

Fixers' results on laptop2; the coordinator has not re-run them. Under the strict rule a fixed fault is not a tick.

- Fault 7: raw docstring, so `package_release.py` imports without a SyntaxWarning (a7ec0509).
- Fault 2: machine load is recorded in `segment.json`, with a warning above 35% other-program share (e59394c5). The snapshot costs 8 to 13 ms on laptop2 and about 5 s on the main laptop, outside the timed span.
- Fault 1: a build that writes no frame rows ends "NO VERDICT ... neither a pass nor a fail" with exit 3 instead of exit 1 (51a90747).
- Release checks are computed once per page (2c7fbdc6); the JSON is identical for Power Stone 2 and PenPen.
- Fault 3: a warning sits beside recordings whose timed span exceeds 300 s, saying samples beyond 5 minutes are not kept (37428359). Tried on made-up entries only; the page itself was not run.
- Not built: a stale-build warning before a check.
- Untouched: faults in the publish and signing scripts are the user's decision.
