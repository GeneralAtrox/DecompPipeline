"""Game Monitor: what the onboarding tool's own stage table says (adapter kind per console, the order a console runs its stages in).

Nearest existing: tools/AutoOnboard/onboard_stages.py - that IS the table; this file only imports it and answers the questions steps 2 and 3 ask.
Nothing here runs a stage. Import takes about 0.4 s and is done once.
"""
import functools
import json
import sys
from pathlib import Path

import gm_onboard

KIT = gm_onboard.KIT


@functools.lru_cache(maxsize=1)
def _stages():
    sys.path[:0] = [str(KIT / "tools" / "AutoOnboard"), str(KIT / "tools")]
    import onboard_stages
    return onboard_stages


def adapter(console_key, stage):
    """(kind, reason): kind 'built', 'not-built', 'not-applicable', or 'unknown' when the kit's table cannot be read."""
    try:
        a = _stages().BY_NAME[stage].adapters.get(console_key)
    except Exception as e:  # a kit that does not import is reported, not guessed at
        return "unknown", "the kit's stage table could not be read (%s)" % str(e)[:80]
    if a is None:
        return "not-built", "the tool has no %s step for this console" % stage
    return a.kind, getattr(a, "reason", "") or ""


def order(console_key):
    try:
        S = _stages()
        return S.ordered(S.NAMES[:-1], console_key)
    except Exception:
        return []


def needs_met(game, stage):
    """(ok, plain reason): the stages the tool itself says `stage` needs (onboard_stages: translate and boot need the census) have an ok
    verdict in the game's .work/onboard. A game set up by hand has none, so the tool cannot continue it."""
    try:
        need = _stages().BY_NAME[stage].needs
    except Exception:
        return False, "The app could not read what the kit can do, so it cannot start this."
    got = {x["stage"]: x["status"] for x in gm_onboard.read_stages(game, list(need), {})}
    bad = [n for n in need if got.get(n) not in ("ok", "not-applicable")]
    if not bad:
        return True, ""
    onb = Path(game["dir"]) / ".work" / "onboard"
    if not (onb.is_dir() and any(p.name != "translate_history.tsv" for p in onb.iterdir())):  # the translate history alone is not onboarding
        return False, "This game was set up by hand, so the app cannot continue it from onboarding yet."
    return False, "Step 1 (Onboard) has not finished for this game, so there is nothing to continue from."


def needs_det(game, stage):
    """The agents' version of needs_met's reason: which verdict files are missing."""
    try:
        need = list(_stages().BY_NAME[stage].needs)
    except Exception as e:
        return "tools/AutoOnboard/onboard_stages.py did not import: %s" % str(e)[:120]
    return "%s needs a finished %s verdict in %s" % (stage, ", ".join(need), Path(game["dir"]) / ".work" / "onboard")


def verdict(game, stage):
    """The status word of one stage's verdict file (ok, error, partial, stale, ...), or None when there is none."""
    r = gm_onboard.read_stages(game, [stage], {})[0]
    return None if r["status"] == "none" else r["status"]


def numbers(game, stage):
    """The 'numbers' of one stage's verdict file ({} when absent) and the file's own message."""
    try:
        v = json.loads((Path(game["dir"]) / ".work" / "onboard" / (stage + ".json")).read_text(encoding="utf-8"))
        return v.get("numbers") or {}, v.get("message", "")
    except (OSError, ValueError):
        return {}, ""
