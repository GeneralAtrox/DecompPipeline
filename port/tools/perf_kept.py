"""The 60 fps check keeps its verdict: a repeat of the same build, recording, size, flags and timing code shows the kept verdict
(with its date) instead of playing the recording again; `--again` (or DP_PERF_KEPT_VERDICT=0, which also stops keeping) measures.

The key (stored in segment.json as kept_key, with kept_verdict and kept_at once the run's verdict is known): the SHA-256 of the exe
and of the recording (or state), the run's exact command with its run folder named only <OUT>, whether --calls was given, the machine's
name and the SHA-256 of the timing tools (port/tools/perf*.py). A key that cannot be computed (an unreadable file) measures.

Nearest existing: perf_machine.calls_key/reuse_calls - the same idea for the call-counting pass only (it reuses calls.txt, the timed run
still plays); core/verdict_memo.py - keyed on the raw judge's inputs, and not on an exe or a recording.
"""
import hashlib
import json
import pathlib
import platform
import shutil
import time

from perf_machine import sha256_file, switch

NO_KEY = None


def key(cmd, out, exe, replay, state, calls):
    """The kept-verdict key of a check, or None when the exe or the recording cannot be read."""
    h, tools = hashlib.sha256(), pathlib.Path(__file__).resolve().parent
    for p in sorted(tools.glob("perf*.py")):
        h.update(p.name.encode() + p.read_bytes())
    k = {"exe_sha256": sha256_file(exe), "replay_sha256": sha256_file(replay) if replay else None,
         "state_sha256": sha256_file(state) if state else None, "cmd": [c.replace(str(out), "<OUT>") for c in cmd],
         "calls": bool(calls), "machine": platform.node().upper(), "tools_sha256": h.hexdigest()}
    return k if k["exe_sha256"] and (k["replay_sha256"] or k["state_sha256"]) else None


def lookup(a, out, cmd):
    """(key, exit code): exit code 0 after printing the kept verdict when one matches (this press's run folder gets only a segment.json naming the kept one), else None
    and the check runs. Off (key None) with --again or DP_PERF_KEPT_VERDICT=0."""
    if a.again or not switch("DP_PERF_KEPT_VERDICT"):
        return NO_KEY, None
    k = key(cmd, out, pathlib.Path(a.a) / a.exe, a.replay, a.state, a.calls)
    if k is None:
        print("kept verdict: the build or recording cannot be read, measuring")
        return NO_KEY, None
    here = pathlib.Path(out)
    for d in sorted((x for x in here.parent.iterdir() if x.is_dir() and x != here), key=lambda x: -x.stat().st_mtime)[:40]:
        try:
            seg = json.loads((d / "segment.json").read_text())
        except (OSError, ValueError):
            continue
        if seg.get("exit") == 0 and seg.get("kept_key") == k and seg.get("kept_verdict"):
            print(f"{seg['name']}: {seg['kept_verdict']}\nKEPT VERDICT, not measured again: measured {seg['kept_at']} in {d} "
                  f"(same build, recording, size, flags and timing code; report {seg.get('kept_report')}). --again measures it again.")
            shutil.rmtree(here / "data", ignore_errors=True)  # a state's copy, made for the command and never used
            (here / "segment.json").write_text(json.dumps({"exit": 0, "name": seg["name"], "kept_from": str(d), "kept_at": seg["kept_at"],
                                                           "kept_verdict": seg["kept_verdict"]}, indent=1))  # the Game Monitor reads this (gm_timing.kept_stub)
            return k, 0
    print("kept verdict: none for this build, recording and flags, measuring")
    return k, None


def record(out, k, verdict, report):
    """Keep the verdict beside the key in segment.json (only a run that ended 0 with frame rows reaches here)."""
    f = pathlib.Path(out) / "segment.json"
    seg = json.loads(f.read_text())
    if k and seg.get("exit") == 0:
        seg.update(kept_key=k, kept_verdict=verdict, kept_at=time.strftime("%Y-%m-%d %H:%M"), kept_report=str(report))
        f.write_text(json.dumps(seg, indent=1))
