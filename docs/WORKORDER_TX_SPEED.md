# Work order: translate speed, what tx-speed left

Branch `tx-speed` (2026-11-25) fixed the sizing faults, set the sizing constants from a measured run on laptop2
(the "Measured" section of `tools/machine_size.py`) and replaced the chunk barrier with streaming
(`tools/wave_game.py`, `Feed`; `--no-overlap` keeps the old path). Two items from its brief were not done.

## 1. Trace the runner launches per function

Measure first: for one judged function, how many processes start and how long each takes. Known so far:

- `core/check.py` `run_check` -> `run_runner` (line ~329): one runner launch per vector set, bounded by
  `check_timeout_s`. Builds go through `paths.run_bounded` (lines ~152, ~184, ~272-288); `keep_runner` reuses a
  runner by key, so a rebuild should be rare. Count how often the key misses.
- `core/junk_ram.py` `judge` (Dreamcast, config `junk_ram`): a second pass with its own runner launch (lines ~248,
  ~317), and `xemu_runner` builds once per key (line ~181).

Done looks like: a per-function table (launches, build ms, run ms) on a fixed set, then a change only where a
launch is repeated for the same inputs. Game-agnostic only.

## 2. Fail fast on a mocked-loop state repeat

A function whose mocked loop never ends runs to `check_timeout_s` (and the slow class to `--fn-seconds-late`).
If the runner sees the same full mocked state twice it can stop and report the loop at once. Measure first how many
seconds of a wave go to such timeouts (the bench set had 6 of 120 timing out at 60 s or 300 s); do it only if that
is a real share of the wall time.
