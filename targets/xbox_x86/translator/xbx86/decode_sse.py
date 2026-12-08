"""Meaning of the SSE1 instructions (0F map, with the F3 prefix for the scalar forms). Operands: ("x", n) is an xmm
register; a memory operand's width is 32 for a scalar and 128 for a packed form (64 for movlps/movhps). MMX forms
(cvtpi2ps and the like), the approximate reciprocals (rcpps, rsqrtps: table results of the Pentium III, not IEEE)
and ldmxcsr/stmxcsr stay untranslated and are named by opnames. No SSE2 exists on this console."""

ARITH = {0x51: "sqrt", 0x58: "add", 0x59: "mul", 0x5C: "sub", 0x5D: "min", 0x5E: "div", 0x5F: "max"}
LOGIC = {0x54: "andps", 0x55: "andnps", 0x56: "orps", 0x57: "xorps"}


def meaning(ins, op, reg, rm, imm, osz, rep):
    if osz != 32 or rep == 0xF2 or rm is None:
        return
    scalar = rep == 0xF3
    X = ("x", reg)

    def E(bits):
        return ("x", rm[1]) if rm[0] == "r" else rm + (bits,)

    def set_(mn, *ops):
        ins.mn, ins.ops = mn, ops

    w = 32 if scalar else 128
    if op in (0x10, 0x11):
        set_("movss" if scalar else "movups", *((X, E(w)) if op == 0x10 else (E(w), X)))
    elif op in (0x28, 0x29) and not scalar:
        set_("movaps", *((X, E(128)) if op == 0x28 else (E(128), X)))
    elif op == 0x2B and not scalar and rm[0] == "m":
        set_("movaps", E(128), X)  # movntps: the same store
    elif op in (0x12, 0x16) and not scalar:
        reg_form = rm[0] == "r"
        set_(("movhlps" if op == 0x12 else "movlhps") if reg_form else ("movlps" if op == 0x12 else "movhps"), X, E(64))
    elif op in (0x13, 0x17) and not scalar and rm[0] == "m":
        set_("movlps" if op == 0x13 else "movhps", E(64), X)
    elif op in (0x14, 0x15) and not scalar:
        set_("unpcklps" if op == 0x14 else "unpckhps", X, E(128))
    elif op in ARITH:
        set_(ARITH[op] + ("ss" if scalar else "ps"), X, E(w))
    elif op in LOGIC and not scalar:
        set_(LOGIC[op], X, E(128))
    elif op in (0x2E, 0x2F) and not scalar:
        set_("ucomiss" if op == 0x2E else "comiss", X, E(32))
    elif op == 0x2A and scalar:
        set_("cvtsi2ss", X, ("r", rm[1], 32) if rm[0] == "r" else rm + (32,))
    elif op in (0x2C, 0x2D) and scalar:
        set_("cvttss2si" if op == 0x2C else "cvtss2si", ("r", reg, 32), E(32))
    elif op == 0xC2:
        set_("cmpss" if scalar else "cmpps", X, E(w), ("i", imm & 0xFF, 8))
    elif op == 0xC6 and not scalar:
        set_("shufps", X, E(128), ("i", imm & 0xFF, 8))
    elif op == 0x50 and not scalar and rm[0] == "r":
        set_("movmskps", ("r", reg, 32), ("x", rm[1]))
    elif op == 0x18 and rm[0] == "m":
        set_("nop")  # prefetch: no architectural effect
    elif op == 0xAE and reg == 7 and rm[0] == "r":
        set_("nop")  # sfence
