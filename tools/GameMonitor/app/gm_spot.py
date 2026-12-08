"""Game Monitor: a rented AWS Spot server taken back. The watcher on the server (tools/AutoOnboard/spot_watch.ps1, machine_setup.py --spot-watch on)
writes <kit folder>/.work/spot-watch/note.json when AWS announces a take-back and asks the kit's jobs to stop; this module reads that note and
turns it into plain words.
  - Every normal read of a remote run (gm_remote.read, its STATUS script) also reads the note (gm_remote's two hook lines); a run that was going
    when AWS took the machine is marked "interrupted", not failed (gm_runs.status), and its game page says so with a Continue button (web/spot.js).
  - "Check this machine" also reads the note (and whether the watcher is on); the Machines page card shows "Taken back by AWS at ..." and a tick
    box "Watch for AWS taking this server back (Spot servers)", default off (the user, 2026-12-03: "Lets add that.").
  - A note is cleared on the machine when the next run starts there (clear), and the app keeps the last note it read in
    GM_DATA/machines/<name>.spot.json, so a laptop that slept through the event shows it at the next contact.
Nothing is read when the machine cannot be reached: the existing "can't reach: it may be switched off" sentence stays.
It patches gm_hostjobs.info and check_start from register() so that file stays as it is.

Nearest existing: gm_hostjobs.py (the idle-shutdown tick and its cached result, <name>.idle.json): same shape, another setting and another tool.
"""
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import gm_hosts
import gm_runs

HERE = Path(__file__).resolve().parent
KIT = HERE.parents[2]
_LOCK = threading.Lock()
SNIPPET = '''try:
    d["spot"] = json.load(open(P["spot"], encoding="utf-8")) if P.get("spot") else None
except (OSError, ValueError):
    d["spot"] = None
'''
PRINT = 'print("GM-REMOTE " + json.dumps(d))'
CLEAR = r'''
import glob, json, os
P = json.loads(PARAMS)
for f in [os.path.join(P["dir"], "note.json"), os.path.join(P["dir"], "stop-request")] + glob.glob(os.path.join(P["dir"], "ack", "*")):
    try:
        os.remove(f)
    except OSError:
        pass
print("GM-REMOTE " + json.dumps({"ok": True}))
'''


def with_note(status_script):
    """gm_remote.STATUS with one more read in it: the note file named by P["spot"] (no extra ssh call per poll)."""
    assert PRINT in status_script
    return status_script.replace(PRINT, SNIPPET + PRINT)


def folder(machine):
    """The watcher's folder on that machine (<kit folder>\\.work\\spot-watch beside the kit checkout), or ''."""
    kit = gm_hosts.dp_of(machine)
    p = gm_hosts.R.rp(kit) if kit else None
    return str(p.parent.parent / ".work" / "spot-watch") if p is not None and p.parent.name == ".work" else ""


def note_file(machine):
    f = folder(machine)
    return gm_hosts.R.rjoin(f, "note.json") if f else ""


def _cache(machine):
    return gm_hosts.CACHE / (gm_hosts.safe(machine) + ".spot.json")


def cached(machine):
    try:
        return json.loads(_cache(machine).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _put(machine, **kv):
    if os.environ.get("GM_READONLY"):
        return
    with _LOCK:
        gm_hosts.CACHE.mkdir(parents=True, exist_ok=True)
        d = dict(cached(machine), **kv)
        __import__("gm_runguard").write_json(str(_cache(machine)), d)  # a reader holding it open is waited out (Miami Vice, 2026-12-07: WinError 5)


def when(note):
    """The take-back's time as he reads it ("2:02 PM", this laptop's clock): AWS's own time when it parses, else when the watcher noticed."""
    t = note.get("noticed_epoch") or 0
    try:
        import calendar
        t = calendar.timegm(time.strptime(str(note.get("aws_time"))[:19], "%Y-%m-%dT%H:%M:%S"))
    except (ValueError, TypeError):
        pass
    return time.strftime("%I:%M %p", time.localtime(t)).lstrip("0") if t else "an unknown time"


def run_sentence(note):
    """One plain sentence for a game's page."""
    at = when(note)
    if note.get("action") == "terminate":
        return "AWS took the server back at %s and deleted it. Anything on its disk that was not kept elsewhere is gone. Press Continue once a server is set up again." % at
    return "AWS took the server back at %s. The work done so far is saved on the server. Press Continue when the server is back." % at


def machine_line(note):
    """The Machines page's line for a note, or ''."""
    if not note:
        return ""
    if note.get("state") == "warning":
        return "AWS has warned that it may take this server back soon."
    a = note.get("action")
    return "Taken back by AWS at %s (%s)." % (when(note), "it was deleted" if a == "terminate" else "it is hibernated" if a == "hibernate" else "it will return stopped")


def seen(rec, note, shift=0):
    """What gm_remote.read adds to a run's state from the note it just read: {} or {"spot": {...}} (the run was going when AWS took the machine).
    The note is kept for the Machines page either way."""
    m = rec.get("machine")
    if m and gm_hosts.get(m) and not gm_hosts.get(m)["builtin"]:
        _put(m, note=note or None, read=time.time())
    if not note or note.get("state") != "taken" or (note.get("noticed_epoch") or 0) + shift < rec["started"] - 10:  # an earlier event's note is not this run's (shift: that clock against this one)
        return {}
    return {"spot": {"action": note.get("action"), "time": note.get("aws_time"), "noticed": note.get("noticed_epoch"), "saved": note.get("saved"), "say": run_sentence(note)}}


def clear(machine):
    """A new run starts on this machine: the old note and stop request are removed there (one short ssh call, only if a watcher or a note is known)."""
    c = cached(machine)
    d = folder(machine)
    if not d or not (c.get("on") or c.get("note")):
        return
    import gm_remote
    r = gm_remote.ssh(gm_remote.HOSTS[machine], CLEAR, {"dir": d}, 60)
    if "_fail" not in r:
        _put(machine, note=None)


def refresh(machine):
    """Check this machine: ask the watcher's state and note (machine_spot.py --status), keep them, and mark this machine's running runs."""
    m = gm_hosts.get(machine)
    if not m or m["builtin"] or not folder(machine):
        return
    sys.path.insert(0, str(KIT / "tools" / "AutoOnboard"))
    import machine_spot
    root = str(gm_hosts.R.rp(folder(machine)).parent.parent)
    try:
        d = machine_spot.status(m["host"], root=root)
    except Exception:  # noqa: BLE001 (unreachable: nothing was read, the existing sentence stays)
        return
    _put(machine, on=d["on"], running=d["running"], note=d["note"], read=time.time())
    for p in gm_runs.DATA.glob("*.json") if gm_runs.DATA.exists() else []:
        rec = gm_runs._read(p)
        if p.name.endswith(".state.json") or not rec or not rec.get("remote") or rec.get("machine") != machine:
            continue
        st = gm_runs._read(gm_runs.DATA / (rec["id"] + ".state.json")) or {}
        if st and not st.get("spot") and seen(rec, d["note"]):
            st.update(seen(rec, d["note"]))
            gm_runs.save_state(rec["id"], st)


def _tool():
    import gm_hostjobs
    return gm_hostjobs.tool()


def switch(name, on):
    """The tick: machine_setup.py --host <alias> --spot-watch on|off, then what the machine says is kept."""
    m = gm_hosts.get(name)
    ok, raw = False, ""
    try:
        r = subprocess.run([sys.executable, "-I", str(_tool()), "--host", m["host"], "--spot-watch", "on" if on else "off"], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=240, cwd=str(KIT), creationflags=0x08000000 if os.name == "nt" else 0)
        raw = ((r.stdout or "") + (r.stderr or "")).strip()
        v = next((json.loads(x[8:]) for x in reversed(raw.splitlines()) if x.startswith("VERDICT ")), None)
        ok = bool(v) and bool(v.get("spot_watch")) == on
    except (subprocess.TimeoutExpired, ValueError, OSError) as e:
        raw = str(e)
    _put(name, on=on if ok else cached(name).get("on", False), result={"ok": ok, "at": time.time(),
         "plain": ("Watching for AWS taking this server back." if on else "Not watching.") if ok else "This could not be set on the machine: %s" % (raw[-300:] or "no answer")})


SWITCHING = set()


def ensure(name):
    """A Spot server (describe-instances says so) gets its take-back watcher switched on by itself, with no hand step. On 2026-12-04 it was
    off on the 64-core run (never ticked), so AWS's 08:20 take-back went unseen and eight games were lost mid-pass. A failed switch is
    tried again after 30 minutes, not at every tick."""
    c = cached(name)
    r = c.get("result") or {}
    if name in SWITCHING or c.get("on") or not __import__("gm_cloud").state(name).get("spot") or (r and not r.get("ok") and time.time() - r.get("at", 0) < 1800):
        return
    SWITCHING.add(name)
    __import__("gm_qlog").machine(name, "a Spot server: switching its take-back watcher on")

    def go():
        try:
            switch(name, True)
        finally:
            SWITCHING.discard(name)
    threading.Thread(target=go, daemon=True).start()


def route(d):
    name = str(d.get("name", ""))
    m = gm_hosts.get(name)
    if not m or m["builtin"]:
        raise ValueError("Only a machine you added has this.")
    gm_hosts._ro()
    _put(name, result=None)
    threading.Thread(target=lambda: switch(name, bool(d.get("on"))), daemon=True).start()
    import gm_hostjobs
    return dict(gm_hostjobs.info(), said="%s: %s It is being set on the machine now." % (name, "watching for a take-back" if d.get("on") else "not watching"))


def register(gm_routes):
    import gm_hostjobs
    info0, check0 = gm_hostjobs.info, gm_hostjobs.check_start

    def info():
        d = info0()
        for m in d["machines"]:
            if not m.get("builtin"):
                c = cached(m["name"])
                m["spot"] = {"on": bool(c.get("on")), "line": machine_line(c.get("note")), "taken": bool(c.get("note")) and c["note"].get("state") == "taken",
                             "result": c.get("result"), "read": c.get("read")}
        return d

    def check_start(name):
        out = check0(name)
        threading.Thread(target=lambda: refresh(name), daemon=True).start()
        return out
    gm_hostjobs.info, gm_hostjobs.check_start = info, check_start
    gm_routes.POST["/api/hosts/spot"] = route
