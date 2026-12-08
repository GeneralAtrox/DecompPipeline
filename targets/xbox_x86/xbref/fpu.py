"""xbref: the x87 state and instructions (arithmetic: x87.py). Written from the Intel instruction reference.

State on the Machine: fst (eight physical registers as raw (se, sig)), fempty (a bit per physical register), ftop,
fcw, fsw (the status word without TOP) and fundef (condition bits the manual leaves undefined: they keep their old
value and are not compared; fnstsw reading one makes the vector invalid).
Rules of the judge: a stack fault (reading an empty register, pushing onto a full stack) makes the vector invalid,
and so does a control word that unmasks an exception or holds the reserved precision: the translated C stops loudly
there. A mocked call changes the stack by the callee's known depth change (fdelta: func.fdelta, or guessed while
vectors are chosen): it pops arguments, or pushes scripted results (a scripted integer / 256).
"""
from . import x87
from .machine import AF, CF, M32, OF, PF, SF, ZF, Fault, op
from .x87 import C0, C1, C2, C3, DE, IE, PE

CC = C0 | C1 | C2 | C3
CWS = (0x027F, 0x007F, 0x037F, 0x027F, 0x007F, 0x0C7F, 0x067F, 0x0A7F, 0x0F7F, 0x007F, 0x027F, 0x037F)
SPECIAL = (("nan", 0x7FA00001, 0x7FF4000000000001), ("inf", 0x7F800000, 0x7FF0000000000000),
           ("zero", 0x80000000, 0x8000000000000000), ("half", 0x40200000, 0x4004000000000000),
           ("neg", 0xC0600000, 0xC00C000000000000), ("big", 0x4F000000, 0x43E0000000000000),
           ("tiny", 0x00000001, 0x0000000000000001))


def reset(m, v):
    m.fst, m.fempty, m.ftop, m.fcw, m.fsw, m.fundef, m.fcall = [x87.ZERO] * 8, 0xFF, 0, 0x37F, 0, CC, None
    m.has_fpu = v.fpu is not None
    if v.fpu:
        m.fcw, vals = v.fpu
        m.ftop = (8 - len(vals)) & 7
        for i, raw in enumerate(vals):
            m.fst[(m.ftop + i) & 7] = raw
            m.fempty &= ~(1 << ((m.ftop + i) & 7))


def st(m, i):
    k = (m.ftop + i) & 7
    if m.fempty >> k & 1:
        raise Fault("x87 stack underflow at %08x" % m.ins.addr, kind="fstack")
    return m.fst[k]


def put(m, i, raw):
    k = (m.ftop + i) & 7
    m.fst[k] = raw
    m.fempty &= ~(1 << k)


def push(m, raw):
    k = (m.ftop - 1) & 7
    if not m.fempty >> k & 1:
        raise Fault("x87 stack overflow at %08x" % m.ins.addr)
    m.ftop, m.fst[k] = k, raw
    m.fempty &= ~(1 << k)


def pop(m):
    st(m, 0)
    m.fempty |= 1 << m.ftop
    m.ftop = (m.ftop + 1) & 7


def done(m, fl=0, c1=False, cc=None):
    """The end of an instruction: exception flags, C1, and C0 C2 C3 (cc; None: undefined, "keep": untouched)."""
    sw = (m.fsw & ~C1) | fl | (C1 if c1 else 0)
    m.fundef &= ~C1
    if cc is None:
        m.fundef |= C0 | C2 | C3
    elif cc != "keep":
        sw, m.fundef = (sw & ~(C0 | C2 | C3)) | cc, 0
    m.fsw = sw


def rc(m):
    return m.fcw >> 10 & 3


def pc(m):
    return x87.PREC[m.fcw >> 8 & 3]


def fmt(raw):
    return "%04x%016x" % raw


def call_text(m):
    """The x87 part of a call record: st0 to st7, "-" for an empty register."""
    return " Y " + " ".join("-" if m.fempty >> ((m.ftop + i) & 7) & 1 else fmt(m.fst[(m.ftop + i) & 7]) for i in range(8))


def mock(m, key, n):
    """A mocked callee's effect on the stack. n: the call's index (the scripted results it draws on)."""
    d = m.fn.fdelta.get(key)
    if d is None:
        m.fcall, d = key, 0
    try:
        for _ in range(-d):
            pop(m)
        for j in range(d):
            v = m.rets[(n + 3 + j) % 8]
            raw = x87.from_int(v - (1 << 32) if v >> 31 else v)
            push(m, (raw[0] - 8, raw[1]) if v else raw)
    except Fault:
        raise Fault("x87 stack fault at a mocked call") from None


def result(m):
    return "Y %04x %04x %02x %s %04x" % (m.fcw, m.fsw | m.ftop << 11, m.fempty, " ".join(fmt(r) for r in m.fst), m.fundef)


def x87op(*names):
    def deco(f):
        def g(m, ins):
            try:
                return f(m, ins)
            except x87.Unspecified as e:
                raise Fault("x87: %s" % e) from None
        return op(*names)(g)
    return deco


def fload(m, o):
    """(raw, denormal) of a float or double memory operand, not quieted."""
    u = m.load(m.ea(o), o[5] // 8)
    if m.probe:
        for i, (t, v32, v64) in enumerate(SPECIAL):
            key, v = (m.ins.addr, t), v32 if o[5] == 32 else v64
            if u == v:
                m.goals.add(key)
            elif key not in m.covered:
                mut = m.mutation(o, v)
                if mut:
                    m.sugg.append((key, mut))
    return x87.from_ieee(u, x87.F32 if o[5] == 32 else x87.F64)


def sgn(v, bits):
    return v - (1 << bits) if v >> (bits - 1) else v


@x87op("fld")
def _fld(m, ins):
    o, fl = ins.ops[0], 0
    if o[0] == "st":
        v = st(m, o[1])
    elif o[5] == 80:
        a = m.ea(o)
        v = (m.load((a + 8) & M32, 2), m.load(a, 8))
        x87.cls(v)
    else:
        v, fl = x87.load(m.load(m.ea(o), o[5] // 8), x87.F32 if o[5] == 32 else x87.F64)
        if m.probe:
            fload(m, o)
    push(m, v)
    done(m, fl)


@x87op("fild")
def _fild(m, ins):
    o = ins.ops[0]
    push(m, x87.from_int(sgn(m.load(m.ea(o), o[5] // 8), o[5])))
    done(m)


@x87op("fst")
def _fst(m, ins):
    d, popit = ins.ops
    v, fl, c1 = st(m, 0), 0, False
    if d[0] == "st":
        put(m, d[1], v)
    elif d[5] == 80:
        a = m.ea(d)
        m.store(a, 8, v[1])
        m.store((a + 8) & M32, 2, v[0])
    else:
        bits, fl, c1 = x87.to_ieee(v, x87.F32 if d[5] == 32 else x87.F64, rc(m))
        m.store(m.ea(d), d[5] // 8, bits)
    done(m, fl, c1)
    if popit:
        pop(m)


@x87op("fist")
def _fist(m, ins):
    d, popit = ins.ops
    v = st(m, 0)
    bits, fl, c1 = x87.to_int(v, d[5], rc(m))
    if m.probe:
        m.tag("ie" if fl & IE else "pe" if fl & PE else "x")
    m.store(m.ea(d), d[5] // 8, bits)
    done(m, fl, c1)
    if popit:
        pop(m)


def _arith(m, ins):
    d, src, popit = ins.ops
    name = ins.mn[2:] if ins.mn.startswith("fi") else ins.mn[1:]
    a, den = st(m, d[1]), False
    if src[0] == "st":
        b = st(m, src[1])
    elif ins.mn.startswith("fi"):
        b = x87.from_int(sgn(m.load(m.ea(src), src[5] // 8), src[5]))
    else:
        b, den = fload(m, src)
    if name.endswith("r"):
        a, b, name = b, a, name[:-1]
    r, fl, c1 = x87.binop(name, a, b, pc(m), rc(m), den)
    if m.probe and fl & PE:
        m.tag("up" if c1 else "dn")
    put(m, d[1], r)
    done(m, fl, c1)
    if popit:
        pop(m)


for _a in ("add", "sub", "subr", "mul", "div", "divr"):
    x87op("f" + _a, "fi" + _a)(_arith)

ORDER = {None: C3 | C2 | C0, 1: 0, -1: C0, 0: C3}
TAGS = {None: "un", 1: "gt", -1: "lt", 0: "eq"}


@x87op("fcom", "ficom", "ftst")
def _fcom(m, ins):
    a, den = st(m, 0), False
    if ins.mn == "ftst":
        b, pops, quiet = x87.ZERO, 0, 0
    elif ins.mn == "ficom":
        src, pops = ins.ops
        b, quiet = x87.from_int(sgn(m.load(m.ea(src), src[5] // 8), src[5])), 0
    else:
        src, pops, quiet = ins.ops
        b, den = (st(m, src[1]), False) if src[0] == "st" else fload(m, src)
    o, snan, den = x87.compare(a, b, den)
    fl = (DE if den else 0) | (IE if o is None and (snan or not quiet) else 0)
    if m.probe:
        m.tag(TAGS[o])
    done(m, fl, False, ORDER[o])
    for _ in range(pops):
        pop(m)


@x87op("fcomi")
def _fcomi(m, ins):
    src, popit, quiet = ins.ops
    o, snan, _ = x87.compare(st(m, 0), st(m, src[1]))
    m.zf, m.pf, m.cf = (1, 1, 1) if o is None else (int(o == 0), 0, int(o == -1))
    m.undef = (m.undef & ~(ZF | PF | CF)) | OF | SF | AF  # the manual names only ZF PF CF: the others are not compared
    if m.probe:
        m.tag(TAGS[o])
    done(m, IE if o is None and (snan or not quiet) else 0, False, "keep")
    if popit:
        pop(m)


@x87op("fxam")
def _fxam(m, ins):
    k = (m.ftop) & 7
    raw = m.fst[k]
    if m.fempty >> k & 1:
        cc = C3 | C0
    else:
        se, sig = raw
        ex = se & 0x7FFF
        if ex == 0x7FFF and sig >> 63:
            cc = C2 | C0 if sig == 1 << 63 else C0
        elif ex == 0:
            cc = C3 if sig == 0 else C3 | C2
        else:
            cc = C2 if sig >> 63 else 0
    done(m, 0, bool(raw[0] >> 15), cc)


@x87op("fxch")
def _fxch(m, ins):
    i = ins.ops[0][1]
    a, b = st(m, 0), st(m, i)
    put(m, 0, b)
    put(m, i, a)
    done(m)


@x87op("fchs", "fabs")
def _sign(m, ins):
    se, sig = st(m, 0)
    put(m, 0, ((se ^ 0x8000) if ins.mn == "fchs" else (se & 0x7FFF), sig))
    done(m)


@x87op("fld1", "fldz", "fldpi", "fldl2t", "fldl2e", "fldlg2", "fldln2")
def _const(m, ins):
    push(m, x87.const(ins.mn, rc(m)))
    done(m)


@x87op("fsqrt", "frndint")
def _unary(m, ins):
    r, fl, c1 = x87.sqrt(st(m, 0), pc(m), rc(m)) if ins.mn == "fsqrt" else x87.rndint(st(m, 0), rc(m))
    put(m, 0, r)
    done(m, fl, c1)


@x87op("fprem")
def _fprem(m, ins):
    r, fl, q = x87.prem(st(m, 0), st(m, 1))
    put(m, 0, r)
    if q is None:
        done(m, fl)
    else:
        done(m, fl, bool(q & 1), (C0 if q & 4 else 0) | (C3 if q & 2 else 0))


@x87op("fldcw")
def _fldcw(m, ins):
    v = m.load(m.ea(ins.ops[0]), 2)
    if v & 0x3F != 0x3F or v >> 8 & 3 == 1:
        raise Fault("x87 control word unmasks an exception or holds the reserved precision", kind="fcw")
    m.fcw = v
    m.fundef = CC


@x87op("fnstcw")
def _fnstcw(m, ins):
    m.store(m.ea(ins.ops[0]), 2, m.fcw)


@x87op("fnstsw")
def _fnstsw(m, ins):
    if m.fundef:
        raise Fault("reads undefined x87 condition bits at %08x" % ins.addr)
    m.put(ins.ops[0], m.fsw | m.ftop << 11)


@x87op("fnclex")
def _fnclex(m, ins):
    m.fsw &= CC
    m.fundef = CC


@x87op("fninit")
def _fninit(m, ins):
    m.fcw, m.fsw, m.fempty, m.ftop, m.fundef = 0x37F, 0, 0xFF, 0, 0


@x87op("ffree")
def _ffree(m, ins):
    m.fempty |= 1 << ((m.ftop + ins.ops[0][1]) & 7)


@x87op("fnop")
def _fnop(m, ins):
    return None
