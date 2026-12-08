"""Game Monitor: the kit commit a server's queue runs on is pinned when he presses Start the queue. Every launch of that queue run (Onboard,
each Raw C pass, a requeue after a cut) sends that commit to the server, not this checkout's newest one, until the queue empties or he
presses Start the queue again (that press pins the commit of that moment).

On 2026-12-04 a commit to the batch's branch at 21:18 (config.json, part of the judge stamp) reached the server with the next launch, so the
Raw C passes already running saw the stamp move and eight games stopped with JudgeChanged. The guard worked (no mixed verdicts), but the
run was lost; with the pin the running games never see a change.

The commit is sent by onboard_remote.sync(pin=(commit, ref)): a git bundle needs a ref, so a ref names it here while the
queue holds it (removed by unpin()). It is a branch name (refs/heads/gm-pin/...), because a server with no checkout yet gets the kit by
git clone from the bundle, which takes branches and tags only.

Nearest existing: onboard_remote.sync (brings the server's checkout to this checkout's HEAD) - it had no way to send another commit;
gm_agentwt.kit_argv (an agent's fix worktree as the kit for one check) - a whole second checkout per pin, for one run, not a queue.
"""
import subprocess

import gm_onboard

NOWIN = 0x08000000


def _git(*a):
    r = subprocess.run(["git", "-C", str(gm_onboard.KIT), *a], capture_output=True, text=True, timeout=60, creationflags=NOWIN)
    if r.returncode:
        raise ValueError("git %s: %s" % (a[0], (r.stderr or r.stdout).strip()[-200:]))
    return r.stdout.strip()


def ref(sha):
    return "refs/heads/gm-pin/" + sha[:12]


def pin_now():
    """The commit this app's kit checkout is at now (his Start the queue)."""
    return _git("rev-parse", "HEAD")


def pin_for(machine, gid):
    """(commit, ref) for a launch of this game when it is on that machine's started queue with a pinned kit, else None."""
    q = __import__("gm_srvqueue").load(machine)
    sha = q.get("kit")
    if not sha or not any(i["gid"] == gid for i in q["items"]):
        return None
    _git("cat-file", "-e", sha + "^{commit}")  # ValueError: the pinned commit is gone here (the launch says so, nothing is sent)
    _git("update-ref", ref(sha), sha)
    return sha, ref(sha)


def unpin(sha):
    """The queue emptied (or was started again): its ref goes."""
    if sha:
        try:
            _git("update-ref", "-d", ref(sha))
        except ValueError:
            pass
