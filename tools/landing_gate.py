"""The two-tier landing gate (CLAUDE.md "Playability & Coordinator Workflow"): fast on every landing, full before public/master.

Nearest existing: tools/asan_landing.py run and tools/merge_check.py - each is one step of the gate, alone; this chains them with
the base-vs-candidate replay compare (tools/gate_replay.py) into one command with one verdict line, and ships the commit to laptop2.

    py -3.12 tools/landing_gate.py --on laptop2 [--base private/join4]            fast tier, from the main laptop (the usual call)
    py -3.12 tools/landing_gate.py --on laptop2 --full [--base private/master]    full tier
    py -3.12 tools/landing_gate.py [--full]                                       the same, run on a machine with asan_paths (laptop2)

Fast tier (every landing; about 5-8 min with the kept workspaces): tools/merge_check.py --fast (no ASan:/Route: trailer rule),
the ASan build and run of the core games (tools/asan_run.py), then a short smoke replay compare of each kept Dreamcast core game,
base vs candidate, stopped a few hundred blanks past boot (tools/gate_replay.py, SMOKE). No Route: line and no route check.
Full tier (nightly, or before pushing to public/master; only a command, never scheduled): merge_check without --fast, the same
ASan step, whole recordings with 0 differing frames, then the end-to-end route check, which this prints the command for
(tools/route_check.py takes up to 150 minutes, longer than a wait here may last).
After a PASS, before pushing: `py -3.12 tools/landing_gate.py --check-push <gated base sha>` (the sha the verdict line names; --remote
private --branch join4 by default). If the trunk moved past the gated base it allows the push without a new gate only when every file
changed since touches strictly docs/, tools/GameMonitor/ or tools/AutoOnboard/; anything else (core/, targets/, port/, the gate tools)
is refused: re-gate on the new base. Exit 0 allow, 1 refuse.
The candidate is the commit HEAD (commit first: uncommitted edits are not shipped; --on refuses a dirty tracked tree). --on bundles
HEAD and the base ref, copies the bundle into the kept gate checkout on the machine (<work>/gate/repo), checks HEAD out there and runs
this tool in it. One gate run at a time per machine (asan_run.single_runner): a second one waits, then is refused by name.
Prints the ASan: lines (put them on the landing's last commit: tools/asan_landing.py), a `Smoke:`/`Full:` line and one
`Gate fast|full: PASS|FAILED in S s` verdict. Logs stay on the machine; only the failing step's name and log path are printed.
"""
import argparse
import json
import os
import pathlib
import re
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import asan_run  # noqa: E402
import gate_replay  # noqa: E402

ASAN_GAMES = "tc,ps2,spawn"  # the three Dreamcast core games; add robopit with --asan-games for a Saturn kit change
WAIT_LIMIT = 2900  # seconds: under the 50-minute wait the conversation cache allows


def remote_dir(name):
    """The machine's gate folder (holds repo/ and ship.bundle): config.local.json "gate_remote": {"laptop2": "<path>"}, found in this
    checkout or the main one; a worktree has no config.local.json of its own."""
    for d in (ROOT, pathlib.Path(git("rev-parse", "--git-common-dir", cwd=ROOT)).resolve().parent):
        f = d / "config.local.json"
        if f.is_file():
            path = (json.loads(f.read_text(encoding="utf-8")).get("gate_remote") or {}).get(name)
            if path:
                return path
    sys.exit(f'refused: config.local.json has no "gate_remote": {{"{name}": "<folder on {name}>"}} (the gate checkout lives in its repo/)')


def run(cmd, timeout, cwd=ROOT, env=None):
    """(exit code, output). On timeout the child and everything it started are killed by PID (taskkill /T on Windows, the
    process group elsewhere), never by image name."""
    posix = os.name != "nt"
    p = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace",
                         stdin=subprocess.DEVNULL, start_new_session=posix)
    try:
        out, _ = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        if posix:
            os.killpg(p.pid, 9)
        else:
            subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True, timeout=120)
        out, _ = p.communicate(timeout=60)
        return 124, (out or "") + f"\ntimed out after {timeout} s; pid {p.pid} and its children were killed"
    return p.returncode, out or ""


def git(*args, cwd=ROOT):
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, timeout=300, stdin=subprocess.DEVNULL)
    if r.returncode:
        sys.exit(f"refused: git {' '.join(args)}: {(r.stderr or r.stdout).strip()[-300:]}")
    return r.stdout.strip()


def merge_check(a):
    """(lines, ok). Fast tier: only what the candidate adds over the base's own refusals (the trunk may carry hits the
    allow-list has not caught up with); full tier: every refusal. The base is checked in a kept worktree of it."""
    py = [sys.executable, "-B", "tools/merge_check.py", "--base", a.base]
    code, out = run(py + ([] if a.full else ["--fast"]), 900)
    mine = [ln for ln in out.splitlines() if ln.startswith(("REFUSED", "merge_check:"))]
    if not code or a.full:
        return mine[:14], not code
    common = pathlib.Path(git("rev-parse", "--git-common-dir", cwd=ROOT)).resolve().parent
    wt = common / ".work" / "gate-ship" / "base_wt"
    sha = git("rev-parse", a.base + "^{commit}")
    if not (wt / ".git").exists():
        wt.parent.mkdir(parents=True, exist_ok=True)
        git("worktree", "add", "-q", "--detach", str(wt), sha)
    else:
        git("checkout", "-q", "-f", "--detach", sha, cwd=wt)
    _, bout = run([sys.executable, "-B", "tools/merge_check.py", "--root", str(wt), "--base", a.base, "--fast"], 900)
    had = {ln for ln in bout.splitlines() if ln.startswith("REFUSED")}
    new = [ln for ln in mine if ln.startswith("REFUSED") and ln not in had]
    note = f"merge_check: {len(had)} refusal(s) already on the base {sha[:12]} ignored; {len(new)} new from the candidate"
    return new[:14] + [note], not new


PUSH_FREE = ("docs/", "tools/GameMonitor/", "tools/AutoOnboard/")  # a trunk move touching only these needs no new gate


def check_push(gated, remote, branch):
    """(message, ok): may the gated candidate be pushed to remote/branch without gating again? The trunk may only have moved
    through PUSH_FREE paths since the gated base."""
    git("fetch", "-q", remote, branch)
    tip = git("rev-parse", "FETCH_HEAD^{commit}")
    base = git("rev-parse", gated + "^{commit}")
    if tip == base:
        return f"check-push: ALLOW, {remote}/{branch} is still the gated base {base[:12]}", True
    if subprocess.run(["git", "merge-base", "--is-ancestor", base, tip], cwd=ROOT, stdin=subprocess.DEVNULL).returncode:
        return f"check-push: REFUSE, gated base {base[:12]} is not an ancestor of {remote}/{branch} {tip[:12]}: re-gate on the new base", False
    names = [n for n in git("diff", "--name-only", f"{base}..{tip}").splitlines() if n]
    assert names, "the trunk moved but git diff shows no file"  # a merge-only move: nothing to gate
    bad = [n for n in names if not n.startswith(PUSH_FREE)]
    if bad:
        return (f"check-push: REFUSE, {remote}/{branch} moved {base[:12]}..{tip[:12]} touching {len(bad)} file(s) outside docs/, "
                f"tools/GameMonitor/, tools/AutoOnboard/ (e.g. {', '.join(bad[:4])}): re-gate on the new base "
                f"(git pull --no-edit {remote} {branch}, commit, landing_gate.py --on laptop2 --base {remote}/{branch})"), False
    return f"check-push: ALLOW, {remote}/{branch} moved {len(names)} file(s), all under docs/, tools/GameMonitor/, tools/AutoOnboard/", True


def local(a):
    """The tiers on this machine: (lines, ok)."""
    py = [sys.executable, "-B"]
    full = a.full
    t0 = time.time()
    steps, lines, ok = [], [], True
    if not a.no_merge_check:
        lines, mok = merge_check(a)
        steps.append(f"merge_check {time.time() - t0:.0f} s")
        if not mok:
            return lines + ["Gate: merge_check refused; nothing heavy was run"], False
    name, m = asan_run.machine(None)
    home = pathlib.Path(m["work"]) / "asan_builds"
    with asan_run.single_runner(home, a.wait, "landing_gate " + ("full" if full else "fast")):
        os.environ["DP_GATE_LOCK_HELD"] = "1"  # the steps below nest under this claim
        t1 = time.time()
        if not a.no_asan:
            asan_log = home / "gate_asan.txt"
            code, out = run(py + ["tools/asan_run.py", "--games", a.asan_games, "--wait", "0"], 2900)
            asan_log.write_text(out, encoding="utf-8")
            keep = [ln for ln in out.splitlines() if re.match(r"(ASan:|\(not a trailer|run \w+:|refused|total )", ln)]
            lines += keep
            steps.append(f"ASan {time.time() - t1:.0f} s")
            if code:
                return lines + [f"Gate: the ASan step failed (exit {code}), log {asan_log}"], False
        t2 = time.time()
        games = [x for x in a.games.split(",") if x]
        rl, rok, _ = gate_replay.run(a.base, games, "full" if full else "smoke", a.parallel)
        lines += rl
        steps.append(f"{'Full' if full else 'Smoke'} replays {time.time() - t2:.0f} s")
        ok = rok
    if full:
        lines.append('Route check still owed: py -3.12 tools/route_check.py --disc "<disc>" --machine laptop2 --minutes 150 '
                     "(on the landing's last commit; docs/DEFINITION_OF_DONE.md)")
    lines.append(f"Gate {'full' if full else 'fast'}: {'PASS' if ok else 'FAILED'} in {time.time() - t0:.0f} s ({', '.join(steps)}) "
                 f"on {name}, candidate {git('rev-parse', '--short=12', 'HEAD')} vs base {git('rev-parse', '--short=12', a.base + '^{commit}')}")
    return lines, ok


def ship(a):
    """Bundles HEAD and the base, copies it to the machine's gate checkout, runs this tool there: (lines, ok)."""
    w = remote_dir(a.on)
    if git("status", "--porcelain", "--untracked-files=no"):
        sys.exit("refused: the tracked tree has uncommitted edits; the gate runs the commit HEAD. Commit first")
    common = pathlib.Path(git("rev-parse", "--git-common-dir", cwd=ROOT))
    common = common if common.is_absolute() else ROOT / common
    out = common.resolve().parent / ".work" / "gate-ship"
    out.mkdir(parents=True, exist_ok=True)
    git("update-ref", "refs/gate/cand", "HEAD")
    git("update-ref", "refs/gate/base", a.base + "^{commit}")
    bundle = out / "ship.bundle"
    git("bundle", "create", str(bundle), "refs/gate/cand", "refs/gate/base")
    r = subprocess.run(["scp", "-q", str(bundle), f"{a.on}:{w.replace(chr(92), '/')}/ship.bundle"], capture_output=True, text=True,
                       timeout=600, stdin=subprocess.DEVNULL)
    if r.returncode:  # the first run on a machine: make the folder, then copy again
        subprocess.run(["ssh", a.on, f'cmd /c mkdir "{w}"'], capture_output=True, timeout=60, stdin=subprocess.DEVNULL)
        r = subprocess.run(["scp", "-q", str(bundle), f"{a.on}:{w.replace(chr(92), '/')}/ship.bundle"], capture_output=True, text=True,
                           timeout=600, stdin=subprocess.DEVNULL)
        if r.returncode:
            sys.exit(f"refused: could not copy the bundle to {a.on}: {r.stderr.strip()[-200:]}")
    flags = ["--full"] if a.full else []
    flags += ["--base", "refs/gate/base", "--no-merge-check", "--asan-games", a.asan_games, "--games", a.games,
              "--parallel", str(a.parallel), "--wait", str(a.wait)]
    script = REMOTE_SCRIPT.format(w=w, flags=repr(flags), ref=a.base)
    t0 = time.time()
    try:
        r = subprocess.run(["ssh", a.on, "py -3.12 -I -"], input=script, capture_output=True, text=True, errors="replace",
                           timeout=WAIT_LIMIT + 300)
    except subprocess.TimeoutExpired:
        return [f"Gate: no verdict from {a.on} within {WAIT_LIMIT + 300} s; its logs are in {w}"], False
    lines = [ln for ln in (r.stdout + r.stderr).splitlines() if ln.strip()]
    lines.append(f"(ship + run on {a.on}: {time.time() - t0:.0f} s wall)")
    return lines, any(ln.startswith("Gate ") and ": PASS" in ln for ln in lines) and r.returncode == 0


REMOTE_SCRIPT = r'''
import os, pathlib, shutil, subprocess, sys
W = pathlib.Path(r"{w}"); R = W / "repo"
def g(*a, cwd=R):
    r = subprocess.run(["git", *a], cwd=cwd, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=900)
    if r.returncode: sys.exit("remote git " + a[0] + ": " + (r.stderr or r.stdout).strip()[-300:])
R.mkdir(parents=True, exist_ok=True)
if not (R / ".git").exists(): g("init", "-q", str(R), cwd=W)
g("fetch", "-q", str(W / "ship.bundle"), "+refs/gate/cand:refs/gate/cand", "+refs/gate/base:refs/gate/base")
g("checkout", "-q", "-f", "--detach", "refs/gate/cand")
k = pathlib.Path(r"{w}").parent / "asan_builds" / "kit" / "config.local.json"
if k.is_file(): shutil.copy2(k, R / "config.local.json")
env = dict(os.environ, DP_HELPER_SANDBOX="1")
p = subprocess.Popen([sys.executable, "-B", "tools/landing_gate.py"] + {flags}, cwd=R, env=env, stdin=subprocess.DEVNULL,
                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors="replace")
try:
    out, err = p.communicate(timeout={limit}); code = p.returncode
except subprocess.TimeoutExpired:  # kill the gate AND its build children, by the PID recorded here (never by image name)
    subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True, timeout=120)
    out, err = p.communicate(timeout=60); code = 1
    out += "\nGate: timed out after {limit} s; landing_gate pid " + str(p.pid) + " and its children were killed (taskkill /T)"
sys.stdout.write(out[-6000:] + err[-1500:]); sys.exit(code)
'''.replace("{limit}", str(WAIT_LIMIT))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--on", help="ship HEAD to this machine and run the gate there (laptop2); default: run here")
    ap.add_argument("--base", default="private/join4", help="the ref the candidate is compared with (default the shared trunk)")
    ap.add_argument("--full", action="store_true", help="full tier: whole recordings and the full merge_check")
    ap.add_argument("--games", default=",".join(gate_replay.GAMES), help="replay games")
    ap.add_argument("--asan-games", default=ASAN_GAMES)
    ap.add_argument("--no-asan", action="store_true", help="skip the ASan step (a change ASan cannot see; say so)")
    ap.add_argument("--no-merge-check", action="store_true", help="(set by --on: merge_check ran on the shipping side)")
    ap.add_argument("--parallel", type=int, default=3)
    ap.add_argument("--wait", type=float, default=2400.0, help="seconds to wait for another gate run on the machine (0: refuse)")
    ap.add_argument("--check-push", metavar="GATED_BASE", help="after a PASS: may the push go without a new gate? (see the docstring)")
    ap.add_argument("--remote", default="private")
    ap.add_argument("--branch", default="join4")
    a = ap.parse_args(argv)
    if a.check_push:
        msg, ok = check_push(a.check_push, a.remote, a.branch)
        print(msg)
        return 0 if ok else 1
    if a.on:
        t0 = time.time()
        mc, mok = merge_check(a)
        print("\n".join(mc))
        if not mok:
            print("Gate: merge_check refused; nothing was shipped")
            return 1
        lines, ok = ship(a)
        print("\n".join(lines))
        print(f"landing_gate total {time.time() - t0:.0f} s")
        if ok:
            print(f"Before pushing: py -3.12 tools/landing_gate.py --check-push {git('rev-parse', '--short=12', a.base + '^{commit}')}")
        return 0 if ok else 1
    lines, ok = local(a)
    print("\n".join(lines))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
