"""Game Monitor: the kit's start-up self-check - when the app opens, and just before a step starts, does every import of the step resolve?

It runs the kit's own `autoonboard.py --console all --selfcheck` (tools/AutoOnboard/onboard_selfcheck.py: every import of every step's
files, imports inside functions included, resolved on the central tool path) with the interpreter the steps use, and keeps the answer
per kit state (the git commit and the newest change time of the kit's tool folders), in memory and in GM_DATA/selfcheck.json, so a
second ask costs nothing until the kit changes. A kit file that git holds but the folder has lost is restored by the app itself
(`git checkout HEAD -- file`: nothing is downloaded or installed). Otherwise the step's button is replaced by one plain sentence and
the one action to take; the module name and the command go in the agent prompt (the "det" text), never a traceback.
  py -3.12 tools/GameMonitor/app/gm_selfcheck.py        prints the answer for this kit (what the app would use)

Nearest existing: gm_kit.py (reads the kit's stage table, imports it once) - it answers which stages exist, not whether each step's
files import; gm_hostjobs.py check is the machine's installed tools over ssh. The checking itself is onboard_selfcheck.py, reused here.
"""
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import gm_onboard

KIT = gm_onboard.KIT
HERE = Path(__file__).resolve().parent
FILE = Path(os.environ.get("GM_DATA") or HERE.parent / ".data") / "selfcheck.json"
LOCK = threading.Lock()
MEM = {}
RUNNING = []
LOCAL = "Main laptop"
PKG_FRESH = 30  # seconds a "package missing" answer stands: he may install it any time (a kit file's answer stands until the kit changes)
RUN_S = 120
# the app's steps (0-based) -> the autoonboard stages they run
STAGES = {0: ("project", "machine", "disc", "extract", "census", "symbols", "window"),
          1: ("estimate", "translate", "gaps", "boot", "register"), 2: ("boot",)}


def _git(*args):
    try:
        r = subprocess.run(["git", "-C", str(KIT), *args], capture_output=True, timeout=30, creationflags=0x08000000 if os.name == "nt" else 0)
        return r.stdout.decode("utf-8", "replace").strip() if r.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def key():
    """The kit's state: its commit and the newest change time of the tool folders the steps import from (a hand edit counts)."""
    newest = 0
    for d in [KIT / "tools", KIT / "tools" / "AutoOnboard", KIT / "core", KIT / "port" / "tools"] + list((KIT / "targets").glob("*/tools")) + list((KIT / "targets").glob("*/translator*")):
        try:
            with os.scandir(d) as it:
                newest = max([newest] + [e.stat().st_mtime_ns for e in it if e.name.endswith(".py") or e.is_dir()])
        except OSError:
            pass
    return "%s %s" % (_git("rev-parse", "HEAD"), newest)


def _run():
    """One self-check run: the answer {"ok", "consoles": {console: {...}}}. A run that gives no answer is a finding of its own."""
    cmd = [sys.executable, str(gm_onboard.TOOL), "--console", "all", "--selfcheck"]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=RUN_S, cwd=str(KIT), creationflags=0x08000000 if os.name == "nt" else 0)
        out, err = r.stdout.decode("utf-8", "replace"), r.stderr.decode("utf-8", "replace")
    except (OSError, subprocess.TimeoutExpired) as e:
        out, err = "", "%s: %s" % (type(e).__name__, e)
    line = next((ln for ln in reversed(out.splitlines()) if ln.startswith("SELFCHECK ")), None)
    if line:
        try:
            return json.loads(line[10:])
        except ValueError:
            pass
    why = "does not start (%s)" % ((err.strip().splitlines() or ["no answer"])[-1][:140])
    hit = {"module": "tools/AutoOnboard/autoonboard.py", "why": why, "file": "tools/AutoOnboard/autoonboard.py", "line": 0, "steps": ["every step"],
           "tracked": None, "on_disk": False}
    return {"ok": False, "consoles": {c: {"console": c, "ok": False, "kit": [hit], "packages": [], "tools": [], "dynamic": 0} for c in gm_onboard.CONS.values()}}


def _heal(res):
    """Restores the kit files git holds and the folder lost (no download, no install). The names it restored, or []."""
    if os.environ.get("GM_READONLY"):
        return []
    lost = sorted({h["tracked"] for c in res["consoles"].values() for h in c["kit"] + c["tools"] if h.get("tracked") and not h.get("on_disk")})
    for p in lost:
        if p.endswith(".py") and not p.startswith(".work/"):
            _git("checkout", "HEAD", "--", p)
    return [p for p in lost if (KIT / p).is_file()]


def compute():
    """Runs the check (and the restore, then once more) and keeps the answer for this kit state."""
    k = key()
    res = _run()
    healed = _heal(res) if not res["ok"] else []
    if healed:
        res = _run()
    res = dict(res, key=k, at=time.time(), healed=healed)
    with LOCK:
        MEM["res"] = res
    try:
        FILE.parent.mkdir(parents=True, exist_ok=True)
        FILE.write_text(json.dumps(res), encoding="utf-8")
    except OSError:
        pass
    return res


def _fresh(res, k):
    if not res or res.get("key") != k:
        return False
    pk = any(c["packages"] for c in res["consoles"].values())
    return not pk or time.time() - res["at"] < PKG_FRESH


def answer(wait=True):
    """The answer for this kit state: from memory, else from the file, else (wait) a run now, else None and a run in the background."""
    k = key()
    with LOCK:
        res = MEM.get("res")
    if not _fresh(res, k):
        try:
            res = json.loads(FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            res = None
        if _fresh(res, k):
            with LOCK:
                MEM["res"] = res
    if _fresh(res, k):
        return res
    if wait:
        return compute()
    if not RUNNING:
        RUNNING.append(1)
        threading.Thread(target=lambda: (compute(), RUNNING.clear()), daemon=True).start()
    return None


def warm():
    """When the app opens: the check runs once in the background, so the first step press finds its answer."""
    answer(wait=False)


def _mine(res, console, step):
    c = (res or {}).get("consoles", {}).get(console)
    if not c:
        return {"kit": [], "packages": [], "tools": []}
    want = set(STAGES.get(step, ()))
    pick = lambda hits: [h for h in hits if want & set(h["steps"]) or h["steps"] == ["every step"]]  # noqa: E731
    return {"kit": pick(c["kit"]) + pick(c["tools"]), "packages": pick(c["packages"]), "tools": []}


def block(game, step, wait=False):
    """None when nothing is missing for this step, else {"why": the plain sentence, "det": for the agent prompt, "kit": bool, "packages": [names]}.
    A kit problem stops the step on every machine; a missing Python package is this computer's (the other machines say theirs in their own check)."""
    if step not in STAGES:
        return None
    console = gm_onboard.CONS.get(game.get("console"))
    mine = _mine(answer(wait), console, step) if console else None
    if not mine or not (mine["kit"] or mine["packages"]):
        return None
    cmd = "py -3.12 tools/AutoOnboard/autoonboard.py --console %s --selfcheck" % console
    det = "The Game Monitor's start-up self-check (tools/GameMonitor/app/gm_selfcheck.py, kit %s) found: " % KIT
    det += "; ".join(["%s %s %s (needed by step %s; imported in %s line %s)" % ("kit module" if h.get("module") else "kit script", h.get("module") or h.get("path"),
                                                                              h.get("why", "missing"), ", ".join(h["steps"][:4]), h.get("file", "?"), h.get("line", "?"))
                      for h in mine["kit"]] + ["Python package %s (pip name %s) is not installed for %s (needed by step %s; imported in %s)" % (
                          h["module"], h["package"], sys.executable, ", ".join(h["steps"][:4]), h["file"]) for h in mine["packages"]])
    det += ". Re-run: %s. Fix the kit (restore or add the file, or fix the import), commit it; the step's button returns when this passes." % cmd
    if mine["kit"]:
        why = "The kit's files are incomplete or broken, so this step can't start. Update the kit."
    else:
        names = ", ".join(sorted({h["package"] for h in mine["packages"]}))
        why = "This computer is missing a Python package this step needs (%s). Press Set it up on the Machines page." % names
    return {"why": why, "det": det, "kit": bool(mine["kit"]), "packages": [h["package"] for h in mine["packages"]]}


def apply(game, step, e):
    """The step's eligibility tuple with the self-check's kit finding in place of a button that cannot work. Reads the cache only: the page never waits."""
    b = block(game, step) if e[0] else None
    return (False, b["why"], "selfcheck", b["det"]) if b and b["kit"] else e


def picks(game, step, ps):
    """The machines offered: this computer is turned off when a Python package the step needs is missing here."""
    b = block(game, step)
    if not b or b["kit"] or not b["packages"]:
        return ps
    return [dict(p, ok=False, why=b["why"]) if p.get("ok") and p["m"] == LOCAL else p for p in ps]


def require(game, step, machine):
    """Just before a step starts: the answer for this kit state (a run now when it changed). ValueError with the plain sentence when it would fail."""
    b = block(game, step, wait=True)
    if b and (b["kit"] or machine == LOCAL):
        raise ValueError(b["why"])


if __name__ == "__main__":
    t0 = time.time()
    r = answer()
    print(json.dumps({"ok": r["ok"], "healed": r["healed"], "seconds": round(time.time() - t0, 2),
                      "problems": {c: [h.get("module") or h.get("path") for h in x["kit"] + x["tools"] + x["packages"]] for c, x in r["consoles"].items() if not x["ok"]}}))
