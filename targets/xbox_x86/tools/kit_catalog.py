"""The kit's catalogue files for an original Xbox workspace, without Ghidra: state/catalog.json (the kit's keys),
state/code_ranges.txt ("lo hi" per run of code) and state/function_bodies.txt ("entry lo hi" per body range), from
the translator's own function walk (xbx86/func.walk) over the starts catalog_inputs.py found. A body is what the walk
reaches from the entry below the next start: never "bytes up to the next start".

usage: python kit_catalog.py WORKSPACE        (catalog_inputs.py calls write())
Built-in checks: no body range holds another function's entry, and no two functions' ranges overlap.
"sys_ops" is always 0: on the kit it means instructions the judge cannot run (core/orch.tier excludes such a function),
and a kernel import call is not one here, it is a scripted call like any other. The calls are counted as "kernel_calls".
"""
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "translator"))
from xbx86 import func, workspace  # noqa: E402


def ranges(w):
    """[(lo, hi)] of a walk's instructions, joined where they touch."""
    out = []
    for a in sorted(w.insns):
        e = a + w.insns[a].size
        if out and out[-1][1] >= a:
            out[-1][1] = max(out[-1][1], e)
        else:
            out.append([a, e])
    return out


def row(addr, w):
    ins = w.insns
    jcc = [i for i in ins.values() if i.mn and i.mn[0] == "j" and i.mn != "jmp" and i.ops and i.ops[0][0] == "j"]
    back = sum(1 for i in ins.values() if i.mn and i.mn[0] == "j" and i.ops and i.ops[0][0] == "j" and i.ops[0][1] <= i.addr)
    ind = [i for i in ins.values() if i.mn in ("call", "jmp") and i.ops[0][0] != "j"]
    tables = sum(1 for i in ind if getattr(i, "table", None) is not None)
    imm = sum(1 for i in ins.values() for o in i.ops if isinstance(o, tuple) and o[0] == "m" and o[1] is None and o[2] is None)
    return {"addr": "%08x" % addr, "bytes": sum(i.size for i in ins.values()), "insns": len(ins),
            "blocks": 1 + len(w.labels), "cyclo": 1 + len(jcc), "loops": back, "callees": len(w.calls | w.tails),
            "callers": 0, "indirect_calls": len(ind) - tables, "jump_tables": tables,
            "fpu": sum(1 for i in ins.values() if (i.mn or str(i.why) or "").startswith("f")), "fpu_special": 0,
            "fp_mode": 0, "hw_refs": 0, "sys_ops": 0, "kernel_calls": len(w.kernel), "sr_ops": 0, "sq_refs": 0, "globals": imm,
            "func_ptrs": 0, "strings": []}


def write(ws_dir):
    """Writes the three files; returns the counts."""
    ws = workspace.Workspace(ws_dir)
    state = pathlib.Path(ws_dir) / "state"
    state.mkdir(exist_ok=True)
    rows, bodies, callers, owned, clipped = [], [], {}, [], 0
    for a in ws.starts:
        w = func.walk(ws, a, ws.limit(a))
        rows.append(row(a, w))
        for t in w.calls | w.tails:
            callers[t] = callers.get(t, 0) + 1
        for lo, hi in ranges(w):
            if hi > ws.limit(a):  # the last instruction runs over the next start (the walk reports the blocker)
                hi, clipped = ws.limit(a), clipped + 1
            bodies.append("%08x %08x %08x" % (a, lo, hi))
            owned.append((lo, hi, a))
    for r in rows:
        r["callers"] = callers.get(int(r["addr"], 16), 0)
    owned.sort()
    starts = set(ws.starts)
    for (lo, hi, a), nxt in zip(owned, owned[1:] + [(1 << 32, 0, 0)]):
        assert hi <= nxt[0], "bodies overlap: %08x and %08x" % (a, nxt[2])
        assert not any(lo <= s < hi for s in (nxt[2],) if s != a) and (lo == a or lo not in starts), \
            "a body range of %08x holds another function's entry" % a
    code = []
    for lo, hi, _ in owned:
        if code and code[-1][1] >= lo:
            code[-1][1] = max(code[-1][1], hi)
        else:
            code.append([lo, hi])
    (state / "catalog.json").write_text(json.dumps({"functions": rows, "fpscr_loads": []}, separators=(",", ":")),
                                         encoding="utf-8")
    (state / "code_ranges.txt").write_text("".join("%08x %08x\n" % (lo, hi) for lo, hi in code), encoding="ascii")
    (state / "function_bodies.txt").write_text("\n".join(bodies) + "\n", encoding="ascii")
    return dict(catalog_functions=len(rows), body_ranges=len(bodies), code_ranges=len(code),
                code_bytes=sum(hi - lo for lo, hi in code), empty_bodies=sum(1 for r in rows if not r["insns"]),
                clipped_at_next_start=clipped)


if __name__ == "__main__":
    print(json.dumps(write(sys.argv[1])))
