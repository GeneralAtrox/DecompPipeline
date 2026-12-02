# Proof: the nativiser's wait_loops transform on Dragon Force (MAGNUS, 2026-11-25)

Branch `wait-loops`. Code: `port/tools/nativiser_wait.py` (detection, generation, report section),
`port/saturn/sat_wait.c` (the kit's pass skip), `port/tools/gen_saturn.py` (switch). Design: `docs/NATIVISER.md`, "Wait loops".
Scripts: `docs/proofs/2026-11-25-wait-loops/` (job1 gen and build, job2/job4 replays, job3/job3b segments, report and
scans, job5 the time trace that found the fault, proof.py the replay comparer). All runs on MAGNUS in
`C:\dpx\DragonForce\wait-loops` (deleted afterwards). MAGNUS figures rank only; nothing here is a verdict against 60 fps.

## Generation

- Live gen (`onboard_gen_np`) against the branch's gen with the switch off: 131 of 131 files byte-identical.
- Switch on (`game.json` `"native": ["wait_loops"]`): 610 candidate loops, 105 taken, 505 refused; 48 files differ,
  all by the 105 `sat_wait_pass` calls, plus `scene_map.c`'s `scene_root` string (the folder the test game.json sat in;
  only the scene dump's JSON reads it).

## Replays (boot-to-battle, fixed clock, 9,307 frames, work RAM every 500 blanks)

Live exe `dee4087eb38a5852` is the reference; frames, RAM dumps and the sound are hashed.

| build | frames differing | RAM dumps differing | sound |
|---|---|---|---|
| switch off (gen off, kit `ae99e564`) | 0 of 9,307 | 0 of 16 | same `464169344856af85` |
| switch on, first kit (`ae99e564`) | 1,444 | 13 | differs: out of step at vb 7350 |
| switch on, fixed kit (`2605202d`) | 0 of 9,307 | 0 of 16 | same |
| switch on build run with `--wait-loops off` | 0 of 9,307 | 0 of 16 | same |

The fault in the first kit, found with `--time-trace on` (job5): from vb 1187 the switch-on run had 217,324 more
steps with the same spin count. Overlay loop `002b4ab8#8` (write 1 to 002e2434, wait for 0) reached a spin at the
`tc_steps` after its read; the blank's handler cleared the flag; that pass still went round on the old value, and the skip
then assumed the next read would see it too. Loops without step counts (image rows) were exact, since their only event
is the busy poll inside the read, before the value is fetched. The fix: skip only after a clean pass, one that added exactly
its own steps and reads, with no quantum or 65,536-read boundary crossed since the loop's last call.

Switch-on replay, 22 loops ran: for example `060e8a1a#1` 16,612 passes went round, 538,471,874 skipped;
`0605d3e2#1` 10,191 and 187,029,292; `06085b36#1` 404 and 7,740,665.

## Report before and after (fixed-clock segments, 2,401 ticks each, ms per tick)

| scene | figure | before | after |
|---|---|---|---|
| map | work mean / p99 | 4.38 / 5.74 | 4.14 / 5.53 |
| map | wait_poll mean / p99 | 0.23 / 0.91 | 0.00 / 0.00 |
| map | polling class | 0.48 | 0.06 |
| battle | work mean / p99 | 6.19 / 8.55 | 6.23 / 10.97 |
| battle | wait_poll mean / p99 | 0.31 / 1.07 | 0.00 / 0.00 |
| battle | polling class | 0.71 | 0.10 |

Spins per tick at the detected loops (after: real passes per tick, skipped passes per tick): map `0605d3e2` was 56,767
before (2026-11-24 count), now 1 and 22,428; `0601ad18` 1 and 12,646. Battle `06085b36` was 65,082, now 1 and 14,247;
`0601132e` 1 and 7,789. Battle work p99 rose (8.55 to 10.97) in one run each; its game part did not move much (1.80 to
2.17). Re-measured in four paired runs (off p99 7.86-8.65, on 7.56-8.03): the rise is noise.

No refused candidate sits in a function costing 0.25 ms per tick or more in these scenes, so the report raised no
wait-loop work orders.

## Detection on other code

- Dragon Force, every translated C directory: 610 candidates, 105 taken. Refused: 459 bodies not one straight pass,
  35 addresses computed in the loop, 11 carried registers.
- Saturn Bomberman (`C:\dpx\SaturnBomberman\auto`, 3 translated directories): 341 candidates, 11 taken, 330 refused
  (272 not straight, 13 using an argument register, the rest carried registers). Not built or run.

## Not proven

- Real-clock play: events come sooner in host time. That is pacing only; it was not measured.
- `dp_judge` does not judge this: the oracle has no time model.
- The off build was proven with kit `ae99e564`; the later kit changes touch only `sat_wait.c`, which a switch-off build
  never calls. The switch-on build with `--wait-loops off` was also 0 differences.
