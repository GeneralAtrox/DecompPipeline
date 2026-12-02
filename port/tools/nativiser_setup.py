"""`nativiser judge`'s set-up checks: a run that could not judge a function for a set-up reason ends non-zero.

Before: a judge workspace without its boot file (project.json "binary", e.g. `<game>\\artifacts\\disc\\1ST_READ.BIN`)
made dp_judge stop in mirror() with FileNotFoundError, every function came back "cannot judge", and the command still
exited 0. Now the boot file is looked for once at the start, before any copy is made or compiled, and a missing one
stops the run (exit SETUP_RC, one line naming it and the count). After the run, any function whose "cannot judge" is a
set-up fault (no row from the judge, an ERROR row, no harness in the judge workspace, not judged) ends the run with
SETUP_RC and one line of causes and counts. A real verdict (PASS, FAIL, NOVECTORS, NOTRANSLATE and the translator's
own) and a time-out (its own non-zero exit, unchanged) are not set-up faults.

Also the raw-verdict lookup: tx_port.judged hashes only the hot functions' files (the rows the judge reads), not all
of the game's translated C; DP_NATIVISER_HASH_ALL=1 hashes every file as before.

Nearest existing: nativiser_judge.py - this is its pre-flight and exit check, kept apart because that file is at the
400-line limit; dp_judge.py checks nothing before mirror() and is the console's judge, not the nativiser's.
"""
import collections
import json
import os
import pathlib
import sys

SETUP_RC = 3
SETUP_VERDICTS = (None, "ERROR", "NOHARNESS")


def nv_funcs(spec):
    if not spec:
        raise SystemExit("nativiser judge: give --report DIR (its hot set) or --funcs a,b|@FILE")
    f = spec[1:] if spec.startswith("@") else None
    return [x.strip() for x in (pathlib.Path(f).read_text(encoding="utf-8").split() if f else spec.split(",")) if x.strip()]


def hash_only(addrs):
    """The addrs tx_port.judged needs to hash for this run (None: all of them, DP_NATIVISER_HASH_ALL=1)."""
    return None if os.environ.get("DP_NATIVISER_HASH_ALL") == "1" else set(addrs)


def stop(line):
    print(f"nativiser judge: SETUP: {line}", file=sys.stderr, flush=True)
    sys.exit(SETUP_RC)


def preflight(ws, n):
    """Stops the run before anything is judged when the judge workspace's boot file is missing."""
    pj = pathlib.Path(ws) / "project.json"
    if not pj.is_file():
        return
    b = json.loads(pj.read_text(encoding="utf-8")).get("binary")
    if b and not (pathlib.Path(ws) / b).is_file():
        stop(f"the boot file {pathlib.Path(ws) / b} (project.json \"binary\") is missing in the judge workspace: "
             f"none of the {n} hot functions can be judged; put it there and run again")


def underlying(f):
    return (f["native"]["verdict"] if f.get("native") else f["raw"]["verdict"])


def check(res, timeouts):
    """Ends the run with SETUP_RC when a function could not be judged for a set-up reason (time-outs excluded)."""
    why = collections.Counter()
    for f in res["functions"]:
        v = underlying(f)
        if not f.get("native") and f["raw"]["from"] in ("translator_c", "verdicts"):
            continue  # a kept verdict, not this run's set-up
        if f["status"] == "CANNOT" and f["addr"] not in timeouts and (v.upper() if v else v) in SETUP_VERDICTS:
            w = (f["why"] or "").split(": ", 1)[-1].strip() or "the judge returned no row (its out.log under --out says why)"
            why[f"{v or 'not judged'}: {w[:90]}"] += 1
    if why:
        n = sum(why.values())
        stop(f"{n} of {len(res['functions'])} functions could not be judged for a set-up reason: "
             + "; ".join(f"{k} ({c})" for k, c in why.most_common()))
