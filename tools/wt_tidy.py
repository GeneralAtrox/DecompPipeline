"""wt_tidy.py: keep worktrees and local branches from piling up, without blocking work.

Two uses:
  py -3.12 tools/wt_tidy.py [--base REF] [--days 14]        dry-run report of merged/stale worktrees
  py -3.12 tools/wt_tidy.py --apply [--base REF]            prune missing entries and remove clean, already-merged worktrees
  py -3.12 tools/wt_tidy.py hook                            Claude Code PreToolUse hook (warn-only; never blocks)

The user's workflow is trunk-first (CLAUDE.md): commit straight to the active main branch, fix forward or revert.
The hook only reminds an agent when it runs git worktree add / checkout -b / switch -c / branch <new>, and never
refuses a command. --apply only removes worktrees that are clean, unlocked, non-protected, and already merged.

Nearest existing: tools/jobreg.py - watches heavy commands via PreToolUse; this watches stray branch/worktree
creation and tidies merged worktrees.
"""
import json
import os
import pathlib
import re
import subprocess
import sys
import time

PROTECTED = {"main", "master", "join4", "game-monitor", "public"}
SOFT_CAP = 10

_WT_ADD = re.compile(r"\bgit\b[^\n;|&]*\bworktree\s+add\b")
_BR_NEW = re.compile(r"\bgit\b[^\n;|&]*\b(?:checkout\s+-[bB]|switch\s+-[cC])\b")
_BR_CMD = re.compile(r"\bgit\b[^\n;|&]*\bbranch\s+(?!-[dDaAlrmMv]|--(?:delete|list|all|remotes|merged|no-merged|show-current|contains|move|copy|unset-upstream|set-upstream))(?!--?h)(?P<name>[A-Za-z0-9._/-]+)")
_TMP_DEL = re.compile(r"(?:\brm\b|\brmdir\b|\bRemove-Item\b|\bdel\b|\brd\b)[^\n;|&]*\.work[/\\]tmp\b", re.IGNORECASE)


def _git(cwd, *args, timeout=15):
    try:
        r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout
    except (OSError, subprocess.TimeoutExpired):
        return 1, ""


def _parse_worktrees(root):
    rc, out = _git(root, "worktree", "list", "--porcelain")
    if rc != 0:
        return []
    wts, cur = [], {}
    for ln in out.splitlines() + [""]:
        if not ln.strip():
            if cur.get("path"):
                wts.append(cur)
            cur = {}
            continue
        k, _, v = ln.partition(" ")
        if k == "worktree":
            cur["path"] = v.strip()
        elif k == "branch":
            cur["branch"] = v.strip().removeprefix("refs/heads/")
        elif k in ("locked", "prunable", "detached", "bare"):
            cur[k] = v.strip() or True
    return wts


def _default_base(root):
    for ref in ("join4", "main", "master", "HEAD"):
        rc, _ = _git(root, "rev-parse", "--verify", "-q", ref)
        if rc == 0:
            return ref
    return "HEAD"


def _is_merged(root, branch, base):
    rc, _ = _git(root, "merge-base", "--is-ancestor", branch, base)
    return rc == 0


def _is_clean(path):
    rc, out = _git(path, "status", "--porcelain")
    return rc == 0 and not out.strip()


def _age_days(path):
    p = pathlib.Path(path)
    if not p.exists():
        return None
    try:
        mt = p.stat().st_mtime
        git_file = p / ".git"
        if git_file.exists():
            mt = max(mt, git_file.stat().st_mtime)
        return (time.time() - mt) / 86400.0
    except OSError:
        return None


def inspect(root, base=None, days=14):
    root = pathlib.Path(root).resolve()
    base = base or _default_base(root)
    wts = _parse_worktrees(root)
    if not wts:
        return {"base": base, "total": 0, "merged_clean": [], "prunable": [], "stale": []}
    main_path = os.path.normcase(os.path.realpath(wts[0]["path"]))
    cur_path = os.path.normcase(os.path.realpath(str(root)))
    merged_clean, prunable, stale = [], [], []
    for wt in wts[1:]:
        p = wt["path"]
        norm = os.path.normcase(os.path.realpath(p))
        br = wt.get("branch")
        if wt.get("prunable") or not pathlib.Path(p).exists():
            prunable.append(wt)
            continue
        if wt.get("locked") or norm in (main_path, cur_path):
            continue
        if br and br not in PROTECTED and _is_merged(root, br, base) and _is_clean(p):
            merged_clean.append(wt)
            continue
        age = _age_days(p)
        if age is not None and age >= days and br not in PROTECTED:
            stale.append(dict(wt, age_days=round(age, 1)))
    return {"base": base, "total": len(wts), "merged_clean": merged_clean, "prunable": prunable, "stale": stale}


def summary(root):
    """One-line advisory for merge_check.py when merged/prunable worktrees are sitting around (never refuses)."""
    info = inspect(root)
    n_mc, n_pr, total = len(info["merged_clean"]), len(info["prunable"]), info["total"]
    if not n_mc and not n_pr and total <= SOFT_CAP:
        return ""
    bits = [f"{total} worktree(s)"]
    if n_mc:
        bits.append(f"{n_mc} clean & already merged into {info['base']}")
    if n_pr:
        bits.append(f"{n_pr} prunable")
    return "wt_tidy: " + ", ".join(bits) + " — run  py -3.12 tools/wt_tidy.py --apply  when convenient"


def _cmd_hook():
    try:
        payload = json.loads(sys.stdin.read() or "{}")
        cmd = (payload.get("tool_input") or {}).get("command") or ""
        if not cmd:
            return 0
        creating_wt = bool(_WT_ADD.search(cmd))
        creating_br = bool(_BR_NEW.search(cmd) or _BR_CMD.search(cmd))
        deleting_tmp = bool(_TMP_DEL.search(cmd))
        if not (creating_wt or creating_br or deleting_tmp):
            return 0
        msgs = []
        if deleting_tmp:
            msgs.append("Sandbox note (warn-only): `.work/tmp` is shared across agents — do not delete it; remove only your own subdirectory.")
        if creating_wt or creating_br:
            cwd = payload.get("cwd") or os.getcwd()
            n = len(_parse_worktrees(cwd))
            m = (
                "Git workflow note (warn-only): commit straight to the active main branch (fix forward or revert) "
                "instead of creating branches/worktrees for normal work. Only use a temporary worktree in .work/<name> "
                "when two agents edit the same repo concurrently, and remove it + delete its branch immediately once landed."
            )
            if n > SOFT_CAP:
                m += f" ({n} worktrees currently exist; run `py -3.12 tools/wt_tidy.py` to see what can be cleaned up.)"
            msgs.append(m)
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": " ".join(msgs)}}))
    except Exception:  # never block or slow down a command if the hook hits an error
        pass
    return 0


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=".", help="repository path (default: current directory)")
    ap.add_argument("--base", default="", help="trunk ref to check merges against (default: join4/main/master/HEAD)")
    ap.add_argument("--days", type=int, default=14, help="age threshold in days for stale report (default: 14)")
    ap.add_argument("--apply", action="store_true", help="prune missing entries and remove clean, already-merged worktrees")
    a = ap.parse_args(argv)
    root = pathlib.Path(a.root).resolve()
    info = inspect(root, a.base or None, a.days)
    print(f"Worktrees: {info['total']} (base: {info['base']})")
    if info["prunable"]:
        print(f"  Prunable ({len(info['prunable'])}):")
        for wt in info["prunable"]:
            print(f"    {wt['path']} [{wt.get('branch') or 'detached'}]")
    if info["merged_clean"]:
        print(f"  Clean & already merged into {info['base']} ({len(info['merged_clean'])}):")
        for wt in info["merged_clean"]:
            print(f"    {wt['path']} [{wt['branch']}]")
    if info["stale"]:
        print(f"  Untouched >= {a.days}d (review only, not auto-removed) ({len(info['stale'])}):")
        for wt in info["stale"]:
            print(f"    {wt['path']} [{wt.get('branch') or 'detached'}] ({wt['age_days']}d)")
    if not a.apply:
        if info["prunable"] or info["merged_clean"]:
            print("Dry run. Re-run with --apply to prune and remove the clean, already-merged worktrees above.")
        else:
            print("Nothing safe to auto-remove.")
        return 0
    if info["prunable"]:
        _git(root, "worktree", "prune")
    removed = 0
    for wt in info["merged_clean"]:
        rc, _ = _git(root, "worktree", "remove", wt["path"])
        if rc == 0:
            removed += 1
            if wt.get("branch"):
                _git(root, "branch", "-d", wt["branch"])
        else:
            print(f"  Skipped (could not remove): {wt['path']}")
    print(f"Applied: removed {removed} clean merged worktree(s), pruned stale metadata.")
    return 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["hook"]:
        sys.exit(_cmd_hook())
    sys.exit(main())
