"""Raw C benchmark: a fixed seeded sample of a workspace's functions prepared, translated and judged in a fresh copy of
the workspace, with the same numbers every run, so a later change can be shown before and after.

usage: py -3.12 tools/bench_rawc.py --project WS [--sample @FILE] [--slots N] [--jobs J] [--kill-s S] [--prepare-s S]
           [--judge-s S] [--sample-ms MS] [--runner-n N] [--bench-root DIR] [--keep-ws] [--set JSON]
  --sample   the function list; default onboard_estimate.py's seeded draw (its bands, draw, SEED) over the copy's scope
  --slots    served Ghidra slots (tools/prepare_list.py --serve --slots N); the run's broker allows N JVMs
  --jobs     translate+judge jobs (default tools/machine_size.plan's); --kill-s one prepare's limit (300)
  --sample-ms  the TcServe stack sampler's interval (core/ghidra_serve/TcServe.java Sampler; 0: off, no sub-phases)
  --runner-n   functions whose runner is timed again in parts (start, init, resets, parsing, the function)
  --keep-ws  keep the copy (harness, Ghidra copies, judge scratch); by default only bench.json and bench.txt stay
  --set      config keys for the copy only, merged into its project.json (e.g. '{"ghidra_ctx_cap": true}')
Output: <project>/.work/bench/<host>-<time>-s<N>/bench.json, bench.txt (project: the workspace's parent when that
holds .work, else the workspace). The run writes there (the workspace copy, whose project.json names the original
binary, its broker queue, TEMP, the sampler's files), except the Ghidra copies: <project>/bench_ghidra/<run> (Ghidra
refuses a path element starting with '.'), deleted at the end. It lists every project file changed outside those two
(expected: none) and compares each harness it made with the project's own (oracle stamp, bytes).
Per function: prepare phases (state/prepare_timing.jsonl of the copy), the script phase split by pass and by kind
(the target's tools/bench_phases/<target>.json names the sampled frames), the oracle's runs and steps
(oracle_summary.json "work"; for a prepare killed at its limit, the sampler's last read of them), the top script and
emulation frames and the tries ended at the step limit or call cap (tools/bench_samples.py), translate, compile,
runner and the rest of the judge (core/check wrapped in-process).
Nearest existing: tools/AutoOnboard/onboard_estimate.py - draws the same sample and runs the same two tools, but into
the workspace's own harness/ and ledger (a second run reuses them and measures nothing), with no per-phase, slot, CPU
or runner numbers; core/prepare_timing.py has the prepare phases only, and changing it (core/*.py) moves the judge's
stamp (core/verdict_memo.judge_stamp).
"""
import argparse
import json
import os
import pathlib
import shutil
import socket
import statistics
import subprocess
import sys
import threading
import time

TOOL = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOL / "tools"))
from bench_samples import fold, sampled, summary_text  # noqa: E402  (tools/ on the path first)
PY = sys.executable
SWITCHES = (("ctx_cap", "DP_GHIDRA_CTX_CAP", "ghidra_ctx_cap"),  # bench.json key, environment, config key
            ("step_memo", "DP_ORACLE_STEP_MEMO", "oracle_step_memo"),
            ("tail_memo", "DP_ORACLE_TAIL_MEMO", "oracle_tail_memo"),
            ("small_memo", "DP_ORACLE_SMALL_MEMO", "oracle_small_memo"), ("proto_hold", "DP_SERVE_PROTO", "serve_hold_proto"),
            ("decode_memo", "DP_ORACLE_DECODE_MEMO", "oracle_decode_memo"))
SKIP_TOP = {"ghidra", "harness", "packets", "runs", "build", "matched", "work", "sandbox", "import", "ghidra_slots", ".work",
            "agent_notes", "reference", "port_starter"}
SKIP_STATE = {"prepare_new", "prepare_timing.jsonl", "prepare_timing.jsonl.1", "prepare_refusals.json", "ledger.json",
              "translator_verdicts.json", "worker_busy", "ghidra_marks.tsv", "ghidra_marks.inflight", "ghidra_scripts",
              "events.log"}
HARNESS_FILES = ("vectors.txt", "expected.txt", "oracle_summary.json", "meta.json")


def du(p):
    p = pathlib.Path(p)
    if p.is_file():
        return p.stat().st_size
    return sum(q.stat().st_size for q in p.rglob("*") if q.is_file()) if p.is_dir() else 0


def snapshot(root, skip):
    out = {}
    for d, dirs, files in os.walk(root):
        dirs[:] = [x for x in dirs if pathlib.Path(d, x) not in skip]
        for f in files:
            try:
                st = os.stat(os.path.join(d, f))
                out[os.path.relpath(os.path.join(d, f), root)] = (st.st_size, st.st_mtime_ns)
            except OSError:
                pass
    return out


def make_copy(ws, dst, slots, gdir):
    """The workspace's inputs in dst (outputs and Ghidra slot copies left out; the master Ghidra project copied)."""
    sys.path[:0] = [str(TOOL)]
    from core import toolcfg
    broker = dict((toolcfg.load(TOOL).get("ghidra_broker") or {}))
    dst.mkdir(parents=True)
    for p in ws.iterdir():
        if p.name in SKIP_TOP or p.name == "state" or p.suffix == ".log":
            continue
        if p.name == "readable":
            if (p / "names").is_dir():
                shutil.copytree(p / "names", dst / "readable" / "names")
            continue
        if p.is_dir():
            shutil.copytree(p, dst / p.name, ignore=shutil.ignore_patterns("*.lock", "*.lock~"))
        elif p.name != "project.json":
            shutil.copy2(p, dst / p.name)
    (dst / "state").mkdir()
    for p in (ws / "state").iterdir():
        if p.name in SKIP_STATE or p.name.startswith("wave_game") or p.suffix == ".log":
            continue
        (shutil.copytree if p.is_dir() else shutil.copy2)(p, dst / "state" / p.name)  # copy2: the catalog's mtime
    pj = json.loads((ws / "project.json").read_text(encoding="utf-8"))
    shutil.copytree(pathlib.Path(pj.get("ghidra_dir") or ws) / "ghidra", gdir / "ghidra",  # the master; slots: ghidra.py
                    ignore=shutil.ignore_patterns("*.lock", "*.lock~"))
    pj["ghidra_dir"] = str(gdir)
    pj["binary"] = str((ws / pj["binary"]).resolve())  # read, never copied
    pj["ghidra_broker"] = {**broker, "max_jvms": max(int(broker.get("max_jvms") or 0), slots),
                           "slots": max(int(broker.get("slots") or 0), slots), "dir": str(dst.parent / "broker")}
    (dst / "project.json").write_text(json.dumps(pj, indent=1), encoding="utf-8")
    return pj


class Cpu(threading.Thread):
    """Machine CPU use, every 2 s (psutil, when installed: core/ghidra_broker uses it the same optional way)."""

    def __init__(self):
        super().__init__(daemon=True)
        self.marks, self.stop, self.ok = [], threading.Event(), True
        try:
            self.ps = __import__("psutil")
            self.ps.cpu_percent(None)
        except ImportError:
            self.ok = False

    def run(self):
        while self.ok and not self.stop.wait(2.0):
            self.marks.append((time.monotonic(), self.ps.cpu_percent(None), self.ps.virtual_memory().used))

    def mean(self, a, b, i=1):  # i=1: mean CPU %; i=2: peak RAM in use on the machine, GB
        xs = [m[i] for m in self.marks if a <= m[0] <= b]
        return (round(sum(xs) / len(xs), 1) if i == 1 else round(max(xs) / 2**30, 2)) if xs else None


def run_bounded(cmd, seconds, env, log):
    with open(log, "a", encoding="utf-8") as f:
        return subprocess.run([PY, str(TOOL / "tools" / "bounded.py"), str(seconds), "--", PY, *map(str, cmd)],
                              stdout=f, stderr=subprocess.STDOUT, env=env, cwd=TOOL).returncode


def judge_child(argv):
    """_judge WS SAMPLE JOBS ROWS SCRATCH PHASES: translate_backlog.main, core/check timed per function, in this process."""
    ws, sample, jobs, rows, scratch, phases = argv
    os.environ["DECOMP_PROJECT"] = ws
    sys.path[:0] = [str(TOOL), str(TOOL / "tools")]
    from core import check
    import translate_backlog
    tl, rec, lock = threading.local(), {}, threading.Lock()

    def add(k, t0, **extra):
        with lock:
            r = rec.setdefault(getattr(tl, "addr", "?"), {})
            r[k] = round(r.get(k, 0.0) + time.perf_counter() - t0, 3)
            r.update(extra)

    def timed(fn, k, first_addr=False, cmd=False):
        def w(*a, **kw):
            if first_addr:
                tl.addr = kw.get("addr", a[1] if len(a) > 1 else "?")
            t0 = time.perf_counter()
            try:
                return fn(*a, **kw)
            finally:
                add(k, t0, **({"cmd": [str(x) for x in a[0]]} if cmd else {}))
        return w
    check.run_check = timed(check.run_check, "check_s", first_addr=True)
    check.build = timed(check.build, "compile_s")
    check.run_runner = timed(check.run_runner, "runner_s", cmd=True)
    sys.argv = ["translate_backlog.py", "--project", ws, "--only", sample, "--jobs", jobs, "--keep", scratch,
                "--json", rows]
    try:
        translate_backlog.main()
    finally:
        pathlib.Path(phases).write_text(json.dumps(rec), encoding="utf-8")


def runner_split(cmd, work, reps=3):
    """One judge's runner again, in parts: start (no arguments), a new copy's first start, init (no vectors: image, code
    map, fsca table), resets (header and V lines: one RAM reset each), parse (all but E lines), function (the rest)."""
    vec = pathlib.Path(cmd[4]).read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
    first = next((i for i, ln in enumerate(vec) if ln.startswith("V")), len(vec))
    files = {"empty": [], "resets": vec[:first] + [ln for ln in vec[first:] if ln.startswith("V")],
             "parse": [ln for ln in vec if not ln.startswith("E")], "full": vec}
    for k, lines in files.items():
        (work / f"{k}.txt").write_text("".join(lines), encoding="utf-8", newline="")

    def t(args, n=reps):
        xs = []
        for _ in range(n):
            t0 = time.perf_counter()
            subprocess.run(args, capture_output=True, timeout=300)
            xs.append(time.perf_counter() - t0)
        return statistics.median(xs)
    fresh = work / "fresh_runner.exe"
    shutil.copyfile(cmd[0], fresh)
    out = {"new_exe_start": round(t([str(fresh)], 1), 4), "start": t([cmd[0]])}
    for k in files:
        out[k] = t([cmd[0], *cmd[1:4], str(work / f"{k}.txt"), cmd[5], str(work / "out.txt")])
    s = {"new_exe_start": out["new_exe_start"], "start": out["start"], "init": out["empty"] - out["start"],
         "resets": out["resets"] - out["empty"], "parse": out["parse"] - out["resets"],
         "function": out["full"] - out["parse"], "whole": out["full"], "vectors": sum(ln.startswith("V") for ln in vec)}
    return {k: round(v, 4) if isinstance(v, float) else v for k, v in s.items()}


def srt(d):
    return {k: round(v, 2) for k, v in sorted(d.items(), key=lambda x: -x[1])}


def read_tsv(p):
    try:
        rows = p.read_text(encoding="utf-8").splitlines()
    except OSError:
        return {}
    head = rows[0].split("\t") if rows else []
    return {r["addr"]: r for r in (dict(zip(head, ln.split("\t"))) for ln in rows[1:]) if r.get("addr")}


def compare_harness(ws, copy, addrs):
    out = {"compared": 0, "stamp_equal": 0, **{f: 0 for f in HARNESS_FILES}, "differ": []}
    for a in addrs:
        mine, theirs = copy / "harness" / a, ws / "harness" / a
        if not (mine / "meta.json").is_file() or not (theirs / "meta.json").is_file():
            continue
        out["compared"] += 1
        m1, m2 = (json.loads((d / "meta.json").read_text(encoding="utf-8")) for d in (mine, theirs))
        out["stamp_equal"] += m1.get("oracle_stamp") == m2.get("oracle_stamp")
        for f in HARNESS_FILES:
            same = (mine / f).is_file() == (theirs / f).is_file() and (
                not (mine / f).is_file() or (mine / f).read_bytes() == (theirs / f).read_bytes())
            out[f] += same
            if not same and len(out["differ"]) < 10:
                out["differ"].append(f"{a}/{f}")
    return out


def thread_ms(per):
    """The judge's thread ms per function (translate + judge, summed over the functions judged), and translate's."""
    js = [f["judge"] for f in per if f["judge"].get("judge_s") is not None]
    n = max(1, len(js))
    return {"judged_n": len(js), "thread_ms": round(1000 * sum(j["judge_s"] + (j["translate_s"] or 0) for j in js) / n, 1),
            "translate_ms": round(1000 * sum(j["translate_s"] or 0 for j in js) / n, 1)}


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "_judge":
        return judge_child(sys.argv[2:])
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--project", required=True)
    for k, v in (("sample", ""), ("slots", 5), ("jobs", 0), ("kill-s", 300), ("prepare-s", 1380), ("judge-s", 420),
                 ("sample-ms", 10), ("runner-n", 12), ("bench-root", ""), ("set", "")):
        ap.add_argument(f"--{k}", type=type(v), default=v)
    ap.add_argument("--keep-ws", action="store_true")
    a = ap.parse_args()
    t_start = time.monotonic()
    ws = pathlib.Path(a.project).resolve()
    root = pathlib.Path(a.bench_root) if a.bench_root else (
        ws.parent if (ws.parent / ".work").is_dir() else ws) / ".work" / "bench"
    run_id = f"{socket.gethostname()}-{time.strftime('%Y%m%d-%H%M%S')}-s{a.slots}"
    copy, tmp, smp, scratch = (out := root / run_id) / "ws", out / "tmp", out / "samples", out / "judge_scratch"
    watched = root.parents[1]  # the folder holding .work/bench: the project
    gdir = watched / "bench_ghidra" / run_id
    before = snapshot(watched, (root, gdir.parent))
    pj = make_copy(ws, copy, a.slots, gdir)
    if a.set:  # the copy's own config keys (never the project's)
        pj.update(json.loads(a.set))
        (copy / "project.json").write_text(json.dumps(pj, indent=1), encoding="utf-8")
    tmp.mkdir(parents=True), smp.mkdir(parents=True)  # noqa: B018
    phase_map = json.loads((TOOL / "tools" / "bench_phases" / f"{pj['target']}.json").read_text(encoding="utf-8")) \
        if (TOOL / "tools" / "bench_phases" / f"{pj['target']}.json").is_file() else None
    if a.sample:
        sample = [x.strip() for x in pathlib.Path(a.sample.lstrip("@")).read_text(encoding="utf-8").split()
                  if x.strip() and not x.startswith("#")]
    else:
        sys.path.insert(0, str(TOOL / "tools" / "AutoOnboard"))
        import onboard_estimate as E
        cat = {f["addr"]: f for f in json.loads((copy / "state" / "catalog.json").read_text(encoding="utf-8"))["functions"]}
        sc = [x for x in E.scope(argparse.Namespace(tool=TOOL), copy) if x in cat]
        sample = sorted(x for v in E.draw(E.bands([cat[x] for x in sc])).values() for x in v)
    (lst := out / "sample.txt").write_text("".join(x + "\n" for x in sample), encoding="utf-8")
    a.jobs = a.jobs or max(1, __import__("machine_size").plan(ghidra=False)["jobs"])
    env = {k: v for k, v in os.environ.items() if k != "PYTHONDONTWRITEBYTECODE"}  # bytecode cached in the run folder
    env.update(TEMP=str(tmp), TMP=str(tmp), PYTHONPYCACHEPREFIX=str(out / "pycache"))
    if a.sample_ms > 0 and phase_map:
        env.update(TCSERVE_SAMPLE_MS=str(a.sample_ms), TCSERVE_SAMPLE_DIR=str(smp), TCSERVE_SAMPLE_INNER=phase_map["inner"])
    (cpu := Cpu()).start()
    setup_s = time.monotonic() - t_start
    log = out / "run.log"
    t0 = time.monotonic()
    rc_p = run_bounded(["-B", TOOL / "tools" / "prepare_list.py", "--project", copy, f"@{lst}", "--serve", "--slots",
                        a.slots, "--kill-s", a.kill_s, "--out", out / "prepare.tsv"], a.prepare_s, env, log)
    t1 = time.monotonic()
    rc_j = run_bounded(["-B", __file__, "_judge", copy, f"@{lst}", a.jobs, out / "judge_rows.json", scratch,
                        out / "judge_phases.json"], a.judge_s, env, log)
    t2 = time.monotonic()
    cpu.stop.set()
    jp = json.loads((out / "judge_phases.json").read_text(encoding="utf-8")) if (out / "judge_phases.json").is_file() else {}
    rows = {r["addr"]: r for r in json.loads((out / "judge_rows.json").read_text(encoding="utf-8"))["rows"]} \
        if (out / "judge_rows.json").is_file() else {}
    splits = []
    with_cmd = sorted(x for x in jp if jp[x].get("cmd"))
    for x in with_cmd[::max(1, len(with_cmd) // max(1, a.runner_n))][:a.runner_n]:
        w = out / "runner_split" / x
        w.mkdir(parents=True)
        try:
            splits.append(dict(addr=x, **runner_split(jp[x]["cmd"], w)))
        except (OSError, subprocess.SubprocessError, IndexError) as e:
            splits.append({"addr": x, "error": repr(e)[:200]})
    tsv = read_tsv(out / "prepare.tsv")
    timing = {}
    for ln in (copy / "state" / "prepare_timing.jsonl").read_text(encoding="utf-8").splitlines() \
            if (copy / "state" / "prepare_timing.jsonl").is_file() else []:
        r = json.loads(ln) if ln.strip() else None  # --prepare-s can cut prepare short, leaving a blank line
        timing.update({r["addr"]: r} if r else {})
    per, busy, phases_sum, passes_sum, kinds_sum, marks, open_split = [], {}, {}, {}, {}, {}, {}
    for x in sample:
        r, ph = timing.get(x) or {}, (timing.get(x) or {}).get("phases") or {}
        summ = json.loads((copy / "harness" / x / "oracle_summary.json").read_text(encoding="utf-8")) \
            if (copy / "harness" / x / "oracle_summary.json").is_file() else {}
        st = (tsv.get(x) or {}).get("state", "no row")
        f = {"addr": x, "state": "hit limit" if st == "timeout" else st, "slot": r.get("slot"),
             "total_s": ph.get("total"), "at": r.get("at"), "phases": ph, "steps": (summ.get("work") or [None, None])[0],
             "runs": (summ.get("work") or [None, None])[1]}
        s = sampled(smp / f"{x}.txt", phase_map, ph.get("script")) if phase_map else None
        if s:
            f.update(s)
            fold(marks, s)  # every sample by mark (bench_samples), and GC time
            if f["steps"] is None and len(s.get("counters", {}).get("work") or []) == 2:  # killed: the sampler's last read
                f["steps"], f["runs"], f["counts_from"] = *s["counters"]["work"], "sampler"
            for k, v in s["passes"].items():
                passes_sum[k] = passes_sum.get(k, 0) + v
            for k, v in s["kinds"].items():
                kinds_sum[k] = kinds_sum.get(k, 0) + v
        for k, v in ph.items():  # project and program are open's two halves (core/prepare_timing): kept apart
            d = open_split if k in ("project", "program") else phases_sum
            d[k] = round(d.get(k, 0) + v, 1)
        if r.get("slot") is not None:
            busy[r["slot"]] = busy.get(r["slot"], 0) + (ph.get("total") or 0)
        jr, jx = rows.get(x) or {}, jp.get(x) or {}
        f["judge"] = {"verdict": jr.get("verdict"), "translate_s": jr.get("translate_s"), "judge_s": jr.get("judge_s"),
                      "compile_s": jx.get("compile_s"), "runner_s": jx.get("runner_s"), "check_s": jx.get("check_s")}
        if jr.get("judge_s") is not None and jx.get("check_s") is not None:
            f["judge"]["rest_s"] = round(jr["judge_s"] - (jx.get("compile_s") or 0) - (jx.get("runner_s") or 0), 3)
        per.append(f)
    states = {k: sum(f["state"] == k for f in per) for k in {f["state"] for f in per}}
    place, jvms = {}, [f["phases"]["jvm"] for f in per if "open" in f["phases"] and "jvm" in f["phases"]]
    for f in sorted((f for f in per if f["slot"] is not None and f["at"]), key=lambda f: (f["slot"], f["at"])):
        f["req"] = place[f["slot"]] = 1 if "open" in f["phases"] else place.get(f["slot"], 0) + 1  # place on its JVM
    closes = {}  # core/ghidra_server's close reasons, numbers and seconds dropped
    cl = copy / "state" / "ghidra_serve_closes.log"
    for ln in cl.read_text(encoding="utf-8").splitlines() if cl.is_file() else []:
        k = __import__("re").sub(r"[\d.]+", "N", ln.split("\t")[4] if ln.count("\t") >= 4 else ln)[:80]
        closes[k] = closes.get(k, 0) + 1

    def med(k):
        xs = [f["judge"][k] for f in per if f["judge"].get(k) is not None]
        return round(statistics.median(xs), 3) if xs else None
    ok_splits = [s for s in splits if "error" not in s]
    split_med = {k: round(statistics.median(s[k] for s in ok_splits), 4) for k in
                 ("new_exe_start", "start", "init", "resets", "parse", "function", "whole", "vectors")} if ok_splits else {}
    pw, jw = t1 - t0, t2 - t1
    res = {"run": run_id, "host": socket.gethostname(), "workspace": str(ws), "target": pj["target"],
           "functions": len(sample), "slots": a.slots, "jobs": a.jobs, "kill_s": a.kill_s, "sample_ms": a.sample_ms, "set": a.set,
           "jvm_env": {k: os.environ.get(k) for k in ("GHIDRA_HEADLESS_MAXMEM", "GHIDRA_HEADLESS_JAVA_OPTIONS")},
           **{k: {"env": os.environ.get(v) == "1", "config": pj.get(c, json.loads((TOOL / "config.json").read_text(
               encoding="utf-8")).get(c))} for k, v, c in SWITCHES},  # TcCtxCap, TcMemo (core/ghidra_server.jvm_env)
           "per_min": round(len(sample) / ((pw + jw) / 60), 2) if pw + jw > 0 else None, "setup_s": round(setup_s, 1),
           "exit": {"prepare": rc_p, "judge": rc_j},
           "prepare": {"wall_s": round(pw, 1), "states": states, "cpu_pct": cpu.mean(t0, t1), "ram_peak_gb": cpu.mean(t0, t1, 2),
                       "busy_share": {str(k): round(v / pw, 3) for k, v in sorted(busy.items())} if pw else {},
                       "phases_sum": phases_sum, "open_split": open_split, "closes": closes,
                       # function seconds without the warm gate's and the broker's waits (in "jvm"): each start
                       # counted at the fastest JVM launch of the run
                       "function_s_sum": round(phases_sum.get("total", 0) - sum(jvms) + len(jvms) * min(jvms or [0]), 1),
                       "passes_sum": srt(passes_sum), "kinds_sum": srt(kinds_sum),
                       "runs_sum": sum(f["runs"] or 0 for f in per), "steps_sum": sum(f["steps"] or 0 for f in per),
                       "marks": {k: srt(v) if isinstance(v, dict) else v for k, v in marks.items()},
                       "server_starts": sum(1 for x in timing.values() if "startup" in (x.get("marks") or {})),
                       "slowest": sorted(per, key=lambda f: -(f["total_s"] or 0))[:5]},
           "judge": {"wall_s": round(jw, 1), "cpu_pct": cpu.mean(t1, t2), "runner_split_n": len(ok_splits),
                     **thread_ms(per),
                     "median": {k: med(k) for k in ("translate_s", "compile_s", "runner_s", "rest_s", "judge_s")},
                     "runner_split_median": split_med, "runner_split": splits},
           "bytes": {"harness": du(copy / "harness") + du(copy / "packets"),
                     "judge_scratch": du(scratch) + du(copy / "build") + du(copy / "runs"),
                     "ghidra_copies": du(gdir)},
           "cpu_measured": cpu.ok, "per_function": per}
    after = snapshot(watched, (root, gdir.parent))
    changed = sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))
    res["guards"] = {"harness_vs_project": compare_harness(ws, copy, sample), "changed_outside_n": len(changed),
                     "changed_outside": changed[:20], "watched": str(watched)}
    (out / "bench.json").write_text(json.dumps(res, indent=1) + "\n", encoding="utf-8")
    text = summary_text(res)
    (out / "bench.txt").write_text(text, encoding="utf-8")
    shutil.make_archive(str(out / "samples"), "zip", smp) if any(smp.iterdir()) else None  # the raw sampler files
    if not a.keep_ws:
        for d in (copy, tmp, smp, scratch, out / "runner_split", out / "broker", out / "pycache", gdir):
            shutil.rmtree(d, ignore_errors=True)
        gdir.parent.rmdir() if gdir.parent.is_dir() and not any(gdir.parent.iterdir()) else None
    print(text + f"written: {out / 'bench.json'}")
    return 0 if rc_p in (0, 1) and rc_j == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
