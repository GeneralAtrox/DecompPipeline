"""Game Monitor: a rented AWS server he added, started and stopped from the Machines page, the new address it gets at every start, and
what it costs. The machine's entry (gm_hosts.py, GM_DATA/machines.json) may hold aws_instance, aws_region, aws_profile (data only: no
key; the sign-in is his own `aws login`), price_per_hour and credit_left (numbers he types; no pricing or billing call is ever made).
What the app saw (state, address, the on/off times) is in GM_DATA/machines/<name>.cloud.json.

The one rule (the user, 2026-12-03): a server is started only by his press. start() takes a Press, which only the Start server button's
route ("page-button", also the Start the queue button: the same press starts the server) and the command line's --user-pressed make;
Press asserts its source and start() asserts it got one, so no page load, background check, queue tick or agent can start a server.
Stopping costs nothing, so the Stop button, a queue that ran out of games and gm_autostop may stop it.

The address: start-instances gives a new public address each time. It is never written to ~/.ssh/config: every ssh call the app makes
to that nickname gets -o HostName=<address>, with its own known-hosts file (GM_DATA/machines/<name>.known_hosts) and HostKeyAlias
<nickname>-<instance id>, so the server's key is checked against what this instance showed before whatever its address; the first
contact ever accepts the key (accept-new) and a changed key is refused, with Forget the server's old key as his press. The options go
to child processes in GM_SSH_OPTS ({nickname: [options]}: onboard_remote.py and machine_spot.py read it).

GM_CLOUD_DRYRUN=1: aws() prints the command it would run and answers as a server would; nothing reaches AWS (a runtime mode, for
trying the buttons and the queue without the server).

Nearest existing: gm_autostop.py (shuts an added machine down over ssh after a run) - it can only switch a server off from inside,
never on, and knows no address or price; machine_setup.py --idle-stop is the server's own idle shutdown. This runs the aws CLI.
Usage: py -3.12 gm_cloud.py status|look|stop NAME | start NAME --user-pressed | settings NAME [--instance I --region R --profile P --price N]
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gm_hosts  # noqa: E402

AWS_S = 60  # one aws call's bound
UP_S = 600  # from start-instances to ssh answering (Windows takes a few minutes)
DOWN_S = 300
INSTANCE = re.compile(r"i-[0-9a-f]{8,17}")
REGION = re.compile(r"[a-z]{2}(-[a-z]+)+-\d{1,2}")
PROFILE = re.compile(r"[A-Za-z0-9._-]{1,64}")
QUERY = {"look": "Reservations[0].Instances[0].[State.Name,PublicIpAddress,InstanceLifecycle,StateTransitionReason,StateReason.Code,SpotInstanceRequestId]",
         "spotreq": "SpotInstanceRequests[0].[Status.Code]"}  # why it is off, and its Spot request's status (gm_takeback.py)
VERBS = {"start": "start-instances", "stop": "stop-instances", "look": "describe-instances", "spotreq": "describe-spot-instance-requests"}
NOWIN = 0x08000000 if os.name == "nt" else 0
LOCK = threading.RLock()
BUSY = {}  # name -> "starting" / "stopping" while its background thread follows it
LOOKING = set()  # names whose look_soon thread is going
DRY = {}  # GM_CLOUD_DRYRUN: name -> the state a dry server is in
OFF_STATES = ("stopped", "stopping", "terminated", "shutting-down")
READ = {("s3", "cp"), ("s3api", "list-objects-v2"), ("budgets", "describe-budget-actions-for-budget"), ("sts", "get-caller-identity")}  # reads only (s3 cp: down)


def dry():
    return os.environ.get("GM_CLOUD_DRYRUN") == "1"


class Press:
    """His press. Made only by the button routes (page-button) and the command line's --user-pressed (cli-user-pressed)."""
    SOURCES = ("page-button", "cli-user-pressed")

    def __init__(self, source, name):
        assert source in self.SOURCES, "a server is started only by his press, not by %r" % (source,)
        self.source, self.name, self.at = source, name, time.time()


def server(name):
    """{instance, region, profile, price, credit, credit_at} of a machine he added with an AWS instance id, else None."""
    m = gm_hosts.get(name)
    if not m or m["builtin"] or not m.get("aws_instance"):
        return None
    return {"instance": m["aws_instance"], "region": m.get("aws_region") or "", "profile": m.get("aws_profile") or "",
            "price": m.get("price_per_hour"), "credit": m.get("credit_left"), "credit_at": m.get("credit_at"),
            "disc_bucket": m.get("disc_bucket") or "", "disc_prefix": m.get("disc_prefix") or ""}


def _file(name):
    return gm_hosts.CACHE / (gm_hosts.safe(name) + ".cloud.json")


def state(name):
    try:
        return json.loads(_file(name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _put(name, **kv):
    with LOCK:
        d = dict(state(name), **kv)
        gm_hosts.CACHE.mkdir(parents=True, exist_ok=True)  # a reader holding it open is waited out (Marvel vs. Capcom 2, 2026-12-07: WinError 5 failed its start)
        __import__("gm_runguard").write_json(str(_file(name)), d)
    publish()
    return d


def known_hosts(name):
    return gm_hosts.CACHE / (gm_hosts.safe(name) + ".known_hosts")


def opts(host):
    """The ssh options for this nickname while its server has an address from its last start, else []."""
    m = gm_hosts.by_host(host)
    s = server(m["name"]) if m else None
    ip = state(m["name"]).get("ip") if s else None
    user = ["-o", "User=" + m["ssh_user"]] if m and m.get("ssh_user") else []  # a Linux server's own user (ubuntu), over his ssh settings' one
    if not ip:
        return user
    kh = str(known_hosts(m["name"])).replace("\\", "/")
    return user + ["-o", "HostName=" + ip, "-o", "HostKeyAlias=%s-%s" % (m["host"], s["instance"]),
            "-o", "UserKnownHostsFile=" + ('"%s"' % kh if " " in kh else kh), "-o", "StrictHostKeyChecking=accept-new"]


def publish():
    """GM_SSH_OPTS for this process and what it starts (onboard_remote.py, machine_spot.py read it)."""
    os.environ["GM_SSH_OPTS"] = json.dumps({m["host"].lower(): o for m in gm_hosts.added() for o in [opts(m["host"])] if o})


def aws_argv(name, action):
    s = server(name)
    assert s and action in VERBS, (name, action)
    argv = ["aws", "ec2", VERBS[action]] + (["--instance-ids", s["instance"]] if action != "spotreq" else []) + ["--output", "json"]
    argv += ["--region", s["region"]] if s["region"] else []
    argv += ["--profile", s["profile"]] if s["profile"] else []
    return argv + (["--query", QUERY[action]] if action in QUERY else [])  # spotreq: the caller adds its request id (gm_takeback.py)


def plain_aws(text):
    t = (text or "").strip()
    low = t.lower()
    if any(k in low for k in ("unable to locate credentials", "expired", "aws login", "sso session", "token")):
        return "Sign in to AWS first: run aws login in a terminal, then press the button again."
    if "unauthorizedoperation" in low or "accessdenied" in low:
        return "Your AWS sign-in is not allowed to start or stop this server."
    if "invalidinstanceid" in low:
        return "AWS does not know this server's id. Check it under Server settings."
    if "incorrectinstancestate" in low:
        return "The server is still changing state. Wait a minute and press again."
    if "insufficientinstancecapacity" in low:
        return "AWS has no room for this server type right now. Try again later."
    return "AWS said: " + (t.splitlines()[-1][:300] if t else "nothing")


def aws(argv):
    """The one place the aws CLI runs (bounded, no window): start, stop, describe, and the reads in READ (gm_srvhome's bucket fetch was refused here before). {ok, out} or {ok False, why}. GM_CLOUD_DRYRUN=1: prints, sends nothing."""
    assert (argv[:2] == ["aws", "ec2"] and argv[2] in VERBS.values()) or (tuple(argv[1:3]) in READ and (argv[1] != "s3" or argv[3].startswith("s3://"))), argv
    if dry() and argv[1] != "ec2":  # a read (bucket, budget, sign-in): nothing to answer in a dry run
        print("DRY RUN, not sent: " + subprocess.list2cmdline(argv), flush=True)
        return {"ok": True, "out": "null"}
    if dry():
        print("DRY RUN, not sent: " + subprocess.list2cmdline(argv), flush=True)
        key = argv[argv.index("--instance-ids") + 1]
        if argv[2] != "describe-instances":
            DRY[key] = "running" if argv[2] == "start-instances" else "stopped"
            return {"ok": True, "out": "{}"}
        st = DRY.get(key, "stopped")
        return {"ok": True, "out": json.dumps([st, "203.0.113.7" if st == "running" else None])}
    exe = shutil.which("aws")
    if not exe:
        return {"ok": False, "why": "The AWS command line (aws) is not installed on this laptop."}
    try:
        r = subprocess.run([exe] + argv[1:], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=AWS_S, creationflags=NOWIN)
    except subprocess.TimeoutExpired:
        return {"ok": False, "why": "AWS did not answer within %d seconds." % AWS_S}
    except OSError as e:
        return {"ok": False, "why": "The aws command could not start: %s" % e}
    return {"ok": True, "out": r.stdout} if r.returncode == 0 else {"ok": False, "why": plain_aws(r.stderr or r.stdout)}


def _open(st):
    s = st.get("sessions") or []
    return s[-1] if s and not s[-1].get("stop") else None


def _close(name, st, at):
    s = list(st.get("sessions") or [])
    if s and not s[-1].get("stop"):
        s[-1] = dict(s[-1], stop=max(s[-1]["start"], at))
    return s


def look(name):
    """One describe-instances call (read only, free): the state and address are kept; a server found off closes its time on, at its last
    sign of life plus its idle minutes when the app did not stop it (an estimate, said as one)."""
    r = aws(aws_argv(name, "look"))
    if not r["ok"]:
        return _put(name, error=r["why"], looked=time.time())
    try:
        v = list(json.loads(r["out"]) or []) + [None] * 6
    except (ValueError, TypeError):
        v = ["unknown"] + [None] * 6
    aws_state, ip, life = v[:3]
    st, now = state(name), time.time()
    kv = {"aws_state": aws_state, "looked": now, "error": "", "spot": life == "spot"}  # a Spot server: gm_spot.ensure switches its take-back watcher on
    kv.update(__import__("gm_takeback").look_kv(name, aws_state, v[3:6]))  # why it is off: AWS's take-back or his stop
    if aws_state in OFF_STATES:
        kv.update(ip=None, phase="off")
        if _open(st):
            m = gm_hosts.get(name) or {}
            seen = st.get("seen") or _open(st)["start"]
            kv["sessions"] = _close(name, st, min(now, seen + 60 * (m.get("idle_stop_minutes") or 10) + 300))
            gm_hosts.put_status(name, {"state": "off", "plain": "%s is off. Press Start server to use it." % name, "missing": [], "at": now})
    elif aws_state == "running":
        kv["ip"] = ip
        if not _open(st):  # on, but not started from here (the AWS console): its time counts from now
            kv["sessions"] = (st.get("sessions") or []) + [{"start": now, "stop": None, "by": "outside"}]
        elif ip and st.get("ip") and ip != st["ip"]:  # a new address while on: AWS stopped and restarted it between two looks (Spot take-back,
            # 2026-12-04 17:05-17:06: never seen off, so no new session, restarted_since stayed False and the cut-off runs ended "failed")
            kv["sessions"] = _close(name, st, st.get("seen") or now) + [{"start": now, "stop": None, "by": "outside"}]
        if st.get("phase") not in ("starting",):
            kv["phase"] = "on"
    back = aws_state == "running" and gm_hosts.status(name).get("state") == "off"
    res = _put(name, **kv)
    if back:  # found on again after it was marked off (AWS restarted a Spot server, 2026-12-04 17:50: the queue waited 18 minutes for a
        # press of Check this machine): the same check runs by itself, so the queue goes on with no hand step
        try:
            __import__("gm_hostjobs").check_start(name)
        except (OSError, ValueError):
            pass
    return res


def look_soon(name, every, then=None):
    """look() in its own thread, at most every `every` seconds and one at a time a server; then(result) runs in that thread. The app's loop
    and the queue's lock never wait on AWS (describe-instances took up to AWS_S under gm_srvqueue.LOCK: review round 2, A10)."""
    with LOCK:
        if name in LOOKING or BUSY.get(name) or time.time() - state(name).get("looked", 0) <= every:
            return False
        LOOKING.add(name)

    def run():
        try:
            r = look(name)
            if then:
                then(r)
        finally:
            LOOKING.discard(name)
    threading.Thread(target=run, daemon=True).start()
    return True


def start(name, press):
    """Starts the server: only with his Press (asserted). Returns the page's info; ValueError with a plain reason."""
    assert isinstance(press, Press) and press.name == name, "the server is started only by his press of Start server"
    gm_hosts._ro()
    if not server(name):
        raise ValueError("Fill in this server's AWS details under Server settings first.")
    if BUSY.get(name):
        raise ValueError("The server is already %s." % BUSY[name])
    r = aws(aws_argv(name, "start"))
    if not r["ok"]:
        _put(name, error=r["why"])
        raise ValueError(r["why"])
    st, now = state(name), time.time()
    sess = st.get("sessions") or []
    if not _open(st):
        sess = sess + [{"start": now, "stop": None, "by": press.source}]
    _put(name, aws_state="pending", phase="starting", ip=None, error="", sessions=sess[-300:],
         starts=((st.get("starts") or []) + [{"at": now, "by": press.source}])[-50:])
    gm_hosts.put_status(name, {"state": "warming", "plain": "Starting the server. It can take work in a few minutes.", "missing": [], "at": now})
    BUSY[name] = "starting"
    threading.Thread(target=_come_up, args=(name,), daemon=True).start()
    return info(name)


PROBE = r'''
import json, shutil
P = json.loads(PARAMS)
try:
    g = P["games"] or ""
    free = round(shutil.disk_usage(g[:3] if g[1:3] == ":\\" else (g or "/")).free / 2**30, 1)  # a Linux folder has no drive: the folder itself
except OSError:
    free = None
print("GM-REMOTE " + json.dumps({"up": True, "free_gb": free}))
'''


def _come_up(name):
    """After a start: its new address (describe, every 10 s), then one short ssh call at a time until it answers."""
    import gm_remote
    end, m = time.time() + UP_S, gm_hosts.get(name)
    try:
        while time.time() < end:
            st = look(name)
            if st.get("aws_state") == "running" and st.get("ip"):
                if dry():
                    print("DRY RUN, not sent: ssh %s %s py -3.12 -I -" % (" ".join(opts(m["host"])), m["host"]), flush=True)
                    d = {"up": True, "free_gb": None}
                else:
                    d = gm_remote.ssh(m["host"], PROBE, {"games": gm_hosts.games_of(m) or ""}, 60)
                if "_fail" not in d:
                    _put(name, phase="on", up_at=time.time(), seen=time.time(), key_changed=False,
                         ready_once=bool(dry() or state(name).get("ready_once") or gm_hosts.status(name).get("state") in ("ready", "off")))
                    if not state(name)["ready_once"]:  # never passed a full check: that check is next, not "ready"
                        gm_hosts.put_status(name, {"state": "unknown", "missing": [], "at": time.time(),
                                                   "plain": "On and answering. Press Check this machine (and Set it up if it asks) before it takes work."})
                        return
                    gm_hosts.put_status(name, dict(gm_hosts.status(name), state="ready", plain="On and answering (started from here at %s)." % time.strftime("%H:%M"),
                                                   free_gb=d.get("free_gb"), at=time.time()))
                    if not dry():
                        __import__("gm_space").check_start(name)
                    return
                if "identification has changed" in d["_fail"].lower() or "host key verification failed" in d["_fail"].lower():
                    _put(name, phase="on", key_changed=True)
                    gm_hosts.put_status(name, {"state": "unreach", "missing": [], "at": time.time(), "detail": d["_fail"][-300:],
                                               "plain": "The server answered with a different identity than before, so the app did not trust it. If you rebuilt "
                                                        "the server, press Forget the server's old key; otherwise leave it and stop the server."})
                    return
            time.sleep(10)
        _put(name, phase="on" if state(name).get("aws_state") == "running" else state(name).get("phase"))
        gm_hosts.put_status(name, {"state": "unreach", "missing": [], "at": time.time(),
                                   "plain": "The server was started but does not answer yet. Press Check this machine in a minute."})
    finally:
        BUSY.pop(name, None)


def stop(name, why="you pressed Stop server"):
    """stop-instances (costs nothing, so the Stop button, an emptied queue and gm_autostop may call it). The plain line; ValueError when it fails."""
    gm_hosts._ro()
    if not server(name):
        raise ValueError("This machine has no AWS details, so the app cannot stop it.")
    r = aws(aws_argv(name, "stop"))
    if not r["ok"]:  # no AWS sign-in here (it expired on 2026-12-04): the server is shut down from inside over ssh instead
        ok, said = __import__("gm_autostop").ssh_off(name)
        _put(name, error=r["why"])
        if not ok:
            raise ValueError("%s; shutting it down over ssh did not work either (%s)" % (r["why"], said))
        why += "; the AWS call failed (%s), so it was shut down over ssh: check in the AWS console that it shows stopped" % r["why"]
    st, now = state(name), time.time()
    line = "%s was stopped at %s (%s)." % (name, time.strftime("%H:%M"), why)
    _put(name, aws_state="stopping", phase="stopping", ip=None, error="", sessions=_close(name, st, now), stopped_why=why)
    gm_hosts.put_status(name, {"state": "off", "plain": line + " Press Start server to use it again.", "missing": [], "at": now})
    if not BUSY.get(name):
        BUSY[name] = "stopping"
        threading.Thread(target=_go_down, args=(name,), daemon=True).start()
    return line


def _go_down(name):
    end = time.time() + DOWN_S
    try:
        while time.time() < end and look(name).get("aws_state") not in ("stopped", "terminated"):
            time.sleep(10)
    finally:
        BUSY.pop(name, None)


def seen(host):
    """A successful ssh call to that nickname (gm_remote.ssh): the server was alive now (the end of its time on when it stops by itself)."""
    m = gm_hosts.by_host(host)
    if m and server(m["name"]) and not os.environ.get("GM_READONLY"):
        _put(m["name"], seen=time.time())


def is_on(name):
    return state(name).get("phase") in ("on", "starting")


def pick_reason(name):
    """The true reason a machine with AWS details cannot take a step now, or '' (then the usual checks apply)."""
    if not server(name):
        return ""
    st = state(name)
    ph = "starting" if BUSY.get(name) == "starting" else st.get("phase")
    if st.get("key_changed"):
        return "%s answered with a different identity than before: see its card on the Machines page." % name
    if ph == "starting":
        return "%s is starting; it can take work in a few minutes." % name
    if ph in ("off", "stopping"):
        return "%s is off: press Start server on the Machines page." % name
    return ""


def forget_key(name):
    """His press of Forget the server's old key (after he rebuilt the server): the next contact accepts its new key."""
    gm_hosts._ro()
    known_hosts(name).unlink(missing_ok=True)
    _put(name, key_changed=False)
    return "The old key is forgotten. Press Check this machine: the server's key is learned again at the next contact."


def info(name):
    import gm_cloudcost
    s, st = server(name), state(name)
    if not s:
        return {"has": False}
    if _open(st) and not os.environ.get("GM_READONLY"):
        look_soon(name, 300)  # read the state again in the background at most every 5 minutes while it is on (free, read only)
    ph = BUSY.get(name) or st.get("phase") or "unknown"
    price = s["price"]
    return dict(s, has=True, phase=ph, aws_state=st.get("aws_state", ""), ip=st.get("ip"), error=st.get("error", ""), key_changed=bool(st.get("key_changed")),
                start_label="Start server" + (" ($%.2f an hour)" % price if price else ""), cost=gm_cloudcost.cost(name), dry=dry())


if __name__ == "__main__":
    import gm_cloudcost
    gm_cloudcost.main(argparse)
