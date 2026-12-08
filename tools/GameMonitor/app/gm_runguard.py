"""Game Monitor: what keeps a run's supervisor (gm_runner.py) honest: its state written through a sharing violation, its own trace of why it
ended, the workspace lock it holds, and the memory watchdog of a remote job. Split out of gm_runner.py so that file stays small.

Why (the AWS queue test, 2026-12-04): a Raw C pass's heartbeat stopped at 00:47:07 while its translate kept running, and the app started a
second pass on the same workspace (Ghidra LockException). gm_runner's beat thread wrote its state with os.replace and had no exception
handling: on Windows os.replace fails with PermissionError while any other process has the target open (the app's 30 s status read, an
antivirus scan of the new file; reproduced locally: 37 of 418 replaces failed under a steady reader), and one such failure ended the beat
thread for good while the run went on. Nothing recorded it: the runner had no stderr and no trace.

Nearest existing: gm_runner.py (the supervisor itself; this is its helper, imported from the same folder) and tools/machine_size.py's
GlobalMemoryStatusEx reading (a planning tool's, not a running guard's). The process calls live in gm_plat.py (Windows and Linux).
"""
import atexit
import ctypes
import json
import os
import signal
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gm_plat  # noqa: E402

TRACE = [None]  # the trace file of this supervisor: <state>.trace
_W = threading.Lock()
_HANDLER = []  # keeps the console handler's callback alive


def trace(text):
    """One timestamped line in the trace (never raises: the trace must not end the run it explains)."""
    if not TRACE[0]:
        return
    try:
        with open(TRACE[0], "a", encoding="utf-8") as f:
            f.write("%s pid %d %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), os.getpid(), text))
    except OSError:
        pass


def write_json(path, d, tries=40):
    """The state file replaced whole; a sharing violation (a reader, an antivirus scan) is waited out, never fatal. True when written."""
    with _W:
        tmp = "%s.%d.tmp" % (path, threading.get_ident())
        err = None
        for k in range(tries):
            try:
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(d, f)
                os.replace(tmp, path)
                if k:
                    trace("state written after %d retries (%s)" % (k, err))
                return True
            except OSError as e:
                err = e
                time.sleep(min(0.05 * (k + 1), 0.5))
        trace("state NOT written after %d tries: %r" % (tries, err))
        return False


created = gm_plat.created  # the process's creation time, or None when it is not running (gm_plat.py: Windows and Linux)


def alive(pid, when):
    """True when that PID runs and is the same process (its creation time matches): a reused PID is not the lock's holder."""
    c = created(pid)
    return c is not None and (when is None or c == when)


LOCK = {}  # this supervisor's lock: {path, rec}


def _read_lock(path):
    for k in range(10):
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            return None
        except (OSError, ValueError):
            time.sleep(0.1)
    return {}


def take_lock(path, rid):
    """The game's workspace lock (<proj>/.work/gm-runs/workspace.lock) for this run, or the reason it is held by a live run. A lock whose
    holder (supervisor and child) is gone is taken over and traced."""
    me = {"rid": rid, "runner": os.getpid(), "runner_created": created(os.getpid()), "child": None, "child_created": None, "beat": time.time()}
    for _ in range(3):
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, json.dumps(me).encode("utf-8"))
            os.close(fd)
            LOCK.update(path=path, rec=me)
            trace("workspace lock taken: %s" % path)
            return ""
        except FileExistsError:
            o = _read_lock(path)
            if o is None:
                continue
            if alive(o.get("runner"), o.get("runner_created")) or alive(o.get("child"), o.get("child_created")):
                return "run %s (supervisor %s, child %s) holds this workspace" % (o.get("rid"), o.get("runner"), o.get("child"))
            trace("lock of run %s taken over: its supervisor %s and child %s are gone" % (o.get("rid"), o.get("runner"), o.get("child")))
            try:
                os.remove(path)
            except OSError:
                time.sleep(0.5)
    return "the workspace lock %s could not be taken" % path


def lock_child(pid):
    if LOCK:
        LOCK["rec"].update(child=pid, child_created=created(pid))
        write_json(LOCK["path"], LOCK["rec"], 8)


def lock_beat():
    if LOCK:
        LOCK["rec"]["beat"] = time.time()
        write_json(LOCK["path"], LOCK["rec"], 8)


def drop_lock():
    if LOCK and (_read_lock(LOCK["path"]) or {}).get("runner") == os.getpid():
        for k in range(20):  # a reader holding it for a moment (gm_alive) is waited out
            try:
                os.remove(LOCK["path"])
                return trace("workspace lock released")
            except FileNotFoundError:
                return None
            except OSError as e:
                err = e
                time.sleep(0.2)
        trace("workspace lock not released: %r" % err)


descendants, memory = gm_plat.descendants, gm_plat.memory  # [(pid, exe)] under a root; (free %, commit %) or None


WATCH = {"bad_since": None, "free": 5.0, "commit": 95.0, "hold": 60}  # the remote job's memory watchdog (GM_WATCHDOG=1)


def watchdog(st, kill_tree):
    """Called every beat. Free RAM under 5% or commit over 95% for a whole minute: this supervisor stops its own newest descendant (by PID,
    with its tree) and records why, rather than let the machine stop answering (the AWS test: two passes' Ghidra JVMs on 16 GB)."""
    m = memory()  # Windows and Linux (gm_plat.memory): off Windows it used to be None, and the watchdog never ran
    if not m:
        return
    free, commit = m
    if free >= WATCH["free"] and commit <= WATCH["commit"]:
        WATCH["bad_since"] = None
        return
    now = time.time()
    WATCH["bad_since"] = WATCH["bad_since"] or now
    if now - WATCH["bad_since"] < WATCH["hold"]:
        return
    kids = descendants(os.getpid())
    if not kids:
        return
    newest = max(kids, key=lambda x: created(x[0]) or 0)
    why = "free RAM %.1f%%, commit %.1f%% for %d s: stopped %s (PID %d) and its tree" % (free, commit, now - WATCH["bad_since"], newest[1], newest[0])
    trace("watchdog: " + why)
    st.setdefault("watchdog", []).append({"at": now, "pid": newest[0], "exe": newest[1], "free_pct": round(free, 1), "commit_pct": round(commit, 1)})
    kill_tree(newest[0])
    WATCH["bad_since"] = now  # another minute before the next one


def hooks(state_path):
    """The trace beside the state file, and every way this process can end written to it: an uncaught exception in any thread, a normal
    exit, a console close / logoff / shutdown event, a break or terminate signal. (taskkill /F leaves no trace line by design: the
    trace's last beat line then says when it went.)"""
    TRACE[0] = state_path + ".trace"
    trace("start: %s" % " ".join(sys.argv[1:4]))
    old = sys.excepthook

    def exc(t, v, tb):
        trace("uncaught exception: %r" % v)
        old(t, v, tb)
    sys.excepthook = exc
    threading.excepthook = lambda a: trace("thread %s died: %r" % (getattr(a.thread, "name", "?"), a.exc_value))
    atexit.register(lambda: trace("exit"))
    for s in ("SIGBREAK", "SIGTERM", "SIGINT"):
        if hasattr(signal, s):
            try:
                signal.signal(getattr(signal, s), lambda n, f: trace("signal %d" % n))
            except (OSError, ValueError):
                pass
    if os.name == "nt":
        names = {0: "CTRL_C", 1: "CTRL_BREAK", 2: "CTRL_CLOSE", 5: "CTRL_LOGOFF", 6: "CTRL_SHUTDOWN"}
        cb = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_uint)(lambda ev: (trace("console event %s" % names.get(ev, ev)), 0)[1])
        _HANDLER.append(cb)
        ctypes.windll.kernel32.SetConsoleCtrlHandler(cb, 1)
