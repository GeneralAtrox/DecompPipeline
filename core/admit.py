"""One limiter: real memory, machine-wide, at the moment a Ghidra worker or a judge job is about to start.

The user, 2026-12-05: "Why have 4 limiters when you can just let the computer decide?" and, to replacing the raise-by-one
design with a single memory limiter, "Yes change it". Before this a worker passed four: the plan's per-game share of the
machine (tools/machine_size), the machine's own worker limit raised one at a time every 90 s (core/autoscale), the broker's
percent lines (fill_below, stop_at) and, for a judge job, a job limit of its own. Measured on MAGNUS that day (12 cores,
15.9 GB, Dynamite Cop, 300 functions): 5.4 of 12 cores busy; 42% of what was missing was workers held at a limit that paper
memory kept down (each counted at the largest JVM ever seen) and 30% the limit's own ramp.

The rule:
  CPU     left to the operating system. A game's pools are as wide as the logical cores it may use (tools/machine_size.plan);
          there is no core buffer, no share per game, no settle timer and no turn-taking.
  memory  a worker or job starts only while real available memory (MemAvailable on Linux, under a cgroup's limit when there
          is one; available physical on Windows), less what is reserved, stays above the buffer. Reserved: the one about to
          start, and for every running worker what it may still grow to its size. Otherwise it waits, and the status line
          says "waiting for memory: A GB available, R GB reserved for workers to grow, K GB kept, N waiting". Nothing running
          is ever stopped.
  growth  a worker's headroom (its size less what it uses now) stays reserved for its whole life, so the buffer holds whatever
          the running workers do. Linux server, 2026-12-06 (16 vCPU, 30.8 GB, -Xmx512M, so 812 MB each): with four games the
          slot servers were closed after one or two requests each (lease contested) and sat at 460-540 MB; with two games left
          nothing contested them, 32 lived on and grew to about 840 MB each, and available memory fell from 15 GB to 3.8 GB
          (88% in use, 1.4 GB inside the 5.2 GB buffer) over five minutes with the JVM count flat at 32. The reservation had
          ended GROW_S (120 s) after each start (2026-12-05: "workers level off below full size"; they did only while they
          were being restarted). MemAvailable counts reclaimable page cache as available, so this was not cache.
  size    a Ghidra worker is its fixed Java heap (core/ghidra_env.heap_mb: target.json "ghidra_heap_mb", else Ghidra's own
          2 GB) plus overhead(): its ceiling, a known number, read for each running worker from its own -Xmx. A grown
          worker holds nothing more; a young one holds only its true remaining growth. overhead() is OVERHEAD_MB, or the
          highest of what 9 in 10 of OVER_MIN_N or more running workers were seen beyond their heap in the last
          OVER_WINDOW_S (OVER_FILE, re-read every OVER_EVERY_S while they stay there): it follows the real peaks both ways.
          It was raised for good on the largest single reading: run 4, 2026-12-07, one reading made it 1,113 MB (each
          worker reserved at 1.6 GB while most held 0.5; 22-24 waited with 15-21 GB available), and on the main laptop
          one at 02:45 made it 7,770 MB, so 23 of 24 slots waited a whole run. Ghidra's launcher javas, counted as 2 GB
          workers, are no longer workers. The Linux server, 2026-12-06, had
          Dreamcast workers (-Xmx512M) at 854 MB, 42 MB over the 812 the old 300 MB overhead gave, so 31 workers admitted
          under it would grow to 26.0 GB, 0.6 GB into the buffer (run 2's samples replayed: .work/run3faults/replay).
          A judge job is JOB_MB.
  jobs    a judge job is short (Dreamcast 1.4 s, Xbox 360 1.1 s on the server) and ends by itself, so it is admitted on real
          available memory less the buffer, the jobs just started, the workers admitted whose JVM is not up yet, and only
          what memory was seen to be taken in one job's life (look(): the faster of the workers' growth and the fall of
          available memory, MB a second, times this process's measured job length): not behind the whole of every
          worker's headroom, which arrives over minutes, if at all. Run 3 on the server, 2026-12-06: 13-17 GB was reserved
          for growth that mostly never came, each game's judge ran one job at a time (the floor below) beside 20-28
          workers, and judging fell from 113-168 functions a minute to 71 (Puzzle Quest 2: 770 prepared, 53 judged a
          minute). A worker still waits on the whole reservation: the jobs' own memory is in available memory when it asks,
          so memory taken by judging is never promised to a new worker.
  buffer  keep_mb(): max(1.5 GB, 17% of the machine): 2.7 GB of 16, 10.4 of 61.
  floor   with no Ghidra worker in use on the machine one is admitted, and a process with no judge job running starts
          one: with nothing running there is nothing whose end could free memory, and waiting would be for ever.
Ghidra workers queue first come first served across every game on the machine (core/ghidra_broker, which asks worker()
at its queue's head). Judge jobs ask job_gate() in their own process.

Measured: served Dreamcast workers hold 33-38 MB (Tech Romancer, 28 readings) to 111 MB (Dynamite Cop, 350 requests) of
live heap after a full collection (state/ghidra_serve_closes.log), yet at Ghidra's default 2 GB heap each grew to about
1.1 GB of working set (9 in 10 samples under 1,094 MB, largest 1,447 MB): garbage the collector had no reason to clear.
At a 512 MB heap (MAGNUS, Dynamite Cop, 300 functions, 7 workers at once) a worker with its decompile process held 621 MB
(median of each sample's largest), 745 MB at most: 233 MB beyond the heap, so OVERHEAD_MB is 300. No OutOfMemoryError, and
every verdict the same as at 2 GB.

Scheduling only: nothing here changes what a prepare, the translator, the oracle or the judge computes, and no oracle
stamp reads these settings.

Nearest existing: core/ghidra_broker.py - the machine-wide queue this answers; it is over its size cap (may only shrink),
so the limiter, its status line and the job gate live here. core/autoscale.py and core/ghidra_peak.py - the limits this
replaces; both are removed.
"""
import contextlib
import json
import os
import pathlib
import re
import threading
import time

from . import ghidra_env, machine_load

KEEP_MB_MIN, KEEP_SHARE = 1536, 0.17
OVERHEAD_MB = 350   # a worker beyond its heap, at least: the JVM's own memory and its decompile process (measured: 233 MB on
#                     MAGNUS, 342 on the Linux server at -Xmx512M); overhead() raises it to what this machine has measured
JOB_MB = 400        # one translate+judge job: translator Python, the compiler, the runner
GAME_MB = 1024      # one more game's own processes before any worker of its own is admitted (tools/GameMonitor/app/gm_scale)
JOB_GROW_S, JOB_POLL_S, FRESH_S, SAY_S = 5, 1, 30, 60
JOB_LIFE_S = 30     # a judge job's length until this process has measured its own (they take 1-2 s on the server)
GROW_MIN_S, GROW_MAX_S = 10, 300  # the window the workers' growth rate is measured over (look())
STATE, LOG, LOG_BYTES, OVER_FILE = "admit.json", "admit.log", 256 << 10, "admit_peaks.json"  # older files are not read
OVER_MIN_N = 4      # running workers a raise of the overhead needs (a single worker's large decompile does not raise it)
OVER_WINDOW_S, OVER_EVERY_S = 600, 60  # a reading counts this long; one is kept at most this often while it holds
_xmx, _jobs, _lock, _said = {}, {"recent": [], "active": 0, "life": None}, threading.Lock(), [0.0]
_grow = {"prev": None, "rates": []}  # this process's growth window start (time, {pid: MB}, available MB) and its rates


def machine_dir():
    """The machine-wide folder (the broker's lives in it): %LOCALAPPDATA% on Windows, else XDG_CACHE_HOME or ~/.cache.
    Never TEMP: the Game Monitor gives each game its own TEMP on a server, and with tempfile.gettempdir() each game on
    Linux had a broker queue of its own (2026-12-04): no fair hand-off, and tokens not yet a JVM invisible to the others."""
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    return pathlib.Path(base) / "DecompPipeline"


def cpus(d=None):
    """The logical CPUs this machine's work may use: the process's affinity (a cpuset, taskset or a Windows affinity mask,
    which every worker started from here inherits), else all of them; a proof's cpus.json narrows it (core/machine_load)."""
    try:
        import psutil
        mine = sorted(psutil.Process().cpu_affinity()) or list(range(os.cpu_count() or 1))
    except Exception:  # noqa: BLE001  (no psutil, or no affinity on this OS)
        mine = list(range(os.cpu_count() or 1))
    lim = machine_load.cpu_limit(d or pathlib.Path(os.environ.get("DP_BROKER_DIR") or machine_dir() / "ghidra_broker"))
    return [c for c in mine if c in lim] or mine if lim else mine


def _cgroup():
    """(limit MB, used MB) of this process's memory cgroup on Linux, or None when there is no limit (v2, then v1)."""
    for lim, used in (("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory.current"),
                      ("/sys/fs/cgroup/memory/memory.limit_in_bytes", "/sys/fs/cgroup/memory/memory.usage_in_bytes")):
        try:
            a, b = pathlib.Path(lim).read_text().strip(), pathlib.Path(used).read_text().strip()
            if a != "max" and int(a) < 1 << 50:
                return int(a) / 2**20, int(b) / 2**20
        except (OSError, ValueError):
            continue
    return None


def memory():
    """(total MB, available MB) of real memory, (None, None) when it cannot be read."""
    try:
        if os.name == "nt":
            import ctypes

            class Mem(ctypes.Structure):
                _fields_ = [("len", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
                    (n, ctypes.c_ulonglong) for n in ("total", "avail", "ptotal", "pavail", "vtotal", "vavail", "x")]
            m = Mem()
            m.len = ctypes.sizeof(Mem)
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
                return None, None
            return m.total / 2**20, m.avail / 2**20
        with open("/proc/meminfo", encoding="ascii") as f:
            kb = {ln.split(":")[0]: int(ln.split()[1]) for ln in f if ln.startswith(("MemTotal:", "MemAvailable:"))}
        total, avail = kb["MemTotal"] / 1024, kb["MemAvailable"] / 1024
        cg = _cgroup()  # a rented server's container: its limit, not the host's memory
        return (min(total, cg[0]), min(avail, cg[0] - cg[1])) if cg else (total, avail)
    except (OSError, ValueError, KeyError, AttributeError):
        return None, None


def keep_mb(total_mb, d=None):
    """The buffer, MB. A proof's keep.json in the broker folder ({"mb": N}: a memory-tight machine tried on a roomy one,
    as cpus.json narrows the cores) replaces it; no file, the rule."""
    try:
        d = d or pathlib.Path(os.environ.get("DP_BROKER_DIR") or machine_dir() / "ghidra_broker")
        return float(json.loads((d / "keep.json").read_text(encoding="utf-8"))["mb"])
    except (OSError, ValueError, KeyError, TypeError):
        return max(KEEP_MB_MIN, total_mb * KEEP_SHARE)


def guard_pct(floor):
    """The RAM percent at which tools/wave.py's guard kills its child's tree: half way into the kept buffer, at least floor
    (its old 88%). Admission fills to 100% less keep_mb (83% from 9 GB), so a kill at 88% fired inside the growth the
    buffer is kept for, 5 points over the fill line; half the buffer is still left at the kill (10.9 GB of 128)."""
    total, _ = memory()
    return floor if not total else max(floor, 100.0 * (1 - 0.5 * keep_mb(total) / total))


def resume_pct(floor):
    """The RAM percent under which a run goes on after a guard kill: half way between admission's fill line (100% less
    keep_mb) and guard_pct, at least floor (its old 85%). At 85% it sat 2 points over the fill line (83%), so games
    filling to it held a killed run back; now 4.25 points each side (87.25% of 128 GB, the guard at 91.5%)."""
    total, _ = memory()
    return floor if not total else max(floor, 100.0 * (1 - 0.75 * keep_mb(total) / total))


def _broker_dir(d=None):
    return d or pathlib.Path(os.environ.get("DP_BROKER_DIR") or machine_dir() / "ghidra_broker")


def _peaks(d, now):
    """[(time, MB)] of OVER_FILE's readings inside the window (a stale or future one, or a broken file: none)."""
    try:
        seen = json.loads((_broker_dir(d) / OVER_FILE).read_text(encoding="utf-8"))["seen"]
        return [(float(t), float(mb)) for t, mb in seen if -OVER_EVERY_S <= now - float(t) <= OVER_WINDOW_S]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def overhead(d=None, now=None):
    """MB a worker takes beyond its heap: OVERHEAD_MB, or the highest recent 9-in-10 reading above it (OVER_FILE)."""
    return max([float(OVERHEAD_MB)] + [mb for _, mb in _peaks(d, time.time() if now is None else now)])


def worker_mb(cfg, d=None):
    """What one Ghidra worker started under cfg is reserved at: its heap plus the measured overhead."""
    return ghidra_env.heap_mb(cfg) + overhead(d)


def _heap(pid):
    """A running worker's Java heap: its own -Xmx (read once from its command line; Ghidra's default when it has none)."""
    if pid not in _xmx:
        mb = ghidra_env.GHIDRA_HEAP_MB
        try:
            import psutil
            for a in psutil.Process(pid).cmdline():
                if m := re.fullmatch(r"-Xmx(\d+)([kKmMgG]?)", a):
                    mb = int(m.group(1)) * {"k": 1 / 1024, "m": 1, "g": 1024, "": 1 / 2**20}[m.group(2).lower()]
        except Exception:  # noqa: BLE001  (gone, or access denied: the default)
            pass
        _xmx[pid] = mb
    return _xmx[pid]


def _measured(d, mem, over, now):
    """The overhead with this reading: what 9 in 10 running workers (OVER_MIN_N or more) are beyond their heap, kept in
    OVER_FILE when above OVERHEAD_MB (at most every OVER_EVERY_S unless it is a new high; a raise is one line in
    admit.log). The largest alone is not used, and no reading counts past OVER_WINDOW_S: one spike set it for good."""
    seen = sorted(m - _heap(p) for p, m in mem.items())
    seen = seen[int(0.9 * (len(seen) - 1))] if len(seen) >= OVER_MIN_N else 0.0
    peaks = _peaks(d, now)
    if seen <= OVERHEAD_MB or (seen <= over and peaks and now - max(t for t, _ in peaks) < OVER_EVERY_S):
        return over
    with contextlib.suppress(OSError):
        tmp = d / (OVER_FILE + ".%d.tmp" % os.getpid())
        tmp.write_text(json.dumps({"seen": [[round(t, 1), round(mb)] for t, mb in peaks + [(now, seen)]]}), encoding="utf-8")
        os.replace(tmp, d / OVER_FILE)
        if seen > over:
            with open(d / LOG, "a", encoding="utf-8", newline="\n") as out:
                out.write("%s 9 in 10 Ghidra workers measured up to %.0f MB beyond their heap (was %.0f): each is reserved at "
                          "its heap plus that while such readings last (%d s)\n" % (
                              time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)), seen, over, OVER_WINDOW_S))
    return max(over, seen)


def _growth(mem, avail, now, stored):
    """How fast memory is being taken, MB a second: the fastest of this process's windows (each GROW_MIN_S or more) in the
    last GROW_MAX_S, each the larger of the running workers' growth (only workers in both readings, only what rose) and
    the fall of available memory (whatever took it: a judge job's compiler, another program). With none, the last rate
    (stored: admit.json's)."""
    prev = _grow["prev"]
    if prev is None or now - prev[0] > GROW_MAX_S or now < prev[0]:
        _grow["prev"] = (now, dict(mem), avail)
    elif now - prev[0] >= GROW_MIN_S:
        up = sum(max(0.0, m - prev[1][p]) for p, m in mem.items() if p in prev[1])
        _grow["rates"] = [(t, r) for t, r in _grow["rates"] if now - t <= GROW_MAX_S] + [(now, max(up, prev[2] - avail, 0.0) / (now - prev[0]))]
        _grow["prev"] = (now, dict(mem), avail)
    return max(r for _, r in _grow["rates"]) if _grow["rates"] else float(stored or 0.0)


def look(d, mem, pending_mb=0.0, waiting=0, now=None):
    """The reading every admission decides on, kept in folder d's admit.json for the status line and the job gates. mem:
    {pid: MB} of each running Ghidra worker (ghidra_broker.jvm_mem); pending_mb: workers admitted whose JVM has not started."""
    now = time.time() if now is None else now
    total, avail = memory()
    if avail is None:
        return {"at": now, "avail_mb": None}
    over = _measured(d, mem, overhead(d, now), now)
    reserved = sum(max(0.0, _heap(p) + over - m) for p, m in mem.items()) + pending_mb  # what each may still grow, its life long
    assert reserved <= sum(_heap(p) + over for p in mem) + pending_mb + 1, "a worker reserved beyond its own size"
    old = read(d)  # another process's rate, while fresh: a stopped run's last rate is not this one's
    grow = _growth(mem, avail, now, old.get("grow_mb_s") if now - float(old.get("at") or 0) < GROW_MAX_S else None)
    s = {"at": round(now, 1), "total_mb": round(total), "avail_mb": round(avail), "reserved_mb": round(reserved),
         "keep_mb": round(keep_mb(total, d)), "free_mb": round(avail - reserved - keep_mb(total, d)), "workers": len(mem),
         "waiting": waiting, "grow_mb_s": round(grow, 2), "overhead_mb": round(over), "pending_mb": round(pending_mb)}
    with contextlib.suppress(OSError):
        tmp = d / (STATE + ".%d.tmp" % os.getpid())
        tmp.write_text(json.dumps(s), encoding="utf-8")
        os.replace(tmp, d / STATE)
    return s


def read(d):
    try:
        return json.loads((d / STATE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def waiting_line(s):
    """Real available memory, what is reserved for workers to grow, and the buffer, each on its own: before 2026-12-05 it
    showed only available - reserved - kept, floored at 0.0, which read as if no memory was available at all."""
    return "waiting for memory: %.1f GB available, %.1f GB reserved for workers to grow, %.1f GB kept, %d waiting" % (
        s["avail_mb"] / 1024, s.get("reserved_mb", 0) / 1024, s["keep_mb"] / 1024, s.get("waiting", 0))


def _log(d, s, what, now):
    """One line in admit.log, at most every SAY_S from this process, the older half dropped past LOG_BYTES."""
    if now - _said[0] < SAY_S:
        return
    _said[0] = now
    f = d / LOG
    with contextlib.suppress(OSError):
        if f.exists() and f.stat().st_size > LOG_BYTES:
            keep = f.read_bytes()[-(LOG_BYTES // 2):]
            f.write_bytes(keep[keep.find(b"\n") + 1:])
        with open(f, "a", encoding="utf-8", newline="\n") as out:
            out.write("%s %s (%s; %.1f GB free beyond them; %d workers running)\n" % (
                time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)), waiting_line(s), what, max(0.0, s["free_mb"]) / 1024,
                s["workers"]))


def worker(b, d, mem, used, waiting):
    """Whether one more Ghidra worker may start now (the broker's queue head asks). mem: the running workers' MB; used:
    workers in use, those whose JVM has not started included; waiting: tickets in the queue."""
    w = float(b["worker_mb"])
    s = look(d, mem, max(0, used - len(mem)) * w, waiting)
    if s["avail_mb"] is None or used < 1 or s["free_mb"] >= w:
        return True
    _log(d, s, "a %.0f MB Ghidra worker" % w, s["at"])
    return False


@contextlib.contextmanager
def job_gate(cfg):
    """Hold one translate+judge job's place for the block (tools/translate_backlog): it starts when memory admits it
    (module docstring, jobs: the buffer, the jobs just started and the workers' growth within one job's length)."""
    from .ghidra_broker import settings
    b, d = settings(cfg or {})
    while int(b["slots"]) > 0:
        with _lock:
            now = time.time()
            _jobs["recent"] = [t for t in _jobs["recent"] if now - t < JOB_GROW_S]  # started, not yet at their size
            total, avail = memory()
            s = read(d)
            fresh = now - float(s.get("at") or 0) < FRESH_S
            soon = min(float(s.get("reserved_mb") or 0), float(s.get("pending_mb") or 0)  # workers admitted, JVM not up yet
                       + float(s.get("grow_mb_s") or 0) * (_jobs["life"] or JOB_LIFE_S)) if fresh else 0.0
            free = None if avail is None else avail - soon - len(_jobs["recent"]) * JOB_MB - keep_mb(total, d)
            if free is None or free >= JOB_MB or not _jobs["active"]:
                _jobs["recent"].append(now)
                break
            _log(d, dict(s, free_mb=free, keep_mb=keep_mb(total, d), avail_mb=avail, reserved_mb=soon, workers=s.get("workers", 0)),
                 "a judge job (reserved: the workers' growth within one job)", now)
        time.sleep(JOB_POLL_S)
    with _lock:
        _jobs["active"] += 1
    t0 = time.monotonic()
    try:
        yield
    finally:
        took = time.monotonic() - t0
        with _lock:
            _jobs["active"] -= 1
            _jobs["life"] = took if _jobs["life"] is None else 0.8 * _jobs["life"] + 0.2 * took  # this process's job length


def report(cfg, now=None):
    """For the Game Monitor's status read on this machine (gm_scale.py): a fresh reading and the one status line."""
    from . import ghidra_broker as gb
    b, d = gb.settings(cfg)
    if int(b["slots"]) <= 0:
        return {"on": False}
    now = time.time() if now is None else now
    d.mkdir(parents=True, exist_ok=True)
    procs = gb.processes()
    found = gb.jvms(procs)
    holds, tickets = gb.state(d)
    s = look(d, gb.jvm_mem(found, procs), max(0, gb.in_use(holds, found) - len(found)) * float(b["worker_mb"]), len(tickets), now)
    if s["avail_mb"] is None:
        return {"on": False, "error": "memory cannot be read here"}
    import psutil
    mine, run = cpus(d), machine_load.runners(procs)
    busy = sum(psutil.cpu_percent(0.5, percpu=True)[i] for i in mine) / 100
    seen = dict(s, cores=len(mine), busy=round(busy, 1), games=len(run),
                outside=machine_load.outside(d, procs, run | set(found), now))
    line = "Using %.1f of %d cores and %.1f of %.1f GB; %d Ghidra workers and %d games running; %s.%s" % (
        busy, len(mine), (s["total_mb"] - s["avail_mb"]) / 1024, s["total_mb"] / 1024, s["workers"], len(run),
        waiting_line(s) if s["waiting"] and s["free_mb"] < float(b["worker_mb"]) else
        "%.1f GB free beyond the %.1f GB kept" % (max(0.0, s["free_mb"]) / 1024, s["keep_mb"] / 1024), machine_load.say(seen))
    return {"on": True, "line": line, "seen": seen, "free_mb": s["free_mb"], "game_mb": GAME_MB, "at": now}
