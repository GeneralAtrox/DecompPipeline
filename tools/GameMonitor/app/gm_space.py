"""Game Monitor: disk space on the machines he uses, and "Bring back and clear". One bounded ssh call per machine lists the free space on its
games drive and the size of every game folder there (cached in GM_DATA/machines/<name>.space.json, refreshed by Check this machine and
before a step starts there); a step that would not fit does not start and says one plain sentence with the one action; the Machines page
lists the games on each machine with their results' whereabouts and the button; the button starts tools/AutoOnboard/onboard_bring.py as
an ordinary run (detached, time limit, log) that carries the results back and, only on his press, deletes the machine's game folder.

Nearest existing: gm_move.py - the same shape (a size measured on a machine in the background and cached, then one tool started as a run
that holds the machine under the one-game-per-machine lock and writes a journal in the game's .work/moves); that one moves the workspace
to a machine so a step can run, this one empties a machine. Its run record carries move {bring: true}, so the step cards leave it alone.
"""
import json
import os
import sys
import threading
import time
from pathlib import Path

import gm_hosts
import gm_onboard
import gm_runs
import gm_settings

TOOLS = gm_onboard.KIT / "tools" / "AutoOnboard"
TOOL = TOOLS / "onboard_bring.py"
GB = 2**30
PER_1000, DEFAULT_FUNCS, FALLBACK_FUNCS = 2.2, {"Dreamcast": 6000, "Saturn": 5000, "GameCube": 8000, "Xbox 360": 10000}, 6000  # GB a 1,000 functions; the console's usual size
FRESH = 600  # a listing older than this is read again before a step starts there
CHECKING = {}
LABEL = "Bring back and clear"


def _tool():
    if str(TOOLS) not in sys.path:
        sys.path.insert(0, str(TOOLS))
    import onboard_bring
    return onboard_bring


def roots(name):
    """The games folders of a machine: an added one its games folder; a built-in one this laptop's Integrations folder placed under its projects
    root, and its dpx root (where builds run). Empty when none is recorded."""
    m = gm_hosts.get(name)
    if not m or m["host"] == "local":
        return []
    if not m["builtin"]:
        return [gm_hosts.games_of(m) or m["games"]]  # the folder its last check named (game_dir_on uses the same), not only what was typed
    out, there, here = [], gm_settings.root(name, "projects"), gm_settings.root("Main laptop", "projects")
    if there and here:
        try:
            out.append(str(Path(there) / Path(str(gm_settings.path("integrations"))).relative_to(here)).replace("/", "\\"))
        except ValueError:
            out.append(there)
    if gm_settings.root(name, "dpx"):
        out.append(gm_settings.root(name, "dpx"))
    return out


def _file(name):
    return gm_hosts.CACHE / (gm_hosts.safe(name) + ".space.json")


def get(name):
    try:
        return json.loads(_file(name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _put(name, d):
    gm_hosts.CACHE.mkdir(parents=True, exist_ok=True)
    tmp = Path(str(_file(name)) + ".tmp")
    tmp.write_text(json.dumps(d), encoding="utf-8")
    os.replace(tmp, _file(name))


def local_game(path, games):
    """The game this laptop lists for a folder on a machine: the same game folder name under the same console folder."""
    p = Path(str(path).replace("\\", "/"))
    for g in games:
        if g.get("dir") and Path(g["dir"]).name.lower() == p.name.lower() and (Path(g["dir"]).parent.name.lower() == p.parent.name.lower() or p.parent.name.lower() in
                                                                              ("dpx", "games", "integrations", "projects")):
            return g
    return next((g for g in games if g.get("dir") and Path(g["dir"]).name.lower() == p.name.lower()), None)


def check(name, games=None, results=True, seconds=600):
    """One ssh call: free space and every game folder's size on that machine; then, per game this laptop lists, whether its results are
    also here (the plan of a bring back: nothing to carry and nothing in conflict). Cached. Returns the cache; ValueError when not asked."""
    gm_hosts._ro()
    host, rs = gm_hosts.host_of(name), roots(name)
    if not host or not rs:
        raise ValueError("%s's games folder is not recorded, so its disk cannot be read." % name)
    ob = _tool()
    s = ob.op({"host": host}, {"op": "space", "roots": rs, "seconds": seconds}, seconds + 120)
    if not s.get("ok"):
        d = {"at": time.time(), "error": "%s could not be read: %s" % (name, str(s.get("why", ""))[:200]), "games": []}
        _put(name, d)
        return d
    if games is None:
        import gm_data
        games = gm_data.load()["games"]
    rows = []
    for g in s["games"]:
        lg = local_game(g["path"], games)
        rows.append({"path": g["path"], "name": lg["name"] if lg else Path(g["path"]).name, "gid": lg["id"] if lg else "", "gb": round(g["bytes"] / GB, 2), "bytes": g["bytes"],
                     "files": g["files"], "where": "", "plan": None})
    d = {"at": time.time(), "name": name, "free_gb": round(s["free"] / GB, 1), "total_gb": round(s["total"] / GB, 1), "roots": rs, "partial": s["partial"], "games": rows}
    _put(name, d)
    for row in rows if results else ():  # whether this laptop already holds the results: the same plan the tool makes before it clears
        lg = next((g for g in games if g["id"] == row["gid"]), None)
        if lg and lg.get("dir") and Path(lg["dir"]).is_dir():
            try:
                j = {"from": {"machine": name, "host": host, "dir": row["path"]}, "to": {"machine": "Main laptop", "host": "local", "dir": lg["dir"]}}
                p = ob.plan(j, rs)
                row["plan"] = {k: p[k] for k in ("bring", "clash", "bytes")}
            except Exception as e:  # noqa: BLE001 - one game's compare never loses the list
                row["plan"] = {"error": str(e)[:200]}
    _put(name, d)
    return d


def check_start(name):
    """The page's refresh: in the background (the page asks again until it ends)."""
    gm_hosts._ro()
    if name not in CHECKING:
        CHECKING[name] = time.time()

        def go():
            try:
                check(name)
            except (OSError, ValueError) as e:
                _put(name, {"at": time.time(), "error": str(e), "games": []})
            finally:
                CHECKING.pop(name, None)
        threading.Thread(target=go, daemon=True).start()


def funcs(g):
    """(functions, basis sentence): the census's count when the game has one, else the console's usual."""
    try:
        n = int(json.loads((Path(g["dir"]) / ".work" / "onboard" / "census.json").read_text(encoding="utf-8"))["numbers"]["functions"])
        return _sampled(n, "%s functions" % format(n, ","))
    except (OSError, ValueError, KeyError, TypeError):
        n = DEFAULT_FUNCS.get(g.get("console"), FALLBACK_FUNCS)
        return _sampled(n, "about %s functions, the usual size of a %s game" % (format(n, ","), g.get("console", "game")))


def _sampled(n, basis):
    """A short proof's sample (DP_ONBOARD_SAMPLE=N set for this app, sent with each job: gm_srvjob.job) prepares N functions a program, so the
    room it needs is N functions', not the whole game's (MAGNUS, 2026-12-05: 14 GB free refused a 400-function sample of an 88,000-function game)."""
    s = int(os.environ.get("DP_ONBOARD_SAMPLE") or 0)
    return (min(n, s), "a sample of %d functions" % s) if 0 < s < n else (n, basis)


def disc_gb(g):
    disc = gm_onboard.disc_of(g)
    if not disc:
        return 0.0
    try:
        sys.path.insert(0, str(TOOLS))
        import onboard_remote
        return sum(f.stat().st_size for f in onboard_remote.disc_files(g["dir"], disc, ())) / GB
    except (OSError, LookupError, ValueError):
        return Path(disc).stat().st_size / GB if os.path.exists(disc) else 0.0


def need(g, step, machine, listing):
    """(GB the step needs on that machine, what it is based on). Onboard and Raw C: the disc (a new game's Onboard sends it) and 3.5 GB per 1,000
    functions, less what the game's folder there already holds; any other step: 1 GB of working room."""
    have = next((r["gb"] for r in (listing or {}).get("games", []) if r["gid"] == g["id"]), 0.0)
    if step not in (0, 1):
        return 1.0, "a step's working room"
    n, why = funcs(g)
    gb = PER_1000 * n / 1000 + (disc_gb(g) if step == 0 and not have else 0.0)
    return round(max(0.0, gb - have) + 1.0, 1), why


def short(g, step, machine, fresh=False):
    """None when the step fits, else {why, gid, game, machine, free_gb, need_gb}: the plain sentence and the game whose Bring back and clear is the action."""
    if machine == "Main laptop" or not gm_hosts.host_of(machine) or not g.get("dir"):
        return None
    c = get(machine)
    if fresh and (not c or time.time() - c.get("at", 0) > FRESH) and not os.environ.get("GM_READONLY"):
        try:
            c = check(machine, results=False, seconds=90)
        except (OSError, ValueError):
            return None
    if not c or c.get("error") or "free_gb" not in c:
        return None  # not known: the step's own start says what is wrong
    gb, basis = need(g, step, machine, c)
    ahead, many = in_flight(g, machine, c)
    if c["free_gb"] - ahead >= gb:
        return None
    if many:
        why = "%s has %d GB free and is busy with %d other game%s that will still need about %d GB; this step needs about %d GB." % (
            machine, round(c["free_gb"]), many, "" if many == 1 else "s", round(ahead), round(gb))
        return {"why": why + " It starts when one of them is brought back and cleared.", "gid": "", "game": "", "machine": machine,
                "free_gb": c["free_gb"], "need_gb": gb, "basis": basis, "busy": True}
    others = sorted((r for r in c["games"] if r["gid"] != g["id"]), key=lambda r: -r["gb"])
    use = ""
    if others:
        use = "%s is using %d GB" % (others[0]["name"], round(others[0]["gb"]))
        use += (" and %s %d GB" % (others[1]["name"], round(others[1]["gb"])) if len(others) > 1 and others[1]["gb"] >= 1 else "") + " there."
    why = "%s has %d GB free and this step needs about %d GB. %s" % (machine, round(c["free_gb"]), round(gb), use or "Nothing else is stored there; free some room on it.")
    return {"why": why.strip(), "gid": others[0]["gid"] if others and others[0]["gid"] else "", "game": others[0]["name"] if others else "", "machine": machine,
            "free_gb": c["free_gb"], "need_gb": gb, "basis": basis}


def in_flight(g, machine, listing):
    """(GB the other games in flight on this machine's queue will still add there, how many): each one's need less what its folder
    holds now (need()), so several games at once are counted together before one more starts. A game whose start is still going
    (gm_srvqueue.WORKING) counts too, with its disc while its Onboard has not sent it (the review, 2026-12-07: siblings missed)."""
    try:
        import gm_srvqueue
        items = [i for i in gm_srvqueue.load(machine)["items"] if i["gid"] != g.get("id") and (i["state"] in ("onboard", "rawc") or
                 i["state"] == "waiting" and (machine, i["gid"]) in gm_srvqueue.WORKING)]
    except (ImportError, OSError, ValueError):
        return 0.0, 0
    total = 0.0
    for i in items:
        o = game(i["gid"])
        if o and o.get("dir"):
            total += max(0.0, need(o, 0 if i["state"] in ("waiting", "onboard") else 1, machine, listing)[0] - 1.0)
    return total, len(items)


def guard(g, step, machine):
    """Before a step starts on a remote machine (gm_steps.start_run and launch): ValueError with the sentence when it would not fit."""
    s = short(g, step, machine, fresh=True)
    if s:
        raise ValueError(s["why"])


def game(ref):
    import gm_data
    gs = gm_data.load()["games"]
    return next((g for g in gs if ref in (g["id"], g["name"]) or ref.lower() in (g["id"].lower(), g["name"].lower())), None)


def requeue_aside(g, machine, force=False, parts=("decomp", ".work/onboard", ".work/repair-pack", ".work/workspace.json")):
    """A coverage game queued again on the machine its results came back from: those results (decomp, .work/onboard, the repair pack) are
    renamed into .work/requeued-<time>/ here, never deleted, so the new round onboards afresh on the server. Before this the queue refused it
    ("This game's files are on Main laptop") until someone deleted them. A workspace that did not come back from this machine is left alone.
    force (gm_srvretry.fresh: the server holds nothing of the game): set aside whatever the record says, also when no bring back came home."""
    w = Path(g["dir"]) / ".work"
    try:
        came = json.loads((w / "workspace.json").read_text(encoding="utf-8")).get("moved_from")
    except (OSError, ValueError):
        came = None
    parts = [p for p in (Path(g["dir"]) / x for x in parts) if p.exists()]
    if not parts or (not force and (came != machine or gm_hosts.where(g) != "Main laptop")):
        return ""
    keep = w / ("requeued-" + time.strftime("%Y%m%d-%H%M%S"))
    keep.mkdir(parents=True, exist_ok=True)
    for p in parts:
        os.rename(p, keep / p.name)
    return "The last round's results here were set aside in %s%s." % (keep, "" if came == machine else " (%s holds nothing of it)" % machine)


def bring(gid, machine, clear, pressed, g=None, results=False):
    """Starts Bring back (and clear) of a game on a machine as a tracked run. clear needs pressed: his press on the page, or the command line's flag.
    results: only what the report and the repair need travel (onboard_bring.py --results), for a Translator coverage game."""
    gm_hosts._ro()
    c = get(machine)
    g = g or game(gid)
    if not g or not g.get("dir"):
        raise ValueError("That game has no folder on this laptop to bring its results into.")
    row = next((r for r in (c or {}).get("games", []) if r["gid"] == g["id"]), None)
    if not row:
        raise ValueError("%s's folder on %s is not in the last disk check. Press Check this machine first." % (g["name"], machine))
    if clear and pressed is not True:
        raise ValueError("Clearing a machine runs only from your press of the button.")
    if machine == "Main laptop" or not gm_hosts.host_of(machine):
        raise ValueError("Bring back and clear works on laptop2, MAGNUS and machines you added, never on this laptop.")
    argv = [sys.executable, str(TOOL), "bring", "--game-dir", g["dir"], "--name", g["name"], "--locations", g.get("locations") or "", "--machine", machine,
            "--host", gm_hosts.host_of(machine), "--remote-dir", row["path"], "--roots"] + c["roots"]
    limit = int(max(1800, min(8 * 3600, 900 + row["bytes"] * 0.45 / 0.6e6 + row["bytes"] / 20e6)))
    argv += (["--clear", "--pressed"] if clear else []) + ["--seconds", str(limit - 300)] + (["--results"] if results else [])
    shown = "py -3.12 tools/AutoOnboard/onboard_bring.py bring --machine %s --remote-dir %s%s   (journal in %s\\.work\\moves)" % (machine, row["path"], " --clear --pressed" if clear else "", g["dir"])
    return gm_runs.start(g["id"], 1, LABEL, machine, argv, gm_onboard.KIT, g["dir"], limit, shown, extra={"move": {"from": machine, "to": "Main laptop", "bring": True, "clear": bool(clear)}})


def job(gid, machine):
    """The newest Bring back run of this game on this machine as the page shows it: {running, state, lines, msg, clear, ok}, or None."""
    for r in gm_runs.runs_for(gid):
        if (r.get("move") or {}).get("bring") and r["machine"] == machine:
            lines = [ln.split("] ", 1)[-1] for ln in gm_runs.tail(r, 40) if ln.startswith("[")]
            fail = next((ln for ln in reversed(lines) if ln.startswith("FAILED")), "")
            return {"running": r["state"] == "running", "state": r["state"], "lines": lines[-6:], "clear": bool(r["move"].get("clear")), "ended": r.get("ended"),
                    "ok": r["state"] == "finished" and r.get("rc") == 0 and not fail, "msg": (fail[8:] + " " + (lines[-1] if lines else "")).strip() if fail else "", "started": r["started"]}
    return None


def info(name):
    """The Machines page's 'Games on this machine' for one machine: nothing is asked of the machine here."""
    c, done = get(name), []
    out = {"name": name, "checking": name in CHECKING, "at": (c or {}).get("at"), "error": (c or {}).get("error", ""), "free_gb": (c or {}).get("free_gb"),
           "total_gb": (c or {}).get("total_gb"), "partial": (c or {}).get("partial", False), "games": []}
    for r in (c or {}).get("games", []):
        pl, j = r.get("plan"), job(r["gid"], name) if r["gid"] else None
        also = bool(pl and not pl.get("error") and not pl.get("clash") and pl.get("bring") in ([], [".work/onboard"]))
        if j and j["ended"] and c and j["ended"] > c["at"] and not j["running"]:
            done.append(name)
        out["games"].append({"name": r["name"], "gid": r["gid"], "gb": r["gb"], "files": r["files"], "path": r["path"],
                             "where": ("also on Main laptop" if also else "only on %s" % name) if pl is not None else "being compared with this laptop's copy",
                             "differs": bool(pl and pl.get("clash")), "action": ("clear" if also else "bring") if r["gid"] and pl is not None and not (pl or {}).get("error") and not (pl or {}).get("clash") else "",
                             "job": j})
    if done and not out["checking"] and not os.environ.get("GM_READONLY"):  # a run ended since the listing: read the machine again (it shows the freed space)
        check_start(name)
    return out


def register(gm_routes):
    gm_routes.GET["/api/space"] = lambda q: {"machines": {m: info(m) for m in gm_hosts.remote()}}

    def check_route(d):
        check_start(str(d.get("name", "")))
        return {"machines": {m: info(m) for m in gm_hosts.remote()}}

    def bring_route(d):
        gid, name = str(d.get("gid", "")), str(d.get("name", ""))  # the same set the queue brings unless the page asks ("results")
        small = bool(d["results"]) if "results" in d else __import__("gm_srvretry").small_set(name, gid)
        bring(gid, name, bool(d.get("clear")), d.get("confirm") is True or d.get("confirm") == 1, gm_routes.GAME(gid), results=small)
        return {"machines": {m: info(m) for m in gm_hosts.remote()}}
    gm_routes.POST["/api/space/check"] = check_route
    gm_routes.POST["/api/space/bring"] = bring_route
