"""Game Monitor: a server's queue as the Machines page shows it (view), its buttons' routes, and its command line. The queue itself (what
runs, in what order, several at once) is gm_srvqueue.py; this file was split out of it at its 400-line limit.

Nearest existing: gm_srvqueue.py (was one file with this); gm_batchview.py serves the queue's finished results the same way.
Usage: py -3.12 gm_srvqview.py list NAME | add NAME GAME [--coverage] | remove NAME GAME | start NAME --user-pressed | pause NAME
       | settings NAME [--at-once N]
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gm_cloud  # noqa: E402
import gm_hosts  # noqa: E402
import gm_srvqueue as Q  # noqa: E402


def choices():
    """The games that can go on a queue: those with a folder here and a console the onboarding tool knows."""
    import gm_onboard
    import gm_routes
    try:
        gs = gm_routes.GAMES()
    except (AttributeError, TypeError):
        return []
    return sorted(({"gid": g["id"], "name": g["name"], "console": g["console"]} for g in gs if g.get("dir") and g.get("console") in gm_onboard.CONS),
                  key=lambda x: (x["console"] != "Dreamcast", x["console"], x["name"].lower()))


def _disc(i):
    """How this game's disc reached the server (gm_bucket.sentence), from its Onboard run's record."""
    import gm_bucket
    import gm_runs
    r = next((x for x in gm_runs.runs_for(i["gid"]) if x["id"] == i.get("rid")), None) if i.get("rid") not in (None, "", "dry") else None
    return gm_bucket.sentence((r or {}).get("disc_way"))


def paused(name, gid):
    """'' or the one line a Raw C chain shows while this game is in flight on this machine's queue and he paused it: Pause means no new
    press starts for any game (gm_chain.py asks before each press; the queue's own tick starts nothing while it is off)."""
    q = Q.load(name)
    if q.get("on") or not any(i["gid"] == gid and i["state"] in Q.ACTIVE for i in q["items"]):
        return ""
    return "The queue on %s is paused: no new pass starts. Press Start the queue to carry on from here." % name


def view(name):
    import gm_cloudcost
    q = Q.load(name)
    m = gm_hosts.get(name) or {}
    items = [dict(i, say="Results still on the server" if i.get("left") and i["state"] == "failed" else "Stopped early, results home" if i.get("stopped") and i["state"] == "failed" else Q.SAY.get(i["state"], i["state"]),
                  cost=gm_cloudcost.game_cost(name, i.get("t0"), i.get("t1")), disc=_disc(i), keep=Q.R.unbrought(name, i)) for i in q["items"]]
    return {"on": bool(q.get("on")), "line": q.get("line", ""), "items": items, "working": ", ".join(sorted({w for (n, _), w in Q.WORKING.items() if n == name})),
            "left": sum(1 for i in items if i["state"] in ("waiting",) + Q.ACTIVE or i["keep"]), "at_once": gm_hosts.at_once(name), "at_once_max": gm_hosts.AT_ONCE_MAX, "typed": gm_hosts.typed_at_once(name), "scale": __import__("gm_scale").line(name), "estimate": __import__("gm_estimate").line(name, q),
            "in_flight": sum(1 for i in items if i["state"] in Q.ACTIVE), "results": bool(m.get("results_to_bucket")), "tests": bool(m.get("results_tests")),
            "bucket": m.get("disc_bucket") or "", "safety": __import__("gm_srvhome").safety_line(name)}


def register(gm_routes, all_):
    import gm_srvresults

    def start_route(d):  # Start the queue: his press. A server with AWS details that is off is started by this same press.
        if d.get("pressed") != 1:
            raise ValueError("Start the queue comes only from its button.")
        name = str(d.get("name", ""))
        said = Q.start(name, True)
        if gm_cloud.server(name) and not gm_cloud.is_on(name) and not gm_cloud.BUSY.get(name):
            gm_cloud.start(name, gm_cloud.Press("page-button", name))
            said += " Starting the server first; the first game begins once it answers."
        return dict(all_(), said=said)
    gm_routes.POST["/api/srvq/add"] = lambda d: dict(all_(), said=Q.add(str(d.get("name", "")), str(d.get("gid", "")), coverage=bool(d.get("coverage"))))
    gm_routes.POST["/api/srvq/remove"] = lambda d: dict(all_(), said=Q.remove(str(d.get("name", "")), str(d.get("gid", ""))))
    gm_routes.POST["/api/srvq/start"] = start_route
    gm_routes.POST["/api/srvq/pause"] = lambda d: dict(all_(), said=Q.pause(str(d.get("name", ""))))
    gm_routes.POST["/api/srvq/coverage"] = lambda d: dict(all_(), said=Q.set_coverage(str(d.get("name", "")), str(d.get("gid", "")), bool(d.get("on"))))
    gm_routes.POST["/api/srvq/settings"] = lambda d: dict(all_(), said=gm_srvresults.settings(
        str(d.get("name", "")), d.get("at_once"), None if d.get("results") is None else bool(d.get("results")), None if d.get("tests") is None else bool(d.get("tests"))))
    __import__("gm_srvbatch").register(gm_routes, all_)  # Add several games
    __import__("gm_batchview").register(gm_routes)  # Batch results
    __import__("gm_srvbatchrun").register(gm_routes, all_)  # Server batch: the whole batch as his steps


def main():
    ap = argparse.ArgumentParser(description="A machine's queue of games, by the same functions as the Machines page.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for c in ("list", "pause"):
        sub.add_parser(c).add_argument("name")
    for c in ("add", "remove"):
        a = sub.add_parser(c)
        a.add_argument("name")
        a.add_argument("game")
        if c == "add":
            a.add_argument("--coverage", action="store_true", help="translator coverage only: no game window, boot test or launcher entry")
    a = sub.add_parser("start")
    a.add_argument("name")
    a.add_argument("--user-pressed", action="store_true", help="only when the user himself asked for the queue (and its server) to start now")
    a = sub.add_parser("settings")
    a.add_argument("name")
    a.add_argument("--at-once", type=int)
    a = ap.parse_args()
    import gm_data
    import gm_routes
    games = gm_data.load()["games"]
    gm_routes.GAMES = lambda: games
    gm_routes.GAME = lambda ref: next((g for g in games if ref in (g["id"], g["name"])), None) or (_ for _ in ()).throw(ValueError("no such game: %s" % ref))
    try:
        if a.cmd == "list":
            v = view(a.name)
            print("%s: %s, %d at once. %s" % (a.name, "on" if v["on"] else "off", v["at_once"], v["line"]))
            print("\n".join(x for x in (v["scale"], v["estimate"]) if x))
            for i in v["items"]:
                print("  %-28s %-9s %s%s%s" % (i["name"], i["state"], "[coverage] " if i.get("coverage") else "", i["line"], "  ($%.2f)" % i["cost"] if i["cost"] is not None else ""))
        elif a.cmd == "add":
            print(Q.add(a.name, gm_routes.GAME(a.game)["id"], coverage=a.coverage))
        elif a.cmd == "remove":
            print(Q.remove(a.name, gm_routes.GAME(a.game)["id"]))
        elif a.cmd == "pause":
            print(Q.pause(a.name))
        elif a.cmd == "settings":
            print(__import__("gm_srvresults").settings(a.name, a.at_once))
        else:
            if not a.user_pressed:
                sys.exit("Refused: a queue (and its server) starts only when the user asks (pass --user-pressed only then).")
            print(Q.start(a.name, True))
            if gm_cloud.server(a.name) and not gm_cloud.is_on(a.name):
                gm_cloud.start(a.name, gm_cloud.Press("cli-user-pressed", a.name))
                print("Starting the server. The running Game Monitor carries the queue on.")
    except ValueError as e:
        sys.exit(str(e))


if __name__ == "__main__":
    main()
