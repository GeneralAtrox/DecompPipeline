"""Game Monitor: step states. states.json (worked out from files, committed) and .data/states/<game>.json (his answers, win over it).

Nearest existing: gm_queue.py - same one-file-per-record idea, but for a game's eight step states instead of tasks.
His answer is {step: {"state": ...}}; no answer for a step means the worked-out state (or "not recorded yet" if there is none).
"""
import json
import os
import threading
import time
from pathlib import Path

import gm_settings

HERE = Path(__file__).resolve().parent
FILE = HERE / "states.json"
DATA = Path(os.environ.get("GM_DATA") or HERE.parent / ".data") / "states"
OK = ("done", "part", "failed", "not started")
LOCK = threading.Lock()


def _root(name):
    """An evidence file's root: integrations, base or phangrade (machines.local.json game_monitor)."""
    return gm_settings.path("integrations") if name == "integrations" else gm_settings.path("phangrade") / ("Base" if name == "base" else "")


def worked():
    """states.json, with each evidence file {root, path} turned into a full path on this computer."""
    try:
        games = json.loads(FILE.read_text(encoding="utf-8")).get("games", {})
    except (OSError, ValueError):
        return {}
    for g in games.values():
        for s in g.get("steps", {}).values():
            for e in s.get("ev", []):
                if "root" in e:
                    e["file"] = str(_root(e.pop("root")) / e.pop("path"))
    return games


def mine(gid):
    try:
        return json.loads((DATA / (gid + ".json")).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def merged(game_ids):
    w, live = worked(), _live()
    out = {}
    for gid in game_ids:
        g = w.get(gid, {})
        m = mine(gid)
        steps = {k: dict(v, by="files") for k, v in g.get("steps", {}).items()}
        for k, v in m.items():
            steps[k] = dict(steps.get(k, {}), state=v["state"], by=v.get("by", "you"), when=v.get("when", ""))
            if v.get("log") and v.get("by", "you") == "you":  # his answer after playing: the game's log is the evidence
                steps[k]["ev"] = [{"file": v["log"], "what": "the game's log from the run you started", "date": v.get("when", "")}]
            if v.get("by") == "run":  # a finished run is the evidence
                steps[k].update(say=v.get("say", ""), ev=[{"file": v.get("log", ""), "what": v.get("say", ""), "date": v.get("when", "")}])
        _newer_onboard(gid, steps)
        _newer_route(gid, steps)
        out[gid] = {"steps": steps, "conflicts": g.get("conflicts", []), "live": live.get(gid, {})}
    return out


def _live():
    """{game: {step: "running" | "waiting"}}: a step with a run going (or his Raw C chain between presses) shows that, never its last result;
    waiting = queued behind another game's run on the machine (the chain's or the automatic runner's own wait). Files only."""
    out = {}
    try:
        import gm_auto
        import gm_chain
        import gm_machines
        for r in gm_machines.all_runs():
            if r["state"] == "running" and r.get("gid") not in (None, "agent") and not r.get("move"):
                out.setdefault(r["gid"], {})[str(r["step"])] = "running"
        for gid in gm_chain.games():
            c = gm_chain.load(gid)
            if c and c.get("on"):
                out.setdefault(gid, {}).setdefault("1", "waiting" if c.get("waiting") else "running")
        for gid in gm_auto.games():
            a = gm_auto.load(gid) or {}
            if a.get("on") and a.get("waiting") == "busy":
                out.setdefault(gid, {}).setdefault(str(gm_auto.ROUTE[min(a.get("i", 0), len(gm_auto.ROUTE) - 1)]["step"]), "waiting")
    except Exception:  # a convenience for the page's tiles; the states themselves do not depend on it
        pass
    return out


def _newer_onboard(gid, steps):
    """Onboard (step 0): when all six verdict files say done and the newest is later than the answer (his or the files' older one), it reads done.
    His saved answer file is never changed; this only shows what the newer files say."""
    cur = steps.get("0") or {}
    if cur.get("state") == "done":
        return
    try:
        import gm_onboard
        import gm_routes
        vs = [v for v in gm_onboard.verdicts(gm_routes.GAME(gid)) if not v.get("extra")]  # the window is an extra
    except Exception:  # game not listed or no folder: leave the answer as it is
        return
    # a stale verdict whose earlier answer was "not applicable" never applies to that console (PenPen's symbols): it counts as done here
    vs = [dict(v, status="not-applicable") if v["status"] == "stale" and v.get("was") == "not-applicable" else v for v in vs]
    if not vs or gm_onboard.state_from(vs) != "done":
        return
    at = max((v["at"] for v in vs if v["at"]), default="")
    if at and at[:16] > cur.get("when", ""):
        steps["0"] = dict(cur, state="done", by="run", ev=[], when=at[:16], say="All six onboarding checks finished (%s), after the earlier answer for this step." % at[:16])


def _newer_route(gid, steps):
    """Raw C (step 2) and Boot (step 3) when the conversion finished and only the boot attempt at the end of its route failed: Step 2 reads done with its plain
    result, Step 3 reads failed with the plain reason. An Xbox 360 in-game gate can also record Step 3."""
    try:
        import gm_boot
        import gm_rawc
        import gm_routes
        g = gm_routes.GAME(gid)
        if gate := gm_boot.ingame(g):
            cur = steps.get("2") or {}
            at = gate["at"][:16].replace("T", " ")
            if cur.get("by") != "you" and at >= cur.get("when", "")[:16]:
                boot = Path(g["dir"]) / ".work" / "onboard" / "boot.json"
                steps["2"] = dict(cur, state="done" if gate["status"] == "ok" else "failed",
                                  by="run", when=at, say=gate["message"],
                                  ev=[{"file": str(boot), "what": "Gauntlet replay verdict", "date": at}])
            return
        vs = gm_rawc.verdicts(g)
        pf = gm_boot.plain_fail(g) if gm_rawc.boot_only_failure(vs) else None
    except Exception:  # game not listed or no folder: leave the answers as they are
        return
    if not pf:
        return
    at = max((v["at"] for v in vs if v["at"]), default="")[:16]
    for k, state, say in (("1", "done", gm_rawc.result_line(g)), ("2", "failed", pf[0])):
        cur = steps.get(k) or {}
        if cur.get("by") != "you" and cur.get("state") != "done" and at >= cur.get("when", "")[:16]:
            steps[k] = dict(cur, state=state, by="run", ev=[], when=at, say=say)


def set_state(gid, step, state, log=""):
    """state '' removes his answer. log: the game's log of the run he started from the page (kept as the answer's evidence)."""
    if str(step) not in [str(i) for i in range(8) if i != 4] or state not in OK + ("",):
        raise ValueError("not a step or a state")
    with LOCK:
        m = mine(gid)
        if state:
            m[str(step)] = dict({"state": state, "when": time.strftime("%Y-%m-%d %H:%M")}, **({"log": log} if log else {}))
        else:
            m.pop(str(step), None)
        DATA.mkdir(parents=True, exist_ok=True)
        p = DATA / (gid + ".json")
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(m, indent=1), encoding="utf-8")
        os.replace(tmp, p)


def set_from_run(gid, step, state, say, log):
    """A finished run sets the step, with the run as evidence. His own answer made later still wins (set_state overwrites this)."""
    with LOCK:
        m = mine(gid)
        if m.get(str(step), {}).get("by", "you") == "you" and str(step) in m:
            return  # he set it himself: not overwritten
        m[str(step)] = {"state": state, "by": "run", "when": time.strftime("%Y-%m-%d %H:%M"), "say": say, "log": log}
        DATA.mkdir(parents=True, exist_ok=True)
        p = DATA / (gid + ".json")
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(m, indent=1), encoding="utf-8")
        os.replace(tmp, p)
