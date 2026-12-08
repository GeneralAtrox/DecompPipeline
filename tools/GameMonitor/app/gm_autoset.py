"""Game Monitor: his settings for automatic mode - which machines may take heavy work, "stop after every step", whether agents start by
themselves, and the per-night limits on agent runs and hours. Saved in GM_DATA/auto/settings.json; read on every use (no restart needed).

Nearest existing: gm_settings.py (machines.local.json) - that file is the kit's machine paths, written by hand and never by the app; these
are his own choices from the page, so they live in GM_DATA beside the fix queue. The hold file (laptop2.hold) still wins over a tick.
"""
import json
import os
import threading
import time
from collections import Counter
from pathlib import Path

DATA = Path(os.environ.get("GM_DATA") or Path(__file__).resolve().parent.parent / ".data") / "auto"
FILE = DATA / "settings.json"
NIGHT = DATA / "night.json"
LOCK = threading.Lock()
MACHINES = ["laptop2", "MAGNUS", "Main laptop"]
DEFAULT = {"machines": ["laptop2", "MAGNUS"], "stop_each": True, "agents": True, "night_runs": 6, "night_hours": 6.0}
EXEMPT = {5: "the launcher check", 6: "the 60 fps timing", 7: "the release"}  # by the rules these run only on his laptop: never held back by a tick
WARN = "This runs on your laptop, so it will be slower while it runs."


def _read(p, default):
    try:
        d = json.loads(Path(p).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else default
    except (OSError, ValueError):
        return default


def _write(p, d):
    DATA.mkdir(parents=True, exist_ok=True)
    tmp = Path(str(p) + ".tmp")
    tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
    os.replace(tmp, p)


def get():
    return dict(DEFAULT, **_read(FILE, {}))


def put(d):
    """His Save on the Machines page: only known keys, checked."""
    with LOCK:
        s = get()
        if "machines" in d:
            s["machines"] = [m for m in every() if m in [str(x) for x in d.get("machines") or []]]
        for k in ("stop_each", "agents"):
            if k in d:
                s[k] = bool(d[k])
        if "night_runs" in d:
            s["night_runs"] = max(0, min(100, int(d["night_runs"])))
        if "night_hours" in d:
            s["night_hours"] = max(0.0, min(24.0, round(float(d["night_hours"]), 1)))
        _write(FILE, s)
        return s


def every():
    """The built-in machines, then the ones he added on the Machines page (gm_hosts.py)."""
    import gm_hosts
    return MACHINES + gm_hosts.added_names()


def ticked(m):
    return m in get()["machines"]


def allowed(step, picks, gid=None):
    """The step's machine picks with every machine he has not ticked turned off (plain reason), then every machine busy with another game
    (lock_picks). Steps that count only on his laptop are exempt from the ticks, not from the one-game-per-machine lock."""
    if step in EXEMPT:
        return lock_picks(picks, gid) if gid else picks
    out = []
    for p in picks:
        if p.get("ok") and not ticked(p["m"]):
            p = dict(p, ok=False, why="You have not ticked %s for heavy work on the Machines page." % ("this laptop" if p["m"] == "Main laptop" else p["m"]))
        out.append(p)
    return lock_picks(out, gid) if gid else out


def check(step, machine, gid=None):
    """Raises ValueError when a heavy job may not start on that machine now (a run started outside a step's picks: the translator page)."""
    if step not in EXEMPT and not ticked(machine):
        raise ValueError("You have not ticked %s for heavy work on the Machines page." % ("this laptop" if machine == "Main laptop" else machine))
    if gid:
        refuse(machine, gid)

STEPNAME = {0: "Onboard", 1: "Raw C", 2: "Boot check", 3: "Nativiser report", 5: "Go-live checks", 6: "60 fps check", 7: "Release"}


def _game_name(gid):
    try:
        import gm_routes
        return gm_routes.GAME(gid)["name"]
    except (ValueError, TypeError, KeyError):
        return gid


def _runs_now():
    """Every running run (newest first) by the run records' own state logic (gm_runs.status: ended, timed out, stopped and lost runs are not running).
    A run saved by gm_remote is read again first if its last read is old."""
    import gm_machines
    import gm_remote
    import gm_probe
    runs = gm_machines.all_runs()
    for r in runs:  # a press whose job works over ssh: still going there even when this side has ended (gm_probe.py)
        if (r["state"] == "running" or r.get("ended")) and gm_probe.probe_of(r):
            gm_probe.refresh(r)
    runs = gm_machines.all_runs()
    remote = [r for r in runs if r["state"] == "running" and r.get("remote")]
    if remote:
        for r in remote:
            try:
                gm_remote.refresh(r["gid"])
            except (OSError, ValueError):
                pass
        runs = gm_machines.all_runs()
    return [r for r in runs if r["state"] == "running"]


def _held(gid=None):
    """{machine in lower case: {game id: its newest running run}} of every game but `gid` (agents are not heavy jobs)."""
    out = {}
    for r in _runs_now():
        if r["gid"] not in (gid, "agent"):
            for m in [r["machine"]] + list(r.get("also") or []):  # a move holds both of its machines
                out.setdefault(str(m).lower(), {}).setdefault(r["gid"], r)
    return out


def _cap(machine_lower):
    """The machine's 'Games at the same time' (gm_hosts.at_once): 1 unless he set more on a machine he added."""
    import gm_hosts
    return gm_hosts.at_once(next((n for n in gm_hosts.added_names() if n.lower() == machine_lower), machine_lower))


def _running(gid=None):
    """{machine in lower case: a running run of another game} for each machine that holds as many other games as it may run at
    once (one, unless he set 'Games at the same time' higher), so it cannot take this game now."""
    return {m: next(iter(rs.values())) for m, rs in _held(gid).items() if len(rs) >= _cap(m)}


def running_games():
    """{game id: {what, machine, started, limit, id}} of the game's running run (the Overview and the game's automatic-run line say it)."""
    out = {}
    for r in _runs_now():
        if r["gid"] != "agent":
            out.setdefault(r["gid"], {"what": _what(r), "machine": r["machine"], "started": r["started"], "limit": r.get("limit"), "id": r["id"]})
    return out


def _who(machine):
    return "this laptop" if machine == "Main laptop" else machine


def _what(r):
    if r.get("move"):
        return "deleting an old copy of its working files" if r["move"].get("delete") else "moving its working files"
    return STEPNAME.get(r["step"]) or r.get("label") or "a run"


def busy_sentence(machine, r):
    s = "%s is busy with %s (%s) until it finishes." % (_who(machine), _game_name(r["gid"]), _what(r))
    return s[0].upper() + s[1:] if machine == "Main laptop" else s


def lock_picks(picks, gid):
    """One game per machine: a pick that is ok but whose machine has a running run of another game comes back ok False with the plain sentence
    and busy {gid, game, what} (the page links to that game). The same game's own runs do not block it (gm_runs.start has its own rule)."""
    if not any(p.get("ok") for p in picks):
        return picks
    run, out = _running(gid), []
    for p in picks:
        r = run.get(str(p["m"]).lower()) if p.get("ok") else None
        out.append(dict(p, ok=False, why=busy_sentence(p["m"], r), busy={"gid": r["gid"], "game": _game_name(r["gid"]), "what": _what(r)}) if r else p)
    return out


def refuse(machine, gid):
    """Raises ValueError with the plain sentence when another game's run is going on that machine (the start paths, so a stale page or the
    automatic runner cannot start a second game there)."""
    if gid == "agent":
        return
    r = _running(gid).get(str(machine).lower())
    if r:
        raise ValueError(busy_sentence(machine, r))


def busy_list():
    """For the Overview: one row per machine with a running run: {machine, gid, game, what, started, line}."""
    out = []
    for m, r in sorted(((m, r) for m, rs in _held().items() for r in rs.values()), key=lambda kv: kv[1]["started"]):
        r = dict(r, machine=next((x for x in [r["machine"]] + list(r.get("also") or []) if str(x).lower() == m), r["machine"]))  # a move: each of its machines
        out.append({"machine": r["machine"], "gid": r["gid"], "game": _game_name(r["gid"]), "what": _what(r), "started": r["started"],
                    "line": "%s is working on %s (%s), started %s." % (r["machine"] if r["machine"] != "Main laptop" else "This laptop", _game_name(r["gid"]),
                                                                        _what(r), time.strftime("%H:%M", time.localtime(r["started"])))})
    return out


def busy():
    """Running runs the app started, per machine (agents are not heavy jobs and are not counted)."""
    import gm_machines
    return Counter(r["machine"] for r in gm_machines.all_runs() if r["state"] == "running" and r["gid"] != "agent")


def choose(picks):
    """(machine, '') for the first allowed pick with nothing running on it; (None, 'busy') when every allowed one is busy; (None, why) when none is allowed."""
    ok = [p for p in picks if p.get("ok")]
    if not ok and any(p.get("busy") for p in picks):
        return None, "busy"  # another game holds the machine: waiting is the answer, not an error
    if not ok:
        return None, "; ".join("%s: %s" % (p["m"], p.get("why") or "off") for p in picks) or "no machine can run it"
    b = busy()
    free = [p for p in ok if b.get(p["m"], 0) < _cap(str(p["m"]).lower())]
    return (free[0]["m"], "") if free else (None, "busy")


def night_key():
    return time.strftime("%Y-%m-%d", time.localtime(time.time() - 12 * 3600))  # a night runs from noon to noon


def night():
    """{night, runs, seconds} for tonight: agent runs started and their minutes, counted by gm_autoagent.py."""
    n = _read(NIGHT, {})
    return n if n.get("night") == night_key() else {"night": night_key(), "runs": 0, "seconds": 0}


def count(runs=0, seconds=0):
    with LOCK:
        n = night()
        n["runs"] += runs
        n["seconds"] += seconds
        _write(NIGHT, n)


def night_room():
    """'' when one more agent may start tonight, else the plain reason."""
    s, n = get(), night()
    if n["runs"] >= s["night_runs"]:
        return "Tonight's limit of %d agent runs is used up." % s["night_runs"]
    if n["seconds"] >= s["night_hours"] * 3600:
        return "Tonight's limit of %s agent hours is used up." % s["night_hours"]
    return ""


def info():
    s, n = get(), night()
    return dict(s, all=every(), exempt=list(EXEMPT.values()), night_now={"runs": n["runs"], "hours": round(n["seconds"] / 3600, 1)}, warn=WARN)
