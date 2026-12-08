"""Game Monitor: AWS taking a rented Spot server back is an interruption, never a failure. A take-back is seen three ways, whichever comes
first: describe-instances says the Spot server is stopping or stopped by AWS ("Service initiated", Server.SpotInstanceShutdown), its Spot
request says AWS stopped it or has no room (marked-for-stop, capacity-not-available, ...), or the server's own watcher wrote its take-back
note (gm_spot.py) and nothing has answered since. While it lasts the queue starts nothing, brings nothing back and marks nothing failed: each
game in flight waits for the server to come back (a persistent Spot request starts it again by itself), then carries on from the progress
saved on the server's disk. Each take-back and each return is logged once in plain words; TOO_MANY in an hour turn the queue's line into
his one next action instead of a silent loop.

Linux64, 2026-12-07: AWS took the 64-core server back at 22:36 and 23:01. Two Raw C presses in a row that "could not start" (ssh exit 255)
ended the chain as "no progress" before three ssh misses made the machine "not answering"; the bring back then read a disk that did not
answer as "nothing of it is on Linux64" and marked Crazy Taxi, Dynamite Cop, ESPN and GigaWing failed, ATV3Lawless and FIFA done with their
folders still on the server. History: GM_DATA/machines/<name>.takeback.json.

Nearest existing: gm_spot.py (the server-side watcher's note: one run's page and Continue) and gm_reach.py (ssh misses) - neither asks AWS,
so a take-back after the note, or before three misses, looked like a game's own failure; this joins them with AWS's own word for the queue.
"""
import json
import time

import gm_hosts

TOO_MANY, HOUR = 3, 3600
NOTE_S = 6 * HOUR  # a watcher's note older than this is not tonight's
EDGE_S = 300  # around a take-back: what ended this close to it was cut by it
AWS_OFF = ("stopping", "stopped", "shutting-down")
SPOT_TAKEN = ("marked-for-stop", "marked-for-termination", "instance-stopped-by-price", "instance-stopped-no-capacity",
              "instance-stopped-capacity-oversubscribed", "instance-terminated-by-price", "instance-terminated-no-capacity",
              "instance-terminated-capacity-oversubscribed", "capacity-not-available", "capacity-oversubscribed", "price-too-low")


def _file(name):
    return gm_hosts.CACHE / (gm_hosts.safe(name) + ".takeback.json")


def history(name):
    try:
        return json.loads(_file(name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"events": []}


def _save(name, d):
    import os
    if not os.environ.get("GM_READONLY"):
        gm_hosts.CACHE.mkdir(parents=True, exist_ok=True)
        __import__("gm_runguard").write_json(str(_file(name)), d)


def look_kv(name, aws_state, extra):
    """gm_cloud.look's extra fields (StateTransitionReason, StateReason.Code, SpotInstanceRequestId) kept with the state; a Spot server AWS
    has off also gets its request's status read (describe-spot-instance-requests: read only, free)."""
    reason, code, req = (list(extra or []) + [None, None, None])[:3]
    kv = {"reason": reason or "", "reason_code": code or "", "spot_req": req or "", "spot_status": ""}  # on again: no stale status
    import gm_cloud
    if req and (aws_state in AWS_OFF + ("pending",) or "Service initiated" in str(reason)) and not gm_cloud.dry():
        r = gm_cloud.aws(gm_cloud.aws_argv(name, "spotreq") + ["--spot-instance-request-ids", req])
        try:
            kv["spot_status"] = ((json.loads(r["out"]) or [None])[0] or "") if r["ok"] else ""
        except (ValueError, TypeError, IndexError):
            pass
    return kv


def _aws_took(st):
    """AWS's own word that it took this Spot server back (a stop of his, User initiated, is not)."""
    if not st.get("spot") or "User initiated" in str(st.get("reason")):
        return False
    took = "Service initiated" in str(st.get("reason")) or str(st.get("reason_code")).startswith("Server.Spot") or st.get("spot_status") in SPOT_TAKEN
    return took and st.get("aws_state") in AWS_OFF + ("pending",)


def _note_at(name):
    """When the server's watcher says AWS takes it (its note: AWS's time, else when it noticed), or None."""
    n = (__import__("gm_spot").cached(name) or {}).get("note") or {}
    if n.get("state") != "taken":
        return None
    t = n.get("noticed_epoch") or 0
    try:
        import calendar
        t = calendar.timegm(time.strptime(str(n.get("aws_time"))[:19], "%Y-%m-%dT%H:%M:%S"))
    except (ValueError, TypeError):
        pass
    return t or None


def taken(name, now=None):
    """{at, how, room} while AWS has this server taken back and it has not answered since, else None."""
    import gm_cloud
    import gm_reach
    if not gm_cloud.server(name):
        return None
    now = time.time() if now is None else now
    st, rc = gm_cloud.state(name), gm_reach.get(name)
    ok = rc.get("last_ok") or 0
    at = _note_at(name) or min(x for x in (rc.get("first_fail"), st.get("looked"), now) if x)
    if _aws_took(st) and ok < at:
        return {"at": at, "how": "aws", "room": st.get("spot_status") not in ("capacity-not-available", "capacity-oversubscribed")}
    t = _note_at(name)
    if t and now - t < NOTE_S and ok < t and (rc.get("fails") or st.get("aws_state") in AWS_OFF):
        return {"at": t, "how": "watcher", "room": True}  # the watcher said so and nothing has answered since
    if st.get("spot") and rc.get("fails") and st.get("aws_state") == "stopping" and not st.get("stopped_why"):
        return {"at": rc.get("first_fail") or now, "how": "stopping", "room": True}
    return None


def note(name, now=None):
    """Called on every queue tick: a new take-back and a return are each logged once (the game logs of what is in flight) and kept."""
    now = time.time() if now is None else now
    t, d = taken(name, now), history(name)
    ev = d["events"][-1] if d["events"] else None
    if t and not (ev and (not ev.get("back") or t["at"] <= ev["at"])):
        d["events"] = (d["events"] + [{"at": t["at"], "how": t["how"], "seen": now, "back": None}])[-50:]
        _save(name, d)
        n = recent(name, now)
        __import__("gm_qlog").machine(name, "AWS took the server back at %s (take-back %d in the last hour). The games wait for it to come back "
                                      "and carry on from their saved progress; none is marked failed for it." % (_hm(t["at"]), n))
    elif not t and ev and not ev.get("back") and __import__("gm_reach").get(name).get("last_ok", 0) > ev["at"]:
        ev["back"] = now
        _save(name, d)
        __import__("gm_qlog").machine(name, "AWS started the server again (it was taken back at %s, %d min away). The queue carries on "
                                      "from the saved progress." % (_hm(ev["at"]), round((now - ev["at"]) / 60)))
    return t


def recent(name, now=None):
    now = time.time() if now is None else now
    return sum(1 for e in history(name)["events"] if now - e["at"] < HOUR)


def line(name, now=None):
    """The queue's one line while the server is taken back: what happened, that nothing is to be pressed, or his one next action."""
    t = taken(name, now) or {"at": now or time.time(), "room": True}
    n = recent(name, now)
    if n >= TOO_MANY:
        other = [m["name"] for m in gm_hosts.added() if m["name"] != name and m.get("aws_instance")]
        return ("AWS keeps taking %s back (%d times in the last hour, last at %s). Next: press Pause the queue and try again later%s. Nothing "
                "is lost: each game carries on from its saved progress." % (name, n, _hm(t["at"]), ", or add the games to %s" % other[0] if other else ""))
    return ("AWS took the server back at %s. Waiting for the server to come back: AWS starts it again by itself%s, and each game carries on "
            "from its saved progress. Nothing to press." % (_hm(t["at"]), "" if t.get("room") else " when it has room again (it has none now)"))


def since(name, t):
    """True when AWS took the server back after time t (a recorded take-back from just before t on, or one going on now): what ended
    since then was cut by it (gm_srvretry.outage)."""
    import gm_cloud
    if gm_cloud.dry() or not gm_cloud.server(name):
        return False
    return any(e["at"] >= (t or 0) - EDGE_S for e in history(name)["events"]) or bool(taken(name))


def window(name, t):
    """True when time t falls in a take-back: a recorded event (from just before it to its return), a stop of the Spot server by AWS
    between two of its sessions, or a take-back going on now."""
    if not t:
        return False
    for e in history(name)["events"]:
        if e["at"] - EDGE_S <= t <= (e.get("back") or time.time()) + EDGE_S:
            return True
    import gm_cloud
    st = gm_cloud.state(name)
    s = st.get("sessions") or []
    if st.get("spot") and any((a.get("stop") or 0) - EDGE_S <= t <= (b.get("start") or 0) + EDGE_S for a, b in zip(s, s[1:])
           if b.get("by") == "outside" and 0 <= (b.get("start") or 0) - (a.get("stop") or 0) < NOTE_S):
        return True
    cur = taken(name)
    return bool(cur and t >= cur["at"] - EDGE_S)


def _hm(t):
    return time.strftime("%H:%M", time.localtime(t))
