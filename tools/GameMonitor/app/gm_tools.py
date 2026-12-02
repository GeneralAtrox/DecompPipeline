"""Game Monitor: the Tools page (the kit tools the app calls) and the Missing automation list (read from app/missing.json).

Nearest existing: gm_kit.py (the onboarding tool's stage table) - it answers "which stages exist for a console", not "which kit tools does the app call and
what do we know about each". Everything here is read from files; a fact nobody recorded reads "not recorded yet" (None).
"""
import json
from pathlib import Path

import gm_machines
import gm_onboard
import gm_queue
import gm_release

KIT = gm_onboard.KIT
HERE = Path(__file__).resolve().parent
# id, name, what it is for (plain), file, the app steps (0-based) that call it
TOOLS = [
    ("onboard", "Onboarding", "sets up a game from its disc", "tools/AutoOnboard/autoonboard.py", [0]),
    ("translate", "Translator", "turns the game's code into Raw C", "tools/translate_backlog.py", [1]),
    ("judge", "Judge", "checks every function against the original", "targets/*/translator/tools/dp_judge.py", [1]),
    ("launcher", "Launcher check", "starts the game through the launcher and looks for a crash", "tools/launcher_check.ps1", [2, 5]),
    ("nativiser", "Nativiser report", "lists where a game spends its time and what could be made faster", "port/tools/nativiser.py", [3]),
    ("replay", "Replay compare", "plays the old and the new build on a recording and compares the pictures", "port/tools/replay_compare.py", [5]),
    ("golive", "Go live", "puts a new build on the live line", "docs/launcher_backup/live/live_push.py", [5]),
    ("jobreg", "Job registry", "refuses a repeat of a heavy job that already ran or failed", "tools/jobreg.py", [0, 1]),
    ("bounded", "Time limit", "ends a command that runs too long", "tools/bounded.py", [0, 1]),
    ("release", "Release", "signs a game and publishes it", str(gm_release.SCRIPT), [7])]


def _exists(rel):
    if rel[1:2] == ":":
        return Path(rel).exists()
    return bool(list(KIT.glob(rel))) if "*" in rel else (KIT / rel).exists()


def _last(steps):
    """The newest finished run through this app of one of these steps: how long it took, where, for which game. None when there is none."""
    for r in gm_machines.all_runs():
        if r["step"] in steps and r["state"] == "finished" and r.get("ended"):
            return {"secs": round(r["ended"] - r["started"]), "machine": r["machine"], "gid": r["gid"], "when": r["ended"]}
    return None


def optimised(name):
    """True when a closed fix queue item for this tool says it was an optimisation pass; None (not recorded yet) otherwise."""
    return True if any(q["s"] == "closed" and q.get("tl") and q.get("tn", "").lower() == name.lower() and "optimis" in q["text"].lower()
                       for q in gm_queue.ITEMS.values()) else None


def info():
    rows = []
    for tid, name, what, rel, steps in TOOLS:
        # Multicore and Multithreaded: nothing in the kit records either (no file, no field), so they stay None = not recorded yet.
        rows.append({"id": tid, "name": name, "what": what, "file": rel, "found": _exists(rel), "steps": steps, "multicore": None, "multithreaded": None,
                     "optimised": optimised(name), "last": _last(steps)})
    return {"tools": rows, "benchmark": {"ok": False, "why": "There is no benchmark for the tools yet, so there is nothing to press.",
            "prompt": "Build a benchmark the user can press for each kit tool the Game Monitor calls: it times the tool's parts and reports where the time went, "
                      "slowest first, with one sentence on why."}}


def missing():
    try:
        return json.loads((HERE / "missing.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
