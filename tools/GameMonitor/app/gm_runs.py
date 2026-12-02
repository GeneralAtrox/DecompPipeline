"""Game Monitor: the run registry. Starts a run through gm_runner.py, records its PID, answers "running or ended" after a restart, stops by PID.

Nearest existing: tools/jobreg.py - it refuses repeated heavy jobs inside the tool; this registry only starts, watches and stops the
runs the user starts from the page (one at a time per game). The onboarding tool keeps calling jobreg itself.
A run: .data/runs/<id>.json (what was started, written once), <id>.state.json (the runner's heartbeat and end), <id>.stopped (you stopped it).
Below-normal priority, no window, a log under the game's .work, TEMP in the game's .work/tmp.
"""
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("GM_DATA") or HERE.parent / ".data") / "runs"
LOCK = threading.Lock()
STALE = 60  # seconds without a heartbeat before a run counts as lost


def _read(p):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _write(p, d):
    tmp = Path(str(p) + ".tmp")
    tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
    os.replace(tmp, p)


def status(rec):
    """running / finished / timeout / stopped / lost, from the files (so it holds after a helper restart)."""
    s = _read(DATA / (rec["id"] + ".state.json")) or {}
    if s.get("ended"):
        return dict(rec, state="timeout" if s.get("timeout") else "finished", rc=s.get("rc"), ended=s["ended"], child=s.get("child"))
    if (DATA / (rec["id"] + ".stopped")).exists():
        return dict(rec, state="stopped", rc=None, ended=float((DATA / (rec["id"] + ".stopped")).read_text()), child=s.get("child"))
    if s and s.get("checked", time.time()) - s.get("beat", 0) < STALE:  # a remote run: as of the last read ("checked"), see gm_remote.py
        return dict(rec, state="running", rc=None, ended=None, child=s.get("child"))
    if not s and (rec.get("remote") or time.time() - rec["started"] < 20):  # the runner has not written its first beat yet (or not been read)
        return dict(rec, state="running", rc=None, ended=None, child=None)
    return dict(rec, state="lost", rc=None, ended=s.get("beat") or rec["started"], child=s.get("child"))


def runs_for(gid):
    """Every run of a game, newest first, with its status."""
    out = []
    if DATA.exists():
        for p in DATA.glob(gid + "-*.json"):
            if not p.name.endswith(".state.json"):
                rec = _read(p)
                if rec:
                    out.append(status(rec))
    return sorted(out, key=lambda r: -r["started"])


def active(gid):
    return next((r for r in runs_for(gid) if r["state"] == "running"), None)


def start(gid, step, label, machine, argv, cwd, game_dir, limit, shown, env=None):
    """argv: the real command. shown: the command as the user would type it (for Details). One at a time per game.
    env: extra environment (MAIN_LAPTOP_OK for the launcher check; GM_STDIN, see gm_runner.py; a None value removes a variable)."""
    with LOCK:
        if active(gid):
            raise ValueError("a run of this game is already going")
        DATA.mkdir(parents=True, exist_ok=True)
        rid = new_id(gid)
        work = Path(game_dir) / ".work"
        (work / "gm-runs").mkdir(parents=True, exist_ok=True)
        (work / "tmp" / "gm-run").mkdir(parents=True, exist_ok=True)
        log = str(work / "gm-runs" / (rid + ".log"))
        rec = {"id": rid, "gid": gid, "step": step, "label": label, "machine": machine, "argv": argv, "shown": shown, "cwd": str(cwd),
               "log": log, "limit": limit, "started": time.time(), "applied": False}
        _write(DATA / (rid + ".json"), rec)
        env = dict(os.environ, TEMP=str(work / "tmp" / "gm-run"), TMP=str(work / "tmp" / "gm-run"), PYTHONUNBUFFERED="1", **(env or {}))
        env = {k: v for k, v in env.items() if v is not None}  # None: leave that variable out (gm_agents.py)
        runner = [sys.executable, str(HERE / "gm_runner.py"), str(DATA / (rid + ".state.json")), log, str(limit), "--"] + argv
        # detached from this helper (so a restart does not end it), no window, below-normal priority
        p = subprocess.Popen(runner, cwd=str(cwd), env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             creationflags=0x00000008 | 0x00000200 | 0x00004000)
        rec["pid"] = p.pid
        _write(DATA / (rid + ".json"), rec)
        return status(rec)


def new_id(gid):
    return "%s-%d" % (gid, int(time.time()))


def save(rec):
    """A run started elsewhere (gm_remote.py): its record goes in the same folder, so the page treats both alike."""
    DATA.mkdir(parents=True, exist_ok=True)
    _write(DATA / (rec["id"] + ".json"), rec)


def save_state(rid, st):
    _write(DATA / (rid + ".state.json"), st)


def stop(gid):
    """Ends the running run of this game: its runner's PID and that PID's tree (taskkill /PID n /T /F), nothing by name.
    A remote run: the same on its machine (gm_remote.stop)."""
    with LOCK:
        r = active(gid)
        if not r:
            raise ValueError("nothing is running for this game")
        if r.get("remote"):
            import gm_remote
            gm_remote.stop(r)
            (DATA / (r["id"] + ".stopped")).write_text(str(time.time()))
            return status(r)
        subprocess.run(["taskkill", "/PID", str(r["pid"]), "/T", "/F"], capture_output=True, timeout=60)
        (DATA / (r["id"] + ".stopped")).write_text(str(time.time()))
        return status(r)


def mark_applied(rid):
    p = DATA / (rid + ".json")
    rec = _read(p)
    if rec and not rec.get("applied"):
        rec["applied"] = True
        _write(p, rec)


def tail(log, n=12):
    if isinstance(log, dict):  # a run record: a remote run's last lines come from its last read
        if log.get("remote"):
            return (_read(DATA / (log["id"] + ".state.json")) or {}).get("tail") or []
        log = log["log"]
    try:
        return Path(log).read_text(encoding="utf-8", errors="replace").splitlines()[-n:]
    except OSError:
        return []
