"""Every landing that can change the user's own onboarding route carries a route check result (the Route: line).

The user's route (the Game Monitor: Onboard, Raw C, Boot to main menu) is proven by tools/route_check.py from a fresh disc, exactly as
his buttons start it, before a change to it reaches him. A commit that changes what that route runs (the Game Monitor's app, the
onboarding tool, a console's translator or the port kit's tools and host C, the job registry) needs, on it or a later commit of
the landing, one line per console with a route whose tree is that later commit's own tree:
    Route: dreamcast tree 1a2b3c4d5e6f: Onboard pass; Raw C (translate and judge) pass; Boot to main menu edge dc-no-drawing
A change the route can't see (a comment, a doc) says so: `Route: n/a <why>` (covers its own commit only).

    py -3.12 tools/route_landing.py trailer VERDICT.json     the line for HEAD from a route check's verdict (refuses a fault,
                                                             a dirty tree or a verdict made on another tree)
    py -3.12 tools/route_landing.py check A..B               the commits of A..B that need a line and have none

tools/merge_check.py runs check on merge base..HEAD with tools/asan_landing.py (its "landing" rule).

Nearest existing: tools/asan_landing.py - the same trailer pattern for the ASan result; that one is keyed on host C and core
games' replays, this on the route's files and a fresh-disc route run, so it is its own small rule beside it.
"""
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TRAILER = "Route:"
ROUTES = ("dreamcast",)  # consoles whose route is checked; Saturn joins when its route check passes from a fresh disc
ALL = re.compile(r"^(tools/GameMonitor/app/|tools/AutoOnboard/|tools/(jobreg|bounded|route_check|gm|gm_app)\.py$|port/tools/|"
                 r"port/(runtime|base)/)")
BY = {"dreamcast": re.compile(r"^(targets/dreamcast_sh4/|port/(pvr|sdk)/)"), "saturn": re.compile(r"^(targets/saturn\w*/|port/saturn/)")}
LINE = re.compile(r"^(\w+) tree ([0-9a-f]{12}): (.+)$")


def git(*args, cwd=ROOT):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, timeout=120)


def touched(files):
    out = set()
    for f in files:
        if ALL.match(f):
            out.update(ROUTES)
        out.update(c for c in ROUTES if BY.get(c) and BY[c].match(f))
    return out


def lines_of(msg):
    return [ln[len(TRAILER):].strip() for ln in msg.splitlines() if ln.startswith(TRAILER)]


def problems(rng, cwd=ROOT):
    bad, pending = [], []  # (sha, subject, consoles still owed)
    for sha in git("rev-list", "--reverse", "--no-merges", rng, cwd=cwd).stdout.split():
        msg = git("log", "-1", "--format=%B", sha, cwd=cwd).stdout
        files = git("show", "--name-only", "--format=", sha, cwd=cwd).stdout.split("\n")
        tree = git("rev-parse", f"{sha}^{{tree}}", cwd=cwd).stdout.strip()
        need, got, na = touched(files), set(), False
        for ln in lines_of(msg):
            if ln.startswith("n/a"):
                na = True
                continue
            m = LINE.match(ln)
            if not m:
                bad.append(f"{sha[:12]}: unreadable {TRAILER} line: {ln[:80]}")
            elif not tree.startswith(m.group(2)):
                bad.append(f"{sha[:12]}: its {TRAILER} {m.group(1)} line names tree {m.group(2)}, not this commit's ({tree[:12]}): amend the message, not the code")
            elif re.search(r"\bfault\b", m.group(3)):
                bad.append(f"{sha[:12]}: its {TRAILER} {m.group(1)} line records a fault")
            else:
                got.add(m.group(1))
        if need and not na:
            pending.append((sha, msg.split("\n")[0], set(need)))
        pending = [(s, subj, left - got) for s, subj, left in pending if left - got]
    bad += [f"{s[:12]} {subj[:60]}: changes the user's route ({', '.join(sorted(left))}) and no {TRAILER} line covers it "
            f"(tools/route_check.py on the landing's last commit, then tools/route_landing.py trailer)" for s, subj, left in pending]
    return bad


def trailer(path, cwd=ROOT):
    v = json.loads(Path(path).read_text(encoding="utf-8"))
    tree = git("rev-parse", "HEAD^{tree}", cwd=cwd).stdout.strip()
    if git("status", "--porcelain", "--untracked-files=no", cwd=cwd).stdout.strip():
        raise SystemExit("refused: the checkout has uncommitted changes, so no tree can be named")
    if v.get("tree", "")[:12] != tree[:12]:
        raise SystemExit("refused: the verdict was made on tree %s, HEAD's tree is %s" % (v.get("tree", "?")[:12], tree[:12]))
    if not v.get("ok"):
        raise SystemExit("refused: the route check found a fault: " + "; ".join("%s %s" % (x["step"], x["text"][:120]) for x in v["steps"] if x["verdict"] == "fault"))
    con = {"DreamCast": "dreamcast", "SegaSaturn": "saturn"}.get(v["console"], v["console"].lower())
    steps = "; ".join("%s %s" % (x["step"], x["verdict"] + (" " + x["edge"] if x.get("edge") else "")) for x in v["steps"])
    return "%s %s tree %s: %s" % (TRAILER, con, tree[:12], steps)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["trailer"] and len(argv) == 2:
        print(trailer(argv[1]))
        return 0
    if argv[:1] == ["check"] and len(argv) == 2:
        bad = problems(argv[1])
        print("\n".join(bad) or "ok")
        return 1 if bad else 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
