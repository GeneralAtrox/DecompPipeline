"""prepare_watch.py: a served prepare run that has not started says where it is, and one that never starts fails.

PenPen, 2026-12-05 (laptop2, a fresh workspace, 10 and 20 slots): tools/prepare_list.py --serve ran its whole 640 s
bound at one core with no Ghidra server and not one line in its log. Every prepare thread was running the same
once-per-workspace analysis (core/sz_entry.entry_modes, since made once a process). Nothing bounded or explained the
time before the first server: core/ghidra_server.start_timeout bounds a server only from its JVM's start, and the
machine-wide queue's wait (core/ghidra_broker) has no limit.

start() runs a daemon thread in the prepare process until the run has STARTED: a served Ghidra is ready
(core/ghidra_server.STARTS) or one function's prepare has ended (the on_row it wraps).
  every WARN_S s  one block on stderr, "prepare still starting after N s: here is where": where the threads are
                  (each one's innermost kit frame, counted), the machine-wide queue (HOLD, tickets, tokens, RAM), the
                  process's children, then every thread's stack (faulthandler).
  at FAIL_S s     the same block headed "prepare failed to start"; every function without a row gets the row
                  "error / not tried: PrepareNotStarted: <why>" (run-wide: tools/prepare_halt.NOT_OWN, so nothing is
                  refused or given up and tools/wave_game.py stops the pass); its servers are closed and its queue
                  files removed; exit 1. Not while a HOLD stands in the queue's folder (a wait someone asked for:
                  the re-stamp wave's): it keeps saying so.
Environment, for a developer: DP_PREPARE_WARN_S and DP_PREPARE_FAIL_S (seconds; 0 turns that part off). No config key
(the judge stamp hashes the whole config). It reports and stops; it changes nothing a prepare makes, and is in no stamp.

Nearest existing: tools/prepare_halt.py - it names a run-wide stop once an exception was raised; a run that raises
nothing and starts nothing had no voice. core/ghidra_server.start_timeout - one server's start, from its JVM on.
"""
import collections
import faulthandler
import os
import pathlib
import sys
import threading
import time
import traceback

TOOL = pathlib.Path(__file__).resolve().parents[1]
WARN_S, FAIL_S = 120, 900
ERROR = "PrepareNotStarted"


def _seconds(name, default):
    try:
        return max(0, int(os.environ.get(name, default)))
    except ValueError:
        return default


def where(skip=()):
    """[(count, "file:line function (from file function)")], most threads first: each thread's innermost frame in
    the kit, and the nearest frame of another kit file under it. Threads with no kit frame are left out."""
    seen = collections.Counter()
    for tid, frame in sys._current_frames().items():
        if tid in skip:
            continue
        kit = [s for s in traceback.extract_stack(frame) if pathlib.Path(s.filename).is_relative_to(TOOL)]
        if not kit:
            continue
        top = kit[-1]
        via = next((s for s in reversed(kit) if s.filename != top.filename), None)
        rel = lambda s: pathlib.Path(s.filename).relative_to(TOOL).as_posix()  # noqa: E731
        seen[f"{rel(top)}:{top.lineno} {top.name}" + (f" (from {rel(via)} {via.name})" if via else "")] += 1
    return [(n, line) for line, n in seen.most_common()]


def queue_line(cfg):
    """(the machine-wide queue in one line, whether a HOLD stands there, this process's tickets waiting)."""
    from core import admit, ghidra_broker as gb
    b, d = gb.settings(cfg)
    if int(b["slots"]) <= 0:
        return "the machine-wide Ghidra queue is off", False, 0
    holds, tickets = gb.state(d)
    b_mb = float(b["worker_mb"])
    mine = lambda names: sum(f"_{os.getpid()}_" in n for n in names)  # noqa: E731
    hold, s = gb.held(d), admit.read(d)
    return (f"queue {d}: {'a HOLD stands; ' if hold else ''}{len(tickets)} waiting ({mine(tickets)} this run's), "
            f"{len(holds)} token(s) held ({mine(holds)} this run's)"
            + (", " + admit.waiting_line(s) if tickets and s.get("free_mb") is not None and s["free_mb"] < b_mb else ""),
            hold, mine(tickets))


def children_line():
    try:
        import psutil
        kids = psutil.Process().children(recursive=True)
        names = collections.Counter(k.name() for k in kids)
    except Exception:  # noqa: BLE001  (no psutil, a child that ended while read)
        return "children: not readable"
    return "children: " + (", ".join(f"{n} x{c}" for n, c in names.most_common()) or "none")


class Watch:
    def __init__(self, cfg, addrs, on_row, make_row, out=None):
        self.cfg, self.addrs, self.sink, self.make_row = cfg, list(addrs), on_row, make_row
        self.out = out or sys.stderr
        self.rows, self.started, self.lock = set(), threading.Event(), threading.Lock()
        self.warn_s, self.fail_s = _seconds("DP_PREPARE_WARN_S", WARN_S), _seconds("DP_PREPARE_FAIL_S", FAIL_S)
        self.thread = threading.Thread(target=self._loop, daemon=True, name="prepare-watch")

    def on_row(self, r):
        with self.lock:
            self.rows.add(r["addr"])
        self.started.set()
        self.sink(r)

    def say(self, head, waited):
        """The block; returns (why in one line, whether a HOLD stands)."""
        places = where(skip=(threading.get_ident(),))
        queue, hold, waiting = queue_line(self.cfg)
        why = ("a HOLD stands in the machine-wide Ghidra queue" if hold else
               f"{waiting} thread(s) wait for a machine-wide Ghidra token" if waiting else
               (f"{places[0][0]} thread(s) in {places[0][1]}" if places else "no thread is in the kit's code"))
        lines = [f"prepare_list: {head} after {waited:.0f} s, no Ghidra server ready and no function done: {why}. "
                 "Here is where:"]
        lines += [f"  {n} thread(s) at {line}" for n, line in places] + [f"  {queue}", f"  {children_line()}"]
        print("\n".join(lines), file=self.out, flush=True)
        faulthandler.dump_traceback(file=self.out, all_threads=True)
        self.out.flush()
        return why, hold

    def _loop(self):
        from core import ghidra_server
        t0 = time.monotonic()
        nxt = self.warn_s
        while not self.started.wait(1.0) and not ghidra_server.STARTS:
            waited = time.monotonic() - t0
            if self.fail_s and waited >= self.fail_s:
                why, hold = self.say("prepare failed to start", waited)
                if not hold:
                    self.fail(f"{ERROR}: no Ghidra server ready and no function done after {waited:.0f} s: {why}")
                nxt = waited + (self.warn_s or WARN_S)  # held: said again later, never failed
            elif self.warn_s and waited >= nxt:
                self.say("prepare still starting", waited)
                nxt += self.warn_s

    def fail(self, msg):
        """The run ends here: rows for the functions without one, servers closed, queue files removed, exit 1."""
        import prepare_order
        from core import ghidra_broker as gb
        with self.lock:
            left = [a for a in self.addrs if a not in self.rows]
        for a in left:
            self.sink(self.make_row(a, "error", detail=f"not tried: {msg}"))
        print(f"stopping: the prepare run never started ({msg}); {len(left)} function(s) not tried", flush=True)
        prepare_order.stop_servers()
        b, d = gb.settings(self.cfg)
        if int(b["slots"]) > 0:
            holds, tickets = gb.state(d)
            for name in holds + tickets:
                if f"_{os.getpid()}_" in name:
                    gb._drop(d, name)
        sys.stdout.flush()
        os._exit(1)  # threads may be inside work that never returns: the exit must not wait for them


def start(cfg, addrs, on_row, make_row):
    """Watch a served prepare run of addrs; returns the on_row to use (it tells the watch a function ended)."""
    w = Watch(cfg, addrs, on_row, make_row)
    if w.warn_s or w.fail_s:
        w.thread.start()
    return w.on_row
