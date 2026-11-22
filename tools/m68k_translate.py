#!/usr/bin/env python3
"""Translates the executed code of a 68000 program (a Saturn game's sound driver in sound RAM) to C blocks for the Saturn
kit's 68000 (port/saturn/sat_m68k.c): one C function per block of straight-line code, doing exactly what the interpreter
does for those instructions (the same order of bus reads and writes, the same flags and the same clocks). The
interpreter runs everything the table does not cover, and an instruction the translator does not write out itself is
handed to the interpreter's own code (m68k_exec) inside the block.

A block runs only while its code words in sound RAM are the ones it was translated from (checked at entry), and it
returns to the run loop wherever the interpreter could have done something else: before an instruction once the run's
clocks are spent (the run loop's own test), after a write that changed the interrupt lines or hit the block's own code,
after a jump, and after an instruction that may change the status register's mask or stop the CPU.

Input: one or more recordings of a replay (env DP_M68K_PCS=PREFIX on the kit: PREFIX.pcs, one byte per sound RAM word,
1 executed, 2 reached by a jump; PREFIX.ram, the sound RAM at exit). Output: one C file with the blocks and the table
`sat_m68k_native`. The file holds the driver's code words, so it belongs with the game that owns the disc (its port's
game source folder, compiled with the kit), like its translated C, not in the kit. Without it the kit runs the
interpreter; env DP_M68K_NATIVE=0 runs the interpreter with it (the answer key).

    py -3.12 tools/m68k_translate.py --rec DIR/rec_map --rec DIR/rec_battle --out port/game/m68k_native.c

Nearest existing: tools/arm7_translate.py (the Dreamcast's AICA ARM7 driver, on branch arm7-native) - the same design
for another instruction set: its decoder and emitter are ARM's, so nothing but the plan carries over.
"""
import argparse
import hashlib
import sys
from pathlib import Path

MAX_BLOCK = 40
MASK = ["0xffu", "0xffffu", "0xffffffffu"]
RAM = 0x80000


def sx8(v):
    v &= 0xFF
    return v - 0x100 if v & 0x80 else v


def sx16(v):
    v &= 0xFFFF
    return v - 0x10000 if v & 0x8000 else v


def u32(v):
    return "0x%xu" % (v & 0xFFFFFFFF)


def cond_expr(c):
    """the C test of condition c, as the interpreter's cond()"""
    fc, fv, fz, fn = "(m68k.sr & FC)", "((m68k.sr & FV) != 0)", "((m68k.sr & FZ) != 0)", "((m68k.sr & FN) != 0)"
    return ["1", "0", f"(!{fc} && !{fz})", f"({fc} || {fz})", f"!{fc}", f"{fc}", f"!{fz}", f"{fz}", f"!{fv}", f"{fv}",
            f"!{fn}", f"{fn}", f"({fn} == {fv})", f"({fn} != {fv})", f"(!{fz} && {fn} == {fv})", f"({fz} || {fn} != {fv})"][c]


class Fallback(Exception):
    """this instruction goes to the interpreter's own code: term, it may jump or change the mask (the block ends)"""

    def __init__(self, term):
        super().__init__()
        self.term = term


class Insn:
    """One instruction at pc: its C (lines), its length, whether it ends the block (term), may write the bus
    (writes), may fall through to the next (falls), and whether the interpreter's code runs it (fb)."""

    def __init__(self, ram, pc):
        self.ram, self.pc = ram, pc
        self.op = self.word(pc)
        self.pos = pc + 2
        self.lines, self.nt = [], 0
        self.term = self.writes = self.fb = False
        self.falls = True
        try:
            self.translate()
        except Fallback as f:
            self.fallback(f.term)
        self.length = self.pos - pc
        self.nwords = self.length // 2

    # ---- the code stream
    def word(self, a):
        a &= RAM - 1
        return self.ram[a] << 8 | self.ram[(a + 1) & (RAM - 1)]

    def ext(self):
        at = self.pos
        self.pos += 2
        return self.word(at), at

    def c(self, s):
        self.lines.append(s)

    def tmp(self):
        self.nt += 1
        return f"t{self.nt}"

    @property
    def nxt(self):
        return self.pos

    # ---- operands, as ea_decode / ea_get / ea_put / ea_addr
    def index(self, base):
        x, _ = self.ext()
        r = f"m68k.a[{(x >> 12) & 7}]" if x & 0x8000 else f"m68k.d[{(x >> 12) & 7}]"
        if not x & 0x800:
            r = f"(u32)(s32)(s16){r}"
        return f"({base} + {r} + {u32(sx8(x))})"

    def ea(self, mode, reg, sz):
        nbytes = 1 << sz
        if mode == 0:
            return ("d", reg)
        if mode == 1:
            return ("a", reg)
        v = self.tmp()
        if mode == 2:
            self.c(f"u32 {v} = m68k.a[{reg}];")
        elif mode == 3:
            inc = 2 if nbytes == 1 and reg == 7 else nbytes
            self.c(f"u32 {v} = m68k.a[{reg}]; m68k.a[{reg}] += {inc}u;")
        elif mode == 4:
            dec = 2 if nbytes == 1 and reg == 7 else nbytes
            self.c(f"m68k.a[{reg}] -= {dec}u; u32 {v} = m68k.a[{reg}];")
        elif mode == 5:
            d, _ = self.ext()
            self.c(f"u32 {v} = m68k.a[{reg}] + {u32(sx16(d))};")
        elif mode == 6:
            self.c(f"u32 {v} = {self.index(f'm68k.a[{reg}]')};")
        elif reg == 0:
            d, _ = self.ext()
            self.c(f"u32 {v} = {u32(sx16(d))};")
        elif reg == 1:
            hi, _ = self.ext()
            lo, _ = self.ext()
            self.c(f"u32 {v} = {u32(hi << 16 | lo)};")
        elif reg == 2:
            d, at = self.ext()
            self.c(f"u32 {v} = {u32(at + sx16(d))};")
        elif reg == 3:
            at = self.pos
            self.c(f"u32 {v} = {self.index(u32(at))};")
        else:
            if sz == 2:
                hi, _ = self.ext()
                lo, _ = self.ext()
                return ("i", (hi << 16 | lo) & 0xFFFFFFFF)
            w, _ = self.ext()
            return ("i", w & [0xFF, 0xFFFF, 0xFFFFFFFF][sz])
        return ("m", v)

    def get(self, e, sz):
        k, v = e
        if k == "d":
            return f"(m68k.d[{v}] & {MASK[sz]})"
        if k == "a":
            return f"(m68k.a[{v}] & {MASK[sz]})"
        if k == "m":
            self.writes = True  # any bus access may move the interrupt lines: checked after the instruction
            return f"m_rd({v}, {1 << sz})"
        return u32(v)

    def get_t(self, e, sz):
        t = self.tmp()
        self.c(f"u32 {t} = {self.get(e, sz)};")
        return t

    def put(self, e, sz, val):
        k, v = e
        if k == "d":
            self.c(f"setd({v}, {sz}, {val});")
        elif k == "a":
            self.c(f"m68k.a[{v}] = {val};")
        elif k == "m":
            self.c(f"m_wr({v}, {1 << sz}, ({val}) & {MASK[sz]});")
            self.writes = True

    def addr(self, mode, reg):
        if mode == 2:
            t = self.tmp()
            self.c(f"u32 {t} = m68k.a[{reg}];")
            return t
        k, v = self.ea(mode, reg, 2)
        return v if k == "m" else u32(v)

    def push32(self, val):
        self.c(f"m_push32({val});")
        self.writes = True

    # ---- the instruction groups, as sat_m68k*.c
    def translate(self):
        op, g = self.op, self.op >> 12
        if g == 0:
            self.g0(op)
        elif g in (1, 2, 3):
            self.move(op)
        elif g == 4:
            self.g4(op)
        elif g == 5:
            self.g5(op)
        elif g == 6:
            self.g6(op)
        elif g == 7:
            r = (op >> 9) & 7
            self.c(f"m68k.d[{r}] = {u32(sx8(op))}; set_nz(m68k.d[{r}], 2);")
        elif g == 8:
            self.g8(op)
        elif g in (9, 13):
            self.g9d(op)
        elif g == 11:
            self.gb(op)
        elif g == 12:
            self.gc(op)
        elif g == 14:
            self.ge(op)
        else:
            raise Fallback(True)

    def skip_ea(self, mode, reg, sz):
        """the extension words an operand takes (for an instruction the interpreter's code runs)"""
        n = {5: 1, 6: 1}.get(mode, 0)
        if mode == 7:
            n = {0: 1, 1: 2, 2: 1, 3: 1}.get(reg, 2 if sz == 2 else 1)
        self.pos += 2 * n

    def bitop(self, op, bn):
        mode, reg, t = (op >> 3) & 7, op & 7, (op >> 6) & 3
        dn = mode == 0
        s = 2 if dn else 0
        b = self.tmp()
        self.c(f"u32 {b} = {bn};")
        e = self.ea(mode, reg, s)
        v = self.get_t(e, s)
        self.c(f"{b} = 1u << ({b} & {31 if dn else 7}u);")
        self.c(f"m68k.sr = (u16)((m68k.sr & ~FZ) | ({v} & {b} ? 0u : FZ));")
        if t:
            self.c(f"{v} = {[None, f'{v} ^ {b}', f'{v} & ~{b}', f'{v} | {b}'][t]};")
            self.put(e, s, v)
            self.c("m68k.cyc += 2;")

    def g0(self, op):
        if op & 0x100:
            if ((op >> 3) & 7) == 1:  # MOVEP
                self.pos += 2
                raise Fallback(False)
            self.bitop(op, f"m68k.d[{(op >> 9) & 7}]")
            return
        if ((op >> 9) & 7) == 4:
            n, _ = self.ext()
            self.bitop(op, u32(n))
            return
        sz, mode, reg, kind = (op >> 6) & 3, (op >> 3) & 7, op & 7, (op >> 9) & 7
        if sz == 3:  # not an immediate size: the interpreter's code (it reads sz 3 as a long's mask index)
            raise Fallback(True)
        if sz == 2:
            hi, _ = self.ext()
            lo, _ = self.ext()
            imm = hi << 16 | lo
        else:
            w, _ = self.ext()
            imm = w & [0xFF, 0xFFFF][sz]
        if mode == 7 and reg == 4 and kind in (0, 1, 5):
            if sz != 0:
                raise Fallback(True)  # to SR
            o = ["|", "&", None, None, None, "^"][kind]
            self.c(f"m68k.sr = (u16)((m68k.sr & 0xff00u) | (((m68k.sr & 0xffu) {o} {u32(imm)}) & 0x1fu));")
            return
        e = self.ea(mode, reg, sz)
        d = self.get_t(e, sz)
        r = self.tmp()
        if kind == 0:
            self.c(f"u32 {r} = alu_logic({d} | {u32(imm)}, {sz});")
        elif kind == 1:
            self.c(f"u32 {r} = alu_logic({d} & {u32(imm)}, {sz});")
        elif kind == 2:
            self.c(f"u32 {r} = alu_sub({u32(imm)}, {d}, {sz}, 0, 0);")
        elif kind == 3:
            self.c(f"u32 {r} = alu_add({u32(imm)}, {d}, {sz}, 0, 0);")
        elif kind == 5:
            self.c(f"u32 {r} = alu_logic({d} ^ {u32(imm)}, {sz});")
        else:
            self.c(f"alu_cmp({u32(imm)}, {d}, {sz});")
            return
        self.put(e, sz, r)

    def move(self, op):
        g = op >> 12
        sz = 0 if g == 1 else 1 if g == 3 else 2
        dm, dr = (op >> 6) & 7, (op >> 9) & 7
        s = self.ea((op >> 3) & 7, op & 7, sz)
        v = self.get_t(s, sz)
        if dm == 1:
            self.c(f"m68k.a[{dr}] = {['(u32)(s32)(s8)', '(u32)(s32)(s16)', ''][sz]}{v};")
            return
        d = self.ea(dm, dr, sz)
        self.c(f"set_nz({v}, {sz});")
        self.put(d, sz, v)

    def g5(self, op):
        sz, mode, reg = (op >> 6) & 3, (op >> 3) & 7, op & 7
        if sz == 3:
            c = (op >> 8) & 15
            if mode == 1:  # DBcc
                d, _ = self.ext()
                target = self.pc + 2 + sx16(d)
                n = self.tmp()
                self.c("m68k.cyc += 4;")
                self.c(f"if (!{cond_expr(c)}) {{ u32 {n} = (getd({reg}, 1) - 1u) & 0xffffu; setd({reg}, 1, {n}); "
                       f"if ({n} != 0xffffu) {{ m68k.pc = {u32(target)}; return 1; }} }}")
                return
            e = self.ea(mode, reg, 0)
            self.put(e, 0, f"({cond_expr(c)} ? 0xffu : 0u)")
            return
        q = (op >> 9) & 7 or 8
        sub = bool(op & 0x100)
        if mode == 1:
            self.c(f"m68k.a[{reg}] {'-' if sub else '+'}= {q}u;")
            return
        e = self.ea(mode, reg, sz)
        d = self.get_t(e, sz)
        r = self.tmp()
        self.c(f"u32 {r} = alu_{'sub' if sub else 'add'}({q}u, {d}, {sz}, 0, 0);")
        self.put(e, sz, r)

    def g6(self, op):
        base = self.pc + 2
        disp = sx8(op)
        c = (op >> 8) & 15
        if (op & 0xFF) == 0:
            w, _ = self.ext()
            disp = sx16(w)
        target = base + disp
        if c == 1:  # BSR
            self.push32(u32(self.nxt))
            self.c(f"m68k.pc = {u32(target)}; return 1;")
            self.term, self.falls = True, False
        elif c == 0:
            self.c(f"m68k.pc = {u32(target)}; m68k.cyc += 2; return 1;")
            self.term, self.falls = True, False
        else:
            self.c(f"if ({cond_expr(c)}) {{ m68k.pc = {u32(target)}; m68k.cyc += 2; return 1; }}")

    def g4(self, op):
        mode, reg, sz = (op >> 3) & 7, op & 7, (op >> 6) & 3
        if (op & 0xFFF0) == 0x4E40:
            raise Fallback(True)  # TRAP
        if (op & 0x1C0) == 0x1C0:  # LEA
            a = self.addr(mode, reg)
            self.c(f"m68k.a[{(op >> 9) & 7}] = {a};")
            return
        if (op & 0x1C0) == 0x180:  # CHK
            self.skip_ea(mode, reg, 1)
            raise Fallback(False)
        k = op & 0xFFF8
        if k == 0x4E50:  # LINK
            w, _ = self.ext()
            self.push32(f"m68k.a[{reg}]")
            self.c(f"m68k.a[{reg}] = m68k.a[7]; m68k.a[7] += {u32(sx16(w))};")
            return
        if k == 0x4E58:  # UNLK
            self.writes = True
            self.c(f"m68k.a[7] = m68k.a[{reg}]; m68k.a[{reg}] = m_pop32();")
            return
        if k == 0x4E60:
            self.c(f"m68k.other_sp = m68k.a[{reg}];")
            return
        if k == 0x4E68:
            self.c(f"m68k.a[{reg}] = m68k.other_sp;")
            return
        if (op & 0xFF80) == 0x4E80:  # JSR, JMP
            a = self.addr(mode, reg)
            t = self.tmp()
            self.c(f"u32 {t} = {a};")
            if not op & 0x40:
                self.push32(u32(self.nxt))
            self.c(f"m68k.pc = {t}; return 1;")
            self.term, self.falls = True, False
            return
        if (op & 0xFB80) == 0x4880:  # EXT, MOVEM
            if mode == 0 and not op & 0x400:
                if sz == 2:
                    self.c(f"m68k.d[{reg}] = (m68k.d[{reg}] & 0xffff0000u) | ((u32)(s32)(s8)m68k.d[{reg}] & 0xffffu); set_nz(m68k.d[{reg}], 1);")
                else:
                    self.c(f"m68k.d[{reg}] = (u32)(s32)(s16)m68k.d[{reg}]; set_nz(m68k.d[{reg}], 2);")
            else:
                self.movem(op, mode, reg)
            return
        if (op & 0xFF00) == 0x4E00:
            if op in (0x4E70, 0x4E71):
                return
            if op == 0x4E76:  # TRAPV
                raise Fallback(False)
            if op == 0x4E75:  # RTS
                self.c("m68k.pc = m_pop32(); return 1;")
                self.term, self.falls = True, False
                return
            raise Fallback(True)
        k = op & 0xFF00
        if k == 0x4800:
            if sz == 1 and mode == 0:  # SWAP
                self.c(f"m68k.d[{reg}] = m68k.d[{reg}] << 16 | m68k.d[{reg}] >> 16; set_nz(m68k.d[{reg}], 2);")
            elif sz == 1:  # PEA
                a = self.addr(mode, reg)
                self.push32(a)
            elif sz == 0:  # NBCD
                self.skip_ea(mode, reg, 0)
                raise Fallback(False)
            else:
                raise Fallback(True)
            return
        if k == 0x4A00:  # TST, TAS
            s = 0 if sz == 3 else sz
            e = self.ea(mode, reg, s)
            v = self.get_t(e, s)
            self.c(f"set_nz({v}, {s});")
            if sz == 3:
                self.put(e, 0, f"{v} | 0x80u")
            return
        if k in (0x4000, 0x4200, 0x4400, 0x4600):
            if sz != 3:
                self.unary(op, mode, reg, sz)
                return
            if k in (0x4000, 0x4400):  # MOVE from SR, MOVE to CCR
                self.skip_ea(mode, reg, 1)
                raise Fallback(False)
            raise Fallback(True)
        raise Fallback(True)

    def unary(self, op, mode, reg, sz):
        e = self.ea(mode, reg, sz)
        d = self.get_t(e, sz)
        r = self.tmp()
        k = (op >> 9) & 7
        if k == 0:
            self.c(f"u32 {r} = alu_sub({d}, 0, {sz}, (m68k.sr & FX) != 0, 1);")
        elif k == 1:  # CLR reads its operand first and drops it
            self.c(f"(void){d}; u32 {r} = alu_logic(0, {sz});")
        elif k == 2:
            self.c(f"u32 {r} = alu_sub({d}, 0, {sz}, 0, 0);")
        else:
            self.c(f"u32 {r} = alu_logic(~{d}, {sz});")
        self.put(e, sz, r)

    def movem(self, op, mode, reg):
        lg, to_regs = bool(op & 0x40), bool(op & 0x400)
        nb = 4 if lg else 2
        mask, _ = self.ext()
        a = self.tmp()
        regv = lambda r: f"m68k.d[{r}]" if r < 8 else f"m68k.a[{r - 8}]"
        if not to_regs and mode == 4:
            self.c(f"u32 {a} = m68k.a[{reg}];")
            for i in range(16):
                if mask >> i & 1:
                    self.c(f"{a} -= {nb}u; m_wr({a}, {nb}, {regv(15 - i)});")
            self.c(f"m68k.a[{reg}] = {a};")
            self.writes = True
        elif not to_regs:
            self.c(f"u32 {a} = {self.addr(mode, reg)};")
            for i in range(16):
                if mask >> i & 1:
                    self.c(f"m_wr({a}, {nb}, {regv(i)}); {a} += {nb}u;")
            self.writes = True
        else:
            self.writes = True
            src = f"m68k.a[{reg}]" if mode == 3 else self.addr(mode, reg)
            self.c(f"u32 {a} = {src};")
            for i in range(16):
                if mask >> i & 1:
                    v = f"m_rd({a}, {nb})" if lg else f"(u32)(s32)(s16)m_rd({a}, 2)"
                    self.c(f"{regv(i)} = {v}; {a} += {nb}u;")
            if mode == 3:
                self.c(f"m68k.a[{reg}] = {a};")

    def logic(self, op, and_):
        dn, mode, reg, opm = (op >> 9) & 7, (op >> 3) & 7, op & 7, (op >> 6) & 7
        sz = opm & 3
        e = self.ea(mode, reg, sz)
        s = self.get_t(e, sz)
        o = "&" if and_ else "|"
        r = self.tmp()
        self.c(f"u32 {r} = alu_logic({s} {o} (m68k.d[{dn}] & {MASK[sz]}), {sz});")
        if opm < 3:
            self.c(f"setd({dn}, {sz}, {r});")
        else:
            self.put(e, sz, r)

    def g8(self, op):
        opm, mode = (op >> 6) & 7, (op >> 3) & 7
        if opm in (3, 7):  # DIVU, DIVS (a divide by zero is an exception: the block returns there)
            self.skip_ea(mode, op & 7, 1)
            raise Fallback(False)
        if opm == 4 and mode < 2:
            raise Fallback(False)  # SBCD
        self.logic(op, False)

    def g9d(self, op):
        add = (op >> 12) == 13
        dn, mode, reg, opm = (op >> 9) & 7, (op >> 3) & 7, op & 7, (op >> 6) & 7
        sz = opm & 3
        fn = "alu_add" if add else "alu_sub"
        if opm in (3, 7):  # ADDA, SUBA
            sz = 1 if opm == 3 else 2
            e = self.ea(mode, reg, sz)
            s = self.get_t(e, sz)
            if sz == 1:
                self.c(f"{s} = (u32)(s32)(s16){s};")
            self.c(f"m68k.a[{dn}] = m68k.a[{dn}] {'+' if add else '-'} {s};")
            return
        if opm >= 4 and mode < 2:  # ADDX, SUBX
            e = self.ea(4 if mode else 0, reg, sz)
            e2 = self.ea(4 if mode else 0, dn, sz)
            s = self.get_t(e, sz)
            d = self.get_t(e2, sz)
            r = self.tmp()
            self.c(f"u32 {r} = {fn}({s}, {d}, {sz}, (m68k.sr & FX) != 0, 1);")
            self.put(e2, sz, r)
            return
        e = self.ea(mode, reg, sz)
        r = self.tmp()
        if opm < 3:
            s = self.get_t(e, sz)
            self.c(f"u32 {r} = {fn}({s}, m68k.d[{dn}] & {MASK[sz]}, {sz}, 0, 0);")
            self.c(f"setd({dn}, {sz}, {r});")
        else:
            d = self.get_t(e, sz)
            self.c(f"u32 {r} = {fn}(m68k.d[{dn}] & {MASK[sz]}, {d}, {sz}, 0, 0);")
            self.put(e, sz, r)

    def gb(self, op):
        dn, mode, reg, opm = (op >> 9) & 7, (op >> 3) & 7, op & 7, (op >> 6) & 7
        sz = opm & 3
        if opm in (3, 7):  # CMPA
            sz = 1 if opm == 3 else 2
            e = self.ea(mode, reg, sz)
            s = self.get_t(e, sz)
            if sz == 1:
                self.c(f"{s} = (u32)(s32)(s16){s};")
            self.c(f"alu_cmp({s}, m68k.a[{dn}], 2);")
        elif opm < 3:
            e = self.ea(mode, reg, sz)
            s = self.get_t(e, sz)
            self.c(f"alu_cmp({s}, m68k.d[{dn}] & {MASK[sz]}, {sz});")
        elif mode == 1:  # CMPM
            e = self.ea(3, reg, sz)
            e2 = self.ea(3, dn, sz)
            s = self.get_t(e, sz)
            d = self.get_t(e2, sz)
            self.c(f"alu_cmp({s}, {d}, {sz});")
        else:  # EOR
            e = self.ea(mode, reg, sz)
            d = self.get_t(e, sz)
            r = self.tmp()
            self.c(f"u32 {r} = alu_logic({d} ^ (m68k.d[{dn}] & {MASK[sz]}), {sz});")
            self.put(e, sz, r)

    def gc(self, op):
        dn, mode, reg, opm = (op >> 9) & 7, (op >> 3) & 7, op & 7, (op >> 6) & 7
        if opm in (3, 7):  # MULU, MULS
            e = self.ea(mode, reg, 1)
            s = self.get_t(e, 1)
            if opm == 7:
                self.c(f"m68k.d[{dn}] = (u32)((s32)(s16){s} * (s32)(s16)(m68k.d[{dn}] & 0xffffu));")
            else:
                self.c(f"m68k.d[{dn}] = {s} * (m68k.d[{dn}] & 0xffffu);")
            self.c(f"set_nz(m68k.d[{dn}], 2); m68k.cyc += 50;")
        elif opm == 4 and mode < 2:
            raise Fallback(False)  # ABCD
        elif opm == 5 and mode == 0:
            self.c(f"{{ u32 x = m68k.d[{dn}]; m68k.d[{dn}] = m68k.d[{reg}]; m68k.d[{reg}] = x; }}")
        elif opm == 5 and mode == 1:
            self.c(f"{{ u32 x = m68k.a[{dn}]; m68k.a[{dn}] = m68k.a[{reg}]; m68k.a[{reg}] = x; }}")
        elif opm == 6 and mode == 1:
            self.c(f"{{ u32 x = m68k.d[{dn}]; m68k.d[{dn}] = m68k.a[{reg}]; m68k.a[{reg}] = x; }}")
        else:
            self.logic(op, True)

    def ge(self, op):
        sz, left, reg = (op >> 6) & 3, (op >> 8) & 1, op & 7
        if sz == 3:
            e = self.ea((op >> 3) & 7, reg, 1)
            v = self.get_t(e, 1)
            r = self.tmp()
            self.c(f"u32 {r} = shift({(op >> 9) & 3}, {left}, {v}, 1, 1);")
            self.put(e, 1, r)
            return
        n = self.tmp()
        if op & 0x20:
            self.c(f"u32 {n} = m68k.d[{(op >> 9) & 7}] & 63u;")
        else:
            self.c(f"u32 {n} = {((op >> 9) & 7) or 8}u;")
        self.c(f"setd({reg}, {sz}, shift({(op >> 3) & 3}, {left}, m68k.d[{reg}] & {MASK[sz]}, {n}, {sz})); m68k.cyc += 2u * {n};")

    def fallback(self, term):
        """the interpreter's own code for this instruction: its opcode fetched as the run loop does, then m68k_exec"""
        self.lines = [f"m68k.pc = {u32(self.pc + 2)}; m68k.cyc += 4; m68k_exec(0x{self.op:04x}u);"]
        self.fb, self.writes = True, True
        if term:
            self.term, self.falls = True, False
            self.lines.append("return 1;")
            self.pos = self.pc + 2


def read_recording(prefix):
    ram = Path(str(prefix) + ".ram").read_bytes()
    pcs = Path(str(prefix) + ".pcs").read_bytes()
    if len(ram) != RAM or len(pcs) != RAM // 2:
        raise SystemExit(f"{prefix}: a recording is {RAM} bytes of sound RAM and {RAM // 2} of map")
    return ram, pcs


def blocks_of(ram, pcs):
    """the blocks of one recording: {pc: [Insn, ...]} from every leader"""
    insns = {}
    for i in range(RAM // 2):
        if pcs[i] & 1:
            insns[i * 2] = Insn(ram, i * 2)
    leaders = {pc for pc in insns if pcs[pc >> 1] & 2}
    for pc, ins in insns.items():
        if ins.term or ins.fb or ins.op >> 12 == 6 or (ins.op >> 12 == 5 and (ins.op >> 3) & 0x1F == 0x19):
            if ins.nxt in insns:
                leaders.add(ins.nxt)
        if ins.op >> 12 == 6:  # a branch's target
            disp = sx8(ins.op) if ins.op & 0xFF else sx16(ins.word(pc + 2))
            if (pc + 2 + disp) in insns:
                leaders.add(pc + 2 + disp)
    out = {}
    for pc in sorted(leaders):
        body, at = [], pc
        while at in insns and len(body) < MAX_BLOCK and at + insns[at].length <= RAM:
            ins = insns[at]
            body.append(ins)
            if not ins.falls:
                break
            at = ins.nxt
        if body:
            out[pc] = body
    return out


def emit_block(name, pc, body, ram):
    end = body[-1].nxt if body[-1].falls else body[-1].pc + body[-1].length
    n = end - pc
    code = ", ".join(str(b) for b in ram[pc:end])
    out = [f"static int {name}(void)", "{",
           f"    static const u8 code[{n}] = {{{code}}};",
           f"    const u8 ipl0 = m68k.ipl;",
           f"    if (memcmp(sat_sound_ram_bytes + 0x{pc:05x}u, code, {n}u)) return 0;",
           f"    m68k_blk_lo = 0x{pc:05x}u, m68k_blk_len = {n}u, m68k_hit = 0;",
           "    (void)ipl0;"]
    for k, ins in enumerate(body):
        out.append(f"    /* {ins.pc:06x}: {ins.op:04x}{' (the interpreter)' if ins.fb else ''} */")
        if k:
            out.append(f"    if (m68k.cyc - m68k_rs >= m68k_rc) {{ m68k.pc = {u32(ins.pc)}; return 1; }}")
        out.append("    {")
        if not ins.fb:
            out.append(f"        m68k.cyc += {4 * ins.nwords}u;")
        out += ["        " + line for line in ins.lines]
        if ins.falls and ins.fb:
            out.append(f"        if (m68k.pc != {u32(ins.nxt)}) return 1;")
        if ins.falls and ins.writes:
            out.append(f"        if (m68k_hit || m68k.ipl != ipl0) {{ m68k.pc = {u32(ins.nxt)}; return 1; }}")
        out.append("    }")
    if body[-1].falls:
        out.append(f"    m68k.pc = {u32(body[-1].nxt)};")
        out.append("    return 1;")
    out.append("}")
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--rec", action="append", required=True, help="a recording's PREFIX (PREFIX.ram, PREFIX.pcs); repeatable")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    seen, blocks, notes = set(), [], []
    for prefix in a.rec:
        ram, pcs = read_recording(prefix)
        found = blocks_of(ram, pcs)
        new = 0
        for pc, body in found.items():
            end = body[-1].pc + body[-1].length
            key = (pc, ram[pc:end])
            if key in seen:
                continue
            seen.add(key)
            blocks.append((pc, body, ram))
            new += 1
        fb = sum(1 for body in found.values() for i in body if i.fb)
        notes.append(f" * {Path(prefix).name}: sound RAM sha256 {hashlib.sha256(ram).hexdigest()[:16]}, {sum(p & 1 for p in pcs)} instruction "
                     f"addresses executed, {len(found)} blocks ({new} new), {fb} instructions left to the interpreter's code")
    blocks.sort(key=lambda b: (b[0], bytes(b[2][b[0]:b[0] + 2])))
    lines = ["/* Generated by tools/m68k_translate.py: the game's 68000 sound driver as C blocks for port/saturn/sat_m68k.c. Do not edit;",
             " * translate again from new recordings (env DP_M68K_PCS on a replay). Env DP_M68K_NATIVE=0 runs the interpreter instead.", *notes, " */",
             "#include <string.h>", '#include "sat_m68k_i.h"', ""]
    names = []
    for k, (pc, body, ram) in enumerate(blocks):
        name = f"b{k}_{pc:05x}"
        names.append((pc, name))
        lines += emit_block(name, pc, body, ram) + [""]
    lines.append(f"static const M68kNativeEntry entries[{max(1, len(names))}] = {{")
    lines += [f"    {{0x{pc:05x}u, {name}}}," for pc, name in names] or ["    {0xffffffffu, 0},"]
    lines += ["};", f"const M68kNative sat_m68k_native = {{{len(names)}u, entries}};", ""]
    Path(a.out).write_text("\n".join(lines), newline="\n")
    print(f"{a.out}: {len(names)} blocks from {len(a.rec)} recording(s)")
    for n in notes:
        print(n[3:])


if __name__ == "__main__":
    sys.exit(main())
