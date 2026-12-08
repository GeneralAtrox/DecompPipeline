"""Microsoft linker .map reader: segments, public and static symbols, the entry point, and their binding to an XBE.

A map names every function start the linker knew (publics and statics, flag "f") and the library object each came
from ("lib:object"). Bound to the XBE by position: map segment N is the XBE's Nth section (the XBE keeps the linked
image's section order; its names are cut to 8 characters, so four BINKYUY2 sections cannot be told apart by name).
Built-in checks, so a map of another build is refused: the map's timestamp is the XBE's linked-image timestamp, its
entry point lands on the XBE's entry point, and every function's "Rva+Base" differs from its XBE address by one
constant.

Moved from the 2026-12-05 library measurement (fifasrc.py's symbol line and segment table).
"""
import collections
import re

SEG = re.compile(r"^\s*([0-9a-f]{4}):([0-9a-f]{8})\s+([0-9a-f]{8})H\s+(\S+)\s+(\S+)\s*$")
SYM = re.compile(r"^\s*([0-9a-f]{4}):([0-9a-f]{8})\s+(\S+)\s+([0-9a-f]{8})( f)?( i)?\s+(\S+)\s*$")
ENTRY = re.compile(r"entry point at\s+([0-9a-f]{4}):([0-9a-f]{8})")
STAMP = re.compile(r"Timestamp is ([0-9a-f]{8})")


class MapError(Exception):
    pass


def parse(text):
    segs = collections.defaultdict(list)  # seg -> [(start, length, name)]
    syms, entry, static, stamp = [], None, False, None
    for ln in text.splitlines():
        m = SEG.match(ln)
        if m:
            segs[int(m.group(1), 16)].append((int(m.group(2), 16), int(m.group(3), 16), m.group(4)))
            continue
        m = SYM.match(ln)
        if m:
            syms.append((int(m.group(1), 16), int(m.group(2), 16), m.group(3), bool(m.group(5)), m.group(7), static,
                         int(m.group(4), 16)))
            continue
        m = ENTRY.search(ln)
        if m:
            entry = (int(m.group(1), 16), int(m.group(2), 16))
        elif stamp is None and STAMP.search(ln):
            stamp = int(STAMP.search(ln).group(1), 16)
        elif ln.strip() == "Static symbols":
            static = True
    if not syms or entry is None:
        raise MapError("no symbols or no entry point: not a linker map")
    return dict(segs=dict(segs), syms=syms, entry=entry, stamp=stamp)


def functions(m, x):
    """Function starts of map m bound to XBE facts x: [{addr, names, lib, obj, static}] by address. Several names at
    one address (identical functions folded by the linker) are kept together."""
    secs = x["sections"]
    if m["stamp"] != x["pe_ts"]:
        raise MapError("the map's timestamp %08x is not the XBE's linked image's %08x: another build" % (m["stamp"] or 0, x["pe_ts"]))
    eseg, eoff = m["entry"]
    if not 1 <= eseg <= len(secs) or secs[eseg - 1]["va"] + eoff != x["entry"]:
        raise MapError("the map's entry point is not the XBE's: this map belongs to another build")
    # The constant between the map's Rva+Base and XBE addresses, from the symbols whose segment binds by position.
    deltas = collections.Counter(rva_base - secs[seg - 1]["va"] - off for seg, off, _, is_f, _, _, rva_base in m["syms"]
                                 if is_f and 1 <= seg <= len(secs) and off < secs[seg - 1]["vsize"])
    if len(deltas) != 1:
        raise MapError(f"map segments do not line up with the XBE's sections: {len(deltas)} different address offsets")
    delta = next(iter(deltas))
    out, unbound = {}, collections.Counter()
    seglen = {seg: max(st + ln for st, ln, _ in parts) for seg, parts in m["segs"].items()}
    for seg, off, name, is_f, origin, static, rva_base in m["syms"]:
        if not is_f:
            continue
        if off >= seglen.get(seg, 1 << 32):  # past its segment's end: a function the linker discarded (The Red Star: 3,056)
            continue
        # Rva+Base is the linker's own address. A map segment may be cut into several XBE sections (The Red Star:
        # segment 1 runs on past .text into the library sections), so the section is found by address.
        addr = rva_base - delta
        s = next((t for t in secs if t["va"] <= addr < t["va"] + t["vsize"]), None)
        if s is None:
            unbound[seg] += 1
            continue
        lib, _, obj = origin.rpartition(":")
        f = out.setdefault(addr, dict(addr=addr, names=[], lib=lib or None, obj=obj, static=static, section=s["name"]))
        if name not in f["names"]:
            f["names"].append(name)
    if unbound:
        raise MapError(f"map functions outside every XBE section: {dict(unbound)}")
    return [out[a] for a in sorted(out)]
