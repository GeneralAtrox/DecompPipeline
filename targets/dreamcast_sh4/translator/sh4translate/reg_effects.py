"""Register reads and writes for decoded SH-4 instructions.

Nearest existing: decode.py - describes instruction operands without computing register effects.
"""
from __future__ import annotations

from .decode import CTRL, SYSR, Insn

FRS = tuple(f"fr{k}" for k in range(16))


def F(k):
    return f"fr{k}"


def pair(k):
    """The two single registers of the paired operand k of an SZ=1 move: (bank, first, second). DRk (k even) is
    fr k (the high word) and fr k+1; XDk (k odd) is the back bank's xf k-1 and xf k."""
    return ("fr", k, k + 1) if k % 2 == 0 else ("xf", k - 1, k)


def R(i):
    return f"r{i}"


# ------------------------------------------------------------------------------------------------ register effects
def fpu_writes(i: Insn):
    """The registers an FPU or FPUL instruction writes (fr0..fr15, fpul, t, and the integer address register of a post-increment or
    pre-decrement move), or None when i is no such instruction. xf0..xf15 (XMTRX) are runtime state (sh4_xf), not variables."""
    o, n, m = i.op, i.n, i.m
    if o in ("fadd.dr", "fsub.dr", "fmul.dr", "fdiv.dr", "fsqrt.dr", "float.dr", "fcnvsd.dr"):
        return {F(n), F(n + 1)}
    if o in ("fcmp/eq.dr", "fcmp/gt.dr"):
        return {"t"}
    if o in ("ftrc.dr", "fcnvds.dr"):
        return {"fpul"}
    if o in ("fadd", "fsub", "fmul", "fdiv", "fmac", "fneg", "fabs", "fsqrt", "fsrra", "fldi0", "fldi1", "fsts", "float",
             "fmov", "fmov.s@_ld", "fmov.s@r0_ld"):
        return {F(n)}
    if o == "fmov.s@+_ld":
        return {F(n), R(m)}
    if o in ("fmov.s@_st", "fmov.s@r0_st", "fmov.d@_st", "fmov.d@r0_st", "fschg", "fpchg"):
        return set()
    if o in ("fmov.s@-_st", "fmov.d@-_st"):
        return {R(n)}
    if o in ("fmov.d", "fmov.d@_ld", "fmov.d@r0_ld", "fmov.d@+_ld"):
        b, x, y = pair(n)
        return ({F(x), F(y)} if b == "fr" else set()) | ({R(m)} if o == "fmov.d@+_ld" else set())
    if o in ("fcmp/eq", "fcmp/gt"):
        return {"t"}
    if o in ("flds", "ftrc", "fcnvds"):
        return {"fpul"}
    if o in ("fsca", "fcnvsd"):
        return {F(n), F(n + 1)}
    if o == "fipr":
        return {F(n + 3)}
    if o == "ftrv":
        return {F(n + k) for k in range(4)}
    if o == "frchg":
        return set(FRS)
    if o in ("lds", "lds.l") and SYSR[i.imm] in ("fpul", "fpscr"):
        return {SYSR[i.imm]} | ({R(m)} if o == "lds.l" else set())
    return None


def writes(i: Insn):
    """The registers/flags an instruction writes (r0..r15, fr0..fr15, fpul, t, s, mq, mach, macl, pr, gbr, sr)."""
    o, n, m = i.op, R(i.n), R(i.m)
    fw = fpu_writes(i)
    if fw is not None:
        return fw
    if o in ("nop", "rts", "rte", "sleep", "bra", "braf", "jmp", "bt", "bf", "bt/s", "bf/s", "trapa", "illegal", "pref",
             "ocbi", "ocbp", "ocbwb", "movca.l", "ldtlb"):
        return set()
    if o in ("bsr", "bsrf", "jsr"):
        return {"pr", "r0", "fr0"}      # the callee's result comes back in r0 and fr0
    if o == "bsrl":
        return {"pr"}                   # a local subroutine's bsr: a jump that sets PR (FunctionTranslator._traverse)
    if o in ("clrs", "sets"):
        return {"s"}
    if o in ("shad", "shld"):
        return {n}
    if o in ("stc.sys", "stc.l.sys", "ldc.sys", "ldc.l.sys"):
        return {n} if o.startswith("stc") else {m} if o.endswith(".l.sys") else set()
    if o in ("clrt", "sett"):
        return {"t"}
    if o == "clrmac":
        return {"mach", "macl"}
    if o == "div0u":
        return {"t", "mq"}
    if o in ("cmp/eq", "cmp/hs", "cmp/ge", "cmp/hi", "cmp/gt", "cmp/pl", "cmp/pz", "cmp/str", "tst", "cmp/eq#", "tst#", "tst.b@gbr"):
        return {"t"}
    if o == "div0s":
        return {"t", "mq"}
    if o == "div1":
        return {n, "t", "mq"}
    if o in ("addc", "addv", "subc", "subv", "negc", "rotcl", "rotcr", "rotl", "rotr", "shll", "shlr", "shal", "shar", "dt"):
        return {n, "t"}
    if o in ("mul.l", "muls.w", "mulu.w"):
        return {"macl"}
    if o in ("dmuls.l", "dmulu.l"):
        return {"mach", "macl"}
    if o in ("mac.l", "mac.w"):
        return {n, m, "mach", "macl"}
    if o == "tas.b":
        return {"t"}
    if o in ("and#", "or#", "xor#", "mova", "cmp/eq#") or o.endswith("@gbr_ld") or (o.endswith("@disp_ld") and o[4] in "bw"):
        return {"r0"}
    if o in ("and.b@gbr", "or.b@gbr", "xor.b@gbr") or o.endswith("_st") and not o.endswith("@-_st"):
        return set()
    if o.endswith("@-_st"):
        return {n}
    if o.endswith("@+_ld"):
        return {n, m}
    if o == "ldc" and i.imm == 0:
        return {"sr", "t", "s", "mq"}
    if o == "ldc.l" and i.imm == 0:
        return {m, "sr", "t", "s", "mq"}
    if o in ("lds", "ldc"):
        return {SYSR[i.imm]} if o == "lds" else {CTRL[i.imm]}
    if o in ("lds.l", "ldc.l"):
        return {m, SYSR[i.imm] if o == "lds.l" else CTRL[i.imm]}
    if o in ("sts.l", "stc.l"):
        return {n}
    return {n}


def fpu_reads(i: Insn):
    """The registers an FPU or FPUL instruction reads (see fpu_writes), or None when i is no such instruction."""
    o, n, m = i.op, i.n, i.m
    if o in ("fadd.dr", "fsub.dr", "fmul.dr", "fdiv.dr", "fcmp/eq.dr", "fcmp/gt.dr"):
        return {F(n), F(n + 1), F(m), F(m + 1)}
    if o in ("fsqrt.dr", "ftrc.dr", "fcnvds.dr"):
        return {F(n), F(n + 1)}
    if o in ("float.dr", "fcnvsd.dr"):
        return {"fpul"}
    if o in ("fadd", "fsub", "fmul", "fdiv", "fcmp/eq", "fcmp/gt"):
        return {F(n), F(m)}
    if o == "fmac":
        return {"fr0", F(n), F(m)}
    if o in ("fneg", "fabs", "fsqrt", "fsrra", "flds", "ftrc"):
        return {F(n)}
    if o in ("fldi0", "fldi1", "fschg", "fpchg"):
        return set()
    if o == "fmov":
        return {F(m)}
    if o in ("fmov.s@_ld", "fmov.s@+_ld", "fmov.d@_ld", "fmov.d@+_ld"):
        return {R(m)}
    if o in ("fmov.s@r0_ld", "fmov.d@r0_ld"):
        return {"r0", R(m)}
    if o in ("fmov.s@_st", "fmov.s@-_st"):
        return {F(m), R(n)}
    if o == "fmov.s@r0_st":
        return {F(m), "r0", R(n)}
    if o in ("fmov.d", "fmov.d@_st", "fmov.d@-_st", "fmov.d@r0_st"):
        b, x, y = pair(m)
        src = {F(x), F(y)} if b == "fr" else set()
        return src | ({R(n)} if o != "fmov.d" else set()) | ({"r0"} if o == "fmov.d@r0_st" else set())
    if o in ("fsts", "float", "fsca", "fcnvsd"):
        return {"fpul"}
    if o == "fcnvds":
        return {F(n), F(n + 1)}
    if o == "fipr":
        return {F(n + k) for k in range(4)} | {F(m + k) for k in range(4)}
    if o == "ftrv":
        return {F(n + k) for k in range(4)}
    if o == "frchg":
        return set()        # the variables are handed over first (FunctionTranslator.handover)
    if o in ("lds", "lds.l") and SYSR[i.imm] in ("fpul", "fpscr"):
        return {R(m)}
    if o in ("sts", "sts.l") and SYSR[i.imm] in ("fpul", "fpscr"):
        return {SYSR[i.imm]} | ({R(n)} if o == "sts.l" else set())
    return None


def reads(i: Insn):
    """The registers an instruction reads (r0..r15, fr0..fr15, fpul, pr, mach, macl; flags are not tracked here)."""
    o, n, m = i.op, R(i.n), R(i.m)
    fr = fpu_reads(i)
    if fr is not None:
        return fr
    if o in ("pref", "ocbi", "ocbp", "ocbwb"):
        return {n}
    if o == "movca.l":
        return {"r0", n}
    if o in ("clrs", "sets", "ldtlb") or (o in ("sub", "xor") and n == m):   # (`xor rN,rN` is 0 whatever rN held)
        return set()
    if o in ("nop", "rts", "rte", "sleep", "bra", "bsr", "bsrl", "bt", "bf", "bt/s", "bf/s", "trapa", "illegal", "clrt",
             "sett", "clrmac", "div0u", "mov#", "mova", "mov.l@pc", "mov.w@pc", "movt") or o.endswith("@gbr_ld"):
        return set()
    if o in ("jmp", "jsr", "braf", "bsrf", "lds", "ldc", "lds.l", "ldc.l"):
        return {m}
    if o in ("sts", "stc"):
        return {SYSR[i.imm]} if o == "sts" else set()
    if o == "sts.l":
        return {SYSR[i.imm], n}
    if o == "stc.l":
        return {n}
    if o in ("add#", "shll", "shlr", "shll2", "shlr2", "shll8", "shlr8", "shll16", "shlr16", "shal", "shar", "rotl",
             "rotr", "rotcl", "rotcr", "dt", "cmp/pl", "cmp/pz", "tas.b"):
        return {n}
    if o in ("and#", "or#", "xor#", "tst#", "cmp/eq#", "and.b@gbr", "or.b@gbr", "xor.b@gbr", "tst.b@gbr") or \
            o.endswith("@gbr_st"):
        return {"r0"}
    if o in ("mov", "not", "neg", "negc", "swap.b", "swap.w", "extu.b", "extu.w", "exts.b", "exts.w"):
        return {m}
    if o.endswith("@_ld") or o.endswith("@+_ld") or o.endswith("@disp_ld"):
        return {m}
    if o.endswith("@r0_ld"):
        return {"r0", m}
    if o.endswith("@disp_st"):
        return {"r0", m} if o[4] in "bw" else {m, n}
    if o.endswith("@r0_st"):
        return {"r0", m, n}
    if o.endswith("_st"):
        return {m, n}
    if o in ("mac.l", "mac.w"):
        return {m, n, "mach", "macl"}
    return {m, n}
