"""Original Xbox XBE reader: header, sections, library table, kernel import thunks and the loaded image.

Moved from the 2026-12-05 census measurement (parse_xbe and Image of its census.py), so the target and later
measurements share one reader. The layout is implemented from the public XBE documentation; the two XOR constants
that hide the entry point and the kernel thunk address are the published retail and debug ones. No certificate key
is read. An XBE is only parsed here, never run.
"""
import struct

ENTRY_KEYS = {"retail": 0xA8FC57AB, "debug": 0x94859D4B}
THUNK_KEYS = {"retail": 0x5B6D40B6, "debug": 0xEFB1F152}
SECT_FLAGS = ((1, "W"), (2, "preload"), (4, "X"), (8, "insert"), (0x10, "headRO"), (0x20, "tailRO"))
# Section flag X is set on data and library sections too (census method note), so it cannot define code.
DATA_SECTIONS = (".data", ".rdata", ".XTLID", "$$XTIMAGE", "$$XSIMAGE", ".bss", ".tls", ".data1")


class XbeError(Exception):
    pass


def _cstr(d, off):
    return d[off:d.index(b"\0", off)].decode("latin1", "replace")


def parse(d):
    """The facts of an XBE file's bytes: base, sizes, entry, sections, libraries, kernel thunk slots."""
    if d[:4] != b"XBEH":
        raise XbeError("not an XBE: no XBEH magic")
    base, hsz, isz, _ihsz, ts, cert, nsec, secs = struct.unpack_from("<8I", d, 0x104)
    init_flags, entry_x, tls = struct.unpack_from("<3I", d, 0x124)
    pe_ts, dbg_path = struct.unpack_from("<2I", d, 0x148)
    thunk_x = struct.unpack_from("<I", d, 0x158)[0]
    r = dict(base=base, hdr_size=hsz, image_size=isz, link_ts=ts, init_flags=init_flags, tls=tls, key=None,
             pe_ts=pe_ts)
    for k in ("retail", "debug"):  # the key under which the entry lands inside the image
        e = entry_x ^ ENTRY_KEYS[k]
        if base <= e < base + isz and r["key"] is None:
            r["key"], r["entry"], r["thunk"] = k, e, thunk_x ^ THUNK_KEYS[k]
    if r["key"] is None:
        raise XbeError("entry point is inside the image under neither the retail nor the debug key")
    r["debug_path"] = _cstr(d, dbg_path - base) if base <= dbg_path < base + hsz else None
    co = cert - base
    r["title_id"] = "%08X" % struct.unpack_from("<I", d, co + 8)[0]
    r["title"] = d[co + 12:co + 92].decode("utf-16le", "replace").split("\0")[0]
    r["sections"] = []
    for i in range(nsec):
        fl, va, vs, ra, rs, na = struct.unpack_from("<6I", d, secs - base + 56 * i)
        r["sections"].append(dict(name=_cstr(d, na - base), flags=fl, va=va, vsize=vs, raw=ra, rawsize=rs,
                                  fl_txt="".join(t for b, t in SECT_FLAGS if fl & b)))
    nlib, laddr = struct.unpack_from("<2I", d, 0x160)
    r["libs"] = []
    for i in range(nlib):
        o = laddr - base + 16 * i
        ma, mi, bu, fl = struct.unpack_from("<4H", d, o + 8)
        r["libs"].append(dict(name=d[o:o + 8].rstrip(b"\0").decode("latin1"), ver="%d.%d.%d" % (ma, mi, bu),
                              qfe=fl & 0x1FFF, debug=bool(fl & 0x8000)))
    r["kernel_ordinals"] = []  # one per thunk slot, in slot order: slot k is at thunk + 4k
    to = file_offset(r, r["thunk"])
    while to is not None and to + 4 <= len(d):
        v = struct.unpack_from("<I", d, to)[0]
        if v == 0:
            break
        r["kernel_ordinals"].append(v & 0xFFFF)
        to += 4
    return r


def file_offset(x, va):
    for s in x["sections"]:
        if s["va"] <= va < s["va"] + s["rawsize"]:
            return s["raw"] + va - s["va"]
    return None


def section_of(x, va):
    for s in x["sections"]:
        if s["va"] <= va < s["va"] + s["vsize"]:
            return s
    return None


def image(d, x):
    """The loaded image: image_size bytes from the base, the header first, each section's raw bytes at its address,
    zero elsewhere (as the console's loader leaves it)."""
    img = bytearray(x["image_size"])
    n = min(x["hdr_size"], len(d))
    img[:n] = d[:n]
    for s in x["sections"]:
        o, n = s["va"] - x["base"], min(s["rawsize"], s["vsize"])
        assert 0 <= o and o + n <= len(img), f"section {s['name']} lies outside the image"
        assert s["raw"] + n <= len(d), f"section {s['name']} lies outside the file"
        img[o:o + n] = d[s["raw"]:s["raw"] + n]
    return img
