"""Reference linker maps as library-name sources for libmatch.py: a Sega sample's or another game's link map, with the
program it was linked into when that file is held, read as one more "named workspace".

  map + binary   names, library-object order and code bytes: the binary is read at the map's addresses (load base
                 0x8c010000) and becomes signatures like a named workspace's functions;
  map alone      names and library-object order only (no code bytes: no signature, the order pass may use it).

Formats: the Hitachi linkage editor's map (H SERIES LINKAGE EDITOR: "_name H'8C01AF44 ENT" rows and the module list of
each code section), its symbol file (.FSY: "_name: .equ h'8c01af44"), and a GNU ld map ("0x0c02e080  _name" rows under
".text 0x... 0x... file" lines). A function runs to the next exported name or the end of its module; a static function
inside that span (an sts.l pr,@-r15 or mov.l r14,@-r15 on a 4-byte boundary after an rts and its delay slot) starts an
unnamed function of its own, and each function ends after the delay slot of its last return (its literal pool and the
padding after it are not code), so masked code is cut where the game's catalog cuts it.

A binary is used only when it fits its map: at least FIT_MIN of the map's functions start on a typical first
instruction (NFL 2K's MAIN.BIN, Dec 1999, does not fit its Aug 1999 MAIN.MAP at any load base: names only). Library
or not: a module from a library file (Hitachi "library" lines, a GNU archive member), or an input object named by a
path into a Sega SDK folder (SHINOBI, KATANA, LIB), is library; the program's own objects are not used.

Versions: the binary's library build stamps (tools/symset_sega.stamps: "syHw Ver 1.04 Build:Nov 25 1998") go with the
source; a map without its binary has none.

Nearest existing: tools/symset_sega.read_map - counts a map's names and libraries for the symbol inventory, keeps no
addresses; core/xmatch.Image - a workspace's catalog and binary, which a reference map has neither of.
"""
import pathlib
import re
import struct
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[3] / "tools"))

BASE = 0x8C010000
FIT_MIN = 0.6
FIRST = {0x4F22, 0x2FE6, 0x2FD6, 0x2FC6, 0x2FB6, 0x2FA6, 0x2F96, 0x2F86, 0x7FFC, 0x7FF8, 0x7FF4, 0x7FF0, 0x000B}
SDK_PATH = re.compile(r"\\(SHINOBI|KATANA|NINJA|KAMUI\w*|SDK\w*|LIB)\\", re.I)
HIT_SYM = re.compile(r"^(_\w+)\s+H'([0-9A-Fa-f]{8})\s+ENT\s*$", re.M)
HIT_UNIT = re.compile(r"^\s{10,}(\S+)\s+(\S+)\s*\n\s+H'([0-9A-Fa-f]{8})\s+-\s+H'([0-9A-Fa-f]{8})", re.M)
FSY_SYM = re.compile(r"^(_\w+):\s*\.equ\s+h'([0-9a-fA-F]{8})", re.M)
GNU_TEXT = re.compile(r"^ \.text\s+0x([0-9a-f]{8})\s+0x([0-9a-f]+)\s+(\S.*?)\s*$", re.M)
GNU_SYM = re.compile(r"^ {16}0x([0-9a-f]{8})\s+(_\w+)\s*$")


def cached(a):
    return (a & 0x1FFFFFFF) | 0x80000000


def hitachi(text):
    """-> (names {addr: name}, units [(lo, hi, unit, library?)]) of a Hitachi linkage editor map."""
    sub = text.split("LINKAGE EDITOR LINK MAP LIST", 1)
    head, body = (sub[0], sub[1]) if len(sub) == 2 else ("", text)
    own = {pathlib.PureWindowsPath(p).stem.lower() for p in re.findall(r"^input\s+(\S+)", head, re.M)
           if not SDK_PATH.search(p)}
    units, code = [], False
    for block in re.split(r"\n(?=ATTRIBUTE\s*:)", body):
        code = block.lstrip().startswith("ATTRIBUTE") and "CODE" in block.split("\n", 1)[0]
        if not code:
            continue
        for unit, _mod, lo, hi in HIT_UNIT.findall(block):
            units.append((cached(int(lo, 16)), cached(int(hi, 16)) + 1, unit, unit.rstrip("_").lower() not in own))
    names = {cached(int(a, 16)): n[1:] for n, a in HIT_SYM.findall(body)}
    return names, sorted(units)


def fsy(text):
    """Names of a Hitachi symbol file; no modules (every name counts as library: the file says no more)."""
    return {cached(int(a, 16)): n[1:] for n, a in FSY_SYM.findall(text)}, []


def gnu(text):
    names, units, cur = {}, [], None
    for line in text.splitlines():
        m = GNU_TEXT.match(line)
        if m:
            lo, size, f = int(m.group(1), 16), int(m.group(2), 16), m.group(3)
            lib = bool(re.search(r"\.a\(", f) or SDK_PATH.search(f) or re.search(r"[\\/]lib[\\/]", f, re.I))
            cur = (cached(lo), cached(lo) + size, f, lib)
            if size:
                units.append(cur)
            continue
        m = GNU_SYM.match(line)
        if m and cur and cur[0] <= cached(int(m.group(1), 16)) < cur[1]:
            names[cached(int(m.group(1), 16))] = m.group(2)[1:]
    return names, sorted(units)


class RefImage:
    """A reference map (and its binary) in xmatch.Image's shape: functions {hex: {"addr", "bytes"}}, u16/u32/in_image,
    plus names {hex: name} (library names only) and order [(hex, name or None)] of its library functions."""

    def __init__(self, map_path, binary=None, base=BASE):
        self.ws, self.path = None, pathlib.Path(map_path)
        text = self.path.read_text(encoding="latin-1")
        if self.path.suffix.lower() == ".fsy":
            names, units = fsy(text)
            self.kind = "Hitachi symbol file"
        elif "H SERIES LINKAGE EDITOR" in text[:3000]:
            names, units = hitachi(text)
            self.kind = "Hitachi linkage editor map"
        else:
            names, units = gnu(text)
            self.kind = "GNU ld map"
        self.base, self.data, self.fit, self.versions = base, b"", 0.0, {}
        if binary and pathlib.Path(binary).is_file():
            self.data = pathlib.Path(binary).read_bytes()
            starts = [a for a in names if self.in_image(a)]
            self.fit = sum(self.u16(a) in FIRST for a in starts) / max(1, len(starts))
            if self.fit < FIT_MIN:
                self.data = b""
            else:
                import symset_sega
                self.versions = {k: v[-1][0] for k, v in symset_sega.stamps(self.data).items()}
        self.functions, self.names, self.order = {}, {}, []
        lib = lambda a: not units or any(lo <= a < hi and is_lib for lo, hi, _, is_lib in units)
        ends = sorted({*names, *(hi for _, hi, _, _ in units)})
        for a in sorted(names):
            if not lib(a):
                continue
            hi = next((e for e in ends if e > a), a + 2)
            hi = min(hi, next((u_hi for lo, u_hi, _, _ in units if lo <= a < u_hi), hi))
            for lo, top, name in self._split(a, hi, names[a]):
                self.functions[f"{lo:08x}"] = {"addr": f"{lo:08x}", "bytes": top - lo}
                if name:
                    self.names[f"{lo:08x}"] = name
                self.order.append((f"{lo:08x}", name))

    def _split(self, lo, hi, name):
        """[(lo, hi, name or None)]: the span cut at static functions (see the module docstring)."""
        if not self.data or not self.in_image(lo, hi - lo):
            return [(lo, hi, name)]
        cuts, rts = [lo], None
        for pc in range(lo, hi, 2):
            w = self.u16(pc)
            if w == 0x000B:
                rts = pc
            elif rts is not None and pc >= rts + 4 and pc % 4 == 0 and w in (0x4F22, 0x2FE6) and pc != cuts[-1]:
                cuts.append(pc)
                rts = None
        cuts.append(hi)
        return [(a, self._end(a, b), name if i == 0 else None) for i, (a, b) in enumerate(zip(cuts, cuts[1:]))]

    def _end(self, lo, hi):
        """Where the code of a span ends, as a game's catalog counts it: after the delay slot of the first rts, jmp or
        bra out of the span that no forward branch passes (the literal pool and padding after it are not code)."""
        far = lo
        for pc in range(lo, hi - 2, 2):
            w = self.u16(pc)
            if w >> 12 == 0xA:
                d = w & 0xFFF
                t = pc + 4 + 2 * (d - 0x1000 if d & 0x800 else d)
                if not lo <= t < hi and far <= pc + 2:
                    return pc + 4
                far = max(far, t)
            elif w >> 8 in (0x89, 0x8B, 0x8D, 0x8F):
                far = max(far, pc + 4 + 2 * ((w & 0xFF) - 0x100 if w & 0x80 else w & 0xFF))
            elif (w == 0x000B or w & 0xF0FF == 0x402B) and far <= pc + 2:
                return pc + 4
        return hi

    def u16(self, a):
        return struct.unpack_from("<H", self.data, a - self.base)[0]

    def u32(self, a):
        return struct.unpack_from("<I", self.data, a - self.base)[0]

    def in_image(self, a, n=2):
        return self.base <= a and a + n <= self.base + len(self.data)

    def is_game(self, addr):
        return False

    def in_scope(self, addr):
        return False


def label(map_path):
    p = pathlib.Path(map_path)
    return f"ref:{p.parent.name}/{p.name}"


def find(folder, depth=5):
    """[(map, binary or None)] of the link maps and symbol files under folder: a binary of the same stem beside a map
    (MAIN.MAP and MAIN.BIN, 0VMSUTIL.MAP and 0VMSUTIL.BIN)."""
    out, root = [], pathlib.Path(folder)
    if root.is_file():
        cands = [root]
    else:
        cands = [p for d in range(1, depth + 1) for p in root.glob("/".join(["*"] * d))
                 if p.is_file() and p.suffix.lower() in (".map", ".fsy")]
    for p in sorted(cands):
        try:
            head = p.read_bytes()[:3000].decode("latin-1")
        except OSError:
            continue
        if p.suffix.lower() == ".fsy" or "H SERIES LINKAGE EDITOR" in head or "Archive member included" in head:
            bins = [b for b in p.parent.glob(p.stem + ".*") if b.suffix.lower() == ".bin"]
            out.append((p, bins[0] if bins else None))
    return out
