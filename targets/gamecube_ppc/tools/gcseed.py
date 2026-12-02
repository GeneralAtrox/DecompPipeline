"""The game's own dtk function starts that DP's catalogue lacks, written as seed entries for the next setup.

A GameCube game with a decomp-toolkit split keeps dtk's `symbols.txt` in its record (project.json "match" "symbols").
dtk finds function starts Ghidra's analysis does not: code reached only through data tables of pointers, small stubs
between functions. Skies of Arcadia Legends: 398 of dtk's 7,117 functions start outside every one of the catalogue's
6,751 bodies, so they were never translated or judged.

  gaps   lists every dtk function that starts outside every catalogued body (state/function_bodies.txt), and the ones
         that start inside a body (reported, never seeded: seeding one would split a function Ghidra joined). Exit 1
         when any start is in a gap: the drift check. --list writes the gap starts, one hex address a line.
  write  adds the gap starts to the workspace's seed entries file (project.json "seed_entries", which TcSetup makes
         entry points and functions at the next `decomp.py setup`); existing lines are kept, nothing is repeated. With
         no "seed_entries" in project.json it writes `state/dtk_seeds.txt` and names it there.

Clean room: only the game's own split. A symbols file under a folder holding CLEANROOM.md (an answer-key decomp's
config, which tools/gc_truth.py reads for scoring only) is refused.

Nearest existing: targets/xbox360_ppc catfeed.py (feeds a port kit's starts into an Xbox 360 catalogue, no Ghidra) and
TcSetup's seed_entries (GameCube REL seeds from gcrel.py) - neither reads dtk's split; this feeds the second from it.

usage: python targets/gamecube_ppc/tools/gcseed.py gaps  <workspace> [--symbols FILE] [--list OUT]
       python targets/gamecube_ppc/tools/gcseed.py write <workspace> [--symbols FILE]
"""
import argparse
import bisect
import json
import pathlib
import re
import sys

_SYM = re.compile(r"^\s*([^\s=]+)\s*=\s*([.\w]+):0x([0-9A-Fa-f]+);(.*)$")
DEFAULT_SEEDS = "state/dtk_seeds.txt"


def dtk_functions(text):
    """[(addr, name)] of the type:function symbols of a dtk symbols.txt, in address order."""
    out = {}
    for line in text.splitlines():
        m = _SYM.match(line)
        if m and "type:function" in m.group(4):
            out[int(m.group(3), 16)] = m.group(1)
    return sorted(out.items())


def catalogue(text):
    """(starts, ranges) of a function_bodies.txt: lines "FUNC START END" (END exclusive), several lines a function."""
    starts, ranges = set(), []
    for line in text.splitlines():
        p = line.split()
        if len(p) >= 3:
            starts.add(int(p[0], 16))
            ranges.append((int(p[1], 16), int(p[2], 16), int(p[0], 16)))
    return starts, sorted(ranges)


def owner(addr, ranges, lows):
    """The catalogued function whose body holds addr, else None (catalogued bodies do not overlap)."""
    i = bisect.bisect_right(lows, addr) - 1
    return ranges[i][2] if i >= 0 and ranges[i][0] <= addr < ranges[i][1] else None


def refuse_answer_key(path):
    for d in [path.parent, *path.parents]:
        if (d / "CLEANROOM.md").exists():
            raise SystemExit(f"gcseed: refused: {path} is under {d}, which holds CLEANROOM.md (an answer key, scoring only)")


def project(ws):
    return json.loads((ws / "project.json").read_text(encoding="utf-8"))


def symbols_path(ws, given):
    if given:
        return pathlib.Path(given).resolve()
    rel = (project(ws).get("match") or {}).get("symbols")
    if not rel:
        raise SystemExit("gcseed: project.json has no match.symbols; pass --symbols")
    return (ws / rel).resolve()


def find_gaps(ws, symbols=None):
    """{"gap": [(addr, name)], "inside": [(addr, name, owner)], "catalogued": n, "dtk": n}."""
    sym = symbols_path(ws, symbols)
    refuse_answer_key(sym)
    funcs = dtk_functions(sym.read_text(encoding="utf-8", errors="replace"))
    starts, ranges = catalogue((ws / "state" / "function_bodies.txt").read_text(encoding="utf-8"))
    lows = [r[0] for r in ranges]
    gap, inside = [], []
    for a, n in funcs:
        if a in starts:
            continue
        o = owner(a, ranges, lows)
        (gap.append((a, n)) if o is None else inside.append((a, n, o)))
    return {"gap": gap, "inside": inside, "catalogued": len(starts), "dtk": len(funcs)}


def seeds_file(ws):
    """(path, set in project.json already)."""
    rel = project(ws).get("seed_entries")
    return (ws / (rel or DEFAULT_SEEDS)), bool(rel)


def write(ws, symbols=None):
    """Add the gap starts to the seed entries file; returns (path, added, total)."""
    found = find_gaps(ws, symbols)
    path, named = seeds_file(ws)
    old = [ln.strip().lower() for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()] \
        if path.exists() else []
    have = {int(x, 16) for x in old}
    new = [f"{a:08x}" for a, _ in found["gap"] if a not in have]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(f"{x}\n" for x in old + new), encoding="utf-8")
    if not named:
        cfg = project(ws)
        cfg["seed_entries"] = DEFAULT_SEEDS
        (ws / "project.json").write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    return path, len(new), len(old) + len(new)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", choices=["gaps", "write"])
    ap.add_argument("workspace")
    ap.add_argument("--symbols")
    ap.add_argument("--list")
    a = ap.parse_args(argv)
    ws = pathlib.Path(a.workspace).resolve()
    if a.cmd == "write":
        path, added, total = write(ws, a.symbols)
        print(f"gcseed: {added} seed entries added, {total} in {path}")
        return 0
    f = find_gaps(ws, a.symbols)
    print(f"gcseed: dtk {f['dtk']} functions, catalogue {f['catalogued']}; start in a gap: {len(f['gap'])}; "
          f"start inside a catalogued body (not seeded): {len(f['inside'])}")
    for a_, n, o in f["inside"][:20]:
        print(f"  inside {a_:08x} ({n}) in {o:08x}")
    if a.list:
        pathlib.Path(a.list).write_text("".join(f"{x:08x}\n" for x, _ in f["gap"]), encoding="utf-8")
    return 1 if f["gap"] else 0


if __name__ == "__main__":
    sys.exit(main())
