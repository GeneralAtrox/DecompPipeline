"""Waiting for a machine-wide Ghidra token (core/ghidra_broker): one loop per process and broker folder, woken on change.

Why: each waiting slot thread polled the broker folder every 0.25 s under its one cross-process lock (reap the dead,
glob the tickets, sort them), however little changed. The time account of 2026-12-07 (.work/linuxproof/TIME_ACCOUNT.md):
on MAGNUS, 3 games, prepare_list.py used about 0.3 core per game whatever the work rate, about 490 of its 609 CPU-s
in that wait; the bench (16 to 512 waiters) saturated one core from 256 waiters and slowed each poll 4.5 times. A
64-core server runs about 6-27 games with pools 64 wide: 300 and more waiters.

How:
- A process's waiters register here and block on an event; one thread per folder does the locked pass for all of
  them. It runs a pass when the folder's change mark (the file "gen", stamped under the lock at every ticket, hold
  or reap change by this module and ghidra_broker._drop) moves, when a waiter registers, at least every FULL_S s
  (a change by a kit without the mark, aging, a HOLD), and every `poll` s while one of its tickets heads the queue
  (memory admission is asked there, as before). Between passes it reads only the mark, every CHECK_S s.
- A process files at most TICKETS tickets per priority for its slot servers (labels "server slot ..."; config
  ghidra_broker "tickets"); its other server waiters wait here, in age order, filing as earlier ones are granted. A
  ticket keeps the name it was made with, so its age and place are unchanged. Other waiters (a master prepare, a
  census, a tool) always file at once, as the share rule reads them (core/lease_share "own").
- Dead processes' files are reaped every REAP_S s, not on every poll.
Grant order, the HOLD, the idle priority's yield and memory admission (ghidra_broker.cap) are the old ones. The queue is
re-sorted after each grant of a pass with the new hold counts: sorted once, a game took a run of grants (all 4 at
once) while another holding none waited (review round 2, K2).
Scheduling only: which prepare runs when; nothing a prepare, the oracle or the judge computes reads it.

Nearest existing: core/ghidra_broker.py - the queue itself; it is over its size cap and may only shrink, so the wait
moved here.
"""
import collections
import json
import os
import sys
import threading
import time

from . import filelock, lease_share

GEN, TICKETS, FULL_S, REAP_S, CHECK_S = "gen", 4, 1.0, 5.0, 0.05
_folders, _fl = {}, threading.Lock()


def bump(d):
    """Stamp folder d's change mark (call under the folder's lock)."""
    try:
        os.utime(d / GEN, ns=(time.time_ns(), time.time_ns()))
    except FileNotFoundError:
        (d / GEN).touch()
    except OSError:
        pass


def mark(d):
    """The change mark's stamp (0 when there is none)."""
    try:
        return os.stat(d / GEN).st_mtime_ns
    except OSError:
        return 0


class _W:
    def __init__(self, name, prio):
        self.name, self.prio, self.filed, self.done, self.stop = name, prio, False, threading.Event(), None
        self.server = str(prio[1]).startswith("server slot")
        self.body = json.dumps({"label": prio[1], "prio": prio[0], "since": time.time()})


class _Folder:
    def __init__(self, d):
        self.d, self.b, self.poll, self.w = d, {}, 0.25, {}
        self.lock, self.kick, self.thread = threading.Lock(), threading.Event(), None
        self.head = self.noted = False
        self.full = self.reap = 0.0
        self.gen = None


def wait(b, d, name, prio, stop_flag, poll):
    """Wait until ticket `name` is granted (it becomes a hold); returns the seconds waited. On a stop the ticket is
    removed and RuntimeError raised (as ghidra_broker._wait did)."""
    from . import ghidra_broker as gb
    t0, w = time.monotonic(), _W(name, prio)
    w.stop = stop_flag
    with _fl:
        f = _folders.setdefault(str(d), _Folder(d))
        with f.lock:
            f.b, f.poll, f.w[name] = b, min(f.poll, poll) if f.w else poll, w
            if f.thread is None:
                f.thread = threading.Thread(target=_loop, args=(f,), daemon=True, name="ghidra-broker-wait")
                f.thread.start()
    f.kick.set()
    try:
        while not w.done.wait(5.0):  # the loop sets done on a grant or a stop (it reads the flags every CHECK_S s)
            pass
        if name in f.w or (stop_flag is not None and stop_flag.is_set() and not (d / f"h_{name}.json").exists()):
            raise RuntimeError("stopped while waiting for a machine-wide Ghidra token")
        return time.monotonic() - t0
    except BaseException:
        with f.lock:
            f.w.pop(name, None)
        gb._drop(d, name)
        raise


def _loop(f):
    while True:
        with _fl, f.lock:
            if not f.w:
                f.thread = None
                return
            for w in f.w.values():
                if w.stop is not None and w.stop.is_set():
                    w.done.set()  # stopped: its own thread removes its ticket and raises
        now = time.monotonic()
        kicked = f.kick.is_set()
        if kicked or mark(f.d) != f.gen or now - f.full >= (f.poll if f.head else FULL_S):
            f.kick.clear()
            try:
                _pass(f)
            except Exception as e:  # noqa: BLE001  (a lock time-out or a vanished file: the next pass tries again)
                print(f"ghidra_broker: wait pass failed ({type(e).__name__}: {e}); trying again", file=sys.stderr, flush=True)
                time.sleep(FULL_S)
        else:
            f.kick.wait(CHECK_S)


def _pass(f):
    """One locked pass for all of this process's waiters in folder f.d: reap, file or withdraw tickets, grant at the
    head while memory admits (ghidra_broker.cap), ask idle holders to give way."""
    from . import ghidra_broker as gb
    d, b = f.d, f.b
    procs = gb.processes() if f.head else ()  # the scan (tens of ms) only at the queue's head, unlocked
    found = gb.jvms(procs) if f.head else None
    with f.lock:
        ws = sorted(f.w.values(), key=lambda w: w.name.split("_")[1])
    changed, granted = False, []
    with filelock.locked(d / "broker"):
        now = time.monotonic()
        if now - f.reap >= REAP_S:
            f.reap, changed = now, bool(gb._reap(d))
        on_hold = gb.held(d)
        cap = int(b.get("tickets") or TICKETS)
        if on_hold:  # held: wait outside the queue (the ticket keeps its name, so its place)
            for w in ws:
                if w.filed:
                    (d / f"t_{w.name}.json").unlink(missing_ok=True)
                    w.filed, changed = False, True
        else:
            n = collections.Counter(w.prio[0] for w in ws if w.filed and w.server)
            for w in ws:
                if not w.filed and (not w.server or n[w.prio[0]] < cap):
                    (d / f"t_{w.name}.json").write_text(w.body, encoding="utf-8")
                    w.filed, changed = True, True
                    n[w.prio[0]] += w.server
        mine = {w.name: w for w in ws if w.filed}
        holds, tickets = gb.state(d, age_s=float(b["age_s"]))
        held, wall, oldest = lease_share.held_by_pid(holds), time.time(), {}
        for t in tickets:
            oldest[t[0]] = min(oldest.get(t[0], wall), gb._since(t))
        while found is not None and tickets and tickets[0] in mine:
            k = gb.cap(b, d, holds, found, procs)
            if not (k > 0 and gb.in_use(holds, found) < k):
                break
            name = tickets.pop(0)
            (d / f"t_{name}.json").replace(d / f"h_{name}.json")
            holds.append(name)
            granted.append(mine.pop(name))
            held[gb._pid(name)] += 1  # its game now holds one more: a game holding fewer goes first for the next
            tickets.sort(key=lambda t: gb.queue_key(t, wall, float(b["age_s"]), held, oldest))
            changed = True
        f.head = bool(tickets) and tickets[0] in mine
        if any(int(w.name[0]) < gb.YIELDS for w in mine.values()):  # a live waiter: idle holders give way
            for h in holds:
                if int(h[0]) >= gb.YIELDS:
                    (d / f"y_{h}.json").touch()
        if changed:
            bump(d)
        f.gen, f.full = mark(d), time.monotonic()
    with f.lock:
        for w in granted:
            f.w.pop(w.name, None)
            w.done.set()
    if granted or (f.head and found is None):
        f.kick.set()  # file the next waiters, or scan at once on becoming the head
    if on_hold and not f.noted:
        print(f"ghidra_broker: a HOLD in {d} stops this process ({gb.PASS_ENV} not its pass); waiting outside the "
              "queue", file=sys.stderr, flush=True)
    f.noted = on_hold
