"""Game Monitor: a game on a server's queue (gm_srvqueue.py) that was cut off goes back in the queue by itself. A cut is the server or the
connection going away, not a problem of the game's own: AWS taking a Spot server back, an ssh drop (exit 255), the app closed while it sent
a disc, a disc fetch that lost touch, a run that vanished there with no end record. The same step starts again and carries on from what is
on the server's disk (the fetched disc, the finished stages' verdicts, the functions already judged).

Whose fault: a cut the machine caused (its words say the connection or the server went away, AWS marked the run interrupted, or the machine
stopped answering or was restarted while the run was going: gm_reach) never uses up the game's TRIES; only a cut with no sign of the machine
(a run that vanished while the machine kept answering) does. MACHINE_CAP is a safety stop for a server that keeps going away all night.
On 2026-12-04 Sonic Shuffle stopped "cut off 5 times" after four take-backs, all the machine's.

A fresh queue entry (fresh()): the laptop's own record of an earlier round (.work/onboard, decomp) is reconciled with what the server holds
before Onboard starts. On 2026-12-04 thirteen requeued games failed in under a minute ("Onboard did not finish (finished)", "--disc ... no
such file") because the old record named a server folder that was already cleared, so the launch planned nothing to run there and fell
back to this laptop. Now: the server still holds the game's folder -> its work is resumed (and a finished Onboard goes straight to Raw C);
it does not -> the old record is set aside here (renamed, never deleted: gm_space.requeue_aside) and the game onboards afresh.

A bring back that fails (not a cut) is tried again, BRING_TRIES in all (bring_failed). After that its results are "left" on the
server: the queue's end (queue_empty) and gm_autostop keep the machine on while they are neither brought back since nor copied here
or to the bucket by gm_srvhome.py (its safe()), with no time limit (his AWS budget guard is the cost limit), said on the queue's
line, and the server's own idle shutdown is held KEEP_ON_S at a time, renewed (a .keep-on.json in its games folder, read by
server_agent.py). Dynamite Cop, 2026-12-05: its bring back failed once (Access is denied on the final rename here), and the empty
queue stopped the server with the results still on it. Such a game stays on the queue as failed ("Results still on the server"),
cannot be taken off, and his Start the queue sends it to its bring back again (retry_left). Crazy Taxi, 2026-12-07: three bring
backs failed on the clear's check, the game was shown done and taken off, and the server was stopped (a copy was here and in the
bucket, so that stop was allowed; the dropped game was not).

A Raw C pass that stopped on a problem outside its functions (its words carry tools/prepare_halt.BROKE: a Ghidra server that would
not start twice in a row, the judge's inputs changing under it) goes back in the queue too, INFRA_TRIES times, without using the
game's TRIES; after that it stops as before. Crazy Taxi, Linux server 2026-12-06: one Ghidra start died ("Permission denied") and
the game was left stopped after one pass with 1,376 functions never tried.

AWS taking a Spot server back (gm_takeback.py) is the machine's cut at every stage: the queue waits for the server to come back and the
game carries on from its saved progress. A Raw C press that could not reach a server AWS is taking does not count as a pass that got
nowhere (press_cut), a disk check that did not answer is never "nothing of it is there" (bring_refused), and check() puts back in the
queue a game a take-back ended as failed or done (takeback_repair). Linux64, 2026-12-07: four games failed, two shown done, at 22:36 and 23:01.

Nearest existing: gm_reach.restarted_since (a run lost after a recorded server restart) and gm_chain's "interrupted" stop - each covers
one cause at one stage; this is the one test the queue applies to every cause at every stage.
"""
import re
import time

import gm_runs

TRIES = 5  # restarts of a game after cuts with no sign of the machine
BRING_TRIES, BRING_GAP_S, KEEP_ON_S = 3, 120, 3600  # a bring back's tries, the wait between them, the most a machine stays on for left results
MACHINE_CAP = 40  # restarts after the machine's own cuts: only a safety stop
INFRA_TRIES = 2  # restarts of a Raw C pass that stopped on a problem outside its functions
INFRA = re.compile(r"the prepare step broke after")  # tools/prepare_halt.BROKE: the pass's stop was the run's, not its functions'
MACHINE = re.compile(r"exit 255|gave no answer|did not answer within|lost touch with|app was closed while it was sending|connection (?:timed out|reset|refused|closed)|"
                     r"broken pipe|no route to host|could not resolve hostname|kex_exchange|took the server back|is off. Press Start server|server is off|stopped answering|"
                     r"waiting for the server to come back|access is denied: '[^']*\.tmp'", re.I)  # the last: a file here held open (WinError 5)
VANISHED = re.compile(r"nothing of this run is alive there any more", re.I)


def cut(text):
    """True when the text says the server or the connection went away, or the run vanished there."""
    return bool(text and (MACHINE.search(str(text)) or VANISHED.search(str(text))))


def outage(name, since):
    """True when the machine stopped answering (gm_reach: a streak of failed calls that ended after `since`, or one going on now) or was
    started again after `since`: whatever ended in that time was cut by the machine."""
    import gm_reach
    d = gm_reach.get(name)
    return ((d.get("back_at") or 0) > (since or 0) or d.get("fails", 0) >= gm_reach.MISSES or gm_reach.restarted_since(name, since or 0)
            or __import__("gm_takeback").since(name, since or 0))


def infra(text):
    """True when the text says a pass stopped on a problem outside its functions (the module docstring)."""
    return bool(text and INFRA.search(str(text)))


def by_machine(name, text, since, state=None):
    """True for a cut the machine caused (it does not use up the game's tries)."""
    return state == "interrupted" or bool(text and MACHINE.search(str(text))) or outage(name, since)


def why(r):
    """A run's last words (its state file's tail), or its state."""
    st = gm_runs._read(gm_runs.DATA / (r["id"] + ".state.json")) or {}
    return " ".join(x.strip() for x in (st.get("tail") or [])[-3:] if x and x.strip()) or "it was %s" % r.get("state")


def run_cut(r, name=None):
    """True for a run that ended because it was cut off: interrupted or lost there, ended here with a cut as its last words (a start that
    could not reach the server ends "finished" with rc 1), or ended unfinished while the machine was away (name given). His Stop and a run
    still going are never a cut."""
    if not r or r.get("state") in ("running", "stopped"):
        return False
    return r.get("state") in ("interrupted", "lost") or (r.get("rc") != 0 and cut(why(r))) or bool(name and outage(name, r.get("started")))


def chain_cut(name, c):
    """(cut, by the machine) for the Raw C chain's stop (gm_chain.py): interrupted by AWS, a cut's words, or ended unfinished while the
    machine was away during its last press. His Stop and a finished conversion are never a cut."""
    if not c or c.get("on") or c.get("why") in ("done", "you"):
        return False, False
    t = (gm_runs._read(gm_runs.DATA / (str(c.get("rid")) + ".json")) or {}).get("started") or c.get("since")
    m = by_machine(name, c.get("say"), t, c.get("why"))
    return m or cut(c.get("say")) or infra(c.get("say")), m


def again(name, it, step, text, setf, machine=False, **kv):
    """Puts the game back in the queue: step (0 Onboard, 1 Raw C, None for its bring back, whose kv clears bring_at) starts again on the
    next tick the server answers. machine: the machine caused it, so the game's tries are not used. False when the tries (or the machine
    cap) are used up: the caller stops it as before."""
    bad = not machine and infra(text)  # a stop outside its functions: its own count (INFRA_TRIES)
    n, k, f = int(it.get("tries") or 0) + (0 if machine or bad else 1), int(it.get("cuts") or 0) + 1, int(it.get("infra") or 0) + bad
    short = re.sub(r"\s+", " ", str(text or "")).strip()[:160]
    if n > TRIES or k > MACHINE_CAP or f > INFRA_TRIES:
        __import__("gm_qlog").note(it["gid"], "queue on %s: cut off %d times, %d with no sign of the machine, %d on a problem outside its "
                                   "functions; it stops here (last: %s)" % (name, k, n, f, short))
        return False
    say = ("the machine or the connection went away, so this does not use up its tries" if machine else
           "a problem outside its functions: try %d of %d" % (f + 1, INFRA_TRIES + 1) if bad else "try %d of %d" % (n + 1, TRIES + 1))
    setf(name, it["gid"], again=0 if step is None else step + 1, tries=n, cuts=k, infra=f, line="%s (%s), back in the queue (%s). It "
         "carries on from what is on the server." % ("Stopped" if bad else "Interrupted", short or "the server went away", say), **kv)
    return True


def fresh(name, g, coverage):
    """Before a fresh queue entry's Onboard: reconciles this laptop's record of an earlier round with the server's disk (one bounded disk
    check). Returns the note for the game's log, or ''. ValueError (a cut's words) when the server does not answer."""
    import gm_hosts
    import gm_onboard
    import gm_space
    if gm_onboard.state_from(gm_onboard.verdicts(g)) is None:
        return ""
    c = gm_space.check(name, results=False, seconds=90)
    if not c or c.get("error"):
        raise ValueError("%s gave no answer to the disk check (%s)" % (name, (c or {}).get("error") or "no listing"))
    if any(r["gid"] == g["id"] for r in c.get("games", [])):
        return "An earlier round's work is still on %s: it carries on from it." % name
    if coverage:
        return gm_space.requeue_aside(g, name, force=True) or ""
    if gm_hosts.onboarded_on(g)[0] == name:  # the full route: only the records that name the cleared folder there
        return gm_space.requeue_aside(g, name, force=True, parts=(".work/onboard",)) or ""
    return ""


def stage_why(g):
    """The first Onboard stage that did not end well, in its own words ('' when none says so): the real reason on a stopped row (before
    this, "Onboard did not finish (finished)" named no stage)."""
    import gm_onboard
    bad = next((x for x in gm_onboard.verdicts(g) if x["status"] in ("error", "partial")), None)
    return "%s: %s %s" % (bad["stage"], bad["status"], bad["message"][:240]) if bad else ""


def first_step(name, it, g):
    """The step an Onboard launch of the queue really starts: 1 when the game's Onboard is done (finished before a cut, or an earlier round
    the server still holds), else 0. A fresh entry (no t0) is reconciled first (fresh). ValueError when Onboard has nothing left to run on
    the server yet is not done: the launch never falls back to this laptop's --host route (2026-12-04: "--disc ... no such file")."""
    import gm_onboard
    import gm_srvjob
    if not it.get("t0"):
        note = fresh(name, g, it.get("coverage"))
        if note:
            __import__("gm_qlog").note(it["gid"], note)
    if gm_onboard.state_from(gm_onboard.verdicts(g)) == "done":
        return 1
    if not gm_srvjob.job(g, 0, name, it.get("disc")):
        raise ValueError("Onboard has nothing left to run on %s, yet its records here do not say it is done" % name)
    return 0


def _hhmm(t):
    return time.strftime("%H:%M", time.localtime(t))


def bring_failed(name, it, msg, setf):
    """A bring back that ended without its results here (not a cut). True when another try is set for BRING_GAP_S from now; False
    after BRING_TRIES, when the server's idle shutdown is held KEEP_ON_S (hold_idle) and the caller marks the game's results left."""
    n, now = int(it.get("bring_tries") or 1), time.time()
    if n < BRING_TRIES:
        setf(name, it["gid"], state="bring", bring_at=None, bring_wait=now + BRING_GAP_S - 60, bring_tries=n + 1,  # gm_srvqueue waits 60 s past bring_wait
             line="The bring back did not finish (%s). Trying again at %s (try %d of %d)." % (msg or "no reason given", _hhmm(now + BRING_GAP_S), n + 1, BRING_TRIES))
        return True
    import threading
    threading.Thread(target=hold_idle, args=(name, now + KEEP_ON_S, "results of %s not brought back" % it["name"]), daemon=True).start()
    return False


HOLD = r'''
import json, os
P = json.loads(PARAMS)
with open(os.path.join(P["games"], ".keep-on.json"), "w") as f:
    json.dump({"until": P["until"], "why": P["why"]}, f)
print("GM-REMOTE " + json.dumps({"ok": True}))
'''


def hold_idle(name, until, why):
    """One bounded ssh call: the server's idle shutdown (server_agent.py idle) counts it busy until `until` (it ends there by itself)."""
    import gm_cloud
    import gm_hosts
    import gm_remote
    m = gm_hosts.get(name) or {}
    if gm_cloud.dry() or not m.get("host"):
        return False
    d = gm_remote.ssh(m["host"], HOLD, {"games": gm_hosts.games_of(m) or "", "until": until, "why": why}, 60)
    return "_fail" not in d


def left_behind(name, q=None):
    """[(queue item, its newest bring back job)] of the games whose results were left on this machine and not brought back since."""
    import gm_space
    out = []
    for i in (q or __import__("gm_srvqueue").load(name))["items"]:
        if i.get("left"):
            j = gm_space.job(i["gid"], name)
            if not (j and j["ok"] and (j.get("ended") or 0) > i["left"]) and not __import__("gm_srvhome").safe(name, i):  # brought since,
                # or the latest results are here or in the bucket all the same (gm_srvhome.py): not left
                out.append((i, j))
    return out


def unbrought(name, it):
    """True for a queue item whose results were left on the machine (its bring back failed after its tries) and not brought back since,
    whether or not a copy is safe elsewhere (gm_srvhome.safe): the item stays on the queue and Start the queue brings them home."""
    import gm_space
    if not it.get("left"):
        return False
    j = gm_space.job(it["gid"], name)
    return not (j and j["ok"] and (j.get("ended") or 0) > it["left"])


def may_remove(name, it, active):
    """His Take off: refused for a game in progress, and while its results are still on the machine (they would drop out of sight)."""
    if active:
        raise ValueError("%s is in progress. Press Stop on its page first; then take it off." % it["name"])
    if unbrought(name, it):
        raise ValueError("%s's results are still on %s. Press Start the queue to bring them home first." % (it["name"], name))


def left_done(i):
    """gm_srvqueue.check: a game whose results were left on the server is failed, never done (done is his to take off). Repairs i."""
    if not (i.get("left") and i.get("state") == "done"):
        return []
    i["state"] = "failed"
    return ["%s is done with its results left on the server" % i.get("name")]


def left_line(name, it, msg):
    """The one line of a game whose results were left on the machine, with his one next action."""
    return ("Its results are still on %s: the bring back failed %d times (%s). Next: press Start the queue (it starts the server if it is "
            "off) to bring them home." % (name, BRING_TRIES, msg or "no reason given"))


def retry_left(name, q):
    """His Start the queue: each game whose results were left on the machine goes back to its bring back (a fresh round of tries)."""
    n = 0
    for i in q["items"]:
        if i["state"] in ("done", "failed") and unbrought(name, i):
            i.update(state="bring", bring_at=None, bring_wait=0, bring_tries=1, line="Waiting to bring its results home again.")
            n += 1
    return n


_HELD = {}  # machine -> when kept_on last held its idle shutdown
RENEW_S = 600


def kept_on(name, q=None, now=None):
    """(True, line) while results that are only on this machine (left_behind: no copy here or in the bucket) keep it on, with no time
    limit: stopping it would leave the only copy on a machine that is off (the user's rule, 2026-12-05). The server's own idle shutdown
    is held again every RENEW_S (hold_idle); his AWS budget guard is the cost limit. (False, '') when nothing is left."""
    left = left_behind(name, q)
    if not left:
        return False, ""
    names = ", ".join(i["name"] for i, _ in left)
    if any(j and j["running"] for _, j in left):
        return True, "The results of %s are being brought back now; %s stays on until that ends." % (names, name)
    now = time.time() if now is None else now
    if now - _HELD.get(name, 0) > RENEW_S:
        _HELD[name] = now
        import threading
        threading.Thread(target=hold_idle, args=(name, now + KEEP_ON_S, "results of %s not brought back" % names), daemon=True).start()
    return True, ("The results of %s are only on %s (the bring back failed %d times), so it stays on. Next: press Start the queue to "
                  "bring them home." % (names, name, BRING_TRIES))


def queue_empty(name, q, line):
    """The end of a queue run: (True, line) while kept_on holds the machine on; else (False, line), the server stopped first when it
    is marked "Shut this machine down when a run finishes" and has AWS details."""
    import gm_cloud
    import gm_hosts
    keep, why = kept_on(name, q)
    if keep:
        return True, line + " " + why
    line += " " + why if why else ""
    if gm_hosts.stops(name) and gm_cloud.server(name) and gm_cloud.is_on(name):
        __import__("gm_autostop").shut_bg(name, "", "its queue is empty")  # its own thread: this runs under gm_srvqueue.LOCK on the app's loop
        line += " The server is being stopped (if that fails the app tries again every few minutes, or stop it in the AWS console)."
    return False, line


def small_set(name, gid):
    """True when the queue brings this game back with only its results (a Translator coverage game): the page's Bring back does the
    same by default. 2026-12-05: the page fetched 8 GB where the queue's own bring back fetched 47 MB."""
    return any(i["gid"] == gid and i.get("coverage") for i in __import__("gm_srvqueue").load(name)["items"])


STARTED = time.time()  # this start of the app


def unread(r):
    """True for a remote run the server has not been read about since this start of the app (its last word may be from before a gap)."""
    return bool(r.get("remote") and r["remote"].get("state")) and (gm_runs._read(gm_runs.DATA / (r["id"] + ".state.json")) or {}).get("checked", 0) < STARTED


def taken(name):
    """True while AWS has this server taken back (gm_takeback.py); never in a dry run."""
    import gm_cloud
    return not gm_cloud.dry() and bool(__import__("gm_takeback").taken(name))


def press_cut(name, rec, s):
    """gm_chain: True when the Raw C press that just ended was cut by the machine (lost while it was away, a cut's words such as "could
    not start ... exit 255", or ended while AWS takes the server back), so it does not count as a pass that got no further."""
    r = dict(rec, **s)  # gm_runs.status: the record with its state, rc and end
    return (r.get("state") == "lost" and outage(name, rec.get("started"))) or run_cut(r) or taken(name) or         (r.get("rc") not in (0, None) and __import__("gm_takeback").window(name, r.get("ended") or time.time()))


def away_line(name, it, say):
    """The line of a game in flight while its server is away: AWS's take-back in its words, else the last time it answered."""
    import gm_reach
    if taken(name):
        return "%s waits for the server to come back (AWS took it back): it carries on from its saved progress, and is not marked failed." % say
    return ("%s was running there when it was last heard from at %s. It may still be running; the queue goes on when the server answers "
            "again." % (say, gm_reach.last_heard(name)))


def bring_refused(name, it, failed, why, c, setf):
    """gm_srvqueue._bring refused (ValueError why). The machine busy, or its disk unread (no answer, a take-back): the bring waits and is
    tried again. Only a disk that was read and has no folder of it is "nothing to bring back"."""
    import gm_reach
    pre = (it.get("why", "") + " ") if failed else ""
    away = not c or c.get("error") or taken(name) or gm_reach.get(name).get("fails")
    if "busy" in why or ("is not in the last disk check" in why and away):
        wait = why if "busy" in why else "waiting for the server to come back (%s)" % ((c or {}).get("error") or "AWS took it back")
        return setf(name, it["gid"], state="bring", bring_at=None, bring_wait=time.time(), failed=failed, why=it.get("why", ""),
                    line=pre + "Waiting to bring the results back: %s" % wait)
    if "is not in the last disk check" in why:  # the disk was read just above: its folder is not there, so there is nothing to press
        why = "nothing of %s is on %s (its disk was read just now)." % (it["name"], name)
    setf(name, it["gid"], state="failed" if failed else "done", t1=time.time(), line=pre + "Nothing to bring back: %s" % why)


TB_WORDS = re.compile(r"\(its disk was read just now\)|Raw C stopped: It stopped because \d+ (?:passes|presses) in a row|" + MACHINE.pattern, re.I)


def takeback_repair(name, i, now=None):
    """gm_srvqueue.check: a game is never failed or done for a take-back. One that ended in a take-back's window (gm_takeback.window) with
    a take-back's words (a Raw C chain ended by presses that could not reach it, a disk that did not answer read as empty, a cut), or with
    a file here held open, goes back in the queue: Raw C again from its saved progress, else its bring back. Once per item (tb_fixed)."""
    now = time.time() if now is None else now
    line, t1 = str(i.get("line") or ""), i.get("t1")
    if i.get("state") not in ("done", "failed") or not t1 or i.get("left") or i.get("stopped") or now - (i.get("tb_fixed") or 0) < 3600 or not TB_WORDS.search(line):
        return []
    held = re.search(r"access is denied: '[^']*\.tmp'", line, re.I)
    if not held and not __import__("gm_takeback").window(name, t1):
        return []
    rawc, was = "Raw C stopped:" in line, i["state"]
    onb = bool(held) and line.startswith("Onboard did not finish")
    i.update(tb_fixed=now, t1=None, again=2 if rawc else 1 if onb else 0, failed=False if rawc or onb else bool(i.get("failed") or i["state"] == "failed"),
             state="rawc" if rawc else "onboard" if onb else "bring", bring_at=None, bring_wait=0, why="" if rawc or onb else i.get("why", ""),
             line="Back in the queue: it was cut off by %s, not by a problem of its own. It carries on from what is on the server." %
             ("a file here held open" if held else "AWS taking the server back"))
    return ["%s was %s by a take-back" % (i.get("name"), was)]
