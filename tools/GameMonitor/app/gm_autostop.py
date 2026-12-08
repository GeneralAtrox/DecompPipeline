"""Game Monitor: "Shut this machine down when a run finishes", for a machine he added and marked so (gm_hosts stop_when_done; a rented
cloud server costs money while it is on). The user approved it 2026-12-03. Never for the Main laptop, laptop2 or MAGNUS: their entries
cannot hold the option, and shutdown_argv asserts it.

tick() (from gm_auto.loop, every few seconds) shuts such a machine down once, when all of these hold:
- a step's run on it ended (finished, failed, timed out or stopped) after the option was turned on. The run on this laptop is the
  onboarding tool's --host route, which ends only after the remote verdicts (and a passing boot's build) are copied back, so its end
  means the results are here;
- no run of any game is going on it (as the machine it runs on, or as a helper in "also"), and no set-up of it is going;
- the step will not carry on there by itself: no Raw C chain (gm_chain.py) and no automatic route (gm_auto.py) of that game is on
  and pointed at it, so a chain of steps shuts it down only after its last one;
- he did not tick "Keep it on this time" for that run (the run record's keep_on; a chain keeps the tick of the press that began it).
Then one bounded ssh call: shutdown /s /t 60 /c "Game Monitor: run finished". The machine's status becomes "off" with the plain line, so
the next step on it waits until he starts it and presses Check this machine. A read-only copy of the app (GM_READONLY) sends nothing.

Nearest existing: gm_chain.py tick (decides after a run ends whether the next press starts) - that keeps work going; this ends the
machine once nothing more will go, from the same run records. gm_remote.ssh runs a Python script there; shutdown needs no Python.
"""
import json
import os
import subprocess
import threading
import time

import gm_hosts

SECONDS = 60  # the ssh call's bound
GRACE = 30  # seconds after a run ends before deciding, so a chain's next press has started by then
RETRY_S = (60, 120, 300, 600)  # a stop that failed is sent again after these waits, then every 10 minutes until it works or he starts it


def shutdown_argv(name, pressed=False):
    """The exact command sent: Windows' shutdown, or a Linux server's (its ssh user may sudo with no password, as machine_setup.sh sets up).
    Asserts the machine is one he added and marked stop_when_done (never a built-in one); pressed: his Stop server, which needs no mark."""
    m = gm_hosts.get(name)
    assert m and not m["builtin"] and (pressed or m.get("stop_when_done") is True), "no shutdown for %s: its entry has no stop_when_done" % name
    off = "sudo -n shutdown -h +1 'Game Monitor: stopped'" if gm_hosts.os_of(name) == "linux" else 'shutdown /s /t 60 /c "Game Monitor: run finished"'
    return ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", m["host"], off]


def ssh_off(name, pressed=True):
    """(ok, what ssh said): the shutdown sent over ssh, bounded. gm_cloud.stop's way when the AWS call fails (no sign-in here). A server
    launched with "terminate on shutdown" would be deleted by this: the app's launch files set stop, never terminate."""
    argv = shutdown_argv(name, pressed)
    try:
        r = subprocess.run(argv[:1] + __import__("gm_cloud").opts(argv[-2]) + argv[1:], capture_output=True, text=True, timeout=SECONDS,
                           creationflags=0x08000000 if os.name == "nt" else 0)
        return r.returncode == 0, (r.stderr or r.stdout).strip()[-300:]
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, str(e)


def off_line(name):
    where = "the AWS console" if "aws" in (name + " " + str((gm_hosts.get(name) or {}).get("host", ""))).lower() else "its cloud console"
    return "%s was shut down to save cost. Start it in %s before the next run." % (name, where)


def _state_p(name):
    return gm_hosts.CACHE / (gm_hosts.safe(name) + ".autostop.json")


def _state(name):
    try:
        return json.loads(_state_p(name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _put(name, st):
    gm_hosts.CACHE.mkdir(parents=True, exist_ok=True)
    _state_p(name).write_text(json.dumps(st, indent=1), encoding="utf-8")


def _carries_on(gid, name):
    """True when this game's Raw C chain or automatic route will start another step on that machine by itself."""
    import gm_auto
    import gm_chain
    c = gm_chain.load(gid) or {}
    if c.get("on") and c.get("machine") == name:
        return True
    try:
        a = json.loads((gm_auto.DATA / ("game-%s.json" % gid)).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return bool(a.get("on") and not a.get("pause"))


def due(name, runs=None):
    """(the run whose end shuts the machine down, '') or (None, why not now)."""
    import gm_hostjobs
    import gm_machines
    m = gm_hosts.get(name)
    if not m or m["builtin"] or not m.get("stop_when_done"):
        return None, "not marked"
    if __import__("gm_srvqueue").holds(name):
        return None, "its queue carries on there"
    if __import__("gm_srvretry").kept_on(name)[0]:
        return None, "results there are not brought back yet"
    runs = gm_machines.all_runs() if runs is None else runs
    mine = [r for r in runs if r["machine"] == name or name in (r.get("also") or [])]
    if any(r["state"] == "running" for r in mine):
        return None, "a run is going there"
    if (gm_hostjobs.setup_view(name) or {}).get("running"):
        return None, "its set-up is going"
    st = _state(name)
    starts = (__import__("gm_cloud").state(name).get("starts") or [{}])[-1].get("at", 0)  # his Start server after those runs ended: he wants it on
    cs = __import__("gm_cloud").state(name) if st.get("retry") and __import__("gm_cloud").server(name) else {}
    if cs.get("phase") == "off" or cs.get("aws_state") in ("stopped", "terminated"):  # already off (its own idle stop, AWS, the console): nothing
        _put(name, dict(st, retry=False, tries=0, ok=True, done_at=time.time(), line="%s is off." % name))  # to send again (review round 2, A3)
        return None, "it is off"
    if st.get("retry") and st.get("failed_at", 0) > starts:  # the last stop failed (here or at the queue's end): sent again, backing off
        wait = RETRY_S[min(len(RETRY_S), max(1, st.get("tries", 1))) - 1]
        return (None, "the stop is sent again at %s" % time.strftime("%H:%M", time.localtime(st["failed_at"] + wait))) if time.time() - st["failed_at"] < wait             else ({"id": st.get("rid", ""), "gid": "", "ended": st["failed_at"]}, "")
    since = max(st.get("since", 0), st.get("done_at", 0), starts)
    ended = [r for r in mine if r.get("ended") and r["ended"] > since and r["machine"] == name]
    if not ended:
        return None, "no run has ended there since"
    last = max(ended, key=lambda r: r["ended"])
    if time.time() - last["ended"] < GRACE:
        return None, "just ended"
    if last.get("keep_on"):
        return None, "keep on this time"
    if _carries_on(last["gid"], name):
        return None, "the next step carries on there"
    return last, ""


def shut(name, rid="", why="a run finished"):
    """Sends the shutdown (bounded) and records it. Returns the plain line. Blocks on AWS / ssh: the app's loop calls shut_bg instead."""
    import gm_cloud
    if gm_cloud.server(name):  # a server with AWS details is stopped through AWS, so its time on (the cost) ends here
        try:
            gm_cloud.stop(name, why)
            ok, said = True, ""
        except ValueError as e:
            ok, said = False, str(e)
    else:
        ok, said = ssh_off(name, False)
    line = off_line(name) if ok else "%s could not be shut down by the app (%s). It is tried again in a few minutes; or switch it off in its console." % (name, said or "no answer")
    failed(name, said, rid) if not ok else _put(name, dict(_state(name), done_at=time.time(), rid=rid, ok=True, line=line, said=said, retry=False, tries=0))
    if ok:
        gm_hosts.put_status(name, {"state": "off", "plain": line, "missing": [], "at": time.time()})
    return line


_BG, _BG_LOCK = set(), threading.Lock()  # machines whose stop is going in its own thread (this process)


def shut_bg(name, rid="", why="a run finished"):
    """shut() in its own thread, one at a time a machine: a second request while one is going is dropped (the loop asks every few seconds).
    The app's loop and gm_srvqueue.LOCK never wait on AWS or ssh; both calls are bounded (gm_cloud.AWS_S, SECONDS). True when it started."""
    with _BG_LOCK:
        if name in _BG:
            return False
        _BG.add(name)

    def go():
        try:
            print("Game Monitor: %s" % shut(name, rid, why), flush=True)
        except Exception as e:  # noqa: BLE001 - kept to be sent again (due), never a crash of the app
            failed(name, str(e), rid)
        finally:
            with _BG_LOCK:
                _BG.discard(name)
    threading.Thread(target=go, daemon=True).start()
    return True


def failed(name, said, rid=""):
    """A stop that did not work (here, or gm_srvretry.queue_empty's): kept to be sent again (due), never marked done."""
    st = _state(name)
    _put(name, dict(st, failed_at=time.time(), retry=True, tries=int(st.get("tries", 0)) + 1, rid=rid, ok=False, said=said,
                    line="%s could not be stopped (%s); tried again in a few minutes." % (name, (said or "no answer")[:200])))


def tick():
    if os.environ.get("GM_READONLY"):
        return
    for m in gm_hosts.added():
        if m.get("stop_when_done"):
            run, _ = due(m["name"])
            if run:
                shut_bg(m["name"], run["id"])


def turned(name, on):
    """The option was ticked or cleared: runs that ended before now never shut it down."""
    st = _state(name)
    st["since"] = time.time() if on else st.get("since", 0)
    _put(name, st)
