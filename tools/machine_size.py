"""How wide a pipeline job's pools are on this machine: Ghidra slots (each a warm slot server under prepare_list --serve)
and translate/judge jobs.

The user, 2026-12-05: "Why have 4 limiters when you can just let the computer decide?" The pools are as wide as the logical
cores the process may use, one game or many, and the CPU is left to the operating system: no cores are kept back, no
game plans on a share of the machine, and stages always overlap. What may actually run is decided where a worker or job
starts, by the one memory limiter (core/admit.py, through the machine-wide Ghidra queue and the job gate). Only where
nothing admits them one by one - the queue off (config "ghidra_broker" slots 0), or a caller whose jobs do not pass the
job gate (gated=False: the judge tools) - is a width also held to the memory free now above the buffer.
Before this the plan divided the machine: a quarter of the cores kept, 1/N of the cores and RAM per game, slots at 0.6 of
the rest, each slot counted at the largest JVM ever seen. MAGNUS, 2026-12-05, one game alone: 5.4 of 12 cores busy.
Tools print the numbers chosen (say()). regress.auto_jobs takes free_ram() from here.

Nearest existing: tools/regress.py auto_jobs - it sized one thing (regress's cold Ghidra prepares) inside regress;
the stages need slots and jobs together, so the RAM reading moved here and regress imports it.
"""
import ctypes
import os
import sys

JOB_MB = 400  # one translate+judge job: translator Python, cl.exe, the runner (core/admit.JOB_MB)
SLOT_CAP = 8  # tools/bench_widths: the widest pool its sweep tries
ASSUME_FREE_GB = 8  # free RAM that cannot be read: taken as this, and said so


def free_ram():
    """Free physical memory in bytes (None when unknown)."""
    try:
        if os.name == "nt":
            class Mem(ctypes.Structure):
                _fields_ = [("len", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
                    (n, ctypes.c_ulonglong) for n in ("total", "avail", "ptotal", "pavail", "vtotal", "vavail", "x")]
            m = Mem()
            m.len = ctypes.sizeof(Mem)
            return m.avail if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)) else None
        with open("/proc/meminfo", encoding="ascii") as f:  # Linux: MemAvailable (free plus the page cache it can drop); SC_AVPHYS_PAGES is
            for ln in f:  # MemFree only, which read a server that had just unpacked a disc as 84% in use
                if ln.startswith("MemAvailable:"):
                    return int(ln.split()[1]) * 1024
        return os.sysconf("SC_AVPHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
    except (OSError, ValueError, AttributeError):
        return None


def total_ram():
    """Physical memory in bytes (None when unknown)."""
    try:
        if os.name == "nt":
            class Mem(ctypes.Structure):
                _fields_ = [("len", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
                    (n, ctypes.c_ulonglong) for n in ("total", "avail", "ptotal", "pavail", "vtotal", "vavail", "x")]
            m = Mem()
            m.len = ctypes.sizeof(Mem)
            return m.total if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)) else None
        return os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
    except (OSError, ValueError, AttributeError):
        return None


def tree_cpu(pid):
    """{pid: CPU seconds} of process pid and every descendant ({} when psutil or the process is not there)."""
    try:
        import psutil
        root = psutil.Process(pid)
        procs = [root] + root.children(recursive=True)
    except Exception:  # noqa: BLE001  (no psutil, the process gone: nothing of ours to leave out)
        return {}
    out = {}
    for q in procs:
        try:
            c = q.cpu_times()
            out[q.pid] = c.user + c.system
        except Exception:  # noqa: BLE001  (a child that ended while read)
            pass
    return out


def busy_cores(sample_s=1.0, own=None):
    """Logical cores busy now over sample_s, less what process tree `own` used in that time (a wave's own children
    are its plan, not outside load); None when unknown. On a shared build box another card's job holds cores the plan
    must not count as free (laptop2, 2026-11-24: a 10-process harvest and a PowerStone 2 build ran beside the measured
    translate chunk)."""
    try:
        if os.name == "nt":
            import time
            ft = [ctypes.c_ulonglong() for _ in range(3)]

            def read():
                ctypes.windll.kernel32.GetSystemTimes(*(ctypes.byref(f) for f in ft))
                return [f.value for f in ft]  # idle, kernel (idle included), user
            o0 = tree_cpu(own) if own else {}
            a, t0 = read(), time.monotonic()
            time.sleep(sample_s)
            b, dt = read(), time.monotonic() - t0
            o1 = tree_cpu(own) if own else {}
            idle, total = b[0] - a[0], (b[1] - a[1]) + (b[2] - a[2])
            if total <= 0:
                return None
            ours = sum(max(0.0, t - o0.get(p, 0.0)) for p, t in o1.items()) / max(dt, 1e-3)
            return max(0.0, (os.cpu_count() or 1) * (1 - idle / total) - ours)
        return os.getloadavg()[0]
    except (OSError, AttributeError, ValueError):
        return None


def plan(cfg=None, cores=None, free=None, total=None, ghidra=True, slots=None, jobs=None, overlap=True, gated=False, **_):
    """{"slots", "jobs", "overlap", "cores", "free_gb", "why"} for this machine now (module docstring). ghidra=False: no
    Ghidra runs (a judge-only tool): slots 0. slots/jobs (> 0): given widths, used as they are. gated: the caller's jobs
    pass core/admit.job_gate. Other arguments of the old plan (busy, share, own) are accepted and unused."""
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from core import admit, ghidra_broker, toolcfg
    cfg = toolcfg.load(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))) if cfg is None else cfg
    b, d = ghidra_broker.settings(cfg)
    cores = cores or len(admit.cpus(d))
    free = free_ram() if free is None else free
    total = total_ram() if total is None else total
    known, queued = free is not None and bool(total), int(b["slots"]) > 0
    room = max(0.0, free / 2**20 - admit.keep_mb(total / 2**20)) if known else ASSUME_FREE_GB * 1024.0
    s = j = 0
    if ghidra:
        s = slots if isinstance(slots, int) and slots > 0 else cores if queued else max(1, min(cores, int(room // b["worker_mb"])))
    j = jobs if isinstance(jobs, int) and jobs > 0 else cores if gated and queued else max(1, min(cores, int(room // JOB_MB)))
    why = (f"{cores} logical cores, pools as wide as the cores; free RAM "
           + (f"{free / 2**30:.1f} GB" if known else f"unknown (taken as {ASSUME_FREE_GB} GB)")
           + (f" ({admit.keep_mb(total / 2**20) / 1024:.1f} GB kept): memory admits each worker and job as it starts (core/admit)" if known else ""))
    return {"slots": s, "jobs": j, "overlap": bool(ghidra and overlap), "cores": cores,
            "free_gb": round(free / 2**30, 1) if known else None, "why": why}


def say(tool, p, **chosen):
    """One stderr line: the numbers a tool runs with, each marked auto (from plan p) or given."""
    parts = [f"{k} {v}{'' if g else ' (auto)'}" for k, (v, g) in chosen.items()]
    print(f"{tool}: {', '.join(parts)}; {p['why']}", file=sys.stderr, flush=True)
