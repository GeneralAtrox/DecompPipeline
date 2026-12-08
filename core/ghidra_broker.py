"""One Ghidra queue for every workspace on the machine (config "ghidra_broker"; slots 0, the default, turns it off).

Each workspace has its own Ghidra slots (ghidra.slot, config "ghidra_parallel"). With the broker on, a prepare also
takes a machine-wide token, so several games can run at once without more Ghidra JVMs than the machine holds:
  slots        above 0: the queue is on (config.json: on). The number itself limits nothing any more
  age_s        a waiter moves up one priority per age_s seconds waited, so none starves (120)
One limiter decides each grant (core/admit.worker, asked at the queue's head): the worker starts while real available
memory, less what is reserved for it and for workers admitted that have not grown to their size yet, stays above the
buffer; else the head waits and core/admit says "waiting for memory". Nothing running is stopped. The percent lines,
the per-JVM peak and the limit raised one at a time that stood here before are removed (the user, 2026-12-05: "Why have
4 limiters when you can just let the computer decide?"); their config keys (STALE) are ignored, said once.
RAM log: at most once a minute while a ticket waits at the queue's head, a line in the folder's ram_log.jsonl (RAM in
use, each Ghidra JVM's MB and, at 85% or more, the machine's five largest processes), so a RAM spike can be
traced afterwards; written on a thread of its own, kept to about the last 1 MB (log_soon, ram_log).
The JVMs counted are every Ghidra JVM on the machine (started through the broker or not), plus each held token whose
process has not started its JVM yet. Waiters take tokens in priority order and then oldest first:
  worker    a live worker's own prepare (job.investigate)
  prefetch  the next function, prepared while the agent works (job.Prefetch)
  tool      gates, regress, prepare_list and the other tools (the default)
  idle      tools/idle_prepare.py: while it holds a token and a worker or prefetch waits, its stop_flag is set (it
            kills its Ghidra run and ends), so idle work never keeps a live worker waiting
The queue is a folder (config "dir", default admit.machine_dir()/ghidra_broker, never TEMP): a ticket per waiter,
a hold file per token, both named "<prio>_<time ns>_<pid>_<thread>", changed only under the folder's cross-process
lock. Files of processes that are gone (a crash, or a guard killing the process tree) are removed by the next waiter.

Every Ghidra JVM start takes a token: ghidra.slot (its whole prepare, in prio's turn) and, through ensure(), every
start outside one (ghidra._headless, tools/sdk_fid.headless) at priority "tool". A thread that holds a token takes
no second one, so a JVM is never counted twice. A slot server (core/ghidra_server) takes a Lease when it starts and
keeps it across its requests until it closes: one queue turn and one JVM start for a run of prepares, given back
between requests only when its process is over its share of the tokens (core/lease_share).

HOLD: while a file named HOLD is in the folder, no token is granted (the monitor's machine-wide Ghidra hold). Runs
that hold tokens go on to their end; none is stopped, and idle holders are not asked to give way. A HOLD that holds
{"pass": KEY} lets through the processes whose environment has DP_BROKER_PASS=KEY (tools/wave.py's own prepares,
under the slot rule as before): held(). A held process waits outside the queue, with no ticket: at the queue's
head it could never be granted, and every ticket behind it, a pass holder's too, would wait with it.

DP_BROKER_DIR (environment): the folder, unless the config names one. Only the kept oracle checks in tests/ (test_sync.py) set it, to a folder of their own,
so they never file a ticket in the machine's folder.
"""
import contextlib
import ctypes
import json
import os
import pathlib
import sys
import threading
import time

from . import admit, broker_wait, filelock, lease_share

PRIO = {"worker": 0, "prefetch": 1, "tool": 2, "idle": 3}
YIELDS = PRIO["idle"]  # holders of this priority give their token to any higher priority that waits
DEFAULTS = {"slots": 0, "age_s": 120}
STALE = ("third_below", "stop_at", "burst", "burst_below", "by_ram", "fill_below", "stop_line", "max_jvms", "peak_mb",
         "peak_ttl_s", "autoscale")  # the limits core/admit replaced: ignored in a machine's config, said once
LOG, LOG_S, LOG_BYTES = "ram_log.jsonl", 60, 1 << 20  # ram_log(): its file, a line per LOG_S, about LOG_BYTES kept
HOLD = "HOLD"
DIR_ENV = "DP_BROKER_DIR"
_stale = []
_held = threading.local()  # n: tokens this thread holds (ensure takes none inside one)
_prio = threading.local()  # v: the priority of this thread's Ghidra slot (ghidra.slot), for a server's Lease


def settings(cfg):
    """(the config with defaults and "worker_mb", what one worker started under cfg is reserved at; the folder): slots 0
    means off. The folder: the config's "dir", else DP_BROKER_DIR, else the machine's."""
    raw = cfg.get("ghidra_broker") or {}
    old = sorted(k for k in raw if k in STALE)
    if old and not _stale:
        _stale.append(old)
        print("ghidra_broker: config keys %s no longer mean anything (core/admit: one memory limiter) and are ignored" % ", ".join(old),
              file=sys.stderr, flush=True)
    b = {**DEFAULTS, **{k: v for k, v in raw.items() if k not in STALE}, "worker_mb": admit.worker_mb(cfg)}
    return b, pathlib.Path(b.get("dir") or os.environ.get(DIR_ENV) or admit.machine_dir() / "ghidra_broker")


def ram_pct():
    """Physical memory in use, percent (None when unknown)."""
    try:
        if os.name == "nt":
            class Mem(ctypes.Structure):
                _fields_ = [("len", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
                    (n, ctypes.c_ulonglong) for n in ("total", "avail", "ptotal", "pavail", "vtotal", "vavail", "x")]
            m = Mem()
            m.len = ctypes.sizeof(Mem)
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
                return None
            return 100.0 * (m.total - m.avail) / m.total
        with open("/proc/meminfo", encoding="ascii") as f:  # Linux: MemTotal and MemAvailable (the page cache it can drop is not in use;
            m = {ln.split(":")[0]: int(ln.split()[1]) for ln in f if ln.startswith(("MemTotal:", "MemAvailable:"))}  # SC_AVPHYS_PAGES is MemFree)
        return 100.0 * (m["MemTotal"] - m["MemAvailable"]) / m["MemTotal"]
    except (OSError, ValueError, AttributeError):
        return None


def jvm_mem(pids, procs=()):
    """{pid: MB} of each process in pids with every process under it in procs (processes(); Ghidra's decompiler runs
    as the JVM's child decompile.exe): of each, its working set, what it takes from the RAM available (gone ones
    left out; private bytes count heap a JVM has reserved and never touched)."""
    out = {}
    try:
        import psutil
    except ImportError:
        return out

    def mb(pid):
        return psutil.Process(pid).memory_info().rss / 2**20
    kids = {}
    for pid, ppid, *_ in procs:
        kids.setdefault(ppid, []).append(pid)
    for pid in pids:
        try:
            out[pid] = mb(pid)
        except Exception:  # noqa: BLE001  (gone, or access denied)
            continue
        todo, seen = list(kids.get(pid, ())), {pid}
        while todo:
            q = todo.pop()
            if q in seen:
                continue
            seen.add(q)
            with contextlib.suppress(Exception):
                out[pid] += mb(q)
            todo.extend(kids.get(q, ()))
    return out


def top_processes(n):
    """[[name, MB]] of the machine's n largest processes by working set ([] without psutil). Seconds on a busy machine:
    only on log_soon()'s own thread."""
    try:
        import psutil
    except ImportError:
        return []
    rows = []
    for p in psutil.process_iter(["name", "memory_info"]):
        m = p.info.get("memory_info")
        if m:
            rows.append((m.rss, p.info.get("name") or "?"))
    return [[name, round(rss / 2**20)] for rss, name in sorted(rows, reverse=True)[:n]]


_logging = threading.Lock()  # one log_soon() thread at a time in a process


def log_soon(d, ram, mem, top_at, note=""):
    """ram_log() on a thread of its own, so no grant waits on it; the five largest processes only at top_at percent
    of RAM or more, where a spike is worth tracing. Nothing when the log's last line is under LOG_S old."""
    try:
        if time.time() - (d / LOG).stat().st_mtime < LOG_S:
            return
    except OSError:
        pass
    if not _logging.acquire(blocking=False):
        return

    def run():
        try:
            ram_log(d, ram, mem, top=ram is not None and ram >= top_at, note=note)
        finally:
            _logging.release()
    threading.Thread(target=run, daemon=True).start()


def ram_log(d, ram, mem, now=None, top=True, note=""):
    """A line in folder d's ram_log.jsonl, unless the last is under LOG_S old: the time, RAM in use, each Ghidra JVM's
    MB (jvm_mem) and, with top, the machine's five largest processes. Past LOG_BYTES the older half goes. Waiters in
    other processes may write at the same minute; the folder's lock is not taken (a lost or doubled line is all
    that can happen)."""
    now = time.time() if now is None else now
    f = d / LOG
    try:
        st = f.stat()
        if now - st.st_mtime < LOG_S:
            return
        if st.st_size > LOG_BYTES:
            keep = f.read_bytes()[-(LOG_BYTES // 2):]
            f.write_bytes(keep[keep.find(b"\n") + 1:])
    except OSError:
        pass
    line = {"at": round(now, 1), "ram": ram, "jvm_mb": {str(p): round(m) for p, m in mem.items()},
            "top": top_processes(5) if top else [], **({"note": note} if note else {})}
    with contextlib.suppress(OSError), open(f, "a", encoding="utf-8", newline="\n") as out:
        out.write(json.dumps(line) + "\n")


def cap(b, d, holds, found, procs=()):
    """One more than the Ghidra workers in use when memory admits one more now (core/admit.worker: the one limiter), else
    the number in use. found: jvms(procs); procs: processes(). Writes the RAM log (log_soon)."""
    mem, used = jvm_mem(found, procs), in_use(holds, found)
    ok = admit.worker(b, d, mem, used, sum(1 for _ in d.glob("t_*.json")))
    log_soon(d, ram_pct(), mem, 85.0)
    return used + 1 if ok else used


def _parents():
    """{pid: ppid} of the whole machine from one call, or None where psutil has no such map (then each process's own
    ppid is read, the slow way)."""
    try:
        import psutil
        return psutil._psplatform.ppid_map()
    except Exception:  # noqa: BLE001
        return None


def processes():
    """[(pid, ppid, name)] of the machine's processes ([] without psutil). The parents come from one whole-machine map:
    psutil's per-process ppid reads that map again for each process, and with create_time that was 9 s for about 400
    processes in a fresh process (every prepare_list or job start; 0.02 s this way)."""
    try:
        import psutil
    except ImportError:
        return []
    parent = _parents()
    out = []
    for p in psutil.process_iter(["pid", "name"] if parent is not None else ["pid", "ppid", "name"]):
        i = p.info
        ppid = parent.get(i["pid"], 0) if parent is not None else i["ppid"]
        out.append((i["pid"], ppid or 0, (i["name"] or "").lower()))
    return out


_GHIDRA, GHIDRA_TTL_S = {}, 300.0  # pid -> (is a Ghidra JVM, when read): a JVM's command line is read once, not per scan


def _is_ghidra(pid):  # not launch.sh's three short LaunchSupport javas per start (no -Xmx: each was reserved at 2 GB)
    now = time.monotonic()
    got = _GHIDRA.get(pid)
    if got and now - got[1] < GHIDRA_TTL_S:
        return got[0]
    try:
        import psutil
        yes = "LaunchSupport" not in (a := psutil.Process(pid).cmdline()) and any("ghidra" in x.lower() for x in a)
    except Exception:  # noqa: BLE001  (gone, or access denied: not one we can count)
        return False
    if len(_GHIDRA) > 4096:
        _GHIDRA.clear()
    _GHIDRA[pid] = (yes, now)
    return yes


def jvms(procs, is_ghidra=None):
    """{pid: its ancestors' pids} of the Ghidra JVMs among procs."""
    is_ghidra = is_ghidra or _is_ghidra
    parent = {p[0]: p[1] for p in procs}
    out = {}
    for pid, _ppid, name, *_ in procs:
        if name in ("java.exe", "javaw.exe", "java") and is_ghidra(pid):
            up, seen = [], {pid}
            q = parent.get(pid, 0)
            while q and q not in seen and len(up) < 32:
                up.append(q)
                seen.add(q)
                q = parent.get(q, 0)
            out[pid] = up
    return out


def in_use(holds, found):
    """Ghidra JVMs counted against the limit: every JVM found, plus each holder process's tokens beyond the JVMs
    under it (a token held, its JVM not started yet). found: jvms()."""
    per = {}
    for h in holds:
        per[_pid(h)] = per.get(_pid(h), 0) + 1
    under = {p: 0 for p in per}
    for up in found.values():
        for q in up:
            if q in under:
                under[q] += 1
                break
    return len(found) + sum(max(0, n - under[p]) for p, n in per.items())


def _pid(name):
    try:
        return int(name.split("_")[2])
    except (IndexError, ValueError):
        return 0


def _since(name):
    try:
        return int(name.split("_")[1]) / 1e9
    except (IndexError, ValueError):
        return 0.0


_STARTED = {}  # pid -> (start, when read): a live process's start is read once a minute, not on every reap


def _started(pid):
    """When process pid started (epoch seconds; 0 when unknown)."""
    got, now = _STARTED.get(pid), time.monotonic()
    if got and now - got[1] < 60:
        return got[0]
    try:
        import psutil
        t = psutil.Process(pid).create_time()
    except Exception:  # noqa: BLE001  (no psutil, gone, or access denied)
        return 0.0
    if len(_STARTED) > 4096:
        _STARTED.clear()
    _STARTED[pid] = (t, now)
    return t


def _boot():
    """When the machine started (epoch seconds; 0 when unknown)."""
    try:
        import psutil
        return psutil.boot_time()
    except Exception:  # noqa: BLE001  (no psutil)
        return 0.0


def _reap(d):
    """Remove the files of processes that are gone, or whose pid a newer process now has, and every file from before
    the machine started (Windows gives a dead process's pid to another after a restart, and a process's start time
    cannot always be read). Returns how many were removed."""
    boot, n, life = _boot(), 0, {}  # life: each pid's (alive, start) read once per call, not per file
    for p in d.glob("[thy]_*.json"):
        name = p.stem[2:]
        pid = _pid(name)
        if pid not in life:
            life[pid] = (filelock.pid_alive(pid), None)
        if life[pid][0] and life[pid][1] is None:
            life[pid] = (True, _started(pid))
        if _since(name) < boot - 1 or not life[pid][0] or life[pid][1] > _since(name) + 1:
            p.unlink(missing_ok=True)
            n += 1
    return n


def queue_key(name, now, age_s, held=None, oldest=None):
    """A ticket's place: its priority, less one per age_s seconds its priority's oldest ticket has waited (oldest: {prio:
    since}; never below 0), then the tokens its process holds (held: {pid: n}; fewer first, core/lease_share), then its
    age. A priority ages as one, so within it a game short of tokens is never passed by another's older tickets."""
    age = max(0.0, now - (oldest or {}).get(name[0], _since(name)))
    return (max(0, int(name[0]) - int(age // age_s) if age_s > 0 else int(name[0])), (held or {}).get(_pid(name), 0),
            name.split("_")[1])


def state(d, now=None, age_s=0):
    """(holds, tickets): their names without the t_/h_ prefix, tickets in queue order."""
    now = time.time() if now is None else now
    holds = sorted(p.stem[2:] for p in d.glob("h_*.json"))
    held, tickets, oldest = lease_share.held_by_pid(holds), [p.stem[2:] for p in d.glob("t_*.json")], {}
    for n in tickets:
        oldest[n[0]] = min(oldest.get(n[0], now), _since(n))
    return holds, sorted(tickets, key=lambda n: queue_key(n, now, age_s, held, oldest))


def _wait(b, d, name, prio, stop_flag, poll):
    """Queue ticket `name` and wait until it is granted (its ticket becomes a hold). Returns the seconds waited; on a
    stop the ticket is removed and RuntimeError raised. One loop per process does the waiting, woken on change
    (core/broker_wait). A process the HOLD stops (held) files no ticket and waits outside the queue, saying so once
    on stderr; when the HOLD goes or names its pass, the ticket is filed under its first name, so it keeps its place."""
    return broker_wait.wait(b, d, name, prio, stop_flag, poll)


def _drop(d, name):
    with filelock.locked(d / "broker"):
        for p in (d / f"t_{name}.json", d / f"h_{name}.json", d / f"y_{name}.json"):
            p.unlink(missing_ok=True)
        broker_wait.bump(d)


def _name(prio):
    return f"{PRIO[prio]}_{time.time_ns():020d}_{os.getpid()}_{threading.get_ident()}"


@contextlib.contextmanager
def token(cfg, prio="tool", label="", stop_flag=None, poll=0.25):
    """Hold a machine-wide Ghidra token for the block (nothing when the broker is off). Yields the seconds waited.
    stop_flag: waiting ends with RuntimeError once it is set; for prio "idle" it is also set when a worker or a
    prefetch is kept waiting by this hold."""
    b, d = settings(cfg)
    if int(b["slots"]) <= 0:
        yield 0.0
        return
    d.mkdir(parents=True, exist_ok=True)
    name = _name(prio)
    waited = _wait(b, d, name, (prio, label), stop_flag, poll)
    done = threading.Event()
    try:
        if PRIO[prio] >= YIELDS and stop_flag is not None:
            threading.Thread(target=_yield_watch, args=(d / f"y_{name}.json", stop_flag, done, poll),
                             daemon=True).start()
        _held.n = holding() + 1
        try:
            yield waited
        finally:
            _held.n -= 1
            done.set()
    finally:
        _drop(d, name)


class Lease:
    """A token held by a long-lived Ghidra (a slot server, core/ghidra_server) across its requests, instead of one
    token per request: a served prepare then neither queues nor starts a JVM. Taken by lease(), given back by
    release() (from any thread) when the server closes. contested(): the server should close between requests and
    give the token back (core/lease_share: idle, or its process over its share while another waits)."""

    def __init__(self, b, d, name):
        self.b, self.d, self.name, self.waited = b, d, name, 0.0

    def contested(self, idle_for, lease_s, idle_s, now=None, turn_s=None):
        return lease_share.contested(self.d, self.name, idle_for, lease_s, idle_s, YIELDS, now, turn_s)

    def release(self):
        if self.name:
            _drop(self.d, self.name)
            self.name = None


def lease(cfg, prio="tool", label="", stop_flag=None, poll=0.25):
    """Wait for a token in prio's turn and return it as a Lease (None when the broker is off)."""
    b, d = settings(cfg)
    if int(b["slots"]) <= 0:
        return None
    d.mkdir(parents=True, exist_ok=True)
    out = Lease(b, d, _name(prio))
    out.waited = _wait(b, d, out.name, (prio, label), stop_flag, poll)
    return out


PASS_ENV = "DP_BROKER_PASS"


def held(d):
    """A HOLD in folder d stops this process: there is one, and it names no pass, or not this process's."""
    try:
        text = (d / HOLD).read_text(encoding="utf-8")
    except FileNotFoundError:
        return False
    except OSError:
        return True
    try:
        key = (json.loads(text) or {}).get("pass") if text.strip() else None
    except (ValueError, AttributeError):
        key = None
    return not (key and os.environ.get(PASS_ENV) == key)


def holding():
    """How many tokens this thread holds."""
    return getattr(_held, "n", 0)


def on(cfg):
    """Whether the machine-wide queue is on (slots > 0)."""
    return int(settings(cfg)[0]["slots"]) > 0


def current_prio():
    """The priority this thread waits in (ghidra.slot's prio; "tool" outside one)."""
    return getattr(_prio, "v", "tool")


@contextlib.contextmanager
def prio_of(prio):
    """This thread waits in prio's turn for the block (a server that its prepare starts takes its Lease so)."""
    old = getattr(_prio, "v", None)
    _prio.v = prio
    try:
        yield
    finally:
        _prio.v = old if old is not None else "tool"


@contextlib.contextmanager
def ensure(cfg, prio="tool", label="", stop_flag=None):
    """A token for one Ghidra JVM start, unless this thread already holds one (ghidra.slot's, around its prepare):
    one token per JVM, never two. Yields the seconds waited."""
    if holding():
        yield 0.0
        return
    with token(cfg, prio, label, stop_flag) as waited:
        yield waited


def _yield_watch(flag, stop_flag, done, poll):
    while not done.is_set():
        if flag.exists():
            stop_flag.set()
            return
        done.wait(poll)
