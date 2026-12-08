"""Xbox 360 XDK static libraries (.lib): archive members, big-endian PowerPC COFF objects, and each function's code with
the fields the linker fills in.

DecompPipeline's own reader, written from the Microsoft PE/COFF specification (archive format, object header, section
table, symbol table, relocations, the import and anonymous object headers); no third-party code. The library files are
data: they are parsed, never run. The headers are little endian, the code big endian.

A member is one of:
  coff    an object with machine code (machine 0x01F2). Its functions can be fingerprinted.
  import  a short import record (kernel and xam imports): no code.
  ltcg    an anonymous object holding the compiler's intermediate code (built with /GL, the *ltcg.lib libraries): the
          machine code does not exist until the game's own link, so nothing in it can be fingerprinted.
  other   anything else (counted, not read).

functions() gives, per function: its name, whether the name is file-local, its code, and its relocations as
(word index, type, target, addend). A COMDAT section is one function; a section holding several is split at its
function symbols. A target is the referenced symbol's name (a file-local one carries "\\t<scope>" so two objects'
statics never collide), or None when the reference is to unnamed data. field_mask() is the part of the instruction a
relocation type overwrites: the branch displacement, a 16-bit address half, or the whole word.

Nearest existing: targets/xbox360_ppc/tools/pe.py - reads the section table of a linked image; nothing in the pipeline
reads an archive, an object file's symbols or its relocations (.work/xdklibs/coff.py did it for i386 as a one-off
measurement script and masks whole 4-byte fields, which is wrong for PowerPC instruction fields).
"""
import struct

ARMAG = b"!<arch>\n"
MACHINE_PPCBE = 0x01F2
CIL_CLASS = bytes.fromhex("38feb30ca5d9ab4dac9bd6b6222653c2")  # the class id of a /GL (LTCG) anonymous object
SCN_CODE, SCN_REMOVE, SCN_COMDAT, SCN_NRELOC_OVFL = 0x20, 0x800, 0x1000, 0x01000000
SYM_EXTERNAL, SYM_STATIC, SYM_WEAK = 2, 3, 105
TYPE_FUNCTION = 0x20

REL_ABSOLUTE, REL_ADDR32, REL_ADDR24, REL_ADDR16, REL_ADDR14, REL_REL24, REL_REL14 = 0, 2, 3, 4, 5, 6, 7
REL_TOCREL16, REL_TOCREL14, REL_SECREL16, REL_REFHI, REL_REFLO, REL_PAIR = 8, 9, 0xF, 0x10, 0x11, 0x12
REL_SECRELLO, REL_SECRELHI = 0x13, 0x14
REL_BRANCH_HINT = 0x600  # BRTAKEN / BRNTAKEN: the linker also sets the branch's prediction bit
_FIELDS = {REL_ABSOLUTE: 0, REL_PAIR: 0, REL_ADDR24: 0x03FFFFFC, REL_REL24: 0x03FFFFFC, REL_ADDR14: 0xFFFC,
           REL_REL14: 0xFFFC, REL_TOCREL14: 0xFFFC, REL_ADDR16: 0xFFFF, REL_TOCREL16: 0xFFFF, REL_SECREL16: 0xFFFF,
           REL_REFHI: 0xFFFF, REL_REFLO: 0xFFFF, REL_SECRELLO: 0xFFFF, REL_SECRELHI: 0xFFFF}


class LibError(Exception):
    pass


def field_mask(rtype):
    """The bits of the 32-bit instruction a relocation of this type overwrites (an unknown type: the whole word)."""
    mask = _FIELDS.get(rtype & 0xFF, 0xFFFFFFFF)
    return mask | 0x00200000 if rtype & REL_BRANCH_HINT and mask == 0xFFFC else mask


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
        elif name != "/":
            if name[:1] == "/" and name[1:].isdigit():
                o = int(name[1:])
                name = long_names[o:long_names.find(b"\0", o)].decode("latin-1")
            out.append((name.rstrip("/"), body, size))
        p = body + size + (size & 1)
    return out


def member_kind(data, off):
    """'coff', 'import', 'ltcg' or 'other' for the member at off."""
    sig1, sig2, version, machine = struct.unpack_from("<HHHH", data, off)
    if sig1 == 0 and sig2 == 0xFFFF:
        if version == 0:
            return "import"
        return "ltcg" if data[off + 12:off + 28] == CIL_CLASS else "other"
    return "coff" if sig1 == MACHINE_PPCBE else "other"


def read_object(data, off):
    """(sections, symbols) of the COFF object at off. sections: [{name, size, raw, relptr, nrel, flags}] (1-based in
    the symbols' section numbers); symbols: {index: (name, value, section, type, storage class, aux count)}."""
    _, nsec, _, symp, nsym, opt, _ = struct.unpack_from("<HHIIIHH", data, off)
    strtab = off + symp + 18 * nsym

    def text(o):
        return data[o:data.index(b"\0", o)].decode("latin-1")

    sections = []
    for i in range(nsec):
        n8, _, _, rsize, rptr, relptr, _, nrel, _, flags = struct.unpack_from("<8sIIIIIIHHI", data, off + 20 + opt + 40 * i)
        name = n8.rstrip(b"\0").decode("latin-1")
        if name[:1] == "/" and name[1:].isdigit():
            name = text(strtab + int(name[1:]))
        sections.append({"name": name, "size": rsize, "raw": rptr, "relptr": relptr, "nrel": nrel, "flags": flags})
    symbols, i = {}, 0
    while i < nsym:
        n8, value, sec, typ, sclass, naux = struct.unpack_from("<8sIhHBB", data, off + symp + 18 * i)
        name = text(strtab + struct.unpack_from("<I", n8, 4)[0]) if n8[:4] == b"\0\0\0\0" else n8.rstrip(b"\0").decode("latin-1")
        symbols[i] = (name, value, sec, typ, sclass, naux)
        i += 1 + naux
    return sections, symbols


def relocations(data, off, sec):
    """[(offset in section, symbol index, type)] of a section, with the overflow form (count in the first record)."""
    count, at = sec["nrel"], off + sec["relptr"]
    if sec["flags"] & SCN_NRELOC_OVFL and count == 0xFFFF:
        count = struct.unpack_from("<I", data, at)[0] - 1
        at += 10
    return [struct.unpack_from("<IIH", data, at + 10 * k) for k in range(count)]


def _sext(v, bits):
    return v - (1 << bits) if v >> (bits - 1) else v


def functions(data, off, scope):
    """The functions of the object at off: [{name, key, static, code, relocs}], and the count of code sections with no
    function name. key is the name, with "\\t<scope>" added for a file-local one; relocs is
    [(word index, type, target key or None, addend)] sorted by word index, PAIR records left out. The addend is what
    the object's own instruction field holds (a branch displacement, or the low 16 bits of an address offset; for
    REFHI also the following PAIR's displacement), so 0 means the reference is to the symbol itself."""
    sections, symbols = read_object(data, off)
    by_section = {}
    for name, value, sec, typ, sclass, naux in symbols.values():
        if sec > 0 and sclass in (SYM_EXTERNAL, SYM_STATIC):
            by_section.setdefault(sec, []).append((value, name, typ, sclass, naux))
    out, where, unnamed = [], {}, 0
    for si, sec in enumerate(sections, 1):
        if not sec["flags"] & SCN_CODE or sec["flags"] & SCN_REMOVE or not sec["size"] or not sec["raw"]:
            continue
        raw = data[off + sec["raw"]:off + sec["raw"] + sec["size"]]
        syms = by_section.get(si, [])
        starts = {}
        for value, name, typ, sclass, _ in sorted(syms, key=lambda s: (s[0], s[3])):  # externals before statics
            if typ == TYPE_FUNCTION and value % 4 == 0 and value < len(raw):
                starts.setdefault(value, (name, sclass == SYM_STATIC))
        if not starts:
            named = [s for s in syms if s[3] == SYM_EXTERNAL and s[0] == 0]
            if not named:
                unnamed += 1
                continue
            starts[0] = (named[0][1], False)
        rels = relocations(data, off, sec) if sec["nrel"] else []
        order = sorted(starts)
        for j, begin in enumerate(order):
            end = order[j + 1] if j + 1 < len(order) else len(raw) - len(raw) % 4
            name, static = starts[begin]
            fn = {"name": name, "static": static, "key": f"{name}\t{scope}" if static else name,
                  "code": raw[begin:end], "relocs": [], "_rel": []}
            for k, (va, symi, rtype) in enumerate(rels):
                if begin <= va < end and rtype & 0xFF != REL_PAIR and va % 4 == 0:
                    word = struct.unpack_from(">I", raw, va)[0]
                    base = rtype & 0xFF
                    if base in (REL_REL24, REL_ADDR24):
                        addend = _sext(word & 0x03FFFFFC, 26)
                    else:
                        addend = word & 0xFFFF
                        if base == REL_REFHI and k + 1 < len(rels) and rels[k + 1][2] & 0xFF == REL_PAIR:
                            addend |= rels[k + 1][1] & 0xFFFF
                    fn["_rel"].append(((va - begin) // 4, rtype, symi, addend))
            where[(si, begin)] = fn
            out.append(fn)
    for fn in out:  # targets, once every function of the object is known (a section symbol + offset names a static)
        for idx, rtype, symi, addend in fn.pop("_rel"):
            sym, target = symbols.get(symi), None
            if sym:
                name, value, sec, typ, sclass, naux = sym
                if sclass in (SYM_EXTERNAL, SYM_WEAK):
                    target = name
                elif sclass == SYM_STATIC and typ == TYPE_FUNCTION:
                    hit = where.get((sec, value))
                    target = hit["key"] if hit else f"{name}\t{scope}"
                elif sclass == SYM_STATIC and sec > 0 and rtype & 0xFF in (REL_REL24, REL_ADDR24):
                    hit = where.get((sec, value + addend))  # a branch to "section + offset"
                    if hit:
                        target, addend = hit["key"], 0
            fn["relocs"].append((idx, rtype, target, addend))
        fn["relocs"].sort(key=lambda r: r[0])
    return out, unnamed
