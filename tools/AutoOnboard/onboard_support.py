"""How far the kit supports each console's route: tools/AutoOnboard/support.json, read here for the Game Monitor's steps and tools/route_check.py.

A stage that stopped is one of two things: a fault (something is wrong in this game's run or in the tools, and the Fix prompt stays) or the edge
of what the kit supports on that console (kit work that no fix in the game's own project can do: no Fix prompt). An edge is either a stage the
kit's own stage table has not built for the console (onboard_stages adapter kind 'not-built') or a row of support.json whose 'when' matches the
stage verdict's numbers. Nothing here runs a stage.

Nearest existing: onboard_stages.py adapters - they say which stages are built per console, not where a built stage stops short.
"""
import functools
import json
import pathlib

HERE = pathlib.Path(__file__).resolve().parent
RECORD = HERE / "support.json"
NAMES = {"dreamcast": "Dreamcast", "saturn": "Saturn", "gamecube": "GameCube", "xbox360": "Xbox 360", "xbox": "Xbox"}


@functools.lru_cache(maxsize=4)
def _load(stamp):
    return json.loads(RECORD.read_text(encoding="utf-8"))


def record():
    try:
        return _load(RECORD.stat().st_mtime)
    except (OSError, ValueError):
        return {}


def console(con):
    return record().get(con) or {}


def up_to(con):
    """The plain line: how far the kit's route goes on this console today."""
    return console(con).get("up_to", "")


def _matches(when, numbers):
    return bool(when) and all(numbers.get(k) == v for k, v in when.items())


def edge(con, stage, verdict):
    """The edge row ({id, gap, card, ...}) when a stopped stage's verdict is the kit's known limit on this console, else None.
    verdict: the stage's verdict dict (status, numbers) as the tool wrote it in .work/onboard/<stage>.json."""
    if not verdict or verdict.get("status") not in ("error", "partial"):
        return None
    n = verdict.get("numbers") or {}
    return next((dict(e) for e in console(con).get("edges", []) if e.get("step") == stage and _matches(e.get("when"), n)), None)


def not_built(con, stage):
    """An edge row for a stage the kit's own stage table has not built for this console, else None."""
    try:
        import onboard_stages
        a = onboard_stages.BY_NAME[stage].adapters.get(con)
    except Exception:  # noqa: BLE001 (a kit that does not import is not an edge: the caller reports it as it is)
        return None
    if a is None or a.kind == "not-built":
        return {"id": "%s-%s-not-built" % (con, stage), "step": stage, "gap": "the kit has no %s stage for %s games yet" % (stage, NAMES.get(con, con)), "card": ""}
    return None


def plain(con, e):
    """The sentence the step shows for an edge: never a Fix prompt."""
    return "Not supported yet on %s: %s. This is kit work, not something to fix in your project." % (NAMES.get(con, con), e["gap"])
