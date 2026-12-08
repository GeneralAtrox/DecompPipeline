"""Accuracy of libmatch's library names against a game's own linker map (libmatch.py --map).

Counts, over the places libmatch named: the map names a function there too (raw: one of the map's names equals ours;
stripped: equal after C++ decoration, template arguments, the stdcall suffix and leading underscores are taken off, or
the last "::" part agrees, which covers identical functions the linker folded under another name), the map names
another function there (disagree), or the map has no function there (absent). Recall: the map's functions from the
kits' libraries (by the map's "lib:object" column, against the .lib names the kits hold) of 16 bytes or more (to the
next map function) that libmatch named; also without the link-time-optimised libraries, whose machine code no kit holds.

Nearest existing: targets/xbox_x86/translator/xbx86/mapfile.py - reads and binds the map; it compares nothing.
"""
import collections
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "translator"))
from xbx86 import mapfile  # noqa: E402


def norm(n):
    n = n.strip("`'")
    if n.startswith("?"):
        parts = n[1:].split("@@")[0].split("@")
        return "::".join(reversed([p for p in parts if p]))
    return re.sub(r"^[_@]+", "", re.sub(r"@\d+$", "", n))


def core(n):
    n = n.strip("`'")
    if n.startswith("?"):
        n = n.lstrip("?")
        return (n[1:] if n.startswith("$") else n).split("@")[0]
    return re.sub(r"^[_@]+", "", re.sub(r"@\d+$", "", n))


def same(ours, theirs):
    a, b = {norm(n) for n in ours}, {norm(n) for n in theirs}
    return bool(a & b or {n.split("::")[-1] for n in a} & {n.split("::")[-1] for n in b}
                or {core(n) for n in ours} & {core(n) for n in theirs})


def check(map_path, x, tsv, kits, log=print):
    """The numbers of the module docstring, printed and returned."""
    if x is None:
        log("map check: needs --xbe (the map is bound to the XBE's header)")
        return {"error": "needs --xbe"}
    fns = mapfile.functions(mapfile.parse(pathlib.Path(map_path).read_text(encoding="latin-1")), x)
    at = {f["addr"]: f for f in fns}
    stems = {f[:-4] for b in kits.held for f in kits.idx(b)}
    ends = {}
    for f, g in zip(fns, fns[1:] + [None]):
        s = next(t for t in x["sections"] if t["va"] <= f["addr"] < t["va"] + t["vsize"])
        ends[f["addr"]] = min(g["addr"] if g else 1 << 32, s["va"] + s["vsize"])
    rows = [ln.split("\t") for ln in pathlib.Path(tsv).read_text(encoding="utf-8").splitlines()[1:]]
    count, by_tier, examples, amb = collections.Counter(), collections.defaultdict(collections.Counter), [], collections.Counter()
    named = set()
    for addr, name, lib, obj, length, conf in rows:
        a, tier = int(addr, 16), conf.split(" (")[0]
        f = at.get(a)
        if tier == "ambiguous":
            amb["map names a candidate" if f and same(name.split("|"), f["names"]) else "other"] += 1
            continue
        named.add(a)
        if f is None:
            k = "absent"
        elif name in f["names"]:
            k = "agree raw"
        elif same([name], f["names"]):
            k = "agree stripped"
        else:
            k = "disagree"
            examples.append(f"{addr} ours {name} ({lib}) map {'|'.join(f['names'][:3])} ({f['lib']}:{f['obj']})")
        count[k] += 1
        by_tier[tier][k] += 1
    lib_fns = [f for f in fns if f["lib"] and f["lib"].lower().removesuffix(".lib") in stems
               and ends[f["addr"]] - f["addr"] >= 16]
    plain = [f for f in lib_fns if "ltcg" not in f["lib"].lower()]
    out = {"named": len(named), "map_names_too": count["agree raw"] + count["agree stripped"] + count["disagree"],
           "agree_raw": count["agree raw"], "agree_stripped": count["agree raw"] + count["agree stripped"],
           "disagree": count["disagree"], "absent": count["absent"], "by_tier": {k: dict(v) for k, v in by_tier.items()},
           "ambiguous": dict(amb), "map_library_functions_16": len(lib_fns),
           "recall": sum(f["addr"] in named for f in lib_fns), "map_library_functions_16_not_ltcg": len(plain),
           "recall_not_ltcg": sum(f["addr"] in named for f in plain), "disagree_examples": examples[:20]}
    log(f"map check: {out['named']} named, map names {out['map_names_too']} of them: agree {out['agree_raw']} raw / "
        f"{out['agree_stripped']} stripped, disagree {out['disagree']}; absent from the map {out['absent']}")
    log(f"  by tier {out['by_tier']}; ambiguous places {dict(amb)}")
    log(f"  recall: {out['recall']} of {len(lib_fns)} map library functions of 16+ bytes "
        f"({100 * out['recall'] / max(1, len(lib_fns)):.1f}%); without LTCG libraries {out['recall_not_ltcg']} of {len(plain)} "
        f"({100 * out['recall_not_ltcg'] / max(1, len(plain)):.1f}%)")
    for e in examples[:10]:
        log("  disagree: " + e)
    return out
