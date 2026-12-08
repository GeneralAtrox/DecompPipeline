"""Names the XDK library functions statically linked into an Xbox 360 game, by fingerprints of the XDK's own .lib files.

One command, for any game:
  py -3.12 libmatch.py --xex <default.xex or disc.iso> --xdk <folder of XDK builds> --out <folder> [--ws <workspace>]
The XEX's static-library table says which libraries, at which build, were linked in; each is looked up in
<xdk>/<build>[.qfe]/lib/xbox and fingerprinted once (libselect: file choice, stamp and neighbour kits, implied LIBCMT;
xdkfp.load). --force-build B reads every library from build B
instead: the version check (a wrong build should match far less).

Matching. Every 4-byte-aligned place in the image's code sections is tested against every fingerprint: the generic
hash finds candidates, the exact hash (all bytes but the relocated fields) proves them. Then:
  anchoring  function starts come from --ws (the census: catalog_inputs.json) or else the image's .pdata. A hit inside
             a known function, or at a known start whose length differs, is dropped. A hit where no start is known
             stays (leaf functions have no .pdata entry).
  unique     one name fits the place, and that name fits nowhere else (a file-local name may fit several places:
             every object that compiled it links its own copy).
  calls      several names fit (identical bytes once addresses are masked), or one name fits several places. Every
             placed function's relocations say where its targets are (a bl's destination, a lis/addi pair's address);
             a symbol all references agree on has a known address. A place is given the one candidate that address
             belongs to, or the one candidate whose own references all agree while every other candidate's disagree.
             Repeated until nothing changes.
  order      n places share the same n names, each name one function, all of one object file, and nothing above tells
             them apart (identical bytes, no reference that decides): the k-th place is the object's k-th function,
             as the linker keeps an object's functions in the object's own order. Then calls runs again.
  ambiguous  what is left: reported with every candidate name, never guessed.
Not searched (xdkfp): functions under 16 bytes or with under 12 bytes outside relocated fields.

Writes <out>/xdk_functions.tsv (address, name, library, object, length, confidence), xdk_referenced.tsv (addresses
the matched functions' relocations name but whose own bytes were not matched: data, and code such as an LTCG library's
functions; a lead, not a match) and xdk_report.json (the numbers printed). --plant flips one unrelocated byte of the longest unique match in a copy of the image and requires the
match to disappear (and to remain in an untouched copy).

Nearest existing: targets/xbox360_ppc/tools/pdb_names.py - names a retail game from another linked build (a PDB or MAP
with its XEX); it cannot read a .lib, has no relocation masks, and needs a development build that most games lack.
"""
import argparse
import collections
import json
import pathlib
import sys
import time

import numpy as np

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import libselect  # noqa: E402
import xdkfp  # noqa: E402
import xdklib  # noqa: E402
import xex as X  # noqa: E402
import xiso  # noqa: E402


def library_table(xf):
    """[(record name, build stamp)] of an XEX's static-library table (in its header: read without any key)."""
    raw = xf.sized(X.H_STATIC_LIBRARIES) or b""
    return [(raw[o:o + 8].rstrip(b"\0").decode("ascii", "replace"), X.u16(raw, o + 12)) for o in range(4, len(raw) - 15, 16)]


def load_game(path, ws=None):
    """(image, description, [(library, build)]) of a .xex file, or of default.xex inside a disc image. A workspace
    holding image.bin and image.json (x360setup's) supplies the image, so a retail XEX needs no key here: only its
    header is read, and the workspace's image must be that XEX's (load address, image size and entry point agree)."""
    path = pathlib.Path(path)
    if path.suffix.lower() == ".iso":
        with xiso.Disc(path) as disc:
            _, sector, size, _ = disc.find("default.xex")
            data = disc.read(sector, size)
    else:
        data = path.read_bytes()
    xf = X.Xex(data)
    wsd = pathlib.Path(ws) if ws else None
    if wsd and (wsd / "image.bin").is_file() and (wsd / "image.json").is_file():
        img, desc = (wsd / "image.bin").read_bytes(), json.loads((wsd / "image.json").read_text(encoding="utf-8"))
        facts = {k: (desc.get(k), v) for k, v in (("load_address", xf.load_address), ("image_size", xf.image_size),
                                                  ("entry_point", xf.entry_point()))}
        if any(a != b for a, b in facts.values()):
            raise SystemExit(f"{wsd}: image.json is another XEX's image (workspace, XEX): {facts}")
        return img, desc, library_table(xf)
    img = xf.image()
    return img, X.describe(xf, img), library_table(xf)


def known_starts(desc, ws):
    """{address: length} of the functions already known: the workspace's census when given, else .pdata."""
    cat = pathlib.Path(ws) / "catalog_inputs.json" if ws else None
    if cat and cat.exists():
        return {int(f["addr"], 16): f["size"] for f in json.loads(cat.read_text(encoding="utf-8"))["functions"]}, "census"
    return {b: n for b, n, _ in desc["pdata"]}, "pdata"


class Image:
    """The image as words, with the prefix sums that give any window's generic hash."""

    def __init__(self, img, desc):
        self.base = desc["load_address"]
        self.w = np.frombuffer(img[:len(img) // 4 * 4], dtype=">u4").astype(np.uint32)
        n = len(self.w)
        self.code = np.zeros(n + 1, dtype=bool)
        self.code_bytes = 0
        for s in desc["sections"]:
            if s["code"] and s.get("loaded", True):
                self.code[(s["start"] - self.base) // 4:(s["raw_end"] - self.base) // 4] = True
                self.code_bytes += s["raw_end"] - s["start"]
        ones = np.ones(n, dtype=np.uint64)
        bp = np.concatenate((ones[:1], np.cumprod(ones * np.uint64(xdkfp.B))))
        self.ip = np.concatenate((ones[:1], np.cumprod(ones * np.uint64(xdkfp.B_INV))))
        self.P = np.concatenate((np.zeros(1, np.uint64), np.cumsum(xdkfp.generic(self.w).astype(np.uint64) * bp[:n])))

    def window(self, pos, length):
        return (self.P[pos + length] - self.P[pos]) * self.ip[pos]


def scan(im, fps):
    """{word position: [fingerprint index]} of every exact match in the code sections."""
    if not fps:
        return {}
    n = len(im.w)
    by_len = collections.defaultdict(lambda: collections.defaultdict(list))
    for i, f in enumerate(fps):
        by_len[f.hn][f.gh].append(i)
    keys = np.array(sorted({f.k for f in fps}), dtype=np.uint64)
    kw = xdkfp.KEY_WORDS
    cand = np.flatnonzero(np.isin(im.window(np.arange(n - kw + 1), kw), keys) & im.code[:n - kw + 1])
    arrays, cache, hits = {}, {}, collections.defaultdict(list)
    for hn, table in by_len.items():
        ok = cand[cand + hn <= n]
        win = im.window(ok, hn)
        sel = np.isin(win, np.array(list(table), dtype=np.uint64))
        for pos, h in zip(ok[sel].tolist(), win[sel].tolist()):
            for i in table[h]:
                f = fps[i]
                if pos + f.n > n or not im.code[pos + f.n - 1]:
                    continue
                sig = (pos, f.n, tuple((r[0], r[1]) for r in f.relocs))
                if sig not in cache:
                    if i not in arrays:
                        arrays[i] = xdkfp.reloc_arrays(f.relocs)
                    cache[sig] = xdkfp.exact_hash(im.w[pos:pos + f.n], *arrays[i])
                if cache[sig] == f.xh:
                    hits[pos].append(i)
    return hits


def anchor(im, hits, starts):
    """Drops hits the known function starts contradict; returns (kept hits, counts)."""
    begins = np.array(sorted(starts), dtype=np.int64)
    sizes = np.array([starts[int(b)] for b in begins], dtype=np.int64)
    kept, count = {}, collections.Counter()
    for pos, cands in hits.items():
        a = im.base + 4 * pos
        if a in starts:
            kept[pos] = cands
            count["at a known start"] += 1
            continue
        j = int(np.searchsorted(begins, a)) - 1
        if j >= 0 and a < begins[j] + sizes[j]:
            count["dropped: inside a known function"] += 1
        else:
            kept[pos] = cands
            count["at no known start"] += 1
    return kept, count


def references(im, pos, f):
    """[(target key, address)] the game's code at pos gives for the fingerprint's relocations with no addend."""
    out, halves = [], {}
    for idx, rtype, target, addend in f.relocs:
        if target is None or addend:
            continue
        w, t = int(im.w[pos + idx]), rtype & 0xFF
        if t in (xdklib.REL_REL24, xdklib.REL_ADDR24):
            li = w & 0x03FFFFFC
            li -= 0x04000000 if li & 0x02000000 else 0
            out.append((target, (li + (im.base + 4 * (pos + idx) if t == xdklib.REL_REL24 else 0)) & 0xFFFFFFFF))
        elif t == xdklib.REL_REFHI:
            halves.setdefault(target, (set(), set()))[0].add(w & 0xFFFF)
        elif t == xdklib.REL_REFLO:
            lo = w & 0xFFFF
            halves.setdefault(target, (set(), set()))[1].add(lo if w >> 26 == 24 or lo < 0x8000 else lo - 0x10000)
    for target, (hi, lo) in halves.items():
        if len(hi) == 1 and len(lo) == 1:
            out.append((target, ((min(hi) << 16) + min(lo)) & 0xFFFFFFFF))
    return out


NAMED = ("unique", "resolved-by-calls", "resolved-by-order")


def by_order(fps, names_at, done):
    """{pos: (fingerprint index, "resolved-by-order")}: the order tier of the module doc, over the places still unnamed."""
    groups, out = collections.defaultdict(list), {}
    for p, cands in names_at.items():
        if p not in done:
            groups[tuple(sorted(cands))].append(p)
    taken = {fps[i].name for i, _ in done.values()}
    for names, ps in groups.items():
        idx = [names_at[ps[0]][k] for k in names]
        if len(names) != len(ps) or len(names) < 2 or any(len(v) != 1 for v in idx) or taken.intersection(names):
            continue
        fs = [fps[v[0]] for v in idx]
        if any("	" in f.key for f in fs) or len({(f.table, f.lib, f.obj) for f in fs}) != 1:
            continue
        out.update({p: (i, "resolved-by-order") for i, p in zip(sorted(v[0] for v in idx), sorted(ps))})
    return out


def resolve(im, fps, hits):
    """{pos: (fingerprint index, "unique" | "resolved-by-calls" | "resolved-by-order")}, the symbol addresses learnt, and the check of the
    unique tier: of the branch relocations whose target is itself a unique match, how many land on it."""
    names_at = {p: collections.defaultdict(list) for p in hits}
    places = collections.defaultdict(set)
    for p, cands in hits.items():
        for i in cands:
            names_at[p][fps[i].name].append(i)
            places[fps[i].name].add(p)

    def local(idxs):  # a file-local function: each object that compiled it links its own copy, so many places is normal
        return all("\t" in fps[i].key for i in idxs)

    done = {p: (c[k][0], "unique") for p, c in names_at.items() for k in c
            if len(c) == 1 and (len(places[k]) == 1 or local(c[k]))}
    refs = {}

    def ref(p, i):
        if (p, fps[i].xh) not in refs:
            refs[(p, fps[i].xh)] = references(im, p, fps[i])
        return refs[(p, fps[i].xh)]

    own = {fps[i].key: im.base + 4 * p for p, (i, _) in done.items()}
    check = collections.Counter()
    for p, (i, _) in done.items():
        for target, a in ref(p, i):
            if target in own and "\t" not in target:
                check["agree" if own[target] == a else "differ"] += 1
    while True:
        votes = collections.defaultdict(set)
        for p, (i, _) in done.items():
            votes[fps[i].key].add(im.base + 4 * p)
            for target, a in ref(p, i):
                votes[target].add(a)
        sym = {k: min(v) for k, v in votes.items() if len(v) == 1}
        taken = {fps[i].name for i, _ in done.values() if "\t" not in fps[i].key}
        new = {}
        for p, cands in names_at.items():
            if p in done:
                continue
            a = im.base + 4 * p
            free = [k for k in cands if k not in taken]
            by_ref = [k for k in free if any(sym.get(fps[i].key) == a for i in cands[k])]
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
        if not new:
            return done, sym, dict(check), names_at
        done.update(new)


def summarise(im, fps, libs, hits, done, names_at):
    """Per-library counts (distinct function keys) and the byte coverage."""
    status = {}
    for p, cands in names_at.items():
        won = fps[done[p][0]].name if p in done else None
        for k, idxs in cands.items():
            for i in idxs:
                s = done[p][1] if won == k else "ambiguous"
                if status.get(i) not in NAMED:
                    status[i] = s
    for lib in libs:
        if lib.get("library") is None:
            continue
        per = {}
        for i in range(lib["first"], lib["last"]):
            s = status.get(i, "not found")
            if per.get(fps[i].key) not in NAMED and not (per.get(fps[i].key) == "ambiguous" and s == "not found"):
                per[fps[i].key] = s
        lib["counts"] = dict(collections.Counter(per.values()))
        lib["matched_bytes"] = sum(4 * fps[done[p][0]].n for p in done if lib["first"] <= done[p][0] < lib["last"])
    matched = sum(4 * fps[i].n for i, _ in done.values())
    ambiguous = sum(4 * max(fps[i].n for i in hits[p]) for p in names_at if p not in done)
    return {"code_bytes": im.code_bytes, "matched_bytes": matched, "ambiguous_bytes": ambiguous,
            "matched_share": round(matched / im.code_bytes, 5), "places": len(names_at), "named": len(done),
            "by_confidence": dict(collections.Counter(c for _, c in done.values())),
            "neighbour_kit_named": sum(1 for i, _ in done.values() if fps[i].near)}


def write_tsv(path, im, fps, hits, done, names_at):
    rows = ["address\tname\tlibrary\tobject\tlength\tconfidence"]
    for p in sorted(names_at):
        if p in done:
            f, conf, name = fps[done[p][0]], done[p][1], fps[done[p][0]].name
            conf += " (neighbour kit)" if f.near else ""
        else:
            f, conf, name = fps[hits[p][0]], "ambiguous", "|".join(sorted(names_at[p]))
        rows.append(f"{im.base + 4 * p:08x}\t{name}\t{f.table}:{f.lib}\t{f.obj}\t{4 * f.n}\t{conf}")
    pathlib.Path(path).write_text("\n".join(rows) + "\n", encoding="utf-8")


def write_referenced(path, im, sym, done):
    """Symbols whose address the matched functions' relocations agree on but whose own body was not matched (an LTCG
    library's functions called from plain ones, and data): address, name, scope, kind. Returns the counts by kind."""
    placed = {im.base + 4 * p for p in done}
    rows, count = ["address\tname\tscope\tkind"], collections.Counter()
    for key, a in sorted(sym.items(), key=lambda e: e[1]):
        pos = (a - im.base) // 4
        if a in placed or not 0 <= pos < len(im.w):
            continue
        kind = "code" if im.code[pos] and a % 4 == 0 else "data"
        count[kind] += 1
        name, scope = (key.split("\t") + [""])[:2]
        rows.append(f"{a:08x}\t{name}\t{scope}\t{kind}")
    pathlib.Path(path).write_text("\n".join(rows) + "\n", encoding="utf-8")
    return dict(count)


def plant(img, desc, im, fps, done):
    """Flips one byte no relocation covers in the longest unique match, in a copy; True when the match is then gone
    and an untouched copy still has it."""
    p, (i, _) = max(((p, d) for p, d in done.items() if d[1] == "unique"), key=lambda e: fps[e[1][0]].n)
    f = fps[i]
    word = next(w for w in range(f.n - 1, -1, -1) if all(r[0] != w for r in f.relocs))
    bad = bytearray(img)
    bad[4 * (p + word) + 3] ^= 0x01
    still = p in scan(Image(bytes(bad), desc), [f])
    control = p in scan(Image(bytes(img), desc), [f])
    print(f"plant: {f.name} at {im.base + 4 * p:08x} ({4 * f.n} bytes), byte {4 * word + 3} flipped: "
          f"{'STILL MATCHES (FAULT)' if still else 'no longer matches'}; untouched copy "
          f"{'matches' if control else 'DOES NOT MATCH (FAULT)'}")
    return control and not still


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--xex", required=True, help="default.xex, or a disc image (.iso) holding it")
    ap.add_argument("--xdk", required=True, help="the folder of unpacked XDK builds (<build>/lib/xbox/*.lib)")
    ap.add_argument("--out", required=True, help="folder for xdk_functions.tsv and xdk_report.json")
    ap.add_argument("--ws", help="the game's workspace: its census (catalog_inputs.json) gives the function starts, its image.bin the image")
    ap.add_argument("--fp-dir", default=str(xdkfp.DP_ROOT / ".work" / "xdk_fp"), help="where fingerprint files are kept")
    ap.add_argument("--force-build", help="read every library from this XDK build (the version check)")
    ap.add_argument("--plant", action="store_true", help="also run the planted-fault check")
    a = ap.parse_args()
    t0 = time.time()
    img, desc, table = load_game(a.xex, a.ws)
    starts, source = known_starts(desc, a.ws)
    print(f"{desc['original_pe_name']}: {len(table)} static libraries, {len(starts)} function starts ({source})")
    fps, libs = libselect.fingerprints(table, a.xdk, a.fp_dir, a.force_build)
    t1 = time.time()
    im = Image(img, desc)
    raw_hits = scan(im, fps)
    for p in [p for p, c in raw_hits.items() if im.base + 4 * p in starts]:  # a known start: the length must agree
        raw_hits[p] = [i for i in raw_hits[p] if 4 * fps[i].n == starts[im.base + 4 * p]]
    wrong_length = sum(1 for c in raw_hits.values() if not c)
    hits, counts = anchor(im, {p: c for p, c in raw_hits.items() if c}, starts)
    counts["dropped: length differs from the known function"] = wrong_length
    done, sym, check, names_at = resolve(im, fps, hits)
    total = summarise(im, fps, libs, hits, done, names_at)
    libselect.mark_winners(libs)
    t2 = time.time()
    out = pathlib.Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    write_tsv(out / "xdk_functions.tsv", im, fps, hits, done, names_at)
    referenced = write_referenced(out / "xdk_referenced.tsv", im, sym, done)
    report = {"game": desc["original_pe_name"], "image_sha1": desc["image_sha1"], "starts": source,
              "force_build": a.force_build, "libraries": libs, "anchoring": dict(counts), "unique_call_check": check,
              "symbols_located": len(sym), "total": total, "referenced_only": referenced,
              "seconds": {"load_and_fingerprints": round(t1 - t0, 1), "match": round(t2 - t1, 1)}}
    (out / "xdk_report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    print("library (table name: file, role)            members coff/import/ltcg  functions searched  unique  calls+order  ambig  not found  matched bytes  kit / won")
    for lib in libs:
        if lib.get("library") is None:
            print(f"{lib['table']:9s} build {lib['build']}: {lib['role']}")
            continue
        m, c = lib["members"], lib["counts"]
        print(f"{lib['table']:9s} {lib['folder'] + '/' + lib['library']:26s} {lib['role']:5s} {m['coff']:5d}/{m['import']}/{m['ltcg']:<5d} "
              f"{lib['functions']:9d} {lib['searched']:8d} {c.get('unique', 0):7d} {c.get('resolved-by-calls', 0) + c.get('resolved-by-order', 0):6d} "
              f"{c.get('ambiguous', 0):6d} {c.get('not found', 0):10d} {lib['matched_bytes']:10d}  "
              f"{lib['kit']}{' implied' if lib['implied'] else ''}{' WON' if lib['won'] and lib['candidates'] > 1 else ''}")
    print(f"total: {total['named']} places named {total['by_confidence']}, {total['places'] - total['named']} ambiguous places; "
          f"{total['matched_bytes']} of {total['code_bytes']} code bytes = {100 * total['matched_share']:.2f}% "
          f"(+{total['ambiguous_bytes']} ambiguous)")
    print(f"anchoring: {dict(counts)}; unique-tier call check: {check}; symbols located: {len(sym)}")
    print(f"named only by reference (xdk_referenced.tsv, bodies not checked): {referenced}")
    print(f"time: load and fingerprints {t1 - t0:.1f} s, match {t2 - t1:.1f} s")
    return 0 if not a.plant or plant(img, desc, im, fps, done) else 1


if __name__ == "__main__":
    sys.exit(main())
