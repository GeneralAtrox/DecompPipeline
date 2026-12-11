"""Code addresses that function code uses as values but that are no function (core/data_funcs.py), checked by Ghidra.

usage: python tools/data_funcs.py --project DIR [--ghidra-project DIR] [--no-ghidra] [--json FILE]
       python tools/data_funcs.py --project DIR --add @FILE
       python tools/data_funcs.py --project DIR --auto MEMO [--called @FILE]
  (list)   candidates from the packets' listings and from the image's data tables of functions, then a read-only
           Ghidra check of each (TcEntryCheck.java on the project's master Ghidra project, or --ghidra-project: a
           copy, e.g. tests/ghidra_work/<key>/master): valid
           (decodes as a subroutine that terminates), invalid, data, code (decoded, no function), inside a function.
           Writes nothing in the workspace. Servers stopped (Ghidra locks the project it opens, even read-only).
  --add    the coordinator's choice, checked first by TcEntryCheck (nothing is written when one address is not
           "valid" or "code": it does not disassemble as a subroutine, is data or is already a function): each
           listed address goes into project.json "catalog_overrides" "entry" (TcOverride creates the function at the
           next catalog run) and, outside the game ranges, into "extra_functions" (a list, or the file it names);
           TcEntryClear.java then clears undefined data over an added entry and disassembles it (Hydro Thunder
           8c02ef80: a pool word typed undefined8 by a mova covered its first instruction, so TcOverride failed).
           Then, servers stopped: `decomp.py --project DIR catalog`, tools/assign_systems.py, and prepare the new
           functions.
  --auto   the boot stage's automatic part (tools/AutoOnboard/onboard_dc_entry.auto_entries): the addresses held in
           data tables of functions (tables(), less those that do not decode as a subroutine: core/ptr_tables.is_code),
           in tables of code pointers whose targets decode as subroutines (core/ptr_tables.scan) and the ones a boot run called with no host function (--called, from
           port.log), less those MEMO (JSON) has checked before, go to TcEntryCheck; each "valid" or "code" one is
           added as --add does; so is a called address inside a body (a run jumped into it: SHC's block move enters its
           unrolled copy through a jump table, Dynamite Cop 8c0ad6de), with the table's other targets in that body
           (core/data_funcs.table_siblings). Of the literal-pool candidates only those that start exactly where a body ends
           (a callback thunk right after the function before it, Dynamite Cop's title 8c055322: loaded and stored by
           8c05538c, called once Start is pressed) go too; the rest stay the coordinator's (too many are data). MEMO keeps every
           verdict, so a later boot checks only new addresses; nothing new and nothing added but missing from the
           catalog runs no Ghidra.
"""
import argparse
import json
import pathlib
import sys
import tempfile

TOOL = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOL / "tools"))
sys.path.insert(0, str(TOOL))
from common import expand_addrs, use_project, write_project_json  # noqa: E402


def ghidra_check(paths, ghidra, cfg, addrs, project):
    """{addr: (verdict, detail)} from TcEntryCheck.java, read-only."""
    with tempfile.TemporaryDirectory() as td:
        inp, out = pathlib.Path(td) / "in.txt", pathlib.Path(td) / "out.tsv"
        inp.write_text("".join(f"{a}\n" for a in addrs), encoding="utf-8")
        ghidra._headless(cfg, ["-process", paths.config()["binary_path"].name, "-noanalysis", "-readOnly",
                               "-scriptPath", str(TOOL / "tools" / "ghidra_tools"), "-postScript", "TcEntryCheck.java",
                               str(inp), str(out)], "ghidra_entry_check.log", project=project)
        rows = {}
        for line in out.read_text(encoding="utf-8").splitlines():
            t = line.split("\t")
            rows[t[0]] = (t[1], t[2] if len(t) > 2 else "")
        return rows


def clear_entries(ghidra, cfg, addrs, project):
    """TcEntryClear.java on the master (or --ghidra-project): an entry under data of an undefined type is cleared and
    disassembled, so TcOverride can make its function at the next catalog run (Hydro Thunder 8c02ef80). Its lines."""
    with tempfile.TemporaryDirectory() as td:
        inp = pathlib.Path(td) / "in.txt"
        inp.write_text("".join(f"{a}\n" for a in addrs), encoding="utf-8")
        out = ghidra._headless(cfg, ["-process", cfg["binary_path"].name, "-noanalysis", "-scriptPath",
                                     str(TOOL / "tools" / "ghidra_tools"), "-postScript", "TcEntryClear.java", str(inp)],
                               "ghidra_entry_clear.log", project=project)
    return [ln.split("> ", 1)[-1].replace(" (GhidraScript)", "").strip() for ln in str(out or "").splitlines()
            if "TcEntryClear: " in ln and ">" in ln]


def add(paths, addrs):
    """Write the chosen entries into project.json (key order, indent and line endings kept)."""
    pj = paths.ROOT / "project.json"
    raw = pj.read_bytes().decode("utf-8")
    data = json.loads(raw)
    over = data.setdefault("catalog_overrides", {})
    entries = over.setdefault("entry", [])
    sc = paths.scope()
    extra, new_extra = data.get("extra_functions"), []
    for a in addrs:
        if a not in entries:
            entries.append(a)
        if not sc.in_ranges(a) and a not in sc.extras:
            new_extra.append(a)
    if isinstance(extra, str) and new_extra:
        f = paths.ROOT / extra
        f.write_text(f.read_text(encoding="utf-8").rstrip("\n") + "\n" + "".join(f"{a}\n" for a in new_extra),
                     encoding="utf-8")
    elif new_extra:
        data["extra_functions"] = (extra or []) + new_extra
    write_project_json(pj, raw, data)
    print(f"project.json: {len(addrs)} catalog_overrides entr(ies), {len(new_extra)} new extra_functions; now run "
          "`decomp.py --project DIR catalog`, tools/assign_systems.py and prepare them (servers stopped)")


def auto(paths, ghidra, cfg, memo, called, gp):
    """--auto: check the table-held and called addresses MEMO has not seen; add the addable ones. Returns 0."""
    from core import data_funcs, mid_entries
    lo = int(str(cfg["load_address"]), 16)
    funcs = {int(f["addr"], 16) for f in paths.read_json(paths.CATALOG)["functions"]}
    rows = data_funcs.bodies(paths.FUNCTION_BODIES)
    pools = mid_entries.pool_words(mid_entries.listings_of(paths.PACKETS))
    from core import ptr_tables
    img = cfg["binary_path"].read_bytes()
    body = ptr_tables.Bodies.read(paths.FUNCTION_BODIES)
    code_end = int(str(cfg.get("game_end") or f"{lo + len(img):x}"), 16)
    why = {x: "table " + ",".join(at for _, at in u[:2]) for x, u in
           data_funcs.tables(img, lo, rows, funcs, pools).items()
           if int(x, 16) not in funcs and ptr_tables.is_code(img, lo, int(x, 16), funcs, body)}  # strings and models: no
    why.update({f"{t:08x}": "pointer table " + ",".join(f"{at:08x}" for at in ats[:2]) for t, ats in
                ptr_tables.scan(img, lo, code_end, funcs, body).items() if f"{t:08x}" not in why})
    ends = {hi for _, hi in rows}  # a routine held only in a literal pool that starts where a body ends: a callback
    why.update({x: "pool, at a body's end" for x in data_funcs.candidates(paths.PACKETS, lo, lo + len(img), rows, funcs)
                if int(x, 16) in ends and x not in why})  # stored or passed, called later (Dynamite Cop 8c055322)
    why.update({x: "called" for x in called if int(x, 16) not in funcs})
    old = json.loads(memo.read_text(encoding="utf-8")) if memo.is_file() else {}
    seen = old.get("checked", {})
    new = sorted(x for x in why if x not in seen)
    got = ghidra_check(paths, ghidra, cfg, new, gp) if new else {}
    ok = [x for x in new if got.get(x, ("unchecked",))[0] in data_funcs.ADDABLE]
    for x in new:
        seen[x] = [*got.get(x, ("unchecked", "")), why[x]]
    mid = [x for x in why if why[x] == "called" and seen[x][0] == "inside" and x not in old.get("added", [])]
    # A run called it and it starts by pushing a register or PR: an entry even when Ghidra's pseudo-disassembly does not
    # find it terminating (PenPen 8c18ec40, Sofdec's decoder, a tail jmp through a register).
    ok += [x for x in why if why[x] == "called" and seen[x][0] == "invalid" and "prologue" in seen[x][1]
           and x not in old.get("added", []) and x not in ok]
    if mid:  # a run jumped into a body: the entry is real; its jump table's other targets in that body come too
        sib = data_funcs.table_siblings(cfg["binary_path"].read_bytes(), rows, mid)
        for x in sorted(sib):
            seen.setdefault(x, ["inside", "", "jump table of " + sib[x]])
        ok += sorted(set(mid) | set(sib))
    if ok:
        add(paths, ok)
    late = sorted(set(ok) | {x for x in old.get("added", []) if int(x, 16) not in funcs})  # added, catalog failed
    if late:
        for line in clear_entries(ghidra, cfg, late, gp):
            print(line)
    memo.write_text(json.dumps({"checked": seen, "added": sorted(set(old.get("added", [])) | set(ok))}, indent=1) + "\n",
                    encoding="utf-8", newline="\n")
    print(f"auto entries: {len(why)} table-held or called address(es) outside every function, {len(new)} new, "
          f"{len(ok)} added: {' '.join(ok) or 'none'}")
    for x in new:
        if x not in ok:
            print(f"  not added {x} ({why[x]}): {' '.join(seen[x][:2]).strip()}")
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--project", required=True)
    ap.add_argument("--ghidra-project")
    ap.add_argument("--no-ghidra", action="store_true")
    ap.add_argument("--add")
    ap.add_argument("--json")
    ap.add_argument("--auto", help="MEMO json: the boot stage's automatic table and called entries")
    ap.add_argument("--called", help="@FILE of addresses a boot run called with no host function")
    a = ap.parse_args()
    use_project(a.project)
    from core import data_funcs, ghidra, paths
    cfg = paths.config()
    if a.auto:
        called = [f"{(int(x, 16) & 0x1FFFFFFF) | 0x80000000:08x}" for x in expand_addrs([a.called])] if a.called else []
        return auto(paths, ghidra, cfg, pathlib.Path(a.auto), called,
                    pathlib.Path(a.ghidra_project) if a.ghidra_project else None)
    if a.add:
        addrs = expand_addrs([a.add])
        gp = pathlib.Path(a.ghidra_project) if a.ghidra_project else None
        bad = data_funcs.refused(ghidra_check(paths, ghidra, cfg, addrs, gp), addrs)
        for x, why in bad:
            print(f"refused {x}: {why} (only an address that disassembles as a subroutine is added)")
        if bad:
            return 1
        add(paths, addrs)
        for line in clear_entries(ghidra, cfg, addrs, gp):
            print(line)
        return 0
    lo = int(str(cfg["load_address"]), 16)
    hi = lo + cfg["binary_path"].stat().st_size
    funcs = {int(f["addr"], 16) for f in paths.read_json(paths.CATALOG)["functions"]}
    rows = data_funcs.bodies(paths.FUNCTION_BODIES)
    cands = data_funcs.candidates(paths.PACKETS, lo, hi, rows, funcs)
    from core import mid_entries
    pools = mid_entries.pool_words(mid_entries.listings_of(paths.PACKETS))
    for x, users in data_funcs.tables(cfg["binary_path"].read_bytes(), lo, rows, funcs, pools).items():
        if int(x, 16) not in funcs:
            cands.setdefault(x, []).extend(users)
    checked = {} if a.no_ghidra or not cands else ghidra_check(
        paths, ghidra, cfg, sorted(cands), pathlib.Path(a.ghidra_project) if a.ghidra_project else None)
    rows = []
    for x in sorted(cands):
        v, d = checked.get(x, ("unchecked", ""))
        rows.append({"addr": x, "verdict": v, "detail": d, "users": cands[x]})
    by = {}
    for r in rows:
        by[r["verdict"]] = by.get(r["verdict"], 0) + 1
    print(f"{len(rows)} value-used or table-held addresses outside every function body: "
          + ", ".join(f"{k} {n}" for k, n in sorted(by.items())))
    for r in rows:
        if r["verdict"] in ("valid", "code", "unchecked"):
            users = ", ".join(f"{u}@{at}" for u, at in r["users"][:3]) + (" ..." if len(r["users"]) > 3 else "")
            print(f"  {r['addr']} {r['verdict']}: {r['detail']} (used by {users})")
    if a.json:
        pathlib.Path(a.json).write_text(json.dumps(rows, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
