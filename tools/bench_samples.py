"""The TcServe stack sampler's file for one function (core/ghidra_serve/TcServe.java Sampler), folded for
tools/bench_rawc.py: the script phase by pass and by kind (the target's tools/bench_phases/<target>.json), the top
innermost frames, every sample by its mark, and the oracle's counters as the sampler last read them, so a prepare
killed at its limit still has its runs, steps, tries and the tries that ended at the step limit or the call cap.

frames: "script", the samples outside every frame bench_phases names (the kind "script code"), by the innermost
script method and the frame it called ("TcExit.halts > ListingDB.getInstructionAt"); "emulation", the samples
under EmulatorHelper.step or run, by the innermost frame of all; "thrown", the samples building an exception
(Throwable.fillInStackTrace or <init> innermost), by its class and the 14 frames above its constructors. Each is a list of [name, samples], TOP_N
long.
marks (every sample, not a top list; files with the "@mark" field only): "emulation", the samples under
EmulatorHelper.step or run by phase (decode, generation, tracker, execution, breakpoints, access; "unmarked" when no
marked frame is on the stack); "access", every sample in EmulatorHelper's register and memory reads and writes, by the
innermost script method (the Tc method that asked; "-" for Ghidra's own).
counters: {"work": [steps, runs], "tried": [dev, hidden], "valid": [dev, hidden], "ended": [step limit, call cap],
"overtime": [1 in the overtime rescue], "gc": [ms, collections] of this request}; "ended" counts the pass then running
(the overtime rescue's own after it starts). "jvm": the JVM's input arguments. A file from before the counters, the
top/call fields or the mark reads as before, without them.

summary_text: bench.txt from bench.json, its first lines the figures that repeat run to run (script and function
seconds summed, the judge's thread ms per function: 0.1 to 0.4%; functions/min is set by the longest function).

runner_split: one judge's runner again, in parts (moved from tools/bench_rawc.py with the warm-up lines).

Nearest existing: tools/bench_rawc.py sampled(), summary_text() - moved here and extended, as bench_rawc.py is at the
400-line limit.
"""
TOP_N = 15
EMULATION = ("EmulatorHelper.step", "EmulatorHelper.run")


def srt(d):
    return {k: round(v, 2) for k, v in sorted(d.items(), key=lambda x: -x[1])}


def top(d, n=TOP_N):
    return [[k, v] for k, v in sorted(d.items(), key=lambda x: -x[1])[:n]]


def add(d, k, n):
    d[k] = d.get(k, 0) + n


def sampled(path, phase_map, base_s):
    """{"samples", "ms", "passes", "kinds": {name: s}, "frames", "marks", "counters", "jvm"} of a sampler file; base_s
    spreads the shares (None: count x interval). None when there is no file."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    ms, total = int(lines[0].split()[1]), int(lines[1].split()[1])
    scale = (base_s / total) if base_s and total else ms / 1000
    passes, kinds, script, emul, thrown, counters = {}, {}, {}, {}, {}, {}
    phase, access, jvm = {}, {}, None
    for ln in lines[2:]:
        if ln.startswith("# jvm"):
            jvm = ln[6:]
            continue
        if ln.startswith("# "):
            name, *vals = ln[2:].split()
            counters[name] = [int(v) for v in vals if v.lstrip("-").isdigit()]
            continue
        key, n = ln.rsplit("\t", 1)
        n = int(n)
        outer, own, inner, *rest = key.split("|")
        frame, call = (rest + ["-", "-"])[:2]  # older files lack the last fields
        more = rest[2:]
        mark = more.pop(0)[1:] if more and more[0].startswith("@") else None
        exc = more[0] if more else ""
        if exc:
            add(thrown, exc, n)
        p = phase_map["passes"].get(outer, phase_map["other_pass"])
        k = next((name for pre, name in phase_map["kinds"] if inner.startswith(pre)), phase_map["other_kind"])
        add(passes, p, n * scale)
        add(kinds, k, n * scale)
        if k == phase_map["other_kind"]:
            add(script, f"{own} > {call}", n)
        elif inner.startswith(EMULATION):
            add(emul, frame, n)
        if mark is not None and inner.startswith(EMULATION):
            add(phase, "unmarked" if mark == "-" else mark, n)
        if mark == "access":
            add(access, own, n)
    out = {"samples": total, "ms": ms, "passes": srt(passes), "kinds": srt(kinds)}
    if script or emul:
        out["frames"] = {"script": top(script), "emulation": top(emul), "thrown": top(thrown)}
    if phase or access:
        out["marks"] = {"emulation": srt(phase), "access": srt(access)}
    if counters:
        out["counters"] = counters
    if jvm is not None:
        out["jvm"] = jvm
    return out


def fold(acc, s):
    """Adds one function's sampled() marks and GC counters into acc (bench.json prepare "marks"): {"emulation",
    "access": {name: samples}, "gc": [ms, collections], "jvm": [distinct argument lines]}."""
    for part in ("emulation", "access"):
        for k, v in ((s.get("marks") or {}).get(part) or {}).items():
            add(acc.setdefault(part, {}), k, v)
    g = (s.get("counters") or {}).get("gc") or []
    if len(g) == 2:
        acc["gc"] = [a + b for a, b in zip(acc.get("gc", [0, 0]), g)]
    if s.get("jvm") is not None and s["jvm"] not in acc.setdefault("jvm", []):
        acc["jvm"].append(s["jvm"])
    return acc


def runner_split(cmd, work, reps=3):
    """One judge's runner again, in parts: start (no arguments), a new copy's first start, init (no vectors: image, code
    map, fsca table), resets (header and V lines: one RAM reset each), parse (all but E lines), function (the rest)."""
    import pathlib, shutil, statistics, subprocess, time  # noqa: E401  (moved here from tools/bench_rawc.py)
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


def summary_text(r):
    p, j, b, g = r["prepare"], r["judge"], r["bytes"], r["guards"]
    lines = [f"Raw C benchmark {r['run']}: {r['functions']} functions, {r['slots']} slots, {r['jobs']} jobs, "
             f"kill {r['kill_s']} s",
             f"repeats (compare these): script s sum {p['phases_sum'].get('script', 0):.1f}, function s sum "
             f"{p.get('function_s_sum', p['phases_sum'].get('total', 0)):.1f} (no JVM waits), judge thread ms per function {j.get('thread_ms')} (translate "
             f"{j.get('translate_ms')}, {j.get('judged_n')} judged); steps {p['steps_sum']}, runs {p['runs_sum']}",
             f"functions/min {r['per_min']} (prepare {p['wall_s']:.0f} s + judge {j['wall_s']:.0f} s; set-up "
             f"{r['setup_s']:.0f} s and runner replays not counted)",
             f"prepare: {', '.join(f'{k} {v}' for k, v in sorted(p['states'].items()))}; slot busy share "
             f"{' '.join(f'{v:.2f}' for v in p['busy_share'].values())}; CPU {p['cpu_pct']}% / judge {j['cpu_pct']}%",
             f"prepare phases (s, sum): {', '.join(f'{k} {v:.0f}' for k, v in p['phases_sum'].items())}; open's "
             f"halves {p.get('open_split')}; server closes {p.get('closes')}",
             f"script by pass (s): {', '.join(f'{k} {v:.0f}' for k, v in list(p['passes_sum'].items())[:8])}",
             f"script by kind (s): {', '.join(f'{k} {v:.0f}' for k, v in list(p['kinds_sum'].items())[:8])}",
             f"judge per function (median s): {', '.join(f'{k} {v}' for k, v in j['median'].items())}",
             f"runner (median s over {j['runner_split_n']}): "
             f"{', '.join(f'{k} {v}' for k, v in j['runner_split_median'].items())}",
             f"bytes: harness {b['harness'] / 2**20:.1f} MB, judge scratch {b['judge_scratch'] / 2**20:.1f} MB, Ghidra "
             f"copies {b['ghidra_copies'] / 2**20:.0f} MB (set-up)",
             f"guards: harness vs project {g['harness_vs_project']}; files changed outside the run folder: "
             f"{g['changed_outside_n']}"]
    w = r.get("warm") or {}
    if w:
        lines.append(f"warm-up (not timed): toolchain {w.get('toolchain_s')} s {w.get('toolchain')}; one prepare outside the "
                     f"sample ({w.get('addr')}) {w.get('prepare_s')} s rc {w.get('rc')}")
    for k, v in (p.get("errors") or {}).items():
        lines.append(f"prepare {k}: {v['n']}, first: {v['first']}")
    lines += ["  log: " + ln for ln in p.get("log_tail") or []]
    lines += [f"  slowest {s['addr']}: {s['state']} {s['total_s']} s; " + ", ".join(
        f"{k} {v:.0f}" for k, v in list((s.get("passes") or {}).items())[:4]) for s in p["slowest"]]
    return "\n".join(lines) + "\n"
