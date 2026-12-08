"""The original Xbox's code stages for tools/AutoOnboard/autoonboard.py: census (function starts and the kit catalogue, no
Ghidra), symbols (the census's own linker map, then the XDK library part, onboard_xdklib.py), translate (the target's kit
judge) and adapters(), the console's row of every stage for onboard_stages._table. Disc and extract are onboard_xbox.py.

Census. A linker map that lies beside the image or the XBE, on the disc (.work/onboard/maps) or in <project>/reference is used
only when mapfile.py's own binding checks hold (the map's link timestamp is the XBE's, its entry is the XBE's, one address
offset for every function); a map of another build is refused and counted, never half used. With none bound the starts come
from targets/xbox_x86/tools/census_starts.py (calls, pointers, vtables, tail jumps; a prologue nothing refers to is a
candidate, kept apart). catalog_inputs.py writes catalog_inputs.json and kit_catalog.py the kit's catalogue files. Checks
here, on what was written: every start lies in the image's loaded sections, no start lies inside another function's body
(state/function_bodies.txt), no candidate is in the function list.

Nearest existing: tools/AutoOnboard/onboard_x360.py Census and onboard_symbols.Symbols - the Xbox 360's census is a Ghidra
catalog with a decode audit, and its symbols stage matches other builds' PDB/MAP sets with a PowerPC matcher; neither reads an
XBE's map or runs without Ghidra. onboard_xbox.py holds the disc stages (each file under the 400-line cap).
"""
import bisect
import json
import pathlib

import onboard_stages as S
import onboard_symbols as SYM
import onboard_xbox as XB
import onboard_xdklib as XL

T = XB.T
CENSUS_S = 1800


def maps(ctx, dv):
    """Linker maps that may be this build's: beside the image or the XBE, from the disc, in <project>/reference."""
    dirs = {pathlib.Path(dv["paths"]["image"]).parent, pathlib.Path(dv["paths"]["xbe"]).parent,
            ctx.project / S.STATE_DIR / "maps", ctx.project / "reference"}
    return sorted({p for d in dirs if d.is_dir() for p in d.iterdir() if p.is_file() and p.suffix.lower() == ".map"})


def bind(ctx, dv, x):
    """(the map that binds to this XBE or None, its function count, {map name: why refused})."""
    from xbx86 import mapfile
    best, refused = (None, 0), {}
    for m in maps(ctx, dv):
        try:
            n = len(mapfile.functions(mapfile.parse(m.read_text(encoding="latin-1")), x))
        except (mapfile.MapError, OSError, ValueError, IndexError, KeyError) as e:
            refused[m.name] = str(e)[:160]
            continue
        if n > best[1]:
            best = (m, n)
    return best[0], best[1], refused


def check(ws, ci, info):
    """The census's built-in checks on what it wrote; a broken one is a StageError naming the first address."""
    starts = sorted(int(f["addr"], 16) for f in ci["functions"])
    loaded = [(s["va"], s["va"] + min(s["vsize"], s["rawsize"])) for s in info["sections"]]
    bad = [a for a in starts if not any(lo <= a < hi for lo, hi in loaded)]
    rows = sorted((int(lo, 16), int(hi, 16), int(e, 16)) for e, lo, hi in (ln.split() for ln in (
        ws / "state" / "function_bodies.txt").read_text(encoding="ascii").splitlines() if ln.strip()))
    los = [r[0] for r in rows]
    inner = []
    for a in starts:
        i = bisect.bisect_right(los, a) - 1
        if i >= 0 and a < rows[i][1] and rows[i][2] != a:
            inner.append((a, rows[i][2]))
    both = set(ci.get("candidates") or []) & {f["addr"] for f in ci["functions"]}
    for what, got, first in (("function start(s) outside the image's loaded sections", bad, bad[:1]),
                             ("function start(s) inside another function's body", inner, inner[:1]),
                             ("candidate(s) in the function list", both, sorted(both)[:1])):
        if got:
            raise S.StageError(f"census check: {len(got)} {what} (first {first[0]})", ["a census whose checks hold"],
                               f"read {ws / 'catalog_inputs.json'} and state/function_bodies.txt; a translator or census fix")
    return len(rows)


class Census(S.Built):
    tools = (f"{T}/tools/catalog_inputs.py", f"{T}/tools/census_starts.py", f"{T}/tools/kit_catalog.py",
             f"{T}/translator/xbx86/mapfile.py", "tools/jobreg.py", "tools/bounded.py")

    def calls(self, ctx):
        return ["the linker maps beside the image or XBE, on the disc (.work/onboard/maps) and in <project>/reference, each "
                "bound to this XBE by mapfile.py's checks (link timestamp, entry, one address offset) or refused",
                f"tools/jobreg.py run -- tools/bounded.py {CENSUS_S} -- {T}/tools/catalog_inputs.py XBE <project>/decomp "
                "[--map MAP] (starts from the bound map, else census_starts.py; kit_catalog.py: state/catalog.json, "
                "code_ranges.txt, function_bodies.txt; no Ghidra)",
                "checks: every start in the image's loaded sections, none inside another body, candidates kept apart"]

    def run(self, ctx):
        ws, dv = S.ws_of(ctx), ctx.verdicts["disc"]
        x, _data = XB.facts(ctx, dv["paths"]["xbe"])
        m, n, refused = bind(ctx, dv, x)
        cat = ws / "state" / "catalog.json"
        argv = [f"{T}/tools/catalog_inputs.py", dv["paths"]["xbe"], ws] + (["--map", m] if m else [])
        rc, tail = S.run_tool(ctx, "census", argv, CENSUS_S, produces=cat,
                              why=f"onboard census of {ctx.name}: function starts and the kit catalogue (no Ghidra)")
        if rc or not cat.is_file():
            raise S.StageError(f"catalog_inputs.py exited {rc}: {' | '.join(tail[-3:])}", ["the census's catalogue"],
                               f"read {S.log_path(ctx, 'census')}")
        ci = json.loads((ws / "catalog_inputs.json").read_text(encoding="utf-8"))
        info = json.loads((ws / "image.json").read_text(encoding="utf-8"))
        st, rows = ci["stats"], json.loads(cat.read_text(encoding="utf-8"))["functions"]
        assert not m or st.get("by_source") == {"map": n}, f"the census used {st.get('by_source')}, the bound map gives {n}"
        bodies = check(ws, ci, info)
        cs = st.get("census") or {}
        cand = len(ci.get("candidates") or [])
        src = f"the map {m.name}" if m else "the census (calls, pointers, vtables, tail jumps)"
        return {"numbers": {"starts": st["functions"], **{f"from {k}": v for k, v in st["by_source"].items()},
                            "candidates (not functions)": cand, "refused": sum((cs.get("refused") or {}).values()),
                            "map": m.name if m else "none", "maps refused": len(refused), "library (map)": st.get("library"),
                            "catalog": len(rows), "body ranges": bodies, "empty bodies": sum(1 for r in rows if not r["insns"])},
                "paths": {"catalog": str(cat), "catalog_inputs": str(ws / "catalog_inputs.json"), **({"map": str(m)} if m else {})},
                "message": f"{st['functions']} function starts from {src}; {cand} candidates kept apart; {len(rows)} in the kit "
                           f"catalogue, {bodies} body ranges; checks hold" + "".join(f"; map {k} refused: {v}" for k, v in refused.items()),
                "next": [] if m else ["Without a map the census misses code nothing refers to (ATV3 against its map: 4,826 "
                                      "of 7,043 found): the candidates show where it is"]}


class MapNames:
    """The original Xbox's symbol part besides the XDK libraries: the census's own map (no other build's sets: no x86 set matcher)."""
    tools = ()
    libraries = "onboard_xdklib"
    plan = ["names.json: every name of the census's bound linker map (tier \"map\", lib and object from its lib:object column)"]


class Symbols(SYM.Symbols):
    def __init__(self):
        super().__init__(MapNames)

    def calls(self, ctx):
        return [XL.plan(ctx), *MapNames.plan, "a map's own name wins over a library match, and is counted"]

    def run_sets(self, ctx):
        ws, out = S.ws_of(ctx), ctx.project / S.STATE_DIR / "symbols"
        ci = json.loads((ws / "catalog_inputs.json").read_text(encoding="utf-8"))
        cv = ctx.verdicts.get("census", {})
        mp = (cv.get("numbers") or {}).get("map") or "none"
        names = {f["addr"]: {"name": f["names"][0], "names": f["names"], "tier": "map", "dev": "", "module": f.get("obj") or "",
                             "lib": f.get("lib") or "", "proto": "", "set": mp}
                 for f in ci["functions"] if f.get("source") == "map"}
        out.mkdir(parents=True, exist_ok=True)
        (out / "names.json").write_text(json.dumps(names, indent=0), encoding="utf-8")
        lib, total = sum(1 for v in names.values() if v["lib"]), len(ci["functions"])
        return {"numbers": {"map": mp, "map names": len(names), "map library functions": lib, "map game functions": len(names) - lib,
                            "named %": round(100 * len(names) / max(1, total), 1)},
                "paths": {"names": str(out / "names.json")},
                "message": (f"map {mp}: {len(names)} of {total} functions named ({lib} from libraries, {len(names) - lib} game)"
                            if names else "no map: 0 names from it"), "next": []}


def adapters():
    """{stage: adapter}: the original Xbox's own; the stages every console shares (project, machine, register, gaps) come
    from their rows in onboard_stages._table."""
    no = "Xbox: no launcher path for it yet (port/README.md, Not on the base yet), so no Start Game.bat to start a window"
    return {"disc": XB.Disc(), "extract": XB.Extract(), "census": Census(), "symbols": Symbols(),
            "window": S.NotApplicable(no),
            "boot": S.NotBuilt("the original Xbox port kit (D3D8 and DSOUND replaced at their call sites on Direct3D 11, the "
                               "kernel behind the import stubs: docs/XBOX_X86_TARGET.md section 5) is designed, not built: "
                               "there is no kit boundary to build the translated C on yet"),
            "estimate": __import__("onboard_estimate").Estimate(), "translate": __import__("onboard_translate").Translate()}
