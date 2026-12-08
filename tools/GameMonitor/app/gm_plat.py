"""Game Monitor: the process layer of a run's supervisor, on Windows and on Linux: whether a PID runs (and is the same process), every
process with its command line, a process tree killed by PID, a child's start flags and a detached start, and the machine's memory figures.

Why: the Linux server route (.work/linux-audit/AUDIT.md area 8). Off Windows, gm_runguard's kernel32 calls returned None, so every workspace
lock holder looked dead (a second run could start on a busy workspace); gm_alive's PowerShell process list returned nothing, so "busy" and
Stop-all did nothing; the memory watchdog never ran; and gm_runner's creationflags raised ValueError at the first child. Windows keeps its
exact calls (moved here unchanged from gm_runguard and gm_runner). Linux reads /proc, not psutil: /proc gives the start time, parent,
command line, executable and memory figures this needs, and the server's `-I` Python then needs no third-party package.

Nearest existing: gm_runguard.py (it held the Windows calls inline and imports them from here now) and tools/machine_size.py (total RAM for
planning a job, not the facts of running processes).
"""
import ctypes
import os
import subprocess

WINDOWS = os.name == "nt"

# Linux only. Pasted as text into the server scripts gm_alive.FIND and gm_remote.STOP (they run as `python -I -` from stdin, without this
# folder on the path), and run here too, so the two are one text.
PROC = r'''
import os as _os, signal as _signal
def _proc_rows():
    """[{ProcessId, ParentProcessId, Name, CommandLine, ExecutablePath, _start}] of every live process, from /proc (Linux). A zombie (exited,
    not yet reaped) is not listed: it is no longer running, as Windows' STILL_ACTIVE test says."""
    rows = []
    for d in _os.listdir("/proc"):
        if not d.isdigit():
            continue
        try:
            with open("/proc/%s/stat" % d, "rb") as f:
                st = f.read().decode("utf-8", "replace")
            with open("/proc/%s/cmdline" % d, "rb") as f:
                cmd = f.read().rstrip(b"\0").replace(b"\0", b" ").decode("utf-8", "replace")
        except OSError:
            continue
        try:
            exe = _os.readlink("/proc/%s/exe" % d)
        except OSError:
            exe = ""
        rest = st[st.rindex(")") + 2:].split()  # fields 3.. of stat; the name (field 2) may hold spaces and brackets
        if rest[0] in ("Z", "X"):
            continue
        rows.append({"ProcessId": int(d), "ParentProcessId": int(rest[1]), "Name": st[st.index("(") + 1:st.rindex(")")],
                     "CommandLine": cmd, "ExecutablePath": exe, "_start": int(rest[19])})
    return rows
def _proc_cmdline(pid):
    """Linux: the process's command line, its arguments joined by spaces ("" when it is gone)."""
    try:
        with open("/proc/%d/cmdline" % int(pid), "rb") as f:
            return f.read().rstrip(b"\0").replace(b"\0", b" ").decode("utf-8", "replace")
    except (OSError, ValueError):
        return ""
def _proc_kill_tree(pid):
    """Linux: pid and every process under it, by parent links (never by name): all stopped first, so none starts a child after the list
    was taken, then all killed. The number of processes signalled."""
    kids, todo, tree = {}, [int(pid)], []
    for x in _proc_rows():
        kids.setdefault(x["ParentProcessId"], []).append(x["ProcessId"])
    while todo:
        p = todo.pop()
        if p not in tree:
            tree.append(p)
            todo.extend(kids.get(p, []))
    for sig in (_signal.SIGSTOP, _signal.SIGKILL):
        for p in tree:
            try:
                _os.kill(p, sig)
            except OSError:
                pass
    return len(tree)
'''
exec(PROC, globals())  # noqa: S102 - our own text, the same one the server scripts paste


def created(pid):
    """The process's creation time (Windows: FILETIME as an int; Linux: its start in clock ticks since boot), or None when it is not running
    (or cannot be read)."""
    if not pid:
        return None
    if not WINDOWS:
        try:
            with open("/proc/%d/stat" % int(pid), "rb") as f:
                st = f.read().decode("utf-8", "replace")
        except (OSError, ValueError):
            return None
        rest = st[st.rindex(")") + 2:].split()
        return None if rest[0] in ("Z", "X") else int(rest[19])
    k = ctypes.windll.kernel32
    h = k.OpenProcess(0x1000, 0, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return None
    try:
        code, t = ctypes.c_ulong(), [ctypes.c_ulonglong() for _ in range(4)]
        if not k.GetExitCodeProcess(h, ctypes.byref(code)) or code.value != 259:  # STILL_ACTIVE
            return None
        return t[0].value if k.GetProcessTimes(h, *(ctypes.byref(x) for x in t)) else None
    finally:
        k.CloseHandle(h)


class _PE(ctypes.Structure):  # PROCESSENTRY32W
    _fields_ = [("dwSize", ctypes.c_ulong), ("cntUsage", ctypes.c_ulong), ("pid", ctypes.c_ulong), ("heap", ctypes.c_size_t),
                ("mod", ctypes.c_ulong), ("threads", ctypes.c_ulong), ("ppid", ctypes.c_ulong), ("pri", ctypes.c_long),
                ("flags", ctypes.c_ulong), ("exe", ctypes.c_wchar * 260)]


def _links():
    """{parent pid: [(pid, exe name)]} of every process."""
    kids = {}
    if not WINDOWS:
        for x in _proc_rows():
            kids.setdefault(x["ParentProcessId"], []).append((x["ProcessId"], x["Name"]))
        return kids
    k = ctypes.windll.kernel32
    k.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    snap = k.CreateToolhelp32Snapshot(2, 0)
    e = _PE()
    e.dwSize = ctypes.sizeof(_PE)
    try:
        ok = k.Process32FirstW(ctypes.c_void_p(snap), ctypes.byref(e))
        while ok:
            kids.setdefault(e.ppid, []).append((e.pid, e.exe))
            ok = k.Process32NextW(ctypes.c_void_p(snap), ctypes.byref(e))
    finally:
        k.CloseHandle(ctypes.c_void_p(snap))
    return kids


def descendants(root):
    """[(pid, exe)] of every process under root (a process snapshot: parent links, no names matched)."""
    kids = _links()
    out, todo = [], [root]
    while todo:
        for pid, exe in kids.get(todo.pop(), []):
            if pid not in (p for p, _ in out) and pid != root:
                out.append((pid, exe))
                todo.append(pid)
    return out


def memory():
    """(free physical %, commit used %) of this machine, or None.

    Linux has no enforced commit limit (overcommit: Committed_AS passes CommitLimit in normal work, a JVM reserves its whole heap), so its
    second figure is what is really in use, RAM and swap together, out of both: the pressure Windows' commit charge stands for."""
    if not WINDOWS:
        try:
            with open("/proc/meminfo", encoding="ascii", errors="replace") as f:
                m = {ln.split(":")[0]: int(ln.split()[1]) for ln in f if len(ln.split()) >= 2 and ln.split()[1].isdigit()}
        except OSError:
            return None
        total, avail = m.get("MemTotal"), m.get("MemAvailable")
        if not total or avail is None:
            return None
        swap, sfree = m.get("SwapTotal", 0), m.get("SwapFree", 0)
        return 100.0 * avail / total, 100.0 * (total - avail + swap - sfree) / (total + swap)

    class M(ctypes.Structure):
        _fields_ = [("len", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [(n, ctypes.c_ulonglong) for n in ("total", "avail", "ptotal", "pavail", "vtotal", "vavail", "x")]
    m = M()
    m.len = ctypes.sizeof(M)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)) or not m.total or not m.ptotal:
        return None
    return 100.0 * m.avail / m.total, 100.0 * (m.ptotal - m.pavail) / m.ptotal


def kill_tree(pid):
    """pid and its tree, by PID, never by name."""
    if WINDOWS:
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=60)
    else:
        _proc_kill_tree(pid)


def _below_normal():
    os.nice(10)  # Linux: the child at a lower priority, as Windows' BELOW_NORMAL_PRIORITY_CLASS


def child_flags():
    """Popen's arguments for a supervised child: no window, below-normal priority."""
    if WINDOWS:
        return {"creationflags": 0x08000000 | 0x00004000}  # CREATE_NO_WINDOW, BELOW_NORMAL_PRIORITY_CLASS
    return {"preexec_fn": _below_normal}


def spawn_detached(argv, cwd):
    """Linux: argv started outside the caller's session (it outlives the ssh call that started it), below-normal priority, no terminal; its
    PID. Windows' gm_remote.START does this through WMI Win32_Process.Create and does not come here."""
    assert not WINDOWS, "spawn_detached is the Linux route; Windows starts through WMI (gm_remote.START)"
    p = subprocess.Popen(argv, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True, preexec_fn=_below_normal, close_fds=True)
    return p.pid
