"""One Ghidra per slot (config "ghidra_serve"): a long-lived headless Ghidra keeps a read-only slot's program open and
runs TcPrepare once per request (core/ghidra_serve/TcServe.java), not a new JVM and program open per prepare.

Which prepares: only slots 1.. (read-only copies). Slot 0 (the master, which saves the queued marks) starts a fresh
Ghidra as before. Staged prepares (gates, regress, probes: their own scripts folder, also read-only) only with
"staged": true; their scripts folder is part of the server's key.

A server is keyed by (project folder, scripts folder, the scripts' names, sizes and mtimes, the catalog stamp): a
change in any (a script sync, a slot copy refresh after a catalog change) restarts it. It is also restarted after
every failed request (a script may leave a decompiler or emulator behind), after `max_requests` requests, and stopped
after `idle_s` seconds unused. Every close appends its reason to state/ghidra_serve_closes.log. Each request has a watchdog: past
kill_timeout (or a stop) the server's whole process tree is killed and the request fails as a fresh prepare
would ("Ghidra timeout"); with "serve_soft_timeout" the request is cancelled and its server kept when it then answers
clean (core/ghidra_soft.py). A server that fails before TcServe is ready (it exited, its launcher waits on a key, or
Ghidra aborted: a project path it refuses, a project owned by another user) raises StartError: every request on that
project would fail the same way, so a caller with a list stops (tools/prepare_list.py).

The machine-wide queue (core/ghidra_broker): a server takes one Lease when it starts and holds it until it closes, so
its requests neither queue nor start a JVM (ghidra.slot takes no token for a served slot). Between requests the
reaper closes it, giving the token back, once the lease is contested (core/lease_share: a waiter while the server has been idle `yield_idle_s`; another
game's waiter of `lease_s` seconds while this process holds over its share; an idle-priority lease gives way to
any worker at once).

stop(slot) / stop_all(): before a slot copy is refreshed (ghidra._refresh_copy), in all_slots(), and before a
whole-program run (setup, catalog, seed, graph, export): nothing may hold a project those change or copy.
"""
import atexit
import contextlib
import os
import pathlib
import queue
import re
import subprocess
import threading
import time

from . import core_placement, ghidra_broker, ghidra_env, ghidra_bundle, ghidra_soft, kill_limit, paths, toolcfg

DEFAULTS = {"enabled": False, "staged": False, "max_requests": 1000, "idle_s": 120, "lease_s": 30, "warm_first": False,
            "yield_idle_s": 2, "start_s": 600, "turn_s": 5, "cold_waiters": 4}
SERVE_DIR = pathlib.Path(__file__).resolve().parent / "ghidra_serve"
DONE = re.compile(r"TcServe: done (\d+) (ok|error) ?(.*?)\s*(\(GhidraScript\))?\s*$")
ABORT = "Abort due to Headless analyzer error"  # HeadlessAnalyzer's fatal line: the JVM ends without TcServe
_servers = {}  # slot index -> Server
on_lease = None  # core/ghidra sets it: called with the slot once its server runs or has its Lease
_waited = threading.local()  # s: the seconds this thread's last run() waited for its server's Lease (waited())
STARTS = []  # when each server of this process became ready (tools/prepare_watch.py: the run has started)


class StartError(RuntimeError):
    """The server failed before TcServe was ready: its project, path or launcher is wrong, not one function."""
_LOCK = threading.RLock()
_reaper = []


def settings(cfg):
    return {**DEFAULTS, **((cfg or {}).get("ghidra_serve") or {})}


def kill_timeout(cfg):
    """Seconds before one function's prepare is killed: "ghidra_kill_s", else "ghidra_timeout_s". The facts' oracle
    budget comes from ghidra_timeout_s; with oracle_work_per_s it is counted in work, so a loaded or slower machine
    needs more wall time for the same harness. ghidra_kill_s gives it that time without changing the facts (and so no
    stamp): it decides only whether a prepare gets to finish, never what it makes. Counted by core/kill_limit.py."""
    return int((cfg or {}).get("ghidra_kill_s") or cfg["ghidra_timeout_s"])


def start_timeout(cfg, kill):
    """Seconds a fresh server may take to be ready: its kill limit, or ghidra_serve "start_s" (600) when longer. A JVM
    start, the project open and the scripts' bundle compile are no function's prepare: 2026-12-03, a cold disk at 88%
    RAM, the first start took 85.6 s; a kill limit set per function or per run (--kill-s) can be shorter. It
    decides only whether a start gets to finish, never what it makes: in no oracle stamp, and not in the facts."""
    return max(int(kill), int(settings(cfg)["start_s"]))


def serves(cfg, slot_index, staging):
    s = settings(cfg)
    return bool(s["enabled"]) and slot_index > 0 and (not staging or bool(s["staged"]))


from .ghidra_env import (CTX_CAP, DECODE_MEMO, JVM_OPTS, SERVE_HOLD, SERVE_PROTO, SKIP_GHIDRA_C, SMALL_MEMO, SOFT,  # noqa: F401
                         STEP_MEMO, TAIL_MEMO, jvm_env)


def key_of(project, scripts, stamp, env=None, decomp=None):
    with os.scandir(scripts) as it:  # one listing, no stat per file on Windows (two each were 4-7 ms a request)
        files = tuple(sorted((e.name, e.stat().st_size, e.stat().st_mtime_ns) for e in it if e.name.endswith(".java")))
    e = env or {}
    # a server keeps its JVM's switches
    return (str(project), str(scripts), files, stamp, e.get(CTX_CAP), e.get(STEP_MEMO), e.get(TAIL_MEMO),
            e.get(SMALL_MEMO), e.get(SERVE_HOLD), e.get(SERVE_PROTO), e.get(SOFT), e.get(DECODE_MEMO), e.get(ghidra_env.HEAP),
            e.get(SKIP_GHIDRA_C), decomp)  # DP_SERVE_DECOMP as the server will have it (Server: config serve_keep_decompiler, else env)


def command(cfg, project, scripts):
    """The server's command line: headless Ghidra on the read-only project, TcServe as its only script."""
    exe = os.path.join(toolcfg.need(cfg, "ghidra_home"), "support",
                       "analyzeHeadless.bat" if os.name == "nt" else "analyzeHeadless")
    cmd = [exe, ghidra_env.safe_project_dir(project), paths.GHIDRA_NAME, "-process", paths.config()["binary_path"].name, "-noanalysis",
           "-readOnly", "-scriptPath", f"{scripts};{SERVE_DIR}", "-postScript", "TcServe.java"]
    if os.name == "nt":  # analyzeHeadless.bat splits an unquoted argument at ";": quote the script path
        cmd = subprocess.list2cmdline(cmd[:-3]) + f' "{cmd[-3]}" ' + subprocess.list2cmdline(cmd[-2:])
    return cmd


class Server:
    def __init__(self, cfg, slot, project, scripts, key, env, lease=None):
        self.slot, self.key, self.n, self.heap, self.used = slot, key, 0, [], time.monotonic()
        self.lease = lease  # the machine-wide token this server's JVM holds (core/ghidra_broker.Lease), or None
        self.settings, self.cfg = settings(cfg), cfg
        self.soft, self.kept, self.kept_n = (env or {}).get(SOFT) == "1", None, 0  # core/ghidra_soft.py
        self.busy, self.born = 0, self.used  # busy: requests in run() (start-up included); the reaper never closes one
        self.lines = queue.Queue()
        if (cfg or {}).get("serve_keep_decompiler"):  # its decompiler kept open (TcDi.java; scope "serve_keep_decompiler")
            env = {**(env or os.environ), "DP_SERVE_DECOMP": "1"}
        env, self.tmp = ghidra_env.tmp_env(env, cfg)  # Linux: a temp folder of its own (core/ghidra_env.tmp_env), removed at close
        self.proc = subprocess.Popen(
            command(cfg, project, scripts), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", env=env,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0,
            start_new_session=os.name != "nt")
        self.pump = threading.Thread(target=self._pump, daemon=True, name=f"ghidra-serve-{slot}")
        self.pump.start()

    def _pump(self):
        for line in self.proc.stdout:
            self.lines.put(line)
        self.lines.put(None)

    def alive(self):
        return self.proc.poll() is None

    def _until(self, done, timeout, on_line, stop_flag, out, starting=False, lim=None):
        """Read lines (to on_line and out) until done(line) is true; raises on exit, timeout or stop. starting (ready):
        an exit, a launcher waiting on a key or Ghidra's abort line raises StartError, at once."""
        fail = StartError if starting else RuntimeError
        deadline = time.monotonic() + timeout
        while True:
            try:
                line = self.lines.get(timeout=0.2)
            except queue.Empty:
                line = ""
            if line is None:
                raise fail(f"Ghidra server (slot {self.slot}) exited:\n" + "".join(out[-25:]))
            if line:
                out.append(line)
                ghidra_env.heap_check(line, self.cfg)  # out of Java heap: loud, the run's fault
                if on_line:
                    on_line(line)
                if "TcServe: heap " in line:
                    self.heap.append(line.split("TcServe: heap ", 1)[1].split()[:2])
                if done(line):
                    return line
                if "Press any key to continue" in line:  # the launcher failed and waits on our stdin
                    raise fail(f"Ghidra server (slot {self.slot}) failed to start:\n" + "".join(out[-25:]))
                if starting and ABORT in line:  # e.g. "Path element starting with '.' is not permitted"
                    raise StartError(f"Ghidra server (slot {self.slot}) aborted: {line.split(ABORT, 1)[1].strip()}")
            if time.monotonic() > deadline and (lim is None or lim.spent()):  # never ready: the server's fault (no timeout refusal)
                raise (StartError(f"Ghidra server (slot {self.slot}) not ready in {timeout:g} s:\n" + "".join(out[-25:]))
                       if starting else RuntimeError("Ghidra timeout"))
            if stop_flag is not None and stop_flag.is_set():
                raise RuntimeError("Ghidra stopped")

    def ready(self, timeout, on_line=None, stop_flag=None, out=None):
        self._until(lambda line: "TcServe: ready" in line, timeout, on_line, stop_flag, out if out is not None else [],
                    starting=True)

    def request(self, args, timeout, on_line=None, stop_flag=None):
        """TcPrepare with args: returns its output lines; raises RuntimeError on its failure, a timeout or a stop."""
        rid, out = self.n, []
        self.n += 1
        self.proc.stdin.write("REQ " + "\t".join([str(rid)] + [str(a) for a in args]) + "\n")
        self.proc.stdin.flush()
        self.kept = None  # set by a soft time-out that kept this JVM (core/ghidra_soft.py)
        try:
            line = self._until(lambda x: (m := DONE.search(x)) is not None and int(m[1]) == rid, timeout, on_line,
                               stop_flag, out, lim=kill_limit.Limit(self.proc.pid, timeout))
        except RuntimeError as e:
            if str(e) == "Ghidra timeout" and self.soft:
                ghidra_soft.after_timeout(self, rid, out)
            raise  # kept or not: the request fails as today ("Ghidra timeout")
        self.used = time.monotonic()
        m = DONE.search(line)
        if m[2] != "ok":
            raise RuntimeError(f"Ghidra failed (server, slot {self.slot}): {m[3]}\n" + "".join(out[-25:]))
        return out

    def close(self, reason, wait=30):
        if not reason:  # the built-in check: every close says why
            raise ValueError(f"ghidra server slot {self.slot}: close without a reason")
        try:
            with open(pathlib.Path(paths.STATE) / "ghidra_serve_closes.log", "a", encoding="utf-8") as f:
                f.write("\t".join((time.strftime("%Y-%m-%d %H:%M:%S"), f"slot {self.slot}", f"served {self.n}",
                                   f"alive {time.monotonic() - self.born:.1f} s", reason,
                                   "heap " + (" ".join(self.heap[-1]) if self.heap else "-"),
                                   f"kept after time-out {self.kept_n}")) + "\n")
        except (OSError, AttributeError, TypeError):  # no state folder (a bare call): the close still happens
            pass
        try:
            if self.alive():
                self.proc.stdin.write("QUIT\n")
                self.proc.stdin.flush()
                self.proc.wait(wait)
        except (OSError, ValueError, subprocess.TimeoutExpired):
            pass
        if self.alive():
            paths.kill_tree(self.proc)
        self.pump.join(10)  # the pipe ends with the process
        ghidra_env.drop_tmp(self.tmp)
        for f in (self.proc.stdin, self.proc.stdout):
            try:
                f.close()
            except OSError:
                pass
        if self.lease is not None:  # the JVM is gone: its token goes back to the queue
            self.lease.release()


def _current(srv, key, s):
    return bool(srv and srv.key == key and srv.n < int(s["max_requests"]) and srv.alive())


def _stale(srv, key, s):  # why srv is not current: its close's reason
    if not srv.alive():
        return f"dead (exit {srv.proc.poll()})"
    if srv.key != key:
        return "key changed: " + ",".join(str(i) for i, (a, b) in enumerate(zip(srv.key, key)) if a != b)  # key_of
    return f"max_requests {s['max_requests']}"


def run(cfg, slot, project, scripts, stamp, args, env, on_line=None, stop_flag=None):
    """TcPrepare args on slot's server (started, or restarted, as needed). Caller holds the slot. Returns the
    output (the server's start-up lines too when this request started it). A server that has to start first waits
    for a machine-wide Lease (core/ghidra_broker), kept for its whole life, unless the thread holds a token itself
    (it then counts the JVM); asked for outside _LOCK, which a token holder may need. A server that is not current
    is closed before that wait, so its own lease never stands in the way of its successor's."""
    s = settings(cfg)
    key = key_of(project, scripts, stamp, env, "1" if (cfg or {}).get("serve_keep_decompiler") else
                 (os.environ if env is None else env).get("DP_SERVE_DECOMP"))
    t0, _waited.s = time.monotonic(), 0.0  # the start gate's wait and the Lease's are queue, not this function's work
    lease, turn, gate = None, None, ghidra_bundle.warm_gate(s, key)
    try:
        while True:
            with _LOCK:
                srv = _servers.get(slot)
                if srv is not None and not _current(srv, key, s):
                    _servers.pop(slot).close(_stale(srv, key, s))
                    srv = None
                if srv is not None:
                    srv.busy += 1
                    fresh = False
                    break
                ok = lease is not None or ghidra_broker.holding() or not ghidra_broker.on(cfg)
                if ok and turn is not None:
                    srv = _servers[slot] = Server(cfg, slot, project, scripts, key, env, lease)
                    lease, fresh = None, True
                    srv.busy += 1
                    _start_reaper(s)
                    break
            if ok:  # outside _LOCK: a script bundle another Ghidra is building for the first time is waited for
                turn = ghidra_bundle.first_build(cfg, [scripts, SERVE_DIR])
            else:
                lease = ghidra_broker.lease(cfg, ghidra_broker.current_prio(), f"server slot {slot}", stop_flag)
                _waited.s = time.monotonic() - t0
    except BaseException:
        ghidra_bundle.open_gate(gate, False, turn)
        raise
    finally:
        if lease is not None:  # not handed to a server (an error before it started)
            lease.release()
    if on_lease is not None:  # this slot waits for no token now (core/ghidra.slot's cold-slot gate)
        on_lease(slot)
    return _run(srv, fresh, args, kill_timeout(cfg), on_line, stop_flag, gate, turn)


def _run(srv, fresh, args, timeout, on_line, stop_flag, gate=None, turn=None):
    out = []
    try:
        if fresh:
            srv.ready(start_timeout(srv.cfg, timeout), on_line, stop_flag, out)  # the request keeps its own limit
            STARTS.append(time.monotonic())
            if placed := core_placement.place(srv.cfg, srv.slot, srv.proc):  # "ghidra_core_placement"; in no stamp
                out.append(f"core_placement: {placed}\n")
        ghidra_bundle.open_gate(gate, True, turn)  # its bundle is built: the other servers may start together
        out += srv.request(args, timeout, on_line, stop_flag)
    except BaseException as e:
        ghidra_bundle.open_gate(gate, False, turn)
        if srv.kept:  # a soft time-out: the request failed, its JVM answered clean and is kept (core/ghidra_soft.py)
            raise
        stop(srv.slot, wait=0, reason=("start" if srv.n == 0 else "request") + " failed: "
             + (str(e) or repr(e)).splitlines()[0][:160])
        raise  # a failed, timed-out or stopped request: its server's process tree is killed now
    finally:
        with _LOCK:
            srv.busy -= 1
            srv.used = time.monotonic()
    give_back(srv.slot)  # another waiter's turn: between requests, never during one
    return "".join(out)


def waited():
    """Seconds the calling thread's last run() waited for a Lease (prepare_timing: kept apart from the work)."""
    return getattr(_waited, "s", 0.0)


def give_back(slot):
    """Close slot's server, giving its Lease back, when it serves no request and the lease is contested
    (core/ghidra_broker.Lease.contested). The slot may be reserved: its holder's next request waits for a lease of
    its own (run). True when closed."""
    with _LOCK:
        srv = _servers.get(slot)
        if srv is None or srv.busy or srv.lease is None:
            return False
        st = srv.settings
        if not srv.lease.contested(time.monotonic() - srv.used, float(st["lease_s"]), float(st["yield_idle_s"]),
                                   turn_s=float(st["turn_s"])):
            return False
        _servers.pop(slot)
    srv.close(f"lease contested (idle {time.monotonic() - srv.used:.1f} s)")
    return True


def up(slot):
    """Whether slot's server runs (core/ghidra_broker: a request to it starts no JVM)."""
    with _LOCK:
        srv = _servers.get(slot)
        return bool(srv and srv.alive())


def stop(slot, wait=30, reason="stop (slot copy refresh or whole-program run)"):
    with _LOCK:
        srv = _servers.pop(slot, None)
    if srv:
        srv.close(reason, wait)


def stop_all(reason="stop_all (scripts sync or whole-program run)"):
    with _LOCK:
        for slot in list(_servers):
            stop(slot, reason=reason)


def _start_reaper(s):
    if _reaper:
        return

    def reap():
        while True:
            time.sleep(1)
            st = settings({"ghidra_serve": s})
            idle = float(st["idle_s"])
            now = time.monotonic()
            with _LOCK:
                old = [k for k, v in _servers.items() if not v.busy and now - v.used > idle]
                rest = [k for k in _servers if k not in old]
            for k in old:
                _close_if_idle(k, idle)
            for k in rest:
                give_back(k)

    t = threading.Thread(target=reap, daemon=True, name="ghidra-serve-reaper")
    _reaper.append(t)
    t.start()


def _close_if_idle(slot, idle):
    """Only a server no request is using (busy, under _LOCK, covers callers that hold no slot: regress, probes);
    the slot is taken too, so a job holding it (ghidra.slot) keeps its server."""
    from . import ghidra
    if not ghidra.try_slot(slot):
        return
    try:
        with _LOCK:
            srv = _servers.get(slot)
            if not srv or srv.busy or time.monotonic() - srv.used <= idle:
                return
            _servers.pop(slot)
        srv.close(f"idle {idle:g} s")
    finally:
        ghidra.release_slot(slot)


atexit.register(stop_all, "end of run (process exit)")
