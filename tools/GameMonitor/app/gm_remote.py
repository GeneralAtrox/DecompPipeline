"""Game Monitor: one job on laptop2 or MAGNUS, started from the page and left running there. One ssh call starts it and returns at once;
one short ssh call reads its state when the page asks; one stops it by PID.

Nearest existing: tools/AutoOnboard/onboard_remote.py - its sync() brings the remote checkout to this checkout's commit (reused here, not
copied), but its run() waits on the ssh call for the whole job; gm_runs.py starts runs on this laptop only. Here the job runs under the
remote checkout's own gm_runner.py (heartbeat, time limit, end record), started through WMI so it outlives the ssh session, at below-normal
priority with no window. Its log and state stay on the remote machine, in the game's remote .work/gm-runs; only ~10 lines come back.
The local record sits with gm_runs' records (same folder), with "remote": {host, state, log, pid}.
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import gm_onboard
import gm_runs

HOSTS = {"laptop2": "laptop2", "MAGNUS": "magnus"}
LIMIT = 2900  # every remote job ends within one wait under 50 minutes (its supervisor kills its own tree)
MARK = "GM-REMOTE "
EVERY = 30  # seconds between two reads of a running job's state, however often the page asks
SYNC_DIR = Path(os.environ.get("GM_DATA") or Path(__file__).resolve().parent.parent / ".data") / "remote-sync"  # empty: sync() sends no disc

START = r'''
import json, os, subprocess, sys, pathlib
P = json.loads(PARAMS)
def out(d):
    print("GM-REMOTE " + json.dumps(d)); sys.exit(0)
dp = pathlib.Path(P["dp"])
facts = {"config": (dp / "config.local.json").is_file()}
miss = [p for p in P["need"] if not os.path.exists(p)]
runner = dp / "tools" / "GameMonitor" / "app" / "gm_runner.py"
if not runner.is_file():
    miss.append(str(runner))
if miss:
    out(dict(facts, missing=miss))
work = pathlib.Path(P["work"]) / "gm-runs"
tmp = pathlib.Path(P["work"]) / "tmp" / "gm-run"
work.mkdir(parents=True, exist_ok=True); tmp.mkdir(parents=True, exist_ok=True)
for fp, text in (P.get("files") or {}).items():  # a list of functions the job reads (gm_trrun.py), in the game's remote .work
    pathlib.Path(fp).write_text(text, encoding="utf-8")
state, log = str(work / (P["rid"] + ".state.json")), str(work / (P["rid"] + ".log"))
env = ["TEMP=%s" % tmp, "TMP=%s" % tmp, "PYTHONUNBUFFERED=1"] + ["%s=%s" % kv for kv in P["env"].items()]
argv = [sys.executable if a == "{py}" else a for a in P["argv"]]
cl = subprocess.list2cmdline([sys.executable, str(runner), state, log, str(P["limit"])] + env + ["--"] + argv)
ps = ("$si = New-CimInstance -ClassName Win32_ProcessStartup -ClientOnly -Property @{PriorityClass=[uint32]16384; ShowWindow=[uint16]0}; "
      "$r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{CommandLine=$env:GM_CL; CurrentDirectory=$env:GM_CWD; ProcessStartupInformation=$si}; "
      "'' + $r.ReturnValue + ' ' + $r.ProcessId")
r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True, text=True, timeout=120,
                   env=dict(os.environ, GM_CL=cl, GM_CWD=P["cwd"]))
w = (r.stdout or "").split()
if len(w) != 2 or w[0] != "0":
    out(dict(facts, error="the job did not start: " + ((r.stderr or r.stdout) or "").strip()[-300:]))
out(dict(facts, pid=int(w[1]), state=state, log=log, py=sys.executable))
'''

STATUS = r'''
import json, os, subprocess, sys, time
P = json.loads(PARAMS)
d = {"now": time.time()}
try:
    d["st"] = json.load(open(P["state"], encoding="utf-8"))
except (OSError, ValueError):
    d["st"] = None
try:
    with open(P["log"], "rb") as f:
        f.seek(0, 2); n = f.tell(); f.seek(max(0, n - 6000))
        d["tail"] = f.read().decode("utf-8", "replace").splitlines()[-10:]
except OSError:
    d["tail"] = []
print("GM-REMOTE " + json.dumps(d))
'''

STOP = r'''
import json, subprocess
P = json.loads(PARAMS)
q = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                    "(Get-CimInstance Win32_Process -Filter ('ProcessId=' + %d)).CommandLine" % P["pid"]], capture_output=True, text=True, timeout=60)
if P["rid"] not in (q.stdout or ""):  # the PID is not (or no longer) this job's supervisor: nothing is killed
    print("GM-REMOTE " + json.dumps({"killed": False, "why": "process %d is not this job" % P["pid"]}))
else:
    k = subprocess.run(["taskkill", "/PID", str(P["pid"]), "/T", "/F"], capture_output=True, text=True, timeout=60)
    print("GM-REMOTE " + json.dumps({"killed": k.returncode == 0, "why": (k.stdout + k.stderr).strip()[-200:]}))
'''


def ssh(host, body, params, seconds=90):
    """One ssh call, the script over stdin (py -3.12 -I -); the JSON after MARK, or {"_fail": plain text}."""
    src = "PARAMS = %s\n" % json.dumps(json.dumps(params)) + body
    try:
        r = subprocess.run(["ssh", host, "py -3.12 -I -"], input=src, capture_output=True, text=True, timeout=seconds,
                           creationflags=0x08000000)
    except subprocess.TimeoutExpired:
        return {"_fail": "%s did not answer within %d seconds." % (host, seconds)}
    except OSError as e:
        return {"_fail": "ssh could not start: %s" % e}
    lines = [x for x in r.stdout.splitlines() if x.startswith(MARK)]
    if not lines:
        return {"_fail": "%s gave no answer (exit %s): %s" % (host, r.returncode, (r.stderr or r.stdout).strip()[-300:])}
    return json.loads(lines[-1][len(MARK):])


def dp_of(machine):
    """The app's own job checkout on that machine (machines.local.json onboard_remote_dp), or None."""
    return (gm_onboard.remote_dp() or {}).get(HOSTS.get(machine, ""))


def off_reason(machine):
    """A plain reason no job may start on that machine now, or ''."""
    if machine not in HOSTS:
        return "The app does not know that machine."
    if machine == "laptop2" and gm_onboard.HOLD.exists():
        return "laptop2 is on hold, so nothing runs there."
    if not dp_of(machine):
        return "The app's copy of the kit on %s is not recorded." % machine
    return ""


def sync(machine, remote_work, kit=None):
    """onboard_remote.sync: the job checkout to this checkout's commit (a git bundle), refused when it has uncommitted changes.
    kit: another local kit copy whose commit goes instead (an agent's fix worktree, gm_agentwt.py, for the check after its fix).
    No disc goes (SYNC_DIR holds none); remote_work (the game's remote .work) is only made if missing."""
    sys.path.insert(0, str(gm_onboard.KIT / "tools" / "AutoOnboard"))
    import onboard_remote
    SYNC_DIR.mkdir(parents=True, exist_ok=True)
    return onboard_remote.sync(HOSTS[machine], kit or gm_onboard.KIT, dp_of(machine), str(SYNC_DIR), remote_work, None, (), seconds=900)


def shown(machine, job):
    py = lambda a: "py -3.12" if a == "{py}" else ('"%s"' % a if " " in a else a)
    return "ssh %s: cd %s; %s   (detached, below-normal priority, no window, ended at %d s)" % (
        HOSTS[machine], job["cwd"], " ".join(py(a) for a in job["argv"]), job.get("limit", LIMIT))


def start(gid, step, label, machine, job):
    """job: {argv (remote; "{py}" = the remote python), cwd, work (the game's remote .work), need [paths that must exist], env, limit,
    kit (optional: the local kit copy whose commit the remote checkout is brought to; else the app's own)}.
    Returns the run's status. Raises ValueError with a plain reason."""
    why = off_reason(machine)
    if why:
        raise ValueError(why)
    if gm_runs.active(gid):
        raise ValueError("a run of this game is already going")
    s = sync(machine, job["work"], job.get("kit"))
    if s.get("error"):
        raise ValueError("The app's copy of the kit on %s could not be brought up to date: %s" % (machine, s["error"]))
    with gm_runs.LOCK:
        rid = gm_runs.new_id(gid)
        r = ssh(HOSTS[machine], START, {"dp": dp_of(machine), "need": job.get("need", []), "work": job["work"], "rid": rid, "argv": job["argv"],
                                        "cwd": job["cwd"], "env": job.get("env", {}), "limit": min(job.get("limit", LIMIT), LIMIT),
                                        "files": job.get("files") or {}}, 180)
        if "_fail" in r:
            raise ValueError(r["_fail"])
        if r.get("missing"):
            raise ValueError("Something this job needs is not on %s where the game's records say: %s" % (machine, "; ".join(r["missing"])))
        if r.get("error"):
            raise ValueError(r["error"])
        rec = {"id": rid, "gid": gid, "step": step, "label": label, "machine": machine, "argv": job["argv"], "shown": shown(machine, job),
               "cwd": job["cwd"], "log": "%s (on %s)" % (r["log"], machine), "limit": min(job.get("limit", LIMIT), LIMIT), "started": time.time(),
               "applied": False, "pid": r["pid"], "remote": {"host": HOSTS[machine], "state": r["state"], "log": r["log"], "pid": r["pid"]},
               "sync": s.get("notes", []), "fetch": job.get("fetch")}
        gm_runs.save(rec)
        return gm_runs.status(rec)


def read(rec):
    """One bounded ssh read of the job's state file and its last ~10 log lines; cached beside the record."""
    rm = rec["remote"]
    d = ssh(rm["host"], STATUS, {"state": rm["state"], "log": rm["log"]}, 60)
    if "_fail" in d:
        return d
    old = gm_runs._read(gm_runs.DATA / (rec["id"] + ".state.json")) or {}
    st, now = d.get("st") or {}, time.time()
    shift = now - d["now"]  # the remote clock against this one
    cache = {"checked": now, "tail": d.get("tail") or [], "rc": st.get("rc"), "timeout": st.get("timeout", False), "child": st.get("child"),
             "beat": (st["beat"] + shift) if st.get("beat") else rec["started"], "ended": (st["ended"] + shift) if st.get("ended") else None}
    if cache["ended"] and rec.get("fetch"):  # a translate run's end: its judge records come back once (gm_trrun.py)
        if old.get("fetched"):
            cache.update(fetched=old["fetched"], fetch_note=old.get("fetch_note", ""))
        else:
            import gm_trrun
            cache.update(fetch_note=gm_trrun.after_run(rec, st.get("rc") == 0 and not st.get("timeout")), fetched=time.time())
    gm_runs.save_state(rec["id"], cache)
    return cache


def refresh(gid):
    """When the page asks: the running remote run of this game is read again if its last read is older than EVERY seconds."""
    r = gm_runs.active(gid)
    if not (r and r.get("remote")):
        return
    st = gm_runs._read(gm_runs.DATA / (r["id"] + ".state.json")) or {}
    if time.time() - st.get("checked", 0) >= EVERY:
        read(r)


def stop(rec):
    rm = rec["remote"]
    d = ssh(rm["host"], STOP, {"pid": rm["pid"], "rid": rec["id"]}, 90)
    if "_fail" in d:
        raise ValueError(d["_fail"])
    return d


def verdicts(rec, says):
    """One stage row from a remote run's end: ok on exit 0, error otherwise (the full result is in its log on that machine)."""
    st = gm_runs._read(gm_runs.DATA / (rec["id"] + ".state.json")) or {}
    k = next(iter(says))
    if not st.get("ended"):
        return [{"stage": k, "say": says[k], "status": "none", "message": "", "at": ""}]
    ok = st.get("rc") == 0 and not st.get("timeout")
    return [{"stage": k, "say": says[k], "status": "ok" if ok else "error", "at": time.strftime("%Y-%m-%d %H:%M", time.localtime(st["ended"])),
             "message": st.get("fetch_note", "") if ok else (st.get("tail") or ["exit code %s" % st.get("rc")])[-1][:300]}]
