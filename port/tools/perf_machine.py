"""The machine a benchmark runs on: processor, power plan, clock, load before a run, and the other processes' work
while it ran. Split from perf.py to keep it under the file-size cap.

Nearest existing: port/tools/perf.py - these lived there; a run on a shared machine (MAGNUS) needs the other processes'
share during the run, which a load sample taken before it cannot give.
"""
import hashlib
import json
import os
import pathlib
import platform
import shutil
import subprocess
import time

BUSY_SHARE = 0.35  # other processes' share of the processors above which a run is marked busy (perf.py's --max-cpu default, 35%)


def clock_mhz():
    """The processors' clock now and at most, in MHz (mean over the cores), or None where Windows does not say."""
    try:
        import ctypes
        n = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count()
        buf = (ctypes.c_ulong * (6 * n))()
        if ctypes.WinDLL("powrprof").CallNtPowerInformation(11, None, 0, buf, ctypes.sizeof(buf)):
            return None
        return [round(sum(buf[6 * i + k] for i in range(n)) / n) for k in (2, 1)]
    except (OSError, AttributeError):
        return None


def machine_state():
    """What decides how fast this machine runs today: processor, power plan, mains or battery. Two runs on the same
    machine are only comparable when these match (a laptop on battery or on a saving plan clocks down)."""
    out = {"processor": platform.processor(), "plan": "", "mains": None, "mhz": clock_mhz()}
    try:
        import ctypes
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, "HARDWARE/DESCRIPTION/System/CentralProcessor/0".replace("/", chr(92))) as k:
            out["processor"] = winreg.QueryValueEx(k, "ProcessorNameString")[0].strip()
        status = (ctypes.c_ubyte * 12)()
        if ctypes.windll.kernel32.GetSystemPowerStatus(status) and status[0] in (0, 1):
            out["mains"] = bool(status[0])
        got = subprocess.run(["powercfg", "/getactivescheme"], capture_output=True, text=True, timeout=20).stdout
        out["plan"] = got[got.find("(") + 1:got.rfind(")")] if "(" in got else got.strip()
    except (OSError, ImportError, AttributeError, subprocess.SubprocessError):
        pass
    return out


def quiet(max_cpu, wait_s):
    """Processor load now (percent), after waiting up to wait_s for it to fall under max_cpu."""
    try:
        import psutil
    except ImportError:
        return -1.0
    end = time.time() + wait_s
    while True:
        cpu = psutil.cpu_percent(interval=3)
        if cpu <= max_cpu or time.time() >= end:
            return cpu
        time.sleep(20)


def cpu_snapshot():
    """{pid: (name, processor seconds)} of every process that can be read now, or {} without psutil."""
    try:
        import psutil
    except ImportError:
        return {}
    out = {}
    for p in psutil.process_iter(["name", "cpu_times"]):
        t = p.info.get("cpu_times")
        if t is not None:
            out[p.pid] = (p.info.get("name") or "?", t.user + t.system)
    return out


def others_since(before, seconds):
    """The other processes' processor time since `before` (the run's own process has ended and is not in it): their
    share of all the processors and the three busiest by name. Processes that started and ended inside are missed."""
    after, cores = cpu_snapshot(), os.cpu_count() or 1
    if not after or seconds <= 0:
        return {"share": 0.0, "seconds": 0.0, "top": []}
    used = {}
    for pid, (name, t) in after.items():
        d = t - before[pid][1] if pid in before and before[pid][0] == name else t
        if d > 0.05 and pid != os.getpid() and name.lower() not in ("system idle process", "idle"):
            used[name] = used.get(name, 0.0) + d
    total = sum(used.values())
    top = sorted(used.items(), key=lambda kv: -kv[1])[:3]
    return {"share": total / (seconds * cores), "seconds": round(total, 1), "top": [(n, round(v, 1)) for n, v in top]}


def load_notes(others):
    """The report's lines for a run's other-process load: the share and the three busiest, and a plain warning (never a
    block, never a changed exit code) when it is above BUSY_SHARE."""
    top = f" ({', '.join(n for n, _ in others['top'])})" if others["top"] else ""
    notes = [f"Other processes' share of all the processors during the timed run: {others['share']:.0%}{top}."]
    if others["share"] > BUSY_SHARE:
        notes.append("**Other programs were busy during this run: a verdict taken now may be slower than the machine really is.**")
    return notes


def file_stat(path):
    """Size and last-write time of a file (no hashing), so a later reuse check has something to compare."""
    try:
        st = os.stat(path)
        return {"path": str(path), "bytes": st.st_size, "mtime": st.st_mtime}
    except OSError:
        return None


def run_facts(others, exe, replay):
    """What a check's segment.json records about its machine and inputs."""
    return {"machine_state": machine_state(), "others": others, "exe_file": file_stat(exe),
            "replay_file": file_stat(replay) if replay else None}


def run_signed_in(cmd, out, timeout):
    """A window over ssh cannot show: the run is started as a task in the machine's signed-in session, ended by its
    task (schtasks /end) if it overruns."""
    bat = out / "run.cmd"
    bat.write_text("@echo off\r\n" + subprocess.list2cmdline(cmd) + f"\r\necho %errorlevel% > \"{out / 'rc.txt'}\"\r\n", encoding="ascii")
    (out / "rc.txt").unlink(missing_ok=True)
    tn = f"perfseg_{os.getpid()}"
    subprocess.run(["schtasks", "/create", "/tn", tn, "/tr", str(bat), "/sc", "once", "/st", "23:59", "/it", "/f"], capture_output=True, timeout=60)
    subprocess.run(["schtasks", "/run", "/tn", tn], capture_output=True, timeout=60)
    t = time.time()
    while not (out / "rc.txt").exists() and time.time() - t < timeout:
        time.sleep(5)
    rc = (out / "rc.txt").read_text().strip() if (out / "rc.txt").exists() else "timeout"
    if rc == "timeout":
        subprocess.run(["schtasks", "/end", "/tn", tn], capture_output=True, timeout=60)
    subprocess.run(["schtasks", "/delete", "/tn", tn, "/f"], capture_output=True, timeout=60)
    return rc


def switch(name):
    """A speed-up switch of the 60 fps check: on unless the environment holds 0, off, no or false (OFF = the old behaviour)."""
    return os.environ.get(name, "1").strip().lower() not in ("0", "off", "no", "false")


def sha256_file(path, head=False):
    """SHA-256 of a file in 1 MB pieces (the exe, 42 MB: about 0.1 s); None when it cannot be read."""
    try:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def cannot_count(exe):
    """Plain words why a check on this build cannot give a verdict, or '' when it can. A build made before the 60 fps
    timing kit does not carry the option --play-frames, so it writes no frame rows and the whole timed run is wasted
    (80.9 and 93.9 s on laptop2, ending NO VERDICT). Reads the exe's bytes for the option name (about 0.1 s)."""
    try:
        with open(exe, "rb") as f:
            data = f.read()
    except OSError:
        return ""  # an unreadable file is the run's own error to report
    if b"--play-frames\x00" in data:
        return ""
    return ("This game's build is too old to be timed: it was made before the 60 fps timing was added, so a check would run "
            "for a long time and give no answer. Rebuild the game first, then check it.")


def calls_key(cmd, out, exe, replay, state):
    """What the call-counting pass's result depends on: the exe's and the recording's (or state's) SHA-256 and the pass's
    exact command with the run folder named only as <OUT> (every press uses a new folder)."""
    return {"exe_sha256": sha256_file(exe), "replay_sha256": sha256_file(replay) if replay else None,
            "state_sha256": sha256_file(state) if state else None, "cmd": [c.replace(str(out), "<OUT>") for c in cmd]}


def reuse_calls(out, key):
    """Copy calls.txt from the newest earlier run folder (this one, or a sibling) whose recorded identity equals `key`, and
    return (its segment.json, a line to log). Never reuses on any mismatch: (None, the reason) and the pass runs as before.
    The kept file's own SHA-256 is checked too, so a calls.txt edited or cut short since is not trusted."""
    if not key["exe_sha256"] or not (key["replay_sha256"] or key["state_sha256"]):
        return None, "call pass: identity unreadable, running it"
    here = pathlib.Path(out)
    sibs = [d for d in here.parent.iterdir() if d.is_dir() and d != here] if here.parent.is_dir() else []
    why = "no earlier run with a recorded identity"
    for d in [here] + sorted(sibs, key=lambda d: -d.stat().st_mtime)[:40]:
        try:
            seg = json.loads((d / "segment.json").read_text())
        except (OSError, ValueError):
            continue
        if not seg.get("calls_key"):
            continue
        if seg["calls_key"] != key:
            why = f"the build, recording or flags differ from {d.name}"
            continue
        if seg.get("calls_exit") != 0 or sha256_file(d / "calls.txt") != seg.get("calls_sha256"):
            why = f"{d.name} holds no intact calls.txt"
            continue
        if d != here:
            shutil.copy2(d / "calls.txt", here / "calls.txt")
        assert sha256_file(here / "calls.txt") == seg["calls_sha256"] and seg["calls_key"] == key, "reused calls.txt does not match its recorded identity"
        return seg, f"call pass: reused calls.txt from {d.name} (same exe, recording and flags, SHA-256 equal); not re-run"
    return None, "call pass: running it (" + why + ")"


def calls_step(ccmd, out, exe, a, run_exe):
    """The call-counting pass for a check: reused from an earlier run with the same identity, else run. (exit code, what
    segment.json records of its identity, the report's line). Off with --no-reuse-calls or DP_PERF_REUSE_CALLS=0 (always run)."""
    out, key, old = pathlib.Path(out), None, None
    if switch("DP_PERF_REUSE_CALLS") and not a.no_reuse_calls:
        key = calls_key(ccmd, out, exe, a.replay, a.state)
        old, line = reuse_calls(out, key)
        print(line)
    if old:
        return old["calls_exit"], {"calls_key": key, "calls_sha256": old["calls_sha256"], "calls_reused": True}, line
    crc = run_exe(ccmd, str(pathlib.Path(a.a)), out / "calls.out.txt", a.timeout + 120)
    done = (out / "calls.txt").is_file()
    seg = {"calls_key": key, "calls_sha256": sha256_file(out / "calls.txt"), "calls_reused": False} if key and crc == 0 and done else {}
    return crc, seg, f"Call-counting pass exit {crc}; " + ("calls.txt written." if done else "no calls.txt (the kit has no counter?).")
