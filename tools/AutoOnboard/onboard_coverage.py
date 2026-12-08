"""Translator coverage only (autoonboard.py --coverage): a run that exists to measure the translator over many games, not to boot one.
The user, 2026-12-03: "It doesn't need to boot, we are aiming for translator quality via quantity and exposure." "This is about coverage."

Such a run keeps what raw C needs (project, machine, disc, extract, census, symbols, translate with its judge, gaps: GAPS.md is the
same per-function grouping tools/batch_summary.py reads) and leaves out every stage that exists only to boot or play the game:
  window    the empty Phangrade game window for the launcher's Start Game.bat (a local build of the shell): nothing reads it for C.
  boot      the headless boot of the translated C on the console's kit (a port build, its judge pass in port form, frames): it
            reads the translate stage's results and writes none that translate or gaps read.
  register  the launcher catalogue's entry (Base/data/catalogue.json): play only.
  estimate  a seeded sample translated to forecast hours: the whole scope is translated anyway.
And on the Dreamcast the translate stage's boot pre-warm (onboard_dc_prewarm.py: judging finished harnesses in port form only so
the boot stage's own judge finds them warm) is turned off, since no boot follows.

A stage left out gets a verdict of status not-applicable with "coverage": true and the reason, so everything that reads the
verdicts (gm_rawc.state_from, gm_onboard, batch_summary) sees it as not needed rather than not done. A later run without
--coverage moves those verdicts to history/ first (forget), so a game taken off coverage boots as before.

Nearest existing: onboard_window.py ASIDE (a stage that stops nothing after it) - that keeps the stage and only changes what
its failure means; this leaves stages out of the run and says why in their verdicts.
"""
import json
import time

SKIP = {
    "window": "Translator coverage only: the empty game window is for playing it from the launcher.",
    "boot": "Translator coverage only: the boot test is for playing it; the translator's results are complete without it.",
    "register": "Translator coverage only: the launcher entry is for playing it.",
    "estimate": "Translator coverage only: the whole game is translated, so no sample estimate is made.",
}


def keep(names):
    """`names` without the stages a coverage run leaves out."""
    return [n for n in names if n not in SKIP]


def left_out(names):
    return [n for n in names if n in SKIP]


def mark(project, names, verdict, save, ctx):
    """Writes the not-applicable verdict of each stage of `names` a coverage run leaves out. Returns their names."""
    out = left_out(names)
    for n in out:
        save(project, verdict(ctx, n, "not-applicable", SKIP[n], coverage=True))
    return out


def forget(project, verdicts, state_dir):
    """A run without --coverage: the verdicts a coverage run wrote are moved to history/ and taken out of `verdicts`, so those
    stages run again. Returns the names moved."""
    moved = []
    for n, v in list(verdicts.items()):
        if isinstance(v, dict) and v.get("coverage") is True:
            f = state_dir(project) / f"{n}.json"
            kept = f.parent / "history"
            kept.mkdir(exist_ok=True)
            try:
                f.replace(kept / f"{n}-coverage-{time.strftime('%Y%m%d-%H%M%S')}.json")
            except OSError:
                pass
            verdicts.pop(n, None)
            moved.append(n)
    return moved


def is_coverage(project):
    """True when this game's last run was a coverage run (a coverage verdict is on disk)."""
    from pathlib import Path
    d = Path(project) / ".work" / "onboard"
    for n in SKIP:
        try:
            if json.loads((d / f"{n}.json").read_text(encoding="utf-8")).get("coverage") is True:
                return True
        except (OSError, ValueError, AttributeError):
            continue
    return False
