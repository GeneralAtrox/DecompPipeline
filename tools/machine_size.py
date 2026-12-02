"""How much of this machine a pipeline job may use: Ghidra slots (each a warm slot server under prepare_list --serve)
and translate/judge jobs, from the cores and free RAM, with headroom kept for the user and other cards.

The user, 2026-11-24: "Is this translator multi threaded, multi core, and whatever other performance improvement
concepts implemented?" and "Yes, do all three, size it to the machine". Before this the stages ran on fixed numbers
(wave_game --slots 2 --jobs 4, translate_backlog --jobs 4, dp_judge --jobs 4..6): on laptop2 (20 threads, 48 GB) a
translate chunk used about a fifth of the CPU.

The rule (plan()): never more than the machine has after its headroom, and never more than a cap.
  cores kept    a quarter of the logical cores (at least 2) stay free: the user's laptop was once made unusable by
                agents' jobs (2026-11-01)
  RAM kept      KEEP_GB (or a sixth of the machine, the larger) stays free; what is left is shared out
  slots         Ghidra prepares (JVMs): each counted at the largest Ghidra JVM the broker has measured
                (core/ghidra_peak's jvm_peak.json) plus the prepare's own Python, at least GHIDRA_FLOOR_MB, for the
                first slot and SLOT_MEAN_MB (the measured mean, never above the first) for each further one; at most
                core/ghidra_peak.ceiling's (the broker's own cap, so a larger number would only wait in its queue) and
                SLOT_CAP; CORES_PER_SLOT cores each
  jobs          translate + judge workers (a translator process, cl.exe and the runner, one after the other): one core
                and JOB_MB each, at most JOB_CAP
  overlap       when both stages run at once (tools/wave_game.py --tx-chunk without --no-overlap) the slots take
                SLOT_SHARE of the cores and the room less JOBS_MIN jobs' RAM, and the jobs what the slots leave; when
                they never run at once
                (overlap=False: --tx-chunk 0, --no-overlap, a prepare-only or judge-only tool) each is sized against the
                whole budget. When both do not fit at once the result says overlap False and gives each its width alone
  given         an explicit --slots/--jobs is charged first and the other width is sized from what it leaves
  no room       a width of 0 means that stage does not fit in the free RAM even alone (why says so); free RAM that
                cannot be read is not zero: ASSUME_FREE_GB is taken, said so in why, and never sizes a stage to 0
Cores already busy (busy_cores: other cards' jobs on a shared box; own=PID leaves that process tree's CPU out, so a
wave re-sized at a chunk boundary does not count its own judge as outside load) are taken off first. Tools print the
numbers chosen (say()).
regress.auto_jobs (cold analyzeHeadless prepares, 3 GB each) keeps its own count and takes free_ram() from here.

Measured (laptop2, 20 threads, 47.6 GB, 2026-11-25; tx-speed .work/bench.py): one fixed PenPen set of 120 functions
(84 fast, 24 loop, 6 that took a 300 s retry, 6 known timeouts), each variant from the same scratch copy of the
workspace, wave_game --tx-chunk 30 --fn-seconds 60 --fn-seconds-late 300, chunk barrier with one chunk of overlap:
  2 slots, 4 jobs (before 2026-11-24)   26.0 min  4.62 fn/min  slots busy 73%  judge CPU 8%   other load 3.6 cores
  auto, SLOT_SHARE 0.5, 1.5 cores/slot  21.0 min  5.71 fn/min  slots busy 53%  (4, then 3 slots, 5-6 jobs)  3.2 cores
  5 slots (the broker's cap), 5-7 jobs  18.0 min  6.68 fn/min  slots busy 52%  judge CPU 10%  other load 1.7 cores
Prepare is the bottleneck and a judge job uses a small part of a core, so the slots take the larger share and a slot
is counted at the 0.7 cores it used (with margin): on laptop2 the plan now reaches the broker's 5 at up to 6 busy cores.
The verdicts were the same in all three (118 PASS or 117, 1 NEEDS_INPUTS; the 1-2 left were 300 s timeouts).
With these constants (5 slots, 9-10 jobs) and the same set and limits, after the chunk barrier gave way to streaming:
  streaming (the default)               12.1 min  9.93 fn/min  slots busy 75%  no prepare running 2%  no judge 1%
  --no-overlap (stages one at a time)   19.9 min  6.03 fn/min  slots busy 41%  no prepare running 33%  no judge 68%
Both gave the same verdict on every function (118 PASS, 1 NEEDS_INPUTS, 1 300 s timeout).
slot_share (config, default SLOT_SHARE 0.6), laptop2 2026-11-29, 60 Tech Romancer functions (tools/bench_rawc.py, kill
300 s) with a 58-function judge loop beside at the plan's jobs (the bench itself runs prepare then judge, not overlapped):
  0.6 as configured: 5 slots, 9 jobs  script s sum 565.8, function s sum 1286.7, 13.99 fn/min steady (slots x 60 / mean
                                      function s), 9.72 fn/min of prepare wall; judge beside 204 fn/min, 1276 of 1276 PASS
  0.9, broker ceiling left out: 8, 6  script s sum 644.6 (+14%), function s sum 1463.4 (+14%), 19.68 fn/min steady
                                      (+41%), 9.98 of wall (+3%: the longest function); judge beside 177 fn/min, 1102 PASS
  Both: harnesses 58 of 58 equal to the project's, 2 functions at the 300 s limit, no judge backlog at the end.
The gain is the 5 -> 8 slots, not the share: on laptop2 the broker's ceiling (cores // 4 = 5) caps the slots at 0.6 and
0.9 alike (same plan, 5 and 9), and with 2 cores busy 0.6 already gives 8 without it; 0.6 and 0.9 differ only at 3 or
more busy cores (7 against 8). So the default stays 0.6; raising ghidra_broker max_jvms is the lever, not this key.
Slot RAM, laptop2 2026-12-01 (kit 7a71ca96, Toy Commander 500 functions, 8 slots forced, judge_procs 4, one run each):
the plan gave 2 slots at 17.8 GB free (every slot at the 1,764 MB JVM peak + 300, and only 0.6 of the room), yet 8
slots kept at least 8.2 GB free alone and 10.9 GB overlapped with the judge: about 1.2 GB a slot with its Python. So
further slots count at SLOT_MEAN_MB and the overlap holds back only JOBS_MIN jobs' RAM; the 8 GB kept is unchanged.
The user, 2026-12-01: "Yes, loosen it".

Nearest existing: tools/regress.py auto_jobs - it sized one thing (regress's cold Ghidra prepares) inside regress;
the stages need slots and jobs together, so the RAM reading moved here and regress imports it.
"""
import ctypes
import json
import os
import sys

KEEP_CORE_SHARE, KEEP_CORES_MIN = 0.25, 2
KEEP_GB = 4
GHIDRA_FLOOR_MB, PY_MB = 1024, 300  # one served Ghidra JVM at least, plus the prepare's Python
CORES_PER_SLOT = 1.0  # a served JVM, its GC and decompile.exe: 0.7 cores mean measured (Measured, below), 1.0 kept for peaks
JOB_MB = 400  # one translate+judge job: translator Python, cl.exe, the runner
SLOT_MEAN_MB = 1200  # each slot after the first, with its Python: laptop2's 8-slot run, 2026-12-01 (above)
JOBS_MIN = 4  # judge jobs held back while slots size first in an overlap: config judge_procs' default
SLOT_CAP, JOB_CAP = 8, 16
SLOT_SHARE = 0.6  # of the usable cores and room, the slots' part while prepare and judge overlap; config slot_share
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


def ghidra_mb(cfg=None):
    """MB one Ghidra prepare is counted at: the broker's measured JVM peak (core/ghidra_peak's jvm_peak.json in the
    broker folder, read only), else core/ghidra_broker's peak_mb, never under GHIDRA_FLOOR_MB; plus PY_MB."""
    seen = 0.0
    try:
        from core import ghidra_broker, ghidra_peak
        b, d = ghidra_broker.settings(cfg or {})
        seen = float(b.get("peak_mb") or 0)
        seen = max(seen, float(json.loads((d / ghidra_peak.PEAK).read_text(encoding="utf-8"))["mb"]))
    except (ImportError, OSError, ValueError, KeyError, TypeError):
        pass
    return max(GHIDRA_FLOOR_MB, seen) + PY_MB


def broker_ceiling(cfg, cores):
    """The most Ghidra JVMs the machine-wide broker would let run (core/ghidra_peak.ceiling), None when it is off."""
    try:
        from core import ghidra_broker, ghidra_peak
        b, _ = ghidra_broker.settings(cfg or {})
        return ghidra_peak.ceiling(b, None, cores) if int(b.get("slots") or 0) else None
    except (ImportError, KeyError, TypeError, ValueError):
        return None


def plan(cfg=None, cores=None, free=None, total=None, ghidra=True, busy=None, slots=None, jobs=None, overlap=True,
         share=None, own=None):
    """{"slots", "jobs", "overlap", "cores", "free_gb", "why"} for this machine now (arguments override the readings,
    for tests). ghidra=False: no Ghidra runs (a judge-only tool): slots 0, the jobs get everything. busy: cores in use
    now by anything else (busy_cores(), read when None). slots/jobs (> 0): given widths, charged first. overlap: the
    caller would run both stages at once; the result's overlap is whether they fit at once (False: run them one after
    the other, each at its width). A width of 0: that stage does not fit in free RAM even alone. share: the slots'
    part while both run (config slot_share, else SLOT_SHARE; above 0 and at most 1). own: a process id whose tree is
    left out of the busy reading (busy_cores)."""
    cores = cores or os.cpu_count() or 4
    free = free_ram() if free is None else free
    total = total_ram() if total is None else total
    busy = busy_cores(own=own) if busy is None else busy
    share = float((cfg or {}).get("slot_share") or SLOT_SHARE) if share is None else share
    if not 0 < share <= 1:
        raise ValueError(f"slot_share {share}: must be above 0 and at most 1")
    usable = max(1, cores - max(KEEP_CORES_MIN, int(cores * KEEP_CORE_SHARE + 0.999)) - int(busy or 0))
    keep = max(KEEP_GB << 30, (total or 0) // 6)
    known = free is not None
    room = max(0, ((free if known else ASSUME_FREE_GB << 30) - keep) >> 20)  # MB
    g = ghidra_mb(cfg) if ghidra else 0
    gm = min(g, SLOT_MEAN_MB)

    def ram(n):  # MB n slots are counted at: the first at the peak, the rest at the mean
        return g + (n - 1) * gm if n > 0 else 0
    ceil = (broker_ceiling(cfg, cores) or SLOT_CAP) if ghidra else 0

    def fit_s(c, r):  # cores only slow a stage; free RAM decides whether it fits at all
        by_ram = 0 if r < g else 1 + int((r - g) // gm)
        return max(0, min(SLOT_CAP, ceil, max(1, int(c // CORES_PER_SLOT)), by_ram)) if ghidra else 0

    def fit_j(c, r):
        return max(0, min(JOB_CAP, max(1, int(c)), int(r // JOB_MB)))
    alone_s, alone_j = fit_s(usable, room), fit_j(usable, room)
    if not known:  # unknown is not zero
        alone_s, alone_j = (max(1, alone_s) if ghidra else 0), max(1, alone_j)
    gs = slots if isinstance(slots, int) and slots > 0 else None
    gj = jobs if isinstance(jobs, int) and jobs > 0 else None
    both = False
    s, j = (gs or alone_s) if ghidra else 0, gj or alone_j
    if ghidra and overlap:
        if gs and gj:
            s, j = gs, gj
        elif gs:
            s, j = gs, fit_j(usable - gs * CORES_PER_SLOT, room - ram(gs))
        elif gj:
            s, j = fit_s(usable - gj, room - gj * JOB_MB), gj
        else:
            s = fit_s(usable * share, room - JOBS_MIN * JOB_MB)
            j = fit_j(usable - int(s * CORES_PER_SLOT + 0.999), room - ram(s))
            while s > 1 and j < 1:  # a large share gives slots back until one judge job fits (never at 0.6: s=0 first)
                s -= 1
                j = fit_j(usable - int(s * CORES_PER_SLOT + 0.999), room - ram(s))
        if not known:
            s, j = max(1, s), max(1, j)
        both = s >= 1 and j >= 1
        if not both:  # one after the other, each against the whole budget
            s, j = gs or alone_s, gj or alone_j
    assert j >= 1 or alone_j < 1, f"plan gave 0 judge jobs where one fits alone (share {share})"
    why = (f"{cores} logical cores ({usable} usable: a quarter kept, {busy or 0:.0f} busy now), free RAM "
           + (f"{free / 2**30:.1f} GB" if known else f"unknown (taken as {ASSUME_FREE_GB} GB)")
           + f" ({keep / 2**30:.0f} GB kept)")
    if ghidra and overlap and not both:
        why += "; prepare and judge do not fit at once: one after the other"
    if ghidra and not s:
        why += f"; no room for one Ghidra prepare ({g:.0f} MB)"
    if not j:
        why += f"; no room for one judge job ({JOB_MB} MB)"
    return {"slots": s, "jobs": j, "overlap": both, "cores": cores,
            "free_gb": round(free / 2**30, 1) if known else None, "why": why}


def say(tool, p, **chosen):
    """One stderr line: the numbers a tool runs with, each marked auto (from plan p) or given."""
    parts = [f"{k} {v}{'' if g else ' (auto)'}" for k, (v, g) in chosen.items()]
    print(f"{tool}: {', '.join(parts)}; {p['why']}", file=sys.stderr, flush=True)
