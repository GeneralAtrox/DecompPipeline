"""Judge ppc-translate's C with DecompPipeline's judge, unchanged (the gamecube_ppc target's run_check: lint, MSVC
build, run every test vector of the prepared harness, compare with the Ghidra p-code oracle's expected results).

Nothing here starts Ghidra: the harnesses (test vectors and expected results) are the ones already prepared in the
workspace. The workspace is only read: its judge inputs (project.json, the binary, state/code_ranges.txt,
state/msvc_env.json, state/function_bodies.txt, and each function's harness/ and packets/) are copied into a
mirror workspace under --out, and DP runs there (its builds write into the mirror, never into the game folder).

A harness the proof refused (meta.json "unsupported", e.g. vector generation out of time) or with a set of no valid
vectors has nothing to judge: it is ERROR "harness refused: <why>", never FAIL at compare 0/0, so the totals keep
wrong C apart from missing vectors (the Xbox 360 dp_judge's REFUSED / NO_VECTORS rule). A FAIL with no wrong vector,
only a set under min_valid_vectors, stays FAIL with a note saying so.

usage: python tools/dp_judge.py --ws <workspace> --out <dir> [--only a,b] [--jobs N (default: sized to the machine)] [--baseline] [--all]
  --baseline: judge the workspace's matched (agent-written) C instead of the translation
  --all: every function with a harness, not only the matched ones
"""
import argparse
import concurrent.futures as cf
import hashlib
import json
import os
import pathlib
import shutil
import sys
import time
from collections import Counter

DP = pathlib.Path(__file__).resolve().parents[4]  # the DecompPipeline checkout this translator is part of
HERE = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
THIN_BELOW = 70  # % of the original's blocks: under this the mutation proof kills far fewer (docs/proofs/2026-11-02/gc-tx-review)


def thin(verdict, cov):
    """A PASS whose vectors reached under THIN_BELOW% of the original's blocks. A label in the report: the verdict stays."""
    hit, total = (cov or {}).get("blocks_hit_all"), (cov or {}).get("blocks_total")
    return verdict == "PASS" and bool(total) and hit is not None and hit * 100 < THIN_BELOW * total


def refusal(meta, harness):
    """Why harness (a function's harness folder) has nothing to judge, or None: the proof refused it, or it holds no
    expected results, or a set has no valid vector (oracle_summary.json). The judge's PASS rule is unchanged: this only
    names the verdict of a harness no C can pass."""
    if (meta or {}).get("unsupported"):
        return meta["unsupported"]
    exp = harness / "expected.txt"
    if not exp.is_file() or not exp.stat().st_size:
        return "no expected results (preparation unfinished or no valid vector)"
    summ = harness / "oracle_summary.json"
    s = json.loads(summ.read_text(encoding="utf-8")) if summ.is_file() else {}
    empty = [k for k in ("dev", "hidden") if s.get(f"{k}_valid") == 0]
    if empty:
        return "no valid vector in the " + " and ".join(empty) + " set: " + json.dumps(s.get("invalid") or {})[:200]
    return None


def thin_note(res, min_valid):
    """The note for a FAIL with no wrong vector, only too few valid ones (the Xbox 360 dp_judge's)."""
    v = res.get("vectors") or {}
    if res["verdict"] == "FAIL" and res["stage"] == "compare" and not res["failing"] and "run_error" not in res:
        return ["too few valid vectors, none wrong: " + ", ".join(f"{k} {v[k]['total']}" for k in v)
                + f" (the judge needs {min_valid} in each)"]
    return []


def tree_sig(p):
    """(relative path, size, mtime) of every file under p: a harness copy that differs is stale."""
    return sorted((f.relative_to(p).as_posix(), f.stat().st_size, f.stat().st_mtime_ns) for f in p.rglob("*") if f.is_file())


def mirror(ws, dst, addrs):
    dst.mkdir(parents=True, exist_ok=True)
    proj = json.loads((ws / "project.json").read_text(encoding="utf-8"))
    shutil.copyfile(ws / "project.json", dst / "project.json")
    b = (dst / proj["binary"]).resolve()
    b.parent.mkdir(parents=True, exist_ok=True)
    if not b.exists():
        shutil.copyfile((ws / proj["binary"]).resolve(), b)
    st = dst / "state"
    st.mkdir(parents=True, exist_ok=True)
    for f in ("code_ranges.txt", "msvc_env.json", "msvc_env.key.json", "function_bodies.txt"):
        if (ws / "state" / f).exists():
            shutil.copyfile(ws / "state" / f, st / f)
    for a in addrs:
        for sub in ("harness", "packets"):
            s, d = ws / sub / a, dst / sub / a
            if s.is_dir() and (not d.exists() or tree_sig(s) != tree_sig(d)):  # a re-prepared harness replaces
                shutil.rmtree(d, ignore_errors=True)                           # the mirror's (it judged the old one)
                shutil.copytree(s, d)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ws", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--baseline", action="store_true")
    ap.add_argument("--only", default="")
    ap.add_argument("--jobs", type=int, default=0, help="judge jobs (default: sized to the machine)")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--comments", action="store_true")
    ap.add_argument("--raw", action="store_true", help="no dataflow passes")
    ap.add_argument("--no-struct", action="store_true", help="goto form (no loops/ifs)")
    ap.add_argument("--tag", default="", help="a name for this run's results file")
    ap.add_argument("--oracle-flush", action="store_true",
                    help="diagnostic: round to single as the oracle does (tiny values to 0), to tell its failures apart")
    args = ap.parse_args()
    if not args.jobs:  # sized to this machine (tools/machine_size: cores and free RAM, headroom kept)
        sys.path.insert(0, str(DP / "tools"))
        import machine_size
        p = machine_size.plan(ghidra=False)
        args.jobs = max(1, p["jobs"])  # no room even for one: one all the same, said in why
        machine_size.say("dp_judge", p, jobs=(args.jobs, False))
    ws, out = pathlib.Path(args.ws), pathlib.Path(args.out).resolve()
    addrs = sorted(p.stem for p in (ws / "matched").glob("*.c"))
    if args.all:
        addrs = sorted(p.parent.name for p in (ws / "harness").glob("*/meta.json"))
    if args.only:
        addrs = [a for a in addrs if a in set(args.only.split(","))]
    mws = out / "mirror" / ws.name
    mirror(ws, mws, addrs)
    os.environ["DECOMP_PROJECT"] = str(mws)
    sys.path.insert(0, str(DP))
    from core import check, paths  # noqa: E402
    from ppctranslate import returns, workspace  # noqa: E402
    from ppctranslate.translate import Signature, TranslateError, translate_function  # noqa: E402
    from ppctranslate import expr
    expr.ORACLE_FLUSH = args.oracle_flush
    cfg = paths.config()
    w = workspace.Workspace(mws)
    kinds = None if args.baseline else returns.analyse(w, HERE / "out" / "cache")
    kind = "baseline" if args.baseline else "translated"
    kind += ("_" + args.tag) if args.tag else ""
    wd = out / kind / ws.name
    wd.mkdir(parents=True, exist_ok=True)

    def one(a):
        meta = paths.read_json(paths.HARNESS / a / "meta.json")
        why = refusal(meta, paths.HARNESS / a)
        if why:  # nothing to judge: not a FAIL of the C
            return {"addr": a, "verdict": "ERROR", "why": "harness refused: " + why}
        t0 = time.time()
        notes = []
        if args.baseline:
            wf = ws / "matched" / f"{a}.c"
        else:
            try:
                ad = int(a, 16)
                src, ft = translate_function(w.dol, ad, Signature.from_meta(meta), w.facts, w.body(ad, meta),
                                             comments=args.comments, structured=not args.no_struct,
                                             optimise=not args.raw, returns=kinds)
                notes = ft.notes
            except TranslateError as e:
                return {"addr": a, "verdict": "NOTRANSLATE", "why": str(e)}
            except Exception as e:  # noqa: BLE001  (a translator bug: reported, not fatal to the run)
                import traceback
                return {"addr": a, "verdict": "CRASH", "why": traceback.format_exc()[-600:]}
            wf = wd / f"{a}.c"
            wf.write_text(src, encoding="utf-8")
        tt = time.time() - t0
        bd = out / "build" / kind / ws.name / a
        try:
            res = check.run_check(cfg, a, wf, build_dir=bd)
        except Exception as e:  # noqa: BLE001
            return {"addr": a, "verdict": "ERROR", "why": repr(e)[:300]}
        finally:
            shutil.rmtree(bd, ignore_errors=True)
        d = res.get("first_diffs") or []
        notes = thin_note(res, cfg["min_valid_vectors"]) + notes
        return {"addr": a, "verdict": res["verdict"], "stage": res["stage"], "failing": res["failing"],
                "total": res["total"], "coverage": res.get("coverage"), "thin": thin(res["verdict"], res.get("coverage")),
                "lint": res.get("lint", [])[:3], "build": res.get("build", [])[:4],
                "run_error": res.get("run_error"), "diff": d[0]["diffs"][:4] if d else [], "notes": notes,
                "c_sha256": hashlib.sha256(wf.read_bytes()).hexdigest()[:16],
                "translate_s": round(tt, 3), "judge_s": round(time.time() - t0 - tt, 2)}

    t0 = time.time()
    rows = []
    from core import judge_selfcheck  # a deliberately wrong function first: a PASS stops the run
    judge_selfcheck.before_run(one, addrs, check)
    with cf.ThreadPoolExecutor(args.jobs) as ex:
        for r in ex.map(one, addrs):
            rows.append(r)
    rows.sort(key=lambda r: r["addr"])
    matched = {p.stem for p in (ws / "matched").glob("*.c")}
    for r in rows:
        r["agent_matched"] = r["addr"] in matched
    res = out / f"results_{kind}_{ws.name}{'_all' if args.all else ''}.json"
    res.write_text(json.dumps(rows, indent=1), encoding="utf-8")
    c = Counter(r["verdict"] for r in rows)
    n_thin = sum(1 for r in rows if r.get("thin"))
    print(f"{ws.name} {kind}: {len(rows)} functions {dict(c)}, thin {n_thin} of PASS  {time.time() - t0:.0f}s  -> {res}")
    for r in rows:
        if r["verdict"] != "PASS":
            print(" ", r["addr"], r["verdict"], r.get("stage", ""), r.get("why", ""), r.get("lint") or "",
                  r.get("build") or "", r.get("run_error") or "", r.get("diff") or "")


if __name__ == "__main__":
    main()
