"""Clean-room ARM7TDMI reference interpreter (ARM and Thumb states) in plain Python: the answer key the translated C is
compared with (gba_equiv.py). It shares only the decoders with the translator; every operation's semantics here is
written out on its own (flags from integer comparisons, not the C side's add-with-carry helper).

Modelled: r0-r15, N Z C V, the T bit, the control byte (I F mode) and one SPSR, the barrel shifter's carry out,
ARM7TDMI memory quirks (rotated unaligned LDR/LDRH/SWP, LDRSH of an odd address loads a signed byte, a stored r15 is
address + 12 in ARM state, STM of the base stores the old base only when it is the lowest register listed). Not
modelled: banked registers per mode, exceptions, cycle counts. A flat GBA map: EWRAM 0x02000000 (256 KiB), IWRAM
0x03000000 (32 KiB), ROM 0x08000000; anything else reads 0 and drops writes.

    py -3.12 gba_ref_interp.py ROM.gba ENTRY [r0 r1 ...]   prints the final registers

Nearest existing: port/runtime/arm7.c - the AICA's ARM7DI interpreter in C, ARM state only, no Thumb, bound to the
Dreamcast sound RAM; an oracle must not be the code under test's sibling.
"""
import sys

from arm_decode import decode_arm
from insn import (AND, EOR, SUB, RSB, ADD, ADC, SBC, RSC, TST, TEQ, CMP, CMN, ORR, MOV, BIC, MVN,
                  LSL, LSR, ASR, ROR, RRX, NO_WRITE, PC, LR, M32, ROM_BASE, ror)
from thumb_decode import decode_thumb

SENTINEL = 0xFFFFFF00


class Memory:
    def __init__(self, rom):
        self.rom = bytes(rom)
        self.ewram, self.iwram = bytearray(0x40000), bytearray(0x8000)

    def _at(self, a):
        for base, buf in ((0x02000000, self.ewram), (0x03000000, self.iwram), (ROM_BASE, self.rom)):
            if 0 <= a - base < len(buf):
                return buf, a - base
        return None, 0

    def read(self, a, n):
        buf, o = self._at(a)
        return int.from_bytes(buf[o:o + n], "little") if buf is not None and o + n <= len(buf) else 0

    def write(self, a, n, v):
        buf, o = self._at(a)
        if isinstance(buf, bytearray) and o + n <= len(buf):
            buf[o:o + n] = (v & ((1 << (8 * n)) - 1)).to_bytes(n, "little")


class Cpu:
    def __init__(self):
        self.r = [0] * 16
        self.n = self.z = self.c = self.v = 0
        self.pc, self.t, self.ctl, self.spsr = 0, 0, 0x1F, 0
        self.halted, self.fault = 0, 0

    def cpsr(self):
        return self.n << 31 | self.z << 30 | self.c << 29 | self.v << 28 | self.t << 5 | self.ctl


def cond_ok(c, s):
    return [s.z, not s.z, s.c, not s.c, s.n, not s.n, s.v, not s.v, s.c and not s.z, not s.c or s.z,
            s.n == s.v, s.n != s.v, not s.z and s.n == s.v, s.z or s.n != s.v, True, False][c]


def shift(v, t, n, c):
    """(value, carry) of the barrel shifter, register-shift rules (n = 0 changes nothing)."""
    if t == RRX:
        return (c << 31) | (v >> 1), v & 1
    if n == 0:
        return v, c
    if t == LSL:
        return ((v << n) & M32, (v >> (32 - n)) & 1) if n < 32 else (0, v & 1 if n == 32 else 0)
    if t == LSR:
        return (v >> n, (v >> (n - 1)) & 1) if n < 32 else (0, v >> 31 if n == 32 else 0)
    if t == ASR:
        sv = v - (1 << 32) if v >> 31 else v
        return ((sv >> n) & M32, (v >> (n - 1)) & 1) if n < 32 else ((sv >> 31) & M32, v >> 31)
    n &= 31
    return (ror(v, n), (v >> (n - 1)) & 1) if n else (v, v >> 31)


class Interp:
    def __init__(self, rom, swi=None):
        self.mem, self.cpu, self.swi = Memory(rom), Cpu(), swi or default_swi

    def reg(self, i, r):
        return i.pc if r == PC else self.cpu.r[r]

    def operand(self, i, op2):
        c = self.cpu.c
        if op2[0] == "imm":
            return op2[1], c if op2[2] is None else op2[2]
        if op2[0] == "rs":
            return shift(self.reg(i, op2[1]), op2[2], self.cpu.r[op2[3]] & 0xFF, c)
        return shift(self.reg(i, op2[1]), op2[2], op2[3], c)

    def jump(self, v, mode):
        s = self.cpu
        s.t = v & 1 if mode == "bx" else int(mode == "thumb")
        s.pc = v & ~1 & M32 if s.t else v & ~3 & M32

    def setr(self, i, r, v):
        if r == PC:
            self.jump(v, i.pcmode)
            return True
        self.cpu.r[r] = v & M32
        return False

    def nz(self, v):
        self.cpu.n, self.cpu.z = v >> 31, int(v == 0)

    def fetch(self):
        s, m = self.cpu, self.mem
        if s.t:
            return decode_thumb(m.read(s.pc, 2), s.pc, m.read(s.pc + 2, 2))
        return decode_arm(m.read(s.pc, 4), s.pc)

    def step(self):
        i = self.fetch()
        if i.kind == "undef":
            self.cpu.halted, self.cpu.fault = 1, i.addr
            return
        jumped = cond_ok(i.cond, self.cpu) and getattr(self, "x_" + i.kind)(i)
        if not jumped and not self.cpu.halted:
            self.cpu.pc = (i.addr + i.size) & M32

    def run(self, entry, regs=(), limit=2_000_000):
        s = self.cpu
        for k, v in enumerate(regs):
            s.r[k] = v & M32
        s.r[LR] = SENTINEL
        self.jump(entry, "bx")
        steps = 0
        while s.pc != SENTINEL and not s.halted:
            self.step()
            steps += 1
            if steps > limit:
                s.halted, s.fault = 2, s.pc
        return s

    def x_dp(self, i):
        s = self.cpu
        b, sc = self.operand(i, i.op2)
        a, op, c = self.reg(i, i.rn), i.op, s.c
        if op in (AND, TST):
            r = a & b
        elif op in (EOR, TEQ):
            r = a ^ b
        elif op == ORR:
            r = a | b
        elif op == MOV:
            r = b
        elif op == BIC:
            r = a & ~b & M32
        elif op == MVN:
            r = ~b & M32
        else:
            x, y, cin = {SUB: (a, b, 1), CMP: (a, b, 1), RSB: (b, a, 1), SBC: (a, b, c), RSC: (b, a, c),
                         ADD: (a, b, None), CMN: (a, b, None), ADC: (a, b, c)}.get(op, (a, b, None))
            if op in (ADD, CMN, ADC):
                total = x + y + (c if op == ADC else 0)
                r, carry = total & M32, total >> 32
                v = (~(x ^ y) & (x ^ r)) >> 31 & 1
            else:
                borrow = 1 - cin
                r, carry = (x - y - borrow) & M32, int(x >= y + borrow)
                v = ((x ^ y) & (x ^ r)) >> 31 & 1
            if i.s:
                s.c, s.v = carry, v
        if i.s:
            self.nz(r)
            if op in (AND, EOR, TST, TEQ, ORR, MOV, BIC, MVN):
                s.c = sc
        return op not in NO_WRITE and self.setr(i, i.rd, r)

    def x_mul(self, i):
        r = (self.cpu.r[i.rm] * self.cpu.r[i.rs] + (self.cpu.r[i.rn] if i.acc else 0)) & M32
        if i.s:
            self.nz(r)
        return self.setr(i, i.rd, r)

    def x_mull(self, i):
        s = self.cpu
        a, b = s.r[i.rm], s.r[i.rs]
        if i.signed:
            a, b = (a - (1 << 32) if a >> 31 else a), (b - (1 << 32) if b >> 31 else b)
        p = a * b + ((s.r[i.rn] << 32 | s.r[i.rd]) if i.acc else 0)
        p &= (1 << 64) - 1
        s.r[i.rd], s.r[i.rn] = p & M32, p >> 32
        if i.s:
            s.n, s.z = p >> 63, int(p == 0)
        return False

    def load(self, a, width, signed):
        m = self.mem
        if width == 4:
            return ror(m.read(a & ~3, 4), (a & 3) * 8)
        if width == 2:
            if signed:
                v = m.read(a, 1) if a & 1 else m.read(a, 2)
                bits = 8 if a & 1 else 16
                return (v - (1 << bits) if v >> (bits - 1) else v) & M32
            return ror(m.read(a & ~1, 2), (a & 1) * 8)
        v = m.read(a, 1)
        return (v - 256 if signed and v & 0x80 else v) & M32

    def x_mem(self, i):
        base = self.reg(i, i.rn)
        off = self.operand(i, i.op2)[0]
        moved = (base + off if i.up else base - off) & M32
        ea = moved if i.pre else base
        val = i.store_pc if i.rd == PC else self.cpu.r[i.rd]
        if i.wb:
            self.cpu.r[i.rn] = moved
        if i.load:
            return self.setr(i, i.rd, self.load(ea, i.width, i.signed))
        self.mem.write(ea & ~(i.width - 1), i.width, val)
        return False

    def x_block(self, i):
        s = self.cpu
        regs = [r for r in range(16) if i.rlist >> r & 1]
        if i.user and i.load and i.rlist >> PC & 1:
            s.halted, s.fault = 1, i.addr
            return True
        base, n = s.r[i.rn], len(regs)
        start = base + (4 if i.pre else 0) if i.up else base - 4 * n + (0 if i.pre else 4)
        new = (base + 4 * n if i.up else base - 4 * n) & M32
        start &= M32
        if not i.load:
            for k, r in enumerate(regs):
                v = i.store_pc if r == PC else (new if r == i.rn and i.wb and k else s.r[r])
                self.mem.write((start + 4 * k) & ~3 & M32, 4, v)
            if i.wb:
                s.r[i.rn] = new
            return False
        vals = [self.mem.read((start + 4 * k) & ~3 & M32, 4) for k in range(n)]
        if i.wb:
            s.r[i.rn] = new
        jumped = False
        for r, v in zip(regs, vals):
            jumped = self.setr(i, r, v) or jumped
        return jumped

    def x_swp(self, i):
        a = self.cpu.r[i.rn]
        old = self.load(a, i.width, False)
        self.mem.write(a & ~(i.width - 1), i.width, self.cpu.r[i.rm])
        return self.setr(i, i.rd, old)

    def x_b(self, i):
        if i.link:
            self.cpu.r[LR] = (i.addr + i.size) | int(i.thumb)
        self.cpu.t, self.cpu.pc = int(i.tthumb), i.target
        return True

    def x_bx(self, i):
        self.jump(self.reg(i, i.rm), "bx")
        return True

    def x_swi(self, i):
        self.swi(self.cpu, i.imm)
        return False

    def x_mrs(self, i):
        return self.setr(i, i.rd, self.cpu.spsr if i.spsr else self.cpu.cpsr())

    def x_msr(self, i):
        s, v = self.cpu, self.operand(i, i.op2)[0]
        if i.spsr:
            for k in range(4):
                if i.imm >> k & 1:
                    s.spsr = (s.spsr & ~(0xFF << 8 * k) | v & (0xFF << 8 * k)) & M32
            return False
        if i.imm & 8:
            s.n, s.z, s.c, s.v = v >> 31, v >> 30 & 1, v >> 29 & 1, v >> 28 & 1
        if i.imm & 1:
            s.ctl = v & 0xDF
        return False


def default_swi(cpu, n):
    """The oracle's stand-in BIOS call (the port supplies the real one): deterministic, touches r0 and r1."""
    cpu.r[0] = (cpu.r[0] * 3 + n) & M32
    cpu.r[1] ^= cpu.r[0]


if __name__ == "__main__":
    data = open(sys.argv[1], "rb").read()
    st = Interp(data).run(int(sys.argv[2], 0), [int(x, 0) for x in sys.argv[3:]])
    print(" ".join("%08x" % x for x in st.r[:15]), "nzcv=%d%d%d%d" % (st.n, st.z, st.c, st.v), "halt", st.halted)
