"""Cooperative stop for a server AWS is taking back: a worker asks this between two functions and, when the take-back watcher has
asked, starts no further function, finishes the ones in flight, keeps its verdicts and ends with exit code 75.

The watcher (tools/AutoOnboard/spot_watch.ps1, installed by machine_setup.py --spot-watch on) writes <kit folder>/.work/spot-watch/stop-request
when AWS publishes its two-minute notice. That folder sits beside the kit checkout (not inside it: a kit sync replaces the checkout), so it is
found by walking up from this file to the first parent that has .work/spot-watch (DP_SPOT_DIR overrides it, for a proof). A request counts only
if it was written after this process started: a stale one from an earlier event, or from before a reboot, never stops a new run.
What is lost on a stop: the functions in flight in the judge's workers when the request came (they finish, the rest are not started); a hard
kill (the watcher's last resort after 90 s) additionally loses what translate_backlog keeps in memory (config "ledger_save_s", up to 5 s of rows).
Pressing the step again starts at the first function not done: the ledger and the verdicts already written are what it skips by.

Nearest existing: core/wave_ctl.py (the STOP file `wave.py stop` writes, read by tools/wave.py and wave_game.py, which kill their child tree);
translate_backlog.py, which Game Monitor's Raw C press runs, has no stop of its own, and core/ cannot change (the judge's stamp).
"""
import json
import os
import pathlib
import sys
import time

START = time.time()
EXIT_CODE = 75  # a stop AWS asked for: not a failure of the work (EX_TEMPFAIL)
SKIPPED = 0  # functions this process did not start because of a request


def spot_dir():
    """<kit folder>/.work/spot-watch (the watcher's folder), or None where no watcher was ever installed."""
    if os.environ.get("DP_SPOT_DIR"):
        return pathlib.Path(os.environ["DP_SPOT_DIR"])
    for p in pathlib.Path(__file__).resolve().parents:
        if (p / ".work" / "spot-watch").is_dir():
            return p / ".work" / "spot-watch"
    return None


def requested():
    """True when a stop-request newer than this process exists."""
    d = spot_dir()
    try:
        return d is not None and (d / "stop-request").stat().st_mtime >= START
    except OSError:
        return False


def skip():
    """Ask before starting a function: True means do not start it (and it is counted)."""
    global SKIPPED
    if requested():
        SKIPPED += 1
        return True
    return False


def finish(who, judged, asked=None):
    """The worker's end: when functions were not started (or fewer were judged than asked), write its report for the watcher and exit 75."""
    if not (SKIPPED or (asked is not None and judged < asked)):
        return
    d = spot_dir()
    if d is not None:
        (d / "ack").mkdir(parents=True, exist_ok=True)
        tmp = d / "ack" / ("%d.tmp" % os.getpid())
        tmp.write_text(json.dumps({"who": who, "pid": os.getpid(), "at": time.time(), "judged": judged, "not_started": SKIPPED}), encoding="utf-8")
        os.replace(tmp, d / "ack" / ("%d.json" % os.getpid()))
    print("%s: stopped for a take-back by AWS: %d judged, %d not started; verdicts kept, press again to carry on" % (who, judged, SKIPPED), flush=True)
    sys.exit(EXIT_CODE)
