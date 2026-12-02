# Performance checklist: Landed 2026-11-29 (63471759), moved from the sweep

Moved out of [PERFORMANCE_CHECKLIST_SWEEP.md](PERFORMANCE_CHECKLIST_SWEEP.md) on 2026-11-30 to keep that file under 400 lines. Text unchanged.


Fixer's proofs on laptop2; the coordinator has not re-run them. No new ticks. Buffering, Compression and I/O throughput and latency (Nativiser) were reopened: each leaves a stated bound above zero (about 0.23 s, up to about 0.3 s and up to about 0.3 s a round), which is not "no gain left". Lock contention, Prefetching and Memory-mapped files stay ticked.

- **Judge set-up check** (`port/tools/nativiser_setup.py`): a missing boot file ends the run with exit 3 in 1.1 s, before any compile. A run with any function unjudged, ERROR or NOHARNESS ends with exit 3 and one line of causes. PASS, FAIL and time-out exits are unchanged.
- **Report scan** (`port/tools/nativiser_scan.py`, no cache): 10.84/10.37 s to 5.24/5.12 s under the profiler's conditions. REPORT.md and report.json byte-identical; old and new scan equal on 6,896 C files. 3.8 s of scan left.
- **Judge hashes only the hot set's files** (on by default; `DP_NATIVISER_HASH_ALL=1` turns it off): unchanged rerun 2.89/2.43 s to 0.91/0.87 s. judge.json and state.json byte-identical.

