"""A tiny two-pass ARM/Thumb (ARMv4T) assembler for the equivalence oracle's hand-written programs (gba_equiv_progs):
one encoder per instruction form the oracle needs, labels resolved on build. It encodes; it does not parse text.

Nearest existing: core/sh4_asm.py - the same job for SH-4 test code; no ARM or Thumb encodings.
"""
from insn import LSL, AL




def _rot(v):
    for r in range(16):
        x = ((v << (2 * r)) | (v >> (32 - 2 * r))) & 0xFFFFFFFF if r else v
        if x < 256:
            return r << 8 | x
    raise ValueError("immediate %#x does not rotate into 8 bits" % v)


def I(v):
    return ("i", v & 0xFFFFFFFF)


def Rg(rm, t=LSL, n=0):
    return ("r", rm, t, n)


def Rs(rm, t, rs):
    return ("s", rm, t, rs)


def _op2(o):
    if o[0] == "i":
        return 1 << 25 | _rot(o[1])
    if o[0] == "r":
        return (o[3] & 31) << 7 | o[2] << 5 | o[1]
    return o[3] << 8 | o[2] << 5 | 1 << 4 | o[1]


def dp(op, rd, rn, o, s=False, cond=AL):
    return cond << 28 | _op2(o) | op << 21 | int(s) << 20 | rn << 16 | rd << 12


def mul(rd, rm, rs, rn=0, acc=False, s=False, cond=AL):
    return cond << 28 | int(acc) << 21 | int(s) << 20 | rd << 16 | rn << 12 | rs << 8 | 0x90 | rm


def mull(lo, hi, rm, rs, signed=False, acc=False, s=False, cond=AL):
    return (cond << 28 | 1 << 23 | int(signed) << 22 | int(acc) << 21 | int(s) << 20 | hi << 16 | lo << 12
            | rs << 8 | 0x90 | rm)


def mem(load, rd, rn, off=0, byte=False, pre=True, up=True, wb=False, cond=AL):
    o = off & 0xFFF if isinstance(off, int) else (1 << 25 | (off[3] & 31) << 7 | off[2] << 5 | off[1])
    return (cond << 28 | 1 << 26 | o | int(pre) << 24 | int(up) << 23 | int(byte) << 22 | int(wb) << 21
            | int(load) << 20 | rn << 16 | rd << 12)


def memh(load, rd, rn, off, sh, pre=True, up=True, wb=False, cond=AL):
    """sh: 1 H, 2 SB, 3 SH; off an int (8-bit immediate) or a register number in a 1-tuple."""
    o = off[0] if isinstance(off, tuple) else 1 << 22 | (off & 0xF0) << 4 | off & 15
    return (cond << 28 | int(pre) << 24 | int(up) << 23 | int(wb) << 21 | int(load) << 20 | rn << 16 | rd << 12
            | 0x90 | sh << 5 | o)


def block(load, rn, rlist, pre=False, up=True, wb=False, cond=AL):
    return cond << 28 | 4 << 25 | int(pre) << 24 | int(up) << 23 | int(wb) << 21 | int(load) << 20 | rn << 16 | rlist


def b(name, link=False, cond=AL):
    return lambda pc, L: cond << 28 | 5 << 25 | int(link) << 24 | ((L[name] - pc - 8) >> 2) & 0xFFFFFF


def bx(rm, cond=AL):
    return cond << 28 | 0x012FFF10 | rm


def swi(n, cond=AL):
    return cond << 28 | 0x0F000000 | (n & 0xFF) << 16


def mrs(rd, spsr=False):
    return AL << 28 | 0x010F0000 | int(spsr) << 22 | rd << 12


def msr(src, mask, spsr=False):
    o = 1 << 25 | _rot(src[1]) if src[0] == "i" else src[1]
    return AL << 28 | 0x0120F000 | int(spsr) << 22 | mask << 16 | o


def swp(rd, rm, rn, byte=False):
    return AL << 28 | 0x01000090 | int(byte) << 22 | rn << 16 | rd << 12 | rm


# Thumb ---------------------------------------------------------------------------------------------------------
def t_shift(op, rd, rs, n):
    return op << 11 | (n & 31) << 6 | rs << 3 | rd


def t_addsub(sub, rd, rs, x, imm=False):
    return 0x1800 | int(imm) << 10 | int(sub) << 9 | x << 6 | rs << 3 | rd


def t_imm(op, rd, v):
    return 0x2000 | op << 11 | rd << 8 | (v & 0xFF)


def t_alu(op, rd, rs):
    return 0x4000 | op << 6 | rs << 3 | rd


def t_hi(op, rd, rs):
    return 0x4400 | op << 8 | (rd >> 3) << 7 | (rs >> 3) << 6 | (rs & 7) << 3 | (rd & 7)


def t_ldrpc(rd, name):
    return lambda pc, L: 0x4800 | rd << 8 | ((L[name] - ((pc + 4) & ~3)) >> 2) & 0xFF


def t_memreg(load, byte, rd, rb, ro):
    return 0x5000 | int(load) << 11 | int(byte) << 10 | ro << 6 | rb << 3 | rd


def t_memsh(hbit, sbit, rd, rb, ro):
    return 0x5200 | hbit << 11 | sbit << 10 | ro << 6 | rb << 3 | rd


def t_memimm(load, byte, rd, rb, off5):
    return 0x6000 | int(byte) << 12 | int(load) << 11 | (off5 & 31) << 6 | rb << 3 | rd


def t_memh(load, rd, rb, off5):
    return 0x8000 | int(load) << 11 | (off5 & 31) << 6 | rb << 3 | rd


def t_sprel(load, rd, w8):
    return 0x9000 | int(load) << 11 | rd << 8 | (w8 & 0xFF)


def t_addr(sp, rd, w8):
    return 0xA000 | int(sp) << 11 | rd << 8 | (w8 & 0xFF)


def t_addsp(neg, w7):
    return 0xB000 | int(neg) << 7 | (w7 & 0x7F)


def t_push(rlist, lr=False):
    return 0xB400 | int(lr) << 8 | rlist


def t_pop(rlist, pc=False):
    return 0xBC00 | int(pc) << 8 | rlist


def t_ldm(load, rb, rlist):
    return 0xC000 | int(load) << 11 | rb << 8 | rlist


def t_bcond(cond, name):
    return lambda pc, L: 0xD000 | cond << 8 | ((L[name] - pc - 4) >> 1) & 0xFF


def t_swi(n):
    return 0xDF00 | n


def t_b(name):
    return lambda pc, L: 0xE000 | ((L[name] - pc - 4) >> 1) & 0x7FF


def t_bl(name):
    def enc(pc, L):
        off = (L[name] - pc - 4) >> 1
        return (0xF800 | off & 0x7FF) << 16 | 0xF000 | (off >> 11) & 0x7FF
    return enc


class Asm:
    """Items placed from base; build() resolves labels (callables get (address, labels)) to little-endian bytes."""

    def __init__(self, base):
        self.base, self.pos, self.items, self.labels = base, base, [], {}

    def label(self, name):
        self.labels[name] = self.pos
        return self.pos

    def put(self, x, size):
        self.items.append((self.pos, size, x))
        self.pos += size

    def arm(self, *xs):
        self.align(4)
        for x in xs:
            self.put(x, 4)

    def thumb(self, *xs):
        for x in xs:
            self.put(x, 4 if getattr(x, "__name__", "") == "enc" else 2)

    def word(self, x):
        self.put(x, 4)

    def align(self, n):
        while self.pos % n:
            self.put(0, 1)

    def build(self):
        out = bytearray()
        for pos, size, x in self.items:
            v = x(pos, self.labels) if callable(x) else x
            out += (v & ((1 << (8 * size)) - 1)).to_bytes(size, "little")
        return bytes(out)

