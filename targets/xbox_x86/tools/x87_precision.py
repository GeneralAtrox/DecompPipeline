"""Measures which x87 precision a title's code runs under, statically: every fldcw site and what it can load.

usage: python x87_precision.py WORKSPACE
The x87 control word's precision field decides how fadd, fsub, fmul, fdiv and fsqrt round (24, 53 or 64 bits).
Nothing here is executed. Each fldcw is classified from its own function's instructions:
  constant      the word is read from a fixed address in the image: its precision and rounding fields are printed
  rounding only the word is the current one (fnstcw) with rounding bits OR-ed in and the precision bits untouched
                (the compiler's float-to-integer idiom, or a restore of the saved word)
  computed      built from a register, an argument or a table: the function is listed by name (the CRT's _controlfp
                and the like), with the constants it masks with
The translated C and the judge do not depend on the answer (every x87 function is judged under 24-, 53- and 64-bit
precision and all four rounding modes); the answer says which precision a later, faster representation must cover.
"""
import collections
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "translator"))
from xbx86 import func, workspace  # noqa: E402

PC = {0: "24-bit", 1: "reserved", 2: "53-bit", 3: "64-bit"}
RC = ("nearest", "down", "up", "truncate")


def classify(ws, w, ins):
    o = ins.ops[0]
    if o[1] is None and o[2] is None and 0 <= o[4] - ws.base <= len(ws.buf) - 2 and not (len(o) > 6 and o[6]):
        v = int.from_bytes(ws.buf[o[4] - ws.base:o[4] - ws.base + 2], "little")
        return "constant", "%04x: %s, round %s" % (v, PC[v >> 8 & 3], RC[v >> 10 & 3])
    before = [w.insns[a] for a in sorted(w.insns) if a < ins.addr]
    if not any(i.mn == "fnstcw" for i in before):
        return "computed", ""
    touched = 0
    for i in before:
        if i.mn in ("or", "and", "xor", "mov") and len(i.ops) == 2 and i.ops[1][0] == "i" and i.ops[0][0] in "rm":
            d, imm = i.ops[0], i.ops[1][1]
            bits = d[5] if d[0] == "m" else d[2]
            if d[0] == "r" and bits == 8 and d[1] >= 4:
                imm <<= 8
            if i.mn == "or" and imm & 0x0300 == 0:
                continue
            if i.mn == "and" and imm & 0x0300 == 0x0300:
                continue
            if i.mn == "mov" and d[0] == "m" and bits >= 16 and d[1] in (4, 5):
                touched |= 1
    return ("computed" if touched else "rounding only"), ""


def main():
    ws = workspace.Workspace(sys.argv[1])
    kinds, consts, computed, x87_fns, cw_fns = collections.Counter(), collections.Counter(), [], 0, 0
    for a in ws.starts:
        w = func.walk(ws, a, ws.limit(a))
        if any(i.fx is not None for i in w.insns.values()):
            x87_fns += 1
        sites = [i for i in w.insns.values() if i.mn == "fldcw"]
        cw_fns += bool(sites)
        for i in sites:
            k, text = classify(ws, w, i)
            kinds[k] += 1
            if k == "constant":
                consts[text] += 1
            elif k == "computed":
                computed.append("%08x %s [%s]" % (a, ws.functions[a]["names"][0][:50] if ws.functions[a].get("names") else "",
                                                 ws.functions[a].get("lib") or "game"))
    print(json.dumps(dict(functions=len(ws.starts), functions_with_x87=x87_fns, functions_with_fldcw=cw_fns,
                          fldcw_sites=sum(kinds.values()), by_kind=dict(kinds), constants=dict(consts),
                          computed_in=sorted(set(computed))[:40]), indent=1))


if __name__ == "__main__":
    main()
