"""Meaning of the x87 instructions (opcodes D8 to DF, and wait). Written from the Intel opcode map.

Operands: ("st", i) is a stack register; a memory operand carries its width (32 or 64 float, 80 extended, 16/32/64
integer for the fi* forms and fild/fist). Plain integers in ops are counts and switches:
  fld src | fild mem | fst dst, pop | fist mem, pop
  fadd fsub fsubr fmul fdiv fdivr (and fiadd...): dst, src, pop   result = dst op src (the r forms: src op dst)
  fcom src, pops, quiet | ficom mem, pops | fcomi st, pop, quiet | fxch st | fldcw mem | fnstcw mem | fnstsw dst
Every x87 instruction also gets ins.fx = (stack entries it needs, net change of the stack depth), translated or
not; a net of None means its effect on the stack is not modelled (ffree, fninit, fnsave...). func.fdelta uses it
to tell what a callee does to the caller's stack. The transcendental instructions are not translated: the
processor's results are not correctly rounded and no bit-exact rule is published; they are named
"needs transcendental model: <name>". Port builds (XBX86_PORT=1) translate them, and fxtract fprem1 fscale, as
"ftrans" (operand: the D9 byte), which runs in host double precision (runtime/xb_x87_trans.c). wait is a nop: every exception is masked in translated code (fldcw checks).
"""
import os

PORT = os.environ.get("XBX86_PORT") == "1"
ARITH = ("add", "mul", None, None, "sub", "subr", "div", "divr")
ARITH_TO = ("add", "mul", None, None, "subr", "sub", "divr", "div")  # DC, DE register forms: st(i) is the destination
CONST = {0xE8: "fld1", 0xE9: "fldl2t", 0xEA: "fldl2e", 0xEB: "fldpi", 0xEC: "fldlg2", 0xED: "fldln2", 0xEE: "fldz"}
TRANS = {0xF0: ("f2xm1", 1, 0), 0xF1: ("fyl2x", 2, -1), 0xF2: ("fptan", 1, 1), 0xF3: ("fpatan", 2, -1),
         0xF9: ("fyl2xp1", 2, -1), 0xFB: ("fsincos", 1, 1), 0xFE: ("fsin", 1, 0), 0xFF: ("fcos", 1, 0)}
OTHER = {0xF4: (1, 1), 0xF5: (2, 0), 0xFD: (2, 0)}  # fxtract, fprem1, fscale: named by opnames, stack effect only
ST0, ST1 = ("st", 0), ("st", 1)
UNKNOWN = (0, None)
MNEMONICS = ("fld", "fild", "fst", "fist", "fcom", "ficom", "fcomi", "ftst", "fxam", "fxch", "fchs", "fabs", "fsqrt",
             "frndint", "fprem", "ftrans", "fnsave", "frstor", "fldcw", "fnstcw", "fnstsw", "fnclex", "fninit", "fnop", "ffree", *CONST.values(),
             *("f" + a for a in ARITH if a), *("fi" + a for a in ARITH if a))


def meaning(ins, op, reg, rm, osz):
    def set_(mn, need, net, *ops):
        ins.mn, ins.ops, ins.fx = mn, ops, (need, net)

    if op == 0x9B:
        ins.mn = "nop"
        return
    ins.fx = UNKNOWN
    if rm is None:
        return
    if rm[0] == "m":
        def M(bits):
            return rm + (bits,)
        if op in (0xD8, 0xDC, 0xDA, 0xDE):
            bits = {0xD8: 32, 0xDC: 64, 0xDA: 32, 0xDE: 16}[op]
            i = "i" if op in (0xDA, 0xDE) else ""
            if reg in (2, 3):
                set_("f%scom" % i, 1, 2 - reg, M(bits), reg - 2, *(() if i else (0,)))
            else:
                set_("f" + i + ARITH[reg], 1, 0, ST0, M(bits), 0)
        elif reg == 0:
            set_("fld" if op in (0xD9, 0xDD) else "fild", 0, 1, M({0xD9: 32, 0xDB: 32, 0xDD: 64, 0xDF: 16}[op]))
        elif reg in (2, 3):
            set_("fst" if op in (0xD9, 0xDD) else "fist", 1, 2 - reg, M({0xD9: 32, 0xDB: 32, 0xDD: 64, 0xDF: 16}[op]),
                 reg - 2)
        elif (op, reg) == (0xD9, 5):
            set_("fldcw", 0, 0, M(16))
        elif (op, reg) == (0xD9, 7):
            set_("fnstcw", 0, 0, M(16))
        elif (op, reg) == (0xDB, 5):
            set_("fld", 0, 1, M(80))
        elif (op, reg) == (0xDB, 7):
            set_("fst", 1, -1, M(80), 1)
        elif PORT and op == 0xDD and reg in (4, 6):
            set_("frstor" if reg == 4 else "fnsave", 0, None, M(osz))
        elif (op, reg) == (0xDD, 7):
            set_("fnstsw", 0, 0, M(16))
        elif (op, reg) == (0xDF, 5):
            set_("fild", 0, 1, M(64))
        elif (op, reg) == (0xDF, 7):
            set_("fist", 1, -1, M(64), 1)
        elif (op, reg) in ((0xDF, 4), (0xDF, 6)):
            ins.fx = (0, 1) if reg == 4 else (1, -1)  # fbld, fbstp
        return
    i = rm[1]
    sti, b = ("st", i), 0xC0 | reg << 3 | rm[1]
    if op == 0xD8:
        if reg in (2, 3):
            set_("fcom", i + 1, 2 - reg, sti, reg - 2, 0)
        else:
            set_("f" + ARITH[reg], i + 1, 0, ST0, sti, 0)
    elif op in (0xDC, 0xDE):
        pop = int(op == 0xDE)
        if ARITH_TO[reg]:
            set_("f" + ARITH_TO[reg], i + 1, -pop, sti, ST0, pop)
        elif b == 0xD9 and pop:
            set_("fcom", 2, -2, ST1, 2, 0)
    elif op == 0xD9:
        if reg == 0:
            set_("fld", i + 1, 1, sti)
        elif reg == 1:
            set_("fxch", i + 1, 0, sti)
        elif b == 0xD0:
            set_("fnop", 0, 0)
        elif b in (0xE0, 0xE1):
            set_("fchs" if b == 0xE0 else "fabs", 1, 0)
        elif b in (0xE4, 0xE5):
            set_("ftst" if b == 0xE4 else "fxam", 5 - (b & 7), 0)
        elif b in CONST:
            set_(CONST[b], 0, 1)
        elif b in (0xF8, 0xFA, 0xFC):
            set_({0xF8: "fprem", 0xFA: "fsqrt", 0xFC: "frndint"}[b], 2 if b == 0xF8 else 1, 0)
        elif PORT and (b in TRANS or b in OTHER):
            set_("ftrans", *(TRANS[b][1:] if b in TRANS else OTHER[b]), b)
        elif b in TRANS:
            ins.why, ins.fx = "needs transcendental model: " + TRANS[b][0], TRANS[b][1:]
        elif b in OTHER:
            ins.fx = OTHER[b]
    elif op == 0xDA:
        if b == 0xE9:
            set_("fcom", 2, -2, ST1, 2, 1)
        elif reg < 4:
            ins.fx = (i + 1, 0)  # fcmovcc
    elif op == 0xDB:
        if b == 0xE2:
            set_("fnclex", 0, 0)
        elif b == 0xE3:
            set_("fninit", 0, None)
        elif reg in (5, 6):
            set_("fcomi", i + 1, 0, sti, 0, int(reg == 5))
        elif reg < 4:
            ins.fx = (i + 1, 0)
    elif op == 0xDD:
        if reg == 0:
            set_("ffree", 0, None, sti)
        elif reg in (2, 3):
            set_("fst", 1, 2 - reg, sti, reg - 2)
        elif reg in (4, 5):
            set_("fcom", i + 1, 4 - reg, sti, reg - 4, 1)
    elif b == 0xE0:
        set_("fnstsw", 0, 0, ("r", 0, 16))
    elif reg in (5, 6):
        set_("fcomi", i + 1, -1, sti, 1, int(reg == 5))
