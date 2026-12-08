"""Game Monitor: what of a game's work is alive on a machine he added, asked of the machine itself, never of this laptop's records.

The AWS queue test (2026-12-04): a Raw C pass's heartbeat stopped while its translate ran on, the app counted the pass as lost after 60 s and
started a second pass on the same workspace (Ghidra LockException), and Stop said "nothing is running for this game" while the first pass's
translate was still alive there. So before a new step starts for a game (gm_remote's START), when a run's heartbeat goes stale (STATUS) and
when he presses Stop, the machine lists every process whose command line names that game's folder there (by PID, never by image name; a
program that lives inside the folder - the game itself - is not counted) and reads the workspace lock its supervisor holds (gm_runguard.py).

Nearest existing: gm_probe.py (one ssh call that finds autoonboard.py processes of a project folder for the --host route) - it matches one
script name and kills only those; this counts every process naming the folder (the translate's children, the Ghidra slot servers) and
waits until they are gone. gm_remote.py's STOP killed only the supervisor's own tree by its recorded PID, so an orphaned child lived on.
"""
import time
import gm_hosts
import gm_plat

# Server side: pasted into gm_remote's START and STATUS scripts and into STOP_ALL (needs json, os, subprocess imported there). On Linux the
# process list and the tree kill read /proc (gm_plat.PROC, pasted with it); Windows keeps PowerShell's list and taskkill.
FIND = r'''
import re as _re
#PROC
def _kill(pid):
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, text=True, timeout=60)
    else:
        _proc_kill_tree(pid)
def _rows():
    if os.name != "nt":
        return _proc_rows()
    ps = "Get-CimInstance Win32_Process | Select-Object ProcessId, ParentProcessId, Name, CommandLine, ExecutablePath | ConvertTo-Json -Compress"
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True, text=True, errors="replace", timeout=90)
    try:
        rows = json.loads(r.stdout or "[]")
    except ValueError:
        rows = []
    return [rows] if isinstance(rows, dict) else rows
def _norm(s):
    return str(s or "").replace("/", "\\").lower().rstrip("\\")
def naming(proj, rows=None):
    """[{pid, name, cmd}] of every process whose command line names the folder proj (not one that lives inside it)."""
    p = _norm(proj)
    pat = _re.compile(_re.escape(p) + r'(?=[\\"\s]|$)')
    me = os.getpid()
    out = []
    for x in rows if rows is not None else _rows():
        cl, ex = _norm(x.get("CommandLine")), _norm(x.get("ExecutablePath"))
        if x.get("ProcessId") in (me, None) or not pat.search(cl) or ex.startswith(p + "\\"):
            continue
        out.append({"pid": x["ProcessId"], "ppid": x.get("ParentProcessId"), "name": x.get("Name"), "cmd": (x.get("CommandLine") or "")[:160]})
    return out
def lock_of(path):
    for k in range(10):
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            return None
        except (OSError, ValueError):
            time.sleep(0.1)
    return None
'''.replace("#PROC", gm_plat.PROC)

STOP_ALL = r'''
import json, os, subprocess, time
P = json.loads(PARAMS)
#FIND
killed, end = [], time.time() + P["wait"]
left = naming(P["proj"])
while left and time.time() < end:
    for x in left:  # each by its PID and that PID's tree; the newest first does not matter: /T takes the children with it
        if x["pid"] not in killed:
            _kill(x["pid"])
            killed.append(x["pid"])
    time.sleep(2)
    left = naming(P["proj"])
lk = lock_of(P["lock"])
if not left and lk:
    try:
        os.remove(P["lock"])  # its holder is gone (nothing names the folder): the lock goes with it
    except OSError:
        pass
print("GM-REMOTE " + json.dumps({"killed": killed, "left": left, "lock": lk}))
'''.replace("#FIND", FIND)


BUSY = r'''
import json, os, subprocess, time
P = json.loads(PARAMS)
#FIND
a = naming(P["proj"])
print("GM-REMOTE " + json.dumps({"busy": {"pids": [x["pid"] for x in a], "names": sorted({str(x["name"]) for x in a}), "lock": lock_of(P["lock"])} if a else None}))
'''.replace("#FIND", FIND)


def free(machine, host, proj):
    """Before anything is sent for a new step: ValueError (a "busy" sentence) when something naming the game's folder is alive there.
    gm_remote's START asks again at the moment it starts, so this only saves sending a disc to a busy workspace."""
    import gm_remote
    d = gm_remote.ssh(host, BUSY, {"proj": proj, "lock": lock_path(proj)}, 150)
    if "_fail" in d:
        raise ValueError(d["_fail"])
    if d.get("busy"):
        raise ValueError(busy_sentence(machine, d["busy"]))


def proj_of(rec):
    """The game's folder on that machine: the record's own, else three levels up from its state file (<proj>/.work/gm-runs/<id>.state.json)."""
    rm = rec.get("remote") or {}
    if rm.get("proj"):
        return rm["proj"]
    if (rec.get("fetch") or {}).get("rproj"):
        return rec["fetch"]["rproj"]
    return str(gm_hosts.R.rp(rm["state"]).parents[2]) if rm.get("state") else None


def lock_path(proj):
    return gm_hosts.R.rjoin(proj, ".work", "gm-runs", "workspace.lock")


def busy_sentence(machine, b):
    """The plain line for a START the machine refused (it carries "busy", so the chain and the queue wait instead of failing)."""
    who = ("run %s" % b["lock"]["rid"]) if (b.get("lock") or {}).get("rid") else "an earlier run"
    return ("%s is busy with this game: %s is still running there (process%s %s), so no second pass starts on the same workspace. "
            "It is followed until it ends; Stop ends it." % (machine, who, "es" if len(b["pids"]) > 1 else "", ", ".join(map(str, b["pids"][:8]))))


def stop_all(rec, wait=60):
    """His Stop on a machine he added: every process naming the game's folder there is ended by PID (and its tree), and the machine is asked
    again until none is left (at most `wait` seconds). {killed, left, lock}; ValueError when the machine does not answer."""
    import gm_remote
    proj = proj_of(rec)
    assert proj, "a remote run without its folder there: %s" % rec.get("id")
    d = gm_remote.ssh(rec["remote"]["host"], STOP_ALL, {"proj": proj, "lock": lock_path(proj), "wait": wait}, wait + 120)
    if "_fail" in d:
        raise ValueError(d["_fail"])
    return d


def adopt(cache, old, alive, now):
    """A read that found the heartbeat stale: the run's work still alive there is followed (running, no second pass), or, with nothing
    alive, the run is over with no end record (lost: its verdicts are fetched like any end)."""
    if alive:
        since = (old.get("adopted") or {}).get("since") or now
        cache.update(beat=now, adopted={"since": since, "pids": [a["pid"] for a in alive][:12]})
        cache["tail"] = cache["tail"] + ["Its supervisor stopped answering at %s, but its work is still running there (process %s): the app follows "
                                         "that work and starts nothing else for this game." % (time.strftime("%H:%M", time.localtime(old.get("beat") or now)),
                                                                                               ", ".join(str(a["pid"]) for a in alive[:6]))]
    else:
        cache.update(ended=now, rc=None, lost=True)
        cache["tail"] = cache["tail"] + ["Nothing of this run is alive there any more and it left no end record. Its supervisor's last words: %s"
                                         % (" | ".join(cache.get("trace") or []) or "(no trace)")[-400:]]
    return cache
