"""prepare_order.py: the order tools/prepare_list.py starts its functions in (config "ghidra_prepare_order").

Modes (mode(cfg); the old boolean "ghidra_prepare_longest_first" is read only when "ghidra_prepare_order" is absent:
true is "longest", false "fifo"). In every mode callees still start first (a caller prepared before a callee of the
same list goes stale when the callee lands: prepare_list's docstring); the mode only picks which free function starts.
- "fifo": the order before 2026-11-30 exactly, first in first out.
- "longest": the functions with a recorded prepare time (state/prepare_timing.jsonl, their last ok record's
  phases.total) start longest first, after those without one, which keep today's order.
- "critical": by bottom level in the list's caller graph: a function's recorded cost plus the longest chain of
  recorded costs of the callers waiting on it (callers without a record count the list's median recorded cost), so a
  short callee that gates a long caller starts in the first wave. PenPen, 120 re-prepared functions (2026-11-30,
  .work/checklist-1129/q1-measured.md): under "longest" the 1.0 s callee of the last finisher (about 28 s) started
  at 81 s and its caller ended the run; ties keep todo's order. With no records every rank is 0: "fifo"'s order.
Measured 2026-11-30 on laptop2, that list, warm slots, 2 runs each (.work/checklist-1129/prep-crit-fix.md): makespan
fifo 130.6 / 131.2 s, critical 130.2 / 127.3, longest 129.1 / 127.8; tail 15 / 0.3 / 2 s; harnesses byte-equal. The
list sits at its balanced bound, so the default stays "longest" (both runs under every fifo run); "critical"
closes the tail but runs the long ones together, which raised summed seconds by 10 to 25 s.
"longest" history: the longest prepare then starts early instead of being the drain tail. PenPen, 180
re-prepared functions (2026-11-29, .work/checklist-1129/rawc-rows2-measured.md): rank correlation 0.891 between a
function's previous and latest time (bytes: 0.552); replayed at 5 and 8 slots, the order saves 9 to 13% of the list's
wall, within 6 s of the best possible.
No records at all (a fresh game's first pass; costs()): the order is by a predicted cost from the catalog,
predicted(), heaviest first (longest-processing-time), where it was first in first out. The same modes then run on
that cost: instructions x (1 + 2 x loops, at most 4) + 10 x callees. Rank correlation 0.66 with Toy Commander's 2734
recorded prepares (instructions alone 0.59). Order only: never what a prepare makes or judges. A list with any record
keeps the order above.
Checked, loudly (RuntimeError): the reordered list is a permutation of today's (same set, same count), and no function
starts before the callees it waits on, except the one a call cycle starts.

Kill limits (kill_limits): a function whose last recorded prepare (ok or killed) took t s is killed at
max(the run's limit, KILL_SCALE x t), at most KILL_CAP_S (never under the run's own limit); config "ghidra_kill_scale"
(0: off, every function at the run's fixed limit as before) and "ghidra_kill_cap_s". A function killed at S has a
record of about S s, so its next try runs at KILL_SCALE x S (the kill limit is in a refusal's key, so it is tried
again), up to the cap, where it stays refused: a hung function still dies. The limit decides only whether a prepare
gets to finish, never what it makes (core/ghidra_server.kill_timeout). PenPen, 640 and 517 functions on a loaded
laptop2 (2026-11-30, .work/checklist-1129/prepare-straggler.md): functions recorded at 29-57 s were killed at 60 s
after doing most of their work, 12% and 26% of the runs' slot-seconds, and each forced a later re-prepare.
stop_servers: the run's served JVMs are closed together at its end (atexit's core/ghidra_server.stop_all closes them
one after another: 3.3 s of a 230 s run at 5 slots).

Nearest existing: tools/prepare_list.py - this is its scheduling, split off to keep that file under the 400-line cap;
tools/AutoOnboard/onboard_estimate.timings reads the records (reused here), for an estimate, not an order.
"""
import heapq
import itertools
import json
import math
import pathlib
import sys
import threading

TOOL = pathlib.Path(__file__).resolve().parents[1]


class Predicted(dict):
    """{addr: catalog-predicted cost}: marks costs() that are not recorded seconds."""


def predicted(cat, addrs):
    """{addr: unitless cost} from catalog entries (cat: {addr: entry}); an addr not in cat costs 0."""
    out = {}
    for a in addrs:
        f = cat.get(a) or {}
        out[a] = int(f.get("insns") or 0) * (1 + 2 * min(int(f.get("loops") or 0), 4)) + 10 * int(f.get("callees") or 0)
    return Predicted(out)


def costs(cat, addrs):
    """The recorded prepare seconds of addrs; with no record at all, predicted(cat, addrs)."""
    return recorded_costs(addrs) or predicted(cat, addrs)


def recorded_costs(addrs):
    """{addr: seconds} of each listed function's last ok recorded prepare in the current project."""
    from core import paths
    sys.path.insert(0, str(TOOL / "tools" / "AutoOnboard"))
    import onboard_estimate
    return {a: t for a, t in onboard_estimate.timings(paths.STATE.parent, set(addrs), 0).items() if t}


KILL_SCALE, KILL_CAP_S = 2.5, 300  # config "ghidra_kill_scale" / "ghidra_kill_cap_s" when set


def last_totals(addrs):
    """{addr: phases.total} of each listed function's newest prepare record, ok or not (a kill's is its limit)."""
    from core import paths
    out = {}
    for name in ("prepare_timing.jsonl.1", "prepare_timing.jsonl"):  # older first: the newest record wins
        try:
            lines = (paths.STATE / name).read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            t = (r.get("phases") or {}).get("total") if isinstance(r, dict) else None
            if r.get("addr") in addrs and isinstance(t, (int, float)):
                out[r["addr"]] = float(t)
    return out


def kill_limits(cfg, addrs, slow=(), slow_s=0, log=print):
    """{addr: kill limit s} of the functions whose limit is not the run's (cfg's ghidra_kill_s, else
    ghidra_timeout_s): slow (prepare_list --kill-s-slow) at slow_s, and those a record raises (module docstring)."""
    from core.ghidra_server import kill_timeout
    base = kill_timeout(cfg)
    scale = float(cfg.get("ghidra_kill_scale", KILL_SCALE) or 0)
    cap = max(int(cfg.get("ghidra_kill_cap_s") or KILL_CAP_S), base, slow_s or 0)
    rec = last_totals(set(addrs)) if scale > 0 else {}
    out = {}
    for a in addrs:
        own = slow_s if a in slow and slow_s else base
        lim = max(own, min(cap, math.ceil(scale * rec[a]))) if a in rec else own
        assert own <= lim <= cap, f"kill limit {lim} of {a} outside {own}..{cap}"
        if lim != base:
            out[a] = lim
    if slow and slow_s:
        log(f"{len(slow)} of {len(addrs)} function(s) of the slow class (a loop): killed at {slow_s} s")
    raised = [a for a in out if out[a] != (slow_s if a in slow else base)]
    if raised:
        log(f"{len(raised)} function(s) killed at {scale:g} x their last recorded prepare (over the run's {base} s, "
            f"at most {cap} s): {min(out[a] for a in raised)}..{max(out[a] for a in raised)} s")
    return out


def stop_servers():
    """Close this process's served Ghidras together (each core/ghidra_server.stop in its own thread)."""
    from core import ghidra_server
    with ghidra_server._LOCK:
        slots = list(ghidra_server._servers)
    ts = [threading.Thread(target=ghidra_server.stop, args=(s, 30, "end of prepare_list run"), daemon=True)
          for s in slots]
    for t in ts:
        t.start()
    for t in ts:
        t.join(60)


MODES = ("fifo", "longest", "critical")


def mode(cfg):
    """The configured mode: "ghidra_prepare_order", else the alias "ghidra_prepare_longest_first" (true: longest)."""
    m = cfg.get("ghidra_prepare_order")
    if m is None:
        m = "longest" if cfg.get("ghidra_prepare_longest_first") else "fifo"
    if m not in MODES:
        raise RuntimeError(f"config ghidra_prepare_order: {m!r} is not one of {' / '.join(MODES)}")
    return m


def critical(todo, cost, wait):
    """todo by bottom level, highest first (ties in todo's order): own cost plus the longest chain of the callers
    waiting on it (wait: {addr: callees it waits on}). Unrecorded: the median recorded cost (0 with no records). A
    call cycle is cut where the walk meets a function already on its path. Returns (order, {addr: level})."""
    known = sorted(cost[a] for a in todo if a in cost)
    dflt = known[len(known) // 2] if known else 0.0
    users = {a: [] for a in todo}
    for u in todo:
        for c in wait.get(u, ()):
            if c in users:
                users[c].append(u)
    level, onpath = {}, set()

    def up(a):  # iterative: a long caller chain must not hit the recursion limit
        stack = [(a, iter(users[a]))]
        onpath.add(a)
        while stack:
            x, it = stack[-1]
            nxt = next((u for u in it if u not in level and u not in onpath), None)
            if nxt is not None:
                onpath.add(nxt)
                stack.append((nxt, iter(users[nxt])))
                continue
            stack.pop()
            onpath.discard(x)
            level[x] = cost.get(x, dflt) + max((level.get(u, 0.0) for u in users[x]), default=0.0)

    for a in todo:
        if a not in level:
            up(a)
    got = sorted(todo, key=lambda a: -level[a])
    check(todo, got)
    return got, level


def check(todo, got):
    if len(got) != len(todo) or set(got) != set(todo):
        raise RuntimeError(f"prepare order: not a permutation of the list ({len(got)} for {len(todo)})")


def by_cost(todo, cost):
    """todo with the recorded ones longest first (ties in todo's order) after the unrecorded ones (todo's order)."""
    got = [a for a in todo if a not in cost] + sorted((a for a in todo if a in cost), key=lambda a: -cost[a])
    check(todo, got)
    return got



def slow_last(todo, last, log=print):
    """todo with the functions in last (prepare_list --kill-s-slow's slow class) moved after the rest, each part in its
    order. "longest" ranked them first: their predicted cost weighs a loop up to 9x, so Tech Romancer's streamed pass on
    laptop2 (2026-12-02, "order: 7028 of 7028 by predicted cost, longest first") spent most slot time on 300 s loop
    prepares, while wave_game meant them last in the pass (its barrier path, the Main laptop's, does put them last)."""
    if not last:
        return todo
    got = [a for a in todo if a not in last] + [a for a in todo if a in last]
    check(todo, got)
    log(f"order: the slow class, {sum(1 for a in todo if a in last)} function(s), after the rest")
    return got

class Ready:
    """The functions free to start. by_rank false: first in first out (today's deque); true: by their place in todo
    (by_cost's order), so a caller freed late still starts by its cost. wait: {addr: callees it waits on} (copied)."""

    def __init__(self, todo, wait, by_rank):
        self.rank, self.by_rank = {a: i for i, a in enumerate(todo)}, by_rank
        self.need, self.cycle = {a: set(cs) for a, cs in wait.items()}, set()
        self.seq, self.heap = itertools.count(), []

    def __len__(self):
        return len(self.heap)

    def addrs(self):
        return [e[2] for e in self.heap]

    def push(self, a, rerun=False, cycle=False):
        if cycle:  # a call cycle waits on itself: its first starts before its callees
            self.cycle.add(a)
        s = next(self.seq)
        heapq.heappush(self.heap, (self.rank[a] if self.by_rank else s, s, a, rerun))

    def pop(self, first):
        """(addr, rerun) to start next; first: the functions whose first prepare has ended."""
        _, _, a, rerun = heapq.heappop(self.heap)
        if not rerun and a not in self.cycle and not self.need[a] <= first:
            raise RuntimeError(f"prepare order: {a} started before its callees {sorted(self.need[a] - first)}")
        return a, rerun
