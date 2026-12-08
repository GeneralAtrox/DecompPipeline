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
import threading
import time
from pathlib import Path

import gm_alive
import gm_hosts
import gm_onboard
import gm_qlog
import gm_reach
import gm_runs
import gm_scale
import gm_spot
import gm_stream

HOSTS = gm_hosts.RemoteView()  # {machine: ssh nickname} of every machine but this laptop, built-in and added (gm_hosts.py), read live
LIMIT = 2900  # every remote job ends within one wait under 50 minutes (its supervisor kills its own tree)
MARK = "GM-REMOTE "
TRIED = {}  # run id -> when refresh last tried to read it
EVERY = 30  # seconds between two reads of a running job's state, however often the page asks
SENDING = set()  # run ids whose kit and files are being sent before the job starts (gm_srvjob.prepare, this process only)
SYNC_DIR = Path(os.environ.get("GM_DATA") or Path(__file__).resolve().parent.parent / ".data") / "remote-sync"  # empty: sync() sends no disc

START = r'''
import json, os, subprocess, sys, pathlib, time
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
#FIND
if P.get("proj"):  # never two runs on one workspace: anything alive there that names the game's folder, or a held lock, refuses the start
    alive = naming(P["proj"])
    if alive:
        out(dict(facts, busy={"pids": [a["pid"] for a in alive], "names": sorted({str(a["name"]) for a in alive}), "lock": lock_of(P["lock"])}))
work = pathlib.Path(P["work"]) / "gm-runs"
tmp = pathlib.Path(P["work"]) / "tmp" / "gm-run"
work.mkdir(parents=True, exist_ok=True); tmp.mkdir(parents=True, exist_ok=True)
for fp, text in (P.get("files") or {}).items():  # a list of functions the job reads (gm_trrun.py), in the game's remote .work
    pathlib.Path(fp).write_text(text, encoding="utf-8")
state, log = str(work / (P["rid"] + ".state.json")), str(work / (P["rid"] + ".log"))
env = ["TEMP=%s" % tmp, "TMP=%s" % tmp, "PYTHONUNBUFFERED=1"] + ["%s=%s" % kv for kv in P["env"].items()] + (["GM_LOCK=%s" % P["lock"]] if P.get("lock") else []) + ["GM_WATCHDOG=1"]
plan = None
try:  # what tools/machine_size.py gives one pass of this job here, recorded with the run (the job's own environment, --dedicated as the tool sets it)
    sys.path[:0] = [str(dp), str(dp / "tools")]
    os.environ.update(P["env"])
    if "--dedicated" in P["argv"]:
        os.environ["DP_DEDICATED"] = "1"
    import machine_size
    plan = dict(machine_size.plan(), ram_gb=round((machine_size.total_ram() or 0) / 2**30, 1), dedicated=os.environ.get("DP_DEDICATED") == "1")
except Exception as e:  # noqa: BLE001 - the record says why, the run still starts
    plan = {"error": repr(e)[:200]}
argv = [sys.executable if a == "{py}" else a for a in P["argv"]]
cl = subprocess.list2cmdline([sys.executable, str(runner), state, log, str(P["limit"])] + env + ["--"] + argv)
ps = ("$si = New-CimInstance -ClassName Win32_ProcessStartup -ClientOnly -Property @{PriorityClass=[uint32]16384; ShowWindow=[uint16]0}; "
      "$r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{CommandLine=$env:GM_CL; CurrentDirectory=$env:GM_CWD; ProcessStartupInformation=$si}; "
      "'' + $r.ReturnValue + ' ' + $r.ProcessId")
if os.name == "nt":
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True, text=True, errors="replace", timeout=120,
                       env=dict(os.environ, GM_CL=cl, GM_CWD=P["cwd"]))
    w = (r.stdout or "").split()
    if len(w) != 2 or w[0] != "0":
        out(dict(facts, error="the job did not start: " + ((r.stderr or r.stdout) or "").strip()[-300:]))
    pid = int(w[1])
else:  # Linux: a new session (it outlives this ssh call), nice 10, no terminal (gm_plat.spawn_detached)
    sys.path.insert(0, str(runner.parent))
    import gm_plat
    try:
        pid = gm_plat.spawn_detached([sys.executable, str(runner), state, log, str(P["limit"])] + env + ["--"] + argv, P["cwd"])
    except OSError as e:
        out(dict(facts, error="the job did not start: %r" % e))
out(dict(facts, pid=pid, state=state, log=log, py=sys.executable, plan=plan))
'''

STATUS = r'''
import json, os, subprocess, sys, time
P = json.loads(PARAMS)
d = {"now": time.time(), "st": None}
for k in range(20):  # the supervisor replaces this file every 5 s: a read that meets the replace waits, it never reads "no state"
    try:
        with open(P["state"], encoding="utf-8") as f:
            d["st"] = json.load(f)
        break
    except FileNotFoundError:
        break
    except (OSError, ValueError):
        time.sleep(0.1)
try:
    with open(P["state"] + ".trace", "rb") as f:
        f.seek(0, 2); n = f.tell(); f.seek(max(0, n - 3000))
        d["trace"] = f.read().decode("utf-8", "replace").splitlines()[-6:]
except OSError:
    d["trace"] = []
try:
    with open(P["log"], "rb") as f:
        f.seek(0, 2); n = f.tell(); f.seek(max(0, n - 6000))
        d["tail"] = f.read().decode("utf-8", "replace").splitlines()[-20:]
except OSError:
    d["tail"] = []
#FIND
st = d["st"] or {}
if P.get("scan") and P.get("proj") and not st.get("ended") and time.time() - (st.get("beat") or 0) > 45:  # the heartbeat is stale: what is alive?
    d["alive"] = naming(P["proj"])
print("GM-REMOTE " + json.dumps(d))
'''

START = START.replace("#FIND", gm_alive.FIND)  # what is alive there for this game's folder (gm_alive.py)
STATUS = gm_spot.with_note(STATUS.replace("#FIND", gm_alive.FIND))  # the AWS take-back note is read in the same ssh call (gm_spot.py)
STATUS = gm_scale.with_scale(gm_stream.with_stream(STATUS))  # what changed in the game's results (gm_stream.py), the machine's own sizing (gm_scale.py)

STOP = r'''
import json, os, subprocess
P = json.loads(PARAMS)
#PROC
if os.name != "nt":  # Linux: the command line from /proc, the tree by parent links (gm_plat.PROC)
    mine = P["rid"] in _proc_cmdline(P["pid"])
    print("GM-REMOTE " + json.dumps({"killed": _proc_kill_tree(P["pid"]) > 0, "why": "killed by PID with its tree"} if mine else
                                    {"killed": False, "why": "process %d is not this job" % P["pid"]}))
    raise SystemExit(0)
q = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                    "(Get-CimInstance Win32_Process -Filter ('ProcessId=' + %d)).CommandLine" % P["pid"]], capture_output=True, text=True, errors="replace", timeout=60)
if P["rid"] not in (q.stdout or ""):  # the PID is not (or no longer) this job's supervisor: nothing is killed
    print("GM-REMOTE " + json.dumps({"killed": False, "why": "process %d is not this job" % P["pid"]}))
else:
    k = subprocess.run(["taskkill", "/PID", str(P["pid"]), "/T", "/F"], capture_output=True, text=True, timeout=60)
    print("GM-REMOTE " + json.dumps({"killed": k.returncode == 0, "why": (k.stdout + k.stderr).strip()[-200:]}))
'''.replace("#PROC", gm_alive.gm_plat.PROC)


def ssh(host, body, params, seconds=90):
    """One ssh call, the script over stdin (py -3.12 -I -); the JSON after MARK, or {"_fail": plain text}."""
    src = "PARAMS = %s\n" % json.dumps(json.dumps(params)) + body
    try:
        import gm_cloud  # a rented server: its address from its last start and its own known-hosts file (gm_cloud.opts)
        r = subprocess.run(["ssh", *gm_cloud.opts(host), host, gm_hosts.R.py_cmd(host)], input=src, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=seconds,
                           creationflags=0x08000000)
    except subprocess.TimeoutExpired:
        gm_reach.missed(host, "no answer within %d s" % seconds)
        return {"_fail": "%s did not answer within %d seconds." % (host, seconds)}
    except OSError as e:
        return {"_fail": "ssh could not start: %s" % e}
    lines = [x for x in r.stdout.splitlines() if x.startswith(MARK)]
    if not lines:
        if r.returncode == 255:  # ssh itself failed (refused, reset after key exchange, timed out connecting)
            gm_reach.missed(host, (r.stderr or "").strip()[-200:] or "ssh exit 255")
        else:
            gm_reach.answered(host)
        return {"_fail": "%s gave no answer (exit %s): %s" % (host, r.returncode, (r.stderr or r.stdout).strip()[-300:])}
    gm_reach.answered(host)
    gm_cloud.seen(host)
    return json.loads(lines[-1][len(MARK):])


def dp_of(machine):
    """The app's own job checkout on that machine (machines.local.json onboard_remote_dp), or None."""
    return gm_hosts.dp_of(machine)


def off_reason(machine):
    """A plain reason no job may start on that machine now, or ''."""
    if machine not in HOSTS:
        return "The app does not know that machine."
    if gm_hosts.on_hold(machine):
        return "%s is on hold, so nothing runs there." % machine
    off = __import__("gm_cloud").pick_reason(machine)  # a rented server that is off or starting
    if off:
        return off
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
    py = lambda a: gm_hosts.R.py_cmd(HOSTS[machine])[:-len(" -I -")] if a == "{py}" else ('"%s"' % a if " " in a else a)
    return "ssh %s: cd %s; %s   (detached, below-normal priority, no window, ended at %d s)" % (
        HOSTS[machine], job["cwd"], " ".join(py(a) for a in job["argv"]), job.get("limit", LIMIT))


def limit(job):
    """The supervisor's limit there: under one 50-minute wait, unless the job allows more (gm_srvjob: nothing waits on it, the page polls)."""
    return min(job.get("limit", LIMIT), max(LIMIT, job.get("cap", LIMIT)))


def start(gid, step, label, machine, job):
    """job: {argv (remote; "{py}" = the remote python), cwd, work (the game's remote .work), need [paths that must exist], env, limit,
    kit (optional: the local kit copy whose commit the remote checkout is brought to; else the app's own), cap, fetch, extra (more keys
    for the record), prepare (optional: a function that sends what the job needs first; then this returns at once, the sending and the
    start happen in the background and the run shows as running with its sending line)}.
    Returns the run's status. Raises ValueError with a plain reason."""
    __import__("gm_update").gate()  # an update being applied: nothing new starts until the app is back (gm_update.py)
    why = off_reason(machine)
    if why:
        raise ValueError(why)
    if gm_runs.active(gid):
        raise ValueError("a run of this game is already going")
    import gm_autoset
    gm_autoset.refuse(machine, gid)  # one game per machine, before the sync sends anything
    if job.get("precheck", True):  # nothing of an earlier run alive there before a disc is sent; START asks again itself, so a step that sends no disc skips it
        gm_alive.free(machine, HOSTS[machine], str(gm_hosts.R.rp(job["work"]).parent))
    if job.get("prepare"):
        return _start_later(gid, step, label, machine, job)
    s = sync(machine, job["work"], job.get("kit"))
    if s.get("error"):
        raise ValueError("The app's copy of the kit on %s could not be brought up to date: %s" % (machine, s["error"]))
    gm_spot.clear(machine)  # an old take-back note and stop request on that machine end here
    with gm_runs.LOCK:
        rid = gm_runs.new_id(gid)
        r = _launch(machine, job, rid)
        rec = {"id": rid, "gid": gid, "step": step, "label": label, "machine": machine, "argv": job["argv"], "shown": shown(machine, job),
               "cwd": job["cwd"], "log": "%s (on %s)" % (r["log"], machine), "limit": limit(job), "started": time.time(),
               "applied": False, "pid": r["pid"], "remote": {"host": HOSTS[machine], "state": r["state"], "log": r["log"], "pid": r["pid"], "proj": r["proj"]},
               "sync": s.get("notes", []), "fetch": job.get("fetch"), "plan": r.get("plan"), **(job.get("extra") or {})}
        gm_runs.save(rec)
        _started(rec)
        return gm_runs.status(rec)


def _started(rec):
    p = rec.get("plan") or {}
    gm_qlog.note(rec["gid"], "START %s (%s) on %s: supervisor PID %s, log %s; plan %s\n%s" % (
        rec["id"], rec["label"], rec["machine"], rec["pid"], rec["remote"]["log"],
        "%s slots, %s jobs, overlap %s (%s)" % (p.get("slots"), p.get("jobs"), p.get("overlap"), p.get("why")) if "slots" in p else p, rec["shown"]))


def _launch(machine, job, rid):
    """The START call: the job under that machine's gm_runner.py, detached. Its answer; ValueError with the plain reason."""
    proj = str(gm_hosts.R.rp(job["work"]).parent)  # the game's folder there (work is its .work)
    r = ssh(HOSTS[machine], START, {"dp": dp_of(machine), "need": job.get("need", []), "work": job["work"], "rid": rid, "argv": job["argv"],
                                    "cwd": job["cwd"], "env": job.get("env", {}), "limit": limit(job), "files": job.get("files") or {},
                                    "proj": proj, "lock": gm_alive.lock_path(proj)}, 180)
    if "_fail" in r:
        raise ValueError(r["_fail"])
    if r.get("busy"):  # something of an earlier run is alive there: refused there, said here ("busy": the chain and the queue wait)
        raise ValueError(gm_alive.busy_sentence(machine, r["busy"]))
    r["proj"] = proj
    if r.get("missing"):
        raise ValueError("Something this job needs is not on %s where the game's records say: %s" % (machine, "; ".join(r["missing"])))
    if r.get("error"):
        raise ValueError(r["error"])
    return r


def _line(rid, text, ended=False, rc=None):
    """The run's state while it is being sent (status: running as of now), or its end when it could not start there."""
    t = time.time()
    gm_runs.save_state(rid, dict({"checked": t, "beat": t, "tail": [text]}, **({"ended": t, "rc": rc} if ended else {})))


def _start_later(gid, step, label, machine, job):
    """The record now (running, "Sending ..."), the sending and the START in a thread: a disc takes minutes to a server far away."""
    with gm_runs.LOCK:
        if gm_runs.active(gid):
            raise ValueError("a run of this game is already going")
        rid = gm_runs.new_id(gid)
        rec = {"id": rid, "gid": gid, "step": step, "label": label, "machine": machine, "argv": job["argv"], "shown": shown(machine, job),
               "cwd": job["cwd"], "log": "(on %s, once it starts there)" % machine, "limit": limit(job), "started": time.time(), "applied": False,
               "pid": None, "remote": {"host": HOSTS[machine], "state": None, "log": None, "pid": None}, "sending": True, "fetch": job.get("fetch"),
               **(job.get("extra") or {})}
        gm_runs.save(rec)
        _line(rid, "Sending the kit and the game's files to %s. A disc takes a few minutes; it carries on if you close this page." % machine)
        gm_qlog.note(gid, "%s (%s): sending the kit and the game's files to %s" % (rid, label, machine))
        SENDING.add(rid)
    threading.Thread(target=_send, args=(rec, job), daemon=True).start()
    return gm_runs.status(rec)


def _send(rec, job):
    rid, machine = rec["id"], rec["machine"]
    try:
        notes = job["prepare"](job)
        if (gm_runs.DATA / (rid + ".stopped")).exists():
            return _line(rid, "You stopped it before it started on %s." % machine, True, None)
        gm_spot.clear(machine)
        r = _launch(machine, job, rid)
        rec.update(argv=job["argv"], shown=shown(machine, job), log="%s (on %s)" % (r["log"], machine), pid=r["pid"], sending=False, begun=time.time(), sync=notes, disc_way=job.get("disc_way"), plan=r.get("plan"),
                   remote={"host": HOSTS[machine], "state": r["state"], "log": r["log"], "pid": r["pid"], "proj": r["proj"]})
        gm_runs.save(rec)
        _started(rec)
        _line(rid, "Started on %s. %s" % (machine, __import__("gm_bucket").sentence(job.get("disc_way"))))
    except Exception as e:  # noqa: BLE001 - any failure is the run's end, said in one line
        gm_qlog.note(rec["gid"], "%s could not start on %s: %s" % (rid, machine, e))
        _line(rid, "It could not start on %s: %s" % (machine, str(e)[:400]), True, 1)
    finally:
        SENDING.discard(rid)


def params(rec):
    """(this run's STATUS params, its last cached state, the call's bound in seconds); the machine's sizing rides on one read a machine."""
    old = gm_runs._read(gm_runs.DATA / (rec["id"] + ".state.json")) or {}
    scan = time.time() - (old.get("beat") or rec["started"]) > 45 or bool(old.get("adopted"))  # stale or followed: the machine lists what is alive (gm_alive)
    return ({"state": rec["remote"]["state"], "log": rec["remote"]["log"], "spot": gm_spot.note_file(rec.get("machine")), "scan": scan, "proj": gm_alive.proj_of(rec),
             "stream": gm_stream.params(rec), "dp": dp_of(rec.get("machine")) if gm_scale.want(rec.get("machine")) else None}, old, 150 if scan else 90)


def read(rec, got=None):
    """One bounded ssh read of the job's state file and its last ~10 log lines; cached beside the record. got: (answer, params()'s old) from
    gm_srvpoll's one call for every due run of the machine, instead of a call of its own."""
    rm = rec["remote"]
    if not rm.get("state"):
        return {"_fail": "not started there yet"}
    p, old, secs = params(rec) if got is None else (None, got[1], 0)
    d = ssh(rm["host"], STATUS, p, secs) if got is None else got[0]
    if "_fail" in d:
        gm_qlog.note(rec["gid"], "poll %s failed: %s" % (rec["id"], d["_fail"]))
        return d
    try:
        gm_stream.take(rec, d.get("stream"))  # the results so far, home now (a server that vanishes later loses only the last read's worth)
    except (OSError, ValueError) as e:
        gm_qlog.note(rec["gid"], "stream of %s not kept: %s" % (rec["id"], e))
    gm_scale.take(rec.get("machine"), d.get("scale"))  # the queue starts its next game by it (gm_srvqueue)
    st, now = d.get("st") or {}, time.time()
    shift = now - d["now"]  # the remote clock against this one
    beat = (st["beat"] + shift) if st.get("beat") else old.get("beat") or rec["started"]  # an unreadable state keeps the last beat seen, never invents an old one
    cache = {"checked": now, "tail": (d.get("tail") or [])[-10:], "rc": st.get("rc"), "timeout": st.get("timeout", False), "child": st.get("child") or old.get("child"),
             "runner": st.get("runner") or old.get("runner"), "trace": d.get("trace") or [], "beat": beat, "ended": (st["ended"] + shift) if st.get("ended") else None}
    if not cache["ended"] and d.get("alive") is not None:  # stale heartbeat: follow what is still alive, or end it as lost (never a second pass)
        gm_alive.adopt(cache, old, d["alive"], now)
    cache.update(gm_spot.seen(rec, d.get("spot"), shift))  # AWS took the machine while this ran: the run is interrupted, not failed
    if cache["ended"] and rec.get("fetch"):  # a translate run's end: its judge records come back once (gm_trrun.py)
        __import__("gm_srvpoll").fetch_end(rec, cache, old, st)
    gm_runs.save_state(rec["id"], cache)
    gm_qlog.poll(rec, cache, d)
    if cache.get("fetch_note") and not old.get("fetched"):
        gm_qlog.note(rec["gid"], "results of %s: %s" % (rec["id"], cache["fetch_note"]))
    return cache


def refresh(gid, defer=False):
    """When the page asks: the running remote run of this game is read again if its last read is older than EVERY seconds. defer: that run
    is returned instead of read (gm_srvpoll reads a machine's due runs in one call)."""
    r = gm_runs.active(gid)
    if not (r and r.get("remote")) or os.environ.get("GM_READONLY"):  # GM_READONLY: a second copy of the app on someone else's data folder reads, never writes
        return
    if not r["remote"].get("state"):  # still being sent; a record left by an app that closed while sending ends here with the reason
        if r["id"] not in SENDING:
            _line(r["id"], "The app was closed while it was sending the game to %s. Press the step again; it carries on from what was sent." % r["machine"], True, 1)
        return
    st = gm_runs._read(gm_runs.DATA / (r["id"] + ".state.json")) or {}
    now = time.time()
    if now - st.get("checked", 0) >= EVERY and now - TRIED.get(r["id"], 0) >= EVERY:
        TRIED[r["id"]] = now  # a read that fails is not repeated at every poll
        return r if defer else read(r)


def stop(rec):
    rm = rec["remote"]
    if not rm.get("pid"):  # still being sent: nothing runs there yet; the sending thread sees the stop and starts nothing
        return {"killed": True, "why": "not started there yet"}
    if not gm_alive.proj_of(rec):  # a record without its folder there: its supervisor's own tree only
        d = ssh(rm["host"], STOP, {"pid": rm["pid"], "rid": rec["id"]}, 90)
        if "_fail" in d:
            raise ValueError(d["_fail"])
        return d
    d = gm_alive.stop_all(rec)  # what is alive there for this game's folder, the supervisor and any orphan of an earlier pass, until none is left
    gm_qlog.note(rec["gid"], "STOP on %s (run %s): ended PIDs %s, left %s" % (rec["machine"], rec["id"], d["killed"] or "none", [x["pid"] for x in d["left"]] or "none"))
    if d["left"]:
        raise ValueError("%d process(es) of this game would not end on %s: %s" % (len(d["left"]), rec["machine"], ", ".join("%s %s" % (x["pid"], x["name"]) for x in d["left"][:6])))
    return dict(d, why="ended %d process(es) there" % len(d["killed"]))


def verdicts(rec, says):
    """One stage row from a remote run's end: ok on exit 0, error otherwise (the full result is in its log on that machine)."""
    st = gm_runs._read(gm_runs.DATA / (rec["id"] + ".state.json")) or {}
    k = next(iter(says))
    if not st.get("ended"):
        return [{"stage": k, "say": says[k], "status": "none", "message": "", "at": ""}]
    ok = st.get("rc") == 0 and not st.get("timeout")
    return [{"stage": k, "say": says[k], "status": "ok" if ok else "error", "at": time.strftime("%Y-%m-%d %H:%M", time.localtime(st["ended"])),
             "message": st.get("fetch_note", "") if ok else (st.get("tail") or ["exit code %s" % st.get("rc")])[-1][:300]}]
