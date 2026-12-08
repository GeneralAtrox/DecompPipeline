"""Names the XDK library functions statically linked into an original Xbox game, by fingerprints of the XDK's own .lib
files.

One command, for any game:
  py -3.12 libmatch.py --xdk <folder of XDK builds> --out <folder> (--xbe <default.xbe> | --ws <workspace>) [--map M]
The XBE's library table says which libraries, at which build, were linked in; libselect picks each one's kit (the
nearest held build; a neighbour kit is marked in every confidence it gives) and file(s), and xdkfp fingerprints each
file once (cached by its sha1 outside the repository). With --ws the image is the workspace's image.bin (checked to be
the XBE's when --xbe is given too) and its catalog says which sections hold code.

Matching. Each searchable function's bytes, with every relocated byte a wildcard, are looked up at every byte place of
the image's code sections through an 8-byte anchor no relocation touches, then compared in full. A place whose
references to the function's own section (jump tables) do not point back into it is refused. Then, as the Xbox 360
tool does:
  unique     one name fits the place, and that name fits nowhere else (a file-local name may fit several places).
             Two unique places that overlap keep the longer; a hit starting inside a named body is dropped.
  calls      several names fit (identical bytes once addresses are wildcards), or one name fits several places. The
             placed functions' relocations say where their targets are (a call's destination, a pointer); a symbol all
             references agree on has a known address, which picks the candidate. Repeated until nothing changes.
  order      n places share the same n names of one object: the k-th place is the object's k-th function.
  ambiguous  what is left: reported with every candidate name joined by "|", never named.
Link-time-optimised libraries (d3d8ltcg, xgraphicsltcg) hold no machine code: only their plain twin is searched, and
what the game's own link changed is not found. That is reported, not worked around.

Writes <out>/xdk_functions.tsv (address, name, library as table:file, object, length, confidence), xdk_referenced.tsv
(addresses the matched functions' relocations agree on whose own body was not matched) and xdk_report.json. --map
compares the names with the game's linker map (libcheck.py). Built-in checks: every named place lies in the image's
code, no two named places overlap, and a global name is given to one place only.

Nearest existing: targets/xbox360_ppc/tools/libmatch.py - the same tiers and outputs for an Xbox 360 XEX; it hashes
4-byte PowerPC words at aligned places and reads XEX headers, so it cannot search byte-aligned x86 code or read an XBE.
"""
import argparse
import bisect
import collections
import hashlib
import json
import pathlib
import sys
import time

import numpy as np

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "translator"))
import coff  # noqa: E402
import libcheck  # noqa: E402
import libselect  # noqa: E402
import xdkfp  # noqa: E402
from xbx86 import xbe as XBE  # noqa: E402

NAMED = ("unique", "resolved-by-calls", "resolved-by-order")


def load_game(xbe_path, ws):
    """(image bytes, XBE facts or None, image facts) from an XBE and/or a workspace (image.bin, image.json)."""
    x = None
    if xbe_path:
        data = pathlib.Path(xbe_path).read_bytes()
        x = XBE.parse(data)
        x["sha256"] = hashlib.sha256(data).hexdigest()
    if ws:
        wsd = pathlib.Path(ws)
        info = json.loads((wsd / "image.json").read_text(encoding="utf-8"))
        if x and info.get("xbe_sha256") not in (None, x["sha256"]):
            raise SystemExit(f"{wsd}: image.json is another XBE's image")
        img = (wsd / "image.bin").read_bytes()
        assert len(img) == info["image_size"], "image.bin is not the size image.json records"
        return img, x, info
    if not x:
        raise SystemExit("give --xbe or --ws")
    return bytes(XBE.image(data, x)), x, x


def code_ranges(info, ws):
    """[(start, end)] of the sections holding code: those holding a catalog function start when the workspace has a
    catalog, else every section that is not a data section."""
    starts = []
    cat = pathlib.Path(ws) / "catalog_inputs.json" if ws else None
    if cat and cat.exists():
        starts = sorted(int(f["addr"], 16) for f in json.loads(cat.read_text(encoding="utf-8"))["functions"])
    out = []
    for s in info["sections"]:
        a, b = s["va"], s["va"] + min(s["vsize"], s["rawsize"])
        has = bisect.bisect_left(starts, b) > bisect.bisect_left(starts, a) if starts else s["name"] not in XBE.DATA_SECTIONS
        if has and b > a:
            out.append((a, b))
    return sorted(out)


class Image:
    def __init__(self, img, base, ranges):
        self.g, self.base, self.ranges = np.frombuffer(img, np.uint8), base, ranges
        self.code_bytes = sum(b - a for a, b in ranges)
        n = len(self.g)
        k = np.zeros(n - 7, np.uint64)
        for i in range(8):
            k |= self.g[i:n - 7 + i].astype(np.uint64) << np.uint64(8 * i)
        pos = np.concatenate([np.arange(a - base, b - base - 7) for a, b in ranges])
        keys = k[pos]
        order = np.argsort(keys, kind="stable")
        self.keys, self.pos = keys[order], pos[order]
        self.ends = [(a - base, b - base) for a, b in ranges]

    def range_end(self, p):
        i = bisect.bisect_right(self.ends, (p, 1 << 40)) - 1
        return self.ends[i][1] if i >= 0 and p < self.ends[i][1] else -1

    def u(self, p, n):
        return int.from_bytes(self.g[p:p + n].tobytes(), "little")

    def in_code(self, a, n):
        return self.range_end(a - self.base) >= a - self.base + n


def scan(im, fps):
    """{address: [fingerprint index]} of every match in the code sections."""
    groups = collections.defaultdict(list)
    for i, f in enumerate(fps):
        groups[(f.code, tuple(map(tuple, f.cleared)))].append(i)
    hits = collections.defaultdict(list)
    for (code, cleared), idxs in groups.items():
        n = len(code)
        m = np.ones(n, np.uint8)
        for o, k in cleared:
            m[o:o + k] = 0
        run = np.convolve(m, np.ones(8, np.uint8), "valid") == 8
        anchors = np.flatnonzero(run)
        best = None
        for j in anchors[np.linspace(0, len(anchors) - 1, min(8, len(anchors))).astype(int)]:
            key = np.uint64(int.from_bytes(code[j:j + 8], "little"))
            lo, hi = np.searchsorted(im.keys, key, "left"), np.searchsorted(im.keys, key, "right")
            if best is None or hi - lo < best[0]:
                best = (hi - lo, int(j), lo, hi)
            if best[0] == 0:
                break
        cnt, j, lo, hi = best
        if not cnt:
            continue
        sig, mb = np.frombuffer(code, np.uint8), m.astype(bool)
        for p in sorted(int(q) - j for q in im.pos[lo:hi]):
            if p < 0 or im.range_end(p) < p + n or (im.g[p:p + n][mb] != sig[mb]).any():
                continue
            for i in idxs:
                if self_consistent(im, p, fps[i]):
                    hits[im.base + p].append(i)
    return hits


def self_consistent(im, p, f):
    """True when every relocated field naming the function's own section points to where that section starts."""
    for o, t, tg, a in f.relocs:
        if tg == coff.SELF:
            got = coff.target_address(t, im.u(p + o, 4), im.base + p + o, a)
            if got is not None and got != im.base + p - f.off:
                return False
    return True


def references(im, a, f):
    """[(target key, address)] the game's code at a gives for the fingerprint's named relocations."""
    out = []
    for o, t, tg, ad in f.relocs:
        if isinstance(tg, str) and tg != coff.SELF and coff.field_size(t) == 4:
            got = coff.target_address(t, im.u(a - im.base + o, 4), a + o, ad)
            if got is not None:
                out.append((tg, got))
    return out


def by_order(fps, names_at, done):
    """{addr: (fingerprint index, "resolved-by-order")} over the places still unnamed (the module docstring)."""
    groups, out = collections.defaultdict(list), {}
    for p, cands in names_at.items():
        if p not in done:
            groups[tuple(sorted(cands))].append(p)
    taken = {fps[i].name for i, _ in done.values()}
    for names, ps in groups.items():
        idx = [names_at[ps[0]][k] for k in names]
        if len(names) != len(ps) or len(names) < 2 or any(len(set(v)) != 1 for v in idx) or taken.intersection(names):
            continue
        fs = [fps[v[0]] for v in idx]
        if any("\t" in f.key for f in fs) or len({(f.table, f.lib, f.obj) for f in fs}) != 1:
            continue
        out.update({p: (i, "resolved-by-order") for i, p in zip(sorted(v[0] for v in idx), sorted(ps))})
    return out


class Bodies:
    """The named places' extents, to refuse a place inside or across one."""

    def __init__(self):
        self.starts, self.ends = [], []

    def clash(self, a, n):
        i = bisect.bisect_right(self.starts, a + n - 1)
        return i > 0 and self.ends[i - 1] > a

    def add(self, a, n):
        i = bisect.bisect_left(self.starts, a)
        self.starts.insert(i, a)
        self.ends.insert(i, a + n)


def resolve(im, fps, hits):
    """({addr: (fingerprint index, tier)}, symbols located, unique-tier call check, names_at, dropped counts)."""
    names_at = {p: collections.defaultdict(list) for p in hits}
    places = collections.defaultdict(set)
    for p, cands in hits.items():
        for i in cands:
            names_at[p][fps[i].name].append(i)
            places[fps[i].name].add(p)

    def local(idxs):
        return all("\t" in fps[i].key for i in idxs)

    first = {p: c[k][0] for p, c in names_at.items() for k in c if len(c) == 1 and (len(places[k]) == 1 or local(c[k]))}
    done, bodies, dropped = {}, Bodies(), collections.Counter()
    for p in sorted(first, key=lambda p: (-fps[first[p]].n, p)):
        if bodies.clash(p, fps[first[p]].n):
            dropped["unique place overlapping a longer one"] += 1
            continue
        done[p] = (first[p], "unique")
        bodies.add(p, fps[first[p]].n)
    refs = {}

    def ref(p, i):
        if (p, i) not in refs:
            refs[(p, i)] = references(im, p, fps[i])
        return refs[(p, i)]

    own = {fps[i].key: p for p, (i, _) in done.items()}
    check = collections.Counter()
    for p, (i, _) in done.items():
        for target, a in ref(p, i):
            if target in own and "\t" not in target:
                check["agree" if own[target] == a else "differ"] += 1
    while True:
        for p in [p for p in names_at if p not in done and bodies.clash(p, 1)]:
            del names_at[p]
            dropped["hit inside a named body"] += 1
        votes = collections.defaultdict(set)
        for p, (i, _) in done.items():
            votes[fps[i].key].add(p)
            for target, a in ref(p, i):
                votes[target].add(a)
        sym = {k: min(v) for k, v in votes.items() if len(v) == 1}
        taken = {fps[i].name for i, _ in done.values() if "\t" not in fps[i].key}
        new = {}
        for p, cands in names_at.items():
            if p in done:
                continue
            free = [k for k in cands if k not in taken]
            by_ref = [k for k in free if any(sym.get(fps[i].key) == p for i in cands[k])]
            pick = by_ref[0] if len(by_ref) == 1 else None
            if pick is None and len(free) > 1:
                score = {}
                for k in free:
                    r = ref(p, cands[k][0])
                    score[k] = (sum(sym.get(t) == x for t, x in r), sum(t in sym and sym[t] != x for t, x in r))
                good = [k for k, (ag, dis) in score.items() if ag and not dis]
                if len(good) == 1 and len(places[good[0]]) == 1 and all(d for k, (_, d) in score.items() if k != good[0]):
                    pick = good[0]
            if pick is not None and pick not in {fps[i].name for i, _ in new.values()}:
                new[p] = (cands[pick][0], "resolved-by-calls")
        new = new or by_order(fps, names_at, done)
        new = {p: v for p, v in sorted(new.items()) if not bodies.clash(p, fps[v[0]].n)}
        if not new:
            return done, sym, dict(check), names_at, dropped
        for p, v in new.items():
            if not bodies.clash(p, fps[v[0]].n):
                done[p] = v
                bodies.add(p, fps[v[0]].n)


def checks(im, fps, done):
    """The built-in checks of the module docstring."""
    last, seen = 0, set()
    for p in sorted(done):
        f = fps[done[p][0]]
        assert im.in_code(p, f.n), f"named place {p:08x} ({f.name}) is not inside the image's code"
        assert p >= last, f"named places overlap at {p:08x} ({f.name})"
        last = p + f.n
        if "\t" not in f.key:
            assert f.key not in seen, f"global name {f.name} given to two places"
            seen.add(f.key)


def summarise(im, fps, libs, hits, done, names_at):
    status = {}
    for p, cands in names_at.items():
        won = fps[done[p][0]].name if p in done else None
        for k, idxs in cands.items():
            for i in idxs:
                if status.get(i) not in NAMED:
                    status[i] = done[p][1] if won == k else "ambiguous"
    for lib in libs:
        if not lib.get("file") or "first" not in lib:
            continue
        per = {}
        for i in range(lib["first"], lib["last"]):
            s = status.get(i, "not found")
            if per.get(fps[i].key) not in NAMED and not (per.get(fps[i].key) == "ambiguous" and s == "not found"):
                per[fps[i].key] = s
        lib["counts"] = dict(collections.Counter(per.values()))
        lib["matched_bytes"] = sum(fps[i].n for i, _ in done.values() if lib["first"] <= i < lib["last"])
    matched = sum(fps[i].n for i, _ in done.values())
    amb = [p for p in names_at if p not in done]
    by = collections.Counter(c for _, c in done.values())
    return {"code_bytes": im.code_bytes, "matched_bytes": matched, "ambiguous_bytes": sum(max(fps[i].n for i in hits[p]) for p in amb),
            "matched_share": round(matched / max(1, im.code_bytes), 5), "places": len(names_at), "named": len(done),
            "ambiguous": len(amb), "by_confidence": {k: by.get(k, 0) for k in NAMED},
            "neighbour_kit_named": sum(1 for i, _ in done.values() if fps[i].near)}


def write_tsv(path, fps, hits, done, names_at):
    rows = ["address\tname\tlibrary\tobject\tlength\tconfidence"]
    for p in sorted(names_at):
        if p in done:
            f, conf, name = fps[done[p][0]], done[p][1], fps[done[p][0]].name
            conf += f" ({f.near})" if f.near else ""
        else:
            f, conf, name = fps[hits[p][0]], "ambiguous", "|".join(sorted(names_at[p]))
        rows.append(f"{p:08x}\t{name}\t{f.table}:{f.lib}\t{f.obj}\t{f.n}\t{conf}")
    pathlib.Path(path).write_text("\n".join(rows) + "\n", encoding="utf-8")


def write_referenced(path, im, sym, done):
    rows, count = ["address\tname\tscope\tkind"], collections.Counter()
    for key, a in sorted(sym.items(), key=lambda e: e[1]):
        if a in done or not 0 <= a - im.base < len(im.g):
            continue
        kind = "code" if im.in_code(a, 1) else "data"
        count[kind] += 1
        name, scope = (key.split("\t") + [""])[:2]
        rows.append(f"{a:08x}\t{name}\t{scope}\t{kind}")
    pathlib.Path(path).write_text("\n".join(rows) + "\n", encoding="utf-8")
    return dict(count)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--xbe", help="the game's XBE (its library table; with --ws, checked to be the workspace's)")
    ap.add_argument("--ws", help="the game's workspace: image.bin, image.json, catalog_inputs.json")
    ap.add_argument("--xdk", required=True, help="the folder of unpacked XDK builds (<build>/lib/*.lib)")
    ap.add_argument("--out", required=True, help="folder for xdk_functions.tsv, xdk_referenced.tsv, xdk_report.json")
    ap.add_argument("--fp-dir", default=str(xdkfp.DEFAULT_FP_DIR), help="where fingerprint files are kept")
    ap.add_argument("--map", help="the game's linker map: report agreement and recall (needs --xbe)")
    a = ap.parse_args()
    t0 = time.time()
    img, x, info = load_game(a.xbe, a.ws)
    table = libselect.rows(info["libs"])
    print(f"{info.get('title', '?')}: libraries {', '.join(f'{n} {b}' for n, b in table)}")
    kits = libselect.Kits(a.xdk, a.fp_dir)
    fps, libs = libselect.fingerprints(table, kits)
    t1 = time.time()
    im = Image(img, info["base"], code_ranges(info, a.ws))
    hits = scan(im, fps)
    done, sym, check, names_at, dropped = resolve(im, fps, hits)
    checks(im, fps, done)
    total = summarise(im, fps, libs, hits, done, names_at)
    t2 = time.time()
    out = pathlib.Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    write_tsv(out / "xdk_functions.tsv", fps, hits, done, names_at)
    referenced = write_referenced(out / "xdk_referenced.tsv", im, sym, done)
    chosen = [{k: v for k, v in lib.items() if k not in ("first", "last")} for lib in libs]
    report = {"game": info.get("title"), "image_sha1": hashlib.sha1(img).hexdigest(), "libraries": chosen,
              "kits": sorted({f"{lib['kit']} ({'exact' if lib['exact'] else 'neighbour for %d' % lib['build']})"
                              for lib in libs if lib.get("file")}),
              "kit": sorted({lib["kit"] for lib in libs if lib.get("file")}), "dropped": dict(dropped),
              "unique_call_check": check, "symbols_located": len(sym), "total": total, "referenced_only": referenced,
              "seconds": {"load_and_fingerprints": round(t1 - t0, 1), "match": round(t2 - t1, 1)}}
    if a.map:
        report["map_check"] = libcheck.check(a.map, x, out / "xdk_functions.tsv", kits)
    (out / "xdk_report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    print("library (table: kit/file, role)            searched  unique  calls+order  ambig  not found  matched bytes")
    for lib in libs:
        if not lib.get("file"):
            continue
        c = lib.get("counts", {})
        print(f"{lib['table']:9s} {str(lib['kit']) + '/' + lib['file']:24s} {lib['role']:5s} {lib.get('searched', 0):8d} "
              f"{c.get('unique', 0):7d} {c.get('resolved-by-calls', 0) + c.get('resolved-by-order', 0):6d} "
              f"{c.get('ambiguous', 0):6d} {c.get('not found', 0):10d} {lib.get('matched_bytes', 0):10d}"
              f"{'  implied' if lib['implied'] else ''}{'' if lib['exact'] else '  neighbour kit'}")
    print(f"total: {total['named']} places named {total['by_confidence']}, {total['ambiguous']} ambiguous; "
          f"{total['matched_bytes']} of {total['code_bytes']} code bytes = {100 * total['matched_share']:.2f}%; "
          f"kits {report['kits']}")
    print(f"dropped: {dict(dropped)}; unique-tier call check: {check}; symbols located: {len(sym)}; referenced only: {referenced}")
    print(f"time: load and fingerprints {t1 - t0:.1f} s, match {t2 - t1:.1f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
