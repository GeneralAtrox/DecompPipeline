"""Game Monitor: what the page shows of automatic mode and its buttons - each game's run (where it is, what it waits for), the morning
summary (what passed, what was fixed, what was parked, what waits for him), and his settings (machines, stop after every step, agents, night limits).

Nearest existing: gm_routes.py (the route table) and gm_agents.info (the agent parts of the Fix queue page) - same shape; this reads
gm_auto.py's state files and gm_autoset.py's settings and adds nothing of its own to disk.
"""
import time

import gm_auto
import gm_autoagent
import gm_autoset
import gm_queue
import gm_routes

PHASE = {"agent": "waits for an agent", "agent_run": "an agent is working on it", "manual": "waits for you to send it to an agent",
         "check": "its check runs next", "check_run": "its check is running", "fixed": "fixed: the check passes", "parked": "parked for you"}


def _when(t):
    return time.strftime("%d %b %H:%M", time.localtime(t)) if t else ""


def summary(st):
    """The morning summary of this night's run: passed, fixed, parked, waits for you; each a list of plain lines."""
    ev = st.get("events") or []
    pick = lambda *k: ["%s  %s" % (_when(e["t"]), e["text"]) for e in ev if e["kind"] in k]
    waits = []
    if not st.get("on") and st.get("why") == "user":
        waits.append(gm_auto.ROUTE[st["i"]]["ask"])
    for it in (st.get("fix") or {}).get("items", []):
        if it["phase"] == "manual":
            waits.append("%s waits for you to send it to an agent (Fix queue page)." % it["q"])
    for q in gm_queue.ITEMS.values():
        if q.get("gid") == st["gid"] and q["s"] == "ready" and q.get("pb"):
            waits.append("%s: an agent says it is fixed. Say Fixed or Not fixed on the Fix queue page." % q["id"])
    return {"passed": pick("pass"), "skipped": pick("skip"), "fixed": pick("fixed"), "parked": pick("parked"), "waits": waits,
            "stopped": pick("stop")[-1:], "since": _when(st.get("started"))}


def view(gid):
    """The game's automatic-run view plus "running": the run going now (his own press or the runner's: own says which), or None."""
    d, r = _view(gid), gm_autoset.running_games().get(gid)
    st = gm_auto.load(gid)
    d["running"] = dict(r, own=bool(st and st.get("rid") == r["id"])) if r else None
    return d


def _view(gid):
    st = gm_auto.load(gid)
    if not st:
        return {"gid": gid, "on": False, "fresh": True, "route": [r["say"] for r in gm_auto.ROUTE], "i": 0}
    i = min(st["i"], len(gm_auto.ROUTE) - 1)
    items = [{"q": it["q"], "pb": it["pb"], "phase": PHASE.get(it["phase"], it["phase"]), "tried": it["tried"], "model": it.get("model") or "",
              "why": it.get("why", "")} for it in (st.get("fix") or {}).get("items", [])]
    at_user = not st["on"] and st.get("why") == "user"
    return {"gid": gid, "on": st["on"], "pause": st.get("pause", False), "why": st.get("why", ""), "i": st["i"], "route": [r["say"] for r in gm_auto.ROUTE],
            "now": gm_auto.ROUTE[i]["say"] if st["i"] < len(gm_auto.ROUTE) else "", "phase": st.get("phase", ""), "machine": st.get("machine", ""),
            "ask": gm_auto.ROUTE[i].get("ask", "") if at_user else "", "done": st["i"] >= len(gm_auto.ROUTE),
            "button": "Carry on" if at_user else "Run" if st["i"] == 0 and not st["events"] else "Run the next step" if st.get("why") == "step" else "Run",
            "items": items, "summary": summary(st), "events": [dict(e, when=_when(e["t"])) for e in (st.get("events") or [])[-40:]]}


@gm_routes.route("/api/auto/run")
def run_route(d):
    gm_auto.run(str(d.get("gid", "")))
    return view(str(d["gid"]))


@gm_routes.route("/api/auto/pause")
def pause_route(d):
    gm_auto.pause(str(d.get("gid", "")))
    return view(str(d["gid"]))


@gm_routes.route("/api/auto/settings")
def settings_route(d):
    gm_autoset.put(d)
    return info()


def info():
    why = gm_autoagent.can_start()
    return dict(gm_autoset.info(), agents_now="" if why in ("", "busy") else why)


gm_routes.GET["/api/auto"] = lambda q: view((q.get("gid") or [""])[0]) if q.get("gid") else {
    "settings": info(), "games": {g: view(g) for g in gm_auto.games()}, "busy": gm_autoset.busy_list()}
