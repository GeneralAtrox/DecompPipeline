"""The bounded judge run of `nativiser judge`, and the rows it leaves (split from nativiser_judge.py, at its 400 lines).

Two limits end a function without a row: the run's (`--timeout`: the judge's process tree is stopped, the rows it saved
as they finished are kept) and the function's own (`--fn-timeout`: dp_judge stops that function's runner tree and
saves its row as TIMEOUT). Either way the function is named in TIMEOUTS, gets no recorded verdict, and the command
exits non-zero at the end; finished rows are kept.

Nearest existing: nativiser_judge.py - the same code, moved out because that file is at the 400-line limit.
"""
import json
import shutil
import subprocess
import sys
import time

RAW_S = {}  # addr: seconds the raw C judge took it this run (judge_s; shown in judge.json, in no key)
SLOW_S = 10  # a function slower than this is named in the pass's slowest line
TIMEOUTS = {}  # addr: the judge run that ran out of time before it finished that function (judge exits non-zero)


def run(cmd, out, timeout, tag, addrs=()):
    """Runs one judge into the fresh folder out (its log out.log), bounded: on the limit its process tree is stopped
    by the PID started here, and the rows it saved as they finished are kept; each function of addrs with no row is
    named in TIMEOUTS (none is counted as judged). Returns (rows of its results file, the file's name, rc)."""
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    t0 = time.time()
    with open(out / "out.log", "w", encoding="utf-8", errors="replace") as f:
        p = subprocess.Popen(cmd(out), stdout=f, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
        try:
            rc = p.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            if sys.platform == "win32":
                subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True, timeout=120)
            else:
                p.kill()
            p.wait(120)
            rc = "timeout"
    res = sorted(out.glob("results_*.json"), key=lambda q: q.stat().st_mtime_ns)
    rows = [no_vectors(r) for r in (json.loads(res[-1].read_text(encoding="utf-8")) if res else [])]
    slow = sorted(((r.get("judge_s") or 0, r["addr"]) for r in rows), reverse=True)[:5]  # judge_s: dp_judge's clock per function
    slow = [f"{a} {s:.1f} s" for s, a in slow if s > SLOW_S]
    for r in [r for r in rows if r.get("verdict") == "TIMEOUT"]:  # dp_judge --fn-timeout: that function alone ran out
        TIMEOUTS[r["addr"]] = f"TIMEOUT: the {tag} judge stopped it at its {r.get('fn_timeout_s'):g} s limit (--fn-timeout)"
        rows.remove(r)  # no row: never recorded, so the next run judges it again (as after a run-level time-out)
        print(f"  judge {tag}: {r['addr']} TIMEOUT at {r.get('fn_timeout_s'):g} s (function limit)")
    print(f"  judge {tag}: rc {rc}, {len(rows)} rows, {time.time() - t0:.0f} s" + ("" if rows else f" (log {out / 'out.log'})"))
    if slow:
        print(f"  judge {tag}: slowest {', '.join(slow)}")
    if rc == "timeout":
        have = {r["addr"] for r in rows}
        miss = [x for x in addrs if x not in have]
        TIMEOUTS.update({x: f"TIMEOUT: the {tag} judge ran out of time ({timeout} s) before it finished" for x in miss})
        print(f"  judge {tag}: TIMEOUT after {timeout} s; {len(miss)} without a row: {' '.join(miss)}")
    return rows, res[-1].name if res else "", rc


NO_VECTORS = ("the judge workspace's harness has no vectors for it (the oracle made none there): not judged; judge it "
              "on a workspace whose harness has them (--ws)")


def no_vectors(r):
    """A row the judge failed only for running no vectors (stage compare, 0 of 0, no runner error: check._finish's
    min_valid_vectors) is NOVECTORS, cannot judge, not a FAIL: nothing was compared (two Power Stone 2
    functions, whose ws/recheck-ps2 harness holds only J and U lines, failed as "compare" with no difference)."""
    if (r.get("verdict") == "FAIL" and r.get("stage") == "compare" and not r.get("total") and not r.get("failing")
            and not r.get("run_error")):
        r = dict(r, verdict="NOVECTORS", why=NO_VECTORS)
    return r
