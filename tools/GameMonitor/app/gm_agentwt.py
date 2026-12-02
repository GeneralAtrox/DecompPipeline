"""Game Monitor: the kit copy an automatic-run agent works in - one git worktree per game, never the app's own copy.

Each fix item starts from the app's branch (game-monitor): the worktree <kit>/.work/gm-agent/<game> on branch gm-agent/<game> is reset to
that branch's tip before each try. The agent edits and commits only there; the step's check takes the fix from there (its commit goes to
laptop2 or MAGNUS, or a check on this laptop runs that copy's tools). Only a fix whose check passes is brought into the app's branch, by
the Game Monitor (a fast-forward, else a cherry-pick); a failed or parked fix is thrown away with a reset. A fix that touches the app itself
(tools/GameMonitor/) is refused and parked, even when its check passes.
The same functions serve the game's own git repository (repo=, into=: gm_gamewt.py): <game>/.work/gm-agent/<game> on gm-agent/<game>, reset to
the game's own branch tip, brought into that branch the same way.

Nearest existing: gm_remote.sync / onboard_remote.sync (bring a checkout to a commit by a git bundle) - reused as is, now given this copy's
path; nothing in the app made or managed a second kit worktree before.
"""
import re
import shutil
import subprocess
from pathlib import Path

import gm_onboard

APP_PATH = "tools/GameMonitor/"  # the app's own files: never changed by an agent fix
GIT_S = 300


def _git(cwd, *a):
    try:
        p = subprocess.run(["git", "-C", str(cwd)] + list(a), capture_output=True, text=True, timeout=GIT_S)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise ValueError("git %s did not finish: %s" % (a[0], e)) from None
    if p.returncode:
        raise ValueError("git %s: %s" % (a[0], (p.stderr or p.stdout).strip()[:300]))
    return p.stdout.strip()


def app_branch():
    """The branch the app runs from (game-monitor); its tip is where every fix starts."""
    b = _git(gm_onboard.KIT, "rev-parse", "--abbrev-ref", "HEAD")
    if b == "HEAD":
        raise ValueError("The app's own kit copy is not on a branch, so no fix can start from it.")
    return b


def _slug(gid):
    return re.sub(r"[^A-Za-z0-9_-]+", "-", str(gid)).strip("-") or "game"


def branch(gid):
    return "gm-agent/" + _slug(gid)


def path(gid, repo=None):
    """<repo>/.work/gm-agent/<game>: in the main checkout's .work (the folder that holds the repo's .git), outside the app's own copy.
    repo: the kit (default) or the game's own repository."""
    common = Path(_git(repo or gm_onboard.KIT, "rev-parse", "--path-format=absolute", "--git-common-dir"))
    return common.parent / ".work" / "gm-agent" / _slug(gid)


def prepare(gid, repo=None, into=None):
    """The game's agent worktree reset to the tip of `into` (default: the app branch) of `repo` (default: the kit): (its path, the base
    commit). Raises ValueError."""
    src = repo or gm_onboard.KIT
    base = _git(src, "rev-parse", into or app_branch())
    wt = path(gid, repo)
    if not (wt / ".git").exists():
        wt.parent.mkdir(parents=True, exist_ok=True)
        _git(src, "worktree", "prune")
        _git(src, "worktree", "add", "--force", "-B", branch(gid), str(wt), base)
    else:
        if _git(wt, "rev-parse", "--abbrev-ref", "HEAD") != branch(gid):
            _git(wt, "checkout", "--force", "-B", branch(gid), base)
        _git(wt, "reset", "--hard", base)
        _git(wt, "clean", "-fd")  # untracked files of an earlier try go; ignored ones (builds, local config) stay
    for f in ([] if repo else gm_onboard.KIT.glob("*.local.json")):  # the machines' local settings the kit's tools read (git-ignored)
        shutil.copy2(f, wt / f.name)
    return wt, base


def commits(wt, base):
    return [c for c in _git(wt, "rev-list", "--reverse", "%s..HEAD" % base).splitlines() if c]


def refuse(wt, base, what="the kit"):
    """A plain reason this fix may not be brought in, or '': left uncommitted changes, or a change to the app's own files (kit only)."""
    if _git(wt, "status", "--porcelain", "--untracked-files=no"):
        return "the agent left changes in %s it did not commit" % what
    if what != "the kit":
        return ""
    files = _git(wt, "diff", "--name-only", base, "HEAD").splitlines() if commits(wt, base) else []
    app = [f for f in files if f.replace("\\", "/").startswith(APP_PATH)]
    return ("its fix changes the Game Monitor app itself (%s), which an agent fix may not" % ", ".join(app[:3])) if app else ""


def discard(gid, base, repo=None):
    """A failed or parked fix: the agent branch goes back to the base, its commits and edits thrown away."""
    wt = path(gid, repo)
    if (wt / ".git").exists():
        _git(wt, "reset", "--hard", base)
        _git(wt, "clean", "-fd")


def bring_in(gid, base, repo=None, into=None):
    """A fix whose check passed goes into the app's branch (or the game repo's branch `into`): a fast-forward when the branch has not
    moved, else a cherry-pick of its commits. Returns a plain note; raises ValueError (nothing changed) when it cannot."""
    wt, kit, what = path(gid, repo), repo or gm_onboard.KIT, "the game's folder" if repo else "the kit"
    into = into or app_branch()
    why = refuse(wt, base, what)
    if why:
        raise ValueError(why)
    cs = commits(wt, base)
    if not cs:
        return "The fix changed nothing in %s, so nothing was brought in there." % what
    if _git(kit, "rev-parse", "--abbrev-ref", "HEAD") != into:
        raise ValueError("%s is no longer on %s, so the fix was not brought in" % (kit, into))
    if _git(kit, "status", "--porcelain", "--untracked-files=no"):
        raise ValueError("%s has uncommitted changes, so the fix was not brought in" % kit)
    n = "%d commit%s into %s of %s" % (len(cs), "" if len(cs) == 1 else "s", into, what)
    if _git(kit, "rev-parse", "HEAD") == base:
        _git(kit, "merge", "--ff-only", branch(gid))
        return "Brought %s (fast-forward)." % n
    try:
        _git(kit, "cherry-pick", "%s..%s" % (base, cs[-1]))
    except ValueError as e:
        try:
            _git(kit, "cherry-pick", "--abort")
        except ValueError:
            pass
        raise ValueError("its commits do not apply on %s of %s any more (%s)" % (into, what, e)) from None
    return "Brought %s (cherry-picked)." % n


def kit_argv(argv, cwd, kit):
    """A check's command and folder moved from the app's kit copy to the agent worktree (kit), so the check runs the fix."""
    if not kit:
        return argv, cwd
    old, new = str(gm_onboard.KIT), str(kit)
    sw = lambda a: new + a[len(old):] if isinstance(a, str) and a.lower().startswith(old.lower()) else a
    return [sw(a) for a in argv], sw(str(cwd))
