"""Game Monitor: kit updates applied by the app itself, so he never closes it for one. This half runs inside the server.

The user, 2026-12-07: "It would be useful if Game Monitor detects a change to its source and hotreloads for me, so i dont have to close it".
The signal: the followed local ref (setting "follow", default refs/heads/join4) has moved ahead of the app folder's HEAD and HEAD is its
ancestor (a fast-forward). Nothing is fetched: agents move that ref and the app notices within seconds, open or at its next start.
Only the app folder's own copy updates: HEAD on the branch named by the setting "branch" (default game-monitor), started by
"Start Game Monitor.bat" (server.py under gm_upsup.py's supervisor). Any other checkout, and a GM_READONLY copy, never moves.
When nothing the app started is running (busy()), the server stops with exit code RESTART; the supervisor (gm_upsup.py) then
fast-forwards, runs the self-check, starts the new server and goes back to the previous commit when it fails.
Settings GM_DATA/selfupdate.json {auto, follow, branch}; the supervisor's record GM_DATA/selfupdate_state.json.
  py -3.12 tools/GameMonitor/app/gm_update.py      prints what the app sees now (read only)

Nearest existing: gm_retire.py (a new start closes older copies) - it replaces a copy on his double-click; nothing there notices an
update or applies one. gm_selfcheck.py is the check run on the new version, reused by gm_upsup.py.
"""
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("GM_DATA") or HERE.parent / ".data")
SETTINGS = DATA / "selfupdate.json"
STATE = DATA / "selfupdate_state.json"
REQ = DATA / "selfupdate_req.json"
RUNF = DATA / "selfupdate_run.json"
DEFAULTS = {"auto": True, "follow": "refs/heads/join4", "branch": "game-monitor"}
RESTART = 75  # the server's exit code that asks the supervisor for the update
NOWIN = 0x08000000 if os.name == "nt" else 0
TICK_S = 5
FREE = threading.Event()  # cleared while an update is being applied: nothing new starts (gate())
if not os.environ.get("GM_UPDATE_HOLD"):  # a server started on a new version waits until the supervisor says it is healthy
    FREE.set()
EXIT = [0]
TOKEN = "%d-%d" % (os.getpid(), int(time.time() * 1000))
NOW = {"press": False}
SEEN = {"t": 0, "v": None}
LOOPS = {"gm_auto.loop", "gm_agents.loop", "gm_update._watch"}  # the app's own long-lived loops: their work is on disk and resumes


def git(*args, timeout=30):
    """(return code, stdout, stderr) of one bounded git call in the app folder."""
    try:
        r = subprocess.run(["git", "-C", str(HERE), *args], capture_output=True, timeout=timeout, creationflags=NOWIN)
        return r.returncode, r.stdout.decode("utf-8", "replace").strip(), r.stderr.decode("utf-8", "replace").strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, "", "%s: %s" % (type(e).__name__, e)


def _read(p, default):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _write(p, d):
    Path(p).parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(str(p) + ".tmp")
    tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
    os.replace(tmp, p)


def settings():
    return dict(DEFAULTS, **_read(SETTINGS, {}))


def state():
    return _read(STATE, {})


def save_state(**kv):
    _write(STATE, dict(state(), **kv))


def own():
    """'' when this copy is the app folder that updates itself, else the plain reason it does not."""
    if os.environ.get("GM_READONLY"):
        return "a read-only copy"
    b = git("symbolic-ref", "--short", "-q", "HEAD")[1]
    return "" if b and b == settings()["branch"] else "this copy is not the app folder (branch %s)" % (b or "none")


def look():
    """What git says: {head, target, ready, blocked (plain reason, '' when it can go), files}. Read only."""
    s = settings()
    head = git("rev-parse", "HEAD")[1]
    tgt = git("rev-parse", "--verify", "-q", s["follow"] + "^{commit}")[1]
    v = {"head": head, "target": tgt, "follow": s["follow"], "ready": False, "blocked": "", "files": []}
    if not head or not tgt or tgt == head or git("merge-base", "--is-ancestor", tgt, head)[0] == 0:
        return v  # nothing new (or the app folder is ahead)
    v["ready"] = True
    if git("merge-base", "--is-ancestor", head, tgt)[0] != 0:
        v["blocked"] = "the app folder has commits of its own, so the update is not a simple step forward. An agent must merge it."
        return v
    dirty = [ln for ln in git("diff", "--name-only", "HEAD")[1].splitlines() if ln.strip()]  # tracked files changed (staged or not)
    if dirty:
        return dict(v, blocked="files in the app folder were changed by hand (%s). An agent must commit or undo them first." % ", ".join(dirty[:5]), files=dirty)
    top = Path(git("rev-parse", "--show-toplevel")[1] or HERE)
    added = git("diff", "--name-only", "--diff-filter=A", head, tgt)[1].splitlines()
    clash = [f for f in added if f and (top / f).exists()]
    if clash:
        return dict(v, blocked="the update adds files that already exist in the app folder (%s). An agent must move them aside." % ", ".join(clash[:5]), files=clash)
    return v


def version(sha=None):
    """{short, date, when} of a commit (HEAD by default)."""
    out = git("log", "-1", "--format=%h|%cI|%s", sha or "HEAD")[1].split("|", 2)
    return {"short": out[0], "date": out[1][:10] if len(out) > 1 else "", "subject": out[2][:120] if len(out) > 2 else ""}


def busy():
    """Plain lines for what the app started that is still running here. Empty: an update may be applied now.
    A run whose job runs on laptop2, MAGNUS or a server is not counted: it was started detached there, its record is on disk and the app
    reads it again after a restart. Chains, automatic runs, waits and server queues between their steps are on disk too."""
    out = []
    try:
        import gm_machines
        import gm_runs
        for r in gm_machines.all_runs():
            if r["state"] == "running":
                st = gm_runs._read(gm_runs.DATA / (r["id"] + ".state.json")) or {}
                if not r.get("remote") and not st.get("ended"):
                    out.append("%s (%s)" % (r.get("label") or "a step", r.get("gid")))
        import gm_agents
        top = os.path.normcase(str(Path(git("rev-parse", "--show-toplevel")[1] or HERE).resolve()))
        for p in gm_agents.DATA.glob("Q*.json") if gm_agents.DATA.exists() else []:
            rec = gm_agents._read(p)
            if rec and rec.get("mode") == "window" and os.path.normcase(str(Path(rec.get("prompt", "")).resolve())).startswith(top) and gm_agents._alive(rec):
                out.append("an agent working in the app's folder (%s)" % rec.get("q"))
        if __import__("gm_unpack")._running():
            out.append("unpacking a packed file")
        import gm_hostjobs
        import gm_hosts
        for m in gm_hosts.every():
            if not m["builtin"] and (gm_hostjobs.setup_view(m["name"]) or {}).get("running"):
                out.append("setting up %s" % m["name"])
    except Exception as e:  # noqa: BLE001 - when it cannot tell, it waits
        out.append("could not tell what is running (%s)" % e)
    for t in threading.enumerate():
        f = getattr(t, "_target", None)
        name = "%s.%s" % (getattr(f, "__module__", ""), getattr(f, "__name__", ""))
        if t is threading.main_thread() or t is threading.current_thread() or isinstance(t, threading.Timer) or f is None:
            continue
        if name in LOOPS or getattr(f, "__name__", "") in ("process_request_thread", "_readerthread"):  # page requests; a subprocess's pipe reader
            continue
        out.append("work in the background (%s)" % name)
    return out


def gate(limit=900):
    """Called before anything starts (a run, a remote job, an unpacking, a set-up): waits while an update is being applied. When the
    app restarts for the update this thread ends with it, and the press or tick starts again from its record after the restart."""
    if not FREE.is_set():
        FREE.wait(limit)


def view():
    """The page's version line and update state (GET /api/update)."""
    s, st = settings(), state()
    why = own() or ("" if os.environ.get("GM_CHILD") == "1" else "started without its updater")
    if time.time() - SEEN["t"] > 4 or SEEN["v"] is None:
        SEEN["v"], SEEN["t"] = look() if not why else {"ready": False, "blocked": ""}, time.time()
    v, ver = SEEN["v"], version()
    b = busy() if v["ready"] and not v["blocked"] and not why else []
    last = st.get("last") or {}
    head = git("rev-parse", "HEAD")[1]
    out = {"token": TOKEN, "pid": os.getpid(), "head": head, "short": ver["short"], "date": ver["date"], "own": not why, "why_off": why,
           "auto": bool(s["auto"]), "follow": s["follow"], "ready": bool(v["ready"]), "target": (v.get("target") or "")[:9],
           "blocked": v.get("blocked", ""), "busy": b[0] if b else "", "applying": not FREE.is_set() or EXIT[0] == RESTART,
           "applied": (st.get("applied") or {}).get(head), "skip": st.get("skip") == v.get("target") and bool(v.get("target")),
           "last": last if last.get("result") in ("rolled_back", "refused") and not last.get("seen") else None}
    out["prompt"] = prompt(out, last if out["last"] else None)
    return out


def prompt(v, last):
    """The copyable agent prompt for an update that could not be applied, or ''."""
    if not (v["blocked"] or last):
        return ""
    top = git("rev-parse", "--show-toplevel")[1]
    why = last["why"] if last else v["blocked"]
    det = (last or {}).get("det", "")
    return ("The Game Monitor could not apply a kit update by itself (tools/GameMonitor/app/gm_update.py, gm_upsup.py). App folder: %s "
            "(branch %s, now at %s). Followed ref: %s (at %s). Reason: %s%s. Fix it on the followed branch and move the ref again; the app "
            "tries again by itself when the ref moves. Do not change the app folder by hand, and do not close the app for an update."
            % (top, settings()["branch"], v["short"], v["follow"], (last or {}).get("target") or v["target"], why, (". Details: " + det) if det else ""))


def _watch():
    while True:
        time.sleep(TICK_S)
        try:
            tick()
        except Exception as e:  # noqa: BLE001 - the app keeps serving; the next tick tries again
            print("Update check:", e, flush=True)


def tick():
    """One look: applies the update when it is ready, allowed and nothing is running."""
    v = look()
    SEEN["v"], SEEN["t"] = v, time.time()
    if not v["ready"] or v["blocked"] or EXIT[0] == RESTART:
        return
    if (not settings()["auto"] or state().get("skip") == v["target"]) and not NOW["press"]:
        return  # off, or this version already failed: only his Update now tries it
    if busy():
        return
    FREE.clear()
    time.sleep(3)  # a start already past the gate shows up as running now
    if busy() or look()["head"] != v["head"]:
        FREE.set()
        return
    _write(REQ, {"target": v["target"], "prev": v["head"], "why": "now" if NOW["press"] else "auto", "at": time.time()})
    EXIT[0] = RESTART
    print("Update ready: restarting on %s." % v["target"][:9], flush=True)
    threading.Thread(target=SERVER[0].shutdown, daemon=True).start()


SERVER = [None]


def start(srv, port):
    """From server.main: records this server for the supervisor, adds the routes, and watches for updates when it is supervised."""
    import gm_routes
    SERVER[0] = srv
    _write(RUNF, {"pid": os.getpid(), "port": port, "token": TOKEN, "at": time.time()})
    gm_routes.GET["/api/update"] = lambda q: view()
    gm_routes.POST["/api/update/auto"] = lambda d: (_write(SETTINGS, dict(_read(SETTINGS, {}), auto=bool(d.get("on")))), view())[1]
    gm_routes.POST["/api/update/now"] = lambda d: (NOW.update(press=True), threading.Thread(target=tick, daemon=True).start(), view())[2]
    gm_routes.POST["/api/update/seen"] = lambda d: (save_state(last=dict(state().get("last") or {}, seen=True)), view())[1]
    gm_routes.POST["/api/update/release"] = lambda d: (FREE.set(), {"ok": 1})[1]
    if os.environ.get("GM_CHILD") == "1" and not own():
        threading.Thread(target=_watch, daemon=True).start()
    else:
        FREE.set()  # not supervised: nothing will release a hold


if __name__ == "__main__":
    v = look()
    print(json.dumps({"own": own() or "yes", "settings": settings(), "head": v["head"][:9], "target": v["target"][:9], "ready": v["ready"],
                      "blocked": v["blocked"], "last": state().get("last")}, indent=1))
    sys.exit(0)
