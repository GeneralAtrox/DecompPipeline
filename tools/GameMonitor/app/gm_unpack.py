"""Game Monitor: packed discs in the "Onboard a new game" wizard. Lists the archives waiting in a console's folder, starts the unpacking as a
detached, bounded run, and answers its progress. The unpacking itself (zip / 7z, safety, checks, Recycle Bin) is gm_unpackrun.py.

Nearest existing: gm_wizard.candidates lists loose disc files only; gm_runs.start runs one job per game on a machine and needs a game folder,
which a disc that is not a game yet does not have - so this keeps its own small registry (.data/unpack/<id>.*) and starts the same supervisor
(gm_runner.py: heartbeat, time limit, tree kill by PID). Routes are registered through gm_routes.route, so server.py is untouched.
"""
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import gm_data
import gm_onboard
import gm_routes
import gm_unpackrun as engine

HERE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("GM_DATA") or HERE.parent / ".data") / "unpack"
EXTS = (".zip", ".7z", ".rar")
LIMIT, STALE, MAX_ARCHIVES = 1800, 60, 50
LOCK = threading.Lock()


def _read(p):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def archives(con, listed_dirs):
    """Packed files in the console's folder and its immediate subfolders (not listed games):
    [{name, path, size, label, ok, why}]. .rar is shown only when a 7z.exe is on this machine; .7z is shown greyed when there is none."""
    root, out, sevenz = gm_data.INTEG / con["folder"], [], engine.find_7z()
    places = [root]
    try:
        for kid in sorted(p for p in root.iterdir() if p.is_dir()):
            n = kid.name.lower()
            if not (n in gm_data.NOT_GAMES or n.startswith("mednafen") or n.startswith(".") or str(kid).lower() in listed_dirs or n in {".work", ".git"}):
                places.append(kid)
    except OSError:
        return out
    for pl in places:
        try:
            with os.scandir(pl) as it:
                for e in sorted(it, key=lambda e: e.name.lower()):
                    ext = os.path.splitext(e.name)[1].lower()
                    if ext not in EXTS or not e.is_file(follow_symlinks=False) or (ext == ".rar" and not sevenz) or len(out) >= MAX_ARCHIVES:
                        continue
                    size = e.stat().st_size
                    ok = ext == ".zip" or bool(sevenz)
                    out.append({"name": e.name, "path": e.path, "size": size, "size_h": engine.human(size), "ok": ok,
                                "label": "%s (%s) - packed" % (e.name, engine.human(size)),
                                "why": "" if ok else "This laptop has no tool that opens %s files." % ext})
        except OSError:
            continue
    return out


def _status(rid):
    job, st, prog = (_read(DATA / (rid + s)) for s in (".job.json", ".state.json", ".progress.json"))
    if not job:
        raise ValueError("no such unpacking")
    prog = prog or {}
    res = prog.get("result")
    if res is None and st and st.get("ended"):  # the supervisor ended it (time limit, stopped) before it could say: clean up what it made
        dest = prog.get("dest")
        if dest and os.path.isdir(dest):
            shutil.rmtree(dest, ignore_errors=True)
        res = {"state": "fail", "why": "The unpacking stopped before it finished. Nothing was deleted.", "folder": "", "discs": [], "deleted": "", "note": ""}
    if res is None and (not st or time.time() - st.get("beat", 0) > STALE) and time.time() - job["started"] > 20:
        res = {"state": "fail", "why": "The unpacking stopped before it finished. Nothing was deleted.", "folder": "", "discs": [], "deleted": "", "note": ""}
    total, done = prog.get("total", 0), prog.get("done", 0)
    line = "Unpacking: %d of %d MB" % (done // engine.MB, total // engine.MB) if prog.get("phase") == "Unpacking" else (prog.get("phase") or "Starting") + "..."
    return {"id": rid, "path": job["archive"], "running": res is None, "line": line, "done": done, "total": total, "result": res}


def _running():
    if DATA.exists():
        for p in DATA.glob("u-*.job.json"):
            try:
                if _status(p.name[:-len(".job.json")])["running"]:
                    return True
            except ValueError:
                pass
    return False


@gm_routes.route("/api/unpack/start")
def start(d):
    """Only on his press of "Unpack it". The path must be one the wizard listed for that console (no typed paths)."""
    import gm_wizard
    con = next((c for c in gm_wizard.consoles() if c["name"] == str(d.get("con", "")) and c["level"] != "no"), None)
    if not con:
        raise ValueError("The app cannot onboard %s games yet." % d.get("con", ""))
    listed = {g["dir"].lower() for g in gm_routes.GAMES() if g.get("dir")}
    a = next((a for a in archives(con, listed) if a["path"].lower() == str(d.get("path", "")).lower()), None)
    if not a:
        raise ValueError("That packed file is not in the list found for %s." % con["name"])
    if not a["ok"]:
        raise ValueError(a["why"])
    return begin(a["path"], gm_onboard.SUFFIX.get(con["key"], ()), bool(d.get("delete")))


def begin(path, suffixes, delete=False):
    """Starts the detached unpacking of one archive (the caller has checked the path: the wizard's list, or gm_srvbatch's own scan)."""
    __import__("gm_update").gate()  # an update being applied: nothing new starts until the app is back (gm_update.py)
    with LOCK:
        if _running():
            raise ValueError("Another packed file is being unpacked. Wait for it to finish.")
        DATA.mkdir(parents=True, exist_ok=True)
        rid = "u-%d" % int(time.time() * 1000)
        job = {"id": rid, "archive": path, "suffixes": list(suffixes), "delete": delete,
               "progress": str(DATA / (rid + ".progress.json")), "started": time.time(), "dest": ""}
        (DATA / (rid + ".job.json")).write_text(json.dumps(job), encoding="utf-8")
        runner = [sys.executable, str(HERE / "gm_runner.py"), str(DATA / (rid + ".state.json")), str(DATA / (rid + ".log")), str(LIMIT), "--",
                  sys.executable, "-I", str(HERE / "gm_unpackrun.py"), str(DATA / (rid + ".job.json"))]
        subprocess.Popen(runner, cwd=str(DATA), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=0x00000008 | 0x00000200 | 0x00004000)  # detached, no window, below-normal priority
    return {"id": rid}


@gm_routes.route("/api/unpack/stop")
def stop(d):
    """Ends his running unpacking by the supervisor's PID and its tree, nothing by name; the half-made folder is removed on the next read."""
    rid = str(d.get("id", ""))
    st = _read(DATA / (rid + ".state.json")) or {}
    if st.get("runner") and not st.get("ended"):
        subprocess.run(["taskkill", "/PID", str(st["runner"]), "/T", "/F"], capture_output=True, timeout=60)
        (DATA / (rid + ".state.json")).write_text(json.dumps(dict(st, ended=time.time())), encoding="utf-8")
    return _status(rid)


gm_routes.GET["/api/unpack/status"] = lambda q: _status((q.get("id") or [""])[0])
