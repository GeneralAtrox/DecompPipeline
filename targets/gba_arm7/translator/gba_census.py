"""Census of a flat GBA ROM (.gba, mapped at 0x08000000): parses the cartridge header (title, game code, maker,
version, header checksum, the ARM branch at 0x08000000) and discovers functions by walking code from the entry:
ARM and Thumb, BL targets, constant BX targets (bit 0 picks Thumb, `ldr rN, =fn; bx rN`, `_call_via_rN` veneers),
`mov lr, pc; bx rN` calls (a BL into the function's own body is agbcc's long branch, not a call), and jump tables
behind `mov pc, rN` / `ldr pc` (the agbcc switch shape: the table address in a register as a literal, entries just
past the jump or its literal pool), `adr lr, ret; bx rN` return points and `bx pc`. gba_indirect
adds code pointers stored as data and ROM code copied to IWRAM/EWRAM (walked at its RAM address); targets still
outside mapped memory are reported, not walked.

    py -3.12 gba_census.py GAME.gba [--entry 0x080000C0 ...] [--json out.json]

Nearest existing: targets/xbox_x86/tools/census_starts.py - an x86 XBE function census; another instruction set and
container, no interworking.
"""
import argparse
import json
import sys
from collections import deque

from arm_decode import decode_arm
from gba_indirect import pointer_entries, literal_entries, copies, map_copy, wanted_ram
from insn import ADD, MOV, PC, LR, AL, ROM_BASE, M32, writes_pc, is_return, is_call_pair
from thumb_decode import decode_thumb

TABLE_MAX = 512
TABLE_SPAN = 0x10000
TABLE_POOL = 0x400                                     # a Thumb literal load reaches 1 KiB past the jump


def header(rom):
    """The cartridge header's fields and whether its checksum byte matches."""
    if len(rom) < 0xC0:
        raise ValueError("not a GBA ROM: shorter than its 192-byte header")
    chk = (-sum(rom[0xA0:0xBD]) - 0x19) & 0xFF
    first = decode_arm(int.from_bytes(rom[0:4], "little"), ROM_BASE)
    return {"title": rom[0xA0:0xAC].rstrip(b"\0").decode("ascii", "replace"),
            "game_code": rom[0xAC:0xB0].decode("ascii", "replace"),
            "maker": rom[0xB0:0xB2].decode("ascii", "replace"),
            "fixed_96": rom[0xB2] == 0x96, "unit": rom[0xB3], "version": rom[0xBC],
            "checksum_ok": rom[0xBD] == chk,
            "entry": first.target if first.kind == "b" and not first.link else None,
            "size": len(rom)}


class Census:
    def __init__(self, rom, base=ROM_BASE):
        self.rom, self.base = bytes(rom), base
        self.cache = {}
        self.segments = []                             # (RAM address, ROM offset, size): code copied to RAM
        self.long = set()                              # (function, BL key): a long branch inside the function

    def in_rom(self, a, n=2):
        return 0 <= a - self.base <= len(self.rom) - n

    def add_segment(self, addr, off, size):
        if not any(s[0] <= addr < s[0] + s[2] for s in self.segments):
            self.segments.append((addr, off, size))
            self.cache = {}

    def offset(self, a, n=2):
        """The ROM offset holding the n bytes at guest address a (ROM or a RAM copy of ROM), or None."""
        if self.in_rom(a, n):
            return a - self.base
        for addr, off, size in self.segments:
            if 0 <= a - addr <= size - n:
                return off + a - addr
        return None

    def mapped(self, a, n=2):
        return self.offset(a, n) is not None

    def word(self, a, n=4):
        o = self.offset(a, n)
        return int.from_bytes(self.rom[o:o + n], "little")

    def decode(self, a, thumb):
        key = (a, thumb)
        if key not in self.cache:
            if not self.mapped(a, 2 if thumb else 4):
                return None
            if thumb:
                nxt = self.word(a + 2, 2) if self.mapped(a + 2, 2) else None
                self.cache[key] = decode_thumb(self.word(a, 2), a, nxt)
            else:
                self.cache[key] = decode_arm(self.word(a), a)
        return self.cache[key]

    @staticmethod
    def code_key(v):
        """The function a code pointer names: bit 0 set is Thumb."""
        return (v & ~1 & M32, True) if v & 1 else (v & ~3 & M32, False)

    def pooled(self, i, v):
        """True when v is a table placed just past the literal pool that follows jump i: the pool's last word names
        it (agbcc emits the pool, then the switch table, when the pool sits between the jump and the table)."""
        return i.addr < v <= i.addr + TABLE_POOL and self.mapped(v - 4, 4) and self.word(v - 4) == v

    def table(self, i, consts):
        """The entries of the jump table behind indirect jump i, or []."""
        starts = sorted(v for v in consts.values() if not v & 3 and (i.addr < v <= i.addr + 64 or self.pooled(i, v)))
        if i.kind == "mem" and i.rn == PC and i.up and i.op2[0] == "reg":
            starts = [i.pc]                            # ldr pc, [pc, rN, lsl #2]: the table is at pc + 8
        a = starts[0] if starts else (i.addr + i.size + 3) & ~3
        out = []
        while len(out) < TABLE_MAX and self.mapped(a, 4):
            w = self.word(a)
            t = w & ~1 if i.thumb else w
            d = self.decode(t, i.thumb) if self.mapped(t) and abs(t - i.addr) < TABLE_SPAN else None
            if d is None or d.kind == "undef" or (not i.thumb and t & 3):
                break
            out.append(t)
            a += 4
        return out

    def track(self, i, consts):
        """Registers holding a known constant along a straight run: literal loads, ADR, register copies."""
        if i.kind == "mem" and i.load and i.rn == PC and i.op2[0] == "imm" and i.pre and not i.wb and i.width == 4:
            a = i.pc + i.op2[1] if i.up else i.pc - i.op2[1]
            if self.mapped(a, 4) and not a & 3:
                consts[i.rd] = self.word(a)
                return
        if i.kind == "dp" and i.cond == AL and i.op == ADD and i.rn == PC and i.op2[0] == "imm":
            consts[i.rd] = (i.pc + i.op2[1]) & M32
            return
        if i.kind == "dp" and i.cond == AL and i.op == MOV and i.op2[0] == "reg" and i.op2[2:] == (0, 0):
            if i.op2[1] in consts:
                consts[i.rd] = consts[i.op2[1]]
                return
        for r in (i.rd, i.rn) if i.kind in ("dp", "mem", "mul", "mull", "swp", "mrs") else ():
            consts.pop(r, None)
        if i.kind == "block" and i.load:
            for r in range(16):
                if i.rlist >> r & 1:
                    consts.pop(r, None)

    def walk(self, entry, inner=None):
        """Every instruction reachable from entry inside one function, the functions it calls, its jump tables. A BL
        whose target the walk reaches in the function's own body (inner) is a long branch: a second walk follows it
        as a jump and drops the code that only its never-taken return would reach."""
        thumb = entry[1]
        seen, calls, tables, work = {}, set(), {}, [entry[0]]
        while work:
            a, consts, prev = work.pop(), {}, None
            while a not in seen:
                i = self.decode(a, thumb)
                if i is None:
                    break
                seen[a] = i
                if i.kind == "b" and i.link and inner and i.tthumb == thumb and i.target in inner:
                    self.long.add((entry, i.key))
                    work.append(i.target)
                    break
                if i.kind == "b" and i.link:
                    calls.add((i.target, i.tthumb))
                    veneer = self.decode(i.target, i.tthumb)
                    if veneer is not None and veneer.kind == "bx" and veneer.rm in consts:
                        calls.add(self.code_key(consts[veneer.rm]))
                    consts = {}
                elif i.kind == "b":
                    work.append(i.target)
                    if i.cond == AL:
                        break
                elif writes_pc(i) and i.kind != "undef":
                    if i.kind == "bx" and i.rm in consts:
                        calls.add(self.code_key(consts[i.rm]))
                    if i.kind == "bx" and i.rm == PC:      # bx pc: the ARM code that follows
                        calls.add((i.pc & ~3, False))
                    if LR in consts and not is_return(i) and self.mapped(consts[LR]):
                        calls.add((consts[LR] & ~(1 if thumb else 3), thumb))   # adr lr, ret; bx rN
                    if is_call_pair(prev, i):
                        consts = {}
                    elif not is_return(i) and i.kind != "bx":     # bx rN (after pop {rN}) is a return, not a switch
                        targets = self.table(i, consts)
                        if targets:
                            tables[i.key] = targets
                            work.extend(targets)
                        if i.cond == AL:
                            break
                    elif i.cond == AL:
                        break
                elif i.kind == "undef":
                    break
                else:
                    self.track(i, consts)
                prev, a = i, a + i.size
        if inner is None:
            inner = self.long_branches(entry, seen)
            if inner:
                return self.walk(entry, frozenset(inner))
        return [seen[a] for a in sorted(seen)], calls, tables

    def long_branches(self, entry, seen):
        """Targets of BLs into the function's own body that are branches, not calls: the function saved lr on entry
        (`push {.., lr}`) and never returns through lr itself, and the target is not a `bx rN` veneer (a
        hand-written routine calling a local subroutine keeps lr live)."""
        thumb = entry[1]
        first = seen.get(entry[0])
        if first is None or first.kind != "block" or first.load or first.rn != 13 or not first.rlist >> LR & 1:
            return set()
        if any(i.kind == "bx" and i.rm == LR or i.kind == "dp" and i.rd == PC and i.op2[:2] == ("reg", LR)
               for i in seen.values()):
            return set()
        return {i.target for i in seen.values() if i.kind == "b" and i.link and i.tthumb == thumb
                and i.target in seen and i.target != entry[0] and seen[i.target].kind != "bx"}

    def discover(self, entries, indirect=True):
        """{function key: [Insn]}, {insn key: [jump-table targets]}, sorted targets outside the ROM. With indirect,
        code pointers stored as data and ROM code copied to RAM (gba_indirect) are entries too."""
        funcs, tables, external = {}, {}, set()
        pending = deque(entries)
        self.pointed = set()
        if indirect:
            self.pointed = pointer_entries(self)
            pending.extend(sorted(self.pointed))
        copied = set()
        while pending:
            while pending:
                key = pending.popleft()
                if key in funcs:
                    continue
                if not self.mapped(key[0], 2 if key[1] else 4):
                    external.add(key)
                    continue
                insns, calls, tabs = self.walk(key)
                funcs[key] = insns
                tables.update(tabs)
                pending.extend(c for c in calls if c not in funcs)
            if not indirect:
                break
            lits = literal_entries(self, funcs)
            self.pointed |= lits
            pending.extend(sorted(lits))
            wanted = wanted_ram(self, funcs, external)
            for k in sorted(funcs):
                for cp in copies(self, funcs[k], wanted):
                    if cp not in copied:
                        copied.add(cp)
                        pending.append(map_copy(self, *cp))
            for key in sorted(external):
                if self.mapped(key[0], 2 if key[1] else 4):
                    external.discard(key)
                    pending.append(key)
        self.copies = sorted(c[:3] for c in copied)
        return funcs, tables, sorted(external)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("rom")
    ap.add_argument("--entry", action="append", default=[], help="extra entry (bit 0 set: Thumb)")
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    rom = open(a.rom, "rb").read()
    hd = header(rom)
    entries = [Census.code_key(int(e, 0)) for e in a.entry] or [(hd["entry"], False)]
    funcs, tables, ext = Census(rom).discover(entries)
    thumb = sum(1 for k in funcs if k[1])
    n = sum(len(v) for v in funcs.values())
    print("%s [%s] checksum %s: %d functions (%d Thumb, %d ARM), %d instructions, %d jump tables, %d outside ROM"
          % (hd["title"], hd["game_code"], "ok" if hd["checksum_ok"] else "BAD", len(funcs), thumb,
             len(funcs) - thumb, n, len(tables), len(ext)))
    if a.json:
        rep = {"header": hd, "functions": ["%08X%s" % (k[0], "t" if k[1] else "a") for k in sorted(funcs)],
               "outside_rom": ["%08X%s" % (k[0], "t" if k[1] else "a") for k in ext]}
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump(rep, f, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
