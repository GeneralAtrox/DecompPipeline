"""The kit's tool folders for one console, put on sys.path once at the start of an autoonboard.py run.

A stage that imports a kit tool inside a function used to rely on an earlier stage having called onboard_stages.import_tools. Run
alone (`--only boot`) nothing had, and the Dreamcast boot stopped minutes in with "No module named 'gdrom'" (2026-12-07). Now
autoonboard.py calls install() before any stage, so every stage has the same folders whether it runs in the sequence or alone, and
onboard_selfcheck.py resolves imports against exactly this list. The per-stage import_tools calls stay and do nothing new.

Nearest existing: onboard_stages.import_tools - it adds three folders when a stage chooses to call it; this is the one list, applied
at the start of every run (and read by the self-check), and it adds port/tools and the target's translator folders (xbx86, sh4translate) too.
"""
import pathlib
import sys


def dirs(tool, target):
    """The existing tool folders for this target (a translator target name such as dreamcast_sh4), in search order."""
    tool = pathlib.Path(tool)
    want = [tool, tool / "tools", tool / "targets" / target / "tools", tool / "targets" / target / "translator", tool / "targets" / target / "translator" / "tools",
            tool / "port" / "tools"]
    return [p for p in want if p.is_dir()]


def install(tool, target):
    """Appends the folders not on sys.path yet (appended, so nothing already found is shadowed). Returns the ones it added."""
    have = {str(pathlib.Path(p).resolve()) for p in sys.path if p}
    added = []
    for p in dirs(tool, target):
        if str(p.resolve()) not in have:
            sys.path.append(str(p))
            added.append(str(p))
    return added
