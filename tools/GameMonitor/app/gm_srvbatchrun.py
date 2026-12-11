"""Game Monitor: "Server batch" on a rented server's card: the whole batch as his steps, one next action at a time. It replaces the agent
scripts of the Dreamcast batch (.work/linuxproof s4/s5: setup2, go2/go5, poll4/poll5, start5, finish5, and batch_summary.py by hand).

Steps (view): 1 the server exists (made in the AWS console: his, outside the app; found here by describe-instances), 2 it is on the
$90 credit guard's stop list (his, in the AWS console; read here when his sign-in may read budgets, else he says he did it),
3 games added (Add several games, gm_srvbatch.py), 4 Check the server (machine_setup.py's check, gm_hostjobs, and the batch's own
checks, gm_srvcheck: an Xbox 360 key left there, a shutdown already set, the idle-stop timer), Set it up when it asks,
5 Start the queue (gm_srvqueue; the app then sets the server's own shutdown to the batch's time limit: cap()), 6 progress (games,
functions an hour, cores busy), 7 Finish the batch (finish(): last copy home, what the server holds and its out-of-memory count,
the server stopped, the bucket's results listed, the batch summary saved and compared with the last batch), 8 the report.

The time limit: the estimate made at Start (gm_estimate, minutes) x 1.25 + 1 h, at least 2 h, at most 72 h; 24 h when there is no
estimate. Set by tick() once the server answers after Start, and again after the server restarts (a restart clears it). It replaces
any shutdown already set there (the check says so before Start, so his Start is the choice).

State: GM_DATA/srvbatch/<machine>.json; the finished batch's summary in GM_DATA/srvbatch/<machine>/<batch>/.
Nearest existing: gm_srvqview.py (the queue's buttons and line) and gm_batchview.py (the summary of a finished queue) - they hold one
queue's games; this orders the whole batch around them and adds what only the scripts did (checks, cap, finish, compare).
"""
import json
import os
import threading
import time
from pathlib import Path

import gm_cloud
import gm_hosts

DATA = gm_hosts.DATA / "srvbatch"
GUARD = "phangrade-credit-guard"  # the AWS budget whose action stops the listed servers at $90 (his, made in the AWS console)
READ_S = 600  # progress read while the queue runs
LOCK, RUNNING = threading.RLock(), set()
BACKOFF = (60, 120, 300, 600)  # a time limit or progress read that failed is tried again after these (it was at every 10 s tick)


def _p(name):
    return DATA / (gm_hosts.safe(name) + ".json")


def load(name):
    try:
        return json.loads(_p(name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _put(name, **kv):
    with LOCK:
        d = dict(load(name), **kv)
        DATA.mkdir(parents=True, exist_ok=True)
        tmp = Path(str(_p(name)) + ".tmp")
        tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
        os.replace(tmp, _p(name))
    return d


def _failed(name, what):
    """A background step that failed (cap, read): its next try waits BACKOFF (review round 2, A2)."""
    n = int(load(name).get(what + "_fails") or 0) + 1
    _put(name, **{what + "_fails": n, what + "_next": time.time() + BACKOFF[min(n, len(BACKOFF)) - 1]})


def _ok(name, what):
    if load(name).get(what + "_fails"):
        _put(name, **{what + "_fails": 0, what + "_next": 0})


def _bg(name, what, f):
    k = (name, what)
    with LOCK:
        if k in RUNNING:
            return False
        RUNNING.add(k)

    def go():
        try:
            f()
        except Exception as e:  # noqa: BLE001 - said on the card
            _put(name, **{what + "_err": str(e)[:300]})
            _failed(name, what)
            print("Server batch %s %s: %s" % (name, what, e), flush=True)
        finally:
            RUNNING.discard(k)
    threading.Thread(target=go, daemon=True).start()
    return True


def _q(name):
    return __import__("gm_srvqueue").load(name)


def cap_hours(q):
    m = (q.get("estimate") or {}).get("minutes")
    return 24.0 if not m else round(min(72.0, max(2.0, m / 60 * 1.25 + 1)), 1)


def _aws_read(name, *args):
    s = gm_cloud.server(name) or {}
    return gm_cloud.aws(["aws", *args] + (["--profile", s["profile"]] if s.get("profile") else []))


# --- his presses -------------------------------------------------------------------------------------------------------------------

def check(name):
    """Check the server: machine_setup.py's check (not in a dry run) and the batch's own checks, in the background."""
    if not gm_cloud.server(name):
        raise ValueError("Fill in the server's id under Server settings first.")
    if not gm_cloud.is_on(name):
        raise ValueError("The server is off. Press Start server first; then Check the server.")
    if not gm_cloud.dry():
        __import__("gm_hostjobs").check_start(name)
    _bg(name, "check", lambda: read(name))
    return "Checking the server. It takes about a minute."


def read(name, held=False, prog=False):
    """The batch's read of the server (gm_srvcheck). prog: the 10-minute progress read, which asks the server only what no other read
    gathers; cores busy and memory come from the sizing read (gm_scale), the key walk from the last check (review round 2, A9). The
    functions so far come from the rows streamed home (gm_stream) in both."""
    C = __import__("gm_srvcheck")
    sz = C.sizing(name) if prog else {}
    d = C.run(name, "prog" if prog else "read", held=held, mem="mem_avail_gb" not in sz)
    if "_fail" in d:
        _failed(name, "read")
        _put(name, check_err=d["_fail"][:300])
        return d
    _ok(name, "read")
    st, q = load(name), _q(name)
    if prog:
        d = {**(st.get("check") or {}), **d, "busy": None, **sz}
    pr = st.get("prog") or {}
    if pr.get("pressed") != q.get("pressed") or "fn" not in pr:  # a new Start: functions counted from here
        pr = {"pressed": q.get("pressed"), "fn": {}, "hist": []}
    for gid, n in C.functions(q).items():
        pr["fn"][gid] = max(pr["fn"].get(gid, 0), n)
    pr["hist"] = (pr.get("hist") or [])[-60:] + [[d["at"], sum(pr["fn"].values()), d.get("busy")]]
    _put(name, check=d, check_err="", prog=pr)
    return d


def guard(name):
    """Is this server on the $90 guard's stop list? Read only (sts, budgets) with his sign-in; 'unknown' when it may not read it."""
    s = gm_cloud.server(name)
    if not s:
        raise ValueError("Fill in the server's id under Server settings first.")
    if gm_cloud.dry():
        return _put(name, guard={"state": "yes", "at": time.time(), "line": "Dry run: taken as on the stop list."})["guard"]["line"]
    r = _aws_read(name, "sts", "get-caller-identity", "--query", "Account", "--output", "text")
    acct = (r.get("out") or "").strip() if r["ok"] else ""
    r = _aws_read(name, "budgets", "describe-budget-actions-for-budget", "--account-id", acct, "--budget-name", GUARD, "--output", "json") if acct else r
    if not r["ok"]:
        g = {"state": "unknown", "line": "The app could not read the credit guard (%s). Check it yourself in the AWS console, then press I have added it." % r["why"]}
    else:
        ids = [i for a in json.loads(r["out"] or "{}").get("Actions", []) for i in ((a.get("Definition") or {}).get("SsmActionDefinition") or {}).get("InstanceIds", [])]
        on = s["instance"] in ids
        g = {"state": "yes" if on else "no", "line": "This server is on the $90 credit guard's stop list." if on else
             "This server is NOT on the $90 credit guard's stop list yet. Add it in the AWS console (see below), then press Check again."}
    return _put(name, guard=dict(g, at=time.time()))["guard"]["line"]


def guard_ok(name):
    _put(name, guard={"state": "his", "at": time.time(), "line": "You said this server is on the $90 credit guard's stop list."})
    return "Noted."


def delkey(name):
    d = __import__("gm_srvcheck").run(name, "delkey")
    if "_fail" in d:
        raise ValueError("The key file could not be cleaned: %s" % d["_fail"][:200])
    st = load(name)
    _put(name, check=dict(st.get("check") or {}, key_files=d["key_files"], key_other=d["key_other"]))
    left = d["key_files"] + d["key_other"]
    return ("The Xbox 360 key was taken off the server." if not left else
            "%d file%s on the server still name the key; tell an agent." % (left, "" if left == 1 else "s"))


def finish(name):
    q = _q(name)
    if any(i["state"] in ("onboard", "rawc", "bring") for i in q["items"]):
        raise ValueError("Games are still running. Wait for them to finish, or press Pause the queue and wait until none is running.")
    _put(name, finish={"running": True, "pressed": time.time(), "lines": []})
    if q.get("on"):  # games still waiting: they stay in the queue, and nothing new starts on the stopped server until he presses Start the queue
        _say(name, "%s %d game%s still waiting stay%s in the queue." % (__import__("gm_srvqueue").pause(name), len(left := [i for i in q["items"] if i["state"] == "waiting"]),
                                                                   "" if len(left) == 1 else "s", "s" if len(left) == 1 else ""))
    _bg(name, "finish", lambda: _finish(name))
    return "Finishing the batch: last copy home, the server's own checks, then it is stopped. This takes a few minutes."


def _say(name, line):
    with LOCK:
        f = load(name).get("finish") or {}
        _put(name, finish=dict(f, lines=(f.get("lines") or []) + [line]))


def _finish(name):
    """The finish's steps; its running flag clears whatever happens, and a finish that stopped on a problem can be pressed again (review
    round 2, A2: running stayed True when the stop or the summary raised)."""
    ok = False
    try:
        _finish_steps(name)
        ok = True
    except Exception as e:  # noqa: BLE001 - said on the card, and by _bg
        _say(name, "Finishing stopped on a problem: %s" % str(e)[:200])
        raise
    finally:
        with LOCK:
            f = dict(load(name).get("finish") or {}, running=False)
            _put(name, finish=dict(f, at=time.time()) if ok else f)


def _finish_steps(name):
    import gm_srvhome
    q, on = _q(name), gm_cloud.is_on(name) or gm_cloud.dry()
    items = [i for i in q["items"] if i["state"] in ("done", "failed")]
    if on:
        for it in items:
            if it.get("left") and not gm_srvhome.safe(name, it):
                gm_srvhome.pull(name, it)
    unsafe = [i["name"] for i in items if i.get("left") and not gm_srvhome.safe(name, i)]
    _say(name, "Results: %d of %d finished games are on this laptop or in the bucket%s." % (len(items) - len(unsafe), len(items), "; not yet: " + ", ".join(unsafe) if unsafe else ""))
    if on:
        d = read(name, held=True)
        if "_fail" in d:
            _say(name, "The server's own checks could not run: %s" % d["_fail"][:200])
        else:
            held = d.get("games") or []
            _say(name, "Out of memory on the server: %s time%s. It still holds %d game folder%s (%.1f GB)%s." % (
                d.get("oom"), "" if d.get("oom") == 1 else "s", len(held), "" if len(held) == 1 else "s", sum(g.get("gb") or 0 for g in held),
                ": " + ", ".join(g["dir"] for g in held[:8]) if held else ""))
            if d.get("key_files") or d.get("key_other"):
                _say(name, "The Xbox 360 key is still on the server: press Delete it from the server before you stop it next time.")
    if gm_cloud.server(name) and gm_cloud.is_on(name):
        _say(name, gm_cloud.stop(name, "you pressed Finish the batch"))
    end = time.time() + 300
    while gm_cloud.server(name) and time.time() < end and gm_cloud.state(name).get("aws_state") not in ("stopped", "terminated"):
        time.sleep(10)
        if gm_cloud.dry():
            gm_cloud.look(name)
    if gm_cloud.server(name):
        s = gm_cloud.state(name).get("aws_state")
        _say(name, "The server is stopped." if s == "stopped" else "The server shows %s: check in the AWS console that it stops." % (s or "an unknown state"))
    _say(name, _bucket(name, q))
    _say(name, _summary(name, q))


def _bucket(name, q):
    s = gm_cloud.server(name) or {}
    if not s.get("disc_bucket"):
        return "No bucket is set, so no results were put there."
    pre = "results/%s/" % __import__("gm_srvresults")._part(q.get("batch") or time.strftime("%Y-%m-%d"))
    if gm_cloud.dry():
        return "Dry run: the bucket %s/%s was not listed." % (s["disc_bucket"], pre)
    r = _aws_read(name, "s3api", "list-objects-v2", "--bucket", s["disc_bucket"], "--prefix", pre, "--query", "Contents[].[Key,Size]", "--output", "json")
    if not r["ok"]:
        return "The bucket's results could not be listed: %s" % r["why"]
    per = {}
    for k, n in json.loads(r["out"] or "null") or []:
        g = k[len(pre):].split("/")[0]
        per[g] = per.get(g, 0) + n
    _put(name, bucket={"prefix": pre, "per": per})
    return "In the bucket under %s: %d game%s, %.1f MB." % (pre, len(per), "" if len(per) == 1 else "s", sum(per.values()) / 2**20)


def _dir(name, batch=None):
    return DATA / gm_hosts.safe(name) / (batch or "")


def _summary(name, q):
    import gm_batchview
    bs, r = gm_batchview.get(name, True)
    if not r:
        return "No game finished, so there is no batch summary."
    out = _dir(name, __import__("gm_srvresults")._part(q.get("batch") or time.strftime("%Y-%m-%d")))
    out.mkdir(parents=True, exist_ok=True)
    (out / "batch_summary.json").write_text(json.dumps(r, indent=1), encoding="utf-8")
    (out / "batch_summary.html").write_text(bs.page(r), encoding="utf-8")
    old = sorted((p for p in _dir(name).glob("*/batch_summary.json") if p.parent != out), key=lambda p: p.stat().st_mtime)
    cmp = ""
    if old:
        import batch_workorders as W  # beside batch_summary.py: gm_batchview put the kit's tools on the path
        cmp = W.compare_text(str(old[-1]), str(out / "batch_summary.json"))
        (out / "compare.txt").write_text(cmp, encoding="utf-8")
    _put(name, report={"dir": str(out), "compare": cmp, "against": old[-1].parent.name if old else ""})
    t = r["totals"]
    return "Batch summary saved: %d games, %s functions, %d PASS%s." % (t["games"], t["functions"], t["PASS"], ", compared with batch " + old[-1].parent.name if old else "")


# --- the loop: the time limit and the progress read ---------------------------------------------------------------------------------

def tick():
    if os.environ.get("GM_READONLY"):
        return
    for m in gm_hosts.added():
        n = m["name"]
        if not gm_cloud.server(n) or not _q(n).get("on") or gm_hosts.status(n).get("state") != "ready" or gm_cloud.state(n).get("phase") != "on":
            continue
        st, q, cs = load(n), _q(n), gm_cloud.state(n)
        c = st.get("cap") or {}
        now = time.time()
        if (c.get("pressed") != q.get("pressed") or (cs.get("up_at") or 0) > c.get("armed_at", 0) or cs.get("ip") != c.get("ip")) and now >= st.get("cap_next", 0):
            _bg(n, "cap", lambda n=n: cap(n))
        if now - (st.get("check") or {}).get("at", 0) > READ_S and now >= st.get("read_next", 0):
            _bg(n, "read", lambda n=n: read(n, prog=True))


def cap(name):
    """Sets the server's shutdown to the batch's time limit, counted from his Start (what is left of it after a restart)."""
    q, cs = _q(name), gm_cloud.state(name)
    hours = cap_hours(q)
    end = (q.get("pressed") or time.time()) + hours * 3600
    mins = int((end - time.time()) / 60)
    if mins < 10:
        return _put(name, cap={"pressed": q.get("pressed"), "hours": hours, "end": end, "armed_at": time.time(), "ip": cs.get("ip"),
                               "line": "The batch's time limit of %s hours is reached: the server is not given a new one." % hours})
    d = __import__("gm_srvcheck").run(name, "arm", minutes=mins)
    ok = "_fail" not in d and d.get("rc") == 0
    _ok(name, "cap") if ok else _failed(name, "cap")
    line = ("The server switches itself off at %s (the batch's time limit, %s hours from Start), even if this laptop is off." % (time.strftime("%a %H:%M", time.localtime(end)), hours)
            if ok else "The batch's time limit could not be set on the server: %s" % (d.get("_fail") or d.get("said") or "no answer")[:200])
    _put(name, cap={"pressed": q.get("pressed"), "hours": hours, "end": end, "armed_at": time.time() if ok else 0, "ip": cs.get("ip") if ok else None, "line": line, "ok": ok})


def register(gm_routes, all_):
    import gm_srvbatchview as V
    gm_routes.GET["/api/srvbatch"] = lambda q: {"machines": {m["name"]: V.view(m["name"]) for m in gm_hosts.added() if gm_cloud.server(m["name"]) or m.get("cloud")}}
    for k, f in (("check", check), ("guard", guard), ("guardok", guard_ok), ("delkey", delkey), ("finish", finish)):
        gm_routes.POST["/api/srvbatch/" + k] = lambda d, f=f: {"said": f(str(d.get("name", "")))}
    gm_routes.GET["/api/srvbatch/report"] = lambda q: V.report((q.get("name") or [""])[0])
    gm_routes.GET["/api/srvbatch/file"] = lambda q: V.file((q.get("name") or [""])[0], (q.get("f") or ["json"])[0])
