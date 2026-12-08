"""xbref: string instructions, divide, and the flag instructions. Written from the Intel reference."""
from . import edges
from .machine import AF, CF, M32, PAR, PF, SF, STATUS, ZF, Fault, op
from .ops_int import nb, sgn, szp

STEP = {"movs": (6, 7), "cmps": (6, 7), "stos": (7,), "scas": (7,), "lods": (6,)}


def _compare(m, a, b, bits):
    t = a - b
    r = t & ((1 << bits) - 1)
    st = sgn(a, bits) - sgn(b, bits)
    m.cf = 1 if t < 0 else 0
    m.of = 0 if -(1 << (bits - 1)) <= st < (1 << (bits - 1)) else 1
    m.af = 1 if (a & 15) - (b & 15) < 0 else 0
    szp(m, r, bits)
    m.undef &= ~STATUS


@op("movs", "stos", "lods", "cmps", "scas")
def _string(m, ins):
    bits, rep = ins.ops
    mn, n = ins.mn, bits // 8
    step = -n if m.df else n
    mask = (1 << bits) - 1
    r, first = m.r, True
    if rep and m.probe:
        edges.rep(m, r[1])
    while True:
        if rep and r[1] == 0:
            break
        if not first:  # each repeat is a step of the run, as in the answer key
            m.steps += 1
            if m.steps > m.limit:
                raise Fault("step limit")
        first = False
        if mn == "movs":
            m.store(r[7], n, m.load(r[6], n))
        elif mn == "stos":
            m.store(r[7], n, r[0] & mask)
        elif mn == "lods":
            m.put(("r", 0, bits), m.load(r[6], n))
        elif mn == "cmps":
            _compare(m, m.load(r[6], n), m.load(r[7], n), bits)
        else:
            _compare(m, r[0] & mask, m.load(r[7], n), bits)
        for k in STEP[mn]:
            r[k] = (r[k] + step) & M32
            g = m.org[k]
            m.org[k] = (g[0], (g[1] + step) & M32) if g else None
        if not rep:
            break
        r[1], m.org[1] = (r[1] - 1) & M32, None
        if mn in ("cmps", "scas") and m.zf != (1 if rep == 0xF3 else 0):
            break


@op("div", "idiv")
def _div(m, ins):
    s = ins.ops[0]
    bits = nb(s)
    mask = (1 << bits) - 1
    b = m.get(s)
    a = m.r[0] & 0xFFFF if bits == 8 else ((m.r[2] & mask) << bits) | (m.r[0] & mask)
    if m.probe:
        edges.div(m, s, a, b, bits, ins.mn == "idiv")
    if b == 0:
        raise Fault("divide fault at %08x" % ins.addr)
    if ins.mn == "idiv":
        sa, sb = sgn(a, 2 * bits), sgn(b, bits)
        q = abs(sa) // abs(sb)
        if (sa < 0) != (sb < 0):
            q = -q
        rem = sa - q * sb
        if not -(1 << (bits - 1)) <= q < (1 << (bits - 1)):
            raise Fault("divide fault at %08x" % ins.addr)
    else:
        q, rem = divmod(a, b)
        if q > mask:
            raise Fault("divide fault at %08x" % ins.addr)
    if bits == 8:
        m.put(("r", 0, 16), (rem & 0xFF) << 8 | (q & 0xFF))
    else:
        m.put(("r", 0, bits), q & mask)
        m.put(("r", 2, bits), rem & mask)
    m.undef |= STATUS


@op("lahf")
def _lahf(m, ins):
    m.need(SF | ZF | AF | PF | CF)
    m.put(("r", 4, 8), m.sf << 7 | m.zf << 6 | m.af << 4 | m.pf << 2 | 2 | m.cf)


@op("sahf")
def _sahf(m, ins):
    v = (m.r[0] >> 8) & 0xFF
    m.sf, m.zf, m.af, m.pf, m.cf = v >> 7, v >> 6 & 1, v >> 4 & 1, v >> 2 & 1, v & 1
    m.undef &= ~(SF | ZF | AF | PF | CF)


@op("cld", "std")
def _df(m, ins):
    m.df = 1 if ins.mn == "std" else 0


@op("clc", "stc", "cmc")
def _cf(m, ins):
    if ins.mn == "cmc":
        m.need(CF)
        m.cf ^= 1
    else:
        m.cf = 1 if ins.mn == "stc" else 0
    m.undef &= ~CF


assert PAR[0] == 1 and PAR[1] == 0 and PAR[3] == 1, "the parity table is the wrong way round"
