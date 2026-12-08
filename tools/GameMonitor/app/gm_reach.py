"""Game Monitor: does a machine he added still answer? Every bounded ssh call the app makes to it (gm_remote.ssh) counts here: an answer resets
it, a call that timed out or could not connect adds one. MISSES calls in a row make the machine "not answering": its card says so instead of
ready, the queue and the Raw C chain start nothing there, and the game in progress is shown as last heard of, not as running. The first
answer after that ends it, and the next read of each run adopts what is still alive there (gm_alive.py).

The AWS queue test (2026-12-04): from about 00:54 the server reset every ssh connection right after key exchange while AWS showed it running,
and after a restart of the app the page still said "Onboard is running on the server", "ready" and "Working on Slave Zero" although nothing
had answered since 00:53:54. The count is kept in GM_DATA/machines/<name>.reach.json, so a restart of the app keeps it.

Nearest existing: gm_cloud.seen (when a rented server last answered; read for its idle cost) - it records answers only, so a server that went
silent looked the same as one that was not asked; gm_hostjobs.check (the machine's card) - only on his press.
"""
import json
import os
import threading
import time

import gm_hosts

MISSES = 3  # failed calls in a row (the queue reads every 30 s: about a minute and a half)
LOCK = threading.Lock()


def _file(name):
    return gm_hosts.CACHE / (gm_hosts.safe(name) + ".reach.json")


def get(name):
    try:
        return json.loads(_file(name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _put(name, d):
    if os.environ.get("GM_READONLY"):
        return
    gm_hosts.CACHE.mkdir(parents=True, exist_ok=True)
    __import__("gm_runguard").write_json(str(_file(name)), d)  # a reader holding it open is waited out


def _name(host):
    m = gm_hosts.by_host(host)
    return m["name"] if m and not m.get("builtin") else None


def answered(host):
    name = _name(host)
    if not name:
        return
    with LOCK:
        d = get(name)
        if d.get("fails") or time.time() - d.get("last_ok", 0) > 60:  # written at most once a minute while all is well
            back = d.get("fails", 0) >= MISSES
            _put(name, {"fails": 0, "last_ok": time.time(), "back_at": time.time() if back else d.get("back_at")})
            if back:
                __import__("gm_qlog").machine(name, "answers again after %d failed calls" % d["fails"])


def missed(host, why):
    name = _name(host)
    if not name:
        return
    with LOCK:
        d = get(name)
        d.update(fails=d.get("fails", 0) + 1, last_fail=time.time(), why=str(why)[:300])
        d.setdefault("first_fail", d["last_fail"])
        if d["fails"] == 1:
            d["first_fail"] = d["last_fail"]
        _put(name, d)
    __import__("gm_qlog").machine(name, "call %d in a row failed: %s" % (d["fails"], why))


def down(name):
    """The one line when the machine has stopped answering, else ''."""
    d = get(name)
    if d.get("fails", 0) < MISSES:
        return ""
    m = gm_hosts.get(name) or {}
    who = "The server" if m.get("cloud") else name
    return "%s has stopped answering (since %s). The game in progress may still be running there." % (who, last_heard(name))


def recover(name):
    """A rented server that stopped answering: its address is read again (describe-instances: free, read only) at most every 2 minutes, and a
    new one is tried at once with one short call, whose answer ends the count. On 2026-12-04 AWS stopped and restarted the server at 08:20-08:22
    with a new address; nothing read it until 08:37, because the queue looked up the address only while the server still answered."""
    import gm_cloud
    if get(name).get("fails", 0) < MISSES or not gm_cloud.server(name) or gm_cloud.BUSY.get(name) or gm_cloud.dry():
        return
    old = gm_cloud.state(name).get("ip")

    def then(new):  # in the look's own thread, with the probe: the queue's lock and the app's loop never wait on either
        if new.get("aws_state") == "running" and new.get("ip") and new.get("ip") != old:
            __import__("gm_qlog").machine(name, "running again at a new address (%s): trying it" % new["ip"])
            m = gm_hosts.get(name)
            __import__("gm_remote").ssh(m["host"], gm_cloud.PROBE, {"games": gm_hosts.games_of(m) or ""}, 60)
    gm_cloud.look_soon(name, 120, then)


def restarted_since(name, t):
    """True when the rented server was started again after time t (by AWS or anyone): a run it lost then was cut off, not failed."""
    return any((s.get("start") or 0) > t for s in __import__("gm_cloud").state(name).get("sessions") or [])


def taken_line(name, t, spot=None):
    """The queue's line for a run AWS cut off: the take-back's time from the watcher's note, else the server's recorded stop after t."""
    stops = [s["stop"] for s in __import__("gm_cloud").state(name).get("sessions") or [] if (s.get("stop") or 0) > t]
    at = (spot or {}).get("noticed") or (stops[0] if stops else None)
    return "AWS took the server back at %s; it resumes when the server returns." % (time.strftime("%H:%M", time.localtime(at)) if at else last_heard(name))


def last_heard(name):
    """HH:MM of the last answer: this count's own, else gm_cloud's (recorded by every answered call before this file existed), else the first miss."""
    d = get(name)
    t = d.get("last_ok") or __import__("gm_cloud").state(name).get("seen") or d.get("first_fail")
    return time.strftime("%H:%M", time.localtime(t)) if t else "?"
