"""sizes.py: the files over the 800-line hard cap (soft target 400, AGENTS.md "Layout"), and the ratchet that keeps it from drifting.

The cap counts the kinds an agent reads whole (.py .java .c .h .html .md); data and proof json are exempt, and so is
vendored code (any path through a third_party/ folder, e.g. port/imgtool's stb headers: not ours to split). 400 lines
is the soft target (advisory only so cohesive modules do not get artificially fractured); 800 lines is the hard cap.
tools/merge_allow.txt lists each file over the hard cap ("size" lines) with its line count, and tools/merge_check.py
refuses a merge when a file not in the list goes over the hard cap or a listed file grows. A split shrinks the list:
merge_check.py --ratchet.

    python tools/sizes.py              the files of this DP checkout over the cap, and any ratchet breach
decomp.py sizes runs this without --project; with --project it lists that project's own files with over_cap.

Nearest existing: decomp.py sizes - it listed a project's files over the cap but needed --project, read DP's files only
through paths.TOOL, and was in no check, so the cap drifted; it now calls over_cap here.
"""
import argparse
import pathlib
import subprocess
import sys

TOOL = pathlib.Path(__file__).resolve().parents[1]
SOFT_CAP = 400
CAP = 800
EXTS = {".py", ".java", ".c", ".h", ".html", ".md"}
BASELINE = TOOL / "tools" / "merge_allow.txt"  # its "size" lines (tools/merge_check.py)


def lines(p):
    return len(pathlib.Path(p).read_text(encoding="utf-8", errors="replace").splitlines())


def over_cap(files, cap=CAP):
    """[(line count, path)] of the files over the cap, largest first."""
    return sorted(((n, p) for p in files if pathlib.Path(p).suffix in EXTS and "third_party" not in pathlib.Path(p).parts
                   and (n := lines(p)) > cap), reverse=True)


def over_soft(files, soft=SOFT_CAP, hard=CAP):
    """[(line count, path)] of the files above the soft target (400) up to the hard cap (800), largest first."""
    return sorted(((n, p) for p in files if pathlib.Path(p).suffix in EXTS and "third_party" not in pathlib.Path(p).parts
                   and soft < (n := lines(p)) <= hard), reverse=True)


def tracked(root=TOOL):
    """The files git tracks in this checkout (scratch and build output are never tracked), or None without git."""
    try:
        r = subprocess.run(["git", "ls-files", "-z"], cwd=root, capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode != 0:
        return None
    return [root / f for f in r.stdout.decode("utf-8", "replace").split("\0") if f and (root / f).is_file()]


def current(root=TOOL):
    """{posix path relative to root: line count} for the tracked files over the cap, or None without git."""
    files = tracked(root)
    return None if files is None else {p.relative_to(root).as_posix(): n for n, p in over_cap(files)}


def read_baseline(path=BASELINE):
    """{path: allowed line count} from the allow-list's "size" lines (check, count, path, what; tab-separated)."""
    base = {}
    for ln in path.read_text(encoding="utf-8").splitlines():
        f = ln.split("	")
        if len(f) >= 3 and f[0] == "size":
            base[f[2]] = int(f[1])
    return base


def breaches(over, base):
    """What breaks the ratchet: a file over the cap that is not listed, or a listed file that grew."""
    out = []
    for f, n in sorted(over.items()):
        if f not in base:
            out.append(f"{f}: {n} lines, over the {CAP}-line cap (split it, or keep it at {CAP})")
        elif n > base[f]:
            out.append(f"{f}: grew from {base[f]} to {n} lines (it is over the cap: it may only shrink)")
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.parse_args(argv)
    over = current()
    if over is None:
        print("git not available: the cap is checked over the files git tracks")
        return 2
    for f, n in sorted(over.items(), key=lambda kv: -kv[1]):
        print(f"{n:5d}  {f}")
    base = read_baseline() if BASELINE.exists() else {}
    bad = breaches(over, base)
    for b in bad:
        print("RATCHET:", b)
    print(f"{len(over)} file(s) over {CAP}-line hard cap, {sum(n - CAP for n in over.values())} lines beyond the cap")
    soft = over_soft(tracked() or [])
    if soft:
        print(f"({len(soft)} file(s) between {SOFT_CAP} and {CAP} lines — soft target is {SOFT_CAP}, advisory only)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
