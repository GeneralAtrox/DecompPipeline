"""Game Monitor: a server's own memory reading, shown under its queue; the queue starts the next game only when the server
reports room. The server decides (core/admit.py, on that machine: one limiter, on real memory, asked as each Ghidra worker
or judge job starts); this laptop only asks and reads. The user, 2026-12-05: "Why have 4 limiters when you can just let the
computer decide?"

The read rides on gm_remote's STATUS call for each game in flight: no ssh call of its own. A further game starts while the
memory free there beyond the buffer holds one more game's own processes (core/admit.GAME_MB each); its workers and jobs
are then admitted one by one like every other game's. His "Games at the same time" is the most. With no fresh read (the
queue's first game) one game starts. A server whose queue is off says so, and the queue keeps his number as before.

Nearest existing: gm_stream.py and gm_spot.py - each adds its own read to the same STATUS call this way; neither sizes the queue.
gm_hosts.at_once - his number, now the most the server's own limit may reach.
"""
import json
import os
import threading
import time

import gm_hosts

DATA = gm_hosts.DATA / "autoscale"
FRESH_S = 600  # an older read is not used to start a game (the server may have restarted since)
SETTLE_S = 60  # a game's own processes are in a memory read taken this long after it started there
ASK_S = 25  # the sizing rides on one STATUS read a machine in this time (want)
CORES_PER_GAME, MB_PER_GAME = 8, 8192  # the fallback when the server's sizing is off: a game per 8 cores and 8 GB
ASKED, _ASK = {}, threading.Lock()  # machine -> when a STATUS read last carried its sizing (this process); the poll's threads share it
PRINT = 'print("GM-REMOTE " + json.dumps(d))'
SNIPPET = r'''
if P.get("dp"):  # the machine's own memory reading and status line (core/admit; gm_scale.py)
    try:
        sys.path.insert(0, P["dp"])
        from core import admit, toolcfg
        d["scale"] = admit.report(toolcfg.load(P["dp"]))
    except Exception as e:  # noqa: BLE001 - the queue sizes from the machine's cores and memory instead
        d["scale"] = {"on": False, "error": repr(e)[:200]}
    if not d["scale"].get("on"):  # sizing off or broken there: the queue's own fallback reads cores and memory (gm_scale.fallback)
        d["scale"]["cores"] = os.cpu_count() or 1
        try:
            import psutil
            vm = psutil.virtual_memory()
            d["scale"].update(avail_mb=vm.available / 2**20, total_mb=vm.total / 2**20)
        except Exception:  # noqa: BLE001 - no psutil there: Linux's own memory file
            try:
                mi = dict(l.split(":", 1) for l in open("/proc/meminfo"))
                d["scale"].update(avail_mb=int(mi["MemAvailable"].split()[0]) / 1024, total_mb=int(mi["MemTotal"].split()[0]) / 1024)
            except Exception:  # noqa: BLE001 - cores only
                pass
'''


def with_scale(status_script):
    """gm_remote.STATUS with the server's sizing read in it."""
    assert PRINT in status_script and "import json, os, subprocess, sys, time" in status_script
    return status_script.replace(PRINT, SNIPPET.lstrip("\n") + PRINT)


def _p(machine):
    return DATA / (gm_hosts.safe(machine) + ".json")


def take(machine, scale):
    """Keeps the last read of that machine's sizing (gm_remote.read)."""
    if not machine or not isinstance(scale, dict) or os.environ.get("GM_READONLY"):
        return
    DATA.mkdir(parents=True, exist_ok=True)
    tmp = _p(machine).with_suffix(".tmp")
    tmp.write_text(json.dumps(dict(scale, read=time.time())), encoding="utf-8")
    os.replace(tmp, _p(machine))


def get(machine):
    """The last read, or None when there is none from the last FRESH_S seconds."""
    try:
        s = json.loads(_p(machine).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return s if time.time() - float(s.get("read") or 0) <= FRESH_S else None


def want(machine):
    """True when this STATUS read should carry the server's sizing (admit.report spends 0.5 s reading the cores): once per ASK_S a machine,
    not once per game in flight (27 games made 27 of them every 30 s)."""
    now = time.time()
    with _ASK:
        if now - ASKED.get(machine, 0) < ASK_S:
            return False
        ASKED[machine] = now
    return True


def fallback(s, most):
    """(games at once, the sentence) from the machine's own cores and memory when its sizing (core/admit) is off or broken there."""
    cores, mb = int(s.get("cores") or 0), float(s.get("total_mb") or 0)
    by_cores = cores // CORES_PER_GAME if cores else 1
    n = max(1, min(by_cores, int(mb // MB_PER_GAME) if mb else by_cores, most))  # memory not read there: cores alone (it was 1 game)
    why = s.get("error") or "the server's broker has no slots"
    return n, "The server's own sizing is off (%s): up to %d games at once, from its %s cores and %s GB." % (
        why[:120], n, cores or "unknown", round(mb / 1024) if mb else "unknown")


def room(machine, most, active, starting, pending=0):
    """(how many more games the queue may start now, the line that says why it is not more). One start at a time (a start that is
    going holds the next), so each new game is counted before the next is weighed. pending: games in flight that started there too
    recently for the last memory read to hold them; each is taken off the free memory as one game (game_mb) until a read after it."""
    left = most - active - starting
    if left <= 0 or starting:
        return 0, ""
    s = get(machine)
    if s is not None and not s.get("on"):
        n, why = fallback(s, most)
        return min(1, max(0, n - active)), why
    if s is None or "free_mb" not in s:  # nothing read yet: the first game only, the next once the server has been read
        return (1, "") if not active else (0, "Waiting for the server's memory reading before the next game starts.")
    free = float(s["free_mb"]) - pending * float(s.get("game_mb") or 1024)
    return (1, "") if free >= float(s.get("game_mb") or 1024) else (0, "")


def counted(machine, rec):
    """True when the last memory read was taken at least SETTLE_S after this run started its processes there (so it holds them)."""
    s = get(machine)
    if not rec or rec.get("sending") or not (rec.get("remote") or {}).get("state") or not s:
        return False
    return float(s.get("read") or 0) >= float(rec.get("begun") or rec.get("started") or 0) + SETTLE_S


def line(machine):
    """The server's one status line ('' when there is none)."""
    s = get(machine)
    return s.get("line", "") if s and s.get("on") else ""
