"""When a slot server's Lease (core/ghidra_broker) is contested: when it should close between requests and give its
token back. A warm server keeps serving while its process holds no more than its share of the machine's tokens; it
gives way only to a waiter that would otherwise wait unfairly.

Why: run 4 on the Linux server, 2026-12-07 (four Dreamcast games): Dynamite Cop's slot servers closed 3,980 times,
3,979 for "lease contested", 87% after a single request. The rule then closed a server whenever any other game's
ticket had waited lease_s (30 s). Memory admits fewer workers than the games' pools ask for, so some ticket always
waited 30 s, and every game handed its turns round: nearly every function paid a full JVM start (three LaunchSupport
javas and the Ghidra start, 5-8 s) and no game gained a worker by it.

The rule (contested is True when any line holds; tickets other than the lease's own):
  idle      the lease is "idle" priority and a higher priority waits (as an idle token's holder gives way, _wait);
  unused    another process's ticket (or this one's own non-server ticket) waits and the server has had no request for
            idle_s seconds: an idle JVM holds a token someone needs;
  own       a ticket of this process that is not one of its own slot servers (its master prepare) has waited lease_s;
  share     another process's ticket has waited lease_s, and this process holds two or more tokens more than that one
            (it is over its share: closing moves one token across, until the two are within one);
  turn      another process's ticket has waited turn_s (ghidra_serve "turn_s", 5 s), that process holds no token, and
            this one holds the most of any: fewer tokens than games, so the largest holder gives a turn (no game
            starves). Run 4: a new game's first prepares waited 331-499 s for a token; lease_s (30 s) was its floor.
Each waiting ticket is answered by one close at a time on the machine (ANSWER_S): the servers' reaper ticks read the
same listing, and several idle servers closed for the one waiter, each a JVM start elsewhere (2026-12-07, ghidra64).
Across processes too (ANSWERED, under the broker lock): N games tied for the most tokens each closed one warm JVM
for the same waiter by the turn line (review round 2, K3).
This process's own slot servers waiting (its pool is as wide as the cores, memory admits fewer) never contest a lease:
closing one of its JVMs to start another of its own gains nothing.

The queue order matches (ghidra_broker.queue_key): within a priority, a ticket of a process holding fewer tokens goes
first, so a token given back reaches the game that is short of them, not the giver's own older ticket. A priority ages
as one (by its oldest ticket): with each ticket aged on its own, a game's tickets waiting since the start had aged a
priority class above a later game's, and took every token given back (MAGNUS, 2026-12-07: 104 functions to 8).

Scheduling only: which prepare runs where and when; nothing a prepare, the oracle or the judge computes reads it.

Nearest existing: core/ghidra_broker.py - Lease and the queue live there, but it is over its size cap and may only shrink;
core/admit.lease_kept (the own-pool exemption) is folded in here.
"""
import collections
import json
import os
import threading
import time

from . import filelock


def held_by_pid(holds):
    """{pid: tokens held} from hold names ("<prio>_<time ns>_<pid>_<thread>")."""
    return collections.Counter(int(h.split("_")[2]) for h in holds)


_SNAP_S, ANSWER_S, ANSWERED = 1.0, 10.0, "answered.json"  # the folder's listing is read at most once a second per process; a waiter answered once
_snap = {"d": None, "gen": None, "at": 0.0, "waiting": (), "holds": ()}  # this process's last listing (snapshot())
_labels, _answered, _lk = {}, {}, threading.Lock()  # a ticket's label (fixed); a ticket a close of ours already answered


def snapshot(d, now=None):
    """(waiting ticket names, hold names) of folder d, read again when the folder's change mark moved or after
    _SNAP_S s: every slot server's reaper tick asked the folder itself, two listings per server a second."""
    from . import broker_wait
    now = time.monotonic() if now is None else now
    with _lk:
        g = broker_wait.mark(d)
        if _snap["d"] != str(d) or _snap["gen"] != g or now - _snap["at"] >= _SNAP_S or not g:
            _snap.update(d=str(d), gen=g, at=now, waiting=tuple(p.stem[2:] for p in d.glob("t_*.json")),
                         holds=tuple(p.stem[2:] for p in d.glob("h_*.json")))
        return _snap["waiting"], _snap["holds"]


def _own_server(d, name):
    """Whether ticket `name` is one of this process's slot servers waiting (its label "server slot ...")."""
    if name not in _labels:
        try:
            _labels[name] = str(json.loads((d / f"t_{name}.json").read_text(encoding="utf-8")).get("label"))
        except (OSError, ValueError, AttributeError):
            return True  # granted or gone while read: it waits no more
        if len(_labels) > 4096:
            _labels.clear()
    return _labels.get(name, "").startswith("server slot")


def _answer(d, n, mono):
    """Mark waiter n as answered by a close; False when a close of any process answered it within ANSWER_S s (its
    token is on its way: closing a second server for it would only start one more JVM somewhere). The machine's marks
    are folder d's ANSWERED ({waiter: wall time}, pruned to the last ANSWER_S s), read and written under its lock."""
    with _lk:
        if mono - _answered.get(n, -ANSWER_S) < ANSWER_S:
            return False
        if len(_answered) > 4096:
            _answered.clear()
        now, p = time.time(), d / ANSWERED
        try:
            with filelock.locked(d / "broker"):
                try:
                    marks = json.loads(p.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    marks = {}
                marks = {k: t for k, t in marks.items() if isinstance(t, (int, float)) and 0 <= now - t < ANSWER_S}
                if n in marks:
                    _answered[n] = mono - (now - marks[n])
                    return False
                marks[n] = now
                p.write_text(json.dumps(marks), encoding="utf-8")
        except Exception:  # noqa: BLE001  (lock time-out, a full disk: this process's own mark still holds)
            pass
        _answered[n] = mono
        return True


def contested(d, name, idle_for, lease_s, idle_s, yields, now=None, turn_s=None):
    """Whether the lease `name` in broker folder d should close between requests (the rule above). yields: the
    priority from which a holder gives way to any higher one (ghidra_broker.YIELDS). turn_s: the wait after which a
    process holding no token gets a turn (default lease_s). Each waiter is answered by one close at a time."""
    now = time.time() if now is None else now
    mono, turn_s = time.monotonic(), lease_s if turn_s is None else turn_s
    names, holds = snapshot(d)
    waiting = [n for n in names if n != name]
    if not waiting:
        return False
    if int(name[0]) >= yields and any(int(n[0]) < yields for n in waiting):
        return True
    me = os.getpid()
    held = held_by_pid(holds)
    mine, most = held[me], max(held.values(), default=0)
    for n in sorted(waiting, key=lambda x: x.split("_")[1]):
        parts = n.split("_")
        q, age = int(parts[2]), now - int(parts[1]) / 1e9
        if idle_for >= idle_s and not (q == me and _own_server(d, n)):
            if _answer(d, n, mono):
                return True
            continue
        if q == me:
            if age >= lease_s and not _own_server(d, n) and _answer(d, n, mono):
                return True
            continue
        if ((age >= lease_s and mine > held[q] + 1) or (age >= turn_s and held[q] == 0 and mine >= most))                 and _answer(d, n, mono):
            return True
    return False
