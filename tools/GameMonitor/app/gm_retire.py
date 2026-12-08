"""A new start of the Game Monitor closes every copy already running, so only one ever serves his data.

The user, 2026-12-03: "Can you make the game monitor bat close existing servers first, before making the new one."
Before this a start asked only the copy on its own port to stop (server.retire_older); a copy on the next port (a start
made while the first port was still held) or one that did not answer stayed, and two copies then shared one data
folder, which is not safe (run records and chains have no single-instance guard).

retire(port) finds every process listening on port..port+SPAN-1 whose command line is this app's server.py, asks each
to stop (/api/quit: its runs are detached and carry on), waits for the ports to close, and ends by process id any that
did not answer. Only that one process is ended, never its children (the runs) and never by name. A read-only copy
(GM_READONLY, an agent's page check) retires nothing.
Only a copy that serves the SAME data folder as the one starting is closed (the user's double-click twice): another agent's
proof server on its own copy of the data, a few ports away, is left running. A copy's data folder is read from its process
environment (GM_DATA, else the .data folder beside its server.py); one that cannot be read is left alone and named in the lines.
Nearest existing: server.retire_older - it asked one port and could not end a copy that did not answer; kept here so
server.py stays within its line cap.
"""
import os
import time
import urllib.request

SPAN = 20  # server.main tries this many ports from --port


def _norm(p):
    return os.path.normcase(os.path.abspath(str(p))).rstrip("\\/")


def my_data():
    return _norm(os.environ.get("GM_DATA") or os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, ".data"))


def data_of(proc, cmd):
    """The data folder a running copy uses, normalised, or None when its environment cannot be read."""
    try:
        env = proc.environ()
    except Exception:  # access denied, process gone, psutil too old
        return None
    if env.get("GM_DATA"):
        return _norm(env["GM_DATA"])
    for a in proc.cmdline():
        if a.replace("\\", "/").lower().endswith("server.py"):
            return _norm(os.path.join(os.path.dirname(os.path.abspath(a)), os.pardir, ".data"))
    return None


def copies(port, others=None):
    """{port: pid} of the other running copies of this app that use this start's data folder (psutil missing: {}, the
    caller asks the first port only). Copies on another data folder are skipped; those whose folder cannot be read are
    added to the list `others` as plain lines when it is given."""
    try:
        import psutil
    except ImportError:
        return {}
    out, mine = {}, my_data()
    for c in psutil.net_connections(kind="tcp"):
        if c.status != psutil.CONN_LISTEN or not c.laddr or not port <= c.laddr.port < port + SPAN:
            continue
        if not c.pid or c.pid == os.getpid():
            continue
        try:
            cmd = [a.replace("\\", "/").lower() for a in psutil.Process(c.pid).cmdline()]
        except (psutil.Error, OSError):
            continue
        if any(a.endswith("server.py") for a in cmd) and "python" in os.path.basename(cmd[0] if cmd else ""):
            d = data_of(psutil.Process(c.pid), cmd)
            if d is None:
                if others is not None:
                    others.append("A Game Monitor on port %d was left running: its data folder could not be read." % c.laddr.port)
            elif d == mine:
                out[c.laddr.port] = c.pid
    return out


def ask(port):
    try:
        q = urllib.request.Request("http://127.0.0.1:%d/api/quit" % port, data=b"{}",
                                   headers={"X-GM": "1", "Content-Type": "application/json"})
        urllib.request.urlopen(q, timeout=3).read()
    except (OSError, ValueError):
        pass  # nothing there, or a copy that cannot be asked: ended by id below if it is one of ours


def retire(port, wait_s=6.0):
    """Close every other copy. Returns the plain lines to print (what was closed, what could not be)."""
    if os.environ.get("GM_READONLY"):
        return []
    skipped = []
    found = copies(port, skipped)
    try:
        import psutil
    except ImportError:
        psutil = None
    for p in sorted(found) or ([port] if psutil is None else []):
        ask(p)
    if not found:
        if psutil is None:
            time.sleep(1.5)  # no process list: give a copy on the first port the time it had before
        return sorted(set(skipped))
    said, end = [], time.monotonic() + wait_s
    while time.monotonic() < end and copies(port):
        time.sleep(0.3)
    for p, pid in sorted(copies(port).items()):
        if found.get(p) != pid:
            continue  # not the copy that was asked
        try:
            proc = psutil.Process(pid)
            proc.terminate()  # this process only: its runs are separate processes and carry on
            proc.wait(5)
            said.append("An older Game Monitor (port %d) did not answer and was closed." % p)
        except (psutil.Error, OSError) as e:
            said.append("An older Game Monitor (port %d, process %d) could not be closed: %s. Close its window by hand." % (p, pid, e))
    closed = len(found) - len([s for s in said if "could not" in s])
    if closed and not said:
        said.append("Closed %d older Game Monitor%s." % (closed, "" if closed == 1 else "s"))
    return said + sorted(set(skipped))
