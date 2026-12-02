# nativiser report on Dragon Force (Saturn), 2026-11-25

Numbers only. The game's code and the full report stay in the game's folder
(`Integrations\SegaSaturn\Dragon Force\.work\nativiser-report\report_r` and `report_s`).

The question was whether the report finds waste that we already suspected, checked against counts taken separately.
The frame rate was not the test.

## Ground truth (counted, not sampled)

Method:
- A measurement-only build counted each loop iteration (a counter after every `do {` and every backward goto) and
  each `tx_call` site. It also counted the interpreter's backward branches.
- The replay ran from boot at a fixed clock (`boot-to-battle.ptrec`).
- Each scene ran for 1,320 blanks: the map from blank 4360, the battle from blank 9360.

Static counts:
- The live generation has 125 chunks, with 7,928 loops; 960 of them are poll-shaped.
- `tx_call` sites: 0 in the main program, and 3,710 in 41 overlay functions.
- `sat_steps_advance` is defined in sat_interp.c but called nowhere, and the generated code never uses it.

Counted in the scenes:

| Scene | Item | Count per tick | Verdict |
|---|---|---|---|
| map | FIELD0 `0605d3e2` spin | 56,767 iterations, 100% with no guest write (about 227k steps) | wait |
| map | FIELD0 `0601ad18` poll of one byte | 32,156 iterations (about 129k steps) | wait |
| map | FIELD0 `06050a14` shift loop | 4,392 iterations | maths, not a wait |
| map | `tx_call` | main program 0; overlay 260, all in `0601b2cc` | call dispatch |
| battle | `06085b36` spin | 65,082 iterations, 100% with no guest write (about 260k steps) | wait |
| battle | `0601132e` poll of a 16-bit counter | 35,753 iterations (about 143k steps) | wait |
| battle | `tx_call` | 0 | none |
| both | interpreter in the play path | 0.01 to 0.04 ms | none worth fixing |

The main program's poll loops run only at boot: their counts are the same with and without the scene.

## The report (fixed-clock replay segments, MAGNUS, load about 2%)

Per-tick times (MAGNUS ranks only; the verdict against 16.67 ms comes from the user's laptop):

| Scene | Work mean / p99 (ms) | Game mean / p99 (ms) | Wait-poll mean / p99 (ms) |
|---|---|---|---|
| map | 4.45 / 5.83 | 1.44 / 2.19 | 0.23 / 0.91 |
| battle | 6.51 / 8.79 | 1.37 / 2.09 | 0.35 / 1.30 |

Totals per tick, in ms:

| Scene | Automation | Work orders | Not CPU game code | Polling |
|---|---|---|---|---|
| map | 0.64 | 0 | 3.25 (VDP2 1.68, system 0.97, VDP1 0.40) | 0.53 |
| battle | 0.43 | 0 | 5.39 (VDP2 2.46, system 1.60, VDP1 1.09) | 0.76 |

## Scoring

| Known item | Exists | Report found it | Class and fix |
|---|---|---|---|
| map spin `0605d3e2` | yes | yes, the top row (0.40 ms) | wait_poll; M3 detector |
| battle spin `06085b36` | yes | yes, the top row (0.55 ms) | wait_poll; M3 detector |
| map poll `0601ad18` | yes | yes, after the rule fix (0.14 ms) | wait_poll |
| battle poll `0601132e` | yes | yes, after the rule fix (0.22 ms) | wait_poll |
| `tx_call` in the main program | no (0 sites) | not reported, which is correct | none |
| overlay `tx_call` in `0601b2cc` | yes (260 per tick) | yes (0.03 ms of call dispatch) | call_dispatch; T1 direct calls |
| `sat_steps_advance` in use | no (never called) | named in the fix text for polls | kit: poll fix needs it |
| interpreter fallback in the play path | no (0.01 ms) | it is not reported in the play path | state-load `resume`, its own class |

The two polls were first classed as genuine game logic. That was a fault in the rules: a poll inside a large
function was not recognised. The fix: a function is classed as a wait when all of its loops are polls, or when it
is small and has a poll. Its poll reads are counted as part of the wait. Both polls are now found.

## Findings we did not suspect (each checked by hand)

- **`06054e1c`, the SH-2 on-chip divider helper.** It is called about 694 times per blank from `0605b50e`. It now
  has its own class, math_helper (0.08 ms; 0.84 ms in state-load runs). The fix is designed but not built: inline
  the divide, giving the same results the divide unit gives.
- **`0605b50e` and `06018864`.** Their cost is mainly call dispatch (0.11 and 0.07 ms).
- **`06088074` (battle).** Its cost is hardware access and memory helpers (0.29 ms).
- **`06050a14`.** This is a normalise (count-leading-zeros) loop. It is real maths, at 0.03 ms. No transform
  recognises it yet.

## Tests

Kit tests on MAGNUS: 108 passed and 4 failed. The four failures also fail on master:
- `CMakeNative.test_refusals`: cmake is not on the PATH.
- `test_tool_index`: TOOLS.md still says 144.
- `KitIsGameFree`: 9 hits.
- `test_sizes`.

`tests/test_nativiser_report.py` fails to collect on the base commit 19ef3c7bf, which shows it fails before the
change.
