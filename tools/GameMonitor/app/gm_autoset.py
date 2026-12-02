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
            s["machines"] = [m for m in MACHINES if m in [str(x) for x in d.get("machines") or []]]
        for k in ("stop_each", "agents"):
            if k in d:
                s[k] = bool(d[k])
        if "night_runs" in d:
            s["night_runs"] = max(0, min(100, int(d["night_runs"])))
        if "night_hours" in d:
            s["night_hours"] = max(0.0, min(24.0, round(float(d["night_hours"]), 1)))
        _write(FILE, s)
        return s


def ticked(m):
    return m in get()["machines"]


def allowed(step, picks):
    """The step's machine picks with every machine he has not ticked turned off (plain reason). Steps that count only on his laptop are left as they are."""
    if step in EXEMPT:
        return picks
    out = []
    for p in picks:
        if p.get("ok") and not ticked(p["m"]):
            p = dict(p, ok=False, why="You have not ticked %s for heavy work on the Machines page." % ("this laptop" if p["m"] == "Main laptop" else p["m"]))
        out.append(p)
    return out


def check(step, machine):
    """Raises ValueError when a heavy job may not start on that machine now (a run started outside a step's picks: the translator page)."""
    if step not in EXEMPT and not ticked(machine):
        raise ValueError("You have not ticked %s for heavy work on the Machines page." % ("this laptop" if machine == "Main laptop" else machine))


def busy():
    """Running runs the app started, per machine (agents are not heavy jobs and are not counted)."""
    import gm_machines
    return Counter(r["machine"] for r in gm_machines.all_runs() if r["state"] == "running" and r["gid"] != "agent")


def choose(picks):
    """(machine, '') for the first allowed pick with nothing running on it; (None, 'busy') when every allowed one is busy; (None, why) when none is allowed."""
    ok = [p for p in picks if p.get("ok")]
    if not ok:
        return None, "; ".join("%s: %s" % (p["m"], p.get("why") or "off") for p in picks) or "no machine can run it"
    b = busy()
    free = [p for p in ok if not b.get(p["m"])]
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
    return dict(s, all=MACHINES, exempt=list(EXEMPT.values()), night_now={"runs": n["runs"], "hours": round(n["seconds"] / 3600, 1)}, warn=WARN)
