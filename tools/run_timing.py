"""Where a raw C run's time went: one small timing.json per translate step, written by the run itself, so nobody guesses.

The user, 2026-12-03, after a 16-core AWS server gave its first verdict about 6 minutes after Raw C was pressed, with
about 3.5 minutes of one-core work first: "Its essential we understand where this has gone wrong".

tools/wave_game.py's translate step starts a Sampler (a thread in that process) and, when the step ends, writes
  <ws>/state/run_timing.json, and a copy at <game>/.work/onboard/timing.json when that folder exists (the onboarding
  route's verdict folder, which comes back with the run's other verdict files)
with:
  processes  the wave_game process and its parents (autoonboard, jobreg, bounded, ssh's shell): each one's start time
             (psutil create_time), so the gap from the press to this step shows by process
  log        each line of state/wave_game.log written since this start, with seconds from the step's start (scope,
             the toolchain caches, the translator-change retry, sizing, prepare chunks, the judge's end)
  stages     each onboarding stage's verdict time (.work/onboard/<stage>.json "at") and its log's first and last stamp
  slots      per Ghidra slot: its first request's start, first end, and the JVM start of each server life (the
             prepare_timing.jsonl "jvm" phase and "startup" mark), from state/prepare_timing.jsonl rows of this run
  first      seconds from the step's start to the first prepare done and the first judge verdict
  minutes    per minute of the step: prepares done, judge verdicts done, mean Ghidra slots busy (from the prepare
             rows' own start and end), mean judge workers busy, Java (Ghidra) processes and CPU % (the Sampler, every
             SAMPLE_S s): which side waited on which
  disk       the drive holding the workspace (tools/disk_sampler.py: PDH counters, psutil fallback, or "not measured" and why):
             method, free GB at the start and end, the workspace's own peak size (GB, measured once a minute); per minute:
             disk_read_mbs, disk_write_mbs, disk_ops (reads+writes per s), disk_queue (average queue length), disk_busy_pct
  games      games_at_once (DP_GAMES_AT_ONCE, 1 if unset) and, per minute, games_running: wave_game processes on this machine
  machine    per minute, the whole machine whatever runs on it (the 2026-12-04 batch had this only from the trial agent's own sampler):
             cpu (all cores, %), ram_used_gb, java_all and cl_all (every Ghidra JVM and compiler on the machine, any game's), free_gb
Nothing here is in core/ and nothing changes what the run does; without psutil the process and CPU columns are empty.
The machine check's own timing (each ssh call and each probe) is in the Game Monitor's machine status (gm_hostjobs.py,
"timing"), the upload's in tools/AutoOnboard/onboard_remote.sync's notes.

usage: py -3.12 tools/run_timing.py WS [--since EPOCH]     (writes the file again from the logs; no samples then)
       py -3.12 tools/run_timing.py --text FILE            (the record's minutes as a table, disk columns included)

Nearest existing: tools/bench_rawc.py - the same per-phase and slot-busy numbers, but for a benchmark copy of a fixed
sample, not for the route's own run; tools/wave_game.py summary - counts and hours, no times inside the step.
"""
import json
import os
import pathlib
import re
import sys
import threading
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import disk_sampler as D  # noqa: E402

SAMPLE_S = 10
JUDGE_NAMES = ("cl.exe", "link.exe", "runner", "translate", "tcc", "clang")  # a judge worker's own children
if os.name != "nt":  # Linux compiler and linker: clang-19 matches "clang"; ld, cc and gcc are matched whole (a part-name "ld" would match too much)
    JUDGE_NAMES += ("cc1", "ld.lld")
COMPILERS = ("cl.exe",) if os.name == "nt" else ("cl.exe", "clang", "clang-19", "cc1", "cc", "gcc")  # cl_all counts these by whole name
LINKERS_EXACT = () if os.name == "nt" else ("ld", "cc", "gcc")
SAMPLED = ("java", "judge_procs", "cpu", "games", "read_mbs", "write_mbs", "ops", "queue", "busy_pct", "ram_used_gb", "java_all", "cl_all", "free_gb")
OUT = {"games": "games_running", "read_mbs": "disk_read_mbs", "write_mbs": "disk_write_mbs", "ops": "disk_ops",
       "queue": "disk_queue", "busy_pct": "disk_busy_pct"}
STAMP = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) (.*)$")


def _ps():
    try:
        return __import__("psutil")
    except ImportError:
        return None


def _epoch(s):
    return time.mktime(time.strptime(s, "%Y-%m-%d %H:%M:%S"))


class Sampler(threading.Thread):
    """Every SAMPLE_S s: judge verdict rows so far, Ghidra Java processes and busy judge workers of this run, CPU %."""

    def __init__(self, ws):
        super().__init__(daemon=True)
        self.ws, self.t0, self.rows, self.stop = pathlib.Path(ws), time.time(), [], threading.Event()
        self.ps = _ps()
        self.base = self._judged()
        self.disk, self.free0, self.peak_gb, self.tree_at = D.DiskSampler(ws), D.free_gb(ws), None, 0
        self.tree_every = 60.0
        if self.ps:
            self.ps.cpu_percent(None)

    def _judged(self):
        try:
            with open(self.ws / "state" / "wave_game_translate.tsv", "rb") as f:
                return sum(1 for _ in f)
        except OSError:
            return 0

    def _procs(self):
        java = judge = 0
        if not self.ps:
            return None, None
        me = self.ps.Process(os.getpid())
        try:
            kids = me.children(recursive=True)
        except self.ps.Error:
            kids = []
        for p in kids:
            try:
                name = p.name().lower()
                if name.startswith("java"):
                    java += 1
                elif any(k in name for k in JUDGE_NAMES) or name in LINKERS_EXACT:
                    judge += 1
            except self.ps.Error:
                pass
        return java, judge

    def _machine(self):
        """The whole machine: wave_game processes (games sharing it now, this run included), every java and cl process, RAM in use."""
        if not self.ps:
            return {}
        n = java = cl = 0
        for p in self.ps.process_iter(["name"]):  # a command line only for Python processes (each read is a process open)
            try:
                name = (p.info["name"] or "").lower()
                java, cl = java + name.startswith("java"), cl + (name in COMPILERS)
                if name.startswith("py") and any("wave_game" in a for a in p.cmdline() or []):
                    n += 1
            except self.ps.Error:
                pass
        vm = self.ps.virtual_memory()
        return {"games": n, "java_all": java, "cl_all": cl, "ram_used_gb": round((vm.total - vm.available) / 2 ** 30, 1)}

    def _disk(self):
        d = self.disk.sample() if self.disk.available else None
        if time.time() - self.tree_at > self.tree_every:  # the workspace's size, within a few seconds' budget
            self.tree_at, self.free = time.time(), D.free_gb(self.ws)
            t = time.thread_time()
            g = D.tree_gb(self.ws)  # at most about 2% of a core: the next walk waits 50 times this one's CPU time (MAGNUS,
            self.tree_every = max(60.0, 50 * (time.thread_time() - t))  # 2026-12-07: 2.7 CPU-s a minute per game)
            if g is not None:
                self.peak_gb = max(self.peak_gb or 0, g)
        return dict(d or {}, free_gb=getattr(self, "free", None))

    def run(self):
        while not self.stop.wait(SAMPLE_S):
            try:
                java, judge = self._procs()
                cpu = self.ps.cpu_percent(None) if self.ps else None
                self.rows.append({"t": round(time.time() - self.t0, 1), "judged": self._judged() - self.base,
                                  "java": java, "judge_procs": judge, "cpu": cpu, **self._machine(), **self._disk()})
            except Exception:  # noqa: BLE001  (an observer never stops the run)
                pass


def processes():
    ps = _ps()
    if not ps:
        return []
    out = []
    try:
        p = ps.Process(os.getpid())
        while p is not None and len(out) < 8:
            try:
                cmd = " ".join(p.cmdline())[:160]
            except ps.Error:
                cmd = p.name()
            out.append({"pid": p.pid, "started": round(p.create_time(), 1), "cmd": cmd})
            p = p.parent()
    except ps.Error:
        pass
    return out


def log_lines(ws, since):
    out = []
    try:
        text = (pathlib.Path(ws) / "state" / "wave_game.log").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return out
    for ln in text.splitlines():
        m = STAMP.match(ln)
        if m and _epoch(m.group(1)) >= since - 1:
            out.append([round(_epoch(m.group(1)) - since), m.group(2)[:200]])
    return out[-400:]


def stages(onboard):
    out = {}
    for j in sorted(pathlib.Path(onboard).glob("*.json")) if onboard and pathlib.Path(onboard).is_dir() else []:
        try:
            v = json.loads(j.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(v, dict) or "stage" not in v:
            continue
        row = {"at": v.get("at"), "status": v.get("status")}
        lg = j.with_suffix(".log")
        if lg.is_file():
            stamps = STAMP.findall(lg.read_text(encoding="utf-8", errors="replace"))
            if stamps:
                row.update(log_first=stamps[0][0], log_last=stamps[-1][0])
        out[v["stage"]] = row
    return out


def prepare_rows(ws, since, until):
    rows = []
    try:
        text = (pathlib.Path(ws) / "state" / "prepare_timing.jsonl").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return rows
    for ln in text.splitlines():
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        if isinstance(r, dict) and since <= (r.get("at") or 0) <= until:
            rows.append(r)
    return rows


def build(ws, since, samples=(), until=None, disk=None):
    """The timing record of a translate step that started at since (epoch s)."""
    ws = pathlib.Path(ws)
    until = until or time.time()
    prep = prepare_rows(ws, since, until)
    slots = {}
    for r in sorted(prep, key=lambda r: r["at"]):
        tot = (r.get("phases") or {}).get("total") or 0
        s = slots.setdefault(str(r.get("slot")), {"first_start_s": round(r["at"] - tot - since, 1),
                                                  "first_end_s": round(r["at"] - since, 1), "server_starts": [], "n": 0})
        s["n"] += 1
        if "startup" in (r.get("marks") or {}) or "open" in (r.get("phases") or {}):
            s["server_starts"].append({"at_s": round(r["at"] - tot - since, 1), "jvm_s": (r.get("phases") or {}).get("jvm"),
                                       "open_s": (r.get("phases") or {}).get("open")})
    mins = max(1, int((until - since) // 60) + 1)
    per = [{"minute": i, "prepared": 0, "prepare_failed": 0, "judged": 0, "slots_busy": 0.0} for i in range(mins)]
    for r in prep:
        end = r["at"] - since
        start = end - ((r.get("phases") or {}).get("total") or 0)
        i = int(end // 60)
        if 0 <= i < mins:
            per[i]["prepared" if r.get("ok", True) else "prepare_failed"] += 1
        for m in range(max(0, int(start // 60)), min(mins, int(end // 60) + 1)):
            per[m]["slots_busy"] += max(0.0, min(end, 60 * (m + 1)) - max(start, 60 * m)) / 60
    last = 0
    for s in samples:
        i = int(s["t"] // 60)
        if i < mins:
            per[i]["judged"] += s["judged"] - last
            last = s["judged"]
            for k in SAMPLED:
                if s.get(k) is not None:
                    per[i].setdefault("_" + k, []).append(s[k])
    for p in per:
        p["slots_busy"] = round(p["slots_busy"], 2)
        for k in SAMPLED:
            xs = p.pop("_" + k, None)
            p[OUT.get(k, k)] = round(sum(xs) / len(xs), 2 if k in OUT else 1) if xs else None
    judged = next((s["t"] for s in samples if s["judged"] > 0), None)
    onboard = ws.parent / ".work" / "onboard"
    try:  # how the disc reached this machine (Game Monitor: gm_bucket.py), with its seconds
        disc = json.loads((ws.parent / ".work" / "gm-runs" / "disc_way.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        disc = None
    return {"since": round(since, 1), "seconds": round(until - since, 1), "processes": processes(), "disc_way": disc,
            "log": log_lines(ws, since), "stages": stages(onboard), "slots": slots,
            "first": {"prepare_done_s": min((round(r["at"] - since, 1) for r in prep if r.get("ok", True)), default=None),
                      "judge_done_s": judged, "judge_note": "sampled every %d s" % SAMPLE_S},
            "disk": disk or {"method": None, "why": "no samples (record rebuilt from the logs)"},
            "games_at_once": int(os.environ.get("DP_GAMES_AT_ONCE") or 1), "minutes": per}


def write(ws, rec):
    ws = pathlib.Path(ws)
    text = json.dumps(rec, indent=1) + "\n"
    (ws / "state" / "run_timing.json").write_text(text, encoding="utf-8")
    onboard = ws.parent / ".work" / "onboard"
    if onboard.is_dir():
        (onboard / "timing.json").write_text(text, encoding="utf-8")
    return ws / "state" / "run_timing.json"


def start(ws):
    s = Sampler(ws)
    s.start()
    return s


def _disk_info(self):
    d = self.disk
    return {"drive": d.drive, "method": d.mode, "why": None if d.available and not d.why else (d.why or "not measured"),
            "free_gb_start": self.free0, "free_gb_end": D.free_gb(self.ws), "workspace_peak_gb": self.peak_gb,
            "peak_ops": max((r["ops"] for r in self.rows if r.get("ops") is not None), default=None)}


Sampler.disk_info = _disk_info


def finish(s, log=None):
    """Stops the sampler and writes the record; never raises (an observer never fails the run)."""
    try:
        s.stop.set()
        s.join(SAMPLE_S + 5)
        s.disk.close()
        p = write(s.ws, build(s.ws, s.t0, s.rows, disk=s.disk_info()))
        if log:
            log(f"timing: {p}")
    except Exception as e:  # noqa: BLE001
        if log:
            log(f"timing: not written ({type(e).__name__}: {e})")


def text(rec):
    """The per-minute table of a record (state/run_timing.json), with the disk columns and a line about the disk."""
    d = rec.get("disk") or {}
    out = ["disk: %s on %s%s; free GB %s -> %s; workspace peak %s GB; games at once %s" % (
        d.get("method") or "not measured", d.get("drive"), " (%s)" % d["why"] if d.get("why") else "", d.get("free_gb_start"),
        d.get("free_gb_end"), d.get("workspace_peak_gb"), rec.get("games_at_once")),
        "%4s %5s %5s %5s %5s %5s %6s %6s %7s %6s %6s %6s %6s %6s %5s" % ("min", "prep", "judge", "slots", "java", "cpu%", "games", "rdMB/s", "wrMB/s", "ops/s", "queue",
                                                                       "disk%", "ramGB", "javaM", "clM")]
    f = lambda v: "-" if v is None else v
    for m in rec.get("minutes", []):
        out.append("%4s %5s %5s %5s %5s %5s %6s %6s %7s %6s %6s %6s %6s %6s %5s" % (
            m["minute"], m["prepared"], m["judged"], m["slots_busy"], f(m["java"]), f(m["cpu"]), f(m.get("games_running")),
            f(m.get("disk_read_mbs")), f(m.get("disk_write_mbs")), f(m.get("disk_ops")), f(m.get("disk_queue")), f(m.get("disk_busy_pct")),
            f(m.get("ram_used_gb")), f(m.get("java_all")), f(m.get("cl_all"))))
    return "\n".join(out)


def main(argv):
    if argv and argv[0] == "--text":
        print(text(json.loads(pathlib.Path(argv[1]).read_text(encoding="utf-8"))))
        return 0
    ws = pathlib.Path(argv[0]).resolve()
    since = float(argv[argv.index("--since") + 1]) if "--since" in argv else (ws / "state" / "wave_game.log").stat().st_mtime - 3600
    print(write(ws, build(ws, since)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
