"""Game Monitor: step 3 (Boot to main menu): the one real check the kit has without a window (the headless boot). "Start the game" (his own,
visible game through Start Game.bat) is gm_visible.py.

Nearest existing: tools/AutoOnboard/autoonboard.py --only boot and `prove` - the boot stage builds the translator's C and runs it headless on a build box
(no window, nobody plays), and prove's launcher check runs Start Game.bat hidden and headless (MAIN_LAPTOP_OK). This file builds the headless boot
command (--only boot) and reads .work/onboard/boot.json and prove.json.
"""
import json
import sys
from pathlib import Path

import gm_jobs
import gm_kit
import gm_onboard

LABEL = "Check that it boots (no window)"
LIMIT = 2900 * 2
SAYS = {"boot": "builds the translated game and runs it for a few seconds, headless"}
AGAIN = ("It builds the translated game again and runs it headless for a few seconds; nothing is deleted. "
         "It marks the later stages (the launcher entry, and on Saturn, GameCube and Xbox 360 also the translate pass) as out of date.")
def eligibility(game, disc=None):
    """(ok, plain reason, job, details for agents) for the headless boot check."""
    if not game.get("dir"):
        return False, "This game has no folder on the main laptop yet.", "find", ""
    key = gm_onboard.CONS.get(game["console"])
    if not key:
        return False, "The app has no boot check for %s games yet." % game["console"], "console", "autoonboard.py has no --console for %s." % game["console"]
    o = gm_jobs.off(game, 2)
    if o:
        return False, o[0], o[1], o[2]
    det, game = gm_jobs.details(game, 2), gm_jobs.game_for(game, 2)  # Dragon Force and Saturn Bomberman: the tool's project is their .work/auto (run on MAGNUS)
    kind, kw = gm_kit.adapter(key, "boot")
    if kind != "built":
        return False, "The app has no boot check for %s games yet." % game["console"], "console", "autoonboard.py boot stage: %s %s" % (kind, kw)
    ok, why = gm_kit.needs_met(game, "boot")
    if not ok:
        return False, why, None, gm_kit.needs_det(game, "boot") + "; autoonboard.py --only boot cannot continue a game without it."
    o = gm_kit.order(key)
    if o and o.index("boot") < o.index("translate") and gm_kit.verdict(game, "translate") in ("ok", "partial"):
        return (False, "On %s games this check would mark the translate result as out of date, so it is off." % game["console"], "boot-order",
                "onboard_stages orders boot before translate on %s; --only boot makes translate, estimate and gaps stale (autoonboard.py drop_from)." % game["console"])
    return True, "", None, det


def command(game, machine, remote_project=None, disc=None):
    con = gm_onboard.CONS.get(game["console"])
    if not con:
        raise ValueError("The kit's onboarding tool cannot do %s games." % game["console"])
    argv = [sys.executable, str(gm_onboard.TOOL), "--project", game["dir"], "--console", con, "--name", game["name"], "--only", "boot"]
    return gm_onboard.where_to_run(argv, machine, remote_project)


def picks(game, disc=None):
    return gm_jobs.picks(game, 2, gm_onboard.picks(game, None, command) if not gm_jobs.machines(game, 2) else [])


def verdicts(game, since=0):
    return gm_onboard.read_stages(game, ["boot"], SAYS, since)


def state_from(stages):
    """failed when the headless boot failed; part when it booted (the main menu is his to confirm); None when it did not run."""
    s = stages[0]["status"] if stages else "none"
    return "failed" if s == "error" else "part" if s in ("ok", "partial") else None


def facts(game):
    """What the last headless boot and the proof recorded, as plain rows [(label, value)]; empty when nothing ran."""
    out = []
    n, _ = gm_kit.numbers(game, "boot")
    if n:
        out += [("Built", "yes" if n.get("built") else "no"), ("Screens drawn (vertical blanks)", n.get("vertical blanks", "not recorded yet")),
                ("Ended by", n.get("ended by", "not recorded yet"))]
    try:
        d = json.loads((Path(game["dir"]) / ".work" / "onboard" / "prove.json").read_text(encoding="utf-8"))
        out.append(("Proof checks", ", ".join("%s: %s" % (k, "ok" if v.get("ok") else "not ok") for k, v in (d.get("checks") or {}).items()) or "none recorded"))
    except (OSError, ValueError, AttributeError):
        pass
    return out
