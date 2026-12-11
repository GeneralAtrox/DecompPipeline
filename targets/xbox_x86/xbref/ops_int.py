"""xbref: the integer instructions. Each handler is written from the Intel reference in plain integer arithmetic
(carry from the wide sum, overflow from the signed range, AF from the low nibbles), deliberately not in the shape
the lifter's C uses, so the two can disagree. A handler returns the next address, or None to fall through."""
from . import edges
from .machine import AF, CF, M32, OF, PAR, PF, SF, STATUS, ZF, Fault, op

CCS = ("o", "no", "b", "ae", "e", "ne", "be", "a", "s", "ns", "p", "np", "l", "ge", "le", "g")
CC_NEED = (OF, CF, ZF, CF | ZF, SF, PF, SF | OF, ZF | SF | OF)
CC_IDX = {n: i for i, n in enumerate(CCS)}
ESP = ("r", 4, 32)


def nb(o):
    return o[5] if o[0] == "m" else o[2]


def sgn(v, bits):
    return v - (1 << bits) if v >> (bits - 1) else v


def szp(m, r, bits):
    m.zf = 1 if r == 0 else 0
    m.sf = r >> (bits - 1)
    m.pf = PAR[r & 0xFF]


def moved(m, d, k):
    """Provenance of a 32-bit destination after adding the constant k to it."""
    g = m.org32(d)
    return (g[0], (g[1] + k) & M32) if g else None


@op("add", "adc")
def _add(m, ins):
    d, s = ins.ops
    bits = nb(d)
    a, b, c = m.get(d), m.get(s), 0
    if ins.mn == "adc":
        m.need(CF)
        c = m.cf
    t = a + b + c
    r = t & ((1 << bits) - 1)
    st = sgn(a, bits) + sgn(b, bits) + c
    m.cf = t >> bits
    m.of = 0 if -(1 << (bits - 1)) <= st < (1 << (bits - 1)) else 1
    m.af = 1 if (a & 15) + (b & 15) + c > 15 else 0
    szp(m, r, bits)
    m.undef &= ~STATUS
    if m.probe:
        edges.alu(m, ins, a, b, r, bits)
    m.put(d, r, moved(m, d, b) if bits == 32 and s[0] == "i" and ins.mn == "add" else None)


@op("sub", "sbb", "cmp")
def _sub(m, ins):
    d, s = ins.ops
    bits = nb(d)
    a, b, c = m.get(d), m.get(s), 0
    if ins.mn == "sbb":
        m.need(CF)
        c = m.cf
    t = a - b - c
    r = t & ((1 << bits) - 1)
    st = sgn(a, bits) - sgn(b, bits) - c
    m.cf = 1 if t < 0 else 0
    m.of = 0 if -(1 << (bits - 1)) <= st < (1 << (bits - 1)) else 1
    m.af = 1 if (a & 15) - (b & 15) - c < 0 else 0
    szp(m, r, bits)
    m.undef &= ~STATUS
    if m.probe:
        edges.alu(m, ins, a, b, r, bits)
    if ins.mn != "cmp":
        m.put(d, r, moved(m, d, -b) if bits == 32 and s[0] == "i" and ins.mn == "sub" else None)


@op("and", "or", "xor", "test")
def _logic(m, ins):
    d, s = ins.ops
    bits = nb(d)
    a, b = m.get(d), m.get(s)
    r = a & b if ins.mn in ("and", "test") else a | b if ins.mn == "or" else a ^ b
    m.cf = m.of = 0
    szp(m, r, bits)
    m.undef = (m.undef & ~STATUS) | AF
    if m.probe:
        edges.alu(m, ins, a, b, r, bits)
    if ins.mn != "test":
        m.put(d, r)


@op("inc", "dec")
def _incdec(m, ins):
    d = ins.ops[0]
    bits = nb(d)
    a = m.get(d)
    k = 1 if ins.mn == "inc" else -1
    r = (a + k) & ((1 << bits) - 1)
    m.of = 1 if sgn(a, bits) + k != sgn(r, bits) else 0
    m.af = 1 if (a & 15) == (15 if k == 1 else 0) else 0
    szp(m, r, bits)
    m.undef &= ~(STATUS & ~CF)
    if m.probe:
        edges.unary(m, ins, a, r, bits)
    m.put(d, r, moved(m, d, k) if bits == 32 else None)


@op("neg")
def _neg(m, ins):
    d = ins.ops[0]
    bits = nb(d)
    a = m.get(d)
    r = -a & ((1 << bits) - 1)
    m.cf = 1 if a else 0
    m.of = 1 if a == 1 << (bits - 1) else 0
    m.af = 1 if a & 15 else 0
    szp(m, r, bits)
    m.undef &= ~STATUS
    if m.probe:
        edges.unary(m, ins, a, r, bits)
    m.put(d, r)


@op("not")
def _not(m, ins):
    d = ins.ops[0]
    m.put(d, ~m.get(d) & ((1 << nb(d)) - 1))


@op("shl", "shr", "sar", "rol", "ror")
def _shift(m, ins):
    d, cnt = ins.ops
    bits, mn = nb(d), ins.mn
    n = m.get(cnt) & 31
    a = m.get(d)
    if m.probe:
        edges.shift(m, ins, a, n, bits)
    if n == 0:  # no flag changes; a memory destination is still written back unchanged (as Ghidra's p-code does)
        if d[0] == "m":
            m.put(d, a, m.org32(d) if bits == 32 else None)
        return
    mask, top = (1 << bits) - 1, bits - 1
    if mn in ("rol", "ror"):
        k = n % bits
        if mn == "ror":
            k = (bits - k) % bits
        r = ((a << k) | (a >> (bits - k))) & mask
        m.cf = r & 1 if mn == "rol" else r >> top
        if n == 1:
            m.of = (r >> top) ^ m.cf if mn == "rol" else (r >> top) ^ (r >> (top - 1) & 1)
        m.undef &= ~CF
        m.undef = m.undef & ~OF if n == 1 else m.undef | OF
        m.put(d, r)
        return
    if mn == "shl":
        r = (a << n) & mask
        m.cf = (a >> (bits - n)) & 1 if n <= bits else 0
        of = (r >> top) ^ m.cf
    elif mn == "shr":
        r = a >> n
        m.cf = (a >> (n - 1)) & 1
        of = a >> top
    else:
        sa = sgn(a, bits)
        r = (sa >> n) & mask
        m.cf = (sa >> (n - 1)) & 1
        of = 0
    szp(m, r, bits)
    m.undef = (m.undef & ~(CF | ZF | SF | PF)) | AF
    if n == 1:
        m.of = of
        m.undef &= ~OF
    else:
        m.undef |= OF
    m.put(d, r)


@op("mul", "imul")
def _mul(m, ins):
    ops, signed = ins.ops, ins.mn == "imul"
    if len(ops) > 1:
        d, x, y = ops[0], ops[-2] if len(ops) == 3 else ops[0], ops[-1]
        bits = nb(d)
        a, b = m.get(x), m.get(y)
        p = sgn(a, bits) * sgn(b, bits)
        r = p & ((1 << bits) - 1)
        m.cf = m.of = 0 if sgn(r, bits) == p else 1
        if m.probe:
            edges.mul(m, x, a, b, bits)
        m.put(d, r)
    else:
        s = ops[0]
        bits = nb(s)
        mask = (1 << bits) - 1
        a, b = m.r[0] & mask, m.get(s)
        p = sgn(a, bits) * sgn(b, bits) if signed else a * b
        lo, hi = p & mask, (p >> bits) & mask
        m.cf = m.of = (0 if sgn(lo, bits) == p else 1) if signed else (1 if hi else 0)
        if m.probe:
            edges.mul(m, s, b, a, bits)
        if bits == 8:
            m.put(("r", 0, 16), hi << 8 | lo)
        else:
            m.put(("r", 0, bits), lo)
            m.put(("r", 2, bits), hi)
    m.undef = (m.undef & ~(CF | OF)) | ZF | SF | PF | AF


@op("mov")
def _mov(m, ins):
    d, s = ins.ops
    v = m.get(s)
    g = m.org32(s) if nb(d) == 32 else None
    if g and m.probe and s[0] == "m":
        m.recent.append((g[0], (v - g[1]) & M32))
    m.put(d, v, g)


@op("movzx", "movsx")
def _ext(m, ins):
    d, s = ins.ops
    v, sb = m.get(s), nb(s)
    if m.probe:
        edges.ext(m, s, v, sb)
    m.put(d, (sgn(v, sb) if ins.mn == "movsx" else v) & ((1 << nb(d)) - 1))


@op("lea")
def _lea(m, ins):
    d, s = ins.ops
    g = m.org[s[1]] if s[1] is not None and s[2] is None and d[2] == 32 else None
    if m.probe and s[2] is not None:
        edges.lea(m, s)
    m.put(d, m.ea(s) & ((1 << d[2]) - 1), (g[0], (g[1] + s[4]) & M32) if g else None)


@op("push")
def _push(m, ins):
    s = ins.ops[0]
    v, g = m.get(s), m.org32(s)
    m.r[4] = (m.r[4] - 4) & M32
    m.store(m.r[4], 4, v)
    if g:
        m.shadow[m.r[4]] = g


@op("pop")
def _pop(m, ins):
    src = ("m", 4, None, 1, 0, 32)
    v, g = m.get(src), m.org32(src)
    m.r[4] = (m.r[4] + 4) & M32
    m.put(ins.ops[0], v, g)


@op("xchg")
def _xchg(m, ins):
    x, y = ins.ops
    a, b, ga, gb = m.get(x), m.get(y), m.org32(x), m.org32(y)
    m.put(x, b, gb)
    m.put(y, a, ga)


@op("leave")
def _leave(m, ins):
    m.r[4] = m.r[5]
    src = ("m", 4, None, 1, 0, 32)
    v, g = m.get(src), m.org32(src)
    m.r[4] = (m.r[4] + 4) & M32
    m.r[5], m.org[5] = v, g


@op("nop")
def _nop(m, ins):
    return None


@op("cdq")
def _cdq(m, ins):
    m.put(("r", 2, 32), M32 if m.r[0] >> 31 else 0)


@op("cwd")
def _cwd(m, ins):
    m.put(("r", 2, 16), 0xFFFF if m.r[0] & 0x8000 else 0)


@op("cwde")
def _cwde(m, ins):
    m.put(("r", 0, 32), sgn(m.r[0] & 0xFFFF, 16) & M32)


@op("cbw")
def _cbw(m, ins):
    m.put(("r", 0, 16), sgn(m.r[0] & 0xFF, 8) & 0xFFFF)


def cond(m, cc):
    if cc == "ecxz":
        return 1 if m.r[1] == 0 else 0
    i = CC_IDX[cc]
    k = i >> 1
    m.need(CC_NEED[k])
    v = (m.of, m.cf, m.zf, m.cf | m.zf, m.sf, m.pf, m.sf ^ m.of, m.zf | (m.sf ^ m.of))[k]
    return v ^ (i & 1)


def _jcc(m, ins):
    t = cond(m, ins.mn[1:])
    if m.probe:
        m.tag("T" if t else "N")
    if not t:
        return None
    tgt = ins.ops[0][1]  # outside the body: a conditional tail call (func.walk)
    return tgt if tgt in m.fn.insns else m.mock(tgt, m.fn.purge, tgt)


def _setcc(m, ins):
    t = cond(m, ins.mn[3:])
    if m.probe:
        m.tag("T" if t else "N")
    m.put(ins.ops[0], t)


def _cmov(m, ins):
    t = cond(m, ins.mn[4:])
    if m.probe:
        m.tag("T" if t else "N")
    if t:
        m.put(ins.ops[0], m.get(ins.ops[1]), m.org32(ins.ops[1]) if nb(ins.ops[0]) == 32 else None)
    elif ins.ops[1][0] == "m":
        m.get(ins.ops[1])  # the processor reads the source even when it does not move it


for _c in CCS:
    op("j" + _c)(_jcc)
    op("set" + _c)(_setcc)
    op("cmov" + _c)(_cmov)
op("jecxz")(_jcc)


@op("jmp")
def _jmp(m, ins):
    o = ins.ops[0]
    fn = m.fn
    if o[0] == "j":
        t = o[1]
        return t if t in fn.insns else m.mock(t, fn.purge, t)
    t = m.get(o)
    if getattr(ins, "table", None) is not None:
        if t not in fn.insns:
            raise Fault("leaves the body at %08x" % t)
        return t
    return m.mock(t, fn.sites, ins.addr)


@op("call")
def _call(m, ins):
    o = ins.ops[0]
    fn = m.fn
    t = o[1] if o[0] == "j" else m.get(o)
    m.r[4] = (m.r[4] - 4) & M32
    m.store(m.r[4], 4, ins.addr + ins.size)
    return m.mock(t, fn.purge, t) if o[0] == "j" else m.mock(t, fn.sites, ins.addr)


@op("ret")
def _ret(m, ins):
    t = m.load(m.r[4], 4)
    m.r[4] = (m.r[4] + 4 + ins.ops[0][1]) & M32
    return t
