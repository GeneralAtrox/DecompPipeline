"""Game Monitor: is a press's job still going on laptop2 or MAGNUS after the press's own local side has ended? And how far has it got?

Nearest existing: gm_remote.py (read / refresh / stop of a job the app started through its own remote supervisor) - the Raw C press is not
that: it is autoonboard.py running here, holding one ssh call to the machine, so when this side is cut off (time limit, Stop, a crash of this
laptop) the job there carries on unseen and the machine looks free. This asks the machine itself: one bounded ssh call looks for a
autoonboard.py process of that game's project folder and counts the rows its translate pass has recorded so far.
The answer is kept in <run id>.probe beside the run record (the runner rewrites its own state file, so it cannot live there).
"""
import json
import os
import time

import gm_remote
import gm_runs

EVERY = 30  # seconds between two reads of one run, however often the page asks
FRESH = 3 * EVERY  # an "alive" answer older than this no longer holds a finished press open
RECENT = 3 * 3600  # an ended press is looked at for this long after it ended
TRIED = {}

SCRIPT = r'''
import json, os, subprocess, pathlib
P = json.loads(PARAMS)
norm = lambda s: str(s).replace("\\", "/").lower().rstrip("/")
ps = ("Get-CimInstance Win32_Process -Filter \"Name like 'python%'\" | Select-Object ProcessId, CommandLine | ConvertTo-Json -Compress")
r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True, text=True, timeout=60)
try:
    rows = json.loads(r.stdout or "[]")
except ValueError:
    rows = []
rows = [rows] if isinstance(rows, dict) else rows
mine = [x["ProcessId"] for x in rows if x.get("CommandLine") and "autoonboard.py" in x["CommandLine"] and norm(P["project"]) in norm(x["CommandLine"])]
if P.get("kill"):
    k = [subprocess.run(["taskkill", "/PID", str(p), "/T", "/F"], capture_output=True, text=True, timeout=60).returncode for p in mine]
    print("GM-REMOTE " + json.dumps({"found": mine, "killed": k}))
else:
    n = None
    for t in [P["tsv"]] + sorted(str(q) for q in pathlib.Path(P["project"]).glob("decomp-*/state/wave_game_translate.tsv")):
        try:  # the boot workspace's rows and every other program workspace's (decomp-NAME)
            with open(t, "rb") as f:
                n = (n or 0) + max(0, sum(1 for _ in f) - 1)
        except OSError:
            pass
    print("GM-REMOTE " + json.dumps({"alive": mine, "rows": n}))
'''


def probe_of(rec):
    """{host, project} when the run is a local autoonboard.py that works on a machine over ssh (from its command), else None."""
    a = rec.get("argv") or []
    if "--host" in a and "--remote-project" in a and any(str(x).endswith("autoonboard.py") for x in a):
        return {"host": a[a.index("--host") + 1], "project": a[a.index("--remote-project") + 1]}
    return None


def _file(rec):
    return gm_runs.DATA / (rec["id"] + ".probe")


def read_file(rec):
    return gm_runs._read(_file(rec)) or {}


def superseded(rec):
    """True when a later run of the same game exists. The probe finds any autoonboard.py of the game's folder there, so after a later
    press its processes are that press's, not this one's: an ended Onboard once read the Raw C job as its own and held the game "running"
    after Raw C was stopped, so the next press was refused ("a run of this game is already going")."""
    n = len(rec["gid"]) + 1
    for p in gm_runs.DATA.glob(rec["gid"] + "-*.json"):
        rid = p.name[:-len(".json")]
        if rid != rec["id"] and rid[n:].isdigit() and (gm_runs._read(p) or {}).get("started", 0) > rec.get("started", 0):
            return True
    return False


def holding(rec, state):
    """True when the run's local side has ended but its job still runs there (a fresh 'alive' answer), he did not stop it, and no later
    run of the game has started (whose processes the probe would find instead)."""
    if not probe_of(rec) or (gm_runs.DATA / (rec["id"] + ".stopped")).exists() or superseded(rec):
        return False
    p = read_file(rec)
    return bool(p.get("alive")) and time.time() - p.get("t", 0) < FRESH


def read(rec, kill=False):
    """One bounded ssh call; the answer is written beside the record. Raises ValueError with a plain reason when the machine does not answer."""
    pr = probe_of(rec)
    tsv = pr["project"].rstrip("\\/") + "/decomp/state/wave_game_translate.tsv"
    d = gm_remote.ssh(pr["host"], SCRIPT, {"project": pr["project"], "tsv": tsv, "kill": kill}, 75)
    if "_fail" in d:
        raise ValueError(d["_fail"])
    if not kill:
        gm_runs._write(_file(rec), {"t": time.time(), "alive": d.get("alive") or [], "rows": d.get("rows")})
    return d


def needs(rec):
    """True when this run should be looked at again now: it runs here, or it ended recently and its last answer was not 'gone'."""
    if not probe_of(rec) or os.environ.get("GM_READONLY"):
        return False
    s = gm_runs._read(gm_runs.DATA / (rec["id"] + ".state.json")) or {}
    if s.get("ended"):
        if superseded(rec):  # a later press's processes would answer for it (superseded): nothing to look at
            return False
        p = read_file(rec)
        return time.time() - s["ended"] < RECENT and (not p or p.get("t", 0) < s["ended"] or bool(p.get("alive")))
    return rec.get("started", 0) > time.time() - RECENT


def refresh(rec):
    """Throttled read for the page, the lock and the chain; a failed read is not repeated at every poll."""
    if needs(rec) and time.time() - TRIED.get(rec["id"], 0) >= EVERY:
        TRIED[rec["id"]] = time.time()
        try:
            read(rec)
        except ValueError:
            pass


def kill(rec):
    """Stop's second half: the job's own autoonboard.py tree on the machine, by PID (found by its project folder), nothing by name."""
    if probe_of(rec):
        d = read(rec, kill=True)
        if any(k != 0 for k in d.get("killed") or []):
            raise ValueError("%s would not end its job." % probe_of(rec)["host"])
        _file(rec).unlink(missing_ok=True)
