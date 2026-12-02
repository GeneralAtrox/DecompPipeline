"""Game Monitor: the game's own copy an automatic-run agent works in, beside its kit copy (gm_agentwt.py).

A boot fix may change the game's own code (its port glue, game.json, must_work.txt). The agent never changes the game's folder: it works in
a git worktree of the game's repository, <game>/.work/gm-agent/<game> on branch gm-agent/<game>, reset to the game's current branch tip
before each try. The boot check runs on laptop2 or MAGNUS (autoonboard.py --host): the copy's commit is sent to that machine's game
checkout first (a git bundle), so the build there is the fix. Only a fix whose one check passes is brought into the game's own branch,
together with its kit part; a clash undoes both and the item is parked. A game folder that is not a git repository, or whose boot check
runs on another project (Saturn's .work/auto), gets no copy: the agent may then change only the kit.

Nearest existing: gm_agentwt.py (the kit's fix worktree) - reused as is with repo= and into=, nothing copied; onboard_remote.sync (a git
bundle to a remote checkout) - written for the kit checkout (it clones when missing and seeds config.local.json), so the game's checkout
gets the two short steps below instead, through gm_remote.ssh and onboard_remote._scp.
"""
import os
import posixpath
import sys
from pathlib import Path

import gm_agentwt
import gm_jobs
import gm_onboard
import gm_remote

HEAD = r'''
import json, os, subprocess, sys
P = json.loads(PARAMS)
def git(*a):
    return subprocess.run(["git", "-C", P["project"], *a], capture_output=True, text=True, timeout=120)
r = git("rev-parse", "--show-toplevel")
if r.returncode or os.path.normcase(os.path.abspath(r.stdout.strip())) != os.path.normcase(os.path.abspath(P["project"])):
    print("GM-REMOTE " + json.dumps({"error": "%s is not a git checkout of the game there" % P["project"]})); sys.exit(0)
d = git("status", "--porcelain", "--untracked-files=no")
os.makedirs(os.path.join(P["project"], ".work", "gm-agent"), exist_ok=True)
print("GM-REMOTE " + json.dumps({"head": git("rev-parse", "HEAD").stdout.strip(), "dirty": bool(d.returncode or d.stdout.strip())}))
'''

MOVE = r'''
import json, os, subprocess
P = json.loads(PARAMS)
def git(*a):
    r = subprocess.run(["git", "-C", P["project"], *a], capture_output=True, text=True, timeout=600)
    if r.returncode:
        raise RuntimeError("git " + a[0] + ": " + (r.stderr or r.stdout).strip()[-300:])
    return r.stdout.strip()
res = {}
try:
    if P["bundle"]:
        git("fetch", P["bundle"], P["ref"])
    git("checkout", "--detach", P["sha"])
    res["head"] = git("rev-parse", "HEAD")
except Exception as e:
    res["error"] = str(e)
finally:
    if P["bundle"]:
        try:
            os.remove(P["bundle"])
        except OSError:
            pass
print("GM-REMOTE " + json.dumps(res))
'''


def repo_of(game):
    """(the game's repository folder, its current branch) or (None, plain reason it gets no copy)."""
    d = game.get("dir")
    if not d or not Path(d).is_dir():
        return None, "the game has no folder on this laptop"
    if gm_jobs.game_for(game, 2)["dir"] != d:
        return None, "its boot check runs on another project (%s), not on the game's folder" % gm_jobs.game_for(game, 2)["dir"]
    try:
        top = gm_agentwt._git(d, "rev-parse", "--show-toplevel")
        b = gm_agentwt._git(d, "rev-parse", "--abbrev-ref", "HEAD")
    except ValueError:
        return None, "the game's folder is not a git repository"
    if os.path.normcase(os.path.abspath(top)) != os.path.normcase(os.path.abspath(d)):
        return None, "the game's folder is inside another repository (%s)" % top
    if b == "HEAD":
        return None, "the game's folder is not on a branch"
    return d, b


def prepare(game):
    """{"wt", "base", "repo", "into"} for this try, or {"why": plain reason there is no game copy}. Raises ValueError when git fails."""
    repo, into = repo_of(game)
    if not repo:
        return {"why": into}
    wt, base = gm_agentwt.prepare(game["id"], repo, into)
    return {"wt": str(wt), "base": base, "repo": repo, "into": into}


def commits(g):
    return gm_agentwt.commits(g["wt"], g["base"]) if g and g.get("wt") else []


def refuse(g):
    """Why the game part of a fix may not go on, or '': edits left uncommitted in the copy, or the game's own folder moved under the agent."""
    if not g or not g.get("wt"):
        return ""
    why = gm_agentwt.refuse(g["wt"], g["base"], "the game's copy")
    if not why and gm_agentwt._git(g["repo"], "rev-list", "-1", "--grep=^Boot:", "%s..HEAD" % g["base"]):  # the playbook's commit title
        why = "the agent committed straight into the game's own folder (%s); those commits were left there for you" % g["repo"]
    return why


def discard(game, g):
    if g and g.get("wt"):
        gm_agentwt.discard(game["id"], g["base"], g["repo"])


def send(machine, g, remote_project):
    """The copy's commit to the game's checkout on machine (the boot check builds from there). Returns a plain note; raises ValueError."""
    if not commits(g):
        return ""
    host, sha = gm_remote.HOSTS[machine], gm_agentwt._git(g["wt"], "rev-parse", "HEAD")
    proj = remote_project.replace("\\", "/").rstrip("/")
    r = gm_remote.ssh(host, HEAD, {"project": proj}, 120)
    if "_fail" in r or r.get("error"):
        raise ValueError(r.get("_fail") or r["error"])
    if r["dirty"]:
        raise ValueError("the game's checkout on %s (%s) has uncommitted changes, so the fix was not sent there" % (machine, proj))
    have = r["head"] and _has(g["wt"], r["head"])
    bundle = None
    if not (have and _ancestor(g["wt"], sha, r["head"])):
        sys.path.insert(0, str(gm_onboard.KIT / "tools" / "AutoOnboard"))
        import onboard_remote
        local = Path(g["wt"]).parent / ("send-%s.bundle" % sha[:12])
        try:
            gm_agentwt._git(g["wt"], "bundle", "create", str(local), gm_agentwt.branch(Path(g["wt"]).name), *(["^" + r["head"]] if have else []))
            err = onboard_remote._scp(host, [local], proj + "/.work/gm-agent/", 900)
        finally:
            local.unlink(missing_ok=True)
        if err:
            raise ValueError(err)
        bundle = posixpath.join(proj, ".work", "gm-agent", local.name)
    m = gm_remote.ssh(host, MOVE, {"project": proj, "bundle": bundle, "ref": "refs/heads/" + gm_agentwt.branch(Path(g["wt"]).name), "sha": sha}, 700)
    if "_fail" in m or m.get("error"):
        raise ValueError("the game's checkout on %s could not take the fix: %s" % (machine, m.get("_fail") or m["error"]))
    return "the game's fix %s sent to %s" % (sha[:12], proj)


def _has(wt, sha):
    try:
        gm_agentwt._git(wt, "cat-file", "-e", sha + "^{commit}")
        return True
    except ValueError:
        return False


def _ancestor(wt, a, b):
    try:
        gm_agentwt._git(wt, "merge-base", "--is-ancestor", a, b)
        return True
    except ValueError:
        return False


def bring_in_both(game, kit_base, g):
    """A fix whose check passed: its kit part into the app's branch and its game part into the game's branch, both or neither.
    Returns a plain note; raises ValueError (nothing kept) when either cannot be brought in."""
    why = refuse(g)
    if why:
        raise ValueError(why)
    kit_head = gm_agentwt._git(gm_onboard.KIT, "rev-parse", "HEAD")
    note = gm_agentwt.bring_in(game["id"], kit_base) if kit_base else ""
    if g and g.get("wt"):
        try:
            note += " " + gm_agentwt.bring_in(game["id"], g["base"], g["repo"], g["into"])
        except ValueError:
            if gm_agentwt._git(gm_onboard.KIT, "rev-parse", "HEAD") != kit_head:
                gm_agentwt._git(gm_onboard.KIT, "reset", "--hard", kit_head)  # the kit part we just brought in goes back out
            raise
    return note.strip()
