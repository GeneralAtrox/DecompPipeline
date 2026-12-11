"""Decodes one 32-bit ARMv4T (ARM7TDMI, ARM state) instruction word into an insn.Insn: data processing with the
barrel shifter, MUL/MLA, UMULL/SMULL/UMLAL/SMLAL, LDR/STR(B), LDRH/STRH/LDRSB/LDRSH, LDM/STM, SWP(B), B/BL, BX, SWI,
MRS/MSR. Coprocessor, ARMv5 and condition 1111 encodings decode as kind "undef" (the GBA has no coprocessor).

    from arm_decode import decode_arm; decode_arm(0xE0910002, 0x08000000)   # adds r0, r1, r2

Nearest existing: tools/arm7_translate.py - ARM-state only, decodes bit fields inline inside its C emitter for the
AICA driver's interpreter accounting; no halfword/long-multiply forms, nothing an oracle can share.
"""
from insn import Insn, LSL, LSR, ASR, ROR, RRX, NO_WRITE, PC, sext, ror


def _shifted(w):
    rm, t = w & 15, (w >> 5) & 3
    if w & 0x10:
        return ("rs", rm, t, (w >> 8) & 15)
    n = (w >> 7) & 31
    if n == 0:
        if t in (LSR, ASR):
            n = 32
        elif t == ROR:
            t, n = RRX, 1
    return ("reg", rm, t, n)


def _rot_imm(w):
    rot = (w >> 8) & 15
    v = ror(w & 0xFF, rot * 2)
    return ("imm", v, (v >> 31) if rot else None)


def _bit(w, n):
    return bool((w >> n) & 1)


def decode_arm(w, addr):
    w &= 0xFFFFFFFF
    i = Insn(addr, 4, False, cond=w >> 28, pc=addr + 8, pcmode="arm", store_pc=addr + 12)
    if i.cond == 15:
        return i
    if w & 0x0FFFFFF0 == 0x012FFF10:
        i.kind, i.rm, i.pcmode = "bx", w & 15, "bx"
        return i
    if w & 0x0FC000F0 == 0x00000090:
        i.kind, i.acc, i.s = "mul", _bit(w, 21), _bit(w, 20)
        i.rd, i.rn, i.rs, i.rm = (w >> 16) & 15, (w >> 12) & 15, (w >> 8) & 15, w & 15
        return i
    if w & 0x0F8000F0 == 0x00800090:
        i.kind, i.signed, i.acc, i.s = "mull", _bit(w, 22), _bit(w, 21), _bit(w, 20)
        i.rn, i.rd, i.rs, i.rm = (w >> 16) & 15, (w >> 12) & 15, (w >> 8) & 15, w & 15   # rn = RdHi, rd = RdLo
        return i
    if w & 0x0FB00FF0 == 0x01000090:
        i.kind, i.width, i.load = "swp", 1 if _bit(w, 22) else 4, True
        i.rn, i.rd, i.rm = (w >> 16) & 15, (w >> 12) & 15, w & 15
        return i
    if w & 0x0E000090 == 0x00000090 and w & 0x60:
        return _halfword(i, w)
    if (w >> 26) & 3 == 0:
        return _data(i, w)
    if (w >> 26) & 3 == 1:
        if _bit(w, 25) and _bit(w, 4):
            return i
        i.kind, i.load, i.width = "mem", _bit(w, 20), 1 if _bit(w, 22) else 4
        i.pre, i.up = _bit(w, 24), _bit(w, 23)
        i.wb = _bit(w, 21) or not i.pre
        i.rn, i.rd = (w >> 16) & 15, (w >> 12) & 15
        i.op2 = _shifted(w) if _bit(w, 25) else ("imm", w & 0xFFF, None)
        return i
    top = (w >> 25) & 7
    if top == 4:
        i.kind, i.pre, i.up, i.user = "block", _bit(w, 24), _bit(w, 23), _bit(w, 22)
        i.wb, i.load, i.rn, i.rlist = _bit(w, 21), _bit(w, 20), (w >> 16) & 15, w & 0xFFFF
        if i.rlist == 0:
            i.kind = "undef"
        return i
    if top == 5:
        i.kind, i.link = "b", _bit(w, 24)
        i.target = (addr + 8 + (sext(w, 24) << 2)) & 0xFFFFFFFF
        return i
    if (w >> 24) & 15 == 15:
        i.kind, i.imm = "swi", (w >> 16) & 0xFF   # the GBA BIOS reads the comment's top byte in ARM state
    return i


def _halfword(i, w):
    sh, load = (w >> 5) & 3, _bit(w, 20)
    if not load and sh != 1:
        return i                              # LDRD/STRD are ARMv5E
    i.kind, i.load, i.width, i.signed = "mem", load, 2 if sh in (1, 3) else 1, sh >= 2
    i.pre, i.up = _bit(w, 24), _bit(w, 23)
    i.wb = _bit(w, 21) or not i.pre
    i.rn, i.rd = (w >> 16) & 15, (w >> 12) & 15
    i.op2 = ("imm", ((w >> 4) & 0xF0) | (w & 15), None) if _bit(w, 22) else ("reg", w & 15, LSL, 0)
    return i


def _data(i, w):
    op, s = (w >> 21) & 15, _bit(w, 20)
    if op in NO_WRITE and not s:
        if w & 0x0FBF0FFF == 0x010F0000:
            i.kind, i.spsr, i.rd = "mrs", _bit(w, 22), (w >> 12) & 15
        elif w & 0x0DB0F000 == 0x0120F000:
            i.kind, i.spsr, i.imm = "msr", _bit(w, 22), (w >> 16) & 15
            i.op2 = _rot_imm(w) if _bit(w, 25) else ("reg", w & 15, LSL, 0)
        return i
    i.kind, i.op, i.s = "dp", op, s
    i.rn, i.rd = (w >> 16) & 15, (w >> 12) & 15
    i.op2 = _rot_imm(w) if _bit(w, 25) else _shifted(w)
    if i.op2[0] == "rs":
        i.pc = i.addr + 12                     # a register-specified shift reads r15 one fetch later
    if i.rd == PC and i.s and op not in NO_WRITE:
        i.kind = "undef"                       # movs pc, lr: exception return, BIOS territory
    return i
