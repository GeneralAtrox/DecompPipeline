"""Game Monitor: the routes of the Nativiser and Playtest steps and of his own visible game (a route table, so server.py stays short).

Nearest existing: server.py wizard_post (same idea for the wizard's routes). Each handler gets the game's id and the posted body and returns JSON.
"""
import gm_automap
import gm_bw1
import gm_golive
import gm_machines
import gm_onboard
import gm_play
import gm_queue
import gm_recfetch
import gm_recs
import gm_remote
import gm_release
import gm_runs
import gm_sister
import gm_states
import gm_timing
import gm_tools
import gm_visible

POST = {}
GET = {  # GET routes of the Machines, Storage, Tools, Missing automation, bw1 and sister pages: each takes the query dict (read only)
    "/api/machines": lambda q: gm_machines.info(GAMES()),
    "/api/storage": lambda q: gm_machines.storage(GAMES()),
    "/api/tools": lambda q: gm_tools.info(),
    "/api/missing": lambda q: gm_tools.missing(),
    "/api/bw1": lambda q: gm_bw1.info(),
    "/api/sister": lambda q: gm_sister.listing((q.get("con") or [""])[0]),
    "/api/automap": lambda q: gm_automap.info(GAME((q.get("gid") or [""])[0])),  # step 3's Automap box
    "/api/automap/shot": lambda q: (gm_automap.shot(GAME((q.get("gid") or [""])[0]), (q.get("n") or ["-1"])[0]), "image/png")}
GAMES = None  # server.py sets it: () -> the list of games
GAME = None  # server.py sets it: game id -> the game's dict (ValueError when not listed)


def route(u):
    def add(f):
        POST[u] = f
        return f
    return add


@route("/api/play/mark")
def play_mark(d):
    """His Right / Wrong / Not judged yet answer for one checklist line. Never queues anything."""
    gm_play.mark(str(d.get("gid", "")), str(d.get("k", "")), str(d.get("v", "")))
    return {"ok": 1}


@route("/api/game/start")
def game_start(d):
    """Only on HIS click: the game's Start Game.bat in a normal window, no time limit. Agents never call this."""
    g = GAME(str(d.get("gid", "")))
    if d.get("q"):  # Start the game at the save state linked to that report
        it = gm_queue.ITEMS.get(str(d["q"]))
        if not it or it.get("gid") != g["id"] or not it.get("state"):
            raise ValueError("That report has no save state linked.")
        return gm_visible.start(g, it["state"])
    return gm_visible.start(g)


@route("/api/game/stop")
def game_stop(d):
    gm_visible.stop(GAME(str(d.get("gid", ""))))
    return {"ok": 1}


@route("/api/savestates")
def savestates(d):
    """The save states in the game's own save-state folder, for the Report a problem dialog's pick list."""
    return {"files": [{k: x[k] for k in ("name", "size", "when")} for x in gm_visible.states(GAME(str(d.get("gid", ""))))]}


@route("/api/golive/push")
def golive_push(d):
    """Only on HIS click and HIS confirm, which must name this game and this build. live_push.py on laptop2. Agents never call this."""
    g = GAME(str(d.get("gid", "")))
    job, why, _, build = gm_golive.push_job(g)
    if not job:
        raise ValueError(why)
    if not (d.get("confirm") and d.get("game") == g["name"] and d.get("build") == build):
        raise ValueError("Going live was not confirmed.")
    gm_remote.start(g["id"], 5, "Go live", "laptop2", job)
    return {"ok": 1}


@route("/api/recs/fetch")
def recs_fetch(d):
    """Only on HIS click: copy his recordings named in LOCATIONS.md on laptop2 and MAGNUS into the game's scene_dumps (gm_recfetch.py)."""
    g = GAME(str(d.get("gid", "")))
    return gm_recfetch.fetch(g, gm_recs.build(g))


@route("/api/play/clear")
def play_clear(d):
    gm_play.clear(str(d.get("gid", "")))
    return {"ok": 1}


@route("/api/timing/accept")
def timing_accept(d):
    """Only on HIS click: he accepts the 60 fps result. Refused unless the log's last verdict is a pass that counts (his laptop, 2560x1600)."""
    g = GAME(str(d.get("gid", "")))
    f = gm_timing.latest(g) or {}
    if f.get("verdict") != "pass" or not f.get("counts"):
        raise ValueError("There is no passing 60 fps result from your laptop to accept.")
    gm_states.set_state(g["id"], 6, "done", f["file"])
    return {"ok": 1}


@route("/api/release/start")
def release_start(d):
    """Only on HIS click. dry: Check the release first (-DryRun). A real release also needs confirm with the repository and version he was shown."""
    g, dry = GAME(str(d.get("gid", ""))), bool(d.get("dry"))
    p = gm_release.plan(g)
    if dry:
        if not p["repo"] or p["missing"]:
            raise ValueError("The app does not know which version and files to publish for this game yet.")
    else:
        ok, why = gm_release.eligibility(g)[:2]
        if not ok:
            raise ValueError(why)
        if not (d.get("confirm") and d.get("repo") == p["repo"] and d.get("tag") == p["tag"]):
            raise ValueError("The release was not confirmed.")
    argv, shown = gm_release.argv_for(g, dry)
    gm_runs.start(g["id"], 7, "Check the release first" if dry else gm_release.LABEL, "Main laptop", argv, gm_onboard.KIT, g["dir"], gm_release.LIMIT, shown)
    return {"ok": 1}


@route("/api/machines/pause")
def machines_pause(d):
    """Only on HIS click and HIS confirm of the listed runs: stops those runs by PID (and his game only if he ticked it). Agents never call this."""
    return gm_machines.pause(d, GAMES())


for _k in ("pick", "version", "prompt", "queue", "check", "report", "stop"):  # the Black & White 1 page; check, report and stop only on HIS click
    POST["/api/bw1/" + _k] = (lambda k: lambda d: gm_bw1.post(k, d))(_k)


@route("/api/sister/add")
def sister_add(d):
    return gm_sister.add(str(d.get("con", "")), d.get("link", ""), d.get("why", ""))


@route("/api/sister/queue")
def sister_queue(d):
    return gm_sister.to_queue(str(d.get("con", "")), str(d.get("id", "")))


@route("/api/automap/start")
def automap_start(d):
    """Only on his click: sends the build he plays to MAGNUS once and starts the automap there (gm_automap.py)."""
    g = GAME(str(d.get("gid", "")))
    gm_automap.start(g)
    return gm_automap.info(g)


@route("/api/automap/stop")
def automap_stop(d):
    g = GAME(str(d.get("gid", "")))
    gm_runs.stop(g["id"])
    return gm_automap.info(g)
