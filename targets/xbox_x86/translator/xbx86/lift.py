"""One decoded instruction to C, with exact flags (docs/XBOX_X86_TARGET.md, "Flags").

Registers and the six status flags are C locals (u32; a flag is 0 or 1). Every flag an instruction defines is
computed where the instruction is; the C compiler drops the ones nothing reads. A flag the processor leaves undefined
keeps its old value in C: the judge does not compare it, and a vector whose original reads one is invalid.

lift(ins) returns (C text, (kind, defined, undefined, read)): the flag masks in EFLAGS bit positions, for the answer
key's undefined-flag tracking; kind 1 marks a shift or rotate by CL, which changes no flag when CL & 31 is 0.
Control flow (jcc, jmp, call, ret) is func.py's. PLANT: a deliberately wrong translation of one instruction, set only
by the slice judge's planted-fault check.
"""
from .decode import MASK, REG32

CF, PF, AF, ZF, SF, OF = 1, 4, 0x10, 0x40, 0x80, 0x800
SZP = ZF | SF | PF
ALL = CF | AF | OF | SZP
NONE = (0, 0, 0, 0)
PLANTS = ("add-cf", "sar-as-shr", "jl-as-jle", "lea-scale", "movsx-as-movzx", "comiss-nan", "minmax-order", "movss-upper",
          "x87-sub-order", "x87-fild16-unsigned", "x87-fst-as-fstp")
PLANT = None
COND = {"o": "of", "b": "cf", "e": "zf", "be": "(cf | zf)", "s": "sf", "p": "pf", "l": "(sf ^ of)",
        "le": "(zf | (sf ^ of))", "ecxz": "(u32)(ecx == 0u)"}
NEG = {"no": "o", "ae": "b", "ne": "e", "a": "be", "ns": "s", "np": "p", "ge": "l", "g": "le"}
READS = {"o": OF, "b": CF, "e": ZF, "be": CF | ZF, "s": SF, "p": PF, "l": SF | OF, "le": ZF | SF | OF, "ecxz": 0}


class Unsupported(Exception):
    pass


def hx(v):
    return "0x%xu" % (v & 0xFFFFFFFF)


def cond(cc):
    """(C expression, flags read) of a condition code."""
    if PLANT == "jl-as-jle" and cc == "l":
        cc = "le"
    if cc in NEG:
        return "!" + COND[NEG[cc]], READS[NEG[cc]]
    return COND[cc], READS[cc]


def nb(op):
    return op[5] if op[0] == "m" else op[2]


def ea(op):
    _, base, index, scale, disp = op[:5]
    if PLANT == "lea-scale" and scale == 4:
        scale = 2
    parts = ["c->fs_base"] if len(op) > 6 and op[6] else []
    if base is not None:
        parts.append(REG32[base])
    if index is not None:
        parts.append(REG32[index] + (" * %du" % scale if scale > 1 else ""))
    if disp or not parts:
        parts.append(hx(disp))
    return " + ".join(parts)


def rd(op):
    """C expression of an operand's value, zero-extended to u32."""
    if op[0] == "i":
        return hx(op[1])
    if op[0] == "m":
        return "rd%d(%s)" % (op[5], ea(op))
    r, bits = op[1], op[2]
    if bits == 32:
        return REG32[r]
    if bits == 16:
        return "(%s & 0xffffu)" % REG32[r]
    return "(%s & 0xffu)" % REG32[r] if r < 4 else "((%s >> 8) & 0xffu)" % REG32[r - 4]


def wr(op, v):
    """C statement storing v (already within the operand's width) into an operand."""
    if op[0] == "m":
        return "wr%d(%s, %s);" % (op[5], ea(op), v)
    r, bits = op[1], op[2]
    if bits == 32:
        return "%s = %s;" % (REG32[r], v)
    if bits == 16:
        return "%s = (%s & 0xffff0000u) | (%s);" % (REG32[r], REG32[r], v)
    if r < 4:
        return "%s = (%s & 0xffffff00u) | (%s);" % (REG32[r], REG32[r], v)
    return "%s = (%s & 0xffff00ffu) | ((%s) << 8);" % (REG32[r - 4], REG32[r - 4], v)


def mask(bits, e):
    return e if bits == 32 else "(%s) & %s" % (e, hx(MASK[bits]))


def sx(bits, e):
    return "(s32)(%s)" % e if bits == 32 else "(s32)(s%d)(%s)" % (bits, e)


def szp(bits, bitop=False):
    """bitop: ZF as ((r - 1) & ~r) >> 31 instead of r == 0. MSVC 19.38 /O1 turns a logic op with a one-bit immediate
    into btr/bts/btc (no ZF) and can then jump into a tail it shares with an `and`, whose sete reads a stale ZF
    (docs/XBOX_X86_TARGET.md section 11; MechAssault 0x0015d9a0). This form is never read from the host flags."""
    zf = "zf = ((r - 1u) & ~r) >> 31;" if bitop else "zf = (u32)(r == 0);"
    return "%s sf = (r >> %d) & 1u; pf = xb_par(r);" % (zf, bits - 1)


def one_bit_imm(op, bits):
    """An immediate that sets, or clears, exactly one bit of the operand width: what MSVC makes bt/bts/btr/btc of."""
    if op[0] != "i":
        return False
    m = op[1] & MASK[bits]
    return any(x and not x & (x - 1) for x in (m, ~m & MASK[bits]))


def _alu(ins):
    mn, (d, s) = ins.mn, ins.ops
    bits = nb(d)
    sb = bits - 1
    c = "{ u32 a = %s, b = %s; " % (rd(d), rd(s))
    if mn in ("add", "adc"):
        c += "u32 r = %s; " % mask(bits, "a + b" + (" + cf" if mn == "adc" else ""))
        c += ("cf = (u32)(r %s a); " % ("<=" if PLANT == "add-cf" else "<") if mn == "add" else
              "cf = (u32)((((u64)a + b + cf) >> %d) & 1u); " % bits)
        c += "of = (((a ^ r) & (b ^ r)) >> %d) & 1u; af = ((a ^ b ^ r) >> 4) & 1u; " % sb
        fl = (0, ALL, 0, CF if mn == "adc" else 0)
    elif mn in ("sub", "sbb", "cmp"):
        c += "u32 r = %s; " % mask(bits, "a - b" + (" - cf" if mn == "sbb" else ""))
        c += "cf = (u32)((((u64)a - b - cf) >> %d) & 1u); " % bits if mn == "sbb" else "cf = (u32)(a < b); "
        c += "of = (((a ^ b) & (a ^ r)) >> %d) & 1u; af = ((a ^ b ^ r) >> 4) & 1u; " % sb
        fl = (0, ALL, 0, CF if mn == "sbb" else 0)
    else:
        c += "u32 r = a %s b; cf = 0; of = 0; " % {"and": "&", "test": "&", "or": "|", "xor": "^"}[mn]
        fl = (0, CF | OF | SZP, AF, 0)
    c += szp(bits, mn in ("and", "or", "xor", "test") and one_bit_imm(s, bits))
    return c + ("" if mn in ("cmp", "test") else " " + wr(d, "r")) + " }", fl


def _unary(ins):
    mn, d = ins.mn, ins.ops[0]
    bits = nb(d)
    sign = 1 << (bits - 1)
    c = "{ u32 a = %s; " % rd(d)
    if mn == "not":
        return c + "u32 r = %s; %s }" % (mask(bits, "~a"), wr(d, "r")), NONE
    if mn == "neg":
        c += "u32 r = %s; cf = (u32)(a != 0); of = (u32)(r == %s); af = ((a ^ r) >> 4) & 1u; " % (
            mask(bits, "0u - a"), hx(sign))
        return c + szp(bits) + " " + wr(d, "r") + " }", (0, ALL, 0, 0)
    inc = mn == "inc"
    c += "u32 r = %s; of = (u32)(r == %s); af = (u32)((r & 15u) == %s); " % (
        mask(bits, "a + 1u" if inc else "a - 1u"), hx(sign if inc else sign - 1), "0" if inc else "15u")
    return c + szp(bits) + " " + wr(d, "r") + " }", (0, OF | AF | SZP, 0, 0)


def _shift(ins):
    mn, (d, cnt) = ins.mn, ins.ops
    if mn in ("rcl", "rcr"):
        from . import lift_bits
        return lift_bits._rc(ins)
    bits = nb(d)
    sb, var = bits - 1, cnt[0] == "r"
    n = None if var else cnt[1] & 31
    # A masked count of 0 changes no flag, but a memory destination is still read and written back unchanged: the
    # rule all three executors follow, so their write records agree (docs/XBOX_X86_TARGET.md section 7)
    back = wr(d, "a") if d[0] == "m" else ""
    if n == 0:
        return ("{ u32 a = %s; %s }" % (rd(d), back) if back else ";"), NONE
    N, N1 = ("n", "(n - 1u)") if var else ("%du" % n, "%du" % (n - 1))
    rot = mn in ("rol", "ror")
    if rot:
        m = "m" if var else "%du" % (n % bits)
        left, right = ("<<", ">>") if mn == "rol" else (">>", "<<")
        turn = "(%s)" % mask(bits, "(a %s %s) | (a %s (%du - %s))" % (left, m, right, bits, m))
        core = ("u32 m = n %% %du; u32 r = m ? %s : a; " % (bits, turn) if var else
                "u32 r = %s; " % (turn if n % bits else "a"))
        if mn == "rol":
            core += "cf = r & 1u; "
            of1 = "of = ((r >> %d) ^ cf) & 1u; " % sb
        else:
            core += "cf = (r >> %d) & 1u; " % sb
            of1 = "of = ((r >> %d) ^ (r >> %d)) & 1u; " % (sb, sb - 1)
    elif mn == "shl":
        core = "u64 t = (u64)a << %s; u32 r = %s; cf = (u32)(t >> %d) & 1u; " % (N, mask(bits, "(u32)t"), bits)
        of1 = "of = ((r >> %d) ^ cf) & 1u; " % sb
    elif mn == "shr" or PLANT == "sar-as-shr":
        core = "u32 r = a >> %s; cf = (a >> %s) & 1u; " % (N, N1)
        of1 = "of = (a >> %d) & 1u; " % sb
    else:
        # unsigned arithmetic only: MSVC /O1 folds (s32)(2 * x + 24) >> 1 to x + 12, which drops the wrap
        core = "u32 x = %s; u32 r = %s; cf = (x >> %s) & 1u; " % (
            "a" if bits == 32 else "(u32)" + sx(bits, "a"),
            mask(bits, "(x >> %s) | ((x >> 31) ? ~(0xffffffffu >> %s) : 0u)" % (N, N)), N1)
        of1 = "of = 0; "
    tail = ("" if rot else szp(bits) + " ") + wr(d, "r")
    base = CF if rot else CF | SZP
    if var:
        c = "{ u32 n = ecx & 31u; u32 a = %s; if (n) { %sif (n == 1u) { %s} %s }%s }" % (
            rd(d), core, of1, tail, " else { %s }" % back if back else "")
        return c, (1, base, OF if rot else OF | AF, 0)
    c = "{ u32 a = %s; %s%s%s }" % (rd(d), core, of1 if n == 1 else "", tail)
    return c, (0, base | (OF if n == 1 else 0), (0 if rot else AF) | (0 if n == 1 else OF), 0)


def _mul(ins):
    mn, ops = ins.mn, ins.ops
    fl = (0, CF | OF, SZP | AF, 0)
    if len(ops) > 1:  # imul r, r/m [, imm]: the truncated signed product
        d, x, y = ops[0], ops[-2] if len(ops) == 3 else ops[0], ops[-1]
        bits = nb(d)
        ys = "(%d)" % (y[1] - (1 << bits) if y[1] >> (bits - 1) else y[1]) if y[0] == "i" else sx(bits, rd(y))
        c = "{ s64 t = (s64)%s * (s64)%s; u32 r = %s; cf = of = (u32)(t != (s64)%s); %s }" % (
            sx(bits, rd(x)), ys, mask(bits, "(u32)t"), sx(bits, "r"), wr(d, "r"))
        return c, fl
    s = ops[0]
    bits, signed = nb(s), mn == "imul"
    if bits == 32:
        if signed:
            return ("{ s64 t = (s64)(s32)eax * (s64)(s32)(%s); eax = (u32)t; edx = (u32)((u64)t >> 32); "
                    "cf = of = (u32)(t != (s64)(s32)eax); }" % rd(s)), fl
        return ("{ u64 t = (u64)eax * (u64)(%s); eax = (u32)t; edx = (u32)(t >> 32); cf = of = (u32)(edx != 0); }"
                % rd(s)), fl
    lo = "(eax & %s)" % hx(MASK[bits])
    if signed:
        c = "{ s32 t = %s * %s; u32 r = (u32)t; cf = of = (u32)(t != %s); " % (sx(bits, lo), sx(bits, rd(s)), sx(bits, "t"))
    else:
        c = "{ u32 r = %s * %s; cf = of = (u32)((r >> %d) != 0); " % (lo, rd(s), bits)
    if bits == 8:
        return c + "eax = (eax & 0xffff0000u) | (r & 0xffffu); }", fl
    return c + "eax = (eax & 0xffff0000u) | (r & 0xffffu); edx = (edx & 0xffff0000u) | ((r >> 16) & 0xffffu); }", fl


def lift(ins):
    mn, ops = ins.mn, ins.ops
    if mn in ("add", "adc", "sub", "sbb", "cmp", "and", "or", "xor", "test"):
        return _alu(ins)
    if mn in ("inc", "dec", "neg", "not"):
        return _unary(ins)
    if mn in ("rol", "ror", "rcl", "rcr", "shl", "shr", "sar"):
        return _shift(ins)
    if mn in ("mul", "imul"):
        return _mul(ins)
    if mn == "mov":
        return wr(ops[0], rd(ops[1])), NONE
    if mn == "movzx":
        return wr(ops[0], rd(ops[1])), NONE
    if mn == "movsx":
        v = rd(ops[1]) if PLANT == "movsx-as-movzx" else mask(nb(ops[0]), "(u32)" + sx(nb(ops[1]), rd(ops[1])))
        return wr(ops[0], v), NONE
    if mn == "lea":
        return wr(ops[0], mask(nb(ops[0]), ea(ops[1]))), NONE
    if mn == "push":
        return "{ u32 t = %s; esp -= 4u; wr32(esp, t); }" % rd(ops[0]), NONE
    if mn == "pop":  # a memory destination's address is taken after esp moves, as the processor does
        return "{ u32 t = rd32(esp); esp += 4u; %s }" % wr(ops[0], "t"), NONE
    if mn == "xchg":
        return "{ u32 a = %s, b = %s; %s %s }" % (rd(ops[0]), rd(ops[1]), wr(ops[0], "b"), wr(ops[1], "a")), NONE
    if mn == "leave":
        return "{ esp = ebp; ebp = rd32(esp); esp += 4u; }", NONE
    if mn == "nop":
        return ";", NONE
    if mn == "cdq":
        return "edx = (eax & 0x80000000u) ? 0xffffffffu : 0u;", NONE
    if mn == "cwd":
        return "edx = (edx & 0xffff0000u) | ((eax & 0x8000u) ? 0xffffu : 0u);", NONE
    if mn == "cwde":
        return "eax = (u32)(s32)(s16)eax;", NONE
    if mn == "cbw":
        return "eax = (eax & 0xffff0000u) | ((u32)(s32)(s8)eax & 0xffffu);", NONE
    if mn.startswith("set"):
        e, reads = cond(mn[3:])
        return wr(ops[0], "(u32)(%s != 0)" % e if e[0] != "!" else "(u32)(%s)" % e), (0, 0, 0, reads)
    if mn.startswith("cmov"):
        e, reads = cond(mn[4:])
        return "if (%s) { %s }" % (e, wr(ops[0], rd(ops[1]))), (0, 0, 0, reads)
    raise Unsupported(mn)
