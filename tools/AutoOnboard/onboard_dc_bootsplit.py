"""DP_BOOT_SPLIT: the Dreamcast boot stage's run in two, so the 20 s gap-finding boot is not a bottleneck.

On by default; "0" turns it off. The user, 2026-12-01: "Switch it on as it is. We will fix the crashes as they come." So
a run that passes the line and then stops without an EXIT line passes the gate; the gap boot's log shows it later.

The gate: the boot stage's own build.py --run, with --stop-at at the pass line (onboard_sat.HEADLESS_MIN_VB vertical
blanks). The verdict waits only for it. The pass rule is unchanged (onboard_sat.ran_enough: an EXIT line and at least
the pass line's vertical blanks, read from the run's log): a run that ends by itself before the pass line ends the same
way with or without --stop-at, and its log is then the whole run (no gap boot needed).
The gap boot: when the gate stopped at the pass line, the same port.exe runs again, deep: to DEEP_VB vertical blanks (--stop-at), DEEP_S s of wall clock as its bound, in the
background (tools/jobreg.py and tools/bounded.py, GAP_CAP), in port/build/onboard_gap. When it ends its log, the
symbolized log, port.map and boot.bin replace onboard_run's, exactly where the single boot left them, and GAPS.md is
refreshed. boot.json keeps the gate verdict and records the deep run's outcome and
headless picture/input checks.
The marker, port/build/onboard_run/gaps.json: {"state": pending | complete | failed, ...}. While a gap boot runs,
onboard_run/port.log is absent (the gate's log is gate.log), so nothing reads a part of the list: the readers ask
state() (GAPS.md says pending) or settled_log() (waits for the end, bounded). A pending marker whose job is gone or past
its deadline reads as failed. With the switch off nothing here runs, and the boot stage removes a marker left by an
earlier split boot (after waiting for its job), so the readers see today's single log.

Nearest existing: port/tools/build.py --run - the one bounded run the boot stage waits on; its run command is mirrored
in gap_run (build.py run's arguments, its run() helper) because build.py would build again and write the gate's folder.
onboard_dc_boot.py is at its 400-line limit, so the split lives here; the run's log facts moved here with it.
"""
import argparse
import ctypes
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import time

BOOT_DIR = "onboard"  # port/tools/build.py --build-dir: build/onboard*, never the user's build/x86
SWITCH = "DP_BOOT_SPLIT"
MARK, GATE_LOG, PID = "gaps.json", "gate.log", "gap.pid"
GAP_CAP = 900  # seconds for the whole gap job: the run (DEEP_S + 60), symbolize (120), the M2-M4 checks, GAPS.md
STOPPED = "--stop-at reached"  # port/runtime/main.c port_exit's reason for --stop-at
MOVED = ("port.log", "port_sym.log", "port.map", "boot.bin")
ERROR_LINE = re.compile(r"error|fault|exception|must_work|stopped|missing|cannot|TIMEOUT|WATCHDOG", re.I)
EXIT_LINE = re.compile(r"^EXIT: (.+?) after (\d+) vertical blanks", re.M)  # port/runtime/main.c
STUB_LINE = re.compile(r"^STUB #(\d+) ([0-9a-f]{8}) (\S+)", re.M)  # port/runtime/port_stub.c
NO_HOST_LINE = re.compile(r"^(?:tx: call|CALL) ([0-9a-f]{8})\b[^\n]*\bno host function\b", re.M | re.I)
FAULT_LINE = re.compile(r"^FAULT [0-9a-f]{8}\b[^\n]*", re.M | re.I)
SCENES_LINE = re.compile(r"^kamui_ta: vblank (\d+): (\d+) scenes drawn\b", re.M)
TOOL = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(TOOL))
from core.filelock import locked, read_json, write_atomic  # noqa: E402
# The boot runs' presses (port/base/input_script.c --input), the same for every game: A, then Start, one every 2.5 s from
# 5 s on, so a run gets past the screens that wait for a press (a memory-card notice, an intro movie, the title, the menus)
# and its gaps come from what follows. Dynamite Cop (card dc-ingame7): A leaves the memory-card screen, the next press the
# movie, Start the title. The presses go on to DEEP_VB, because the games reach play late (Dynamite Cop's mission after
# vblank ~2,700, PenPen's race ~3,000-4,200, Hydro Thunder's ~1,300-2,400) and the A/Start alternation every 150 vblanks
# carried all three through their menus. Scripted, so a run never reads the user's real input.
DEEP_VB, DEEP_S = 4800, 170  # the gap boot's depth: it stops at DEEP_VB vertical blanks (fixed clock), --seconds is its wall bound
PRESSES = ["--input", ",".join(f"{'START' if i % 2 else 'A'}@{300 + 150 * i}" for i in range((DEEP_VB - 300) // 150))]


def port_log_facts(log):
    """Exit, progress, missing calls and faults from a kit run's port.log."""
    text = log.read_text(encoding="utf-8", errors="replace") if log.is_file() else ""
    ex = EXIT_LINE.findall(text)
    stubs = sorted((int(o), a, n) for o, a, n in STUB_LINE.findall(text))
    first = next((ln.strip() for ln in text.splitlines() if ERROR_LINE.search(ln) and not ln.startswith("STUB")), None)
    samples = SCENES_LINE.findall(text)
    scenes = int(samples[-1][1]) if samples else 1 + max(map(int, re.findall(r"^ta: scene (\d+)", text, re.M)), default=-1)
    progress = re.findall(r"\bvblank (\d+)\b", text)
    vb = int(ex[-1][1]) if ex else 0
    fault = FAULT_LINE.search(text)
    return {"exit": ex[-1][0] if ex else None, "vb": vb, "stubs": stubs, "first": first, "scenes": scenes,
            "progress": vb if ex else max(map(int, progress), default=0), "no_host": NO_HOST_LINE.findall(text),
            "fault": fault[0] if fault else None}


def on():
    return os.environ.get(SWITCH) != "0"  # on by default (the user, 2026-12-01: "Switch it on as it is")


def rdir(port):
    return pathlib.Path(port) / "build" / f"{BOOT_DIR}_run"


def pass_vb():
    import onboard_sat
    return onboard_sat.HEADLESS_MIN_VB


def gate_args():
    """port.exe arguments the gate adds: the stop at the pass line (none when the switch is off)."""
    return ["--stop-at", str(pass_vb())] if on() else []


def _mark(port, **got):
    write_atomic(rdir(port) / MARK, json.dumps(got, indent=1) + "\n")


def _alive(pid):
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    k = ctypes.windll.kernel32
    h = k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    code = ctypes.c_ulong()
    ok = k.GetExitCodeProcess(h, ctypes.byref(code))
    k.CloseHandle(h)
    return bool(ok) and code.value == 259  # STILL_ACTIVE


def state(port):
    """None (no split boot: today's single log), "complete", "pending" or "failed"."""
    m = read_json(rdir(port) / MARK, {})
    st = m.get("state")
    if st == "pending":
        pid = read_pid(port)
        gone = pid and not _alive(pid)
        if gone or time.time() > m.get("deadline", 0):
            return "failed"
    return st


def settle(port, wait=None):
    """Waits (bounded: the job's deadline, or wait seconds) while a gap boot is pending; returns state()."""
    end = time.time() + (wait if wait is not None else GAP_CAP + 180)
    while state(port) == "pending" and time.time() < end:
        time.sleep(2)
    return state(port)


def wait_in_press(port, remaining):
    """Give a remote gap job the rest of the press, including its report write, when there is time."""
    if remaining < 240:
        return
    pid = read_pid(port)
    end = time.monotonic() + remaining - 10  # leave time to read and print the verdicts
    while time.monotonic() < end and (state(port) == "pending" or pid and _alive(pid)):
        time.sleep(1)


def read_pid(port):
    path = rdir(port) / PID
    try:
        return int(path.read_text().strip() or 0)
    except (FileNotFoundError, ValueError):
        return 0


def gap_evidence(project):
    """Relative paths of the settled gap boot files that the remote press can copy."""
    port = project / "port"
    boot = read_json(_boot_path(port), {})
    if boot.get("status") != "ok" or boot.get("numbers", {}).get("gap boot") != "complete":
        return {}
    paths = {key: pathlib.Path(value) for key, value in boot.get("paths", {}).items()
             if key in ("port.log", "port_sym.log", "checkpoint") or key.endswith(" frame")
             or key.startswith(("start frame ", "gameplay frame"))}
    paths.update({"gap marker": rdir(port) / MARK, "gaps": _boot_path(port).with_name("GAPS.md")})
    return {key: path.relative_to(project).as_posix() for key, path in paths.items()
            if path.is_relative_to(project) and path.is_file()}


def settled_log(project):
    """The boot run's whole log to read the STUB lines from, after any running gap boot ends (absent if it failed)."""
    port = pathlib.Path(project) / "port"
    settle(port)
    return rdir(port) / "port.log"


def boot_log(project):
    """(the log GAPS.md reads, state) without waiting: a pending or failed gap boot gives no log."""
    port = pathlib.Path(project) / "port"
    st = state(port)
    return (None if st in ("pending", "failed") else rdir(port) / "port.log"), st


def last_log(project):
    """The last boot run's log to read what it called (STUB lines, calls with no host function): the whole run's, after a
    pending gap boot ends (settle, bounded); the gate's up to the pass line when the gap boot failed or left no port.log;
    None without a run. Dynamite Cop, 2026-12-08: the boot read its called list while the earlier gap boot was pending,
    so auto_entries harvested none of the 9 calls with no host function its whole log held (called_no_host.txt empty)."""
    port = pathlib.Path(project) / "port"
    st = settle(port) if state(port) == "pending" else state(port)
    whole = rdir(port) / "port.log"
    return next((x for x in ((whole if st in (None, "complete") else None), rdir(port) / GATE_LOG) if x and x.is_file()), None)


def called_addrs(log):
    """The addresses a run called with no C, in call order: its STUB lines, then its calls with no host function (P1 form,
    as the catalog writes them; tools/data_funcs.py --auto makes those functions)."""
    f = port_log_facts(pathlib.Path(log))
    out = [a for _, a, _ in f["stubs"]]
    return out + [x for x in dict.fromkeys(f"{(int(a, 16) & 0x1FFFFFFF) | 0x80000000:08x}" for a in f["no_host"]) if x not in out]


def settled_write(write, ws, console, out, name):
    """onboard_gaps.write, once more when a gap boot it saw pending ended meanwhile (its own GAPS.md may be older)."""
    num = write(ws, console, out, name)
    if console == "dreamcast" and num.get("boot gaps") == "pending" and state(pathlib.Path(ws).parent / "port") != \
            "pending":
        num = write(ws, console, out, name)
    return num


def before_boot(port):
    """Before the boot stage builds: an earlier gap boot ends first (it runs build/onboard's port.exe); with the switch
    off its marker goes, so the single run's log is read as today. Returns the time the try starts (ran_now)."""
    if state(port) is not None:
        settle(port)
        if not on():
            for n in (MARK, PID, GATE_LOG):
                (rdir(port) / n).unlink(missing_ok=True)
    return time.time()


NO_RUN = "(no run: the build failed)"  # the log path the verdict reads when this try ran nothing (ran_now)


def ran_now(port, since, reused):
    """Whether this boot try ran the game: its port.log was written since it started, or jobreg reused a finished try.
    A failed build runs nothing, so port.log and port.exe are an earlier try's: the Game Monitor's Dynamite Cop boot,
    2026-12-07, reported the day before's 8 STUB lines and 0 vertical blanks as its own."""
    log = rdir(port) / "port.log"
    return reused or (log.is_file() and log.stat().st_mtime >= since - 2)


def after_gate(ctx, port, reused, seconds, port_args):
    """The log the verdict reads. Switch on, a gate that stopped at the pass line: its log becomes gate.log and the gap
    boot starts. A gate that ended by itself: its log is the whole run (marker complete)."""
    rd = rdir(port)
    log = rd / "port.log"
    if reused and (rd / GATE_LOG).is_file() and read_json(rd / MARK, {}).get("numbers"):
        return rd / GATE_LOG
    if not on() or reused:
        return log if log.is_file() or not (rd / GATE_LOG).is_file() else rd / GATE_LOG
    f = port_log_facts(log)
    (rd / PID).unlink(missing_ok=True)
    if f["exit"] != STOPPED:
        _mark(port, state="complete", gate="ended by itself: its log is the whole run", vb=f["vb"])
        return log
    os.replace(log, rd / GATE_LOG)
    if (rd / "port_sym.log").is_file():
        os.replace(rd / "port_sym.log", rd / "gate_sym.log")
    now = time.time()
    _mark(port, state="pending", started=now, deadline=now + GAP_CAP + 120, gate_vb=f["vb"])
    cmd = [sys.executable, str(TOOL / "tools" / "jobreg.py"), "run", "--why",
           f"onboard gap boot of {ctx.name}: the whole {seconds} s headless run's STUB lines (DP_BOOT_SPLIT)",
           "--changed", f"gate run {time.strftime('%Y-%m-%d %H:%M:%S')}", "--", sys.executable,
           str(TOOL / "tools" / "bounded.py"), str(GAP_CAP), "--", sys.executable, str(pathlib.Path(__file__).resolve()),
           "gap", "--port", str(port), "--seconds", str(seconds), "--name", ctx.name, "--", *port_args,
           "--stop-at", str(DEEP_VB)]
    flags = 0x08000000 | 0x00000200 if os.name == "nt" else 0  # CREATE_NO_WINDOW, CREATE_NEW_PROCESS_GROUP
    with open(rd / "gap_job.log", "w", encoding="utf-8") as out:
        p = subprocess.Popen(cmd, cwd=TOOL, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                             creationflags=flags)
    write_atomic(rd / PID, str(p.pid))
    return rd / GATE_LOG


def pending_nums(log):
    """The verdict's stub numbers while the gap boot runs (the gate's are only the first pass-line's worth)."""
    if log.name != GATE_LOG:
        return {}
    return {"stubs hit": "pending (gap boot)", "first stubs": "pending (gap boot)",
            "gap boot": f"running in the background: {log.parent / MARK} says when port.log is whole"}


def _boot_path(port):
    return port.parent / ".work" / "onboard" / "boot.json"


def _apply_result(port, verdict, result):
    nums = verdict.get("numbers", {})
    if nums.get("stubs hit") != "pending (gap boot)" or "numbers" not in result:
        return
    nums.update(result["numbers"], **{"gap boot": result["state"]})
    reason = nums["deep_fault"]
    reached = f"{nums['deep_vb']} vertical blanks, " if nums['deep_vb'] is not None else ""
    verdict["message"] = (f"Deep boot: {reached}{nums['deep_exit']}"
                          + (f", {reason}" if reason else "") + ". " + verdict["message"])
    if result["state"] == "complete":
        paths = verdict.setdefault("paths", {})
        paths.update(result.get("paths", {}))
        paths.update({n: str(rdir(port) / n) for n in ("port.log", "port_sym.log") if (rdir(port) / n).is_file()})


def save_boot(project, verdict):
    """Publish a boot verdict, merging the worker's result if it beat the gate to disk."""
    port = project / "port"
    path = _boot_path(port)
    with locked(path):
        if verdict.get("console") == "dreamcast" and not verdict.get("remote_project"):
            _apply_result(port, verdict, read_json(rdir(port) / MARK, {}))
        write_atomic(path, json.dumps(verdict, indent=1) + "\n")


def publish_deep(port, result):
    """Publish a gap result and settle the gate verdict if it has already been written."""
    path = _boot_path(port)
    with locked(path):
        verdict = read_json(path, {})
        if verdict.get("status") == "ok" and verdict.get("numbers", {}).get("stubs hit") == "pending (gap boot)":
            _apply_result(port, verdict, result)
            write_atomic(path, json.dumps(verdict, indent=1) + "\n")
        _mark(port, **result)


def calls():
    return [f"{SWITCH} on: the run stops at the pass line (--stop-at {pass_vb()}); the whole run again in the "
            f"background (to --stop-at {DEEP_VB}, {DEEP_S} s wall bound; jobreg, bounded {GAP_CAP} s) writes port.log, {MARK} pending until then"] if on() else []


def gap_run(port, seconds, port_args, name):
    """The child: build.py --run's run command again in onboard_gap, then its files into onboard_run, then GAPS.md."""
    sys.path.insert(0, str(TOOL / "port" / "tools"))
    import build
    import game_config
    cfg = game_config.load(game_config.find_game(str(port)))
    bdir, gd, rd = port / "build" / BOOT_DIR, port / "build" / f"{BOOT_DIR}_gap", rdir(port)
    shutil.rmtree(gd, ignore_errors=True)
    gd.mkdir(parents=True)
    cmd = [str(bdir / "port.exe"), "--disc", str(cfg["disc"]), "--seconds", str(seconds), "--log", str(gd / "port.log"),
           "--dump-boot", str(gd / "boot.bin")]
    cmd += ["--check-fsca", str(cfg["fsca_table"])] if cfg["fsca_table"] else []
    must = str(cfg["must_work"] or "")
    cmd += (["--must-work", must] if must else []) + (["--headless"] if "--window" not in port_args else [])
    t0 = time.monotonic()
    rc, _ = build.run(cmd + port_args, seconds + 60, cwd=gd)
    shutil.copyfile(bdir / "port.map", gd / "port.map")
    build.run([sys.executable, str(TOOL / "port" / "tools" / "symbolize.py"), str(gd / "port.map"), str(gd / "port.log")],
              120, log=gd / "port_sym.log")
    f = port_log_facts(gd / "port.log")
    for n in MOVED:
        if (gd / n).is_file():
            os.replace(gd / n, rd / n)
    run_s = round(time.monotonic() - t0, 1)
    from onboard_dc_checks import start_check
    try:
        checks, paths = start_check(bdir / "port.exe", cfg["disc"], _boot_path(port).parent / "start_check")
    except OSError as exc:
        checks, paths = {"start_check_error": str(exc)}, {}
    stubs = len(f["stubs"])
    numbers = {"stubs hit": stubs, "first stubs": ", ".join(f"{a} {n}" for _, a, n in f["stubs"][:5]) or "none",
               "no_host_calls": len({addr.lower() for addr in f["no_host"]}), "deep_vb": f["progress"],
               "deep_exit": f["exit"] or f"no EXIT line (rc {rc})", "deep_fault": f["fault"],
               "scenes drawn": f["scenes"], **checks}
    publish_deep(port, dict(state="complete", numbers=numbers, paths=paths, vb=f["progress"], exit=f["exit"],
                            stubs=stubs, rc=rc, run_s=run_s, finished=time.time()))
    shutil.rmtree(gd, ignore_errors=True)
    gaps = port.parent / ".work" / "onboard" / "GAPS.md"
    if gaps.is_file() or (port.parent / "decomp" / "state" / "catalog.json").is_file():
        import onboard_dc_multi
        tmp = gaps.with_suffix(".tmp")
        onboard_dc_multi.gaps_write(port.parent / "decomp", "dreamcast", tmp, name)
        for _ in range(5):
            try:
                os.replace(tmp, gaps)
                break
            except PermissionError:
                time.sleep(1)
    print(f"gap boot: exit {rc}, {f['progress']} vertical blanks, {stubs} stub(s), "
          f"{numbers['no_host_calls']} no-host targets; {f['fault'] or numbers['deep_exit']}")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("gap", help="the background gap boot (after_gate starts it)")
    g.add_argument("--port", required=True)
    g.add_argument("--seconds", type=int, required=True)
    g.add_argument("--name", default="")
    g.add_argument("port_args", nargs=argparse.REMAINDER)
    a = ap.parse_args(argv)
    port = pathlib.Path(a.port).resolve()
    try:
        return gap_run(port, a.seconds, [x for x in a.port_args if x != "--"], a.name)
    except Exception as e:  # the marker says failed rather than pending until its deadline
        if state(port) != "complete":
            why = f"{type(e).__name__}: {e}"
            publish_deep(port, dict(state="failed", why=why, finished=time.time(), numbers={
                "stubs hit": "unavailable", "first stubs": "unavailable", "no_host_calls": None,
                "deep_vb": None, "deep_exit": why, "deep_fault": None}))
        raise


if __name__ == "__main__":
    sys.exit(main())
