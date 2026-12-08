"""Game Monitor: a queue of games for one machine he added ("Add to this server's queue", then Start the queue). Each game in turn:
Onboard, then Raw C (its chain of presses, gm_chain.py), then Bring back and clear (gm_space.bring: the results are copied here and
checked, and only then is the game's folder on the server deleted, so its disk never fills), then the next game. The space check runs
before each upload (gm_steps.launch -> gm_space.guard), counting what the other games in flight there will still need. A game that
fails is still brought back and cleared, says why, and the queue goes on. When the queue is empty and the machine is marked "Shut this
machine down when a run finishes", the server is stopped (gm_cloud.stop for one with AWS details; else gm_autostop's shutdown, which
waits while a queue holds the machine). A failed bring back is tried again; after its tries the game stays on the queue as failed
with its results on the server, Start the queue brings them again, and results only there hold the machine on (gm_srvretry).

Several at once: the server sizes itself (core/admit there, read by gm_scale.py): it raises its games one at a time while it has
room, and the queue starts the next game when it reports room, up to the machine's "Games at the same time" (gm_hosts.at_once, the
most). Each runs in its own folder with its own TEMP, verdicts and run records (tools/machine_size.py, DP_GAMES_AT_ONCE). Translator coverage only (a game's "coverage" mark, the default for "Add several games"): its chain runs only what
raw C needs (tools/AutoOnboard/onboard_coverage.py says which stages are left out and why).

Who decides: this laptop. Each step runs detached on the server (gm_srvjob.py): a dropped connection costs only time, nothing new starts
while it is away, so the server goes idle and its own idle shutdown switches it off. Back here the queue goes on if it is on, else waits
("The server is off. Press Start server to carry on."); a server starts only on his press (gm_cloud.Press), Start the queue included.

The state is GM_DATA/srvqueue/<machine>.json, so a restart of the app picks it up (gm_auto.loop calls tick() every few seconds).
GM_CLOUD_DRYRUN=1: each start prints what it would start and the next tick takes it as finished (to try the order without a server).
The page's data, routes and command line are in gm_srvqview.py.

Nearest existing: gm_wait.py (a press that waits for a busy machine, started through the same start paths) - one step of one game;
gm_auto.py (the whole route of one game) picks its own machine and has no bring back. This holds the order of several games on one
machine and the step each is at, and starts each through gm_steps (the paths his presses take).
"""
import json
import os
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gm_cloud  # noqa: E402
import gm_hosts  # noqa: E402
import gm_reach  # noqa: E402
import gm_srvretry as R  # noqa: E402

DATA = gm_hosts.DATA / "srvqueue"
LOCK = threading.RLock()
WORKING = {}  # (machine, game id) -> what its start thread is doing (this process only)
ACTIVE = ("onboard", "rawc", "bring")
SAY = {"waiting": "Waiting its turn.", "onboard": "Onboard", "rawc": "Raw C", "bring": "Bringing the results back and clearing it from the server",
       "done": "Done", "failed": "Stopped on a problem"}


def _p(name):
    return DATA / (gm_hosts.safe(name) + ".json")


def load(name):
    try:
        return json.loads(_p(name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"machine": name, "on": False, "items": [], "line": ""}


def save(q):
    gm_hosts._ro()
    DATA.mkdir(parents=True, exist_ok=True)
    tmp = Path(str(_p(q["machine"])) + ".tmp")
    tmp.write_text(json.dumps(q, indent=1), encoding="utf-8")
    os.replace(tmp, _p(q["machine"]))


def _game(gid):
    import gm_routes
    return gm_routes.GAME(gid)


def add(name, gid, g=None, disc=None, coverage=False):
    if not gm_hosts.is_added(name):
        raise ValueError("Only a machine you added has a queue.")
    g = g or _game(gid)
    import gm_onboard
    if g.get("console") not in gm_onboard.CONS or not g.get("dir"):
        raise ValueError("The app cannot onboard %s." % g["name"])
    with LOCK:
        q = load(name)
        if any(i["gid"] == gid and i["state"] in ("waiting",) + ACTIVE for i in q["items"]):
            raise ValueError("%s is already in this queue." % g["name"])
        old = next((i.get("disc") for i in q["items"] if i["gid"] == gid and i.get("disc")), None)  # its earlier entry's disc (a bucket's or a loose one)
        q["items"] = [i for i in q["items"] if i["gid"] != gid] + [{"gid": gid, "name": g["name"], "state": "waiting", "line": SAY["waiting"],
                                                                   "added": time.time(), "rid": "", "t0": None, "t1": None, "disc": disc or gm_onboard.disc_for(g) or old, "coverage": bool(coverage)}]
        save(q)
    return "%s is in %s's queue (number %d).%s" % (g["name"], name, sum(1 for i in q["items"] if i["state"] == "waiting"), "" if q["items"][-1]["disc"] or gm_onboard.state_from(
        gm_onboard.verdicts(g)) == "done" else " No disc was found for it yet (not in its LOCATIONS.md, not in %s): it is looked for again when its turn comes." % g["dir"])


def coverage(name, gid):
    """True when this game is on this machine's queue (not yet finished) as Translator coverage only."""
    return any(i["gid"] == gid and i.get("coverage") and i["state"] in ("waiting",) + ACTIVE for i in load(name)["items"])


def set_coverage(name, gid, on):
    """His tick of Translator coverage only on a game that has not started yet."""
    with LOCK:
        q = load(name)
        it = next((i for i in q["items"] if i["gid"] == gid), None)
        if not it or it["state"] != "waiting":
            raise ValueError("Only a game still waiting its turn can be changed.")
        it["coverage"] = bool(on)
        save(q)
    return "%s: %s." % (it["name"], "translator coverage only (no game window, boot test or launcher entry)" if on else "the full route, up to a boot test")


def note_s3(name, gid, status, say, dest):
    _set(name, gid, s3={"status": status, "say": say, "dest": dest})


def remove(name, gid):
    """Takes a waiting game off, or a finished one off the list. A game in progress is stopped on its own page first."""
    with LOCK:
        q = load(name)
        it = next((i for i in q["items"] if i["gid"] == gid), None)
        if not it:
            raise ValueError("That game is not in this queue.")
        R.may_remove(name, it, it["state"] in ACTIVE)
        q["items"] = [i for i in q["items"] if i["gid"] != gid]
        save(q)
    return "%s is off the queue." % it["name"]


def start(name, pressed):
    """His Start the queue (the route made the press; a server that is off was started by the same press)."""
    assert pressed is True, "a queue starts only on his press"
    with LOCK:
        q = load(name)
        if not R.retry_left(name, q) and not _open(q):
            raise ValueError("Add a game to the queue first.")
        old, kit = q.get("kit"), __import__("gm_srvpin").pin_now()  # every launch of this run of the queue sends this kit commit (gm_srvpin.py)
        q.update(on=True, pressed=time.time(), kit=kit, line="Started. Each game is onboarded, converted to C, brought back here and cleared from the server. "
                 "The kit stays at %s until the queue is empty or you start it again." % kit[:10])
        q["line"] += " " + __import__("gm_estimate").started(name, q)  # the time estimate, before anything starts (gm_estimate.py)
        q.setdefault("batch", time.strftime("%Y-%m-%d"))  # the results' folder in the bucket (gm_srvresults.py)
        save(q)
    if old and old != kit:
        __import__("gm_srvpin").unpin(old)
    try:  # pressing Start on a server means he wants it used: auto-tick for heavy work so games don't immediately fail
        import gm_autoset
        s = gm_autoset.get()
        if name not in s.get("machines", []):
            gm_autoset.put({"machines": s.get("machines", []) + [name]})
    except (OSError, ValueError):
        pass
    return q["line"]


def pause(name):
    with LOCK:
        q = load(name)
        q.update(on=False, line="Paused. The steps going now finish on the server; nothing new starts until you press Start the queue.")
        save(q)
    return q["line"]


def holds(name):
    """True while games of his queue wait or are in flight here, paused or not, or results only here were left by a failed bring back
    (gm_srvretry.left_behind): gm_autostop waits for it, so the server is never stopped under them."""
    return _open(load(name)) or bool(R.left_behind(name))


def _open(q):
    return any(i["state"] in ("waiting",) + ACTIVE for i in q["items"])


def check(name, q):
    """The queue's one state-invariant check (called by _tick on every pass; tests call it too). Returns the problems found, each already
    repaired in q (the caller saves): it logs and recovers, never raises. Invariants: every item's state is one the queue knows; a game is
    open once at most; `on` is a bool; an open item holds the server, paused or not (holds); results left there are never done; a game
    AWS's take-back of the server ended is never failed or done for it, it goes back in the queue (gm_srvretry.takeback_repair)."""
    bad, seen = [], set()
    try:
        for i in q["items"]:
            bad += R.takeback_repair(name, i)  # first: a game put back is open from here on
            if i.get("state") not in SAY:
                bad.append("%s has the unknown state %r" % (i.get("name"), i.get("state")))
                i.update(state="failed", line="Stopped on a problem: the queue lost track of this game's step.", t1=i.get("t1") or time.time())
            elif i["state"] in ("waiting",) + ACTIVE:
                if i["gid"] in seen:
                    bad.append("%s is open twice" % i["name"])
                    i.update(state="failed", line="Stopped on a problem: it was in the queue twice.", t1=time.time())
                seen.add(i["gid"])
            bad += R.left_done(i)
        if not isinstance(q.get("on"), bool):
            bad.append("the queue's on is %r" % (q.get("on"),))
            q["on"] = False
        if _open(q) != bool(seen):
            bad.append("holds and the open items disagree")
    except Exception as e:  # noqa: BLE001 - a fault in the check is said, never a crash of the app's loop
        bad.append("the check itself failed: %r" % (e,))
    for b in bad:
        print("Server queue %s: invariant broken: %s" % (name, b), flush=True)
    return bad


def _set(name, gid, **kv):
    with LOCK:
        q = load(name)
        for i in q["items"]:
            if i["gid"] == gid:
                was = (i.get("state"), i.get("line"))
                i.update({k: v for k, v in kv.items() if k != "q_line"})
                if (i.get("state"), i.get("line")) != was:  # the queue's decisions, in the game's own log (gm_qlog.py)
                    __import__("gm_qlog").note(gid, "queue on %s: %s | %s" % (name, i.get("state"), i.get("line")))
        if "q_line" in kv:
            q["line"] = kv["q_line"]
        save(q)


def _in_thread(name, gid, what, f):
    """The start of a step or a bring back sends things over ssh (a disk check, a disc): its own thread, one per game on the machine."""
    if (name, gid) in WORKING:
        return
    WORKING[(name, gid)] = what

    def go():
        try:
            f()
        except Exception as e:  # noqa: BLE001 - the queue says it and goes on
            print("Server queue %s: %s" % (name, e), flush=True)
        finally:
            WORKING.pop((name, gid), None)
    threading.Thread(target=go, daemon=True).start()


def _launch(name, it, step):
    import gm_chain
    import gm_steps
    if gm_cloud.dry():
        print("DRY RUN, not started: %s of %s on %s%s" % ("Onboard" if step == 0 else "Raw C", it["name"], name, " (coverage only)" if it.get("coverage") else ""), flush=True)
        return _set(name, it["gid"], state=("onboard", "rawc")[step], rid="dry", line=SAY[("onboard", "rawc")[step]] + " (dry run).", t0=it["t0"] or time.time())
    try:
        g = _game(it["gid"])
        it = dict(it, disc=it.get("disc") or __import__("gm_onboard").disc_for(g))  # none when it was added: looked for again at every start, and kept
        step = R.first_step(name, it, g) if step == 0 else step  # an old record reconciled; a finished Onboard goes on to Raw C
        rec = gm_steps.launch(g, name, it.get("disc")) if step == 0 else gm_steps.start_run(it["gid"], name, 1)
    except ValueError as e:
        if "busy" in str(e):
            return _set(name, it["gid"], line="Waiting: %s" % e)
        if "have not ticked" in str(e):  # local config refusal before anything ran: pause instead of failing all games & stopping the server
            with LOCK:
                q = load(name)
                q.update(on=False, line="Paused: %s" % e)
                save(q)
            return _set(name, it["gid"], line="Paused: %s" % e)
        if R.cut(e) and R.again(name, it, step, str(e), _set, machine=R.by_machine(name, e, time.time()), state=it["state"] if step == 0 else "rawc",
                                t0=it["t0"] or (time.time() if step else None)):
            return
        return _set(name, it["gid"], state="failed" if step == 0 else "bring", line="It did not start: %s" % e, t0=it["t0"] or time.time(), t1=time.time() if step == 0 else None)
    if step == 1:
        gm_chain.begin(rec["gid"], rec["machine"], rec)  # as his own press: the Raw C presses carry on by themselves
    _set(name, it["gid"], state=("onboard", "rawc")[step], rid=rec["id"], line=SAY[("onboard", "rawc")[step]] + " is running on the server.", t0=it["t0"] or time.time(), again=0, disc=it.get("disc"))


def _bring(name, it, failed):
    """Bring back and clear: his Start the queue is the request (its button says so), so clear is pressed=True here only. It acts on this
    game's own folder there (onboard_bring.py --remote-dir), so the other games in flight carry on."""
    import gm_space
    if gm_cloud.dry():
        print("DRY RUN, not started: bring back and clear %s from %s" % (it["name"], name), flush=True)
        return _set(name, it["gid"], state="bring", rid="dry", bring_at=time.time(), failed=failed)
    if R.taken(name):  # AWS has it taken back: nothing to read or bring, the bring waits for the server to come back
        return R.bring_refused(name, it, failed, "is not in the last disk check", None, _set)
    c = gm_space.check(name, results=False, seconds=300)
    try:
        gm_space.bring(it["gid"], name, True, True, _game(it["gid"]), results=bool(it.get("coverage")))
        _set(name, it["gid"], state="bring", bring_at=time.time(), failed=failed, line=SAY["bring"] + ".")
    except ValueError as e:  # busy, the disk unread (waits), or nothing of it on the server (it never started there): nothing to bring
        R.bring_refused(name, it, failed, str(e), c, _set)


def _server_wait(name):
    """'' when the machine can take the next step now, else the one line the queue shows. A rented server's real state is read again
    (describe-instances: free, read only) at most every 2 minutes, so one that switched itself off when idle is not handed a game."""
    gm_reach.recover(name)  # not answering: a rented server's address is read again (AWS may have restarted it at a new one)
    if not gm_cloud.dry() and gm_cloud.server(name) and __import__("gm_takeback").note(name):  # AWS took it back: logged once, the one line
        return __import__("gm_takeback").line(name)
    dn = gm_reach.down(name)  # the app's calls to it fail in a row (gm_reach.py): the one line, and nothing new starts
    if dn:
        return dn
    if gm_cloud.server(name):
        gm_cloud.look_soon(name, 120)  # in its own thread: this runs under LOCK on the app's loop (the next tick sees the answer)
    if gm_cloud.server(name):
        ph = gm_cloud.BUSY.get(name) or gm_cloud.state(name).get("phase")
        if ph == "starting":
            return "Waiting for the server to start."
        if ph in ("off", "stopping"):
            return "The server is off. Press Start server to carry on."
    st = gm_hosts.status(name)
    if st.get("state") == "ready":
        __import__("gm_spot").ensure(name)  # a Spot server's take-back watcher, on with no hand step
        return ""
    if st.get("state") in (None, "", "unknown", "off"):
        try:  # server is on and answering, just unchecked: kick off Check automatically instead of waiting for another click
            hj = __import__("gm_hostjobs")
            if name not in hj.CHECKING:
                hj.check_start(name)
            return "Checking the machine before starting work..."
        except (OSError, ValueError):
            pass
    return "Waiting: %s" % st.get("plain", "the machine is not ready.")


def _step(name, it, wait, dry, paused=False):
    """One game in flight: carries it to its next step when the one it is at has ended. Paused: its results still come home (bring),
    but no next step starts."""
    import gm_chain
    import gm_onboard
    import gm_runs
    import gm_space
    go = lambda what, f: _set(name, it["gid"], line="Paused: its next step starts when you press Start the queue.") if paused and what == "start"         else _in_thread(name, it["gid"], what, f)  # noqa: E731
    if it.get("again"):  # cut off (gm_srvretry.py): the same step starts again once the server answers; its line says so meanwhile
        return None if wait else go("start", lambda: _launch(name, it, it["again"] - 1))
    r = None if dry else next((x for x in gm_runs.runs_for(it["gid"]) if x["id"] == it["rid"]), None)
    if r and r["state"] == "running" and R.unread(r):  # after a restart of the app nothing is shown as running until the server has said so
        return _set(name, it["gid"], line="Checking with the server what is still running there (the app started at %s)." % time.strftime("%H:%M", time.localtime(R.STARTED)))
    if r and r["state"] == "running":
        return _set(name, it["gid"], line="%s is running on the server%s." % (SAY[it["state"]], "" if not wait else " (" + wait.rstrip(".") + ")"))
    if it["state"] == "onboard":
        if dry or gm_onboard.state_from(gm_onboard.verdicts(_game(it["gid"]))) == "done":
            return go("start", lambda: _launch(name, it, 1))
        if R.run_cut(r, name) and R.again(name, it, 0, R.why(r), _set, machine=R.by_machine(name, R.why(r), r["started"], r["state"])):  # Raw C's: its chain
            return
        why = R.stage_why(_game(it["gid"])) or (((gm_runs._read(gm_runs.DATA / (it["rid"] + ".state.json")) or {}).get("tail") or [""])[-1] or "").strip()
        line = "Onboard did not finish: %s" % why if why else "Onboard did not finish (%s)." % (r or {}).get("state", "ended")
        it = dict(it, line=line, why=line)
        _set(name, it["gid"], line=it["line"] + " Its results are brought back and the queue goes on.", why=it["line"])  # the run's own last line: why it stopped
        return go("bring", lambda: _bring(name, it, True))
    if it["state"] == "rawc":
        c = None if dry else gm_chain.load(it["gid"])
        if c and c.get("on"):
            cr = gm_runs._read(gm_runs.DATA / (c["rid"] + ".json")) or {}
            if cr and R.unread(cr):
                return _set(name, it["gid"], line="Checking with the server what is still running there (the app started at %s)." % time.strftime("%H:%M", time.localtime(R.STARTED)))
            return _set(name, it["gid"], line="Raw C is running on the server (pass %d).%s" % (c.get("presses", 1), __import__("gm_stream").line(it["gid"])))
        cut, mach = R.chain_cut(name, c)
        if cut and R.again(name, it, 1, c.get("say") or gm_reach.taken_line(name, c.get("since", 0)), _set, machine=mach):
            return
        failed = bool(c) and c.get("why") != "done"
        if failed:  # the cause is kept apart (why): the bring's own lines replace line; stopped: his Stop, not a fault
            it = dict(it, line="Raw C stopped: %s" % (c.get("say") or c.get("why")), stopped=c.get("why") == "you")
            it["why"] = it["line"]
            _set(name, it["gid"], line=it["line"], why=it["line"], stopped=it["stopped"])
        return go("bring", lambda: _bring(name, it, failed))
    if it["state"] == "bring":
        if not it.get("bring_at") and not it.get("rid") == "dry":
            return None if time.time() - it.get("bring_wait", 0) < 60 else go("bring", lambda: _bring(name, it, bool(it.get("failed"))))
        j = None if dry else gm_space.job(it["gid"], name)
        if j and j["running"]:
            return
        ok = dry or bool(j and j["ok"])
        said = " ".join(j["lines"]) + j["msg"] if j else ""
        if not ok and j and (j["state"] in ("lost", "interrupted") or R.cut(said)) and R.again(name, it, None, j["msg"] or j["state"], _set,
                                                                                            machine=R.by_machine(name, said, j["started"], j["state"]), bring_at=None):
            return
        if not ok and R.bring_failed(name, it, (j or {}).get("msg") or (j or {}).get("state") or "", _set):  # tried again; after its tries: left
            return
        end = ("Stopped early; its results are on this laptop and it is cleared from the server." if it.get("stopped") else
               "Done: the results are on this laptop and it is cleared from the server.") if ok else R.left_line(name, dict(it, left=time.time()), (j or {}).get("msg") or "the bring back did not finish")
        s3 = (it.get("s3") or {}).get("say", "")
        _set(name, it["gid"], state="failed" if it.get("failed") or not ok else "done", t1=time.time(), left=None if ok else time.time(), line=(it.get("why", "") + " " if it.get("failed") and not it.get("stopped") else "") + end + (" " + s3 if s3 else ""))
        __import__("gm_estimate").learn(name, it)  # its measured rates, for the next estimate


def _tick(name):
    q = load(name)
    if check(name, q):
        save(q)
    paused = not q.get("on")
    if paused and not any(i["state"] in ACTIVE for i in q["items"]):
        return
    active = [i for i in q["items"] if i["state"] in ACTIVE]
    waiting = [i for i in q["items"] if i["state"] == "waiting"]
    if not active and not waiting and not paused:
        if any(k[0] == name for k in WORKING):
            return
        keep, line = R.queue_empty(name, q, "Every game in the queue is finished." + __import__("gm_estimate").done(q))
        if keep:  # results still left there: the machine stays on, bounded (gm_srvretry.kept_on)
            return _set(name, "", q_line=line)
        q.update(on=False, line=line)
        __import__("gm_srvpin").unpin(q.pop("kit", None))  # the queue run ends: the next Start pins the kit of that moment
        return save(q)
    dry, wait = gm_cloud.dry(), _server_wait(name)
    if not dry and (gm_reach.down(name) or R.taken(name)):  # not answering or taken back by AWS: no step starts, nothing is brought back
        for it in active:
            if it["state"] in ("onboard", "rawc") and not (name, it["gid"]) in WORKING:
                _set(name, it["gid"], line=R.away_line(name, it, SAY[it["state"]]))
        return _set(name, "", q_line=wait)
    for it in active:
        if (name, it["gid"]) not in WORKING:
            _step(name, it, wait, dry, paused)
    if paused:
        return
    room, why = _room(name, active, waiting, dry)
    nxt = [i for i in waiting if (name, i["gid"]) not in WORKING][:max(0, room)]
    if nxt and wait:
        return _set(name, nxt[0]["gid"], q_line=wait)
    for it in nxt:
        _in_thread(name, it["gid"], "start", lambda it=it: _launch(name, it, 0))
    now = [i["name"] for i in active] + [i["name"] for i in waiting if (name, i["gid"]) in WORKING or i in nxt]
    if any(i["line"].startswith("Checking with the server") for i in load(name)["items"] if i["state"] in ACTIVE):
        _set(name, "", q_line="Checking with the server what is still running there.")
    elif now:
        _set(name, "", q_line="Working on %s.%s" % (", ".join(now), " " + why if why and waiting else ""))


def _room(name, active, waiting, dry):
    """(games to start now: 0 or 1, the line when the server's sizing is off). Memory and disk count every game still starting: a start
    going holds the next (gm_scale.room), and a game whose processes are not in the last memory read yet is taken off it (pending)."""
    import gm_runs
    import gm_scale
    starting = sum(1 for i in waiting if (name, i["gid"]) in WORKING)
    pending = 0 if dry else sum(1 for i in active if i["state"] in ("onboard", "rawc") and not gm_scale.counted(name, gm_runs.active(i["gid"])))
    return gm_scale.room(name, gm_hosts.at_once(name), len(active), starting, pending)


def tick():
    if os.environ.get("GM_READONLY"):
        return
    __import__("gm_srvbatch").tick()  # packed discs added with "Add several games" for a machine with no bucket: unpacked here, then queued
    if not DATA.exists():
        return
    for p in DATA.glob("*.json"):
        name = load_name(p)
        if name and gm_hosts.is_added(name):
            __import__("gm_srvpoll").sweep(name, load(name)["items"], WORKING)  # in the background, side by side (gm_srvpoll.py)
            with LOCK:
                _tick(name)


def load_name(p):
    try:
        return json.loads(p.read_text(encoding="utf-8")).get("machine")
    except (OSError, ValueError):
        return None


def view(name):
    return __import__("gm_srvqview").view(name)


def register(gm_routes, all_):
    return __import__("gm_srvqview").register(gm_routes, all_)


if __name__ == "__main__":
    __import__("gm_srvqview").main()
