"""SSE1 instructions to C (docs/XBOX_X86_TARGET.md, "MMX and SSE1"). The eight xmm registers are four u32 lanes each
in XbCpu, reached through c; arithmetic goes through runtime/xb_sse.h, which spells out the processor's NaN, min/max
and conversion rules. Sources are read into locals before any lane is written, so an instruction whose source is
its destination is exact. Same contract as lift.lift."""
from . import lift as _l  # _l.PLANT: the planted-fault check (lift.py)
from .lift import ALL, NONE, ea, rd, wr

FN = {"add": "xb_addss", "sub": "xb_subss", "mul": "xb_mulss", "div": "xb_divss", "min": "xb_minss", "max": "xb_maxss"}
LOGIC = {"andps": "%s & %s", "andnps": "~%s & %s", "orps": "%s | %s", "xorps": "%s ^ %s"}


def X(o, k):
    return "c->xmm[%d][%d]" % (o[1], k)


def _src(o, lanes, name="b"):
    """C declaring name<k> = lane k of source o for each k in lanes."""
    if o[0] == "x":
        return "u32 %s; " % ", ".join("%s%d = %s" % (name, k, X(o, k)) for k in lanes)
    return "u32 p = %s; u32 %s; " % (ea(o), ", ".join(
        "%s%d = rd32(p%s)" % (name, k, " + %du" % (4 * (k - lanes[0])) if k != lanes[0] else "") for k in lanes))


def _one(o):
    return X(o, 0) if o[0] == "x" else "rd32(%s)" % ea(o)


def lift(ins):
    mn, ops = ins.mn, ins.ops
    d, s = ops[0], ops[1]
    if mn == "movss":
        if d[0] == "x" and s[0] == "x":
            return "%s = %s;" % (X(d, 0), X(s, 0)), NONE
        if d[0] == "x" and _l.PLANT == "movss-upper":
            return "%s = rd32(%s);" % (X(d, 0), ea(s)), NONE
        if d[0] == "x":
            return "{ u32 t = rd32(%s); %s = t; %s = %s = %s = 0; }" % (ea(s), X(d, 0), X(d, 1), X(d, 2), X(d, 3)), NONE
        return "wr32(%s, %s);" % (ea(d), X(s, 0)), NONE
    if mn in ("movaps", "movups", "movlps", "movhps"):
        lanes = (0, 1, 2, 3) if mn in ("movaps", "movups") else (0, 1) if mn == "movlps" else (2, 3)
        if d[0] == "x":
            if s[0] == "m":  # a memory source always starts at its own address
                load = "u32 p = %s; u32 %s; " % (ea(s), ", ".join(
                    "b%d = rd32(p%s)" % (k, " + %du" % (4 * i) if i else "") for i, k in enumerate(lanes)))
            else:
                load = _src(s, lanes)
            return "{ %s%s }" % (load, " ".join("%s = b%d;" % (X(d, k), k) for k in lanes)), NONE
        return "{ u32 p = %s; %s }" % (ea(d), " ".join(
            "wr32(p%s, %s);" % (" + %du" % (4 * i) if i else "", X(s, k)) for i, k in enumerate(lanes))), NONE
    if mn in ("movhlps", "movlhps"):
        a, b = ((0, 1), (2, 3)) if mn == "movhlps" else ((2, 3), (0, 1))
        return "{ u32 b0 = %s, b1 = %s; %s = b0; %s = b1; }" % (X(s, b[0]), X(s, b[1]), X(d, a[0]), X(d, a[1])), NONE
    if mn in ("unpcklps", "unpckhps"):
        lo = 0 if mn == "unpcklps" else 2
        return "{ %s%s%s = a%d; %s = b%d; %s = a%d; %s = b%d; }" % (
            _src(s, (lo, lo + 1)) if s[0] == "x" else "u32 p = %s; u32 b%d = rd32(p + %du), b%d = rd32(p + %du); " % (
                ea(s), lo, 4 * lo, lo + 1, 4 * lo + 4),
            "u32 a%d = %s, a%d = %s; " % (lo, X(d, lo), lo + 1, X(d, lo + 1)),
            X(d, 0), lo, X(d, 1), lo, X(d, 2), lo + 1, X(d, 3), lo + 1), NONE
    if mn == "shufps":
        i = ops[2][1]
        pick = (i & 3, (i >> 2) & 3, (i >> 4) & 3, i >> 6)
        sa, sb = sorted(set(pick[:2])), sorted(set(pick[2:]))
        if s[0] == "x":
            load = _src(s, sb)
        else:
            load = "u32 p = %s; u32 %s; " % (ea(s), ", ".join("b%d = rd32(p + %du)" % (k, 4 * k) for k in sb))
        return "{ %su32 %s; %s = a%d; %s = a%d; %s = b%d; %s = b%d; }" % (
            load, ", ".join("a%d = %s" % (k, X(d, k)) for k in sa),
            X(d, 0), pick[0], X(d, 1), pick[1], X(d, 2), pick[2], X(d, 3), pick[3]), NONE
    if mn in LOGIC:
        return "{ %s%s }" % (_src(s, (0, 1, 2, 3)), " ".join(
            "%s = %s;" % (X(d, k), LOGIC[mn] % (X(d, k), "b%d" % k)) for k in range(4))), NONE
    if mn[:-2] in FN or mn[:-2] == "sqrt":
        lanes = (0,) if mn.endswith("ss") else (0, 1, 2, 3)
        if mn[:-2] == "sqrt":
            body = " ".join("%s = xb_sqrtss(b%d);" % (X(d, k), k) for k in lanes)
        else:
            swap = _l.PLANT == "minmax-order" and mn[:3] in ("min", "max")
            body = " ".join("%s = %s(%s);" % (X(d, k), FN[mn[:-2]], ("b%d, %s" if swap else "%s, b%d") % (
                (k, X(d, k)) if swap else (X(d, k), k))) for k in lanes)
        return "{ %s%s }" % (_src(s, lanes), body), NONE
    if mn in ("comiss", "ucomiss") and _l.PLANT == "comiss-nan":
        return ("{ float x = xb_f(%s), y = xb_f(%s); zf = (u32)(x == y); pf = 0; cf = (u32)(x < y); of = 0; sf = 0; "
                "af = 0; }" % (X(d, 0), _one(s))), (0, ALL, 0, 0)
    if mn in ("comiss", "ucomiss"):
        return ("{ u32 a = %s, b = %s, un = xb_isnan(a) | xb_isnan(b); float x = xb_f(a), y = xb_f(b); "
                "zf = (u32)(un || x == y); pf = un; cf = (u32)(un || x < y); of = 0; sf = 0; af = 0; }"
                % (X(d, 0), _one(s))), (0, ALL, 0, 0)
    if mn == "cvtsi2ss":
        return "%s = xb_cvtsi2ss(%s);" % (X(d, 0), rd(s)), NONE
    if mn in ("cvttss2si", "cvtss2si"):
        return wr(d, "xb_%s(%s)" % (mn, _one(s))), NONE
    if mn in ("cmpss", "cmpps"):
        lanes = (0,) if mn == "cmpss" else (0, 1, 2, 3)
        return "{ %s%s }" % (_src(s, lanes), " ".join(
            "%s = xb_cmpss(%s, b%d, %du);" % (X(d, k), X(d, k), k, ops[2][1] & 7) for k in lanes)), NONE
    assert mn == "movmskps", mn
    return wr(d, " | ".join("((%s >> 31) << %d)" % (X(s, k), k) for k in range(4))), NONE


HANDLERS = {n: lift for n in (
    "movss", "movaps", "movups", "movlps", "movhps", "movhlps", "movlhps", "unpcklps", "unpckhps", "shufps", "andps",
    "andnps", "orps", "xorps", "comiss", "ucomiss", "cvtsi2ss", "cvttss2si", "cvtss2si", "cmpss", "cmpps", "movmskps",
    *(a + b for a in ("add", "sub", "mul", "div", "min", "max", "sqrt") for b in ("ss", "ps")))}
