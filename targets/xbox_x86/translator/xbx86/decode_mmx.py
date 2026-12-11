"""Meaning of the MMX instructions, the Pentium III's integer additions to them (pavgb, pextrw, pinsrw, pmaxub,
pminsw, pmovmskb, pmulhuw, psadbw, pshufw, maskmovq, movntq) and the SSE1 conversions between xmm and mm (cvtpi2ps,
cvtps2pi, cvttps2pi). 0F map with no prefix only: the 66 forms are SSE2 and the F2/F3 forms other instructions, none
of which this console has. Operands: ("q", n) is an mm register, ("x", n) an xmm register; a memory operand's width
is 64, or 32 for movd and the low unpacks, 16 for pinsrw. A shift by an immediate keeps the mnemonic of the shift by
an mm count; its count operand is ("i", n, 8). Written from the Intel opcode map."""

BINARY = {0x60: "punpcklbw", 0x61: "punpcklwd", 0x62: "punpckldq", 0x63: "packsswb", 0x64: "pcmpgtb", 0x65: "pcmpgtw",
          0x66: "pcmpgtd", 0x67: "packuswb", 0x68: "punpckhbw", 0x69: "punpckhwd", 0x6A: "punpckhdq", 0x6B: "packssdw",
          0x74: "pcmpeqb", 0x75: "pcmpeqw", 0x76: "pcmpeqd", 0xD1: "psrlw", 0xD2: "psrld", 0xD3: "psrlq",
          0xD5: "pmullw",
          0xD8: "psubusb", 0xD9: "psubusw", 0xDA: "pminub", 0xDB: "pand", 0xDC: "paddusb", 0xDD: "paddusw",
          0xDE: "pmaxub", 0xDF: "pandn", 0xE0: "pavgb", 0xE1: "psraw", 0xE2: "psrad", 0xE3: "pavgw", 0xE4: "pmulhuw",
          0xE5: "pmulhw", 0xE8: "psubsb", 0xE9: "psubsw", 0xEA: "pminsw", 0xEB: "por", 0xEC: "paddsb", 0xED: "paddsw",
          0xEE: "pmaxsw", 0xEF: "pxor", 0xF1: "psllw", 0xF2: "pslld", 0xF3: "psllq", 0xF5: "pmaddwd", 0xF6: "psadbw",
          0xF8: "psubb", 0xF9: "psubw", 0xFA: "psubd", 0xFC: "paddb", 0xFD: "paddw", 0xFE: "paddd"}
SHIFT_IMM = {(0x71, 2): "psrlw", (0x71, 4): "psraw", (0x71, 6): "psllw", (0x72, 2): "psrld", (0x72, 4): "psrad",
             (0x72, 6): "pslld", (0x73, 2): "psrlq", (0x73, 6): "psllq"}
LOW = (0x60, 0x61, 0x62)  # the low unpacks read 32 bits of a memory source


def meaning(ins, op, reg, rm, imm, osz, rep):
    if osz != 32 or rep:
        return
    if op == 0x77:
        ins.mn = "emms"
        return
    if rm is None:
        return
    Q, reg_form = ("q", reg), rm[0] == "r"

    def E(bits):
        return ("q", rm[1]) if reg_form else rm + (bits,)

    def set_(mn, *ops):
        ins.mn, ins.ops = mn, ops

    i8 = ("i", imm & 0xFF, 8)
    if op in BINARY:
        set_(BINARY[op], Q, E(32 if op in LOW else 64))
    elif (op, reg) in SHIFT_IMM and reg_form:
        set_(SHIFT_IMM[op, reg], ("q", rm[1]), i8)
    elif op in (0x6F, 0x7F):
        set_("movq", *((Q, E(64)) if op == 0x6F else (E(64), Q)))
    elif op == 0xE7 and not reg_form:
        set_("movq", E(64), Q)  # movntq: the same store
    elif op in (0x6E, 0x7E):
        g = ("r", rm[1], 32) if reg_form else rm + (32,)
        set_("movd", *((Q, g) if op == 0x6E else (g, Q)))
    elif op == 0x70:
        set_("pshufw", Q, E(64), i8)
    elif op == 0xC4:
        set_("pinsrw", Q, ("r", rm[1], 32) if reg_form else rm + (16,), i8)
    elif op == 0xC5 and reg_form:
        set_("pextrw", ("r", reg, 32), ("q", rm[1]), i8)
    elif op == 0xD7 and reg_form:
        set_("pmovmskb", ("r", reg, 32), ("q", rm[1]))
    elif op == 0xF7 and reg_form:
        set_("maskmovq", Q, ("q", rm[1]))
    elif op == 0x2A:
        set_("cvtpi2ps", ("x", reg), E(64))
    elif op in (0x2C, 0x2D):
        set_("cvttps2pi" if op == 0x2C else "cvtps2pi", Q, ("x", rm[1]) if reg_form else rm + (64,))
