"""Game Monitor: his own visible game. When HE clicks "Start the game", the game's own Start Game.bat (the launcher's path) starts in its
game folder as a normal visible window; the PID, the build the .bat starts, the time and the game's log are recorded. No time limit;
Stop ends that PID's tree only (its children are found by parent PID, so a game the .bat started with `start` is reached too).

Nearest existing: gm_runs.py - it runs the kit's tools hidden, below normal priority and with a time limit, which is right for tool
runs and wrong for the game he plays; tools/launcher_check.ps1 starts Start Game.bat hidden and headless for a check. Agents never
click this: the no-window rule binds them, and he is the one who sees and plays the game.
A record: .data/visible/<game>.json {pid, started, bat, build, log, ended} (GM_DATA moves .data).
"""
import ctypes
import ctypes.wintypes as W
import json
import os
import re
import subprocess
import threading
import time
from pathlib import Path

DATA = Path(os.environ.get("GM_DATA") or Path(__file__).resolve().parent.parent / ".data") / "visible"
LOCK = threading.Lock()
BAT = "Start Game.bat"


def _read(p):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _write(gid, d):
    DATA.mkdir(parents=True, exist_ok=True)
    tmp = DATA / (gid + ".tmp")
    tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
    os.replace(tmp, DATA / (gid + ".json"))


def _expand(s, dp0, env):
    s = s.replace("%~dp0", str(dp0) + "\\")
    for _ in range(3):
        s = re.sub(r"%(\w+)%", lambda m: env.get(m.group(1).upper(), m.group(0)), s)
    return s


def _tokens(s, dp0, env):
    """A .bat line's arguments as the game gets them: quotes taken off, %~dp0 and set variables filled in, %* dropped."""
    return [_expand(a or b, dp0, env) for a, b in re.findall(r'"([^"]*)"|(\S+)', s) if (a or b) != "%*"]


def _saturn_live(play):
    """The launcher's Saturn games (play/saturn_local.py SATURN): their --live build is <src>/<name>/port/build/robopit.exe."""
    try:
        m = re.search(r"SATURN\s*=\s*\{([^}]*)\}", (play / "saturn_local.py").read_text(encoding="utf-8"))
        return re.findall(r'"(\w+)"\s*:', m.group(1)) if m else []
    except OSError:
        return []


def read_bat(bat, depth=0):
    """{build, how, log, args, env} as the .bat says: the launcher's build (launch.py NAME DISC [--live]), the exe it starts, or the one a
    nested .bat starts. args: the game's own arguments as the .bat gives them (for a timing run or a compare of the same build); env: its set
    variables. --live (play/launch.py live()): the build it makes in play/src/NAME and starts, the one he plays; else play/NAME/port.exe.
    The log: what the .bat names (a "log is" note, --log, --data-directory's logs folder), else port.log beside the exe."""
    dp0, text = bat.parent, bat.read_text(encoding="utf-8", errors="replace")
    env = {}
    for m in re.finditer(r'(?im)^\s*set\s+"(\w+)=([^"]*)"', text):
        env[m.group(1).upper()] = _expand(m.group(2), dp0, env)
    if "%CUE%" in text:  # a Saturn .bat: the .cue beside it, else the one it names
        cues = sorted(dp0.glob("*.cue"))
        named = re.search(r'set\s+"CUE=([^"]+)"', text)
        env["CUE"] = str(cues[0]) if cues else _expand(named.group(1), dp0, env) if named else ""
    m = re.search(r'"([^"]*launch\.py)"\s+(\w+)\s+"([^"]+)"(.*)', text)
    if m:
        play, name, disc = Path(_expand(m.group(1), dp0, env)).resolve().parent, m.group(2), _expand(m.group(3), dp0, env)
        n = re.search(r"(?i)the log is\s+(\S+\.log)", text)
        log = (dp0 / n.group(1)).resolve() if n else play / name / "data" / "logs" / "port.log"
        if "--live" not in m.group(4):
            return {"build": str(play / name / "port.exe"), "how": "the launcher's copy of the newest published build of %s" % name, "log": str(log),
                    "args": ["--disc", disc, "--seconds", "86400"], "env": {}}
        if name in _saturn_live(play):
            return {"build": str(play / "src" / name / "port" / "build" / "robopit.exe"), "log": str(log), "args": ["--disc", disc], "env": {},
                    "how": "the build the launcher made of %s the last time you started it (it updates and rebuilds it first)" % name}
        return {"build": str(play / "src" / name / "port" / "build" / "x86" / "port.exe"), "log": str(log), "env": {},
                "args": ["--disc", disc, "--seconds", "86400", "--data-directory", str(play / name / "data")],
                "how": "the build the launcher made of %s the last time you started it (it updates and rebuilds it first)" % name}
    m = re.search(r'(?im)^\s*call\s+"([^"]+\.bat)"', text)
    if m and depth < 2 and Path(_expand(m.group(1), dp0, env)).is_file():
        return read_bat(Path(_expand(m.group(1), dp0, env)), depth + 1)
    m = re.search(r'(?im)^\s*start\s+""\s+("([^"]+\.exe)"|(\S+\.exe))(.*)$', text) or re.search(r'(?im)^\s*"(%\w+_EXE%)"()()(.*)$', text)
    if not m:
        return {"build": "", "how": "not recorded yet", "log": "", "args": [], "env": {}}
    exe = Path(_expand(m.group(2) or m.group(3) or m.group(1), dp0, env))
    exe = exe if exe.is_absolute() else dp0 / exe
    rest = m.group(4)
    lg = re.search(r'--log\s+"([^"]+)"', rest)
    dd = re.search(r'--data-directory\s+"([^"]+)"', rest)
    log = Path(_expand(lg.group(1), dp0, env)) if lg else Path(_expand(dd.group(1), dp0, env)) / "logs" / "port.log" if dd else exe.parent / "port.log"
    return {"build": str(exe), "how": "the build in the game's folder", "log": str(log), "args": _tokens(rest, dp0, env),
            "env": {k: v for k, v in env.items() if k.startswith("XB_")}}


def bat_of(game):
    b = Path(game["dir"]) / BAT if game.get("dir") else None
    return b if b and b.is_file() else None


def command(game, state=None):
    """(argv, cwd, shown): the .bat run by cmd in the game's root folder, in a console window of its own, as a double-click runs it.
    state: a save state file: the .bat passes its arguments on to the game (%*), and the kit loads it at start (port/base/save_state_slots.c,
    --state-load VB:FILE; on Dreamcast the state replays from boot, port/runtime/dc_state.c, so VB 1)."""
    b = bat_of(game)
    if not b:
        raise ValueError("This game has no launcher in its folder yet, so there is nothing to start.")
    if state:
        line = 'cmd.exe /s /c ""%s" --state-load "1:%s""' % (BAT, state)
        return line, str(b.parent), '%s   (in %s, a normal window, no time limit)' % (line, b.parent)
    return ["cmd.exe", "/c", BAT], str(b.parent), 'cmd /c "%s"   (in %s, a normal window, no time limit)' % (BAT, b.parent)


def states_dir(game):
    """The game's save-state folder: <data>/states, <data> being the folder of the log the .bat names (data/logs/port.log)."""
    b = bat_of(game)
    lg = Path(read_bat(b)["log"]) if b else None
    return lg.parent.parent / "states" if lg and lg.parent.name.lower() == "logs" else None


def states(game):
    """The save states in that folder, newest first: [{name, path, size, when}]. He picks one; a typed path is never taken."""
    d = states_dir(game)
    fs = sorted(d.glob("*.state"), key=lambda p: -p.stat().st_mtime) if d and d.is_dir() else []
    return [{"name": f.name, "path": str(f), "size": f.stat().st_size, "when": time.strftime("%Y-%m-%d %H:%M", time.localtime(f.stat().st_mtime))} for f in fs[:50]]


# --- processes by PID: a snapshot of (pid, parent pid) and each one's start time, so a reused PID is not taken for his game ---
class _PE(ctypes.Structure):
    _fields_ = [("dwSize", W.DWORD), ("cntUsage", W.DWORD), ("th32ProcessID", W.DWORD), ("th32DefaultHeapID", ctypes.c_void_p),
                ("th32ModuleID", W.DWORD), ("cntThreads", W.DWORD), ("th32ParentProcessID", W.DWORD), ("pcPriClassBase", ctypes.c_long),
                ("dwFlags", W.DWORD), ("szExeFile", ctypes.c_char * 260)]


def _procs():
    k = ctypes.windll.kernel32
    k.CreateToolhelp32Snapshot.restype = W.HANDLE
    snap, out = k.CreateToolhelp32Snapshot(2, 0), {}
    e = _PE()
    e.dwSize = ctypes.sizeof(_PE)
    ok = k.Process32First(snap, ctypes.byref(e))
    while ok:
        out[e.th32ProcessID] = e.th32ParentProcessID
        ok = k.Process32Next(snap, ctypes.byref(e))
    k.CloseHandle(snap)
    return out


def _born(pid):
    """The process's start time (seconds since 1970), or None when it cannot be read."""
    k = ctypes.windll.kernel32
    k.OpenProcess.restype = W.HANDLE
    h = k.OpenProcess(0x1000, False, pid)
    if not h:
        return None
    c, x, kt, ut = W.FILETIME(), W.FILETIME(), W.FILETIME(), W.FILETIME()
    ok = k.GetProcessTimes(h, ctypes.byref(c), ctypes.byref(x), ctypes.byref(kt), ctypes.byref(ut))
    k.CloseHandle(h)
    return ((c.dwHighDateTime << 32 | c.dwLowDateTime) / 1e7 - 11644473600) if ok else None


def tree(rec):
    """The PIDs of his game still alive: the .bat's PID and every process started under it since the click."""
    ps, t0, alive = _procs(), rec["started"] - 2, []
    todo = [rec["pid"]]
    while todo:
        p = todo.pop()
        b = _born(p) if p in ps else None
        if b is not None and b >= t0:
            alive.append(p)
        todo += [c for c, par in ps.items() if par == p and c not in alive and c not in todo and (_born(c) or 0) >= t0]
    return sorted(set(alive))


def status(game):
    """The last game he started from here: {pid, started, build, how, log, running, ended} or None."""
    rec = _read(DATA / (game["id"] + ".json"))
    if not rec:
        return None
    if not rec.get("ended"):
        if tree(rec):
            return dict(rec, running=True)
        rec["ended"] = time.time()
        _write(game["id"], rec)
    return dict(rec, running=False)


def start(game, state=None):
    with LOCK:
        s = status(game)
        if s and s["running"]:
            raise ValueError("The game is already running from here. Stop it first, or close it.")
        if state and state not in [x["path"] for x in states(game)]:
            raise ValueError("That save state is no longer in the game's save-state folder.")
        argv, cwd, shown = command(game, state)
        info = read_bat(bat_of(game))
        p = subprocess.Popen(argv, cwd=cwd, creationflags=0x00000010)  # CREATE_NEW_CONSOLE: a normal window, as a double-click
        rec = {"pid": p.pid, "started": time.time(), "bat": str(bat_of(game)), "shown": shown, **info, "ended": None, "state": state or ""}
        _write(game["id"], rec)
        return dict(rec, running=True)


def stop(game):
    """Ends his game: the recorded PID's tree only (taskkill /PID n /T /F each), never by name."""
    with LOCK:
        rec = _read(DATA / (game["id"] + ".json"))
        if not rec or rec.get("ended"):
            raise ValueError("The game is not running from here.")
        for p in tree(rec):
            subprocess.run(["taskkill", "/PID", str(p), "/T", "/F"], capture_output=True, timeout=60)
        rec["ended"] = time.time()
        _write(game["id"], rec)


def log_now(game):
    """The game's log of the last start from here, for an answer or a report: the named file, else the newest .log in its folder."""
    rec = _read(DATA / (game["id"] + ".json"))
    if not rec or not rec.get("log"):
        return ""
    lg = Path(rec["log"])
    if not lg.is_file() and lg.parent.is_dir():
        logs = sorted(lg.parent.glob("*.log"), key=lambda p: p.stat().st_mtime)
        lg = logs[-1] if logs else lg
    return str(lg)


def info(game):
    """What the Start the game button shows: {ok, why, det, shown, run}. Off only when the game has no Start Game.bat."""
    try:
        argv, cwd, shown = command(game)
    except ValueError as e:
        return {"ok": False, "why": str(e), "det": "No %s in %s." % (BAT, game.get("dir") or "a game folder"), "shown": "", "run": None}
    b = read_bat(bat_of(game))
    d = states_dir(game)
    return {"ok": True, "why": "", "shown": shown, "build": b["build"], "how": b["how"], "log": b["log"], "run": status(game),
            "state_shown": command(game, str((d or Path("<states>")) / "<the linked file>"))[2],
            "state_det": "Save states are listed from %s. The .bat passes --state-load 1:FILE on to the game (port/base/save_state_slots.c; "
                         "a state from another build of the same game loads with a note in the log, one from another game is refused)." % (d or "no save-state folder")}
