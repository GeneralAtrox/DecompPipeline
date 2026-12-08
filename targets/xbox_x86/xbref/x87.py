"""xbref: x87 arithmetic on the 80-bit extended format, in integer arithmetic only (no host floating point).

This is the x87 answer key (docs/XBOX_X86_TARGET.md: Ghidra's model ignores the control word), so it is written from
the Intel manuals' rules alone and checked by a second, differently written oracle (x87_check.py: exact rationals).
A raw value is (se, sig): sign and 15-bit exponent, and the 64-bit significand with its explicit integer bit.
A finite value is handled exactly as m * 2**e with Python integers; every result is rounded once, to the precision
(24, 53 or 64 bits) and rounding (0 nearest-even, 1 down, 2 up, 3 chop) the control word holds. Results are
(raw, exception flags, C1): C1 is set when the magnitude was rounded up.

Where the published specification leaves a result open, Unspecified is raised and the vector is not judged: an
unsupported encoding, two NaNs that differ only in sign, a denormal operand together with a NaN or an invalid
operation (which flags are set is not stated), fprem by infinity or with an exponent difference of 64 or more.
"""
import math

IE, DE, ZE, OE, UE, PE, SF = 1, 2, 4, 8, 0x10, 0x20, 0x40
C0, C1, C2, C3 = 0x100, 0x200, 0x400, 0x4000
BIAS, EMIN = 16383, -16382
EXT, F64, F32 = (64, -16382, 16383), (53, -1022, 1023), (24, -126, 127)
PREC = {0: 24, 2: 53, 3: 64}
QNAN = (0xFFFF, 0xC000000000000000)
ZERO = (0, 0)


class Unspecified(Exception):
    """A case the published specification leaves open."""


def cls(v):
    """(kind, sign, m, e): z zero, n normal, d denormal, i infinity, q quiet NaN, s signalling NaN; a finite
    value is m * 2**e."""
    se, sig = v
    s, ex = se >> 15, se & 0x7FFF
    if ex == 0x7FFF:
        if not sig >> 63:
            raise Unspecified("unsupported 80-bit encoding")
        if sig == 1 << 63:
            return "i", s, 0, 0
        return ("q" if sig >> 62 & 1 else "s"), s, sig, 0
    if ex == 0:
        return ("z", s, 0, 0) if sig == 0 else ("d", s, sig, EMIN - 63)
    if not sig >> 63:
        raise Unspecified("unsupported 80-bit encoding")
    return "n", s, sig, ex - BIAS - 63


def isnan(k):
    return k == "q" or k == "s"


def rnd(s, m, sticky, drop, rc):
    """m without its low `drop` bits, rounded: (n, inexact, rounded up in magnitude). sticky: the value has a
    non-zero part below m's last bit."""
    if drop <= 0:
        assert not sticky, "a sticky part needs bits to drop"
        return m << -drop, False, False
    q, r = m >> drop, m & ((1 << drop) - 1)
    half = 1 << (drop - 1)
    inexact = bool(r or sticky)
    if rc == 0:
        up = r > half or (r == half and (sticky or q & 1 == 1))
    elif rc == 3:
        up = False
    else:
        up = inexact and (rc == 2) != bool(s)
    return q + up, inexact, bool(up)


def fit(s, m, e, sticky, p, rc, fmt=EXT):
    """m * 2**e (m > 0) rounded to p bits in a format (width, emin, emax): (kind, n, lsb, flags, up); kind f is
    n * 2**lsb, i infinity, z zero. Tininess is detected after rounding; a tiny result is rounded again where a
    denormal's last bit is (or at the p-bit position when that is coarser), and UE is set when that is inexact."""
    width, emin, emax = fmt
    bl = m.bit_length()
    assert not sticky or bl >= 68
    lsb = bl - p + e
    n, inexact, up = rnd(s, m, sticky, bl - p, rc)
    if n >> p:
        n, lsb = n >> 1, lsb + 1
    top = lsb + p - 1
    if top > emax:
        if rc == 0 or (rc == 2 and not s) or (rc == 1 and s):
            return "i", 0, 0, OE | PE, True
        return "f", (1 << p) - 1, emax - p + 1, OE | PE, False
    if top < emin:
        lsb = max(bl - p + e, emin - width + 1)
        n, inexact, up = rnd(s, m, sticky, lsb - e, rc)
        return ("f" if n else "z"), n, lsb, (UE | PE if inexact else 0), up
    return "f", n, lsb, (PE if inexact else 0), up


def enc(s, r, fmt=EXT):
    """The bits of a fit() result: a raw pair for EXT, an IEEE pattern for F32 and F64."""
    kind, n, lsb = r[:3]
    width, emin, _ = fmt
    top = n.bit_length() - 1 + lsb
    if fmt is EXT:
        if kind == "i":
            return s << 15 | 0x7FFF, 1 << 63
        if kind == "z":
            return s << 15, 0
        if top >= emin:
            return s << 15 | (top + BIAS), n << (64 - n.bit_length())
        return s << 15, n << (lsb - (emin - 63))
    eb = 8 if width == 24 else 11
    sign = s << (width - 1 + eb)
    if kind == "i":
        return sign | ((1 << eb) - 1) << (width - 1)
    if kind == "z":
        return sign
    if top >= emin:
        return sign | (top - emin + 1) << (width - 1) | ((n << (width - n.bit_length())) & ((1 << (width - 1)) - 1))
    return sign | n << (lsb - (emin - width + 1))


def k_add(a, b, rc):
    (ka, sa, ma, ea), (kb, sb, mb, eb) = a, b
    if ka == "i" or kb == "i":
        if ka == kb and sa != sb:
            return ("inv",)
        return "i", sa if ka == "i" else sb
    e = min(ea, eb)
    t = (-ma if sa else ma) * (1 << (ea - e)) + (-mb if sb else mb) * (1 << (eb - e))
    if t == 0:  # two zeros of one sign keep it; an exact cancellation is +0, or -0 when rounding down
        return "z", sa if sa == sb else int(rc == 1)
    return "f", int(t < 0), abs(t), e, False


def k_mul(a, b, rc):
    (ka, sa, ma, ea), (kb, sb, mb, eb) = a, b
    s = sa ^ sb
    if ka == "i" or kb == "i":
        return ("inv",) if "z" in (ka, kb) else ("i", s)
    if "z" in (ka, kb):
        return "z", s
    return "f", s, ma * mb, ea + eb, False


def k_div(a, b, rc):
    (ka, sa, ma, ea), (kb, sb, mb, eb) = a, b
    s = sa ^ sb
    if ka == "i":
        return ("inv",) if kb == "i" else ("i", s)
    if kb == "i":
        return "z", s
    if kb == "z":
        return ("inv",) if ka == "z" else ("zd", s)
    if ka == "z":
        return "z", s
    q, r = divmod(ma << 200, mb)
    return "f", s, q, ea - eb - 200, r != 0


KERNEL = {"add": k_add, "sub": k_add, "mul": k_mul, "div": k_div}


def nan2(ra, rb, a, b):
    """The NaN two operands give when at least one is a NaN (Intel SDM volume 1, table 4-7, x87 column)."""
    fl = IE if "s" in (a[0], b[0]) else 0
    if isnan(a[0]) and isnan(b[0]):
        if a[0] != b[0]:
            pick = ra if a[0] == "q" else rb
        elif ra[1] != rb[1]:
            pick = ra if ra[1] > rb[1] else rb
        elif ra == rb:
            pick = ra
        else:
            raise Unspecified("two NaNs with equal significands and different signs")
    else:
        pick = ra if isnan(a[0]) else rb
    return (pick[0], pick[1] | 1 << 62), fl, False


def finish(r, p, rc, den=False):
    if r[0] in ("inv", "zd"):
        if den:
            raise Unspecified("a denormal operand with an invalid operation or a zero divide")
        return (QNAN, IE, False) if r[0] == "inv" else ((r[1] << 15 | 0x7FFF, 1 << 63), ZE, False)
    fl = DE if den else 0
    if r[0] in "iz":
        return enc(r[1], (r[0], 0, 0)), fl, False
    _, s, m, e, sticky = r
    k = fit(s, m, e, sticky, p, rc)
    return enc(s, k), fl | k[3], k[4]


def binop(kind, ra, rb, p, rc, den=False):
    """ra kind rb for add, sub, mul, div. den: an operand came from a denormal float or double in memory."""
    a, b = cls(ra), cls(rb)
    den = den or "d" in (a[0], b[0])
    if isnan(a[0]) or isnan(b[0]):
        if den:
            raise Unspecified("a denormal operand with a NaN")
        return nan2(ra, rb, a, b)
    if kind == "sub":
        b = (b[0], b[1] ^ 1, b[2], b[3])
    return finish(KERNEL[kind](a, b, rc), p, rc, den)


def sqrt(ra, p, rc):
    k, s, m, e = cls(ra)
    if isnan(k):
        return (ra[0], ra[1] | 1 << 62), (IE if k == "s" else 0), False
    if k == "z":
        return ra, 0, False
    if s:
        return finish(("inv",), p, rc, k == "d")
    if k == "i":
        return ra, 0, False
    if e & 1:
        m, e = m << 1, e - 1
    n = m << 200
    r = math.isqrt(n)
    return finish(("f", 0, r, (e - 200) // 2, r * r != n), p, rc, k == "d")


def from_ieee(u, fmt):
    """(raw, denormal) of a float or double pattern, exactly; a NaN keeps its payload and is not quieted."""
    p, emin, _ = fmt
    eb = 8 if p == 24 else 11
    s, ex, f = u >> (p - 1 + eb), (u >> (p - 1)) & ((1 << eb) - 1), u & ((1 << (p - 1)) - 1)
    if ex == (1 << eb) - 1:
        return (s << 15 | 0x7FFF, 1 << 63 | f << (64 - p)), False
    if ex == 0:
        if f == 0:
            return (s << 15, 0), False
        return (s << 15 | (emin - p + f.bit_length() + BIAS), f << (64 - f.bit_length())), True
    return (s << 15 | (ex + emin - 1 + BIAS), 1 << 63 | f << (64 - p)), False


def load(u, fmt):
    """fld m32 / m64: (raw, flags). A signalling NaN is quieted with IE; a denormal sets DE."""
    raw, den = from_ieee(u, fmt)
    if raw[0] & 0x7FFF == 0x7FFF and raw[1] != 1 << 63 and not raw[1] >> 62 & 1:
        return (raw[0], raw[1] | 1 << 62), IE
    return raw, DE if den else 0


def to_ieee(ra, fmt, rc):
    """fst m32 / m64: (pattern, flags, C1)."""
    k, s, m, e = cls(ra)
    p = fmt[0]
    if isnan(k):
        eb = 8 if p == 24 else 11
        frac = (ra[1] >> (64 - p)) & ((1 << (p - 1)) - 1) | 1 << (p - 2)
        return s << (p - 1 + eb) | ((1 << eb) - 1) << (p - 1) | frac, (IE if k == "s" else 0), False
    if k in "iz":
        return enc(s, (k, 0, 0), fmt), 0, False
    r = fit(s, m, e, False, p, rc, fmt)
    return enc(s, r, fmt), r[3], r[4]


def to_int(ra, bits, rc):
    """fist: (the integer's bits, flags, C1). A NaN, an infinity or a value out of range gives the integer
    indefinite (the sign bit alone) with IE."""
    k, s, m, e = cls(ra)
    indef = 1 << (bits - 1)
    if isnan(k) or k == "i" or e > 0:
        return indef, IE, False
    if k == "z":
        return 0, 0, False
    n, inexact, up = rnd(s, m, False, -e, rc)
    v = -n if s else n
    if not -indef <= v < indef:
        return indef, IE, False
    return v & ((1 << bits) - 1), (PE if inexact else 0), up


def from_int(n):
    if n == 0:
        return ZERO
    m = abs(n)
    return (int(n < 0) << 15 | (m.bit_length() - 1 + BIAS)), m << (64 - m.bit_length())


def rndint(ra, rc):
    k, s, m, e = cls(ra)
    if isnan(k):
        return (ra[0], ra[1] | 1 << 62), (IE if k == "s" else 0), False
    if k in "iz" or e >= 0:
        return ra, 0, False
    n, inexact, up = rnd(s, m, False, -e, rc)
    raw = from_int(n)
    return (raw[0] | s << 15, raw[1]), (DE if k == "d" else 0) | (PE if inexact else 0), up


def compare(ra, rb, den=False):
    """(order, a signalling NaN was met, a denormal was met): order -1, 0, 1, or None when unordered."""
    a, b = cls(ra), cls(rb)
    den = den or "d" in (a[0], b[0])
    if isnan(a[0]) or isnan(b[0]):
        if den:
            raise Unspecified("a denormal operand with a NaN")
        return None, "s" in (a[0], b[0]), False
    ia, ib = ((k == "i") * (-1 if s else 1) for k, s, _, _ in (a, b))
    if ia or ib:
        return (ia > ib) - (ia < ib), False, den
    e = min(a[3], b[3])
    x, y = ((-m if s else m) << (ee - e) for _, s, m, ee in (a, b))
    return (x > y) - (x < y), False, den


def prem(ra, rb):
    """fprem: (raw, flags, quotient or None). The remainder is exact. None: no quotient bits are defined."""
    a, b = cls(ra), cls(rb)
    den = "d" in (a[0], b[0])
    if isnan(a[0]) or isnan(b[0]):
        if den:
            raise Unspecified("a denormal operand with a NaN")
        return nan2(ra, rb, a, b)[:2] + (None,)
    if a[0] == "i" or b[0] == "z":
        if den:
            raise Unspecified("a denormal operand with an invalid operation")
        return QNAN, IE, None
    if b[0] == "i":
        raise Unspecified("fprem by infinity: the condition bits are not specified")
    fl = DE if den else 0
    if a[0] == "z":
        return ra, fl, 0
    d = (a[2].bit_length() + a[3]) - (b[2].bit_length() + b[3])
    if d < 0:
        return ra, fl, 0
    if d >= 64:
        raise Unspecified("fprem with an exponent difference of 64 or more: the partial reduction is processor-dependent")
    e = min(a[3], b[3])
    q, r = divmod(a[2] << (a[3] - e), b[2] << (b[3] - e))
    if r == 0:
        return (a[1] << 15, 0), fl, q
    k = fit(a[1], r, e, False, 64, 0)
    assert k[3] == 0, "a partial remainder is exact"
    return enc(a[1], k), fl, q


def _atan_inv(n, bits):
    """atan(1/n) * 2**bits, by the series, in integers."""
    t = (1 << bits) // n
    total, k, n2 = 0, 1, n * n
    while t:
        total += t // k if k % 4 == 1 else -(t // k)
        t //= n2
        k += 2
    return total


def _atanh_inv(n, bits):
    t = (1 << bits) // n
    total, k, n2 = 0, 1, n * n
    while t:
        total += t // k
        t //= n2
        k += 2
    return total


def _constants(bits=320):
    """The five irrational constants as (m, e) with m of 100 bits, truncated: computed here by series, in integers."""
    pi = 4 * (4 * _atan_inv(5, bits) - _atan_inv(239, bits))
    ln2 = 2 * _atanh_inv(3, bits)
    ln10 = 3 * ln2 + 2 * _atanh_inv(9, bits)
    vals = {"fldpi": (pi, 1 << bits), "fldln2": (ln2, 1 << bits), "fldl2t": (ln10, ln2), "fldl2e": (1 << bits, ln2),
            "fldlg2": (ln2, ln10)}
    out = {}
    for name, (num, den) in vals.items():
        q = (num << 200) // den
        sh = q.bit_length() - 100
        m = q >> sh
        assert 4 < (m & 0xFF) < 250, "a constant too close to a rounding boundary for this series' error"
        out[name] = (m, sh - 200)
    return out


CONSTS = _constants()
KNOWN = {"fldpi": 0xC90FDAA22168C235, "fldl2t": 0xD49A784BCD1B8AFE, "fldl2e": 0xB8AA3B295C17F0BC,
         "fldlg2": 0x9A209A84FBCFF799, "fldln2": 0xB17217F7D1CF79AC}


def const(name, rc):
    """fld1, fldz and the five irrational constants: the true value rounded to 64 bits by the rounding control (the
    precision control does not apply, and no exception flag is set)."""
    if name == "fldz":
        return ZERO
    if name == "fld1":
        return BIAS, 1 << 63
    m, e = CONSTS[name]
    return enc(0, fit(0, m, e, True, 64, rc))


for _n, _sig in KNOWN.items():  # the published nearest values: a built-in check of the series above
    assert const(_n, 0)[1] == _sig, "constant %s: the series gives %x" % (_n, const(_n, 0)[1])
