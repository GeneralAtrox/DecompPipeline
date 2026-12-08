"""The target's planted wrong translations as mutants for the kit's planted-fault command (tools/mutation_check.py
--planted FILE): each matched function's C translated again with one instruction translated wrongly on purpose
(translator/xbx86/lift.PLANTS: add-cf, sar-as-shr, jl-as-jle, lea-scale, movsx-as-movzx, comiss-nan, minmax-order,
movss-upper, x87-sub-order, x87-fild16-unsigned, x87-fst-as-fstp), and the rewrites of the lifter's C in TEXT_PLANTS.
A function holds a plant when the C changes; that C is its mutant, operator "plant:NAME".
add-cf fires only where an add's second operand is zero, which on ATV3 is a non-zero constant or a dead carry in 102
of 104 holders, so it says little about the judge. add-cf-wrap drops the carry of an add whose sum wraps to exactly
zero: it can fire at any add whose operands can sum to 2^bits, the "z" edge xbref/edges.py aims every add at. mutation_check then judges every mutant with the official check on the
function's own harness: killed = caught, survived = holding but not caught.

usage: python targets/xbox_x86/tools/xb_plants.py WS OUT.json [--plants a,b] [ADDR... | @FILE]
       python tools/mutation_check.py --project WS --planted OUT.json --report [--json R.json]
Default: every plant, every matched function (ledger "matched" with matched/ADDR.c).
Nearest existing: slice_judge.py plant - it judges plants with the slice judge's own batch runner and records, not with
the kit's mutation_check on the kit's harnesses, so the planted-fault count the kit reports never saw them.
"""
import argparse
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "translator")]
from xbx86 import func, lift, workspace  # noqa: E402


TEXT_PLANTS = {"add-cf-wrap": ("cf = (u32)(r < a); ", "cf = (u32)(r < a && r != 0u); ")}  # the add's carry (lift._alu)


def mutants(ws_dir, addrs, plants):
    """{addr: [mutant]} in core/mutation.generate's shape, one per plant the function holds."""
    ws = workspace.Workspace(ws_dir)
    out = {}
    for addr in addrs:
        src = (pathlib.Path(ws_dir) / "matched" / f"{addr}.c").read_text(encoding="utf-8")
        for name in plants:
            if name in TEXT_PLANTS:
                old, new = TEXT_PLANTS[name]
                assert old.replace("<", "<=") not in src, "a text plant applied to planted C"
                c = src.replace(old, new)
            else:
                lift.PLANT = name
                try:
                    c = func.translate(ws, int(addr, 16)).c
                finally:
                    lift.PLANT = None
            if c is None or c == src:
                continue
            a, b = src.splitlines(), c.splitlines()
            line = next((i + 1 for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
            out.setdefault(addr, []).append({"id": len(out.get(addr, [])), "op": "plant:" + name, "line": line,
                                             "what": f"{name}: {b[line - 1].strip()[:90] if line <= len(b) else ''}",
                                             "cls": "logic", "src": c})
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("workspace")
    ap.add_argument("out")
    ap.add_argument("addrs", nargs="*")
    ap.add_argument("--plants", default=",".join(lift.PLANTS + tuple(TEXT_PLANTS)))
    a = ap.parse_args()
    ws = pathlib.Path(a.workspace)
    plants = [p for p in a.plants.split(",") if p]
    known = lift.PLANTS + tuple(TEXT_PLANTS)
    bad = [p for p in plants if p not in known]
    assert not bad, f"unknown plants {bad}; known: {', '.join(known)}"
    led = json.loads((ws / "state" / "ledger.json").read_text(encoding="utf-8"))["functions"]
    matched = sorted(x for x, r in led.items() if r.get("status") == "matched" and (ws / "matched" / f"{x}.c").is_file())
    want = [w for x in a.addrs for w in (pathlib.Path(x[1:]).read_text().split() if x.startswith("@") else [x])]
    addrs = [x for x in matched if not want or x in set(want)]
    got = mutants(ws, addrs, plants)
    pathlib.Path(a.out).write_text(json.dumps(got, indent=1), encoding="utf-8")
    held = {p: sum(1 for ms in got.values() for m in ms if m["op"] == "plant:" + p) for p in plants}
    print(json.dumps({"functions": len(addrs), "holding": held}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
