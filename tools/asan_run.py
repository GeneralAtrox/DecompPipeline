"""Builds and runs the ASan gate of a kit landing on this machine and prints its `ASan:` lines (asan_landing.py run).

Nearest existing: tools/asan_landing.py - it turns a run's result lines into the trailer and checks landings for it; this
makes those result lines. Before it, each landing rebuilt the four core games with ASan by hand from scratch (~50 min).

    py -3.12 tools/asan_landing.py run [--machine laptop2] [--games tc,ps2,spawn,robopit] [--parallel 3]

What it does, per core game (the gate itself is asan_landing.py's: a build that reports its plant, one 3000-frame replay with
no ASan error):
  - mirrors this checkout's tracked files (with any uncommitted edits) into <work>/asan_builds/kit, rewriting only the
    files whose bytes differ, so the kit path and the mtimes of unchanged files stay put and the rebuild is incremental;
  - keeps one game workspace and one ASan build folder per game in <work>/asan_builds/<game>, set up from the GAMES table
    below (the game repo at its pinned ref, rows.tar, and the git-ignored inputs copied from where they live on this
    machine); it is set up again only when the ref or an input changes. A missing input is refused up front, by name;
  - builds through tools/jobreg.py, then runs the plant (DP_ASAN_PLANT=1) and the replay, each through jobreg, headless;
  - then builds the judge's harness runner with ASan and runs it over fixed starts of the first game (tools/asan_runner.py;
    its `run runner_<game>:` line; a nonzero exit or any ASan error fails the gate; --no-runner skips it);
  - writes the result lines to <work>/asan_builds/results.txt and prints the console lines from asan_landing.trailer.
The table holds paths only. Run it on laptop2 (heavy work stays off the main laptop).

One gate run at a time per machine: the folders above are shared, so this, tools/gate_replay.py and tools/landing_gate.py take
the machine's single-runner claim (<work>/asan_builds/gate.lock). A second run waits (--wait SECONDS, default 2700; 0 refuses
at once) and, if the first is still running, stops with `refused: busy: ...` naming the holder's pid, purpose and start time.
"""
import argparse
import concurrent.futures as cf
import contextlib
import glob
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tarfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import asan_landing  # noqa: E402
sys.path.insert(0, str(ROOT))
from core import filelock, toolcfg  # noqa: E402

LOW = 0x4000  # BELOW_NORMAL_PRIORITY_CLASS
_DC = "{I}/DreamCast"  # {I}: config "asan_paths" "integrations" (config.local.json)
_RP = "{I}/SegaSaturn/Robopit"
_ROUTE = ("start@100+4,start@300+4,start@500+4,start@700+4,start@900+4,start@1100+4,b@1300+4,b@1500+4,a@1700+6,"
          + ",".join(f"right@{f}+4" for f in range(1800, 2281, 40)) + ",a@2500+6,a@2650+6,a@2800+6,a@2950+6")
# Per machine: where its .work is, and per core game: repo + ref, rows.tar, git-ignored inputs (path in the game, from where),
# what must exist afterwards, the disc and the replay. Recordings are the kit's docs/proofs/work_counts ones.
MACHINES = {
    "laptop2": {
        "hosts": ("SJOYCEVIRTEX24",),  # COMPUTERNAME
        "games": {
            "tc": dict(console="dreamcast", repo=_DC + r"\live\ToyCommander.git", ref="ab7ec18", rows=_DC + r"\live\ToyCommander\rows.tar",
                       copy=[], need=["decomp/translated_port"],
                       cue=_DC + r"\ToyCommander\Toy Commander\Toy Commander (Europe) (En,Fr,De,Es).cue",
                       rec="toycommander/20261031-121005.ptrec"),
            "ps2": dict(console="dreamcast", repo=_DC + r"\live\PowerStone2.git", ref="1fc03b5", rows=_DC + r"\live\PowerStone2\rows.tar",
                        copy=[], need=["decomp/main/translated_port"],
                        cue=_DC + r"\PowerStone2\Power Stone 2 (Europe)\Power Stone 2 (Europe)\Power Stone 2 (Europe).cue",
                        rec="powerstone2/20261031-232451.ptrec"),
            "spawn": dict(console="dreamcast", repo=_DC + r"\live\Spawn.git", ref="587fb299", rows=_DC + r"\live\Spawn\rows.tar",
                          copy=[("decomp/*/binary", _DC + r"\Spawn In the Demon's Hand\.work\keycfg_land\game")],
                          need=["decomp/main/translated_port", "decomp/fe/binary"],
                          cue=_DC + r"\Spawn In the Demon's Hand\Spawn - In the Demon's Hand (Europe)\Spawn - In the Demon's Hand (Europe).cue",
                          rec="spawn/20261031-225236.ptrec"),
            "robopit": dict(console="saturn", repo=_RP, ref="4f01518", rows=None,
                            copy=[("research/ws-main", _RP), ("research/ws-dp", _RP), ("out/txA", _RP + r"\.work\rk\game"),
                                  ("out/txB", _RP + r"\.work\rk\game")],
                            need=["research/ws-main/binary/image.bin", "out/txA/c", "out/txB/c"],
                            cue=_RP + r"\Robo Pit (Europe)\Robo Pit (Europe)\Robo Pit (Europe).cue", rec=None),
        },
    },
}
# The judge runner's step (tools/asan_runner.py): built with ASan and run over fixed starts of one game's matched C.
RUNNER = dict(game="tc", image=_DC + r"\ToyCommander\.work\ws\tc\artifacts\icon-source\1GUTH.BIN")
REPLAY = {"dreamcast": "frontend3000", "saturn": "route3000"}


def git(*args, cwd=None, timeout=600):
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
    if r.returncode:
        raise RuntimeError(f"git {' '.join(args)}: {(r.stderr or r.stdout).strip()[-300:]}")
    return r.stdout.strip()


def machine(name):
    """(name, row) with the table's paths resolved against config "asan_paths" (integrations, work) of this machine."""
    host = os.environ.get("COMPUTERNAME", "").upper()
    name = name or next((k for k, m in MACHINES.items() if host in m["hosts"]), None)
    if name not in MACHINES:
        sys.exit(f"refused: this machine ({host}) has no row in asan_run.MACHINES; pass --machine or add its paths")
    cfg = toolcfg.load(ROOT).get("asan_paths") or {}
    if not cfg.get("integrations") or not cfg.get("work"):
        sys.exit('refused: config.local.json has no "asan_paths": {"integrations": ..., "work": ...} for this machine')
    fix = lambda v: str(pathlib.Path(v.format(I=cfg["integrations"]))) if isinstance(v, str) and "{I}" in v else v  # noqa: E731
    games = {g: {k: ([(p, fix(s)) for p, s in v] if k == "copy" else fix(v)) for k, v in row.items()}
             for g, row in MACHINES[name]["games"].items()}
    return name, {"work": cfg["work"], "games": games}


def missing(gm, g):
    """What this machine lacks for game gm, before anything heavy runs."""
    out = []
    if not pathlib.Path(g["repo"]).exists():
        out.append(f"game repo {g['repo']}")
    if g["rows"] and not pathlib.Path(g["rows"]).is_file():
        out.append(f"rows.tar {g['rows']}")
    for pat, src in g["copy"]:
        if not glob.glob(str(pathlib.Path(src) / pat)):
            out.append(f"git-ignored input {pat} (looked in {src})")
    if not pathlib.Path(g["cue"]).is_file():
        out.append(f"disc {g['cue']}")
    if g["rec"] and not (ROOT / "docs/proofs/work_counts" / g["rec"]).is_file():
        out.append(f"recording docs/proofs/work_counts/{g['rec']}")
    return [f"{gm}: missing {m}" for m in out]


MIRROR_SRC = {".c", ".h", ".cpp", ".hpp", ".inc", ".py", ".json", ".cmake", ".txt", ".md"}  # what the prune may delete


def mirror(kit):
    """Copies this checkout's tracked files into kit where their bytes differ; removes those no longer tracked."""
    kit.mkdir(parents=True, exist_ok=True)
    files = [f for f in git("ls-files", "-z", cwd=ROOT).split("\0") if f]
    man = kit / ".asan_manifest.json"
    old = set(json.loads(man.read_text())) if man.exists() else set()
    changed = 0
    for f in files:
        s, d = ROOT / f, kit / f
        if not s.is_file():
            continue
        b = s.read_bytes()
        if d.is_file() and d.stat().st_size == len(b) and d.read_bytes() == b:
            continue
        d.parent.mkdir(parents=True, exist_ok=True)
        d.write_bytes(b)
        changed += 1
    gone = old - set(files)
    # a file the manifest never knew (mirrored by an older tool, or left by a tree that had it) is stale too: a stale
    # port/runtime/maple_bus.c once broke a gate. Source files in a folder that holds tracked files, but are not tracked, go.
    keep = set(files)
    for d in {str(pathlib.PurePosixPath(f).parent) for f in files}:
        for p in (kit / d).glob("*") if (kit / d).is_dir() else ():
            rel = p.relative_to(kit).as_posix()
            if p.is_file() and p.suffix in MIRROR_SRC and rel not in keep and p.name not in ("config.local.json", ".asan_manifest.json"):
                gone.add(rel)
    for f in gone:
        (kit / f).unlink(missing_ok=True)
    man.write_text(json.dumps(sorted(files)))
    local = ROOT / "config.local.json"  # git-ignored machine paths (vcvars, vcpkg) the builds need; copied, never printed
    if local.is_file() and (not (kit / local.name).is_file() or (kit / local.name).read_bytes() != local.read_bytes()):
        shutil.copy2(local, kit / local.name)
    return changed, len(gone)


def setup(gm, g, home):
    """The kept game workspace, set up again only when its ref or an input changed. Returns its path."""
    ws = home / gm / "game"
    sha = git("rev-parse", f"{g['ref']}^{{commit}}", cwd=g["repo"])
    stamp = {"sha": sha, "rows": g["rows"] and pathlib.Path(g["rows"]).stat().st_mtime,
             "copy": [[p, s, max((os.stat(x).st_mtime for x in glob.glob(str(pathlib.Path(s) / p))), default=0)]
                      for p, s in g["copy"]]}
    sf = home / gm / "setup.json"
    if sf.exists() and json.loads(sf.read_text()) == stamp and (ws / ".git").exists():
        return ws, sha, False
    if not (ws / ".git").exists():
        shutil.rmtree(ws, ignore_errors=True)
        ws.parent.mkdir(parents=True, exist_ok=True)
        git("clone", "--no-checkout", "--no-hardlinks", "-q", g["repo"], str(ws))
    git("fetch", "-q", "origin", "+refs/heads/*:refs/remotes/origin/*", cwd=ws)
    git("checkout", "-q", "-f", "--detach", sha, cwd=ws)
    if g["rows"]:
        with tarfile.open(g["rows"]) as tf:
            tf.extractall(ws, filter="data")
    for pat, src in g["copy"]:
        for x in glob.glob(str(pathlib.Path(src) / pat)):
            rel = pathlib.Path(x).relative_to(src)
            if os.path.isdir(x):
                shutil.copytree(x, ws / rel, dirs_exist_ok=True)
            else:
                (ws / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(x, ws / rel)
    lack = [n for n in g["need"] if not (ws / n).exists()]
    if lack:
        raise RuntimeError(f"{gm}: after setup the workspace still lacks {', '.join(lack)}")
    sf.write_text(json.dumps(stamp))
    return ws, sha, True


def jobreg(kit, why, tag, cmd, env, timeout, log, cwd=None):
    """Runs cmd through jobreg with its output to log; returns (exit, seconds). The exit is the child's, from jobreg's line."""
    t0 = time.time()
    a = [sys.executable, "-B", str(kit / "tools" / "jobreg.py"), "run", "--why", why, "--changed", tag, "--timeout", str(timeout), "--", *cmd]
    with open(log, "w", encoding="utf-8", errors="replace") as o:
        p = subprocess.Popen(a, cwd=cwd or kit, env=env, stdout=o, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, creationflags=LOW)
        try:
            rc = p.wait(timeout=timeout + 120)
        except subprocess.TimeoutExpired:
            subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True)
            return "killed", time.time() - t0
    m = re.findall(r"jobreg: job \S+ done \(exit (-?\d+)\)", pathlib.Path(log).read_text(errors="replace"))
    return (m[-1] if m else str(rc)), time.time() - t0


def game(gm, g, home, kit, jobs, env0, tag):
    """Sets up, builds and runs one game; returns (result lines, notes)."""
    ws, sha, fresh = setup(gm, g, home)
    gd = home / gm
    env = dict(env0)
    if g["console"] == "dreamcast":
        exe = ws / "port" / "build" / "asan" / "port.exe"
        cmd = [sys.executable, "-B", "port/tools/build.py", "--game", str(ws / "port"), "--engine", "--asan", "--build-dir", "asan",
               "--no-build-gc", "--jobs", str(jobs)]
    else:
        exe = ws / "out" / "robopit.exe"
        env.update(DP_ROOT=str(kit), DP_ASAN="1")
        cmd = [sys.executable, "-B", str(ws / "port" / "build.py"), "--out", str(ws / "out"), "--reuse"]
    code, bs = jobreg(kit, f"ASan build of {gm} for a kit landing (asan_landing run)", f"{tag}-{gm}-build", cmd, env, 2700,
                      gd / "build.log")
    notes = [f"{gm}: game {sha[:8]}{' (set up)' if fresh else ''}; build exit {code} in {bs:.0f} s"]
    if code != "0":
        return [], notes + [f"{gm}: build failed, log {gd / 'build.log'}"]
    lines = []
    for name, plant in ((f"plant_{gm}", True), (f"{gm}_{REPLAY[g['console']]}", False)):
        d = gd / "runs" / name
        shutil.rmtree(d, ignore_errors=True)
        d.mkdir(parents=True)
        a = [str(exe), "--disc", g["cue"], "--headless"]
        if g["console"] == "dreamcast":
            a += ["--fixed-clock", "1", "--settings", "none", "--seconds", "1400", "--log", str(d / "port.log"),
                  "--data-directory", str(d / "data")]
            a += ["--stop-at", "120"] if plant else ["--replay", str(kit / "docs/proofs/work_counts" / g["rec"]), "--stop-at", "3000"]
        else:
            a += ["--det", "--present-thread", "off", "--seconds", "600", "--save", str(d / "save.bin"), "--log", str(d / "port.log")]
            a += ["--frames", "120"] if plant else ["--frames", "3000", "--input", _ROUTE]
        renv = dict(env, ASAN_OPTIONS="continue_on_error=1", PORT_DATA_DIR=str(d / "data"), **({"DP_ASAN_PLANT": "1"} if plant else {}))
        log = gd / f"{name}_asan.txt"
        code, s = jobreg(kit, f"ASan {name} for a kit landing", f"{tag}-{name}", a, renv, 600 if plant else 1500, log,
                         cwd=exe.parent)  # the exe finds image.bin and its DLLs beside it
        errs = re.findall(r"ERROR: AddressSanitizer: [^\n]*", log.read_text(errors="replace"))
        lines.append(f"run {name}: exit {code} in {s:.0f} s; ASan errors {len(errs)}" + (f"; {errs[0][:160]}" if errs else ""))
        shutil.rmtree(d, ignore_errors=True)
    return lines, notes


def runner_step(m, home, kit, env, tag):
    """The judge runner under ASan: (result line, notes). Needs the kept workspace of RUNNER's game (set up by its game step)."""
    fix = lambda v: str(pathlib.Path(v.format(I=toolcfg.load(ROOT)["asan_paths"]["integrations"])))  # noqa: E731
    img, ws = fix(RUNNER["image"]), home / RUNNER["game"] / "game" / "decomp"
    if not pathlib.Path(img).is_file() or not (ws / "project.json").is_file():
        return None, [f"runner: missing {img if not pathlib.Path(img).is_file() else ws / 'project.json'}"]
    log = home / "runner_asan.txt"
    code, s = jobreg(kit, "ASan build and run of the judge's harness runner for a kit landing (asan_landing run)", f"{tag}-runner",
                     [sys.executable, "-B", str(kit / "tools" / "asan_runner.py"), "--project", str(ws), "--image", img,
                      "--work", str(home / "runner")], env, 900, log)
    res = re.findall(r"^RESULT (\d+) (\S+) (\d+) ?(.*)$", log.read_text(errors="replace"), re.M)
    if code != "0" or not res:
        return None, [f"runner: build or run failed (exit {code}), log {log}"]
    n, worst, errs, first = res[-1]
    return (f"run runner_{RUNNER['game']}: exit {worst} in {s:.0f} s; ASan errors {errs}; {n} starts"
            + (f"; {first}" if first else "")), []


@contextlib.contextmanager
def single_runner(home, wait, purpose):
    """Holds this machine's one gate-run claim for the block (a nested run under landing_gate.py, which sets
    DP_GATE_LOCK_HELD for its children, takes none). A rival still running after `wait` seconds is refused by name."""
    if os.environ.get("DP_GATE_LOCK_HELD"):
        yield
        return
    home.mkdir(parents=True, exist_ok=True)
    try:
        with filelock.claim(home / "gate.lock", wait=wait, owner={"purpose": purpose, "command": " ".join(sys.argv)[:200]}):
            yield
    except filelock.Busy as e:
        sys.exit(f"refused: {e}. One gate run at a time on this machine; retry after it ends, or pass --wait SECONDS")


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    wait = 2700.0
    if "--wait" in argv:
        i = argv.index("--wait")
        wait = float(argv[i + 1])
        del argv[i:i + 2]
    with single_runner(pathlib.Path(machine(None)[1]["work"]) / "asan_builds", wait, "asan_run"):
        return run_gate(argv)


def run_gate(argv):
    ap = argparse.ArgumentParser(prog="asan_landing.py run", description=__doc__.splitlines()[0])
    ap.add_argument("--machine", help="a row of MACHINES (default: by COMPUTERNAME)")
    ap.add_argument("--games", default="tc,ps2,spawn,robopit")
    ap.add_argument("--no-runner", dest="runner", action="store_false", help="skip the judge runner's ASan step")
    ap.add_argument("--parallel", type=int, default=3, help="games built at once (default 3)")
    a = ap.parse_args(argv)
    name, m = machine(a.machine)
    games = [x for x in a.games.split(",") if x]
    bad = [f"{x}: not a core game" for x in games if x not in m["games"]]
    bad += [w for x in games if x in m["games"] for w in missing(x, m["games"][x])]
    if bad:
        print("refused: " + "; ".join(bad))
        return 2
    home = pathlib.Path(m["work"]) / "asan_builds"
    kit, tmp = home / "kit", home / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    changed, gone = mirror(kit)
    tree = git("rev-parse", "HEAD^{tree}", cwd=ROOT)
    dirty = git("status", "--porcelain", "--untracked-files=no", cwd=ROOT)
    print(f"kit mirror {kit}: {changed} file(s) rewritten, {gone} removed; tree {tree[:12]}" + (" + uncommitted edits" if dirty else ""))
    env = dict(os.environ, TEMP=str(tmp), TMP=str(tmp))
    jobs = max(2, (os.cpu_count() or 4) // max(1, min(a.parallel, len(games))))
    tag = f"asan-{tree[:8]}-{time.strftime('%Y%m%d-%H%M%S')}"
    results, notes = {}, []
    with cf.ThreadPoolExecutor(max_workers=max(1, a.parallel)) as ex:
        futs = {ex.submit(game, x, m["games"][x], home, kit, jobs, env, tag): x for x in games}
        for f in cf.as_completed(futs):
            x = futs[f]
            try:
                results[x], n = f.result()
            except Exception as e:  # a setup or git failure names its game
                results[x], n = [], [f"{x}: {e}"]
            notes += n
            print("\n".join(n), flush=True)
    rline = None
    if a.runner and RUNNER["game"] in games and results.get(RUNNER["game"]):  # its game step has set the workspace up
        rline, n = runner_step(m, home, kit, env, tag)
        notes += n
        print("\n".join(n), flush=True)
    out = "\n".join([ln for x in games for ln in results[x]] + ([rline] if rline else []))
    (home / "results.txt").write_text(out + "\n", encoding="utf-8")
    print(out)
    print(f"total {time.time() - t0:.0f} s on {name}, {len(games)} game(s), {a.parallel} at once, --jobs {jobs} each")
    rc = 0
    if a.runner and RUNNER["game"] in games:
        bad_runner = not rline or not re.match(r"run runner_\w+: exit 0 .*ASan errors 0;", rline)
        print(rline if rline else "refused: the judge runner's ASan step gave no result")
        rc |= 1 if bad_runner else 0
    for console in sorted({m["games"][x]["console"] for x in games}):
        line, why = asan_landing.trailer(console, out, tree)
        print(line if not dirty and line else (f"(not a trailer: built with uncommitted edits) {line}" if line else f"refused: {why}"))
        rc |= 0 if line else 1
    return rc


if __name__ == "__main__":
    sys.exit(main())
