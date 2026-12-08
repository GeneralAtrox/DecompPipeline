"""AutoOnboard: whether a press may leave out its machine stage. Before 2026-12-07 every press ran "machine" first (the review: it ran
on every press, 27 games x every Raw C slice). It checks this checkout's config.local.json, the Ghidra language and ninja: none of them
changes unless the config or the checkout does, so an ok verdict made here after both is still true.

Nearest existing: autoonboard.plan (which stages a press runs from the verdicts) - this is one more rule of the same kind.
"""
import pathlib
import time

import onboard_stages as S


def machine_current(v, done):
    """True when the machine stage's ok verdict was made here, after this checkout's config.local.json and its git HEAD last changed:
    nothing it checks can differ, so a press does not run it again (the review, 2026-12-07: it ran on every press)."""
    if not v or v.get("status") not in done or v.get("machine") != S.machine():
        return False
    try:
        made = time.mktime(time.strptime(v["at"][:19], "%Y-%m-%d %H:%M:%S"))
        git = S.TOOL / ".git"
        if git.is_file():  # a worktree: its own git folder
            git = pathlib.Path(git.read_text(encoding="utf-8").split("gitdir:", 1)[1].strip())
        marks = [S.TOOL / "config.local.json", git / "index", git / "HEAD"]  # the index changes at every checkout of another commit
        return git.is_dir() and all(not p.exists() or p.stat().st_mtime < made for p in marks)
    except (KeyError, ValueError, TypeError, IndexError, OSError):
        return False
