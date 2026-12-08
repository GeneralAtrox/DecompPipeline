"""xdk_data.py: lists every .lib file of the XDK kits we hold (kit_libraries.tsv) and how each library changed from one
kit to the next (kit_library_diff.tsv). Parse only: the kit files are read as bytes and never run. No names or code are
written out, only counts, sizes, SHA-1s and short hashes.

  scan     one kit:  py -3.12 -I xdk_data.py scan  --readers DIR --root XDK-tools --console xbox|xbox360 --kit BUILD --work DIR
  assemble all kits: py -3.12 -I xdk_data.py assemble --work DIR --out DIR

--readers holds copies of the pipeline's readers: xdklib.py and xdkfp.py (targets/xbox360_ppc/tools, Xbox 360) and coff.py
(i386, original Xbox). --root is the folder with one subfolder per kit build. --work receives one json and one pickle
per kit (delete them afterwards). Details of every column: README.md.

Nearest existing: targets/xbox360_ppc/tools/xdkfp.py - it fingerprints the libraries a game links; this lists all of them.
"""
import argparse
import ctypes
import hashlib
import json
import pathlib
import pickle
import re
import struct
import sys
import time

KIT_ORDER = lambda k: [int(x) for x in re.findall(r"\d+", k)]  # noqa: E731


def below_normal():
    try:
        ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x4000)
    except (AttributeError, OSError):
        pass


def variant(stem, names):
    """retail, debug (d), profile (i) or ltcg, judged by the other files beside it."""
    low = stem.lower()
    if low in ("libci", "libcid"):  # the iostream C library, not the profile build of libc
        return "retail" if low == "libci" else "debug"
    if "ltcg" in low:
        return "ltcg-profile" if low.endswith("i") else "ltcg"
    m = re.match(r"(.*?)(d|i|id)(\d*)$", low)
    if m and (m.group(1) + m.group(3)) in names:
        return {"d": "debug", "i": "profile", "id": "profile-debug"}[m.group(2)]
    return "retail"


def scan_360(data, xdklib, xdkfp, np, scope):
    kinds = {"coff": 0, "import": 0, "ltcg": 0, "other": 0}
    funcs, nfp, code, hashes = 0, 0, 0, {}
    for name, off, _ in xdklib.members(data):
        kind = xdklib.member_kind(data, off)
        kinds[kind] += 1
        if kind != "coff":
            continue
        obj = name.replace("\\", "/").rsplit("/", 1)[-1]
        found, _ = xdklib.functions(data, off, scope)
        for fn in found:
            n = len(fn["code"]) // 4
            code += 4 * n
            words = np.frombuffer(fn["code"][:4 * n], dtype=">u4").astype(np.uint32)
            relocs = [r for r in fn["relocs"] if xdklib.field_mask(r[1])]
            masked = sum(bin(xdklib.field_mask(r[1])).count("1") for r in relocs)
            fixed = (32 * n - masked) // 8
            hn = n
            w = words.copy()
            for idx, rtype, _, _ in relocs:
                if not xdkfp.generic_covers(int(words[idx]), xdklib.field_mask(rtype)):
                    hn = min(hn, idx)
                w[idx] &= np.uint32(~xdklib.field_mask(rtype) & 0xFFFFFFFF)
            funcs += 1
            nfp += not (n < xdkfp.MIN_WORDS or fixed < xdkfp.MIN_FIXED or hn < xdkfp.KEY_WORDS)
            key = fn["name"] + ("@" + obj if fn["static"] else "")
            hashes.setdefault(key, []).append(hashlib.blake2b(w.tobytes(), digest_size=6).digest())
    return kinds, funcs, nfp, code, hashes


def scan_xbox(data, coff, np):
    kinds = {"coff": 0, "import": 0, "ltcg": 0, "other": 0}
    funcs, nfp, code, hashes, recs = 0, 0, 0, {}, {}
    for name, base, size in coff.members(data):
        sig1, sig2, ver = struct.unpack_from("<HHH", data, base)
        if sig1 == 0 and sig2 == 0xFFFF:
            kinds["import" if ver == 0 else "ltcg"] += 1
            continue
        o = coff.parse_obj(data, base, size)
        if o["kind"] != "coff":
            kinds["other"] += 1
            continue
        kinds["coff"] += 1
        for s in o["secs"]:
            if s["name"].startswith(".XBLD") and s["size"] >= 16:
                raw = data[base + s["rawp"]: base + s["rawp"] + 16]
                k = (raw[:8].rstrip(b"\0").decode("latin1"), struct.unpack_from("<HHHH", raw, 8)[2])
                recs[k] = recs.get(k, 0) + 1
        for f in coff.functions(data, base, o):
            code += f["size"]
            funcs += 1
            m = np.frombuffer(f["mask"], np.uint8)
            run = np.convolve(m, np.ones(8, np.uint8), "valid") if f["size"] >= 8 else np.array([0])
            nfp += f["size"] >= 16 and bool((run == 8).any())
            key = f["name"] + "@" + name.rsplit("/", 1)[-1]
            h = hashlib.blake2b((np.frombuffer(f["code"], np.uint8) * m).tobytes(), digest_size=6).digest()
            hashes.setdefault(key, []).append(h)
    return kinds, funcs, nfp, code, hashes, recs


def scan(a):
    below_normal()
    sys.path.insert(0, a.readers)
    import numpy as np
    kit = pathlib.Path(a.root) / a.kit
    work = pathlib.Path(a.work)
    t0 = time.time()
    paths = sorted(p for p in kit.rglob("*") if p.is_file() and p.suffix.lower() in (".lib", ".pdb", ".h", ".obj"))
    libs = [p for p in paths if p.suffix.lower() == ".lib"]
    pdbs = {p.with_suffix("").as_posix().lower() for p in paths if p.suffix.lower() == ".pdb"}
    names = {p.name.lower()[:-4] for p in libs}
    if a.console == "xbox360":
        import xdkfp
        import xdklib
    else:
        import coff
    rows, hashes_all, prefix = [], {}, kit.parent.parent.as_posix()
    for p in libs:
        data = p.read_bytes()
        rel = p.relative_to(kit).as_posix()
        row = {"console": a.console, "kit": a.kit, "path": rel, "size": len(data), "sha1": hashlib.sha1(data).hexdigest(),
               "members": len(re.findall(rb"\x60\n", data[:0])) or 0, "stamp": "", "arch": "",
               "variant": variant(p.stem, names), "pdb_beside": p.with_suffix("").as_posix().lower() in pdbs}
        try:
            if a.console == "xbox360":
                members = xdklib.members(data)
                row["members"] = len(members)
                first = next((o for _, o, _ in members if xdklib.member_kind(data, o) == "coff"), None)
                row["arch"] = "ppc" if first is not None else ("ltcg" if any(xdklib.member_kind(data, o) == "ltcg" for _, o, _ in members) else "other")
                if row["arch"] == "other" and members and struct.unpack_from("<H", data, members[0][1])[0] == 0x14C:
                    row["arch"] = "x86"
                kinds, funcs, nfp, code, hashes = scan_360(data, xdklib, xdkfp, np, p.stem)
                rec = {}
                if "ltcg" not in p.name.lower():
                    for m in xdkfp.RECORD.finditer(data):
                        rec[(m.group(1).decode(), struct.unpack(">H", m.group(2))[0])] = rec.get((m.group(1).decode(), struct.unpack(">H", m.group(2))[0]), 0) + 1
            else:
                members = coff.members(data)
                row["members"], row["arch"] = len(members), "x86"
                kinds, funcs, nfp, code, hashes, rec = scan_xbox(data, coff, np)
            if rec and (row["arch"] != "x86" or a.console == "xbox"):
                top = max(rec, key=rec.get)
                row["stamp"] = f"{top[0]} {top[1]}" + (f" (+{len(rec) - 1} other)" if len(rec) > 1 else "")
            row.update(kinds=kinds, functions=funcs, fingerprintable=nfp, code_bytes=code)
            if hashes and row["arch"] in ("ppc", "x86"):
                hashes_all[rel] = hashes
        except Exception as e:  # a library the reader cannot parse is listed, not skipped
            row.update(kinds={}, functions="", fingerprintable="", code_bytes="", error=type(e).__name__)
        rows.append(row)
    lib_pdbs = [p for p in paths if p.suffix.lower() == ".pdb" and "symbols" not in p.relative_to(kit).parts]
    stats = {"console": a.console, "kit": a.kit, "libs": len(libs), "pdbs": sum(p.suffix.lower() == ".pdb" for p in paths),
             "lib_pdbs": len(lib_pdbs), "headers": sum(p.suffix.lower() == ".h" for p in paths),
             "ltcg_files": sum("ltcg" in p.name.lower() for p in libs), "lib_bytes": sum(r["size"] for r in rows),
             "seconds": round(time.time() - t0, 1)}
    (work / f"{a.console}_{a.kit}.json").write_text(json.dumps({"stats": stats, "rows": rows}), encoding="utf-8")
    (work / f"{a.console}_{a.kit}.pkl").write_bytes(pickle.dumps(hashes_all))
    print(a.console, a.kit, stats)


def diff_pair(ha, hb):
    same = changed = added = removed = 0
    for key in set(ha) | set(hb):
        x, y = list(ha.get(key, [])), list(hb.get(key, []))
        for h in list(x):
            if h in y:
                y.remove(h)
                x.remove(h)
                same += 1
        both = min(len(x), len(y))
        changed += both
        removed += len(x) - both
        added += len(y) - both
    return same, changed, added, removed


def assemble(a):
    work, out = pathlib.Path(a.work), pathlib.Path(a.out)
    parts = {}
    for f in work.glob("*_*.json"):
        if f.name == "kit_stats.json":
            continue
        d = json.loads(f.read_text(encoding="utf-8"))
        parts[(d["stats"]["console"], d["stats"]["kit"])] = d
    cols = ["console", "kit", "path", "size", "sha1", "stamp", "arch", "variant", "members", "members_object", "members_import",
            "members_ltcg", "members_other", "functions", "fingerprintable_functions", "code_bytes", "pdb_beside", "same_as",
            "same_in_other_kits"]
    first = {}
    for con, kit in sorted(parts, key=lambda k: (k[0], KIT_ORDER(k[1]))):
        for r in parts[(con, kit)]["rows"]:
            first.setdefault((con, r["sha1"]), []).append((kit, r["path"]))
    lines = ["\t".join(cols)]
    for con, kit in sorted(parts, key=lambda k: (k[0], KIT_ORDER(k[1]))):
        for r in parts[(con, kit)]["rows"]:
            others = [x for x in first[(con, r["sha1"])] if x[0] != kit]
            k = r.get("kinds", {})
            vals = [con, kit, r["path"], r["size"], r["sha1"], r["stamp"], r["arch"], r["variant"], r["members"],
                    k.get("coff", ""), k.get("import", ""), k.get("ltcg", ""), k.get("other", ""), r["functions"],
                    r["fingerprintable"], r["code_bytes"], str(r["pdb_beside"]).lower(),
                    f"{others[0][0]}:{others[0][1]}" if others else "", len({o[0] for o in others})]
            lines.append("\t".join(str(v) for v in vals))
    (out / "kit_libraries.tsv").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    dl = ["console\tlibrary\tkit_a\tkit_b\tin_a\tin_b\tsame_file\tfunctions_a\tfunctions_b\tidentical\tchanged\tadded\tremoved"]
    for con in sorted({c for c, _ in parts}):
        kits = sorted((k for c, k in parts if c == con), key=KIT_ORDER)
        pk = {k: pickle.loads((work / f"{con}_{k}.pkl").read_bytes()) for k in kits}
        sha = {k: {r["path"]: r["sha1"] for r in parts[(con, k)]["rows"]} for k in kits}
        for ka, kb in zip(kits, kits[1:]):
            for lib in sorted(set(pk[ka]) | set(pk[kb])):
                ha, hb = pk[ka].get(lib), pk[kb].get(lib)
                fa = sum(len(v) for v in ha.values()) if ha else 0
                fb = sum(len(v) for v in hb.values()) if hb else 0
                if ha and hb:
                    same_file = sha[ka].get(lib) == sha[kb].get(lib)
                    s, c, ad, rm = (fa, 0, 0, 0) if same_file else diff_pair(ha, hb)
                else:
                    same_file, s, c, ad, rm = False, 0, 0, fb, fa
                dl.append("\t".join(str(v) for v in [con, lib, ka, kb, int(bool(ha)), int(bool(hb)), str(same_file).lower(),
                                                      fa, fb, s, c, ad, rm]))
    (out / "kit_library_diff.tsv").write_text("\n".join(dl) + "\n", encoding="utf-8", newline="\n")
    sj = {f"{c}:{k}": parts[(c, k)]["stats"] for c, k in parts}
    (work / "kit_stats.json").write_text(json.dumps(sj, indent=1), encoding="utf-8")
    print(len(lines) - 1, "library rows;", len(dl) - 1, "diff rows")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["scan", "assemble"])
    ap.add_argument("--readers")
    ap.add_argument("--root")
    ap.add_argument("--console")
    ap.add_argument("--kit")
    ap.add_argument("--work", required=True)
    ap.add_argument("--out")
    a = ap.parse_args()
    scan(a) if a.cmd == "scan" else assemble(a)


if __name__ == "__main__":
    main()
