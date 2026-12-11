"""MMX instructions to C (decode_mmx.py; docs/XBOX_X86_TARGET.md, "MMX and SSE1"). An mm register is the low 64 bits
of the x87 physical register of the same number, c->st[n].sig, as on the processor (runtime/xb_mmx.h): XB_MMX sets
TOP to 0 and every tag valid after any MMX instruction but emms, XB_MMW writes mm n and sets its sign and exponent
bits to ones, and emms empties every tag. Sources are read before anything is written, so an instruction whose source
is its destination is exact. No MMX instruction changes EFLAGS. Same contract as lift.lift."""
from .lift import NONE, Unsupported, ea, rd, wr

LANE = {"b": 8, "w": 16, "d": 32, "q": 64}
OPS = {"padd": "XB_PADD", "psub": "XB_PSUB", "padds": "XB_PADDS", "psubs": "XB_PSUBS", "paddus": "XB_PADDUS",
       "psubus": "XB_PSUBUS", "pcmpeq": "XB_PCMPEQ", "pcmpgt": "XB_PCMPGT", "pmull": "XB_PMULL", "pmulh": "XB_PMULH",
       "pmulhu": "XB_PMULHU", "pavg": "XB_PAVG", "pminu": "XB_PMINU", "pmaxu": "XB_PMAXU", "pmins": "XB_PMINS",
       "pmaxs": "XB_PMAXS"}
LANEWISE = {"paddb", "paddw", "paddd", "psubb", "psubw", "psubd", "paddsb", "paddsw", "psubsb", "psubsw", "paddusb",
            "paddusw", "psubusb", "psubusw", "pcmpeqb", "pcmpeqw", "pcmpeqd", "pcmpgtb", "pcmpgtw", "pcmpgtd", "pmullw",
            "pmulhw", "pmulhuw", "pavgb", "pavgw", "pminub", "pmaxub", "pminsw", "pmaxsw"}
LOGIC = {"pand": "a & b", "pandn": "~a & b", "por": "a | b", "pxor": "a ^ b"}
SHIFTS = {"psrlw": (0, 16), "psrld": (0, 32), "psrlq": (0, 64), "psraw": (1, 16), "psrad": (1, 32), "psllw": (2, 16),
          "pslld": (2, 32), "psllq": (2, 64)}
PACK = {"packsswb": (16, 0), "packssdw": (32, 0), "packuswb": (16, 1)}
UNPACK = {"punpcklbw": (8, 0), "punpcklwd": (16, 0), "punpckldq": (32, 0), "punpckhbw": (8, 1), "punpckhwd": (16, 1),
          "punpckhdq": (32, 1)}
DONE = "XB_MMX(c);"


def M(o):
    return "c->st[%d].sig" % o[1]


def src(o):
    """C declaring u64 b = the 64-bit source o (an mm register, or memory of 64 or 32 bits, zero-extended)."""
    if o[0] == "q":
        return "u64 b = %s; " % M(o)
    if o[5] == 32:
        return "u64 b = rd32(%s); " % ea(o)
    return "u64 b = xb_rd64(%s); " % ea(o)


def put(d, expr):
    """C body computing r = expr from a (mm d) and b, then writing mm d."""
    return "u64 a = %s; u64 r = %s; %s XB_MMW(c, %d, r);" % (M(d), expr, DONE, d[1])


def _binary(ins):
    mn, (d, s) = ins.mn, ins.ops[:2]
    if mn in LANEWISE:
        expr = "xb_pop(%s, %du, a, b)" % (OPS[mn[:-1]], LANE[mn[-1]])
    elif mn in LOGIC:
        expr = LOGIC[mn]
    elif mn in SHIFTS:
        kind, w = SHIFTS[mn]
        if s[0] == "i":
            return "{ u64 a = %s; u64 r = xb_psh(%du, %du, a, %du); %s XB_MMW(c, %d, r); }" % (
                M(d), kind, w, s[1], DONE, d[1]), NONE
        expr = "xb_psh(%du, %du, a, b)" % (kind, w)
    elif mn in PACK:
        expr = "xb_pack(%du, %du, a, b)" % PACK[mn]
    elif mn in UNPACK:
        expr = "xb_punpck(%du, %du, a, b)" % UNPACK[mn]
    elif mn == "pmaddwd":
        expr = "xb_pmaddwd(a, b)"
    elif mn == "psadbw":
        expr = "xb_psadbw(a, b)"
    elif mn == "pshufw":  # the destination is not read
        return "{ %su64 r = xb_pshufw(b, %du); %s XB_MMW(c, %d, r); }" % (src(s), ins.ops[2][1], DONE, d[1]), NONE
    else:
        raise Unsupported(mn)
    return "{ %s%s }" % (src(s), put(d, expr)), NONE


def _move(ins):
    if ins.mn == "emms":
        return "c->fempty = 0xffu;", NONE
    mn, (d, s) = ins.mn, ins.ops
    if d[0] == "q":  # a load: movq mm, mm/m64; movd mm, r/m32 (zero-extended)
        v = M(s) if s[0] == "q" else "xb_rd64(%s)" % ea(s) if mn == "movq" else "(u64)%s" % rd(s)
        return "{ u64 r = %s; %s XB_MMW(c, %d, r); }" % (v, DONE, d[1]), NONE
    if mn == "movq":
        if d[0] == "m":
            return "{ xb_wr64(%s, %s); %s }" % (ea(d), M(s), DONE), NONE
    return "{ %s %s }" % (wr(d, "(u32)%s" % M(s)), DONE), NONE


def _other(ins):
    mn, ops = ins.mn, ins.ops
    d, s = ops[0], ops[1]
    if mn == "pextrw":
        return "{ %s %s }" % (wr(d, "(u32)(%s >> %du) & 0xffffu" % (M(s), 16 * (ops[2][1] & 3))), DONE), NONE
    if mn == "pinsrw":
        k = 16 * (ops[2][1] & 3)
        body = put(d, "(a & ~(0xffffull << %du)) | (b << %du)" % (k, k))
        return "{ u64 b = (u64)(%s & 0xffffu); %s }" % (rd(s), body), NONE
    if mn == "pmovmskb":
        return "{ %s %s }" % (wr(d, "xb_pmovmskb(%s)" % M(s)), DONE), NONE
    if mn == "maskmovq":
        return ("{ u64 v = %s, m = %s; u32 i; for (i = 0; i < 8u; i++) if ((m >> (8u * i + 7u)) & 1u) "
                "wr8(edi + i, (u32)(v >> (8u * i)) & 0xffu); %s }" % (M(d), M(s), DONE)), NONE
    if mn == "cvtpi2ps":  # an mm source makes the x87-to-MMX transition; a memory source does not
        x = "c->xmm[%d]" % d[1]
        return "{ %s%s[0] = xb_cvtsi2ss((u32)b); %s[1] = xb_cvtsi2ss((u32)(b >> 32)); %s}" % (
            src(s), x, x, DONE + " " if s[0] == "q" else ""), NONE
    f = "xb_cvttss2si" if mn == "cvttps2pi" else "xb_cvtss2si"
    if s[0] == "x":
        load = "u32 b0 = c->xmm[%d][0], b1 = c->xmm[%d][1]; " % (s[1], s[1])
    else:
        load = "u32 p = %s; u32 b0 = rd32(p), b1 = rd32(p + 4u); " % ea(s)
    return "{ %su64 r = (u64)%s(b0) | ((u64)%s(b1) << 32); %s XB_MMW(c, %d, r); }" % (load, f, f, DONE, d[1]), NONE


HANDLERS = {**{n: _binary for n in (*LANEWISE, *LOGIC, *SHIFTS, *PACK, *UNPACK, "pmaddwd", "psadbw", "pshufw")},
            **{n: _move for n in ("movq", "movd", "emms")},
            **{n: _other for n in ("pextrw", "pinsrw", "pmovmskb", "maskmovq", "cvtpi2ps", "cvtps2pi", "cvttps2pi")}}
