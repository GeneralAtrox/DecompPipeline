"""Game Monitor: "Batch results" for a server's finished queue: one table of how each game went and what stopped its functions, across games.
The numbers come from tools/batch_summary.py (the kit's, read-only on each game's folder: the results Bring back copied here); this file only
lists which games the queue finished, with the time and server cost it recorded, and serves the summary as data and as a page.

Nearest existing: gm_srvqueue.view (one line per game: its state and cost); nothing here compares games. Read at most every 20 seconds per machine.
"""
import sys
import time

import gm_cloudcost
import gm_hosts
import gm_onboard

CACHE = {}


def _summary(name):
    sys.path[:0] = [str(gm_onboard.KIT / "tools")]
    import batch_summary
    import gm_routes
    import gm_srvqueue
    items = []
    for i in gm_srvqueue.load(name)["items"]:
        if i["state"] not in ("done", "failed"):
            continue
        try:
            g = gm_routes.GAME(i["gid"])
        except ValueError:
            continue
        secs = (i["t1"] - i["t0"]) if i.get("t0") and i.get("t1") else None
        items.append({"path": g["dir"], "name": i["name"], "seconds": round(secs) if secs else None, "cost": gm_cloudcost.game_cost(name, i.get("t0"), i.get("t1")),
                      "coverage": bool(i.get("coverage"))})  # as he added it: a game that never started has no verdict to say so
    return batch_summary, (batch_summary.summarize(items) if items else None)


def get(name, fresh=False):
    if not gm_hosts.is_added(name):
        raise ValueError("Only a machine you added has a queue.")
    c = CACHE.get(name)
    if c and not fresh and time.time() - c[0] < 20:
        return c[1], c[2]
    bs, r = _summary(name)
    CACHE[name] = (time.time(), bs, r)
    return bs, r


def register(gm_routes):
    def data(q):
        r = get((q.get("name") or [""])[0])[1]
        return r and dict(r, causes=r["causes"][:10]) or {"games": [], "causes": [], "onboarding": [], "totals": {}}

    def page(q):
        bs, r = get((q.get("name") or [""])[0], True)
        return (bs.page(r) if r else "<!doctype html><meta charset=utf-8><title>Batch results</title><p>No game in this queue has finished yet.").encode("utf-8"), "text/html"
    gm_routes.GET["/api/batch"] = data
    gm_routes.GET["/api/batch/page"] = page
