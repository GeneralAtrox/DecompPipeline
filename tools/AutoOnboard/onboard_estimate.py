"""tools/AutoOnboard/autoonboard.py's estimate stage:  a stratified sample of the workspace's scope is prepared (tools/prepare_list.py)
and translated and judged (tools/translate_backlog.py --record), and the whole scope's hours, translator PASS share and
disk are projected from it, with a range. Console-free: any workspace DP's prepare and translator stage take.

Sample: the scope (tools/wave_game.py's step 1 list, so the estimate covers what the translate stage will run) sorted
by instruction count and cut into BANDS bands of equal size; a seeded draw of the same number from each band. Every
band is the same share of the scope, so the projection weights each band's mean by its count.
Projection, per band b with N_b functions and the sample's per-function seconds: prepare hours sum(N_b * mean_b(prepare
total_s, state/prepare_timing.jsonl)) / slots, translate hours sum(N_b * mean_b(translate_s + judge_s)) / jobs, times
the sample's own measured wall over that model of the sample (JVM starts, queueing) when both phases ran whole in this
run. The range is the 10th to 90th percentile of REPS bootstrap draws within each band (seeded). Disk: the sample's mean
bytes per function under harness/, packets/, runs/, build/ and matched/, times the scope.
The PASS share's range is also widened to the sample's 95% Wilson score interval (pass_range): a bootstrap of a sample
with no FAIL is 100-100, which a finite sample cannot show (60 of 60 PASS still allows about 6% FAIL; the rule of three
gives 5%). Taken over the whole sample, not per band: an approximation, wider rather than narrower.
What it does not cover: agent attempts (none run here) and functions whose prepare fails (counted, not projected).
Several programs (a Dreamcast game with workspaces decomp, decomp-MAIN, ...; onboard_dc_multi.programs, largest first): the estimate
is made for each program workspace, each with its own sample and files (.work/onboard/estimate_detail<_NAME>.json; the boot
file's keeps the plain name), and the verdict is the game's total (scope, hours, GB and PASS share added up, ranges added)
with one row per program. A stage that stops part way resumes at the first program with no detail file of this run
(.work/onboard/estimate_progress.json, removed when the stage ends). One program: exactly the estimate above.
The translate stage is in onboard_translate.py.

Nearest existing: targets/xbox360_ppc/tools/proof_pick.py sample - five size bands drawn in turn too, but it picks roots
whose 4-call closure fits a budget (Xbox 360 catalog_inputs fields, ghidra_setup.closure), so its bands are not shares
of the scope and cannot be projected from; docs/proofs/2026-10-30/gc-tx/pick.py (branch x360-judge-codeptr) draws from
overlapping shape groups (float, jump table, ...) for test coverage, with no counts to weigh by. tools/wave_game.py
--only runs a sample through the whole route and keeps hours per step, not per function, and its state would mark
steps done for the full pass.
"""
import json
import pathlib
import random
import subprocess
import sys
import time

import onboard_dc_multi as M
import onboard_stages as S

BANDS, SAMPLE, SLOTS, JOBS, REPS, SEED = 5, 60, 2, 4, 400, 20261115  # SLOTS, JOBS: an estimate file without its own


def fmt(t, k=1):
    return f"{t[0]:.{k}f} ({t[1]:.{k}f}-{t[2]:.{k}f})"


def machine():
    """(slots, jobs) for the estimate's prepare and judge runs: sized to this machine (tools/machine_size.plan, the
    same numbers tools/wave_game.py's translate stage takes), printed on stderr."""
    import machine_size
    p = machine_size.plan(json.loads((pathlib.Path(__file__).resolve().parents[2] / "config.json").read_text(
        encoding="utf-8")), overlap=False)  # its prepare and judge runs are one after the other
    machine_size.say("onboard estimate", p, slots=(p["slots"], False), jobs=(p["jobs"], False))
    return max(1, p["slots"]), max(1, p["jobs"])
PREPARE_S, TRANSLATE_S = 1800, 900  # together under one 50-minute wait; prepare_list and the judge resume
ROOTS = ("harness", "packets", "runs", "build")


def bands(funcs, k=BANDS):
    """[[addr, ...] per band]: the scope by (instructions, address) cut into k bands of (nearly) equal size."""
    order = [f["addr"] for f in sorted(funcs, key=lambda f: (f.get("insns", 0), f["addr"]))]
    return [order[i * len(order) // k:(i + 1) * len(order) // k] for i in range(k)]


def draw(bs, n=SAMPLE, seed=SEED):
    """{band index: sorted sample} with n // len(bs) (at least 2, at most the band) from each band."""
    rng, per = random.Random(seed), max(2, n // len(bs))
    return {i: sorted(rng.sample(b, min(per, len(b)))) for i, b in enumerate(bs) if b}


def _pct(xs, q):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(q * len(xs)))]


def project(sizes, per, slots=SLOTS, jobs=JOBS, calib=1.0, reps=REPS, seed=SEED):
    """sizes {band: N_b}; per {band: [{"prepare_s", "translate_s", "pass", "bytes"}, ...]}. The projection and its
    range: hours, PASS share and GB, each (point, low, high)."""
    def one(sample):
        p = sum(sizes[b] * _mean([r["prepare_s"] for r in rs if r["prepare_s"] is not None]) for b, rs in sample.items())
        t = sum(sizes[b] * _mean([r["translate_s"] for r in rs]) for b, rs in sample.items())
        n = sum(sizes[b] for b in sample)
        return ((p / slots + t / jobs) * calib / 3600,
                sum(sizes[b] * _mean([r["pass"] for r in rs]) for b, rs in sample.items()) / max(n, 1),
                sum(sizes[b] * _mean([r["bytes"] for r in rs]) for b, rs in sample.items()) / 2**30)
    rng, point = random.Random(seed), one(per)
    boots = [one({b: [rng.choice(rs) for _ in rs] for b, rs in per.items() if rs}) for _ in range(reps)]
    return {k: (round(point[i], 3), round(_pct([x[i] for x in boots], 0.1), 3), round(_pct([x[i] for x in boots], 0.9), 3))
            for i, k in enumerate(("hours", "pass", "GB"))}


def wilson(k, n, z=1.96):
    """The Wilson score interval (low, high) of k successes in n: never 1-1 or 0-0 for a finite n."""
    if n <= 0:
        return 0.0, 1.0
    p, d = k / n, 1 + z * z / n
    mid, half = (p + z * z / (2 * n)) / d, z * ((p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5) / d
    return (0.0 if k == 0 else max(0.0, mid - half)), (1.0 if k == n else min(1.0, mid + half))


def pass_range(point, lo, hi, k, n):
    """The PASS share's (point, low, high): the bootstrap range widened to the sample's Wilson interval."""
    wl, wh = wilson(k, n)
    return round(point, 3), round(min(lo, wl), 3), round(max(hi, wh), 3)


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else 0.0


def du(path):
    if path.is_file():
        return path.stat().st_size
    return sum(q.stat().st_size for q in path.rglob("*") if q.is_file()) if path.is_dir() else 0


def scope(ctx, ws):
    """tools/wave_game.py's step 1 list (in-scope catalog functions not tiered "excluded"), in a child process."""
    r = subprocess.run([sys.executable, "-B", str(ctx.tool / "tools" / "wave_game.py"), "_scope", str(ws)],
                       capture_output=True, text=True, timeout=1800, cwd=ctx.tool)
    if r.returncode:
        raise S.StageError(f"wave_game.py _scope failed: {r.stderr.strip()[-300:]}", ["the scope list"],
                           f"py -3.12 tools/wave_game.py _scope {ws}")
    return json.loads(r.stdout.strip().splitlines()[-1])


def timings(ws, addrs, since):
    """{addr: total_s} of each listed function's latest prepare ending after `since` (state/prepare_timing.jsonl)."""
    out, f = {}, ws / "state" / "prepare_timing.jsonl"
    if f.is_file():
        for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("addr") in addrs and r.get("at", 0) >= since and r.get("ok"):
                out[r["addr"]] = (r.get("phases") or {}).get("total")
    return out


def sample_prepares(ws, sample, t0):
    """(this run's prepare times, every prepare time) of the sample. A re-run keeps the harnesses an earlier run made and
    prepares nothing, so the projection takes every recorded time; only the calibration needs this run's own walls."""
    return timings(ws, set(sample), t0 - 1), timings(ws, set(sample), 0)


class Estimate(S.Built):
    tools = ("tools/prepare_list.py", "tools/translate_backlog.py", "tools/wave_game.py", "tools/jobreg.py",
             "tools/bounded.py")

    def calls(self, ctx):
        return [f"tools/wave_game.py _scope WS; a seeded {SAMPLE}-function draw from {BANDS} size bands",
                f"tools/jobreg.py run -- tools/bounded.py {PREPARE_S} -- tools/prepare_list.py --project WS @sample "
                "--serve --slots N (N, J: tools/machine_size.plan, sized to the machine)",
                f"tools/jobreg.py run -- tools/bounded.py {TRANSLATE_S} -- tools/translate_backlog.py --project WS "
                f"--only @sample --jobs J --record --json ROWS (rows reduced into estimate_detail.json, then deleted)"]

    def run(self, ctx):
        progs = M.programs(ctx.project, ctx.console)
        if len(progs) == 1:
            return self.run_ws(ctx)[0]
        mark = ctx.project / S.STATE_DIR / "estimate_progress.json"  # the programs this stage has finished (resume)
        done = json.loads(mark.read_text(encoding="utf-8")) if mark.is_file() else {}
        for p in progs:
            if p.ws.name in done and (ctx.project / S.STATE_DIR / f"estimate_detail{p.tag}.json").is_file():
                continue
            try:
                done[p.ws.name] = self.run_ws(M.view(ctx, p))[1]
            except S.StageError as e:
                raise S.StageError(f"{p.path} ({p.ws.name}): {e}", e.missing, e.supply, e.status, e.numbers)
            mark.write_text(json.dumps(done), encoding="utf-8", newline="\n")
        mark.unlink()
        return combine(ctx, progs, [done[p.ws.name] for p in progs])

    def run_ws(self, ctx):
        """(the verdict body, a summary for combine) of the estimate over one workspace, S.ws_of(ctx); its files are named
        with ctx.tag ("" for <project>/decomp)."""
        ws, state, tag = S.ws_of(ctx), ctx.project / S.STATE_DIR, getattr(ctx, "tag", "")
        cat = {f["addr"]: f for f in json.loads((ws / "state" / "catalog.json").read_text(encoding="utf-8"))["functions"]}
        sc = [a for a in scope(ctx, ws) if a in cat]
        if not sc:
            raise S.StageError(f"{ws}: the scope is empty", ["functions in scope"], "game_end in project.json")
        bs = bands([cat[a] for a in sc])
        picks = draw(bs)
        sample = sorted(a for v in picks.values() for a in v)
        lst = state / f"estimate_sample{tag}.txt"
        lst.write_text("".join(a + "\n" for a in sample), encoding="utf-8")
        slots, jobs = machine()
        t0 = time.time()
        rc, tail = S.run_tool(ctx, "estimate", ["tools/prepare_list.py", "--project", ws, f"@{lst}", "--serve",
                                                "--slots", slots, "--out", state / f"estimate_prepare{tag}.tsv"], PREPARE_S,
                              why=f"onboard estimate of {ctx.name}: prepare a {len(sample)}-function sample",
                              produces=ws / "harness" / sample[0])
        prep_wall = time.time() - t0
        if rc not in (0, 1):  # 1: some prepares failed (counted below); anything else stopped the run
            raise S.StageError(f"prepare_list.py exited {rc}: {' | '.join(tail[-3:])}", ["the sample's harnesses"],
                               f"read {S.log_path(ctx, 'estimate')}; a run again resumes (prepare_list keeps them)")
        rows_f, t1 = state / f"estimate_rows{tag}.json", time.time()
        rc, tail = S.run_tool(ctx, "estimate", ["tools/translate_backlog.py", "--project", ws, "--only", f"@{lst}",
                                                "--jobs", jobs, "--record", "--json", rows_f], TRANSLATE_S,
                              why=f"onboard estimate of {ctx.name}: translate and judge the sample", produces=rows_f)
        tx_wall = time.time() - t1
        if rc or not rows_f.is_file():
            raise S.StageError(f"translate_backlog.py exited {rc}: {' | '.join(tail[-3:])}", ["the sample's verdicts"],
                               f"read {S.log_path(ctx, 'estimate')}")
        rows = {r["addr"]: r for r in json.loads(rows_f.read_text(encoding="utf-8"))["rows"]}
        rows_f.unlink()
        fresh, prep = sample_prepares(ws, sample, t0)
        if not prep:
            raise S.StageError(f"none of the {len(sample)} sample functions has a prepare: {' | '.join(tail[-3:])}",
                               ["the sample's harnesses"], f"read {S.log_path(ctx, 'estimate')} and "
                               f"{ws / 'state' / 'prepare_timing.jsonl'}: the cause is around the functions (Ghidra)")
        band_of = {a: b for b, v in picks.items() for a in v}
        per = {b: [] for b in picks}
        for a in sample:
            r = rows.get(a, {})
            tx = (r.get("translate_s") or (r.get("translator") or {}).get("translate_s") or 0) + (r.get("judge_s") or 0)
            per[band_of[a]].append({"addr": a, "prepare_s": prep.get(a), "translate_s": tx,
                                    "pass": 1.0 if r.get("verdict") == "PASS" else 0.0, "verdict": r.get("verdict"),
                                    "bytes": sum(du(ws / d / a) for d in ROOTS) + du(ws / "matched" / f"{a}.c")})
        model = (sum(x["prepare_s"] or 0 for v in per.values() for x in v) / slots
                 + sum(x["translate_s"] for v in per.values() for x in v) / jobs)
        whole = len(fresh) == len(sample)  # every sample function prepared in this run: the walls are the sample's own
        calib = (prep_wall + tx_wall) / model if whole and model > 0 else 1.0
        sizes = {b: len(bs[b]) for b in picks}
        got = project(sizes, per, slots=slots, jobs=jobs, calib=calib)
        judged = [x for v in per.values() for x in v if x["verdict"]]
        got["pass"] = pass_range(*got["pass"], int(sum(x["pass"] for x in judged)), len(judged))
        verdicts = {}
        for v in per.values():
            for x in v:
                verdicts[x["verdict"] or "no row"] = verdicts.get(x["verdict"] or "no row", 0) + 1
        est = {"scope": len(sc), "sample": len(sample), "bands": [{"functions": len(b), "insns": [
            cat[b[0]].get("insns"), cat[b[-1]].get("insns")]} for b in bs], "seed": SEED, "slots": slots, "jobs": jobs,
            "prepared_now": len(fresh), "prepared_before": len(prep) - len(fresh),
            "prepare_wall_s": round(prep_wall, 1), "translate_wall_s": round(tx_wall, 1),
            "model_s": round(model, 1), "calibration": round(calib, 3), "verdicts": verdicts, "projection": got,
            "per_function": per, "covers": "Ghidra prepare + translator + judge; no agents; failed prepares not projected"}
        (state / f"estimate_detail{tag}.json").write_text(json.dumps(est, indent=1) + "\n", encoding="utf-8", newline="\n")
        h, p, g = got["hours"], got["pass"], got["GB"]
        return {"numbers": {"scope": len(sc), "sample": len(sample), "projected hours": fmt(h),
                            "translator PASS": f"{p[0]:.0%} ({p[1]:.0%}-{p[2]:.0%})",
                            "FAIL at most (95%)": f"{1 - p[1]:.0%}", "projected GB": fmt(g, 2),
                            "sample verdicts": ", ".join(f"{k} {v}" for k, v in sorted(verdicts.items())),
                            "calibration": round(calib, 2)},
                "paths": {"estimate": str(state / f"estimate_detail{tag}.json"), "sample": str(lst)},
                "message": (f"{len(sc)} functions in scope: about {h[0]:.1f} h ({h[1]:.1f}-{h[2]:.1f}) of prepare and "
                            f"translation on {slots} slots and {jobs} jobs, translator PASS {p[0]:.0%} "
                            f"({p[1]:.0%}-{p[2]:.0%}: up to {1 - p[1]:.0%} may FAIL), {g[0]:.2f} GB; from a "
                            f"{len(sample)}-function sample. Agents for the FAILs are not in it"),
                "next": [f"Plan the translate stage's disk ({g[2]:.2f} GB at most by the sample) and time "
                         f"({h[2]:.1f} h at most) on the build box"] + ([
                             "Over 5 GB: cut the run down first (CLAUDE.md)"] if g[2] > 5 else [])}, {
            "scope": len(sc), "sample": len(sample), "hours": h, "pass": p, "GB": g, "verdicts": verdicts}


def combine(ctx, progs, sums):
    """The verdict body for a game of several programs: scope, hours, GB and the sample's verdicts added up (each range's
    ends added too: a wider range than the programs' independent one), the PASS share weighted by scope, and a row per
    program. Also written, with the rows, to .work/onboard/estimate_detail_game.json."""
    scope = sum(s["scope"] for s in sums)
    tot = {k: [sum(s[k][i] for s in sums) for i in range(3)] for k in ("hours", "GB")}
    tot["pass"] = [sum(s["pass"][i] * s["scope"] for s in sums) / scope for i in range(3)]
    verdicts = {}
    for s in sums:
        for k, v in s["verdicts"].items():
            verdicts[k] = verdicts.get(k, 0) + v
    rows = [{"program": p.path, "workspace": p.ws.name, "scope": s["scope"], "sample": s["sample"],
             "projected hours": fmt(s["hours"]), "translator PASS": f"{s['pass'][0]:.0%} ({s['pass'][1]:.0%}-{s['pass'][2]:.0%})",
             "projected GB": fmt(s["GB"], 2)} for p, s in zip(progs, sums)]
    h, pa, g = tot["hours"], tot["pass"], tot["GB"]
    out = ctx.project / S.STATE_DIR / "estimate_detail_game.json"
    out.write_text(json.dumps({"total": {"scope": scope, **tot}, "programs": rows}, indent=1) + "\n", encoding="utf-8", newline="\n")
    return {"numbers": {"scope": scope, "sample": sum(s["sample"] for s in sums), "projected hours": fmt(h),
                        "translator PASS": f"{pa[0]:.0%} ({pa[1]:.0%}-{pa[2]:.0%})", "FAIL at most (95%)": f"{1 - pa[1]:.0%}",
                        "projected GB": fmt(g, 2), "sample verdicts": ", ".join(f"{k} {v}" for k, v in sorted(verdicts.items())),
                        "programs": rows},
            "paths": {"estimate": str(out), **{f"estimate {p.ws.name}": str(ctx.project / S.STATE_DIR / f"estimate_detail{p.tag}.json")
                                              for p in progs}},
            "message": f"{scope} functions in scope over {len(progs)} programs: about {h[0]:.1f} h ({h[1]:.1f}-{h[2]:.1f}) of "
                       f"prepare and translation, translator PASS {pa[0]:.0%} ({pa[1]:.0%}-{pa[2]:.0%}), {g[0]:.2f} GB; per "
                       "program: " + "; ".join(f"{r['program']} {r['scope']} functions, {r['projected hours']} h, PASS "
                                               f"{r['translator PASS']}" for r in rows) + ". Agents for the FAILs are not in it",
            "next": [f"Plan the translate stage's disk ({g[2]:.2f} GB at most by the samples) and time "
                     f"({h[2]:.1f} h at most) on the build box"] + (["Over 5 GB: cut the run down first (CLAUDE.md)"] if g[2] > 5 else [])}
