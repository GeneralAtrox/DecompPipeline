"""xbref: the SSE1 instructions, bit-exact, from the Intel reference and IEEE 754 (fpx.py: exact rationals, one
rounding). The processor's own rules are written here independently of the translator's runtime: a NaN operand
comes back quieted, the first operand's before the second's; an invalid operation gives 0xFFC00000; min and max
return the second operand when either is a NaN or both are zero; a conversion that does not fit gives 0x80000000.
MXCSR stays at its reset value (round to nearest, all masked): no translated function writes it."""
from fractions import Fraction

from . import fpx
from .machine import AF, CF, M32, OF, PF, SF, STATUS, ZF, op

QNAN, INF = 0xFFC00000, 0x7F800000


def isnan(u):
    return (u & 0x7FFFFFFF) > INF


def value(u):
    """A finite pattern's exact signed value."""
    s, _, q = fpx.unpack(u)
    return -q if s else q


def arith(kind, a, b):
    if isnan(a):
        return a | 0x400000
    if isnan(b):
        return b | 0x400000
    if kind == "sub":
        kind, b = "add", b ^ 0x80000000
    sa, ka, qa = fpx.unpack(a)
    sb, kb, qb = fpx.unpack(b)
    if kind == "add":
        if ka == "inf" or kb == "inf":
            if ka == kb and sa != sb:
                return QNAN
            return a if ka == "inf" else b
        if qa == 0 and qb == 0:
            return (sa & sb) << 31
        t = (-qa if sa else qa) + (-qb if sb else qb)
        return fpx.pack(1 if t < 0 else 0, abs(t))
    sign = sa ^ sb
    if kind == "mul":
        if ka == "inf" or kb == "inf":
            return QNAN if qa == 0 or qb == 0 else sign << 31 | INF
        return fpx.pack(sign, qa * qb)
    if ka == "inf":
        return QNAN if kb == "inf" else sign << 31 | INF
    if kb == "inf":
        return sign << 31
    if qb == 0:
        return QNAN if qa == 0 else sign << 31 | INF
    return fpx.pack(sign, qa / qb)


def sqrt(a):
    if isnan(a):
        return a | 0x400000
    s, k, q = fpx.unpack(a)
    if q == 0 and k == "num":
        return a
    if s:
        return QNAN
    return a if k == "inf" else fpx.pack(0, fpx.sqrt_mag(q))


def order(a, b):
    """-1, 0, 1, or None when unordered."""
    if isnan(a) or isnan(b):
        return None
    x, y = (float("inf") * (-1 if u >> 31 else 1) if u & 0x7FFFFFFF == INF else value(u) for u in (a, b))
    return (x > y) - (x < y)


def minmax(kind, a, b):
    o = order(a, b)
    return a if o is not None and o == (-1 if kind == "min" else 1) else b


def to_int(a, truncate):
    s, k, q = fpx.unpack(a)
    if k != "num":
        return 0x80000000
    v = -q if s else q
    n = int(v) if truncate else round(v)  # round(): ties to even
    return n & M32 if -(1 << 31) <= n < (1 << 31) else 0x80000000


def from_int(v):
    n = v - (1 << 32) if v >> 31 else v
    return fpx.pack(1 if n < 0 else 0, Fraction(abs(n)))


def compare(a, b, pred):
    o = order(a, b)
    r = (o == 0, o == -1, o in (-1, 0), o is None)[pred & 3] if o is not None or pred & 3 == 3 else False
    return M32 if bool(r) != bool(pred & 4) else 0


SCALAR = {"add": lambda a, b: arith("add", a, b), "sub": lambda a, b: arith("sub", a, b),
          "mul": lambda a, b: arith("mul", a, b), "div": lambda a, b: arith("div", a, b),
          "min": lambda a, b: minmax("min", a, b), "max": lambda a, b: minmax("max", a, b),
          "sqrt": lambda a, b: sqrt(b)}
EDGE_VALUES = (("snan", 0x7FA00001), ("inf", INF), ("zero", 0x80000000), ("big", 0x4F000000), ("neg", 0xC1200000))


def mark(m, *vals):
    """Note the float cases this run met that Ghidra's model does not follow the processor on (a Q line)."""
    for u in vals:
        if isnan(u):
            m.q.add("nan")
        elif u & 0x7F800000 == 0 and u & 0x7FFFFF:
            m.q.add("denormal")


def lanes(m, o, ks):
    if o[0] == "x":
        return [m.xmm[o[1]][k] for k in ks]
    a = m.ea(o)
    return [m.load((a + 4 * i) & M32, 4) for i in range(len(ks))]


def xslot(m, o):
    """The input lane 0 of operand o still holds, as a vector slot, or None."""
    if o[0] == "x":
        return m.xorg[o[1]]
    g = m.org32(o[:5] + (32,) + o[6:])
    return ("m", g[0][1], 4) if g and g[1] == 0 and g[0][0] == "m" else None


def probe(m, o, a, b=None):
    """Edges of a float source: special values, and equality with the other operand of a compare."""
    slot = xslot(m, o)
    for t, v in EDGE_VALUES + ((("eq", b), ("lt", arith("sub", b, 0x3F800000)), ("gt", arith("add", b, 0x3F800000)))
                               if b is not None and not isnan(b) else ()):
        key = (m.ins.addr, t)
        if a == v:
            m.goals.add(key)
        elif slot is not None and key not in m.covered:
            m.sugg.append((key, (slot, v)))


@op("movss")
def _movss(m, ins):
    d, s = ins.ops
    if d[0] == "x":
        v = lanes(m, s, (0,))[0]
        m.xorg[d[1]] = xslot(m, s)
        m.xmm[d[1]] = [v, 0, 0, 0] if s[0] == "m" else [v] + m.xmm[d[1]][1:]
    else:
        m.store(m.ea(d), 4, m.xmm[s[1]][0])


@op("movaps", "movups", "movlps", "movhps")
def _mov(m, ins):
    d, s = ins.ops
    ks = (0, 1, 2, 3) if ins.mn in ("movaps", "movups") else (0, 1) if ins.mn == "movlps" else (2, 3)
    if d[0] == "x":
        v = lanes(m, s, ks)
        if 0 in ks:
            m.xorg[d[1]] = xslot(m, s)
        for k, x in zip(ks, v):
            m.xmm[d[1]][k] = x
    else:
        a = m.ea(d)
        for i, k in enumerate(ks):
            m.store((a + 4 * i) & M32, 4, m.xmm[s[1]][k])


@op("movhlps", "movlhps")
def _movhl(m, ins):
    d, s = ins.ops[0][1], ins.ops[1][1]
    if ins.mn == "movhlps":
        m.xmm[d][0:2], m.xorg[d] = m.xmm[s][2:4], None
    else:
        m.xmm[d][2:4] = m.xmm[s][0:2]


@op("unpcklps", "unpckhps")
def _unpck(m, ins):
    d, s = ins.ops
    lo = 0 if ins.mn == "unpcklps" else 2
    if s[0] == "x":
        b = m.xmm[s[1]][lo:lo + 2]
    else:
        b = [m.load((m.ea(s) + 4 * (lo + i)) & M32, 4) for i in range(2)]
    a = m.xmm[d[1]]
    m.xmm[d[1]], m.xorg[d[1]] = [a[lo], b[0], a[lo + 1], b[1]], m.xorg[d[1]] if lo == 0 else None


@op("shufps")
def _shuf(m, ins):
    d, s, i = ins.ops[0], ins.ops[1], ins.ops[2][1]
    pick = (i & 3, (i >> 2) & 3, (i >> 4) & 3, i >> 6)
    a = m.xmm[d[1]]
    if s[0] == "x":
        b = m.xmm[s[1]]
    else:
        b = {k: m.load((m.ea(s) + 4 * k) & M32, 4) for k in sorted(set(pick[2:]))}
    m.xmm[d[1]], m.xorg[d[1]] = [a[pick[0]], a[pick[1]], b[pick[2]], b[pick[3]]], None


@op("andps", "andnps", "orps", "xorps")
def _logic(m, ins):
    d, s = ins.ops
    b, a = lanes(m, s, (0, 1, 2, 3)), m.xmm[d[1]]
    f = {"andps": lambda x, y: x & y, "andnps": lambda x, y: ~x & y & M32, "orps": lambda x, y: x | y,
         "xorps": lambda x, y: x ^ y}[ins.mn]
    m.xmm[d[1]], m.xorg[d[1]] = [f(x, y) for x, y in zip(a, b)], None


def _arith(m, ins):
    d, s = ins.ops
    f = SCALAR[ins.mn[:-2]]
    ks = (0,) if ins.mn.endswith("ss") else (0, 1, 2, 3)
    b = lanes(m, s, ks)
    if m.probe:
        probe(m, s, b[0])
    for k, y in zip(ks, b):
        a = m.xmm[d[1]][k]
        m.xmm[d[1]][k] = f(a, y)
        mark(m, a, y, m.xmm[d[1]][k])
    if ins.mn[:3] in ("min", "max"):
        m.q.add("minmax")
    m.xorg[d[1]] = None


for _n in SCALAR:
    op(_n + "ss", _n + "ps")(_arith)


@op("comiss", "ucomiss")
def _comi(m, ins):
    d, s = ins.ops
    a, b = m.xmm[d[1]][0], lanes(m, s, (0,))[0]
    if m.probe:
        probe(m, s, b, a)
        probe(m, d, a, b)
    o = order(a, b)
    mark(m, a, b)
    m.zf, m.pf, m.cf = (1, 1, 1) if o is None else (int(o == 0), 0, int(o == -1))
    m.of = m.sf = m.af = 0
    m.undef &= ~STATUS
    if m.probe:
        m.tag("un" if o is None else ("lt", "eq", "gt")[o + 1])


@op("cvtsi2ss")
def _cvtsi(m, ins):
    d, s = ins.ops
    m.xmm[d[1]][0], m.xorg[d[1]] = from_int(m.get(s)), None


@op("cvttss2si", "cvtss2si")
def _cvtss(m, ins):
    d, s = ins.ops
    b = lanes(m, s, (0,))[0]
    if m.probe:
        probe(m, s, b)
    mark(m, b)
    m.put(d, to_int(b, ins.mn == "cvttss2si"))
    if m.get(d) == 0x80000000:
        m.q.add("convert-range")


@op("cmpss", "cmpps")
def _cmp(m, ins):
    d, s, i = ins.ops
    ks = (0,) if ins.mn == "cmpss" else (0, 1, 2, 3)
    b = lanes(m, s, ks)
    if m.probe:
        probe(m, s, b[0], m.xmm[d[1]][0])
    for k, y in zip(ks, b):
        mark(m, m.xmm[d[1]][k], y)
        m.xmm[d[1]][k] = compare(m.xmm[d[1]][k], y, i[1])
    m.xorg[d[1]] = None


@op("movmskps")
def _movmsk(m, ins):
    x = m.xmm[ins.ops[1][1]]
    m.put(ins.ops[0], sum((x[k] >> 31) << k for k in range(4)))


assert AF | CF | OF | PF | SF | ZF == STATUS
