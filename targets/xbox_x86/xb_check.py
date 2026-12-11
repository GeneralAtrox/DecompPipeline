"""The official check of one function's C on an original Xbox workspace (core/target_hooks run_check): build, run on the
harness's vectors of the requested sets, compare bit for bit with the harness's reference records.

Harness: xb_prepare.py (decomp.py prepare, tools/prepare_list.py). The C is built alone with the judge's compiler
through core/ccdriver (MSVC /O1 /fp:strict /W4 /WX, or clang with DP_JUDGE_CC=clang) against the runtime's cached
objects (tools/xb_build.build_one), and run on the dev vectors, the hidden ones, or both (oracle_summary.json
"dev_count": the dev vectors come first). Per vector the rules are tools/slice_compare.py's (judge_vectors): a vector
counts when both references run it and agree, or by xbref alone where Ghidra is measured not to model the processor
(AF, NaN payloads, denormals, conversions out of range, min/max, x87); those cases are counted in
result["coverage"]["xbref_alone"]. Each set reports its counted vectors, how many the C fails and their ids.
Never a PASS: a reference disagreement (a judge fault, run_error), a set with fewer valid vectors than
"min_valid_vectors", a harness from other oracle code, a function the translator refused.
"""
import collections
import pathlib
import shutil
import sys

HERE = pathlib.Path(__file__).resolve().parent
if str(HERE / "tools") not in sys.path:
    sys.path.insert(0, str(HERE / "tools"))


def run_check(cfg, addr, work_file, sets=("dev", "hidden"), build_dir=None, harness_dir=None, include_dirs=()):
    import kit_harness
    import slice_compare
    import xb_build
    from core import check as core_check
    from core import paths
    harness = pathlib.Path(harness_dir or paths.HARNESS / addr)
    meta = paths.read_json(harness / "meta.json")
    if not meta:
        raise RuntimeError(f"{addr}: no harness: python decomp.py --project WS prepare {addr}")
    if meta.get("unsupported"):
        raise RuntimeError(f"{addr}: no vectors, the prepare refused it: {meta['unsupported']}")
    if meta.get("xb_oracle") != kit_harness.oracle_hash():
        raise RuntimeError(f"{addr}: the harness was made by other oracle code ({meta.get('xb_oracle')}, today "
                           f"{kit_harness.oracle_hash()}): prepare it again")
    summary = paths.read_json(harness / "oracle_summary.json") or {}
    res = {"addr": addr, "sets": list(sets), "verdict": "FAIL", "stage": "build", "lint": [], "build": [],
           "vectors": {}, "first_diffs": [], "failing": 0, "total": 0}
    job = (harness / "vectors.txt").read_text(encoding="ascii")
    n = int(summary["dev_count"])
    every = {int(ln.split()[1], 16) for ln in job.splitlines() if ln.startswith("V ")}
    ids = {"dev": {i for i in every if i < n}, "hidden": {i for i in every if i >= n}}
    bd = pathlib.Path(build_dir or paths.BUILD / addr)
    shutil.rmtree(bd, ignore_errors=True)
    bd.mkdir(parents=True)
    exe, res["build"] = xb_build.build_one(cfg, bd, work_file, addr, include_dirs=include_dirs)
    if exe is None:
        return core_check._finish(res, sets, summary)
    res["stage"] = "run"
    (bd / "job.txt").write_text(kit_harness.subset(job, set().union(*(ids[s] for s in sets))), encoding="ascii",
                                newline="\n")
    mem = paths.STATE / "xb_mem.bin"
    rc, log, reason = xb_build.run_one(cfg, exe, paths.ROOT, bd / "job.txt", mem, bd / "got.txt")
    if reason or rc != 0:
        res["run_error"] = f"runner {reason or 'exited with code %s' % rc}: {log.strip()[-300:]}"
    R = slice_compare.parse(harness / "expected.txt").get(addr, {"v": {}, "cov": None})
    gfile = harness / "expected_ghidra.txt"
    E = slice_compare.parse(gfile).get(addr) if gfile.is_file() else None
    G = slice_compare.parse(bd / "got.txt").get(addr, {"v": {}}) if (bd / "got.txt").is_file() else {"v": {}}
    res["stage"] = "compare"
    notes, refdis, short = collections.Counter(), [], []
    for s in sets:
        v = slice_compare.judge_vectors((E or R)["v"], R["v"], G["v"], notes, ids=ids[s])
        fails = sorted(v["fails"])
        res["vectors"][s] = {"total": len(v["counted"]), "failing": len(fails), "failing_ids": fails[:50],
                             "invalid": sum(v["bad"].values()), "refdis": len(v["refdis"])}
        res["failing"] += len(fails)
        res["total"] += len(v["counted"])
        refdis += v["refdis"]
        if len(v["counted"]) < int(cfg.get("min_valid_vectors") or 1):
            short.append(f"{s} {len(v['counted'])} valid" + (f" ({v['bad'].most_common(1)[0][0]})" if v["bad"] else ""))
        if s == "dev":
            res["first_diffs"] = [{"vector": i, "inputs": "", "diffs": [v["fails"][i]]} for i in fails[:3]]
    if refdis:
        res["run_error"] = f"reference disagreement on {len(refdis)} vectors (a judge fault, never a PASS): {refdis[0]}"
    elif short and not res["failing"] and "run_error" not in res:
        res["run_error"] = "could not test: too few valid vectors: " + "; ".join(short)
    if not res["first_diffs"] and res["failing"]:
        res["first_diffs"].append({"vector": None, "inputs": "", "diffs": ["(failures are only in the hidden set)"]})
    res = core_check._finish(res, sets, summary)
    cov = R.get("cov") or (0, 0)
    res["coverage"].update(instructions_run=cov[0], instructions=cov[1], xbref_alone=dict(notes),
                           references="xbref + ghidra" if E else "xbref alone")
    return res

