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
    w = worked()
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
        out[gid] = {"steps": steps, "conflicts": g.get("conflicts", [])}
    return out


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
