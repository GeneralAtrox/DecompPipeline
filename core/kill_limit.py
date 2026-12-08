"""One function's prepare limit on a machine that is filled on purpose: it counts the work a quiet machine would have done.

The limit (config "ghidra_kill_s", else "ghidra_timeout_s"; prepare_list --kill-s) was wall time alone. Since core/admit
leaves the CPU to the operating system, a pass keeps the machine full, and a full machine does less with each second.
Measured on MAGNUS, 2026-12-05 (12 logical cores; PenPen 8c132a54 and 8c1622e4, a served request each):
                                         wall s      CPU s (the worker's tree)   collection pauses s
  alone, 512 MB heap                     99, 104     113, 120                    1.2, 1.3
  alone, Ghidra's 2 GB heap              98, 103     111, 118                    1.1, 1.2
  beside a 300-function pass, 512 MB     224-271,    256-291,                    2.5-2.9,
  (8 workers, 9.3-9.9 cores busy)        298-301     318-326                     3.2-3.4
So the heap is not it (1% of the time in collections at either size), and the workers were not kept off the CPU either:
each had a logical core nearly all the time, alone and loaded. The same work took 2.3 to 2.9 times the CPU time, because
a logical core on a full machine is slower (its sibling thread is busy, the clock is lower, the caches are shared). At a
300 s wall limit 8c1622e4 was recorded as a timeout in two of three loaded tries and at 298 s in the third: a function
that needs 104 s.

The rule (Limit.spent): a prepare is stopped once its wall time has passed the limit AND its worker (the Ghidra process
tree: launcher, JVM, decompiler) has used the limit in quiet-machine seconds: its CPU time since the request began,
times the machine's pace over the request. Pace is how fast a fixed small piece of work runs now against the fastest
this machine has run it (_lap, read every PROBE_S s while a limit runs; the fastest is kept in pace.json in the
machine's folder, core/admit.machine_dir, so a process that starts on a full machine knows it). Whatever it used, a
prepare is stopped when its wall time passes WALL_X limits. So:
  a quiet machine   nothing changes: pace is 1 and a busy worker has used as much CPU as wall time (within POLL_S s);
  a full machine    a function gets nearer the work the limit stands for, never less than before. The pace comes from
                    a small loop and is rough: 0.85 at 2 workers (requests 1.7 times as long), 0.53 at 4 (2.1), 0.50
                    at 6 (2.4), 0.30 at 9 workers and 11.8 of 12 cores busy (2.9: 8c1622e4 finished at 314 s under a
                    300 s limit, 150 of 150 prepared). At 0.30 the scaled CPU time cannot reach the limit before
                    WALL_X limits of wall time do, so on a full machine the rule is in practice 3 limits of wall time;
  a hung function   one that spins stops when its scaled CPU time passes the limit; one that waits on something that
                    never comes uses no CPU and stops at WALL_X limits: the bound that is always there.
Where the CPU time cannot be read (no psutil, the process gone, access refused) the wall limit decides alone, as before.
The limit decides only whether a prepare gets to finish, never what it makes: no harness byte and no oracle stamp reads
it (the oracle's own budget is counted in work: core/ghidra_server.kill_timeout).

Nearest existing: core/paths.py run_bounded and core/ghidra_server.py Server._until - the two wall deadlines that ask
this; core/ghidra_server.py is at its size cap, and paths.run_bounded bounds every other command by wall time alone.
"""
import contextlib
import json
import os
import threading
import time

WALL_X = 3    # a prepare's wall time is never more than this many limits
POLL_S = 2    # past the wall limit the tree's CPU time is read this often
PROBE_S = 5   # the pace is read this often (three laps of a few ms each)
LAP_N = 400_000
FILE = "pace.json"
_p = {"lock": threading.Lock(), "on": False, "best": None, "pace": 1.0, "quiet": 0.0, "at": 0.0}


TREE_S = 30  # a worker's process list is taken again after this long (Limit's start reading)
_trees = {}  # root pid -> (when listed, [psutil.Process]): Limit's start reading, one per server and TREE_S


def tree_cpu(pid, keep=None, listed=False):
    """CPU seconds (user + system) of pid and its live descendants; None when it cannot be read. keep(process): only
    those it passes count. listed: the descendants as listed in the last TREE_S s, not a new listing (a listing reads
    every process on the machine: 11 ms a request on the main laptop, 2026-12-07); Limit then counts at its polls only
    those listed or started since (a long-lived one started in between is left out: the limit is longer, never shorter)."""
    try:
        import psutil
        procs = _listed(pid) if listed else None
        if procs is None:
            root = psutil.Process(pid)
            procs = [root] + root.children(recursive=True)
        total = 0.0
        for p in procs:
            try:
                if keep is None or keep(p):
                    t = p.cpu_times()
                    total += t.user + t.system
            except psutil.Error:  # ended while read
                pass
        return total
    except Exception:  # noqa: BLE001  (no psutil, the process gone, access refused: the wall limit decides)
        return None


def _listed(pid):
    import psutil
    now = time.monotonic()
    got = _trees.get(pid)
    if got is None or now - got[0] > TREE_S or not got[1][0].is_running():
        for k in [k for k, v in list(_trees.items()) if now - v[0] > 10 * TREE_S]:  # list(): other slot threads insert
            _trees.pop(k, None)
        root = psutil.Process(pid)
        got = _trees[pid] = (now, [root] + root.children(recursive=True))
    return got[1]


def _lap():
    """Seconds a fixed piece of work takes on the core this thread is given now: the least of three."""
    best = None
    for _ in range(3):
        t = time.perf_counter()
        sum(range(LAP_N))
        d = time.perf_counter() - t
        best = d if best is None or d < best else best
    return best


def _file():
    from . import admit  # not at import: core/paths imports this module
    return admit.machine_dir() / FILE


def _probe():
    """The pace thread: one per process, started by the first Limit. Never raises."""
    with contextlib.suppress(Exception):
        _p["best"] = float(json.loads(_file().read_text(encoding="utf-8"))["lap_s"]) or None
    while True:
        lap, now = _lap(), time.monotonic()
        with _p["lock"]:
            _p["quiet"] += _p["pace"] * (now - _p["at"])
            new = _p["best"] is None or lap < _p["best"] * 0.98
            if new or lap < _p["best"]:
                _p["best"] = lap
            _p["pace"], _p["at"] = min(1.0, _p["best"] / lap), now
        if new:  # the fastest this machine has run it: for the processes that start when it is full
            with contextlib.suppress(Exception):
                f = _file()
                f.parent.mkdir(parents=True, exist_ok=True)
                tmp = f.with_name(f"{FILE}.{os.getpid()}.tmp")
                tmp.write_text(json.dumps({"lap_s": lap, "at": round(time.time())}), encoding="utf-8")
                os.replace(tmp, f)
        time.sleep(PROBE_S)


def quiet_now():
    """Quiet-machine seconds since this process's pace thread started (it is started here when it is not running)."""
    with _p["lock"]:
        now = time.monotonic()
        if not _p["on"]:
            _p["on"], _p["at"] = True, now
            threading.Thread(target=_probe, daemon=True, name="kill-limit-pace").start()
        return _p["quiet"] + _p["pace"] * (now - _p["at"])


class Limit:
    """One request's limit of secs seconds on the worker whose process tree starts at pid. fresh: the tree was started
    for this request, so all of its CPU time is the request's; else what it had used before now is taken off."""

    def __init__(self, pid, secs, fresh=False):
        self.pid, self.secs, self.t0, self.q0 = pid, float(secs), time.monotonic(), quiet_now()
        self.wall0, self.base = time.time(), None
        self.cpu0 = 0.0 if fresh else tree_cpu(pid, keep=self._mark, listed=True)
        self.read, self.used = 0.0, None

    def _mark(self, p):  # the start reading: remembers which processes it counted
        self.base = set() if self.base is None else self.base
        self.base.add((p.pid, p.create_time()))
        return True

    def _counts(self, p):  # at a poll: those the start counted, and any started since
        return self.base is None or (p.pid, p.create_time()) in self.base or p.create_time() >= self.wall0 - 0.05

    def spent(self):
        """True when the request is to be stopped now (the rule above). Cheap until the wall limit has passed."""
        now = time.monotonic()
        wall = now - self.t0
        if wall <= self.secs:
            return False
        if self.cpu0 is None or wall > WALL_X * self.secs:
            return True
        if self.used is None or now - self.read >= POLL_S:
            cpu = tree_cpu(self.pid, keep=self._counts)
            if cpu is None:
                return True
            pace = min(1.0, max(0.0, (quiet_now() - self.q0) / wall))
            assert 0.0 <= pace <= 1.0, pace  # the pace only ever lengthens a limit
            self.read, self.used = now, (cpu - self.cpu0) * pace
        return self.used >= self.secs
