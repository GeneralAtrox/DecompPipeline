"""Game Monitor: moving a game's working files to the machine he wants a step to run on, with one button. The step card offers it beside a
machine that lacks the files (gm_steps.workspace_picks); a press starts tools/AutoOnboard/onboard_move.py as an ordinary run on this laptop
(detached, time limit, log; it survives a restart) that holds BOTH machines under the one-game-per-machine lock while it runs. Where the
files are comes only from the game's own folder and its LOCATIONS.md (the move rewrites those rows). The old copy is set aside, never
deleted, until he presses "Delete the old copy" (a second, separate run).
Only his progress travels (onboard_move_ops REBUILT stays behind and the steps make it again there); the card shows its real size and
time, measured on the source machine, before there is anything to press. Stop ends the move, then a short "tidy" run rolls it back and
ends what it started on either machine. A game whose working files are on no machine gets "Set them up here from the disc" instead: the
onboarding tool's extract and census, run here for real (--fresh-here, onboard_here.py).

Nearest existing: gm_steps.workspace_picks - it only greys out a machine without the files and says why; gm_remote.py starts a job ON
another machine. The move itself is onboard_move.py's; this file offers it, starts it, and reads its journal (<game>/.work/moves/<id>.json).
"""
import json
import os
import sys
import threading
import time
from pathlib import Path

import gm_autoset
import gm_onboard
import gm_rawc
import gm_remote
import gm_routes
import gm_runs
import gm_settings

TOOL = gm_onboard.KIT / "tools" / "AutoOnboard" / "onboard_move.py"
LIMIT = 2900  # a delete or a tidy; a move's own limit is sized to it (limit_for)
RATE, PER_FILE, OVER = 12e6, 0.002, 60  # bytes a second from pack to swap, seconds a file, the fixed part (the stand-in round trip)
LABEL, DEL_LABEL, TIDY_LABEL, SET_LABEL = "Move working files", "Delete the old copy", "Tidy up the stopped move", "Set up working files"
SIZES = Path(os.environ.get("GM_DATA") or Path(__file__).resolve().parent.parent / ".data") / "moves"
TTL = 1800
MEASURING = set()


def who(m):
    return "this laptop" if m == "Main laptop" else m


def host(m):
    return "local" if m == "Main laptop" else gm_remote.HOSTS.get(m)


def home(g):
    """Where the game's live working files are: this laptop when <game>/decomp/project.json is here, else the machine its LOCATIONS.md
    records the workspace on (gm_rawc.elsewhere), else None."""
    if g.get("dir") and (Path(g["dir"]) / "decomp" / "project.json").is_file():
        return "Main laptop"
    return gm_rawc.elsewhere(g)[0]


def game_dir_on(g, m):
    """The game's folder on machine m: this laptop's own; else the parent of the workspace row, the project row, or the machine's root
    (machines.local.json game_monitor.machines: dpx when set, else projects) with the game folder's place under this laptop's projects."""
    if m == "Main laptop":
        return g["dir"]
    for e in (g.get("loc") or {}).get(m, []):
        p = e["path"].rstrip("\\")
        if "workspace" in e["what"].lower() and "absent" not in e["what"].lower() and p.lower().endswith("\\decomp"):
            return p[:-len("\\decomp")]
    rp = gm_onboard.remote_path(g, m)
    if rp:
        return rp.rstrip("\\")
    if gm_settings.root(m, "dpx"):
        return gm_settings.root(m, "dpx") + "\\" + Path(g["dir"]).name
    here, there = gm_settings.root("Main laptop", "projects"), gm_settings.root(m, "projects")
    try:
        return there + "\\" + str(Path(g["dir"]).relative_to(here)) if here and there else None
    except ValueError:
        return None


def journals(g):
    out = []
    for p in (Path(g["dir"]) / ".work" / "moves").glob("*.json") if g.get("dir") else []:
        try:
            out.append(json.loads(p.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass
    return sorted(out, key=lambda j: -j.get("started", 0))


def _measure(g, src, d):
    sys.path.insert(0, str(gm_onboard.KIT / "tools" / "AutoOnboard"))
    import onboard_move
    try:
        r = onboard_move.op({"host": host(src)}, {"op": "measure", "root": d, "parts": onboard_move.MOVED + onboard_move.COPIED, "lean": True}, 300)
        if r.get("ok") is not False:
            SIZES.mkdir(parents=True, exist_ok=True)
            (SIZES / ("size-%s.json" % g["id"])).write_text(json.dumps({"key": "lean|" + src + "|" + d, "at": time.time(), "bytes": r["bytes"], "files": r["files"],
                                                                         "prepared": r.get("prepared", 0)}), encoding="utf-8")
    finally:
        MEASURING.discard(g["id"])


def size(g, src, d):
    """{bytes, files} of the files to move, measured on their machine at most every TTL seconds (in the background: None until then)."""
    try:
        c = json.loads((SIZES / ("size-%s.json" % g["id"])).read_text(encoding="utf-8"))
        if c["key"] == "lean|" + src + "|" + d and time.time() - c["at"] < TTL:
            return c
    except (OSError, ValueError, KeyError):
        c = None
    if not os.environ.get("GM_READONLY") and g["id"] not in MEASURING:  # a read-only copy of the app reaches no machine
        MEASURING.add(g["id"])
        threading.Thread(target=_measure, args=(g, src, d), daemon=True).start()
    return c if c and c.get("key") == "lean|" + src + "|" + d else None


def secs(s):
    """The move's time from its size: pack, copy, unpack and check every file (RATE, PER_FILE: the stand-in round trip)."""
    return OVER + s["bytes"] / RATE + s["files"] * PER_FILE


def limit_for(s):
    """The move's own time limit: three times the estimate and 10 minutes, at least 15 minutes (the tool gives up 4 minutes before it)."""
    return int(max(900, 3 * secs(s) + 600))


def can_make(m):
    """'' when machine m can carry on the steps (Ghidra, Java and the compiler set in the kit's config.local.json), else one plain
    sentence. Only this laptop is read; laptop2 and MAGNUS say what they lack in their own machine stage."""
    if m != "Main laptop":
        return ""
    try:
        cfg = json.loads((gm_onboard.KIT / "config.local.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cfg = {}
    lack = [w for k, w in (("ghidra_home", "Ghidra"), ("java_home", "Java"), ("vcvars", "the Visual Studio compiler")) if not (cfg.get(k) and os.path.exists(cfg[k]))]
    return ("This laptop cannot carry on these steps yet: %s %s not set up here." % (" and ".join(lack), "is" if len(lack) == 1 else "are")) if lack else ""


def blocked(g, src, dst):
    """(plain reason, busy game or None) when the move may not start now: a machine the app cannot reach or on hold, another game's run on
    the target machine (the one-game-per-machine lock; the source may be busy), or a run of this game going. ('', None) when it may."""
    if not (host(src) and host(dst)):
        return "The app cannot reach %s to move files." % (src if not host(src) else dst), None
    if gm_onboard.HOLD.exists() and "laptop2" in (src, dst):
        return "laptop2 is on hold, so nothing is moved to or from it.", None
    run = gm_autoset._running(g["id"])
    for m in (dst,):  # only the target is held: reading the files off a machine that is busy with another game is light, and is how he frees that game
        r = run.get(m.lower())
        if r:
            return (gm_autoset.busy_sentence(m, r) + " The files can be moved once it is free.",
                    {"gid": r["gid"], "game": gm_autoset._game_name(r["gid"]), "what": gm_autoset._what(r)})
    if gm_runs.active(g["id"]):
        return "A run of %s is going; the files can be moved when it ends." % g["name"], None
    return "", None


def offer(g, src, dst):
    """What the card says beside a machine without the files: {from, to, ok, why, busy, gb, min, finish}. ok False: why is the one plain
    sentence and there is nothing to press."""
    o = {"from": src, "to": dst, "ok": False, "why": "", "busy": None, "gb": None, "min": None, "finish": False, "measuring": False}
    why, busy = blocked(g, src, dst)
    if why or can_make(dst):
        return dict(o, why=why or can_make(dst), busy=busy)
    sd, dd = game_dir_on(g, src), game_dir_on(g, dst)
    if not (sd and dd and g.get("locations")):
        return dict(o, why="Where %s's folder is on %s is not recorded, so the files cannot be moved there yet." % (g["name"], who(dst if sd else src)))
    if cut(g):
        return dict(o, ok=True, finish=True, dirs=[sd, dd])
    s = size(g, src, sd)
    if not s:  # nothing to press until the real size is known (measured on the source in the background, under a minute)
        return dict(o, measuring=True)
    return dict(o, ok=True, gb=round(s["bytes"] / 2**30, 1), min=max(1, round(secs(s) / 60)), prepared=s.get("prepared", 0), dirs=[sd, dd],
                limit=limit_for(s))


def setup_offer(g, m):
    """Beside this laptop when no machine holds the game's working files: {ok, why, min, setup}. The onboarding tool's extract and census
    here (reads the disc, lists every function with Ghidra), timed from the census the game already had."""
    o = {"ok": False, "why": "", "min": None, "setup": True, "to": m, "busy": None}
    why, busy = blocked(g, m, m)
    why = why or can_make(m) or ("" if gm_onboard.disc_of(g) else "No disc is recorded for %s on this laptop, so its files cannot be made here." % g["name"])
    if why:
        return dict(o, why=why, busy=busy)
    try:
        gs = float(json.loads((Path(g["dir"]) / ".work" / "onboard" / "census.json").read_text(encoding="utf-8"))["numbers"]["ghidra s"])
    except (OSError, ValueError, KeyError, TypeError):
        gs = 400.0
    return dict(o, ok=True, min=max(2, round((gs * 1.3 + 120) / 60)))


def cut(g):
    """The move of this game cut off after its old copy was set aside (the next press finishes it), or None."""
    return next((j for j in journals(g) if j.get("state") == "running" and "setaside" in j.get("stages", {})), None)


def _touched(j):
    """When the move last moved on: a resumed move keeps its first start, so its stages' times count too (a later delete does not)."""
    return max([j.get("started") or 0, j.get("ended") or 0] + [v.get("at") or 0 for v in (j.get("stages") or {}).values() if isinstance(v, dict)])


def _journal_for(g, r):
    """The journal this run worked on: a delete names it; a move's is the one touched most recently since it started (None before the
    tool wrote anything)."""
    if r["move"].get("delete"):
        return next((j for j in journals(g) if j["id"] == r["move"]["delete"]), None)
    js = [j for j in journals(g) if _touched(j) >= r["started"] - 5]
    return max(js, key=_touched) if js else None


def view(g, r):
    """One move, delete, tidy or set-up run as the card shows it, with its journal's stage and outcome."""
    if r["move"].get("setup"):
        a = dict(r, tail=gm_runs.tail(r), now="", state_j="", msg="", rollback=[], jfrom="", jto=r["machine"])
        if r["state"] != "running":
            a["ok"] = r["state"] == "finished" and r.get("rc") == 0 and (Path(g["dir"]) / "decomp" / "project.json").is_file()
            a["cut"] = False
        return a
    j = _journal_for(g, r) or {}
    a = dict(r, tail=gm_runs.tail(r), now=j.get("now", ""), state_j=j.get("state", ""), msg=j.get("msg", ""), rollback=j.get("rollback", []),
             jfrom=(j.get("from") or {}).get("machine", r["move"].get("from")), jto=(j.get("to") or {}).get("machine", r["move"].get("to")))
    if r["state"] != "running":
        want = "stopped" if r["move"].get("tidy") else "done"
        a["ok"] = r["state"] == "finished" and r.get("rc") == 0 and (bool(j.get("deleted")) if r["move"].get("delete") else j.get("state") == want)
        a["cut"] = j.get("state") == "running" and "setaside" in j.get("stages", {})  # cut off after the set-aside: the next press finishes it
    return a


def info(g):
    """For the step card: the move running now, the last one (with its journal), and the old copies he may delete."""
    runs = [r for r in gm_runs.runs_for(g["id"]) if r.get("move")]
    out = {"active": None, "last": None, "old": []}
    for r in runs[:1]:
        out["active" if r["state"] == "running" else "last"] = view(g, r)
    for j in journals(g):
        sa = j.get("set_aside")
        if j.get("state") == "done" and sa and not j.get("deleted"):
            out["old"].append({"id": j["id"], "machine": sa["machine"], "path": sa["path"], "gb": round(sa["bytes"] / 2**30, 2), "to": j["to"]["machine"],
                               "at": j.get("ended")})
    return out


def _start(g, step, machine, argv, label, extra, shown, limit=LIMIT):
    return gm_runs.start(g["id"], step, label, machine, argv, gm_onboard.KIT, g["dir"], limit, shown, extra=extra)


def after_stop(r):
    """After his Stop on a move (its runner tree is already ended): the tidy run rolls it back and ends what it started on either machine
    (onboard_move.py abort). Never raises: a move left running is tidied by the next press anyway."""
    if not r.get("move") or any(r["move"].get(k) for k in ("delete", "setup", "tidy")):
        return
    try:
        g = gm_routes.GAME(r["gid"])
        argv = [sys.executable, str(TOOL), "abort", "--game-dir", g["dir"]]
        _start(g, r["step"], r["machine"], argv, TIDY_LABEL, {"move": dict(r["move"], tidy=True)},
               "py -3.12 tools/AutoOnboard/onboard_move.py abort --game-dir %s   (after Stop: roll the move back, end what it started)" % g["dir"], 900)
    except Exception as e:  # noqa: BLE001 - the next press tidies it
        print("gm_move: the tidy run after Stop did not start: %s" % e, file=sys.stderr)


@gm_routes.route("/api/move/start")
def start(d):
    """Only on his press: move the game's working files from where they are to `to`."""
    g, dst, step = gm_routes.GAME(str(d.get("gid", ""))), str(d.get("to", "")), int(d.get("step", 1))
    if d.get("setup"):
        return _setup(g, dst, step)
    c = cut(g)
    lim = LIMIT
    if c:  # finish the move that was cut off, whatever was pressed: its journal names both ends (the tool resumes it)
        src, dst, sd, dd = c["from"]["machine"], c["to"]["machine"], c["from"]["dir"], c["to"]["dir"]
        why = blocked(g, src, dst)[0]
        if why:
            raise ValueError(why)
    else:
        src = home(g)
        if not src or src == dst:
            raise ValueError("%s's working files are not recorded anywhere else, so there is nothing to move." % g["name"])
        o = offer(g, src, dst)
        if not o["ok"]:
            raise ValueError(o["why"])
        sd, dd = o["dirs"]
        lim = o.get("limit") or LIMIT
    argv = [sys.executable, str(TOOL), "move", "--game-dir", g["dir"], "--name", g["name"], "--locations", g["locations"],
            "--from", src, "--from-host", host(src), "--from-dir", sd, "--to", dst, "--to-host", host(dst), "--to-dir", dd, "--seconds", str(lim - 240)]
    shown = "py -3.12 tools/AutoOnboard/onboard_move.py move --from %s (%s) --to %s (%s) --seconds %d   (journal in %s\\.work\\moves)" % (src, sd, dst, dd, lim - 240, g["dir"])
    _start(g, step, dst, argv, LABEL, {"move": {"from": src, "to": dst}}, shown, lim)
    import gm_steps
    return gm_steps.run_info(g["id"], step)


def _setup(g, m, step):
    """Only on his press: the game's working files made on this laptop from the disc (no other machine holds them)."""
    o = setup_offer(g, m)
    if not o["ok"]:
        raise ValueError(o["why"])
    if home(g):
        raise ValueError("%s's working files are on %s; bring its progress here instead." % (g["name"], who(home(g))))
    argv = [sys.executable, str(gm_onboard.TOOL), "--project", g["dir"], "--console", gm_onboard.CONS[g["console"]], "--name", g["name"],
            "--until", "census", "--fresh-here", "--disc", gm_onboard.disc_of(g)]
    argv, shown = gm_onboard.where_to_run(argv, m)
    _start(g, step, m, argv, SET_LABEL, {"move": {"setup": True, "from": m, "to": m}}, shown, gm_onboard.LIMIT)
    import gm_steps
    return gm_steps.run_info(g["id"], step)


@gm_routes.route("/api/move/delete")
def delete(d):
    """Only on his press, after he confirmed: delete one set-aside old copy (its MOVED.txt is checked again on the machine)."""
    g, step = gm_routes.GAME(str(d.get("gid", ""))), int(d.get("step", 1))
    old = next((o for o in info(g)["old"] if o["id"] == str(d.get("id", ""))), None)
    if not old:
        raise ValueError("That old copy is not listed any more.")
    jp = Path(g["dir"]) / ".work" / "moves" / (old["id"] + ".json")
    argv = [sys.executable, str(TOOL), "delete", "--journal", str(jp)]
    _start(g, step, old["machine"], argv, DEL_LABEL, {"move": {"delete": old["id"], "from": old["machine"], "to": old["machine"]}},
           "py -3.12 tools/AutoOnboard/onboard_move.py delete --journal %s   (deletes %s on %s)" % (jp, old["path"], old["machine"]))
    import gm_steps
    return gm_steps.run_info(g["id"], step)
