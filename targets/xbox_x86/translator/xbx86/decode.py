"""x86-32 instruction decoder for the original Xbox translator (Pentium III: integer, x87, MMX, SSE1 encodings).

Two jobs. Lengths: every instruction of the one-byte and 0F maps gets its exact size, so a function can be walked
past instructions the lifter does not translate and each one is named in the work order. Meaning: the integer subset
the lifter translates gets a mnemonic and operands. Anything else has mn None and `why` (its name, opnames.py).
Written from the Intel opcode map. tools/check_decoder.py compares sizes and mnemonics with a reference disassembler.

Operands: ("r", reg, bits)  ("m", base, index, scale, disp, bits)  ("i", value, bits)  ("j", target); a memory
operand under an fs: prefix has a seventh element, True. decode_ext.py and decode_sse.py hold the later subsets.
8-bit registers 4..7 are ah ch dh bh.
"""
import struct

from . import decode_ext, opnames

REG32 = ("eax", "ecx", "edx", "ebx", "esp", "ebp", "esi", "edi")
CC = ("o", "no", "b", "ae", "e", "ne", "be", "a", "s", "ns", "p", "np", "l", "ge", "le", "g")
ALU = ("add", "or", "adc", "sbb", "and", "sub", "xor", "cmp")
SHIFT = ("rol", "ror", "rcl", "rcr", "shl", "shr", "shl", "sar")
SEGP = {0x26: "es", 0x2E: "cs", 0x36: "ss", 0x3E: "ds", 0x64: "fs", 0x65: "gs"}
MASK = {8: 0xFF, 16: 0xFFFF, 32: 0xFFFFFFFF}


class Undecodable(Exception):
    pass


class Insn:
    __slots__ = ("addr", "size", "mn", "ops", "why", "stop", "rep", "table", "fx")

    def __repr__(self):
        return "%08x %s %r" % (self.addr, self.mn or "?" + str(self.why), self.ops)


def _one():
    t = [""] * 256
    for b in range(0, 0x40, 8):
        t[b:b + 6] = ["M", "M", "M", "M", "b", "z"]
    for p in (0x0F, 0x26, 0x2E, 0x36, 0x3E, 0x64, 0x65, 0x66, 0x67, 0xF0, 0xF2, 0xF3):
        t[p] = None
    for lo, hi, k in ((0x70, 0x80, "b"), (0x84, 0x90, "M"), (0xA0, 0xA4, "a"), (0xB0, 0xB8, "b"), (0xB8, 0xC0, "z"),
                      (0xD0, 0xD4, "M"), (0xD8, 0xE0, "M"), (0xE0, 0xE8, "b")):
        t[lo:hi] = [k] * (hi - lo)
    for o, k in ((0x62, "M"), (0x63, "M"), (0x68, "z"), (0x69, "Mz"), (0x6A, "b"), (0x6B, "Mb"), (0x80, "Mb"),
                 (0x81, "Mz"), (0x82, "Mb"), (0x83, "Mb"), (0x9A, "p"), (0xA8, "b"), (0xA9, "z"), (0xC0, "Mb"),
                 (0xC1, "Mb"), (0xC2, "w"), (0xC4, "M"), (0xC5, "M"), (0xC6, "Mb"), (0xC7, "Mz"), (0xC8, "e"),
                 (0xCA, "w"), (0xCD, "b"), (0xD4, "b"), (0xD5, "b"), (0xE8, "z"), (0xE9, "z"), (0xEA, "p"),
                 (0xEB, "b"), (0xF6, "M"), (0xF7, "M"), (0xFE, "M"), (0xFF, "M")):
        t[o] = k
    return t


def _two():
    t = [None] * 256
    for lo, hi, k in ((0x00, 0x04, "M"), (0x10, 0x18, "M"), (0x18, 0x20, "M"), (0x20, 0x24, "M"), (0x28, 0x30, "M"),
                      (0x30, 0x36, ""), (0x40, 0x70, "M"), (0x71, 0x74, "Mb"), (0x74, 0x77, "M"), (0x80, 0x90, "z"),
                      (0x90, 0xA0, "M"), (0xB0, 0xB8, "M"), (0xBB, 0xC0, "M"), (0xC8, 0xD0, ""), (0xD0, 0x100, "M")):
        t[lo:hi] = [k] * (hi - lo)
    for o, k in ((0x06, ""), (0x08, ""), (0x09, ""), (0x0B, ""), (0x0D, "M"), (0x70, "Mb"), (0x77, ""), (0x7E, "M"),
                 (0x7F, "M"), (0xA0, ""), (0xA1, ""), (0xA2, ""), (0xA3, "M"), (0xA4, "Mb"), (0xA5, "M"), (0xA8, ""),
                 (0xA9, ""), (0xAB, "M"), (0xAC, "Mb"), (0xAD, "M"), (0xAE, "M"), (0xAF, "M"), (0xBA, "Mb"),
                 (0xC0, "M"), (0xC1, "M"), (0xC2, "Mb"), (0xC3, "M"), (0xC4, "Mb"), (0xC5, "Mb"), (0xC6, "Mb"),
                 (0xC7, "M")):
        t[o] = k
    return t


ONE, TWO = _one(), _two()


def _modrm(buf, p, a16):
    m = buf[p]
    p += 1
    mod, reg, rm = m >> 6, (m >> 3) & 7, m & 7
    if mod == 3:
        return p, reg, ("r", rm), m
    if a16:
        return p + (2 if (mod == 0 and rm == 6) or mod == 2 else 1 if mod == 1 else 0), reg, None, m
    base, index, scale, disp = rm, None, 1, 0
    if rm == 4:
        s = buf[p]
        p += 1
        scale, index, base = 1 << (s >> 6), (s >> 3) & 7, s & 7
        if index == 4:
            index = None
    if base == 5 and mod == 0:
        base, disp = None, struct.unpack_from("<I", buf, p)[0]
        p += 4
    elif mod == 1:
        disp = struct.unpack_from("<b", buf, p)[0] & 0xFFFFFFFF
        p += 1
    elif mod == 2:
        disp = struct.unpack_from("<I", buf, p)[0]
        p += 4
    return p, reg, ("m", base, index, scale, disp), m


def decode(buf, pos, addr):
    """The instruction at buf[pos] (guest address addr). Raises Undecodable for bytes outside the opcode maps."""
    ins = Insn()
    ins.addr, ins.mn, ins.ops, ins.why, ins.stop = addr, None, (), None, False
    p, opsize, a16, seg, rep, lock = pos, 32, False, None, None, False
    while True:
        b = buf[p]
        if b == 0x66:
            opsize = 16
        elif b == 0x67:
            a16 = True
        elif b in SEGP:
            seg = SEGP[b]
        elif b == 0xF0:
            lock = True
        elif b in (0xF2, 0xF3):
            rep = b
        else:
            break
        p += 1
        if p - pos > 8:
            raise Undecodable("%08x: prefix run" % addr)
    op = buf[p]
    p += 1
    two = op == 0x0F
    if two:
        op = buf[p]
        p += 1
    kind = (TWO if two else ONE)[op]
    if kind is None:
        raise Undecodable("%08x: opcode %s%02x" % (addr, "0f " if two else "", op))
    reg, rm, modrm = 0, None, None
    if "M" in kind:
        p, reg, rm, modrm = _modrm(buf, p, a16)
    if not two and op in (0xF6, 0xF7) and reg < 2:
        kind += "b" if op == 0xF6 else "z"
    if not two and op in (0xC6, 0xC7) and reg != 0:  # not an instruction: the walk has run into data
        raise Undecodable("%08x: opcode %02x /%d" % (addr, op, reg))
    imm = 0
    for k in kind:
        n = {"b": 1, "w": 2, "z": opsize // 8, "a": 2 if a16 else 4, "p": 2 + opsize // 8, "e": 3, "M": 0}[k]
        if n:
            imm = int.from_bytes(buf[p:p + n], "little")
            p += n
    ins.size = p - pos
    if ins.size > 15 or p > len(buf):
        raise Undecodable("%08x: runs past 15 bytes or the image" % addr)
    ins.stop = (not two and op in opnames.STOPS) or (two and op == 0x0B)
    ins.rep, ins.table, ins.fx = rep, None, None
    if a16 or seg == "gs":  # lock changes nothing: guest threads are fibers switched only at kernel calls
        ins.why = "gs: segment override" if seg == "gs" else "16-bit addressing"
        return ins
    if not rep:
        _meaning(ins, two, op, reg, rm, imm, opsize)
    if ins.mn is None:
        decode_ext.meaning(ins, two, op, reg, rm, imm, opsize, rep)
    if ins.mn is None and ins.why is None:
        ins.why = opnames.name(two, op, reg, modrm, rep)
    elif seg == "fs" and ins.mn != "lea":  # cs ds es ss change nothing in the flat model; fs has its own base
        if ins.mn in decode_ext.STRING.values():
            ins.mn, ins.why = None, "fs: segment override"
        else:
            ins.ops = tuple(o + (True,) if isinstance(o, tuple) and o[0] == "m" else o for o in ins.ops)
    return ins


def _sx(v, bits, to=32):
    return (v - (1 << bits) if v >> (bits - 1) else v) & MASK[to]


def _meaning(ins, two, op, reg, rm, imm, osz):
    """Set ins.mn and ins.ops for the translated subset; leave mn None otherwise."""
    def E(bits):
        return ("r", rm[1], bits) if rm[0] == "r" else rm + (bits,)

    def G(bits):
        return ("r", reg, bits)

    def R(r, bits):
        return ("r", r, bits)

    def I(v, bits):
        return ("i", v & MASK[bits], bits)

    def set_(mn, *ops):
        ins.mn, ins.ops = mn, ops

    w = osz if op & 1 else 8
    rel = lambda bits: ("j", (ins.addr + ins.size + _sx(imm, bits)) & 0xFFFFFFFF)  # noqa: E731
    if two:
        if 0x80 <= op <= 0x8F and osz == 32:
            set_("j" + CC[op & 15], rel(32))
        elif 0x90 <= op <= 0x9F:
            set_("set" + CC[op & 15], E(8))
        elif 0x40 <= op <= 0x4F:
            set_("cmov" + CC[op & 15], G(osz), E(osz))
        elif op == 0xAF:
            set_("imul", G(osz), E(osz))
        elif op in (0xB6, 0xB7, 0xBE, 0xBF):
            set_("movzx" if op < 0xB8 else "movsx", G(osz), E(16 if op & 1 else 8))
        return
    if op < 0x40 and (op & 7) < 6:
        f = op & 7
        set_(ALU[op >> 3], *((E(w), G(w)) if f < 2 else (G(w), E(w)) if f < 4 else (R(0, w), I(imm, w))))
    elif 0x40 <= op <= 0x4F:
        set_("inc" if op < 0x48 else "dec", R(op & 7, osz))
    elif 0x50 <= op <= 0x5F and osz == 32:
        set_("push" if op < 0x58 else "pop", R(op & 7, 32))
    elif op in (0x68, 0x6A) and osz == 32:
        set_("push", I(imm if op == 0x68 else _sx(imm, 8), 32))
    elif op in (0x69, 0x6B):
        set_("imul", G(osz), E(osz), I(imm if op == 0x69 else _sx(imm, 8), osz))
    elif 0x70 <= op <= 0x7F:
        set_("j" + CC[op & 15], rel(8))
    elif op in (0x80, 0x81, 0x83):
        set_(ALU[reg], E(w), I(_sx(imm, 8) if op == 0x83 else imm, w))
    elif op in (0x84, 0x85):
        set_("test", E(w), G(w))
    elif op in (0x86, 0x87):
        set_("xchg", E(w), G(w))
    elif op in (0x88, 0x89):
        set_("mov", E(w), G(w))
    elif op in (0x8A, 0x8B):
        set_("mov", G(w), E(w))
    elif op == 0x8D and rm[0] == "m":
        set_("lea", G(osz), E(osz))
    elif op == 0x8F and reg == 0 and osz == 32:
        set_("pop", E(32))
    elif op == 0x90:
        set_("nop")
    elif 0x91 <= op <= 0x97:
        set_("xchg", R(0, osz), R(op & 7, osz))
    elif op in (0x98, 0x99):
        set_({(0x98, 32): "cwde", (0x98, 16): "cbw", (0x99, 32): "cdq", (0x99, 16): "cwd"}[op, osz])
    elif 0xA0 <= op <= 0xA3:
        mem = ("m", None, None, 1, imm, w)
        set_("mov", *((R(0, w), mem) if op < 0xA2 else (mem, R(0, w))))
    elif op in (0xA8, 0xA9):
        set_("test", R(0, w), I(imm, w))
    elif 0xB0 <= op <= 0xBF:
        bits = 8 if op < 0xB8 else osz
        set_("mov", R(op & 7, bits), I(imm, bits))
    elif op in (0xC0, 0xC1, 0xD0, 0xD1, 0xD2, 0xD3):
        set_(SHIFT[reg], E(w), I(imm, 8) if op < 0xC2 else I(1, 8) if op < 0xD2 else R(1, 8))
    elif op in (0xC2, 0xC3):
        set_("ret", I(imm, 16))
    elif op in (0xC6, 0xC7) and reg == 0:
        set_("mov", E(w), I(imm, w))
    elif op == 0xC9:
        set_("leave")
    elif op == 0xE8 and osz == 32:
        set_("call", rel(32))
    elif op in (0xE9, 0xEB) and osz == 32:
        set_("jmp", rel(32 if op == 0xE9 else 8))
    elif op in (0xF6, 0xF7) and reg != 1:
        mn = ("test", None, "not", "neg", "mul", "imul", "div", "idiv")[reg]
        set_(mn, *((E(w), I(imm, w)) if reg == 0 else (E(w),)))
    elif op in (0xFE, 0xFF) and reg < 2:
        set_("inc" if reg == 0 else "dec", E(w))
    elif op == 0xFF and reg in (2, 4, 6) and osz == 32:
        set_(("call", "jmp", "push")[reg // 2 - 1], E(32))
