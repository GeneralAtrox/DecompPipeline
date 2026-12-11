"""x87 instructions to C (docs/XBOX_X86_TARGET.md, "x87"). The x87 state lives in XbCpu and every instruction is a
call into runtime/xb_x87.h, which does the arithmetic on the 80-bit bits in integers and rounds by the control word:
the same bits as the processor at every precision, at the cost of speed (a later, switchable transform may use host
doubles where a function is proven to run at 53-bit or 24-bit precision on operands that fit). Memory operands are
read and written here through rd and wr. Same contract as lift.lift."""
from . import lift as _l  # _l.PLANT: the planted-fault check (lift.py)
from .lift import AF, CF, NONE, OF, PF, SF, ZF, ea, wr

OPS = {"add": "XB_FADD", "sub": "XB_FSUB", "mul": "XB_FMUL", "div": "XB_FDIV", "subr": "XB_FSUBR", "divr": "XB_FDIVR"}
CONST = {"fld1": 0, "fldl2t": 1, "fldl2e": 2, "fldpi": 3, "fldlg2": 4, "fldln2": 5, "fldz": 6}
SIMPLE = {"ftst": "xb_ftst(c);", "fxam": "xb_fxam(c);", "fchs": "xb_fchs(c);", "fabs": "xb_fabs(c);",
          "fsqrt": "xb_fsqrt(c);", "frndint": "xb_frndint(c);", "fprem": "xb_fprem(c);", "fnclex": "xb_fnclex(c);",
          "fninit": "xb_fninit(c);", "fnop": ";"}
POP = " xb_fpop(c);"


def _int(o):
    """C expression of an integer memory operand, sign-extended."""
    if _l.PLANT == "x87-fild16-unsigned" and o[5] == 16:
        return "(s32)rd16(%s)" % ea(o)
    return "(s32)(s16)rd16(%s)" % ea(o) if o[5] == 16 else "(s32)rd32(%s)" % ea(o)


def lift(ins):
    mn, ops = ins.mn, ins.ops
    if mn in SIMPLE:
        return SIMPLE[mn], NONE
    if mn in CONST:
        return "xb_fldc(c, %du);" % CONST[mn], NONE
    if mn == "ftrans":
        return "xb_ftrans(c, 0x%xu);" % ops[0], NONE
    o = ops[0]
    if mn in ("fnsave", "frstor"):
        return "xb_%s(c, %s, %du);" % (mn, ea(o), o[5]), NONE
    if mn == "fld":
        if o[0] == "st":
            return "xb_fldst(c, %du);" % o[1], NONE
        if o[5] == 32:
            return "xb_fld32(c, rd32(%s));" % ea(o), NONE
        if o[5] == 64:
            return "{ u32 p = %s; xb_fld64(c, XB_RD64(p)); }" % ea(o), NONE
        return "{ u32 p = %s; u64 t = XB_RD64(p); xb_fld80(c, t, rd16(p + 8u)); }" % ea(o), NONE
    if mn == "fild":
        if o[5] == 64:
            return "{ u32 p = %s; xb_fild(c, (s64)XB_RD64(p)); }" % ea(o), NONE
        return "xb_fild(c, %s);" % _int(o), NONE
    if mn == "fst":
        tail = POP if ops[1] or (_l.PLANT == "x87-fst-as-fstp" and o[0] == "m") else ""
        if o[0] == "st":
            return "xb_fstst(c, %du);%s" % (o[1], tail), NONE
        if o[5] == 32:
            return "wr32(%s, xb_fst32(c));%s" % (ea(o), tail), NONE
        if o[5] == 64:
            return ("{ u32 p = %s; u64 t = xb_fst64(c); wr32(p, (u32)t); wr32(p + 4u, (u32)(t >> 32)); }%s"
                    % (ea(o), tail)), NONE
        return ("{ u32 p = %s; XbF80 t = xb_fst80(c); wr32(p, (u32)t.sig); wr32(p + 4u, (u32)(t.sig >> 32)); "
                "wr16(p + 8u, t.se); }%s" % (ea(o), tail)), NONE
    if mn == "fist":
        tail = POP if ops[1] else ""
        if o[5] == 64:
            return ("{ u32 p = %s; u64 t = xb_fist(c, 64u); wr32(p, (u32)t); wr32(p + 4u, (u32)(t >> 32)); }%s"
                    % (ea(o), tail)), NONE
        return "wr%d(%s, (u32)xb_fist(c, %du));%s" % (o[5], ea(o), o[5], tail), NONE
    if mn in ("fcom", "ficom"):
        tail = POP * ops[1]
        if mn == "ficom":
            return "xb_fcom_int(c, %s);%s" % (_int(o), tail), NONE
        if o[0] == "st":
            return "xb_fcom_st(c, %du, %du);%s" % (o[1], ops[2], tail), NONE
        if o[5] == 32:
            return "xb_fcom_m32(c, rd32(%s));%s" % (ea(o), tail), NONE
        return "{ u32 p = %s; xb_fcom_m64(c, XB_RD64(p)); }%s" % (ea(o), tail), NONE
    if mn == "fcomi":  # the manual names ZF PF CF only: OF SF AF are treated as undefined and keep their value
        return ("{ u32 r = xb_fcomi(c, %du, %du); zf = (r >> 6) & 1u; pf = (r >> 2) & 1u; cf = r & 1u; }%s"
                % (o[1], ops[2], POP if ops[1] else "")), (0, ZF | PF | CF, OF | SF | AF, 0)
    if mn == "fxch":
        return "xb_fxch(c, %du);" % o[1], NONE
    if mn == "ffree":
        return "xb_ffree(c, %du);" % o[1], NONE
    if mn == "fldcw":
        return "xb_fldcw(c, rd16(%s));" % ea(o), NONE
    if mn == "fnstcw":
        return "wr16(%s, c->fcw);" % ea(o), NONE
    if mn == "fnstsw":
        return wr(o, "xb_fnstsw(c)"), NONE
    integer = mn.startswith("fi")
    op = OPS[mn[2:] if integer else mn[1:]]
    if _l.PLANT == "x87-sub-order" and "SUB" in op:
        op = "XB_FSUBR" if op == "XB_FSUB" else "XB_FSUB"
    src, tail = ops[1], POP if ops[2] else ""
    if src[0] == "st":
        return "xb_fop_st(c, %s, %du, %du);%s" % (op, o[1], src[1], tail), NONE
    if integer:
        return "xb_fop_int(c, %s, %s);" % (op, _int(src)), NONE
    if src[5] == 32:
        return "xb_fop_m32(c, %s, rd32(%s));" % (op, ea(src)), NONE
    return "{ u32 p = %s; xb_fop_m64(c, %s, XB_RD64(p)); }" % (ea(src), op), NONE
