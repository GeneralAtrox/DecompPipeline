"""Original Xbox XDK static libraries (.lib): archive members, i386 COFF objects, and each function's code with the
fields the linker fills in.

DecompPipeline's own reader, written from the Microsoft PE/COFF specification (archive format, object header, section
table, symbol table, relocations, the import and anonymous object headers); no third-party code. The library files are
data: they are parsed, never run.

A member is one of:
  coff    an i386 object with machine code (machine 0x014C). Its functions can be fingerprinted.
  import  a short import record (xboxkrnl.lib): no code.
  ltcg    an anonymous object (the compiler's intermediate code of a /GL build, the *ltcg.lib libraries): the machine
          code does not exist until the game's own link, so nothing in it can be fingerprinted.
  other   anything else (counted, not read).

functions() gives, per function: its key (the name; a file-local one carries "\\t<scope>" so two objects' statics never
collide), its offset in its section, its code, and its relocations as (byte offset, type, target, addend). A COMDAT
section is one function; a section holding several is split at its function symbols. A target is a symbol key, SELF
for the function's own section (jump tables, local jumps), or None (unnamed data of the object). field_size() is how
many bytes a relocation type overwrites.

Nearest existing: targets/xbox360_ppc/tools/xdklib.py - the same archive reader for big-endian PowerPC objects; its
relocation types and instruction-field masks are PowerPC's, its machine check refuses i386, and it holds no x86 types.
"""
import struct

ARMAG = b"!<arch>\n"
MACHINE_I386 = 0x014C
SCN_CODE, SCN_REMOVE, SCN_COMDAT, SCN_NRELOC_OVFL = 0x20, 0x800, 0x1000, 0x01000000
SYM_EXTERNAL, SYM_STATIC, SYM_WEAK = 2, 3, 105
TYPE_FUNCTION = 0x20
SELF = "\0self"

# i386 relocation types (PE/COFF specification, "Intel 386 Processors") and the bytes each one overwrites
REL_ABSOLUTE, REL_DIR16, REL_REL16, REL_DIR32, REL_DIR32NB = 0, 1, 2, 6, 7
REL_SEG12, REL_SECTION, REL_SECREL, REL_TOKEN, REL_SECREL7, REL_REL32 = 9, 0xA, 0xB, 0xC, 0xD, 0x14
_SIZE = {REL_ABSOLUTE: 0, REL_DIR16: 2, REL_REL16: 2, REL_DIR32: 4, REL_DIR32NB: 4, REL_SEG12: 2, REL_SECTION: 2,
         REL_SECREL: 4, REL_TOKEN: 4, REL_SECREL7: 1, REL_REL32: 4}


class LibError(Exception):
    pass


def field_size(rtype):
    """The bytes a relocation of this type overwrites (an unknown type: 4)."""
    return _SIZE.get(rtype, 4)


def target_address(rtype, value, place, addend):
    """The address of the symbol a relocated field names, from the value the linker left at `place` (None: a type that
    does not give an address)."""
    if rtype == REL_DIR32:
        return (value - addend) & 0xFFFFFFFF
    if rtype == REL_REL32:
        return (value + place + 4 - addend) & 0xFFFFFFFF
    return None


def members(data):
    """[(name, offset, size)] of an archive's object members (the linker's own index members are skipped)."""
    if data[:8] != ARMAG:
        raise LibError("not a COFF archive")
    out, long_names, p = [], b"", 8
    while p + 60 <= len(data):
        name = data[p:p + 16].decode("latin-1").rstrip()
        try:
            size = int(data[p + 48:p + 58])
        except ValueError as e:
            raise LibError(f"bad member header at 0x{p:x}") from e
        body = p + 60
        if name == "//":
            long_names = data[body:body + size]
        elif name not in ("/", "/<>"):
            if name[:1] == "/" and name[1:].isdigit():
                o = int(name[1:])
                ends = [e for e in (long_names.find(b"\0", o), long_names.find(b"\n", o)) if e >= 0]
                name = long_names[o:min(ends) if ends else len(long_names)].decode("latin-1")
            out.append((name.rstrip("/"), body, size))
        p = body + size + (size & 1)
    return out


def member_kind(data, off):
    """'coff', 'import', 'ltcg' or 'other' for the member at off."""
    sig1, sig2, version, machine = struct.unpack_from("<HHHH", data, off)
    if sig1 == 0 and sig2 == 0xFFFF:
        return "import" if version == 0 else "ltcg"
    return "coff" if sig1 == MACHINE_I386 else "other"


def _name(data, raw8, strtab):
    if raw8[:4] == b"\0\0\0\0":
        o = strtab + struct.unpack_from("<I", raw8, 4)[0]
        return data[o:data.index(b"\0", o)].decode("latin-1")
    return raw8.rstrip(b"\0").decode("latin-1")


def _object(data, off):
    """(sections, symbols) of the i386 object at off. A section: dict(name, size, raw, nrel, relp, chars); a symbol:
    dict(name, value, sec, type, cls) at its own index (aux records are None)."""
    _, nsec, _, symp, nsym, opt, _ = struct.unpack_from("<HHIIIHH", data, off)
    strtab = off + symp + 18 * nsym
    secs = []
    for i in range(nsec):
        o = off + 20 + opt + 40 * i
        raw8 = data[o:o + 8]
        size, rawp, relp, _, nrel, _, chars = struct.unpack_from("<IIIIHHI", data, o + 16)
        name = raw8.rstrip(b"\0").decode("latin-1")
        if name[:1] == "/" and name[1:].isdigit():
            s = strtab + int(name[1:])
            name = data[s:data.index(b"\0", s)].decode("latin-1")
        if chars & SCN_NRELOC_OVFL and nrel == 0xFFFF:
            nrel = struct.unpack_from("<I", data, off + relp)[0]
            relp += 10
        secs.append(dict(name=name, size=size, raw=rawp, nrel=nrel, relp=relp, chars=chars))
    syms, i = [None] * nsym, 0
    while i < nsym:
        o = off + symp + 18 * i
        value, sec, typ, cls, naux = struct.unpack_from("<IhHBB", data, o + 8)
        name = _name(data, data[o:o + 8], strtab)
        syms[i] = dict(name=name, value=value, sec=sec, type=typ, cls=cls,
                       section_symbol=cls == SYM_STATIC and naux > 0 and value == 0 and 0 < sec <= nsec
                       and typ != TYPE_FUNCTION and name == secs[sec - 1]["name"])
        i += 1 + naux
    return secs, syms


def functions(data, off, scope):
    """([function], unnamed sections) of the i386 object at off (see the module docstring). A function: dict(key, off,
    code, relocs)."""
    secs, syms = _object(data, off)
    by_sec = {}
    for s in syms:
        if s and s["sec"] > 0 and s["cls"] in (SYM_EXTERNAL, SYM_STATIC) and not s["section_symbol"]:
            by_sec.setdefault(s["sec"], []).append(s)

    def key(s):
        return s["name"] if s["cls"] == SYM_EXTERNAL else s["name"] + "\t" + scope

    def target(si, own):
        s = syms[si] if 0 <= si < len(syms) else None
        if s is None:
            return None
        if s["section_symbol"]:
            return SELF if s["sec"] == own else None
        if s["cls"] in (SYM_EXTERNAL, SYM_WEAK) or (s["cls"] == SYM_STATIC and s["type"] == TYPE_FUNCTION):
            return key(s) if s["cls"] != SYM_WEAK else s["name"]
        return None

    out, unnamed = [], 0
    for idx, sc in enumerate(secs, 1):
        if not sc["chars"] & SCN_CODE or sc["chars"] & SCN_REMOVE or not sc["size"] or not sc["raw"]:
            continue
        raw = data[off + sc["raw"]:off + sc["raw"] + sc["size"]]
        rels = []
        for k in range(sc["nrel"]):
            va, si, typ = struct.unpack_from("<IIH", data, off + sc["relp"] + 10 * k)
            rels.append((va, typ, target(si, idx)))
        here = by_sec.get(idx, [])
        fns = sorted((s for s in here if s["type"] == TYPE_FUNCTION), key=lambda s: s["value"])
        if sc["chars"] & SCN_COMDAT or not fns:
            first = fns[:1] or [s for s in here if s["cls"] == SYM_EXTERNAL and s["value"] == 0][:1]
            if not first:
                unnamed += 1
                continue
            parts = [(first[0], 0, sc["size"])]
        else:
            parts = []
            for j, s in enumerate(fns):
                end = fns[j + 1]["value"] if j + 1 < len(fns) else sc["size"]
                if end > s["value"]:
                    parts.append((s, s["value"], end - s["value"]))
        for s, start, length in parts:
            relocs = []
            for va, typ, tg in rels:
                n = field_size(typ)
                if start <= va and va + n <= start + length and n:
                    addend = int.from_bytes(raw[va:va + n], "little", signed=n == 4 and typ == REL_REL32)
                    relocs.append((va - start, typ, tg, addend))
            out.append(dict(key=key(s), off=start, code=bytes(raw[start:start + length]), relocs=relocs))
    return out, unnamed
