"""Game Monitor: the second stage of a Black & White 1 unit, Make it PR-ready: its prompt, and what the branch changed outside the unit.

Nearest existing: gm_bw1_units.py (the unit list and the stage-one prompt, match it) - it knows nothing of the branch's changes or of what
the maintainer asks for beyond matching. The list comes from git in the project's folder, read only: every file changed against upstream
main that is not the unit's own source or header, with the reason the agent wrote in .work/pr-<unit>/outside.txt (one "path: reason" per
line; * is allowed in the path). A changed file with no reason is what the page shows in red.
"""
import fnmatch
import subprocess
from pathlib import Path

import gm_bw1_units as U

OWN_LINES = 2  # configure.py: the unit's own line on the build list changes when it is set to Matching


def stem(u):
    return Path(u["n"]).stem


def work(u):
    """The folder (inside the project) for this unit's pull request notes."""
    return ".work/pr-" + stem(u).lower()


def _git(*a):
    try:
        r = subprocess.run(["git", "-C", str(U.ROOT)] + list(a), capture_output=True, text=True, timeout=20)
        return r.stdout.strip() if r.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def _reasons(u):
    out = []
    try:
        text = (U.ROOT / work(u) / "outside.txt").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    for line in text.splitlines():
        p, sep, why = line.partition(":")
        if sep and p.strip() and why.strip() and not line.lstrip().startswith("#"):
            out.append((p.strip().replace("\\", "/"), why.strip()[:300]))
    return out


def outside(u):
    """{branch, base, files: [{p, n, why}], bad, listed, desc}, or None when git cannot say (not recorded yet)."""
    base = _git("merge-base", "HEAD", "origin/main")
    stat = _git("diff", "--numstat", base) if base else None
    if stat is None:
        return None
    reasons = _reasons(u)
    files = []
    for line in stat.splitlines():
        a, d, p = (line.split("\t") + ["", ""])[:3]
        if not p or (Path(p).stem == stem(u) and Path(p).suffix.lower() in (".cpp", ".c", ".h", ".hpp")):
            continue
        n = sum(int(x) for x in (a, d) if x.isdigit())
        why = next((w for pat, w in reasons or [] if fnmatch.fnmatch(p, pat)), "")
        if not why and p == "configure.py" and n <= OWN_LINES:
            why = "the unit's own line on the build list"
        files.append({"p": p, "n": n, "why": why})
    files.sort(key=lambda f: (bool(f["why"]), -f["n"]))
    return {"branch": _git("rev-parse", "--abbrev-ref", "HEAD") or "", "base": base[:8], "files": files,
            "bad": sum(not f["why"] for f in files), "listed": reasons is not None,
            "desc": (U.ROOT / work(u) / "PR_DESCRIPTION.md").is_file()}


def goal(u):
    return ("Make the branch of the Black & White 1 unit %s ready for upstream review. It already matches and must still match in every "
            "version that has it (%s) when you finish. This one task only." % (u["n"], U.vlist(u["in"])))


def how(u):
    w = work(u)
    return ("First confirm with the project's own checker that the unit matches on its branch; if it does not, stop with \"Could not fix\". "
            "Then go through the checklist at the end of CLAUDE.local.md, point by point. Where the Mac symbols show an accessor or an inline "
            "helper, call it instead of reading the field or copying its body; keep that only if every version still matches and no other unit "
            "gets worse. List every file the branch changed outside this unit (git diff --stat against upstream main): keep a change only if "
            "this unit needs it to build, link or match; revert the rest and save it as a patch in %s. Write each kept file and its reason to "
            "%s/outside.txt, one \"path: reason\" per line: the Black & White 1 page shows the user every changed file that has none. Write the "
            "pull request description to %s/PR_DESCRIPTION.md in the form CLAUDE.local.md gives. Last, give a fresh reviewer agent only the "
            "diff and CLAUDE.local.md; fix what it lists and ask again, at most three rounds. Build and compare on MAGNUS, in the workspace the "
            "project's LOCATIONS.md records; never on the user's laptop." % (w, w, w))


GUARD = " Change nothing that alters the compiled code unless a checklist point asks for it."
REPORT = ("start with Fixed, Could not fix, or Needs from the user: <plain ask>. Then the branch and the files you changed; per version, the "
          "checker's own result; each checklist point, pass or fail; each change kept outside the unit, with its reason; what you reverted and "
          "where the patch is; the reviewer agent's last verdict; names you invented and guesses (they go in the pull request description); one "
          "plain sentence starting \"Try this:\" (normally: press Check it on the Black & White 1 page); anything you noticed but left alone.")
