"""Game Monitor: what the Machines page and the Storage page show (read only), and "Pause everything".

Nearest existing: gm_runs.py runs_for (the runs of ONE game) and gm_visible.py status (his own game) - this adds the view across all games and the
one stop-them-all path, built only from those records. It starts no ssh call: a run on laptop2 or MAGNUS shows as of the registry's last read.
"""
import os
import subprocess
import time
from pathlib import Path

import gm_hosts
import gm_onboard
import gm_remote
import gm_runs
import gm_visible

MACHINES = ["Main laptop", "laptop2", "MAGNUS"]


def all_runs():
    """Every run in the registry (all games), newest first, with its status. Reads files only."""
    out = []
    if gm_runs.DATA.exists():
        for p in gm_runs.DATA.glob("*.json"):
            if not p.name.endswith(".state.json"):
                rec = gm_runs._read(p)
                if rec and "id" in rec and "started" in rec:
                    out.append(gm_runs.status(rec))
    return sorted(out, key=lambda r: -r["started"])


def working(games):
    """Running runs the app started (this laptop, and laptop2 or MAGNUS as last read) and his own visible games."""
    names, out = {g["id"]: g["name"] for g in games}, []
    for r in all_runs():
        if r["state"] == "running":
            st = gm_runs._read(gm_runs.DATA / (r["id"] + ".state.json")) or {}
            out.append({"kind": "run", "id": r["id"], "gid": r["gid"], "game": names.get(r["gid"], r["gid"]), "what": r["label"], "machine": r["machine"],
                        "started": r["started"], "remote": bool(r.get("remote")), "read": st.get("checked") if r.get("remote") else None})
    for g in games:
        if (gm_visible.DATA / (g["id"] + ".json")).exists():
            s = gm_visible.status(g)
            if s and s["running"]:
                out.append({"kind": "game", "id": "game:" + g["id"], "gid": g["id"], "game": g["name"], "what": "The game you started from here", "machine": "Main laptop",
                            "started": s["started"], "remote": False, "read": None})
    return out


def info(games):
    work = working(games)
    ms = []
    for m in gm_hosts.names():  # the built-in machines, then the ones he added
        h = gm_hosts.hold_file(m)
        ms.append({"name": m, "hold": h.exists() if h else None, "hold_file": str(h) if h else "", "added": gm_hosts.is_added(m),
                   "checkout": (gm_remote.dp_of(m) or "") if m in gm_remote.HOSTS else "", "work": [w for w in work if w["machine"] == m]})
    return {"machines": ms, "working": work, "now": time.time()}


def pause(d, games):
    """Stops the runs the app started, each by its recorded PID and tree (gm_runs.stop; a remote one by its PID on that machine), after a confirm
    that named exactly the runs running now. His visible game is stopped only if its id is in d["visible"]. Nothing else is ever touched."""
    now = working(games)
    ids = sorted(w["id"] for w in now if w["kind"] == "run")
    if not d.get("confirm") or sorted(str(x) for x in d.get("runs", [])) != ids:
        raise ValueError("The list of runs changed. Look at it again, then confirm.")
    done, failed = [], []
    for w in [w for w in now if w["kind"] == "run"]:
        try:
            gm_runs.stop(w["gid"])
            done.append("%s: %s" % (w["game"], w["what"]))
        except (ValueError, OSError, subprocess.SubprocessError) as e:
            failed.append("%s: %s" % (w["game"], e))
    for g in games:
        if g["id"] in [str(x) for x in d.get("visible", [])] and any(w["id"] == "game:" + g["id"] for w in now):
            try:
                gm_visible.stop(g)
                done.append("%s: your game" % g["name"])
            except (ValueError, OSError, subprocess.SubprocessError) as e:
                failed.append("%s: %s" % (g["name"], e))
    return {"stopped": done, "failed": failed}


def _tree(p, cap=50000):
    size = n = newest = 0
    stack = [str(p)]
    while stack and n <= cap:
        try:
            with os.scandir(stack.pop()) as it:
                for e in it:
                    if e.is_dir(follow_symlinks=False):
                        stack.append(e.path)
                    else:
                        st = e.stat(follow_symlinks=False)
                        size, n, newest = size + st.st_size, n + 1, max(newest, st.st_mtime)
        except OSError:
            pass
    return size, n, newest


def storage(games):
    """List only. What the app's own runs left in each game's .work (logs and run temp folders), and the remote job folders as the records name them."""
    rows, none = [], 0
    for g in games:
        base = Path(g["dir"]) / ".work" if g.get("dir") else None
        parts = [dict(zip(("path", "size", "files", "newest"), (str(base / s), *_tree(base / s)))) for s in ("gm-runs", "tmp/gm-run") if base and (base / s).is_dir()]
        if parts:
            rows.append({"gid": g["id"], "game": g["name"], "size": sum(p["size"] for p in parts), "files": sum(p["files"] for p in parts),
                         "newest": max(p["newest"] for p in parts), "parts": parts})
        else:
            none += 1
    remote = {}
    for r in all_runs():
        if r.get("remote"):
            m = remote.setdefault(r["machine"], {"folders": [], "runs": 0})
            m["runs"] += 1
            f = str(r["remote"]["log"]).rsplit("\\", 1)[0]
            if f not in m["folders"]:
                m["folders"].append(f)
    rem = [{"machine": m, "checkout": gm_remote.dp_of(m) or "", "folders": remote.get(m, {}).get("folders", []), "runs": remote.get(m, {}).get("runs", 0)} for m in gm_remote.HOSTS]
    return {"games": sorted(rows, key=lambda r: -r["size"]), "none": none, "remote": rem}
