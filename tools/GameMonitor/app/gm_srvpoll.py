"""Game Monitor: the status reads of a server queue's games in flight, off the app's loop thread. Before this gm_srvqueue.tick read
each game in turn in gm_auto.loop's own thread (one ssh STATUS call each, admit.report's 0.5 s CPU read in every one): 16-27 games
held the loop 30-55 s a sweep, and a server that stopped answering held it 90 s a game (about 40 minutes for 27), so the chains, the
queue and the copies home all stood still.

Now: one sweep a machine at a time, in its own thread (a sweep still going is not started again); a machine the app's calls already
fail on (gm_reach.down) is not read at all until it answers again (gm_reach.recover asks once a tick). The sweep's due reads go as ONE
ssh call and ONE Python there (MANY: each game's STATUS runs as before, with its own params, its answer kept in order); before, 27
games were 27 ssh calls and 27 Pythons on the server every 30 s (external review round 2, A8). The sizing rides on one read a machine
every gm_scale.ASK_S (gm_remote.params asks gm_scale.want), not on every game's.

Nearest existing: gm_remote.refresh (one game's read, at most every 30 s, when the page asks) - its due rule and its read are reused
(refresh(defer=True), read(got=...)); gm_srvhome's own per-game threads.
"""
import json
import threading
import time

SWEEPS = {}  # machine -> when its sweep started (this process)
LOCK, AFTER = threading.Lock(), threading.Lock()
PRINT = 'print("GM-REMOTE " + json.dumps(d))'
MANY = r'''
import json
OUTS = []
CODE = compile(ONE, "status", "exec")
for _p in json.loads(PARAMS)["each"]:
    n = len(OUTS)
    try:
        exec(CODE, {"PARAMS": json.dumps(_p), "OUTS": OUTS, "__name__": "__main__"})
    except Exception as e:  # noqa: BLE001 - this game's answer says so; the others are still read
        del OUTS[n:]
        OUTS.append({"_fail": "the read failed there: %r" % (e,)})
print("GM-REMOTE " + json.dumps({"each": OUTS}))
'''


def sweep(name, items, working):
    """Starts the read of every game in flight on this machine in the background; returns at once. items: the queue's items,
    working: gm_srvqueue.WORKING (a game whose start or bring is going is read by that thread instead)."""
    import gm_cloud
    import gm_reach
    if gm_cloud.dry() or gm_reach.down(name):
        return False
    gids = [i["gid"] for i in items if i["state"] in ("onboard", "rawc", "bring") and i.get("rid") and (name, i["gid"]) not in working]
    if not gids:
        return False
    with LOCK:
        if name in SWEEPS:
            return False
        SWEEPS[name] = time.time()
    threading.Thread(target=_run, args=(name, gids), daemon=True).start()
    return True


def many():
    """The remote script of read_many: gm_remote.STATUS run once per game in one Python, each answer appended in order."""
    import gm_remote
    assert gm_remote.STATUS.count(PRINT) == 1, "gm_remote.STATUS prints its answer once, at its end"
    return "ONE = %r\n" % gm_remote.STATUS.replace(PRINT, "OUTS.append(d)") + MANY


def read_many(recs):
    """The due STATUS reads of runs as one ssh call and one Python there for each host. A game's own failure there is its answer alone;
    a failed call is every game's (each kept as a failed read, as its own call's would be). Returns the calls made."""
    import gm_remote
    by = {}
    for r in recs:
        by.setdefault(r["remote"]["host"], []).append(r)
    for host, rs in by.items():
        ps = [gm_remote.params(r) for r in rs]
        d = gm_remote.ssh(host, many(), {"each": [p[0] for p in ps]}, min(600, max(p[2] for p in ps) + 5 * len(rs)))
        each = d.get("each") if isinstance(d.get("each"), list) and len(d["each"]) == len(rs) else None
        for i, r in enumerate(rs):
            try:
                gm_remote.read(r, (each[i] if each else {"_fail": d.get("_fail") or "no answer for this game"}, ps[i][1]))
            except (OSError, ValueError) as e:
                print("Server queue: reading %s: %s" % (r["gid"], e), flush=True)
    return len(by)


def _due(gid):
    import gm_remote
    try:
        return gm_remote.refresh(gid, defer=True)
    except (OSError, ValueError) as e:
        print("Server queue: reading %s: %s" % (gid, e), flush=True)
        return None


def _run(name, gids):
    try:
        recs = [r for r in (_due(g) for g in gids) if r]
        if recs:
            read_many(recs)
    finally:
        with LOCK:
            SWEEPS.pop(name, None)


def fetch_end(rec, cache, old, st):
    """A remote run's results at its end, once (cache updated in place; gm_remote.read). Reads of several runs end here one after
    another, so the ends' bookkeeping (verdicts, the estimate's rates) goes one at a time under AFTER."""
    with AFTER:
        _fetch_end(rec, cache, old, st)


def _fetch_end(rec, cache, old, st):
    if old.get("fetched"):
        cache.update(fetched=old["fetched"], fetch_note=old.get("fetch_note", ""))
    elif rec["fetch"].get("kind") == "server":  # Onboard or Raw C on a machine he added: its verdicts come back (gm_srvjob.py)
        import gm_srvjob
        try:
            cache.update(fetch_note=gm_srvjob.after_run(rec), fetched=time.time())
        except (ValueError, OSError) as e:  # not ended here until they are back: the next read tries again
            cache.update(ended=None, beat=time.time(), tail=cache["tail"] + ["It ended there; its results are not back yet (%s). Trying again." % str(e)[:200]])
    else:
        import gm_trrun
        cache.update(fetch_note=gm_trrun.after_run(rec, st.get("rc") == 0 and not st.get("timeout")), fetched=time.time())
