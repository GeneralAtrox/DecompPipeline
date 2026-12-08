"""Fingerprints of an XDK build's library functions, made once per library file and kept as a compact file.

A fingerprint holds no library code: the function's name, object, length, three hashes and its relocation list.
  key   a hash of the first KEY_WORDS instructions, "generically" masked (below): finds candidate places in a game
  gh    the same hash over the whole function (or up to the first relocation the generic mask can't cover)
  xh    blake2b of the function's words with exactly the relocated fields cleared: the proof of a match
  fixed the bytes no relocation touches, so a function that is nearly all address fields can be left out
The generic mask needs no relocations, so it can be applied to a game image as well: branch displacements (b, bc) and
the 16-bit immediate of every instruction that can carry an address half. A position-independent polynomial hash
(sum of word * B^i, mod 2^64) lets the matcher test any (place, length) window of a game in constant time.

Where the files go: <fp dir>/<XDK build folder>/<library>.fp.z (zlib over JSON) and index.json there (each library
file's build-record names). The default fp dir is DecompPipeline/.work/xdk_fp, which git ignores: the files are derived
from Microsoft's libraries (their function names), so they never go in a repository.

Choosing libraries: a game's XEX lists the static libraries linked into it by build-record name (XAPILIB, D3D9LTCG,
...). A library file carries the same 16-byte record (name, 2.0.<build>.<qfe>), so the index maps a name to its
file(s). The link-time-optimised libraries carry no readable record: a name ending LTCG or L is mapped to
<plain library's file stem>ltcg.lib, and the plain library is added as its "twin" (its functions are the same source
compiled without whole-program optimisation; some survive unchanged, which measures what LTCG costs).

Nearest existing: targets/xbox360_ppc/tools/pdb_names.py - its exact and shape keys pair two linked images whose
function lists are both known; it has no relocation data, so it masks by instruction kind only, and reads no library.
"""
import hashlib
import json
import pathlib
import re
import struct
import zlib

import numpy as np

import xdklib

FORMAT = 2
KEY_WORDS = 4
MIN_WORDS, MIN_FIXED = 4, 12  # not searched: under 16 bytes, or under 12 bytes that no relocation touches
B = 0x9E3779B97F4A7C15
B_INV = pow(B, -1, 1 << 64)
M64 = (1 << 64) - 1
IMM_OPS = (14, 15, 24, 25, 26, 27, 28, 29, 56, 57, 58, 62) + tuple(range(32, 56))
DP_ROOT = pathlib.Path(__file__).resolve().parents[3]
RECORD = re.compile(rb"(?=([A-Z][A-Z0-9]{1,7})\0{0,6}\x00\x02\x00\x00)[A-Z0-9\0]{8}\x00\x02\x00\x00(..)..", re.S)

_GEN = np.full(64, 0xFFFFFFFF, np.uint32)
_GEN[list(IMM_OPS)] = 0xFFFF0000
_GEN[18], _GEN[16] = 0xFC000003, 0xFFFF0003


def generic(words):
    """words (uint32 array) with every field a relocation usually fills cleared, judged from the instruction alone."""
    return words & _GEN[words >> 26]


def generic_covers(word, mask):
    """True when the generic mask clears at least the bits `mask` of this instruction."""
    return not mask & int(_GEN[word >> 26])


def poly(gen_words):
    """sum(word[i] * B^i) mod 2^64 of a short sequence of generically masked words."""
    h, p = 0, 1
    for w in gen_words:
        h = (h + int(w) * p) & M64
        p = (p * B) & M64
    return h


def exact_hash(words, idx, clear):
    """blake2b-8 of the words with the relocated fields cleared (idx: word indexes, clear: the bits kept there)."""
    v = np.array(words, dtype=np.uint32)
    if len(idx):
        np.bitwise_and.at(v, idx, clear)
    return hashlib.blake2b(v.astype(">u4").tobytes(), digest_size=8).hexdigest()


def reloc_arrays(relocs):
    """(word indexes, bits kept) as arrays for exact_hash, from a fingerprint's relocation list."""
    idx = np.array([r[0] for r in relocs], dtype=np.int64)
    keep = np.array([~xdklib.field_mask(r[1]) & 0xFFFFFFFF for r in relocs], dtype=np.uint32)
    return idx, keep


def build(lib_path):
    """The fingerprint record of one library file (see the module docstring)."""
    data = pathlib.Path(lib_path).read_bytes()
    kinds = {"coff": 0, "import": 0, "ltcg": 0, "other": 0}
    objs, syms, sym_id, fns = [], [], {}, []
    skipped = {"short": 0, "mostly_relocated": 0, "unsearchable": 0, "unnamed_sections": 0}
    code_bytes = 0

    def sid(name):
        if name not in sym_id:
            sym_id[name] = len(syms)
            syms.append(name)
        return sym_id[name]

    for name, off, _ in xdklib.members(data):
        kind = xdklib.member_kind(data, off)
        kinds[kind] += 1
        if kind != "coff":
            continue
        obj = len(objs)
        objs.append(name.replace("\\", "/").rsplit("/", 1)[-1])
        found, unnamed = xdklib.functions(data, off, f"{pathlib.Path(lib_path).stem}/{obj}")
        skipped["unnamed_sections"] += unnamed
        for fn in found:
            n = len(fn["code"]) // 4
            code_bytes += 4 * n
            words = np.frombuffer(fn["code"][:4 * n], dtype=">u4").astype(np.uint32)
            relocs = [r for r in fn["relocs"] if xdklib.field_mask(r[1])]
            masked = sum(bin(xdklib.field_mask(r[1])).count("1") for r in relocs)
            fixed = (32 * n - masked) // 8
            hn = n
            for idx, rtype, _, _ in relocs:
                if not generic_covers(int(words[idx]), xdklib.field_mask(rtype)):
                    hn = min(hn, idx)
            why = "short" if n < MIN_WORDS else "mostly_relocated" if fixed < MIN_FIXED else \
                "unsearchable" if hn < KEY_WORDS else None
            entry = [sid(fn["key"]), obj, n, hn, 0, 0, "", fixed, [[i, t, -1 if tg is None else sid(tg), a] for i, t, tg, a in relocs]]
            if why:
                skipped[why] += 1
            else:
                gen = generic(words)
                entry[4], entry[5] = poly(gen[:KEY_WORDS]), poly(gen[:hn])
                entry[6] = exact_hash(words, *reloc_arrays(relocs))
            fns.append(entry)
    return {"format": FORMAT, "library": pathlib.Path(lib_path).name, "size": len(data), "members": kinds, "objects": objs,
            "symbols": syms, "functions": fns, "skipped": skipped, "code_bytes": code_bytes}


def ci(path):
    """path with each part matched without regard to case against what is on disk: a kit unpacked on Windows may hold an upper-case Lib or
    XAPILIB.LIB, and Linux names are exact (the library index keys are lower case). path itself when it exists or nothing matches."""
    p = pathlib.Path(path)
    if p.exists():
        return p
    cur = pathlib.Path(p.anchor)
    for part in p.parts[len(cur.parts):]:
        nxt = cur / part
        if not nxt.exists():
            try:
                nxt = next((c for c in cur.iterdir() if c.name.lower() == part.lower()), None)
            except OSError:
                nxt = None
            if nxt is None:
                return p
        cur = nxt
    return cur


def load(lib_path, fp_dir):
    """The fingerprint record of lib_path, built and written on first use (keyed by the library's name and size)."""
    lib_path = ci(lib_path)
    out = pathlib.Path(fp_dir) / lib_path.parents[2].name / (lib_path.stem.lower() + ".fp.z")
    if out.exists():
        rec = json.loads(zlib.decompress(out.read_bytes()))
        if rec.get("format") == FORMAT and rec.get("size") == lib_path.stat().st_size:
            return rec
    rec = build(lib_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(zlib.compress(json.dumps(rec, separators=(",", ":")).encode(), 6))
    return rec


def build_folder(xdk_root, build):
    """The folder of XDK build number `build` under xdk_root (named <build> or <build>.<qfe>), or None."""
    for d in sorted(pathlib.Path(xdk_root).iterdir()):
        if d.is_dir() and d.name.split(".")[0] == str(build) and ci(d / "lib" / "xbox").is_dir():
            return d
    return None


def index(folder, fp_dir):
    """{library file name: {"size", "records": {name: count}, "stamps": [build numbers]}} for folder/lib/xbox, cached in
    the fp dir. The records are counted whatever build they are stamped with: a kit can hold a library built earlier
    (20764.6's libcmt.lib is stamped 11886), so the stamp is kept apart, in "stamps". Files named *ltcg*.lib are listed
    without being read: their records are inside the compiler's intermediate code."""
    lib_dir = ci(pathlib.Path(folder) / "lib" / "xbox")
    out = pathlib.Path(fp_dir) / pathlib.Path(folder).name / "index.json"
    old = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {}
    new = {}
    for f in sorted(lib_dir.iterdir()):
        if f.suffix.lower() != ".lib":
            continue
        size, name = f.stat().st_size, f.name.lower()
        if old.get(name, {}).get("size") == size and "stamps" in old[name]:
            new[name] = old[name]
            continue
        records, stamps = {}, set()
        if "ltcg" not in name:
            for m in RECORD.finditer(f.read_bytes()):
                records[m.group(1).decode()] = records.get(m.group(1).decode(), 0) + 1
                stamps.add(struct.unpack(">H", m.group(2))[0])
        new[name] = {"size": size, "records": records, "stamps": sorted(stamps)}
    if new != old:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(new, indent=0), encoding="utf-8")
    return new


def is_variant(idx, f):
    """True for a debug or profile build of another file in the folder (xapilibd.lib, d3d9i.lib, xaudiod2.lib): the
    games link the retail ones."""
    m = re.match(r"(.*?)[di](\d*)\.lib$", f)
    return bool(m and m.group(1) + m.group(2) + ".lib" in idx)


def pick(idx, record, stamp=None):
    """[(library file name, role)] for a static-library table name, in the first of these ways that finds a file:
      1 the files whose most frequent record is that name;
      2 the files carrying that name at all (xapilib.lib holds XRTLLIB twice and XAPILIB once);
      3 an LTCG name: the *ltcg.lib file and its plain twin;
      4 the file whose name is the record's name (records are cut to 8 characters; libcmt.lib in a kit that stamps
        no readable record).
    role: "plain", "ltcg" (nothing to fingerprint) or "twin" (the plain build of an LTCG library). Debug and profile
    builds (is_variant) are left out unless nothing else is left; the smallest file comes first. With a stamp, only files stamped with that build
    (and the LTCG files, which carry no stamp) are considered."""
    if stamp is not None:
        idx = {f: e for f, e in idx.items() if stamp in e.get("stamps", []) or "ltcg" in f}

    def keep(files):
        kept = [f for f in files if not is_variant(idx, f)]
        return sorted(kept or files, key=lambda f: idx[f]["size"])  # the smaller, specific file first: it gets the credit

    def owners(name):
        top = [f for f, e in idx.items() if e["records"] and max(e["records"], key=e["records"].get) == name]
        return keep(top or [f for f, e in idx.items() if name in e["records"]])

    plain = owners(record)
    if plain:
        return [(f, "plain") for f in plain]
    for suffix in ("LTCG", "L"):
        if record.endswith(suffix):
            base = owners(record[:-len(suffix)])
            # the record name is cut to 8 characters (XAUDLTCG is XAUD + LTCG), the file stem is not (xaudioltcg.lib)
            hits = [(b, b[:-4].rstrip("0123456789") + "ltcg.lib") for b in base]
            hits += [(b, b[:-4] + "ltcg.lib") for b in base]
            out = []
            for b, ltcg in hits:
                if ltcg in idx and (ltcg, "ltcg") not in out:
                    out += [(ltcg, "ltcg"), (b, "twin")]
            if out:
                return list(dict.fromkeys(out))
    stem = record.lower()
    return [(f, "plain") for f in keep([f for f in idx if "ltcg" not in f and f[:-4].startswith(stem)
                                        and (f[:-4] == stem or len(stem) >= 7)])]
