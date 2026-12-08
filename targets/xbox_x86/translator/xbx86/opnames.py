"""Names of the instructions the decoder measures but the lifter does not translate yet: they name the blockers in
the work order ("not translated: fld"). Written from the Intel opcode map; no decoder library is used."""

ONE = {0x06: "push es", 0x07: "pop es", 0x0E: "push cs", 0x16: "push ss", 0x17: "pop ss", 0x1E: "push ds",
       0x1F: "pop ds", 0x27: "daa", 0x2F: "das", 0x37: "aaa", 0x3F: "aas", 0x60: "pushad", 0x61: "popad",
       0x62: "bound", 0x63: "arpl", 0x6C: "insb", 0x6D: "insd", 0x6E: "outsb", 0x6F: "outsd", 0x82: "alu 82",
       0x8C: "mov sreg", 0x8E: "mov sreg", 0x9A: "call far", 0x9B: "wait", 0x9C: "pushfd", 0x9D: "popfd",
       0x9E: "sahf", 0x9F: "lahf", 0xA4: "movsb", 0xA5: "movsd", 0xA6: "cmpsb", 0xA7: "cmpsd", 0xAA: "stosb",
       0xAB: "stosd", 0xAC: "lodsb", 0xAD: "lodsd", 0xAE: "scasb", 0xAF: "scasd", 0xC4: "les", 0xC5: "lds",
       0xC8: "enter", 0xCA: "retf", 0xCB: "retf", 0xCC: "int3", 0xCD: "int", 0xCE: "into", 0xCF: "iretd",
       0xD4: "aam", 0xD5: "aad", 0xD6: "salc", 0xD7: "xlatb", 0xE0: "loopne", 0xE1: "loope", 0xE2: "loop",
       0xE3: "jecxz", 0xE4: "in", 0xE5: "in", 0xE6: "out", 0xE7: "out", 0xEA: "jmp far", 0xEC: "in", 0xED: "in",
       0xEE: "out", 0xEF: "out", 0xF4: "hlt", 0xF5: "cmc", 0xF8: "clc", 0xF9: "stc", 0xFA: "cli", 0xFB: "sti",
       0xFC: "cld", 0xFD: "std"}
STOPS = {0xCA, 0xCB, 0xCC, 0xCF, 0xEA, 0xF4}  # one-byte opcodes after which execution does not fall through
TWO = {0x00: "sldt group", 0x01: "sgdt group", 0x02: "lar", 0x03: "lsl", 0x06: "clts", 0x08: "invd", 0x09: "wbinvd",
       0x0B: "ud2", 0x18: "prefetch", 0x20: "mov cr", 0x21: "mov dr", 0x22: "mov cr", 0x23: "mov dr", 0x30: "wrmsr",
       0x31: "rdtsc", 0x32: "rdmsr", 0x33: "rdpmc", 0x34: "sysenter", 0x35: "sysexit", 0x77: "emms",
       0xA0: "push fs", 0xA1: "pop fs", 0xA2: "cpuid", 0xA3: "bt", 0xA4: "shld", 0xA5: "shld", 0xA8: "push gs",
       0xA9: "pop gs", 0xAB: "bts", 0xAC: "shrd", 0xAD: "shrd", 0xAE: "fxsave group", 0xB0: "cmpxchg",
       0xB1: "cmpxchg", 0xB2: "lss", 0xB3: "btr", 0xB4: "lfs", 0xB5: "lgs", 0xBA: "bt group", 0xBB: "btc",
       0xBC: "bsf", 0xBD: "bsr", 0xC0: "xadd", 0xC1: "xadd", 0xC7: "cmpxchg8b"}
ARITH = ("fadd", "fmul", "fcom", "fcomp", "fsub", "fsubr", "fdiv", "fdivr")
IARITH = ("fiadd", "fimul", "ficom", "ficomp", "fisub", "fisubr", "fidiv", "fidivr")
X87_MEM = {0xD8: ARITH, 0xD9: ("fld", "x87 d9/1", "fst", "fstp", "fldenv", "fldcw", "fnstenv", "fnstcw"),
           0xDA: IARITH, 0xDB: ("fild", "fisttp", "fist", "fistp", "x87 db/4", "fld m80", "x87 db/6", "fstp m80"),
           0xDC: ARITH, 0xDD: ("fld", "fisttp", "fst", "fstp", "frstor", "x87 dd/5", "fnsave", "fnstsw"),
           0xDE: IARITH, 0xDF: ("fild", "fisttp", "fist", "fistp", "fbld", "fild m64", "fbstp", "fistp m64")}
X87_REG = {0xD8: ARITH, 0xDC: ("fadd", "fmul", "fcom", "fcomp", "fsubr", "fsub", "fdivr", "fdiv"),
           0xDA: ("fcmovb", "fcmove", "fcmovbe", "fcmovu", "x87 da e0", "fucompp", "x87 da f0", "x87 da f8"),
           0xDB: ("fcmovnb", "fcmovne", "fcmovnbe", "fcmovnu", "fnclex/fninit", "fucomi", "fcomi", "x87 db f8"),
           0xDD: ("ffree", "x87 dd c8", "fst", "fstp", "fucom", "fucomp", "x87 dd f0", "x87 dd f8"),
           0xDE: ("faddp", "fmulp", "x87 de d0", "fcompp", "fsubrp", "fsubp", "fdivrp", "fdivp"),
           0xDF: ("x87 df c0", "x87 df c8", "x87 df d0", "x87 df d8", "fnstsw ax", "fucomip", "fcomip", "x87 df f8")}
D9_REG = {0xD0: "fnop", 0xE0: "fchs", 0xE1: "fabs", 0xE4: "ftst", 0xE5: "fxam", 0xE8: "fld1", 0xE9: "fldl2t",
          0xEA: "fldl2e", 0xEB: "fldpi", 0xEC: "fldlg2", 0xED: "fldln2", 0xEE: "fldz", 0xF0: "f2xm1", 0xF1: "fyl2x",
          0xF2: "fptan", 0xF3: "fpatan", 0xF4: "fxtract", 0xF5: "fprem1", 0xF6: "fdecstp", 0xF7: "fincstp",
          0xF8: "fprem", 0xF9: "fyl2xp1", 0xFA: "fsqrt", 0xFB: "fsincos", 0xFC: "frndint", 0xFD: "fscale",
          0xFE: "fsin", 0xFF: "fcos"}
GROUP = {0xF6: ("test", "test f6/1", "not", "neg", "mul", "imul", "div", "idiv"),
         0xFF: ("inc", "dec", "call", "call far", "jmp", "jmp far", "push", "ff/7")}


SSE = {0x10: "movups", 0x11: "movups", 0x12: "movlps", 0x13: "movlps", 0x14: "unpcklps", 0x15: "unpckhps",
       0x16: "movhps", 0x17: "movhps", 0x28: "movaps", 0x29: "movaps", 0x2A: "cvtpi2ps", 0x2B: "movntps",
       0x2C: "cvttps2pi", 0x2D: "cvtps2pi", 0x2E: "ucomiss", 0x2F: "comiss", 0x50: "movmskps", 0x51: "sqrtps",
       0x52: "rsqrtps", 0x53: "rcpps", 0x54: "andps", 0x55: "andnps", 0x56: "orps", 0x57: "xorps", 0x58: "addps",
       0x59: "mulps", 0x5C: "subps", 0x5D: "minps", 0x5E: "divps", 0x5F: "maxps", 0xC2: "cmpps", 0xC6: "shufps"}
SSE_F3 = {"movups": "movss", "cvtpi2ps": "cvtsi2ss", "cvttps2pi": "cvttss2si", "cvtps2pi": "cvtss2si"}


def name(two, op, reg, modrm, rep):
    """The mnemonic (or family) of an untranslated instruction. modrm: its ModRM byte or None."""
    pre = {0xF3: "rep ", 0xF2: "repne "}.get(rep, "")
    if two:
        if op in TWO:
            return TWO[op]
        if op in SSE:
            n = SSE[op]
            return n if rep != 0xF3 else SSE_F3.get(n, n[:-2] + "ss")
        if 0x60 <= op <= 0x7F or op >= 0xD0 or op in (0xC4, 0xC5):
            return "mmx 0f%02x" % op
        return "op 0f%02x" % op
    if 0xD8 <= op <= 0xDF:
        if modrm < 0xC0:
            return X87_MEM[op][reg]
        if op == 0xD9:
            return "fld" if modrm < 0xC8 else "fxch" if modrm < 0xD0 else D9_REG.get(modrm, "x87 d9 %02x" % modrm)
        return X87_REG[op][reg]
    if op in (0xF6, 0xF7, 0xFE, 0xFF):
        return GROUP[0xF6 if op < 0xFE else 0xFF][reg]
    return pre + ONE.get(op, "op %02x" % op)
