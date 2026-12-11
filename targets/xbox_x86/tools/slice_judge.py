"""The slice judge, step 2 and the driver: build and run the translated C on the job's vectors, run our own
reference, compare (slice_compare.py), and the planted-fault check.

usage: python slice_judge.py run OUT WORKSPACE           build OUT/c/*.c with the judge's compiler flags, run -> OUT/got.txt
       python slice_judge.py ref OUT WORKSPACE           our own reference (xbref) on OUT/job.txt -> OUT/ref.txt
       python slice_judge.py compare OUT                 verdicts -> OUT/verdicts.json, summary on stdout; OUT/expected.txt
                                                         is the Ghidra answer key (tools/answer_key.py on a build machine)
       python slice_judge.py selfcheck N                 xbref's x87 arithmetic against its second oracle, N operand sets
       python slice_judge.py plant OUT WORKSPACE NAME... translate with one planted wrong instruction and judge again:
                                                         how many functions that passed now fail (--pool: and in how
                                                         many any of a large pool of vectors could see the fault at all)
Stand-alone and labelled so. Each function is its own translation unit under /W4 /WX: a warning fails that function
alone. The comparison rules are in slice_compare.py; the build and run are xb_build.py's.
"""
import argparse
import json
import os
import pathlib
import re
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent
DP = HERE.parents[2]
sys.path.insert(0, str(DP))
sys.path.insert(0, str(HERE))
import slice_compare  # noqa: E402
from xb_build import run  # noqa: E402  (the build and run moved to xb_build.py)


def plant(out, ws_dir, name, pool=False):
    """Functions that passed and hold the planted instruction, how many the judge now fails, and (pool) in how many
    a large pool of vectors can see the fault at all (the C with and without it differ on some vector)."""
    import slice_translate
    out = pathlib.Path(out).resolve()
    base = json.loads((out / "verdicts.json").read_text(encoding="utf-8"))
    pdir = out / ("plant_" + name)
    slice_translate.run(ws_dir, pdir, plant=name, vecs=False)
    changed = [p.stem for p in sorted((pdir / "c").glob("*.c"))
               if (out / "c" / p.name).exists() and p.read_bytes() != (out / "c" / p.name).read_bytes()
               and base.get(p.stem, ("",))[0] == "PASS"]
    keep = pdir / "changed"
    keep.mkdir(exist_ok=True)
    for f in keep.glob("*.c"):
        f.unlink()
    for n in changed:
        (keep / (n + ".c")).write_bytes((pdir / "c" / (n + ".c")).read_bytes())
    if not changed:
        return dict(plant=name, holding=0, caught=0)
    assert run(pdir, ws_dir, cdir=keep, job=out / "job.txt", mem=out / "mem.bin") is not None, "the planted build did not run"
    _, v, _ = slice_compare.verdicts(out, got=pdir / "got.txt", only=set(changed), write=False)
    res = dict(plant=name, holding=len(changed), caught=sum(1 for n in changed if v.get(n, ("",))[0] == "FAIL"),
               not_fail={k: n for k, n in __import__("collections").Counter(v.get(n, ("?",))[0] for n in changed).items()})
    if pool:
        pd = pdir / "pool"
        slice_translate.run(ws_dir, pd, only={int(n, 16) for n in changed}, pool=True)
        assert run(pd, ws_dir) is not None, "the pool build did not run"
        assert run(pdir, ws_dir, cdir=keep, job=pd / "job.txt", mem=pd / "mem.bin", got="got_pool.txt") is not None
        a, b = slice_compare.parse(pd / "got.txt"), slice_compare.parse(pdir / "got_pool.txt")
        seen = [n for n in changed if any(x["ok"] and b[n]["v"].get(i, x)["ok"] and slice_compare.diff(x, b[n]["v"][i])
                                          for i, x in a.get(n, dict(v={}))["v"].items() if n in b and i in b[n]["v"])]
        res.update(pool_vectors=sum(len(x["v"]) for x in a.values()), visible_in_pool=len(seen),
                   caught_of_visible=sum(1 for n in seen if v.get(n, ("",))[0] == "FAIL"))
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=("run", "ref", "compare", "plant", "selfcheck"))
    ap.add_argument("out")
    ap.add_argument("rest", nargs="*")
    ap.add_argument("--expected")
    ap.add_argument("--pool", action="store_true")
    a = ap.parse_args()
    if a.cmd == "selfcheck":  # xbref's x87 arithmetic against its second oracle (xbref/x87_check.py)
        sys.path.insert(0, str(HERE.parent))
        from xbref import x87_check
        res = x87_check.run(int(a.out))
        for k, (bad, n) in res.items():
            print("%-22s %7d checked  %d disagree" % (k, n, bad))
        for e in x87_check.run.examples:
            print("  ", e)
        return 1 if any(b for b, _ in res.values()) else 0
    if a.cmd == "run":
        r = run(a.out, a.rest[0])
        print(json.dumps(r))
        return 0 if r else 1
    if a.cmd == "ref":
        import slice_ref
        print(json.dumps(slice_ref.run(a.rest[0], a.out)))
        return 0
    if a.cmd == "compare":
        tj, v, notes = slice_compare.verdicts(a.out, a.expected)
        slice_compare.summary(tj, v, notes)
        return 0
    rows = [plant(a.out, a.rest[0], n, a.pool) for n in a.rest[1:]]
    for r in rows:
        print(json.dumps(r))
    (pathlib.Path(a.out) / "plants.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")
    assert all(r["caught"] or not r["holding"] for r in rows), "the judge did not catch a planted wrong translation"
    return 0


if __name__ == "__main__":
    sys.exit(main())
