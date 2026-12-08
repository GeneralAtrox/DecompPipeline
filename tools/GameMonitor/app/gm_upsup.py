"""Game Monitor: the small supervisor that "Start Game Monitor.bat" really starts, so the app can apply a kit update and restart itself.

server.py, started without GM_CHILD in the app folder's own copy (gm_update.own), hands over to supervise() before it imports anything
else. supervise() starts the real server as its child in the same console window (no new window, no focus change; the window and its
lines are as before) and waits. When the child ends with gm_update.RESTART (an update is ready and nothing is running), this process:
  1. records the commit now running, checks again that the update is a clean fast-forward (no hand-changed tracked file, no untracked
     file in the way: untracked files are never touched), then `git merge --ff-only <target>`;
  2. runs the self-check on the updated tree (gm_selfcheck.compute: `autoonboard.py --console all --selfcheck`, plus a compile of every
     app .py), bounded;
  3. waits for the port to be free, starts the new server on the same port with new work held (GM_UPDATE_HOLD) and waits up to HEALTH_S
     for it to answer /api/update on the new commit, then releases it;
  4. on any failure: ends that new server by its own PID and tree (nothing by name), `git reset --keep <previous>`, starts the previous
     version, and records the reason (the page shows it with a copyable agent prompt). That version is not tried again by itself until
     the followed ref moves (or he presses Update now).
At start-up the same update is applied before the page is served, when no other copy is running and nothing the app started is running.
Any other exit of the child ends this process with the same code, as before (a newer start retires the old copy, whose window closes).
This file stays in memory for the app's whole life: an update to it takes effect at the next start.

Nearest existing: gm_retire.py (closes older copies at a start) - it never starts a copy, so it cannot restart the app or go back to
the previous version; server.main serves one process and cannot replace itself while holding the port.
"""
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import gm_update as U

HERE = Path(__file__).resolve().parent
CHECK_S = 240  # the self-check run (about 6 s on the main laptop; its own bound is 120 s per run, twice with a restore)
HEALTH_S = 90  # from the new server's start to its answer on the new commit
PORT_S = 20


def wanted():
    """True when this start is the app folder's own copy (it updates itself); else server.py runs as it always did."""
    return not U.own()


def say(line):
    print("[%s] %s" % (time.strftime("%H:%M:%S"), line), flush=True)


def _child_cmd(rest, port, browser):
    return [sys.executable, str(HERE / "server.py")] + rest + ["--port", str(port)] + ([] if browser else ["--no-browser"])


def spawn(rest, port, browser, hold):
    env = dict(os.environ, GM_CHILD="1")
    env.pop("GM_UPDATE_HOLD", None)
    if hold:
        env["GM_UPDATE_HOLD"] = "1"
    return subprocess.Popen(_child_cmd(rest, port, browser), cwd=str(HERE), env=env)  # same console: no window of its own


def port_free(port, limit=PORT_S):
    end = time.monotonic() + limit
    while time.monotonic() < end:
        with socket.socket() as s:
            s.settimeout(0.5)
            if s.connect_ex(("127.0.0.1", port)) != 0:
                return True
        time.sleep(0.3)
    return False


def get(port, path, body=None, timeout=5):
    q = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path), data=None if body is None else json.dumps(body).encode(),
                               headers={"X-GM": "1", "Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(q, timeout=timeout).read())


def healthy(child, head, limit=HEALTH_S):
    """('', port) when the new server answers on the new commit within the limit, else (the reason, port)."""
    end, port = time.monotonic() + limit, 0
    while time.monotonic() < end:
        if child.poll() is not None:
            return "the new version's server stopped at once (exit code %s)" % child.returncode, port
        run = U._read(U.RUNF, {})
        if run.get("pid") == child.pid:
            port = run["port"]
            try:
                v = get(port, "/api/update")
                if v.get("pid") == child.pid and v.get("head") == head:
                    return "", port
            except (OSError, ValueError):
                pass
        time.sleep(0.5)
    return "the new version's server did not answer within %d seconds" % limit, port


def kill_tree(pid):
    """This child's PID and its tree only (held: it started nothing), never by name."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=30, creationflags=U.NOWIN)
    else:
        os.kill(pid, 9)


def selfcheck():
    """('', '') when the updated tree passes, else (plain reason, details for the agent prompt)."""
    code = ("import json, os, gm_selfcheck as s\n"
            "bad = []\n"
            "for f in sorted(os.listdir('.')):\n"
            "    if f.endswith('.py'):\n"
            "        try:\n"
            "            compile(open(f, encoding='utf-8').read(), f, 'exec')\n"
            "        except SyntaxError as e:\n"
            "            bad.append('%s line %s: %s' % (f, e.lineno, e.msg))\n"
            "r = s.compute()\n"
            "kit = {c: [(h.get('module') or h.get('path') or '?') + ' ' + str(h.get('why', 'missing')) for h in x['kit'] + x['tools']] "
            "for c, x in r['consoles'].items()}\n"
            "print('UPCHECK ' + json.dumps({'syntax': bad, 'kit': {c: v for c, v in kit.items() if v}}))\n")
    try:
        r = subprocess.run([sys.executable, "-c", code], cwd=str(HERE), capture_output=True, timeout=CHECK_S, creationflags=U.NOWIN)
        out = r.stdout.decode("utf-8", "replace")
        err = r.stderr.decode("utf-8", "replace").strip().splitlines()
    except (OSError, subprocess.TimeoutExpired) as e:
        return "the self-check did not finish", "%s: %s" % (type(e).__name__, e)
    line = next((ln for ln in reversed(out.splitlines()) if ln.startswith("UPCHECK ")), None)
    if not line:
        return "the self-check could not run on the new version", (err or ["no answer"])[-1][:300]
    d = json.loads(line[8:])
    if d["syntax"]:
        return "an app file of the new version does not compile", "; ".join(d["syntax"])[:600]
    if d["kit"]:
        return "the self-check found broken kit files in the new version", "; ".join("%s: %s" % (c, ", ".join(v[:4])) for c, v in d["kit"].items())[:600]
    return "", ""


def _record(result, req, why="", det="", t0=None, **kv):
    st = U.state()
    last = {"result": result, "target": req.get("target", ""), "prev": req.get("prev", ""), "why": why, "det": det, "at": time.time(),
            "seconds": round(time.time() - t0, 1) if t0 else None}
    hist = ([last] + (st.get("history") or []))[:10]
    U.save_state(last=last, history=hist, **kv)
    say(("Update applied: %s." % req.get("target", "")[:9]) if result == "ok" else "The update could not be applied (%s); still on the previous version." % why)


def back(req, t0, why, det):
    """Returns to the commit recorded before the update."""
    rc, _, err = U.git("reset", "--keep", req["prev"], timeout=120)
    if rc:
        det = (det + "; " if det else "") + "going back failed: " + err[:200]
    _record("rolled_back", req, why, det, t0, skip=req["target"])


def apply(req):
    """Steps 1 and 2. Returns (True, t0) when the new version is on disk and passed, else (False, t0) with the tree back as it was."""
    t0 = time.time()
    v = U.look()
    req = dict(req, prev=v["head"], target=v["target"] or req.get("target", ""))
    if not v["ready"]:
        return False, t0, req
    if v["blocked"]:
        _record("refused", req, "not applied: " + v["blocked"], "", t0)
        return False, t0, req
    say("Applying update %s (from %s)." % (req["target"][:9], req["prev"][:9]))
    rc, out, err = U.git("merge", "--ff-only", "--no-edit", req["target"], timeout=120)
    if rc:
        _record("refused", req, "not applied: git refused the step forward", (err or out)[:400], t0)
        return False, t0, req
    why, det = selfcheck()
    if why:
        back(req, t0, why, det)
        return False, t0, req
    return True, t0, req


def startup_ready():
    """At a start: the update request to apply before serving, or None (nothing new, off, failed before, another copy open, or busy)."""
    v, s = U.look(), U.settings()
    if not v["ready"] or v["blocked"] or not s["auto"] or U.state().get("skip") == v["target"]:
        return None
    try:
        import gm_retire
        if gm_retire.copies(8765 if "--port" not in sys.argv else int(sys.argv[sys.argv.index("--port") + 1])):
            return None  # the copy already open is retired by the new server; it applies the update when it is idle
    except Exception:  # noqa: BLE001
        return None
    code = "import json, gm_update; print('UPBUSY ' + json.dumps(gm_update.busy()))"
    try:
        r = subprocess.run([sys.executable, "-c", code], cwd=str(HERE), capture_output=True, timeout=60, creationflags=U.NOWIN)
        line = next((ln for ln in r.stdout.decode("utf-8", "replace").splitlines() if ln.startswith("UPBUSY ")), None)
        if line is None or json.loads(line[7:]):
            return None
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return None
    return {"target": v["target"], "prev": v["head"], "why": "start"}


def _args(argv):
    port, rest, browser, i = 8765, [], True, 0
    while i < len(argv):
        if argv[i] == "--port" and i + 1 < len(argv):
            port, i = int(argv[i + 1]), i + 2
            continue
        if argv[i] == "--no-browser":
            browser = False
        else:
            rest.append(argv[i])
        i += 1
    return port, rest, browser


def supervise(argv):
    port, rest, browser = _args(argv)
    req = startup_ready()
    if req:
        say("An update is ready; applying it before the page opens.")
    while True:
        ok, t0 = False, None
        if req:
            ok, t0, req = apply(req)
        child = spawn(rest, port, browser, hold=ok)
        browser = False
        if ok:
            head = U.git("rev-parse", "HEAD")[1]
            why, p = healthy(child, head)
            if why:
                kill_tree(child.pid)
                child.wait(30)
                port_free(p or port)
                back(req, t0, why, "")
                child = spawn(rest, port, False, hold=False)
            else:
                port = p
                _record("ok", req, "", "", t0, applied=dict(U.state().get("applied") or {}, **{head: time.time()}), skip="")
                try:
                    get(port, "/api/update/release", {})
                except (OSError, ValueError):
                    pass
        try:
            rc = child.wait()
        except KeyboardInterrupt:
            try:
                rc = child.wait(15)
            except (subprocess.TimeoutExpired, KeyboardInterrupt):
                kill_tree(child.pid)
                rc = 1
        if rc != U.RESTART:
            return rc
        run = U._read(U.RUNF, {})
        port = run.get("port", port) if run.get("pid") == child.pid else port
        req = U._read(U.REQ, None)
        try:
            U.REQ.unlink()
        except OSError:
            pass
        if not port_free(port):
            say("Port %d is still held; the server starts on the next free one." % port)
