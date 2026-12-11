"""xbref: bit scans and tests, double shifts, rotates through carry, cmpxchg and xadd, xlatb, loop, enter, pushfd,
popfd and salc. Written from the Intel reference, one step at a time where the lifter's C works in one expression
(rcl, rcr), so the two can disagree."""
from .machine import AF, CF, M32, OF, PF, SF, STATUS, ZF, op
from .ops_int import nb, sgn, szp
from .ops_more import _compare


@op("bsf", "bsr")
def _scan(m, ins):
    d, s = ins.ops
    v = m.get(s)
    m.zf = 1 if v == 0 else 0
    if v:
        m.put(d, (v & -v).bit_length() - 1 if ins.mn == "bsf" else v.bit_length() - 1)
    m.undef = (m.undef & ~ZF) | CF | OF | SF | AF | PF


def _bit(mn, v, k):
    return {"bts": v | 1 << k, "btr": v & ~(1 << k), "btc": v ^ 1 << k}[mn]


@op("bt", "bts", "btr", "btc")
def _bt(m, ins):
    d, s = ins.ops
    bits, off = nb(d), m.get(s)
    if d[0] == "m" and s[0] == "r":
        a, k = (m.ea(d) + (sgn(off, 32) >> 5) * 4) & M32, off & 31
        v = m.load(a, 4)
        m.cf = v >> k & 1
        if ins.mn != "bt":
            m.store(a, 4, _bit(ins.mn, v, k) & M32)
    else:
        k = off & (bits - 1)
        v = m.get(d)
        m.cf = v >> k & 1
        if ins.mn != "bt":
            m.put(d, _bit(ins.mn, v, k) & ((1 << bits) - 1))
    m.undef = (m.undef & ~CF) | OF | SF | AF | PF


def _unchanged(m, d, a):
    if d[0] == "m":
        m.put(d, a, m.org32(d))


@op("shld", "shrd")
def _dshift(m, ins):
    d, s, c = ins.ops
    n, a = m.get(c) & 31, m.get(d)
    if n == 0:
        return _unchanged(m, d, a)
    b = m.get(s)
    if ins.mn == "shld":
        r, m.cf = ((a << n) | (b >> (32 - n))) & M32, a >> (32 - n) & 1
    else:
        r, m.cf = ((a >> n) | (b << (32 - n))) & M32, a >> (n - 1) & 1
    szp(m, r, 32)
    m.undef = (m.undef & ~(CF | ZF | SF | PF)) | AF
    if n == 1:
        m.of = (r ^ a) >> 31 & 1
        m.undef &= ~OF
    else:
        m.undef |= OF
    m.put(d, r)


@op("rcl", "rcr")
def _rc(m, ins):
    d, c = ins.ops
    bits = nb(d)
    n, a = m.get(c) & 31, m.get(d)
    if n == 0:
        return _unchanged(m, d, a)
    m.need(CF)
    v, top = m.cf << bits | a, bits - 1
    for _ in range(n % (bits + 1)):
        v = ((v << 1) | (v >> bits)) & ((2 << bits) - 1) if ins.mn == "rcl" else (v >> 1) | ((v & 1) << bits)
    r, m.cf = v & ((1 << bits) - 1), v >> bits
    if n == 1:
        m.of = (r >> top) ^ m.cf if ins.mn == "rcl" else (r >> top) ^ (r >> (top - 1) & 1)
        m.undef &= ~OF
    else:
        m.undef |= OF
    m.undef &= ~CF
    m.put(d, r)


@op("cmpxchg")
def _cmpxchg(m, ins):
    d, s = ins.ops
    acc = ("r", 0, nb(d))
    a, b = m.get(acc), m.get(d)
    _compare(m, a, b, nb(d))
    if m.zf:
        m.put(d, m.get(s))
    else:
        _unchanged(m, d, b)
        m.put(acc, b)


@op("xadd")
def _xadd(m, ins):
    d, s = ins.ops
    bits = nb(d)
    a, b = m.get(d), m.get(s)
    t, st = a + b, sgn(a, bits) + sgn(b, bits)
    r = t & ((1 << bits) - 1)
    m.cf = 1 if t >> bits else 0
    m.of = 0 if -(1 << (bits - 1)) <= st < (1 << (bits - 1)) else 1
    m.af = 1 if (a & 15) + (b & 15) > 15 else 0
    szp(m, r, bits)
    m.undef &= ~STATUS
    m.put(s, a)
    m.put(d, r)


@op("xlatb")
def _xlatb(m, ins):
    m.put(("r", 0, 8), m.load((m.r[3] + (m.r[0] & 0xFF)) & M32, 1))


@op("loop", "loope", "loopne")
def _loop(m, ins):
    m.r[1], m.org[1] = (m.r[1] - 1) & M32, None
    t = m.r[1] != 0
    if ins.mn != "loop":
        m.need(ZF)
        t = t and m.zf == (1 if ins.mn == "loope" else 0)
    if m.probe:
        m.tag("T" if t else "N")
    if not t:
        return None
    tgt = ins.ops[0][1]
    return tgt if tgt in m.fn.insns else m.mock(tgt, m.fn.purge, tgt)


def _push(m, v):
    m.r[4] = (m.r[4] - 4) & M32
    m.store(m.r[4], 4, v)


@op("enter")
def _enter(m, ins):
    _push(m, m.r[5])
    m.r[5], m.org[5] = m.r[4], None
    m.r[4] = (m.r[4] - ins.ops[0][1]) & M32


@op("pushfd")
def _pushfd(m, ins):
    m.need(STATUS)
    _push(m, m.flags_word() | 0x202)


@op("popfd")
def _popfd(m, ins):
    v = m.load(m.r[4], 4)
    m.r[4] = (m.r[4] + 4) & M32
    m.cf, m.pf, m.af, m.zf, m.sf = v & 1, v >> 2 & 1, v >> 4 & 1, v >> 6 & 1, v >> 7 & 1
    m.df, m.of = v >> 10 & 1, v >> 11 & 1
    m.undef &= ~STATUS


@op("salc")
def _salc(m, ins):
    m.need(CF)
    m.put(("r", 0, 8), 0xFF if m.cf else 0)
