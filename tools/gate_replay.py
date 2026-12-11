"""The gate's replay compare: a candidate checkout against a base ref on the three Dreamcast core games, on this machine.

Nearest existing: tools/asan_run.py - it builds and runs the ASan gate from the same kept game workspaces; this builds the
plain exes of two kit trees (base and candidate) there and compares one recording on both with port/tools/replay_compare.py
(frame hashes, sound, stop at the first difference). Helpers used to write this by hand per landing (.work/gate-*/rep*.py).

Used by tools/landing_gate.py (fast tier: stop at a short vertical blank, SMOKE; --full: whole recordings).
Run it on laptop2 (heavy work stays off the main laptop); it needs the "asan_paths" of config.local.json like asan_run.

    py -3.12 tools/gate_replay.py --base REF [--games tc,ps2,spawn] [--smoke | --full] [--parallel 3]

Kept in <work>/asan_builds: kit (the candidate, asan_run.mirror), kit_base (REF's tracked files, this file's sync), and per game
the workspace asan_run keeps, with one build folder each for the candidate (gcand) and the base (gbase). Both are built through
jobreg, so a rerun after a small change rebuilds only what changed. Prints one line per game and a `Smoke:`/`Full:` line. Takes the machine's single-runner claim (asan_run.single_runner).
"""
import argparse
import concurrent.futures as cf
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tarfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import asan_run  # noqa: E402

# Vertical blank to stop at for a smoke compare, per game: boot, menus and 300 blanks of play. The play stretch starts where
# docs/proofs/work_counts/<game>/work_counts.json says (scene "play", "from": TC 14000, PS2 3000, Spawn 20000).
SMOKE = {"tc": 14300, "ps2": 3300, "spawn": 20300}
GAMES = ("tc", "ps2", "spawn")
FULL_FRAMES = {"tc": 10648, "ps2": 5823, "spawn": 29771}  # what a full run compared on 2026-12-07 (for the report only)


def sync_ref(ref, kit):
    """Makes kit hold ref's tracked files, rewriting only files whose bytes differ (mtimes of the rest stay: incremental builds)."""
    tmp = kit.parent / "tmp" / "base_extract"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    tar = tmp.parent / "base_extract.tar"
    subprocess.run(["git", "archive", "-o", str(tar), ref], cwd=ROOT, check=True, timeout=300, stdin=subprocess.DEVNULL)
    with tarfile.open(tar) as tf:
        tf.extractall(tmp, filter="data")
    tar.unlink()
    kit.mkdir(parents=True, exist_ok=True)
    man = kit / ".gate_manifest.json"
    old = set(json.loads(man.read_text())) if man.exists() else set()
    files = [p.relative_to(tmp).as_posix() for p in tmp.rglob("*") if p.is_file()]
    for f in files:
        s, d = tmp / f, kit / f
        if d.is_file() and d.stat().st_size == s.stat().st_size and d.read_bytes() == s.read_bytes():
            continue
        d.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(s, d)
    for f in old - set(files):
        (kit / f).unlink(missing_ok=True)
    man.write_text(json.dumps(sorted(files)))
    local = ROOT / "config.local.json"
    if local.is_file() and (not (kit / local.name).is_file() or (kit / local.name).read_bytes() != local.read_bytes()):
        shutil.copy2(local, kit / local.name)
    shutil.rmtree(tmp, ignore_errors=True)


def build(kit, ws, bdir, jobs, env, tag, log):
    cmd = [sys.executable, "-B", "port/tools/build.py", "--game", str(ws / "port"), "--engine", "--build-dir", bdir, "--no-build-gc",
           "--jobs", str(jobs)]
    return asan_run.jobreg(kit, f"gate replay build {bdir}", tag, cmd, env, 5400, log)


def one(gm, g, home, kit, base, jobs, env, mode, tag):
    """Builds both sides and compares one recording: (result line, ok)."""
    ws, _, _ = asan_run.setup(gm, g, home)
    gd = home / gm
    t0 = time.time()
    for k, bdir in ((base, "gbase"), (kit, "gcand")):
        code, s = build(k, ws, bdir, jobs, env, f"{tag}-{gm}-{bdir}", gd / f"{bdir}.log")
        if code != "0":
            return f"{gm}: {bdir} build failed (exit {code}), log {gd / (bdir + '.log')}", False
    out = gd / "gate_cmp"
    shutil.rmtree(out, ignore_errors=True)
    cmd = [sys.executable, "-B", "port/tools/replay_compare.py", "--disc", g["cue"], "--out", str(out),
           "--old", str(ws / "port/build/gbase/port.exe"), "--new", str(ws / "port/build/gcand/port.exe"),
           "--replay", str(kit / "docs/proofs/work_counts" / g["rec"]), "--frame-hashes", "--hash-v", "2",
           "--run-seconds", "1500" if mode == "smoke" else "3000", "--budget", "1800" if mode == "smoke" else "5400",
           "--old-arg=--settings", "--old-arg=none", "--new-arg=--settings", "--new-arg=none"]
    if mode == "smoke":
        cmd += ["--stop-at", str(SMOKE[gm])]
    code, cs = asan_run.jobreg(kit, f"gate replay compare {gm} ({mode})", f"{tag}-{gm}-cmp", cmd, env, 5400 if mode == "full" else 1800,
                               gd / "gate_cmp.log", cwd=kit)
    rows = []
    rf = out / "results.jsonl"
    if rf.is_file():
        rows = [json.loads(x) for x in rf.read_text(encoding="utf-8").splitlines() if x.strip()]
    r = rows[-1] if rows else {}
    frames, differ = r.get("frames_old", 0), r.get("differ", -1)
    ok = code == "0" and bool(rows) and differ == 0 and r.get("frames_new") == frames and r.get("wav_same") is True and frames > 0
    first = f"; first difference {r['first'][:2]}" if r.get("first") else ""
    line = (f"{gm}: {differ} of {frames} frames differ, sound {'same' if r.get('wav_same') else 'DIFFERENT'}, stop {r.get('stop', '?')} "
            f"blanks, compare exit {code}, build+compare {time.time() - t0:.0f} s (compare {cs:.0f} s){first}")
    shutil.rmtree(out, ignore_errors=True)  # frame hashes and run folders; the verdict is the line
    return line if ok else f"{line}; FAILED, log {gd / 'gate_cmp.log'}", ok


def run(base, games, mode, parallel):
    """Returns (lines, ok, seconds). base: a ref this checkout has."""
    name, m = asan_run.machine(None)
    bad = [w for x in games for w in asan_run.missing(x, m["games"][x])]
    if bad:
        return ["refused: " + "; ".join(bad)], False, 0.0
    home = pathlib.Path(m["work"]) / "asan_builds"
    kit, bkit, tmp = home / "kit", home / "kit_base", home / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    changed, gone = asan_run.mirror(kit)
    sync_ref(base, bkit)
    tree = asan_run.git("rev-parse", "HEAD^{tree}", cwd=ROOT)
    bsha = asan_run.git("rev-parse", f"{base}^{{commit}}", cwd=ROOT)
    print(f"gate replay ({mode}) on {name}: candidate tree {tree[:12]} ({changed} file(s) rewritten) vs base {bsha[:12]}", flush=True)
    env = dict(os.environ, TEMP=str(tmp), TMP=str(tmp))
    jobs = max(2, (os.cpu_count() or 4) // max(1, min(parallel, len(games))))
    tag = f"gate-{tree[:8]}-{time.strftime('%Y%m%d-%H%M%S')}"
    res = {}
    with cf.ThreadPoolExecutor(max_workers=max(1, parallel)) as ex:
        futs = {ex.submit(one, x, m["games"][x], home, kit, bkit, jobs, env, mode, tag): x for x in games}
        for f in cf.as_completed(futs):
            x = futs[f]
            try:
                res[x] = f.result()
            except Exception as e:  # a setup or git failure names its game
                res[x] = (f"{x}: {e}", False)
            print(res[x][0], flush=True)
    ok = all(res[x][1] for x in games)
    secs = time.time() - t0
    head = "Smoke" if mode == "smoke" else "Full"
    parts = [f"{x} {r[0].split(': ', 1)[1].split(' frames differ')[0]} frames differ" for x, r in res.items() if r[1]]
    summary = (f"{head}: replays tree {tree[:12]} vs base {bsha[:12]}: " + "; ".join(parts)) if ok else f"{head}: refused, see above"
    return [res[x][0] for x in games] + [summary], ok, secs


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--base", required=True, help="the ref the candidate (this checkout's HEAD) is compared with, e.g. private/join4")
    ap.add_argument("--games", default=",".join(GAMES))
    ap.add_argument("--full", action="store_true", help="whole recordings (default: smoke, stop at SMOKE[game])")
    ap.add_argument("--parallel", type=int, default=3)
    ap.add_argument("--wait", type=float, default=2700.0, help="seconds to wait for another gate run on this machine (0: refuse at once)")
    a = ap.parse_args(argv)
    games = [x for x in a.games.split(",") if x]
    if [x for x in games if x not in GAMES]:
        sys.exit(f"refused: replay games are {', '.join(GAMES)}")
    with asan_run.single_runner(pathlib.Path(asan_run.machine(None)[1]["work"]) / "asan_builds", a.wait, "gate_replay"):
        lines, ok, secs = run(a.base, games, "full" if a.full else "smoke", a.parallel)
    print(lines[-1])
    print(f"gate replay: {'pass' if ok else 'FAILED'} in {secs:.0f} s")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
