r"""Windows CE programs on a Dreamcast disc: the SH-4 PE files (.EXE, .DLL) a Windows CE game keeps its code in, read
from the PE format alone, and made into images the kit's workspaces take like any Dreamcast program.

  python wince_pe.py survey IMAGE.gdi|.cue      every SH-4 PE on the disc: game or Microsoft's, and why
  python wince_pe.py image IMAGE PATH OUT.bin   the loaded image of one PE (plus OUT.json: names, imports, layout)

A Windows CE game's disc boots 0WINCEOS.BIN, Microsoft's Windows CE kernel image; the game is one or more PE programs
the kernel loads from the disc. Which PEs are the game's (game_side): every SH-4 PE that is not Microsoft's, where a PE
is Microsoft's when its own headers say so (system_reason), checked in this order:
  1. it is not SH-4 (machine 0x1a6): a desktop tool (Urban Chaos's x86 SLEEP.EXE);
  2. it imports nothing and is linked into the kernel's segment (image base 0x80000000 and up): a kernel image
     (Urban Chaos's NK.EXE, NKNODBG.EXE, NKSCIFKD.EXE); every user program imports COREDLL;
  3. its CodeView record names a Platform Builder build tree (...\public\X\...\target\..., ...\platform\X\target\
     or \tools\...), or its image version is set (Platform Builder stamps 49.0, 69.0, 137.0; the games' own linker
     leaves 0.0): Microsoft's Dreamcast runtime and drivers (DDRAW, DSOUND, MAPLEDEV, Sega Rally 2's own COREDLL ...);
  4. it imports WDMLIB.dll, the Dreamcast Windows CE driver library: a device driver (SEG_ROCK.DLL, on six discs);
  5. it is built by linker 5.x without the Rich header and imports only COREDLL/toolhelp: Platform Builder's remote
     tools (Urban Chaos's CEMGRC, CESPYCLI, ...). Every game PE of the eight Windows CE discs carries a Rich header;
  6. it has no .pdata rows: no code (Next Tetris's DCDATA.DLL, resources only).
Where the file sits on the disc does not count (Armada keeps ARMADA.EXE in WINCE/ beside Microsoft's DLLs), nor its
size (Sega Rally 2's largest PE is a MIDI tool, its game RALLY2.EXE).

The loaded image (load): sections at their RVAs, zero-filled to SizeOfImage, then a stub area: one 4-byte function
(rts; nop) per imported function, and every import address table slot holding its stub's address, as Windows CE's
loader leaves the slots bound. A call through a slot is then a call to a named function outside the program
(COREDLL_CreateFileW, COREDLL_ord_1094), which the judge mocks like any callee and a boot stage can serve later.
Where it loads: the judge's guest RAM is 0x8c010000..0x8d000000 (target.json memory).
  - A PE with base relocations (the DLLs) is rebased to 0x8c010000 by its own .reloc table: an ordinary workspace.
  - A PE without them (the EXEs: linked at 0x00010000, relocations stripped) must sit at its image base. Its
    workspace sets project.json "ce_user_window": the judge, oracle and translator then see the Windows CE process
    window 0x00010000..0x00ffffff as main RAM (address | 0x8c000000), as they see the P0 mirror 0x0c.... The image file
    still loads at 0x8c010000, so the bytes of VA 0x10000+x are at 0x8c010000+x.
Function starts (starts): the .pdata table (Windows CE SH-4 PEs carry one entry per function: start, length in 16-bit
instructions), the export table and the entry point, as (address, name) rows for the census's symbol seeds.

Nearest existing: dc_programs.py - finds a raw program's load address from its pointers and reads GNU/.sym symbol
files; a PE carries its own layout, imports and function table, which it does not read; tools/symset_ms.py reads
Microsoft PDBs and .lib files for names, not PE images.
"""
import json
import pathlib
import re
import struct
import sys

SH4, RAM_LOAD, WINDOW_LO, WINDOW_HI, SCRATCH = 0x1A6, 0x8C010000, 0x00010000, 0x01000000, 0x8CC00000
RELOCS_STRIPPED, IS_DLL, EXEC = 0x0001, 0x2000, 0x20000000
STUB = b"\x0b\x00\x09\x00"  # rts; nop
# At the image file's first byte (0x8c010000, where the census starts its "entry"): mov.l @(4,pc),r0; jmp @r0; nop; nop;
# .long entry point. The first 12 bytes of the DOS stub, which nothing of the program reads, give way to it.
TRAMPOLINE = b"\x01\xd0\x2b\x40\x09\x00\x09\x00"
PB_TREE = re.compile(r"\\(public|platform)\\[^\\]+\\(.+\\)?(target|tools)\\", re.I)


def u16(b, o):
    return struct.unpack_from("<H", b, o)[0]


def u32(b, o):
    return struct.unpack_from("<I", b, o)[0]


def is_pe(head):
    """True when the first bytes (0x200 are enough for these files) are a PE file's."""
    if head[:2] != b"MZ" or len(head) < 0x40:
        return False
    p = u32(head, 0x3C)
    return p + 6 <= len(head) and head[p:p + 4] == b"PE\0\0"


class PE:
    """The headers, sections and directories of one PE file (32-bit, any machine)."""

    def __init__(self, data, name=""):
        assert is_pe(data[:0x400]), f"{name}: not a PE file"
        self.data, self.name, p = data, name, u32(data, 0x3C)
        self.machine, nsec, self.stamp = u16(data, p + 4), u16(data, p + 6), u32(data, p + 8)
        optsz, self.chars, o = u16(data, p + 20), u16(data, p + 22), p + 24
        self.linker = (data[o + 2], data[o + 3])
        self.entry, self.base, self.size = u32(data, o + 16), u32(data, o + 28), u32(data, o + 56)
        self.image_version = (u16(data, o + 44), u16(data, o + 46))
        self.dirs = [struct.unpack_from("<II", data, o + 96 + 8 * i) for i in range(min(u32(data, o + 92), 16))]
        self.headers = u32(data, o + 60)
        so, self.sections = o + optsz, []
        for i in range(nsec):
            s = so + 40 * i
            vs, va, rs, rp = struct.unpack_from("<IIII", data, s + 8)
            self.sections.append((data[s:s + 8].rstrip(b"\0").decode("latin1"), va, vs, rp, rs, u32(data, s + 36)))
        self.rich = b"Rich" in data[0x40:p]

    def dir(self, i):
        return self.dirs[i] if i < len(self.dirs) else (0, 0)

    def off(self, rva):
        """File offset of an RVA, or None when it is not in the file (bss or past the end)."""
        for _, va, vs, rp, rs, _ in self.sections:
            if va <= rva < va + max(vs, rs):
                return rp + rva - va if rva - va < rs else None
        return rva if rva < self.headers else None

    def cstr(self, rva):
        o = self.off(rva)
        return self.data[o:self.data.index(b"\0", o)].decode("latin1") if o is not None else f"?{rva:x}"

    def imports(self):
        """[(dll, [(IAT slot RVA, name or None, ordinal or None)])]."""
        out, o = [], self.off(self.dir(1)[0]) if self.dir(1)[0] else None
        while o is not None and o + 20 <= len(self.data):
            ilt, _, _, name, iat = struct.unpack_from("<IIIII", self.data, o)
            if not name:
                break
            fns, k = [], 0
            while True:
                t = self.off((ilt or iat) + 4 * k)
                v = u32(self.data, t) if t is not None else 0
                if not v:
                    break
                fns.append((iat + 4 * k, None, v & 0xFFFF) if v & 0x80000000 else (iat + 4 * k, self.cstr(v + 2), None))
                k += 1
            out.append((self.cstr(name), fns))
            o += 20
        return out

    def exports(self):
        """[(RVA, name)]; an export without a name is 'ord_N'."""
        if not self.dir(0)[0]:
            return []
        e = self.off(self.dir(0)[0])
        _, _, _, _, _, ordbase, nfun, nnames, afun, anames, aords = struct.unpack_from("<IIHHIIIIIII", self.data, e)
        named = {u16(self.data, self.off(aords) + 2 * i): self.cstr(u32(self.data, self.off(anames) + 4 * i))
                 for i in range(nnames)}
        rvas = [u32(self.data, self.off(afun) + 4 * i) for i in range(nfun)]
        return [(r, named.get(i, f"ord_{ordbase + i}")) for i, r in enumerate(rvas) if r]

    def pdata(self):
        """[(function start RVA, length in bytes)] from the .pdata table (Windows CE SH: start VA, then PrologLen:8,
        FuncLen:22 in 16-bit instructions, ThirtyTwoBit:1, ExceptionFlag:1)."""
        rva, size = self.dir(3)
        o = self.off(rva) if rva else None
        if o is None:
            return []
        out = []
        for i in range(size // 8):
            start, bits = struct.unpack_from("<II", self.data, o + 8 * i)
            out.append((start - self.base, ((bits >> 8) & 0x3FFFFF) * (4 if bits >> 30 & 1 else 2)))
        return out

    def relocs(self):
        """[(RVA, type)] of the .reloc table's fixups (type 0, padding, left out)."""
        rva, size = self.dir(5)
        o, end, out = self.off(rva) if rva else None, (self.off(rva) or 0) + size, []
        while o is not None and o + 8 <= end:
            page, blk = struct.unpack_from("<II", self.data, o)
            if blk < 8:
                break
            out += [(page + (w & 0xFFF), w >> 12) for w in struct.unpack_from(f"<{(blk - 8) // 2}H", self.data, o + 8)
                    if w >> 12]
            o += blk
        return out

    def pdb(self):
        """The CodeView record's PDB path, or ''."""
        m = re.search(rb"(?:RSDS.{20}|NB10.{12})([\x20-\x7e]{4,}?\.pdb)\0", self.data, re.S)
        return m.group(1).decode("latin1") if m else ""


def system_reason(pe):
    """Why a PE is Microsoft's own (the module docstring's rules 1-6), or None for a game program."""
    if pe.machine != SH4:
        return f"not an SH-4 program (machine {pe.machine:#x})"
    imports = pe.imports()
    if not imports and pe.base >= 0x80000000:
        return f"the Windows CE kernel (no imports, linked at {pe.base:08x} in the kernel segment)"
    pdb = pe.pdb()
    if PB_TREE.search(pdb):
        return f"a Platform Builder build ({pdb})"
    if pe.image_version != (0, 0):
        return f"a Platform Builder build (image version {pe.image_version[0]}.{pe.image_version[1]})"
    dlls = {d.lower() for d, _ in imports}
    if "wdmlib.dll" in dlls and (pe.chars & 0x2000):  # IMAGE_FILE_DLL: device drivers are DLLs (SEG_ROCK.DLL), not game EXEs (WCETOMB4.EXE)
        return "a device driver (imports WDMLIB.dll, the Windows CE driver library)"
    if not pe.rich and pe.linker[0] < 6 and (dlls <= {"coredll.dll", "toolhelp.dll"}):
        return f"a Platform Builder remote tool (linker {pe.linker[0]}.{pe.linker[1]}, no Rich header)"
    if not pe.pdata():
        return "no code (no .pdata rows: resources or data only)"
    return None


def load(pe):
    """(image bytes, info): the PE as Windows CE's loader leaves it, at the address the judge can run it (module
    docstring). info: load VA, image base, file load address, ce_user_window, sections, imports, starts."""
    rebase = bool(pe.relocs()) and not pe.chars & RELOCS_STRIPPED
    va = RAM_LOAD if rebase else pe.base
    if not rebase:
        assert WINDOW_LO <= pe.base and pe.base + pe.size < WINDOW_HI, \
            f"{pe.name}: no relocations and image base {pe.base:08x} is outside the process window"
    pad = 0 if rebase else pe.base - WINDOW_LO  # the image file always starts at 0x8c010000 (= window 0x10000)
    img = bytearray(pe.size)
    img[:pe.headers] = pe.data[:pe.headers]
    for _, sva, vs, rp, rs, _ in pe.sections:
        n = min(rs, vs or rs, len(pe.data) - rp)
        img[sva:sva + n] = pe.data[rp:rp + n]
    delta = (va - pe.base) & 0xFFFFFFFF
    if rebase and delta:
        for r, t in pe.relocs():
            assert t == 3, f"{pe.name}: relocation type {t} at {r:x} (only HIGHLOW is expected on SH-4)"
            struct.pack_into("<I", img, r, (u32(img, r) + delta) & 0xFFFFFFFF)
    stub_rva, stubs, slots = (pe.size + 15) & ~15, [], []
    for dll, fns in pe.imports():
        lib = re.sub(r"\.dll$", "", dll, flags=re.I).upper()
        for slot, name, ordinal in fns:
            s = stub_rva + 4 * len(stubs)
            stubs.append((va + s, f"{lib}_{name}" if name else f"{lib}_ord_{ordinal}"))
            slots.append((va + slot, va + s, dll, name or f"ord_{ordinal}"))
            struct.pack_into("<I", img, slot, va + s)
    fold = (lambda a: a) if rebase else (lambda a: a | 0x8C000000)
    img = bytearray(bytes(pad) + bytes(img[:stub_rva].ljust(stub_rva, b"\0")) + STUB * len(stubs))
    img[:12] = TRAMPOLINE + struct.pack("<I", fold(va + pe.entry))  # over the DOS stub; e_lfanew (0x3c) stays
    assert RAM_LOAD + len(img) <= SCRATCH, f"{pe.name}: {len(img):#x} bytes do not fit below the judge's scratch"
    starts = {va + r: f"{pe.name.split('/')[-1].split('.')[0]}_{va + r:08x}" for r, _ in pe.pdata()}
    starts.update({va + r: n for r, n in pe.exports()})
    starts[va + pe.entry] = starts.get(va + pe.entry) or "entry"
    code = [(fold(va + s[1]), fold(va + s[1] + max(s[2], 1))) for s in pe.sections if s[5] & EXEC]
    info = {"disc_path": pe.name, "image_base": f"{pe.base:08x}", "load_va": f"{va:08x}", "rebased": rebase,
            "ce_user_window": not rebase, "entry": f"{fold(va + pe.entry):08x}", "size": len(img),
            "code": [[f"{a:08x}", f"{b:08x}"] for a, b in code],
            "sections": [[n, f"{fold(va + s):08x}", f"{v:x}"] for n, s, v, _, _, _ in pe.sections],
            "starts": [[f"{fold(a):08x}", n] for a, n in sorted(starts.items())],
            "stubs": [[f"{fold(a):08x}", n] for a, n in stubs],
            "imports": [[f"{fold(a):08x}", f"{fold(b):08x}", d, n] for a, b, d, n in slots],
            "pdata": len(pe.pdata()), "relocs": len(pe.relocs()) if rebase else 0}
    return bytes(img), info


def main_program(entries):
    """The survey entry whose workspace is the game's main one (<project>/decomp): the game EXE with the most .pdata
    functions, else the game PE with the most. Only a label for the workspace: every game PE is loaded."""
    game = [e for e in entries if e["kind"] == "program"]
    return max(game, key=lambda e: (not e["dll"], e["functions"], e["path"])) if game else None


def write_workspace(ws, pe):
    """ws/disc/<NAME>.img (the loaded image), pe.json (load's info) and symbol_names.tsv (function starts and import
    stubs, for tools/symbol_seeds.py). Returns (binary path relative to ws, image bytes, project.json fields)."""
    img, info = load(pe)
    d, stem = pathlib.Path(ws) / "disc", re.sub(r"[^A-Za-z0-9_-]", "_", pe.name.split("/")[-1].rsplit(".", 1)[0])
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{stem}.img").write_bytes(img)
    (d / "pe.json").write_text(json.dumps(info, indent=1) + "\n", encoding="utf-8", newline="\n")
    rows = info["starts"] + info["stubs"]
    (d / "symbol_names.tsv").write_text("".join(f"{a}\t{n}\n" for a, n in rows), encoding="utf-8", newline="\n")
    fields = {"game_ranges": info["code"], "game_end": f"{RAM_LOAD + len(img):08x}",
              "pe": {k: v for k, v in info.items() if not isinstance(v, list)},
              "symbol_set": {"from": f"{pe.name}: .pdata, exports, entry, import stubs", "symbols": len(rows),
                             "test": "the program's own function table", "names": "disc/symbol_names.tsv"}}
    if info["ce_user_window"]:
        fields["ce_user_window"] = True
    return f"disc/{stem}.img", img, fields


def setup_cfg(disc, ws, name, common_fields):
    """tools/game_setup.py setup's project.json for a Windows CE disc: the main game program's workspace."""
    files = disc.walk()
    main = main_program(survey(disc, files))
    if main is None:
        raise SystemExit("a Windows CE disc with no game program (wince_pe.py survey IMAGE says why each PE is Microsoft's)")
    lba, size = next((lba, s) for p, lba, s in files if p == main["path"])
    rel, img, fields = write_workspace(ws, PE(disc.read(lba, size), main["path"]))
    cfg = {**common_fields("dreamcast_sh4", name, rel, img), **fields}
    cfg["program"] = {"disc_path": main["path"], "load_address": f"{RAM_LOAD:08x}", "kind": "boot", "form": "P1",
                      "evidence": f"PE headers: image base {main['image_base']}"}
    print(f"{ws}: {main['path']} ({size} bytes), a Windows CE program, image {rel} ({len(img)} bytes)")
    return cfg


def survey(disc, files):
    """[entry] for every PE file on the disc: path, size, kind ("program": the game's; "system": Microsoft's), why,
    machine, image base, functions (.pdata rows), imports (DLL names), names (other PEs on the disc it names)."""
    out, pes = [], {}
    for p, lba, size in files:
        if size >= 0x200 and is_pe(disc.read(lba, 0x400)):
            pes[p] = PE(disc.read(lba, size), p)
    names = {p.split("/")[-1].lower(): p for p in pes}
    for p, pe in pes.items():
        why = system_reason(pe)
        text = pe.data.lower()
        named = sorted(q for n, q in names.items() if q != p and (n.encode() in text or n.encode("utf-16le") in text))
        out.append({"path": p, "size": len(pe.data), "kind": "system" if why else "program", "why": why or "",
                    "machine": f"{pe.machine:#x}", "dll": bool(pe.chars & IS_DLL), "image_base": f"{pe.base:08x}",
                    "relocs": bool(pe.dir(5)[1]) and not pe.chars & RELOCS_STRIPPED, "functions": len(pe.pdata()),
                    "imports": [d for d, _ in pe.imports()], "names": named})
    return out


def main(argv):
    sys.path.insert(0, str(pathlib.Path(__file__).parent))
    import gdrom
    if len(argv) == 3 and argv[1] == "survey":
        d = gdrom.Disc(argv[2])
        for e in sorted(survey(d, d.walk()), key=lambda e: (e["kind"], e["path"])):
            print(f"{e['kind']:7} {e['path']:24} {e['size']:>9,} fn {e['functions']:5} base {e['image_base']} "
                  f"{'reloc' if e['relocs'] else 'fixed'} {e['why']}")
        return 0
    if len(argv) == 5 and argv[1] == "image":
        d = gdrom.Disc(argv[2])
        lba, size = next((lba, s) for p, lba, s in d.walk() if p == argv[3])
        img, info = load(PE(d.read(lba, size), argv[3]))
        pathlib.Path(argv[4]).write_bytes(img)
        pathlib.Path(argv[4]).with_suffix(".json").write_text(json.dumps(info, indent=1) + "\n", encoding="utf-8")
        print(f"{argv[3]}: {len(img):,} bytes at {info['load_va']}, {len(info['starts'])} starts, "
              f"{len(info['stubs'])} import stubs, ce_user_window {info['ce_user_window']}")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
