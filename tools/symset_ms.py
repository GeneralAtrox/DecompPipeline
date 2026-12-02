"""Microsoft debug files on Dreamcast Windows CE discs, for the Dreamcast symbol-set inventory (symset_sega.scan_dc):
a PDB 2.00 ("Microsoft C/C++ program database 2.00\\r\\n\\x1aJG", the small MSF with 16-bit page numbers) built for SH-4
Windows CE, and a COFF archive library (.lib, "!<arch>\\n") of SH-3/SH-4 objects or import members.

What the PDBs on the discs really hold (inspected 2026-11-28, 163 files): PDB info version 19970604, DBI with the -1 header
in two versions, 19970606 (V60: 64-byte module records) and 19960307 (V50: 48-byte module records whose section contribution
is the 20-byte SC40), module symbol streams with signature 2 (C11) and the CodeView "_ST" records (32-bit type indices,
length-prefixed names): S_GPROC32_ST/S_LPROC32_ST 0x100B/0x100A (with a code length), S_GDATA32_ST/S_LDATA32_ST
0x1008/0x1007, S_PUB32_ST 0x1009 in the symbol-record stream, and a section-header stream named by the DBI's debug
header. A DBI without the -1 header (the pre-1996 form) is not on any disc and is refused rather than guessed at.

Only counts and name sets leave this module (scan_dc keeps counts): no code, no name lists are written.

Nearest existing: targets/xbox360_ppc/tools/pdb_parse.py - its Pdb reads only MSF 7.00 (32-bit page numbers) and the V60
module layout; PdbJG reuses its record walk, addresses and procedure/public reading (Pdb.functions, whose PROCS/PUBS
already list the _ST forms) and adds the JG directory, the V50 module layout and data names. No COFF .lib reader exists
in the kit (symset_xbox reads .lib names from link maps only).
"""
import collections
import pathlib
import struct
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "targets" / "xbox360_ppc" / "tools"))
import pdb_parse  # noqa: E402

JG_MAGIC = b"Microsoft C/C++ program database 2.00\r\n\x1aJG\0\0"
ARCH = b"!<arch>\n"
DATA_ST = {0x1007: "local", 0x1008: "global"}       # S_LDATA32_ST, S_GDATA32_ST: typind, off, seg, length-prefixed name
DBI_V50, DBI_V60 = 19960307, 19970606
MACHINE = {0x1a2: "SH3", 0x1a3: "SH3DSP", 0x1a6: "SH4", 0x14c: "x86", 0x166: "MIPS", 0x1c0: "ARM", 0: "none"}


class MsfJG:
    """The MSF 2.00 a JG PDB is: header, page size, free-page map page, page count, then the stream table's size and its
    16-bit page numbers. The stream table: stream count (16-bit), a reserved half-word, (size, unused pointer) per stream,
    then each stream's 16-bit page numbers."""

    def __init__(self, data):
        if not data.startswith(JG_MAGIC):
            raise ValueError("not a PDB 2.00 (JG) file")
        pg, _fpm, _pages, dirbytes = struct.unpack_from("<IHHI", data, 0x2C)
        pns = struct.unpack_from(f"<{(dirbytes + pg - 1) // pg}H", data, 0x3C)
        d = b"".join(data[p * pg:(p + 1) * pg] for p in pns)[:dirbytes]
        n = struct.unpack_from("<H", d, 0)[0]
        self.data, self.bs, self.blocks, self.sizes = data, pg, [], []
        at = 4 + 8 * n
        for i in range(n):
            s = struct.unpack_from("<I", d, 4 + 8 * i)[0]
            s = 0 if s == 0xFFFFFFFF else s
            k = (s + pg - 1) // pg
            self.blocks.append(struct.unpack_from(f"<{k}H", d, at))
            self.sizes.append(s)
            at += 2 * k

    def stream(self, i):
        if i >= len(self.sizes) or i == 0xFFFF:
            return b""
        bs = self.bs
        return b"".join(self.data[b * bs:(b + 1) * bs] for b in self.blocks[i])[:self.sizes[i]]


def pe_sections(path):
    """Section headers of a PE image in the shape Pdb.sections keeps (name, VirtualSize, VirtualAddress, ... Characteristics)."""
    d = pathlib.Path(path).read_bytes()
    if d[:2] != b"MZ":
        return []
    pe = struct.unpack_from("<I", d, 0x3C)[0]
    nsec, = struct.unpack_from("<H", d, pe + 6)
    optsz, = struct.unpack_from("<H", d, pe + 20)
    at = pe + 24 + optsz
    return [struct.unpack_from("<8sIIIIIIHHI", d, at + 40 * i) for i in range(nsec)]


class PdbJG(pdb_parse.Pdb):
    """A JG PDB read into the attributes pdb_parse.Pdb's methods use (msf, modules, symrec_si, sections)."""

    def __init__(self, path):
        path = pathlib.Path(path)
        self.msf = MsfJG(path.read_bytes())
        info = self.msf.stream(1)
        self.info_ver, self.signature, self.age = struct.unpack_from("<III", info, 0) if len(info) >= 12 else (0, 0, 0)
        dbi = self.msf.stream(3)
        if dbi[:4] != b"\xff\xff\xff\xff":
            raise ValueError("DBI without the -1 header (pre-1996 form): not on any disc read, layout not confirmed")
        (_sig, self.dbi_ver, self.dbi_age, self.globals_si, _build, self.publics_si, _dll, self.symrec_si, _rbld, modsz, secconsz,
         secmapsz, srcsz, tsmsz, _mfc, dbgsz, ecsz, _flags, self.machine, _pad) = struct.unpack_from("<iIIHHHHHHiiiiiIiiHHI", dbi, 0)
        if self.dbi_ver not in (DBI_V50, DBI_V60):
            raise ValueError(f"DBI version {self.dbi_ver} not confirmed against the data")
        hdr, sn_at = (48, 26) if self.dbi_ver == DBI_V50 else (64, 34)
        self.modules = []   # (module name, object or library file, symbol stream, symbol bytes, 0, 0), as pdb_parse keeps them
        o, end = 64, 64 + modsz
        while o + hdr <= end:
            si, symsz = struct.unpack_from("<HI", dbi, o + sn_at)
            name, p = pdb_parse.cstr(dbi, o + hdr)
            obj, p = pdb_parse.cstr(dbi, p)
            self.modules.append((name, obj, si, symsz, 0, 0))
            o = (p + 3) & ~3
        dbg = 64 + modsz + secconsz + secmapsz + srcsz + tsmsz + ecsz
        hdrs = struct.unpack_from(f"<{dbgsz // 2}H", dbi, dbg) if dbgsz >= 12 else ()
        sec = self.msf.stream(hdrs[5]) if len(hdrs) > 5 else b""
        self.sections = [struct.unpack_from("<8sIIIIIIHHI", sec, i) for i in range(0, len(sec) - 39, 40)]
        self.sections_from = "pdb" if self.sections else None
        if not self.sections:   # no section-header stream: take them from the image beside the PDB, when there is one
            for sib in sorted(path.parent.glob(path.stem + ".*")):
                if sib.suffix.lower() in (".dll", ".exe", ".cpl", ".drv"):
                    self.sections, self.sections_from = pe_sections(sib), "image"
                    break

    def data(self):
        """{rva: name} of data: the modules' S_GDATA32_ST/S_LDATA32_ST and the publics outside code sections."""
        out = {}
        for _name, _obj, si, symsz, _a, _b in self.modules:
            s = self.msf.stream(si)
            for kind, o in self.records(s, 4, min(symsz, len(s))):
                if kind in DATA_ST:
                    off, seg = struct.unpack_from("<IH", s, o + 8)
                    a = self.address(seg, off, 0)
                    if a is not None:
                        out.setdefault(a, pdb_parse.pstr(s, o + 14)[0])
        s = self.msf.stream(self.symrec_si)
        for kind, o in self.records(s, 0, len(s)):
            if kind in pdb_parse.PUBS:
                _flags, off, seg = struct.unpack_from("<IIH", s, o + 4)
                a = self.address(seg, off, 0)
                if a is not None and not self.code_section(seg):
                    out.setdefault(a, pdb_parse.PUBS[kind](s, o + 14)[0])
        return out


def read_pdb(path):
    """Counts and name sets of one JG PDB: {file, signature, age, dbi, modules, objects, libs, fn, fn_sized, data, rva}."""
    p = PdbJG(path)
    funcs = p.functions(0)          # {rva: {name, size, ...}}; public_only marks a public with no procedure record
    data = p.data()
    objs = {pathlib.PureWindowsPath(o or n).name.lower() for n, o, *_ in p.modules if n != "* Linker *"}
    libs = {pathlib.PureWindowsPath(o).name.lower() for _n, o, *_ in p.modules if o.lower().endswith(".lib")}
    return {"file": pathlib.Path(path).name, "signature": f"{p.signature:08x}", "age": p.age, "dbi": p.dbi_ver, "modules": len(p.modules),
            "objects": len(objs), "libs": sorted(libs)[:40], "sections": p.sections_from,
            "fn": {f["name"] for f in funcs.values()}, "fn_sized": {f["name"] for f in funcs.values() if not f.get("public_only") and f["size"]},
            "procs": sum(1 for f in funcs.values() if not f.get("public_only")), "data": set(data.values()), "rva": funcs}


# ---------------------------------------------------------------------------------------------------------- COFF .lib
def members(d):
    """(name, bytes) of each member of an ar archive, the linker members ("/") and the long-names member ("//") included."""
    o, longnames = len(ARCH), b""
    while o + 60 <= len(d):
        h = d[o:o + 60]
        name, size = h[:16].decode("latin-1").rstrip(), int(h[48:58].decode("latin-1").strip() or 0)
        body = d[o + 60:o + 60 + size]
        if name == "//":
            longnames = body
        elif name.startswith("/") and name[1:].isdigit():
            i = int(name[1:])
            name = longnames[i:longnames.find(b"\0", i) if b"\0" in longnames[i:] else longnames.find(b"/\n", i)].decode("latin-1")
        yield name.rstrip("/") if name not in ("/", "//") else name, body
        o += 60 + size + (size & 1)


def coff_object(b):
    """Machine, section sizes (code / initialised data / bss), and defined external names of one COFF object member."""
    machine, nsec, _t, symptr, nsym, optsz, _c = struct.unpack_from("<HHIIIHH", b, 0)
    secs = [struct.unpack_from("<8sIIIIIIHHI", b, 20 + optsz + 40 * i) for i in range(nsec)]
    strtab = b[symptr + 18 * nsym:] if symptr else b""
    out = {"machine": machine, "code": 0, "idata": 0, "bss": 0, "fn": set(), "fn_typed": 0, "data": set()}
    for s in secs:
        ch = s[9]
        key = "code" if ch & 0x20 else "bss" if ch & 0x80 else "idata" if ch & 0x40 else None
        if key and not ch & 0x800:  # IMAGE_SCN_LNK_REMOVE (.drectve, .debug$*) is not code or data
            out[key] += s[3]
    i = 0
    while symptr and i < nsym:
        raw, value, sec, typ, cls, naux = struct.unpack_from("<8sIhHBB", b, symptr + 18 * i)
        if raw[:4] == b"\0\0\0\0":
            at = struct.unpack_from("<I", raw, 4)[0]
            name = strtab[at:strtab.find(b"\0", at)].decode("latin-1")
        else:
            name = raw.rstrip(b"\0").decode("latin-1")
        if cls == 2 and sec > 0 and secs[sec - 1][9] & 0x20:
            out["fn"].add(name)
            out["fn_typed"] += (typ >> 4) == 2
        elif cls == 2 and (sec > 0 or value):   # a defined external in a data section, or a COMMON block
            out["data"].add(name)
        i += 1 + naux
    return out


def read_lib(path):
    """A COFF archive: members, machines, objects with code or import members only, defined function and data names."""
    d = pathlib.Path(path).read_bytes()
    if not d.startswith(ARCH):
        raise ValueError("not an ar archive")
    mach, kinds = collections.Counter(), collections.Counter()
    fn, data, imports, sizes, typed = set(), set(), set(), collections.Counter(), 0
    for name, b in members(d):
        if name in ("/", "//") or len(b) < 20:
            continue
        if b[:4] == b"ELF":            # a GNU archive's ELF member: symset_sega.elf_info reads those, not this
            kinds["ELF member"] += 1
            continue
        sig1, sig2 = struct.unpack_from("<HH", b, 0)
        if sig1 == 0 and sig2 == 0xFFFF:    # short import member: version, machine, time, size, ordinal/hint, type, name, dll
            m, ntype = struct.unpack_from("<H", b, 6)[0], struct.unpack_from("<H", b, 18)[0]
            mach[MACHINE.get(m, hex(m))] += 1
            kinds["import"] += 1
            imports.add(b[20:b.index(b"\0", 20)].decode("latin-1") + ("" if ntype & 3 == 0 else " (data)"))
            continue
        o = coff_object(b)
        mach[MACHINE.get(o["machine"], hex(o["machine"]))] += 1
        kinds["object" if o["code"] or o["idata"] or o["bss"] else "object, no code or data"] += 1
        fn |= o["fn"]
        data |= o["data"]
        typed += o["fn_typed"]
        for k in ("code", "idata", "bss"):
            sizes[k] += o[k]
    form = "code-bearing objects" if sizes["code"] else "import library" if kinds["import"] else "no code"
    return {"file": pathlib.Path(path).name, "members": sum(kinds.values()), "kinds": dict(kinds), "machine": dict(mach), "form": form,
            "code_bytes": sizes["code"], "idata_bytes": sizes["idata"], "bss_bytes": sizes["bss"], "fn": fn, "fn_typed": typed, "data": data,
            "imports": {i for i in imports if not i.endswith(" (data)")}}
