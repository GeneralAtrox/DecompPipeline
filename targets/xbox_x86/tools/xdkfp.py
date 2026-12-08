"""Fingerprints of an original Xbox XDK build's library functions, made once per library file and kept as a compact
cache file outside the repository.

A fingerprint is one function of a library's i386 objects: its key (name), object, length, its code with every byte a
relocation overwrites cleared, the cleared ranges, and its relocations (offset, type, target, addend). The game side
needs no decoder: a place matches when every byte outside the cleared ranges is equal (wildcard matching), then the
relocated fields are read back as addresses (coff.target_address) to check references to the function's own section
and to resolve names by calls.
  searched  16 bytes or more, with at least one run of ANCHOR bytes no relocation touches (the search key)
Cache: <fp dir>/<sha1 of the library file, 16 hex>.fp.z (zlib over JSON), so a changed or renamed file is never read
from a stale record; index-<kit folder name>.json holds each library file's version records (below), keyed by name,
size and modification time. The files are derived from Microsoft's libraries (their names and code), so the fp dir is
never in a repository: the default is DecompPipeline/.work/xdk_fp_x86, which git ignores.

Choosing libraries: an XBE's library table names each linked library by an 8-character record (XAPILIB, D3D8LTCG,
...) with its build. The library files carry the same record (name, 1.0.<build>, flags) in their objects, so the index
maps a name to its file(s). Link-time-optimised files (*ltcg.lib) carry none; libselect maps those names.

Nearest existing: targets/xbox360_ppc/tools/xdkfp.py - the same cache idea for PowerPC: it hashes 32-bit words under
PowerPC instruction-field masks and keys the cache by name and size; x86 code is byte-aligned with variable-length
instructions, so its word hashing cannot find x86 functions.
"""
import base64
import hashlib
import json
import pathlib
import re
import struct
import zlib

import coff

FORMAT = 2
MIN_LEN, ANCHOR = 16, 8
DP_ROOT = pathlib.Path(__file__).resolve().parents[3]
DEFAULT_FP_DIR = DP_ROOT / ".work" / "xdk_fp_x86"
RECORD = re.compile(rb"(?=([A-Z][A-Z0-9_]{1,7})\0{0,6}\x01\x00\x00\x00)[A-Z0-9_\0]{8}\x01\x00\x00\x00(..)", re.S)


def ci(path):
    """path with each missing part matched without regard to case against what is on disk (a kit unpacked on Windows
    may hold Lib or XAPILIB.LIB; Linux names are exact). path itself when it exists or nothing matches."""
    p = pathlib.Path(path)
    if p.exists():
        return p
    cur = pathlib.Path(p.anchor) if p.is_absolute() else pathlib.Path(".")
    for part in p.parts[len(pathlib.Path(p.anchor).parts) if p.is_absolute() else 0:]:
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


def lib_dir(kit):
    """The folder of a kit's .lib files: <kit>/lib/xbox when present, else <kit>/lib (None: neither)."""
    for sub in (("lib", "xbox"), ("lib",)):
        d = ci(pathlib.Path(kit).joinpath(*sub))
        if d.is_dir() and any(f.suffix.lower() == ".lib" for f in d.iterdir()):
            return d
    return None


def held(xdk_root):
    """{build number: kit folder} of the kits under xdk_root (folders named <build> or <build>.<qfe>)."""
    out = {}
    for d in sorted(pathlib.Path(xdk_root).iterdir()):
        head = d.name.split(".")[0]
        if d.is_dir() and head.isdigit() and lib_dir(d):
            out.setdefault(int(head), d)
    return out


def index(kit, fp_dir):
    """{library file name (lower case): {"file", "size", "records": {name: count}}} of a kit, cached in the fp dir.
    Only records stamped with the kit's own build are counted."""
    kit = pathlib.Path(kit)
    build = int(kit.name.split(".")[0])
    out_path = pathlib.Path(fp_dir) / f"index-{kit.name}.json"
    old = json.loads(out_path.read_text(encoding="utf-8")) if out_path.exists() else {}
    new = {}
    for f in sorted(lib_dir(kit).iterdir()):
        if f.suffix.lower() != ".lib":
            continue
        st, name = f.stat(), f.name.lower()
        stamp = [st.st_size, st.st_mtime_ns]
        if old.get(name, {}).get("stamp") == stamp:
            new[name] = old[name]
            continue
        records = {}
        for m in RECORD.finditer(f.read_bytes()):
            if struct.unpack("<H", m.group(2))[0] == build:
                records[m.group(1).decode()] = records.get(m.group(1).decode(), 0) + 1
        new[name] = {"file": f.name, "size": st.st_size, "stamp": stamp, "records": records}
    if new != old:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(new, indent=0), encoding="utf-8")
    return new


def _searchable(n, cleared):
    """None when a function of n bytes with these cleared (offset, size) ranges can be searched, else why not."""
    if n < MIN_LEN:
        return "short"
    run, best, mask = 0, 0, bytearray(n)
    for o, k in cleared:
        mask[o:o + k] = b"\1" * k
    for b in mask:
        run = 0 if b else run + 1
        best = max(best, run)
    return None if best >= ANCHOR else "no anchor"


def build(lib_path):
    """The fingerprint record of one library file (see the module docstring)."""
    data = pathlib.Path(lib_path).read_bytes()
    kinds = {"coff": 0, "import": 0, "ltcg": 0, "other": 0}
    objs, syms, sym_id, fns = [], [], {}, []
    skipped = {"short": 0, "no anchor": 0, "unnamed_sections": 0}
    code_bytes = 0

    def sid(name):
        if name not in sym_id:
            sym_id[name] = len(syms)
            syms.append(name)
        return sym_id[name]

    for name, off, _ in coff.members(data):
        kind = coff.member_kind(data, off)
        kinds[kind] += 1
        if kind != "coff":
            continue
        obj = len(objs)
        objs.append(name.replace("\\", "/").rsplit("/", 1)[-1])
        found, unnamed = coff.functions(data, off, f"{pathlib.Path(lib_path).stem.lower()}/{obj}")
        skipped["unnamed_sections"] += unnamed
        for fn in found:
            code = bytearray(fn["code"])
            code_bytes += len(code)
            cleared = [(o, coff.field_size(t)) for o, t, _, _ in fn["relocs"] if coff.field_size(t)]
            for o, k in cleared:
                code[o:o + k] = b"\0" * k
            why = _searchable(len(code), cleared)
            if why:
                skipped[why] += 1
            relocs = [[o, t, -2 if tg == coff.SELF else -1 if tg is None else sid(tg), a] for o, t, tg, a in fn["relocs"]]
            fns.append([sid(fn["key"]), obj, fn["off"], len(code), base64.b64encode(bytes(code)).decode() if not why else "",
                        cleared, relocs])
    return {"format": FORMAT, "library": pathlib.Path(lib_path).name, "members": kinds, "objects": objs, "symbols": syms,
            "functions": fns, "skipped": skipped, "code_bytes": code_bytes}


def load(lib_path, fp_dir):
    """The fingerprint record of lib_path, built and written on first use (keyed by the file's sha1)."""
    lib_path = ci(lib_path)
    data = lib_path.read_bytes()
    out = pathlib.Path(fp_dir) / (hashlib.sha1(data).hexdigest()[:16] + ".fp.z")
    if out.exists():
        rec = json.loads(zlib.decompress(out.read_bytes()))
        if rec.get("format") == FORMAT:
            return rec
    rec = build(lib_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(zlib.compress(json.dumps(rec, separators=(",", ":")).encode(), 6))
    return rec
