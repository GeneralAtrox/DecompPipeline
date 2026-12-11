"""Names the Sega library functions (Shinobi, Kamui, Ninja, CRI, the SHC runtime) linked into a Dreamcast game, from the
library functions the Dreamcast workspaces that already have names hold: byte signatures with relocations masked.

  py -3.12 libmatch.py build --from WS [--from WS ...] | --scan DIR  [--ref MAP_OR_DIR ...]  --out SIGS.json
  py -3.12 libmatch.py apply --ws WS --sigs SIGS.json --out DIR [--write] [--level N]
  py -3.12 libmatch.py check --ws NAMED_WS --sigs SIGS.json [--level N]   the named game matched with its own left out

build: every function a named workspace's registry (readable/names/*.json) names as library code (outside its scope,
core/scope.py, in a workspace with a game_end, or a name a kit SDK module defines, port/tools/kit_features.py) becomes
a variant: the function's
instruction words with branch displacements leaving it masked, its non-address pool constants, and its address slots
(callees, globals) in order (core/xmatch.normalize), with its name, registry entry and the names of the slots its
registry names. Every distinct variant is kept, so a game of another library build finds its own. --scan DIR takes every
dreamcast_sh4 workspace under DIR (two levels) whose registry names functions, and every link map under DIR/PDBs
(librefs.py: a Sega sample's or another game's map, with its binary when held); --ref adds maps or folders of them. Each
source keeps its library build stamps (versions) and its functions in address order (orders: the order pass). The file
holds masked code of our own discs: it stays out of git (.work).

apply: each catalog function of WS whose masked words and constants equal a variant's is a place for that variant's
name. A name is given only when
  unique     one name fits the place and that name fits no other place, the slots pair consistently (one target
             address per source address, xmatch.pair_slots), and no callee the source names is a function this run
             names otherwise; a place under MIN_WORDS instructions needs one callee that agrees as well, a
             hardware register constant (equal keys: the same register, as syG2FifoIsEmpty's SB_FFST), or its
             address slots at the source's own distances from it (liborder.same_layout: Shc_QuickMoveWords);
  calls      several names fit the place (identical masked bytes) or one name fits several places, and a function named
             above calls or points at it from the slot its source names with one of the candidates.
Names are alias groups (liborder.Groups: the names different sources give one function), so a place two games name
differently is one candidate. Then (level 2 and up, default liborder.DEFAULT_LEVEL) the order-and-context pass
(liborder.propagate): library-object order between named places plus one independent signal; every name records its
evidence. Everything else is reported, never named: ambiguous (candidates), refused (why), and the counts. A name the workspace's
own registry already uses, or an address it already names, is kept as it is. --write writes the workspace's
state/library_functions.json (tools/libclass.py: counted apart, translated and judged like any other function) and
readable/names/library.json (registry rows, "machine": "dclib"; a type the workspace's headers do not declare becomes
void * behind a pointer, else u32, so game.h still builds): the port then treats each name as other ports do (an SDK
module a game.json "sdk" turns on, the host C runtime for the SHC C library names).

check: WS's game is left out of SIGS (Spawn's main and ovl together) and WS is matched as an unnamed game; the names given
are compared with its registry: right (the same alias group, groups from every source), wrong (another name), and names
at addresses it does not name.

Nearest existing: xproject.py match/names - one earlier workspace's names carried through exact byte matches: the first
candidate wins, no uniqueness or callee test, a library name never goes into the game range (game_end is not where
the library starts on every Dreamcast game: Dynamite Cop's library sits below it), and both workspaces must be on this
machine; targets/xbox360_ppc/tools/libmatch.py and targets/xbox_x86/tools/libmatch.py - the same rules on Microsoft's
.lib fingerprints (no Sega library files are used here); tools/sdk_fid.py - Ghidra Function ID over Sega SDK releases,
a Ghidra run per game and only for SDK builds held as files.
"""
import argparse
import collections
import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "port" / "tools"))
from core import xmatch  # noqa: E402
import liborder  # noqa: E402
import librun  # noqa: E402
import librefs  # noqa: E402
import libwrite  # noqa: E402

MIN_WORDS = liborder.MIN_WORDS  # a shorter unique place needs a callee that agrees too (a stub fits anywhere)
FORMAT = 2
ENTRY_KEYS = ("proto", "storage", "varargs", "raw_ret")  # registry fields a variant carries


def registry(ws):
    """{addr: entry} of the workspace's readable/names/*.json."""
    out = {}
    for f in sorted((pathlib.Path(ws) / "readable" / "names").glob("*.json")):
        try:
            out.update(json.loads(f.read_text(encoding="utf-8")).get("functions") or {})
        except (OSError, ValueError, AttributeError):
            continue
    return out


def name_of(entry):
    m = re.search(r"(\w+)\s*\(", (entry or {}).get("proto") or "")
    n = m.group(1) if m else None
    return None if not n or re.fullmatch(r"fn_[0-9a-f]{8}", n) or entry.get("machine") == "autoonboard" else n


def trusted(img, reg, authored=None):
    """{addr: name} of the registry less the names xproject.py imported blind: on a function under MIN_WORDS instructions
    (it took the first byte-equal candidate, and for a tail-jump thunk that is any thunk: Vigilante 8's Link_StartSync
    and Power Stone 2's Music_GetTrack are Sega's kdRecognizeChanged and buSetRetryCount), or on one whose size is not
    within half again of the size the name has where a person gave it (authored: {name: [words]}; Spawn ovl's
    Demo_HasStarted, 44 instructions, is ADXT_Pause; Toy Commander's Demo_HasStarted has 15)."""
    out = {}
    for a, e in reg.items():
        n, f = name_of(e), img.functions.get(a)
        w = int(f["bytes"]) // 2 if f else 0
        sizes = (authored or {}).get(n) or []
        blind = e.get("imported_from") and (w < MIN_WORDS or (sizes and not any(2 * w <= 3 * x and 2 * x <= 3 * w
                                                                                 for x in sizes)))
        if n and not blind:
            out[a] = n
    return out


def authored_sizes(sources):
    """{name: [words]} of the names a person gave (not imported) in the named workspaces."""
    out = collections.defaultdict(list)
    for ws in sources:
        img = xmatch.Image(ws)
        for a, e in registry(ws).items():
            n, f = name_of(e), img.functions.get(a)
            if n and f and not e.get("imported_from"):
                out[n].append(int(f["bytes"]) // 2)
    return dict(out)


def label(ws):
    """The workspace's name from its game folder on: PowerStone2/decomp/main, ToyCommander/decomp."""
    parts = pathlib.Path(ws).resolve().parts
    i = next((i for i, p in enumerate(parts) if p.startswith("decomp")), len(parts) - 1)
    return "/".join(parts[max(0, i - 1):])


def kit_names():
    try:
        import kit_features
        return set(kit_features.features()["names"])
    except (ImportError, OSError, KeyError):
        return set()


def variants(ws, kit, authored=None):
    """The library variants of one named workspace, and its functions in address order (liborder.order_rows)."""
    img, reg = xmatch.Image(ws), registry(ws)
    names = trusted(img, reg, authored)
    ranged = int(str(json.loads((pathlib.Path(ws) / "project.json").read_text(encoding="utf-8")).get("game_end") or 0), 16)
    out = []
    for a, e in sorted(reg.items()):
        n = names.get(a)
        if not n or ((img.in_scope(a) or not ranged) and n not in kit) or a not in img.functions:
            continue
        row = variant(img, a, n, names, label(ws))
        if row:
            row["entry"] = {k: e[k] for k in ENTRY_KEYS if k in e}
            out.append(row)
    return out, liborder.order_rows(img, names)


def variant(img, a, n, names, source):
    got = xmatch.normalize(img, a)
    if not got or not got[0]:
        return None
    words, consts, slots = got
    callees = {i: names[liborder.fn(s)] for i, s in enumerate(slots) if names.get(liborder.fn(s))}
    return {"name": n, "words": "".join(f"{w:04x}" for w in words), "consts": [list(c) for c in consts],
            "slots": list(slots), "callees": {str(i): c for i, c in callees.items()}, "entry": {}, "source": source,
            "addr": a}


def ref_variants(map_path, binary):
    """A reference map's variants (none without a binary that fits it), its order and versions."""
    r, lab = librefs.RefImage(map_path, binary), librefs.label(map_path)
    out = [v for v in (variant(r, a, n, r.names, lab) for a, n in sorted(r.names.items()) if r.data) if v]
    order = liborder.order_rows(r, r.names, [a for a, _ in r.order])
    return lab, out, order, r.versions, {"kind": r.kind, "binary": bool(r.data), "fit": round(r.fit, 2)}


def scan(folder):
    """dreamcast_sh4 workspaces under folder (two levels down) whose registry names a function."""
    found = []
    for pj in sorted({*pathlib.Path(folder).glob("*/decomp*/project.json"), *pathlib.Path(folder).glob("*/decomp/*/project.json")}):
        try:
            if json.loads(pj.read_text(encoding="utf-8")).get("target") != "dreamcast_sh4":
                continue
        except (OSError, ValueError):
            continue
        if any(name_of(e) for e in registry(pj.parent).values()):
            found.append(pj.parent)
    return found


def stamps_of(ws):
    sys.path.insert(0, str(ROOT / "tools"))
    import symset_sega
    try:
        b = (pathlib.Path(ws) / json.loads((pathlib.Path(ws) / "project.json").read_text(encoding="utf-8"))["binary"])
        return {k: v[-1][0] for k, v in symset_sega.stamps(b.read_bytes()).items()}
    except (OSError, ValueError, KeyError):
        return {}


def build(sources, refs=()):
    """sources: workspaces; refs: [(map, binary or None)] (librefs.find)."""
    kit, rows, per, orders, versions, kinds = kit_names(), [], {}, {}, {}, {}
    authored = authored_sizes(sources)
    for ws in sources:
        got, order = variants(ws, kit, authored)
        per[label(ws)], orders[label(ws)], versions[label(ws)] = len(got), order, stamps_of(ws)
        rows += got
    for m, b in refs:
        lab, got, order, ver, kind = ref_variants(m, b)
        if order:
            per[lab], orders[lab], versions[lab], kinds[lab] = len(got), order, ver, kind
            rows += got
    keys = {(r["words"], tuple(map(tuple, r["consts"]))) for r in rows}
    return {"format": FORMAT, "sources": per, "variants": rows, "signatures": len(keys), "orders": orders,
            "versions": versions, "references": kinds, "authored": authored}


# ------------------------------------------------------------------------------------------------------------- apply
def places(img):
    """{addr: (key, slots, words)} of every catalog function that normalizes."""
    out = {}
    for a in img.functions:
        got = xmatch.normalize(img, a)
        if got and got[0]:
            out[a] = (("".join(f"{w:04x}" for w in got[0]), tuple(got[1])), got[2], len(got[0]))
    return out


def own_game(pl, sigs, share=0.9, least=20):
    """The game (liborder.game_of) among a signature file's sources that is this image itself, or None: nearly all of
    that source's variants have the same masked code at the same address here. Code at its address is the disc's
    identity; folder labels differ between machines (the route test's RouteCheckDreamCast is DynamiteCop)."""
    seen, same = collections.Counter(), collections.Counter()
    for v in sigs["variants"]:
        if v.get("addr") and not v["source"].startswith("ref:"):
            seen[v["source"]] += 1
            got = pl.get(v["addr"])
            same[v["source"]] += bool(got) and got[0] == (v["words"], tuple(map(tuple, v["consts"])))
    fit = sorted((same[s] / n, s) for s, n in seen.items() if n >= least)
    return liborder.game_of(fit[-1][1]) if fit and fit[-1][0] >= share else None


def match(img, sigs, leave_out=None, level=liborder.DEFAULT_LEVEL, leave_own=False):
    """-> {"named": {addr: row}, "ambiguous": {addr: [names]}, "refused": {addr: why}, "numbers": {...}}. leave_out: a
    game (liborder.game_of) whose sources are not used; leave_own: also leave out the source that is this game itself
    (own_game), so a file built with this game in it names what it would for a brand-new game."""
    pl = places(img)
    own = own_game(pl, sigs) if leave_own else None
    used = [v for v in sigs["variants"] if liborder.game_of(v["source"]) not in (leave_out, own)]
    groups = liborder.Groups(used, kit_names())
    by_key = collections.defaultdict(list)
    for v in used:
        by_key[(v["words"], tuple(map(tuple, v["consts"])))].append(dict(v, name=groups.of(v["name"])))
    cands = {a: by_key[k] for a, (k, _, _) in pl.items() if k in by_key}
    names_at = {a: sorted({v["name"] for v in vs}) for a, vs in cands.items()}
    where = collections.defaultdict(set)
    for a, ns in names_at.items():
        for n in ns:
            where[n].add(a)

    def fits(a, v):  # the variant's slots pair consistently with the place's (xmatch's exact-match rule)
        return xmatch.pair_slots(v["slots"], list(pl[a][1])) is not None

    def callee_votes(a, n, named):
        agree = disagree = 0
        for v in cands[a]:
            if v["name"] != n or not fits(a, v):
                continue
            for i, cn in v["callees"].items():
                got = named.get(liborder.fn(pl[a][1][int(i)]))
                if got:
                    agree += got["name"] == groups.of(cn)
                    disagree += got["name"] != groups.of(cn)
        return agree, disagree

    named, refused = {}, {}
    for a, ns in names_at.items():
        if len(ns) == 1 and len(where[ns[0]]) == 1:
            vs = [v for v in cands[a] if fits(a, v)]
            if vs:
                named[a] = {"name": ns[0], "tier": "unique", "variant": vs[0]}
            else:
                refused[a] = f"{ns[0]}: the address slots do not pair"
    changed = True
    while changed:  # a callee the source names otherwise than this run does: the match goes
        changed = False
        for a in sorted(named):
            if callee_votes(a, named[a]["name"], named)[1]:
                refused[a] = f"{named.pop(a)['name']}: a callee the source names is named otherwise here"
                changed = True
    for a in sorted(named):
        agree = callee_votes(a, named[a]["name"], named)[0]
        named[a]["agree"] = agree
        hw = any(c[0] == 4 and liborder.is_hw(c[1]) for c in pl[a][0][1])  # reads or writes one named register
        if pl[a][2] < MIN_WORDS and not agree and not hw and not any(
                v["name"] == named[a]["name"] and liborder.same_layout(a, pl[a], v) for v in cands[a]):
            refused[a] = f"{named.pop(a)['name']}: {pl[a][2]} instructions, no callee that agrees, no hardware register"
    changed = level >= 1
    while changed:  # calls: a named function's source says which candidate a place it reaches is
        changed = False
        taken = {r["name"] for r in named.values()}
        for a in sorted(named):
            for v in cands.get(a, ()):
                if v["name"] != named[a]["name"] or not fits(a, v):
                    continue
                for i, cn in v["callees"].items():
                    y, cn = liborder.fn(pl[a][1][int(i)]), groups.of(cn)
                    if y in named or y not in names_at or cn not in names_at[y] or cn in taken:
                        continue
                    vs = [w for w in cands[y] if w["name"] == cn and fits(y, w)]
                    if vs:
                        named[y] = {"name": cn, "tier": "calls", "variant": vs[0], "agree": 1, "by": a}
                        taken.add(cn)
                        changed = True
    if level >= 2:
        orders = {k: v for k, v in (sigs.get("orders") or {}).items() if liborder.game_of(k) not in (leave_out, own)}  # own: its
        # order too (2026-12-08: kept, it stopped the api tier naming Dynamite Cop's ADXF/gdFs objects, 17 rows; no title)
        librun.name_objects(img, pl, named, orders, groups, libwrite.kit_protos())  # api tier: no code, kit API
        liborder.propagate(img, pl, named, cands, orders, groups, liborder.Facts(used, groups), level)
        best = {}
        for v in used:
            best.setdefault(groups.of(v["name"]), v) if v["entry"] else None
        for a, r in named.items():
            if r["variant"] is None:
                r["variant"] = dict(best.get(r["name"]) or {"entry": {}, "source": "order", "addr": "", "words": ""},
                                    words=pl[a][0][0])
    for r in named.values():
        r["aliases"] = groups.aliases(r["name"])
    refused = {a: why for a, why in refused.items() if a not in named}
    amb = {a: ns for a, ns in names_at.items() if a not in named and a not in refused}
    tiers = collections.Counter(r["tier"] for r in named.values())
    return {"named": named, "ambiguous": amb, "refused": refused, "groups": groups,
            "numbers": {"catalog functions": len(img.functions), "signatures": len(by_key),
                        "places with a signature": len(cands), "named": len(named), "named unique": tiers["unique"],
                        "named by calls": tiers["calls"], "named by order": tiers["order"],
                        "named by api": tiers["api"],
                        "ambiguous (not named)": len(amb), "refused": len(refused),
                        "own game's variants left out": len(sigs["variants"]) - len(used)}, "own game": own}

def check(ws, sigs, level=liborder.DEFAULT_LEVEL):
    """Leave-one-out: WS's game matched with its own sources left out, against its registry (alias groups of every
    source decide what is the same name)."""
    img = xmatch.Image(ws)
    reg = trusted(img, registry(ws), sigs.get("authored"))
    game = liborder.game_of(label(ws))
    got = match(img, sigs, leave_out=game, level=level)
    own = [variant(img, a, reg[a], reg, label(ws)) for a in got["named"] if reg.get(a) and a in img.functions]
    full = liborder.Groups(sigs["variants"] + [v for v in own if v], kit_names())  # the game's own names join too
    right = wrong = unnamed = 0
    bad = []
    for a, r in sorted(got["named"].items()):
        have = reg.get(a)
        if have is None:
            unnamed += 1
        elif full.of(have) == full.of(r["name"]):
            right += 1
        else:
            wrong += 1
            bad.append(f"{a} {r['name']} ({r['tier']}; registry: {have}) {json.dumps(r.get('evidence') or {})[:200]}")
    mine = sum(1 for v in sigs["variants"] if liborder.game_of(v["source"]) == game)
    return {**got["numbers"], "own variants (left out)": mine, "right": right, "wrong": wrong,
            "named where the registry has no name": unnamed, "wrong examples": bad[:10]}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--from", dest="src", action="append", default=[])
    b.add_argument("--scan")
    b.add_argument("--ref", action="append", default=[])
    b.add_argument("--out", required=True)
    for n in ("apply", "check"):
        p = sub.add_parser(n)
        p.add_argument("--ws", required=True)
        p.add_argument("--sigs", required=True)
        p.add_argument("--level", type=int, default=liborder.DEFAULT_LEVEL)
        if n == "apply":
            p.add_argument("--out", required=True)
            p.add_argument("--write", action="store_true")
    a = ap.parse_args(argv)
    if a.cmd == "build":
        src = [pathlib.Path(x) for x in a.src] + (scan(a.scan) if a.scan else [])
        refs = [r for x in a.ref + ([str(pathlib.Path(a.scan) / "PDBs")] if a.scan else []) for r in librefs.find(x)]
        if not src and not refs:
            sys.exit("no named Dreamcast workspace or reference map given or found")
        sigs = build(src, refs)
        pathlib.Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        pathlib.Path(a.out).write_text(json.dumps(sigs) + "\n", encoding="utf-8")
        print(f"{len(sigs['variants'])} variants, {sigs['signatures']} signatures from "
              + ", ".join(f"{k} {v}" for k, v in sigs["sources"].items()) + f" -> {a.out}")
        return
    sigs = json.loads(pathlib.Path(a.sigs).read_text(encoding="utf-8"))
    if a.cmd == "check":
        print(json.dumps(check(a.ws, sigs, a.level), indent=1))
        return
    got = match(xmatch.Image(a.ws), sigs, level=a.level)
    libwrite.report(a.out, got)
    msg = ", ".join(f"{k} {v}" for k, v in got["numbers"].items())
    if a.write:
        n, kept = libwrite.write(a.ws, got, a.sigs, sigs)
        msg += f"; {n} registry rows written (readable/names/library.json), {kept} kept as the registry had them"
    print(msg)


if __name__ == "__main__":
    main()
