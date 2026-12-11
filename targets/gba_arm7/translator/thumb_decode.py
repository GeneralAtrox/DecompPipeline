"""Decodes one 16-bit ARMv4T Thumb instruction (ARM7TDMI formats 1-19) into the insn.Insn of the ARM operation it is
defined as: shifts, ADD/SUB, MOV/CMP/ADD/SUB immediate, the 16 ALU ops (NEG is RSB #0, MUL sets N/Z), hi-register
ADD/CMP/MOV and BX, PC-relative LDR, register/immediate/SP-relative loads and stores (LDRH, LDSB, LDSH), ADD PC/SP,
ADD SP, PUSH/POP, LDMIA/STMIA, conditional B, SWI, B and the two-halfword BL. A BL needs the following halfword
(nxt); a lone BL half decodes as "undef".

    from thumb_decode import decode_thumb; decode_thumb(0x1888, 0x08000100)   # adds r0, r1, r2

Nearest existing: arm_decode.py (this folder) - ARM state only; no Thumb decoder exists elsewhere in the kit.
"""
from insn import (Insn, AND, EOR, SUB, RSB, ADD, ADC, SBC, TST, CMP, CMN, ORR, MOV, BIC, MVN,
                  LSL, LSR, ASR, ROR, SP, PC, sext)

ALU4 = [AND, EOR, ("sh", LSL), ("sh", LSR), ("sh", ASR), ADC, SBC, ("sh", ROR), TST, "neg", CMP, CMN, ORR, "mul",
        BIC, MVN]
M3 = [MOV, CMP, ADD, SUB]


def _dp(i, op, rd, rn, op2, s):
    i.kind, i.op, i.rd, i.rn, i.op2, i.s = "dp", op, rd, rn, op2, s
    return i


def _mem(i, load, width, signed, rd, rn, off):
    i.kind, i.load, i.width, i.signed, i.rd, i.rn, i.op2 = "mem", load, width, signed, rd, rn, off
    i.pre, i.up, i.wb = True, True, False
    return i


def _block(i, load, rn, rlist, pre, up):
    i.kind, i.load, i.rn, i.rlist, i.pre, i.up, i.wb = "block", load, rn, rlist, pre, up, True
    if rlist == 0:
        i.kind = "undef"
    return i


def decode_thumb(h, addr, nxt=None):
    h &= 0xFFFF
    i = Insn(addr, 2, True, pc=addr + 4, pcmode="thumb", store_pc=addr + 4)
    rd, rs = h & 7, (h >> 3) & 7
    top3 = h >> 13
    if top3 == 0:
        op = (h >> 11) & 3
        if op == 3:                                   # format 2: add/sub register or 3-bit immediate
            v = (h >> 6) & 7
            op2 = ("imm", v, None) if h & 0x400 else ("reg", v, LSL, 0)
            return _dp(i, SUB if h & 0x200 else ADD, rd, rs, op2, True)
        n = (h >> 6) & 31                             # format 1: move shifted register
        if n == 0 and op in (LSR, ASR):
            n = 32
        return _dp(i, MOV, rd, 0, ("reg", rs, op, n), True)
    if top3 == 1:                                     # format 3: mov/cmp/add/sub immediate
        r = (h >> 8) & 7
        return _dp(i, M3[(h >> 11) & 3], r, r, ("imm", h & 0xFF, None), True)
    if h >> 10 == 0b010000:                           # format 4: ALU operations
        a = ALU4[(h >> 6) & 15]
        if isinstance(a, tuple):
            return _dp(i, MOV, rd, 0, ("rs", rd, a[1], rs), True)
        if a == "neg":
            return _dp(i, RSB, rd, rs, ("imm", 0, None), True)
        if a == "mul":
            i.kind, i.s, i.rd, i.rm, i.rs = "mul", True, rd, rs, rd
            return i
        if a in (TST, CMP, CMN):
            return _dp(i, a, 0, rd, ("reg", rs, LSL, 0), True)
        if a == MVN:
            return _dp(i, a, rd, 0, ("reg", rs, LSL, 0), True)
        return _dp(i, a, rd, rd, ("reg", rs, LSL, 0), True)
    if h >> 10 == 0b010001:                           # format 5: hi-register ops and BX
        op = (h >> 8) & 3
        hs, hd = rs | ((h >> 3) & 8), rd | ((h >> 4) & 8)
        if op == 3:
            i.kind, i.rm, i.pcmode = "bx", hs, "bx"
            return i
        if op == 1:
            return _dp(i, CMP, 0, hd, ("reg", hs, LSL, 0), True)
        return _dp(i, ADD if op == 0 else MOV, hd, hd, ("reg", hs, LSL, 0), False)
    if h >> 11 == 0b01001:                            # format 6: PC-relative load
        i.pc = (addr + 4) & ~3
        return _mem(i, True, 4, False, (h >> 8) & 7, PC, ("imm", (h & 0xFF) * 4, None))
    if h >> 12 == 0b0101:
        ro = (h >> 6) & 7
        off = ("reg", ro, LSL, 0)
        if not h & 0x200:                             # format 7: register offset word/byte
            return _mem(i, bool(h & 0x800), 1 if h & 0x400 else 4, False, rd, rs, off)
        hs = (h >> 10) & 3                            # format 8: sign-extended byte/halfword
        load, width, signed = [(False, 2, False), (True, 1, True), (True, 2, False), (True, 2, True)][hs]
        return _mem(i, load, width, signed, rd, rs, off)
    if top3 == 3:                                     # format 9: immediate offset word/byte
        byte = bool(h & 0x1000)
        n = (h >> 6) & 31
        return _mem(i, bool(h & 0x800), 1 if byte else 4, False, rd, rs, ("imm", n if byte else n * 4, None))
    if h >> 12 == 0b1000:                             # format 10: halfword immediate offset
        return _mem(i, bool(h & 0x800), 2, False, rd, rs, ("imm", ((h >> 6) & 31) * 2, None))
    if h >> 12 == 0b1001:                             # format 11: SP-relative
        return _mem(i, bool(h & 0x800), 4, False, (h >> 8) & 7, SP, ("imm", (h & 0xFF) * 4, None))
    if h >> 12 == 0b1010:                             # format 12: load address
        if not h & 0x800:
            i.pc = (addr + 4) & ~3
        return _dp(i, ADD, (h >> 8) & 7, SP if h & 0x800 else PC, ("imm", (h & 0xFF) * 4, None), False)
    if h >> 8 == 0b10110000:                          # format 13: add offset to SP
        return _dp(i, SUB if h & 0x80 else ADD, SP, SP, ("imm", (h & 0x7F) * 4, None), False)
    if h >> 12 == 0b1011 and (h >> 9) & 3 == 2:       # format 14: push/pop
        rl = h & 0xFF
        if h & 0x800:
            return _block(i, True, SP, rl | (0x8000 if h & 0x100 else 0), False, True)
        return _block(i, False, SP, rl | (0x4000 if h & 0x100 else 0), True, False)
    if h >> 12 == 0b1100:                             # format 15: multiple load/store
        return _block(i, bool(h & 0x800), (h >> 8) & 7, h & 0xFF, False, True)
    if h >> 12 == 0b1101:
        c = (h >> 8) & 15
        if c == 15:                                   # format 17: software interrupt
            i.kind, i.imm = "swi", h & 0xFF
        elif c != 14:                                 # format 16: conditional branch
            i.kind, i.cond, i.tthumb = "b", c, True
            i.target = (addr + 4 + sext(h, 8) * 2) & 0xFFFFFFFF
        return i
    if h >> 11 == 0b11100:                            # format 18: unconditional branch
        i.kind, i.tthumb = "b", True
        i.target = (addr + 4 + sext(h, 11) * 2) & 0xFFFFFFFF
        return i
    if h >> 11 == 0b11110 and nxt is not None and (nxt >> 11) == 0b11111:   # format 19: long branch with link
        i.kind, i.size, i.link, i.tthumb = "b", 4, True, True
        i.target = (addr + 4 + (sext(h, 11) << 12) + ((nxt & 0x7FF) << 1)) & 0xFFFFFFFF
        return i
    return i

