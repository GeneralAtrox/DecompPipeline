"""Game Monitor: one plain log per game of everything the laptop did and heard about its server steps, complete enough to say what happened
without the server: each step's start and end, the PIDs and the plan the server gave it, every poll's answer (or failure), what was adopted
or stopped, the queue's and the chain's decisions, the machine going silent and coming back, and on any failure the last 20 lines of the
job's own log there. GM_DATA/queue-log/<game id>.log, appended; a log over 2 MB is moved to <game id>.1.log once.

The AWS queue test (2026-12-04): once the server stopped answering and was terminated, what had happened there could only be pieced
together from the run records' last cached lines.

Nearest existing: gm_runs (each run's record and its last cached state: overwritten at every read) and the job's own log on the server
(gone with the server); nothing kept the sequence here.
"""
import os
import threading
import time
from pathlib import Path

DIR = Path(os.environ.get("GM_DATA") or Path(__file__).resolve().parent.parent / ".data") / "queue-log"
CAP = 2 << 20
_L = threading.Lock()


def note(gid, text):
    """One timestamped line in the game's log (never raises: the log must not stop the queue)."""
    if not gid or os.environ.get("GM_READONLY"):
        return
    try:
        with _L:
            DIR.mkdir(parents=True, exist_ok=True)
            p = DIR / (gid + ".log")
            if p.exists() and p.stat().st_size > CAP:
                os.replace(p, DIR / (gid + ".1.log"))
            with open(p, "a", encoding="utf-8") as f:
                for i, ln in enumerate(str(text).splitlines() or [""]):
                    f.write("%s %s%s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), "  | " if i else "", ln))
    except OSError:
        pass


def machine(name, text):
    """A machine's event (it stopped answering, it answers again) in the log of every game in flight on its queue."""
    try:
        import gm_srvqueue
        for i in gm_srvqueue.load(name)["items"]:
            if i["state"] in gm_srvqueue.ACTIVE:
                note(i["gid"], "%s: %s" % (name, text))
    except (ImportError, OSError, ValueError, KeyError):
        pass


def poll(rec, cache, d):
    """One line per read of a running remote job, and its last log lines when it ended badly."""
    beat_age = round(cache["checked"] - cache["beat"]) if cache.get("beat") else None
    bits = ["poll %s: beat %s s ago" % (rec["id"], beat_age), "supervisor %s" % cache.get("runner"), "child %s" % cache.get("child")]
    if cache.get("ended"):
        bits.append("ENDED rc %s%s%s" % (cache.get("rc"), " timeout" if cache.get("timeout") else "", " lost" if cache.get("lost") else ""))
    if d.get("alive") is not None:
        bits.append("alive there: %s" % (", ".join("%s %s" % (a["pid"], a["name"]) for a in d["alive"][:8]) or "nothing"))
    if cache.get("adopted"):
        bits.append("followed since %s" % time.strftime("%H:%M:%S", time.localtime(cache["adopted"]["since"])))
    note(rec["gid"], ", ".join(bits))
    if cache.get("ended") and (cache.get("rc") != 0 or cache.get("timeout") or cache.get("lost")):
        note(rec["gid"], "the job's own log there, last 20 lines:\n" + "\n".join(d.get("tail") or ["(none)"]))
        if cache.get("trace"):
            note(rec["gid"], "its supervisor's trace:\n" + "\n".join(cache["trace"]))
