"""The judge's built-in check of its own x87 answer key (x87.py), by a second oracle written a different way.

Ghidra cannot check xbref's x87 (it ignores the control word), so this does: every operation is recomputed in exact
rational arithmetic (fractions.Fraction) on signed values and rounded by the specification's rule on a grid of
representable numbers (floor, then the rounding mode decides), where x87.py works on sign and magnitude with integer
shifts and a sticky bit. Float and double patterns are read with the host's struct module, the constants come from
decimal's own ln and log10, special operands (infinities, zeros) follow host IEEE arithmetic, and a square root is
checked as a property (the result's neighbours bracket the operand). NaN rules are table rules and are not rechecked.
run(n) checks n operand sets per operation under every precision and rounding mode and returns the disagreements;
slice_ref runs a small one before every reference run and refuses to go on if any appears.
    python slice_judge.py selfcheck [N]      the full table (N operand sets per operation, default 300)
"""
import collections
import decimal
import math
import random
import struct
from fractions import Fraction

from . import x87
from .x87 import BIAS, DE, EXT, F32, F64, IE, OE, PE, UE, ZE

TWO = Fraction(2)


def val(raw):
    """A raw value as a Fraction, or "inf" / "nan"; the sign of a zero or infinity comes separately (sign())."""
    se, sig = raw
    ex = se & 0x7FFF
    if ex == 0x7FFF:
        return "inf" if sig == 1 << 63 else "nan"
    v = Fraction(sig) * TWO ** (max(ex, 1) - BIAS - 63)
    return -v if se >> 15 else v


def sign(raw):
    return raw[0] >> 15


def denormal(raw):
    return raw[0] & 0x7FFF == 0 and raw[1] != 0


def ilog2(q):
    e = q.numerator.bit_length() - q.denominator.bit_length()
    while TWO ** e > q:
        e -= 1
    while TWO ** (e + 1) <= q:
        e += 1
    return e


def grid(q, quantum, rc):
    """q rounded to a multiple of quantum: (result, inexact)."""
    x = q / quantum
    lo = math.floor(x)
    if x == lo:
        return q, False
    if rc == 0:
        d = x - lo
        n = lo + 1 if d > Fraction(1, 2) or (d == Fraction(1, 2) and lo % 2) else lo
    else:
        n = lo if rc == 1 or (rc == 3 and q > 0) else lo + 1
    return n * quantum, True


def oround(q, p, rc, fmt=EXT):
    """A non-zero Fraction rounded as the specification says: (Fraction or "inf", flags, C1)."""
    width, emin, emax = fmt
    e = ilog2(abs(q))
    r, inexact = grid(q, TWO ** (e - p + 1), rc)
    if abs(r) >= TWO ** (emax + 1):
        away = rc == 0 or (rc == 2 and q > 0) or (rc == 1 and q < 0)
        big = (TWO ** p - 1) * TWO ** (emax - p + 1)
        return ("inf" if away else (big if q > 0 else -big)), OE | PE, away
    fl = PE if inexact else 0
    if abs(r) < TWO ** emin:
        r, inexact = grid(q, TWO ** max(e - p + 1, emin - width + 1), rc)
        fl = UE | PE if inexact else 0
    return r, fl, abs(r) > abs(q)


def encode(s, r):
    """The raw extended bits of a rounded Fraction (or "inf") with sign s."""
    if r == "inf":
        return s << 15 | 0x7FFF, 1 << 63
    if r == 0:
        return s << 15, 0
    e = ilog2(abs(r))
    if e >= -16382:
        sig = abs(r) / TWO ** (e - 63)
        assert sig.denominator == 1
        return s << 15 | (e + BIAS), int(sig)
    sig = abs(r) / TWO ** (-16382 - 63)
    assert sig.denominator == 1
    return s << 15, int(sig)


def operand(r, near=None):
    """A random raw operand; near: usually close to that one (cancellation, equal exponents, ties)."""
    k = r.random()
    if near is not None and k < 0.35 and near[0] & 0x7FFF not in (0, 0x7FFF):
        ex = (near[0] & 0x7FFF) + r.choice((0, 0, 1, -1, 2, -30, 63, 64, 65))
        se = ex | r.getrandbits(1) << 15
        sig = near[1] if r.random() < 0.3 else near[1] ^ (1 << r.randrange(63)) if r.random() < 0.5 else r.getrandbits(63) | 1 << 63
        return (se, sig) if 0 < ex < 0x7FFF else near
    s = r.getrandbits(1) << 15
    if k < 0.55:
        return s | (BIAS + r.randrange(-70, 70)), r.getrandbits(63) | 1 << 63
    if k < 0.65:
        return x87.from_ieee(r.getrandbits(32), F32)[0] if r.random() < 0.5 else x87.from_ieee(r.getrandbits(64), F64)[0]
    if k < 0.75:
        v = x87.from_int(r.randrange(1, 1 << r.choice((4, 16, 31, 53))) * r.choice((1, -1)))
        return (v[0] - r.choice((0, 0, 1, 2, 10)), v[1])
    if k < 0.83:
        return s | r.choice((1, 2, 3, 40, 0x7FFE, 0x7FFD, 0x7FC0)), r.getrandbits(63) | 1 << 63
    if k < 0.89:
        return s, r.getrandbits(r.choice((1, 20, 63, 64)))
    if k < 0.94:
        return s | (BIAS + r.randrange(-3, 40)), ((1 << 63) | (r.getrandbits(8) << r.randrange(55))) & ((1 << 64) - 1) | 1 << 63
    return (s, 0) if k < 0.97 else (s | 0x7FFF, 1 << 63)


def special(name, a, b, rc):
    """Expected (raw, flags) when an operand is a zero or an infinity, from host IEEE arithmetic on stand-ins."""
    fa, fb = (float("inf") if val(x) == "inf" else 0.0 if val(x) == 0 else 1.0 for x in (a, b))
    fa, fb = (-f if sign(x) else f for f, x in ((fa, a), (fb, b)))
    try:
        f = {"add": fa + fb, "sub": fa - fb, "mul": fa * fb}[name] if name != "div" else fa / fb
    except ZeroDivisionError:
        f = None
    if f is None:  # the host raises on any division by zero; an infinity over zero is an exact infinity
        if math.isinf(fa):
            return ((sign(a) ^ sign(b)) << 15 | 0x7FFF, 1 << 63), 0
        if fa == 0:
            return x87.QNAN, IE
        return ((sign(a) ^ sign(b)) << 15 | 0x7FFF, 1 << 63), ZE
    if f != f:
        return x87.QNAN, IE
    s = int(math.copysign(1.0, f) < 0)
    if f == 0 and name in ("add", "sub") and sign(a) != (sign(b) ^ (name == "sub")):
        s = int(rc == 1)
    return ((s << 15 | 0x7FFF, 1 << 63) if math.isinf(f) else (s << 15, 0)), 0


def check_binop(name, a, b, p, rc):
    va, vb = val(a), val(b)
    if "nan" in (va, vb):
        return None
    got = x87.binop(name, a, b, p, rc)
    den = DE if denormal(a) or denormal(b) else 0
    sx = sign(a) ^ sign(b)
    if "inf" in (va, vb):
        raw, fl = special(name, a, b, rc)
        return got == (raw, fl | den, False)
    if name in ("add", "sub"):
        q = va + vb if name == "add" else va - vb
        if q == 0:  # two zeros of one sign keep it; any other zero sum is +0, or -0 when rounding down
            sb = sign(b) ^ (name == "sub")
            s = sign(a) if va == 0 and sign(a) == sb else int(rc == 1)
            return got == ((s << 15, 0), den, False)
    elif va == 0 or vb == 0:
        if name == "div" and vb == 0:
            return got == ((x87.QNAN, IE, False) if va == 0 else ((sx << 15 | 0x7FFF, 1 << 63), ZE, False))
        return got == ((sx << 15, 0), den, False)
    else:
        q = va * vb if name == "mul" else va / vb
    r, fl, up = oround(q, p, rc)
    return got == (encode(int(q < 0), r), fl | den, up)


def check_sqrt(a, p, rc):
    va = val(a)
    if va in ("nan", "inf") or va <= 0:
        return None
    raw, fl, up = x87.sqrt(a, p, rc)
    r = val(raw)
    ulp = TWO ** (ilog2(r) - p + 1)
    exact = r * r == va
    if exact:
        return not fl & PE and not up
    if rc == 0:
        ok = (r - ulp / 2) ** 2 < va < (r + ulp / 2) ** 2
    elif rc == 2:
        ok = (r - ulp) ** 2 < va < r * r
    else:
        ok = r * r < va < (r + ulp) ** 2
    return ok and bool(fl & PE) and up == (r * r > va)


def ieee_value(u, fmt):
    f = struct.unpack("<f", struct.pack("<I", u))[0] if fmt is F32 else struct.unpack("<d", struct.pack("<Q", u))[0]
    return f


def check_store(a, fmt, rc):
    va = val(a)
    if va in ("nan", "inf") or va == 0:
        return None
    bits, fl, up = x87.to_ieee(a, fmt, rc)
    r, ofl, oup = oround(va, fmt[0], rc, fmt)
    f = ieee_value(bits, fmt)
    same = math.isinf(f) and (f < 0) == (va < 0) if r == "inf" else (not math.isinf(f) and Fraction(f) == r
                                                                    and (math.copysign(1.0, f) < 0) == (va < 0))
    return same and (fl, up) == (ofl, oup)


def check_load(u, fmt):
    f = ieee_value(u, fmt)
    raw, den = x87.from_ieee(u, fmt)
    if f != f:
        return None
    if math.isinf(f):
        return val(raw) == "inf" and sign(raw) == int(f < 0)
    return val(raw) == Fraction(f) and sign(raw) == int(math.copysign(1.0, f) < 0) and den == (0 < abs(Fraction(f)) < TWO ** fmt[1])


def check_int(a, bits, rc):
    va = val(a)
    if va in ("nan", "inf"):
        return x87.to_int(a, bits, rc) == (1 << (bits - 1), IE, False)
    r, inexact = grid(va, Fraction(1), rc)
    if not -(1 << (bits - 1)) <= r < 1 << (bits - 1):
        return x87.to_int(a, bits, rc) == (1 << (bits - 1), IE, False)
    ok = x87.to_int(a, bits, rc) == (int(r) & ((1 << bits) - 1), PE if inexact else 0, abs(r) > abs(va))
    raw, fl, up = x87.rndint(a, rc)
    return ok and val(raw) == r and sign(raw) == sign(a) and (fl & PE != 0, up) == (inexact, abs(r) > abs(va))


def check_prem(a, b):
    va, vb = val(a), val(b)
    if "nan" in (va, vb) or "inf" in (va, vb) or va == 0 or vb == 0:
        return None
    try:
        raw, fl, q = x87.prem(a, b)
    except x87.Unspecified:
        return ilog2(abs(va)) - ilog2(abs(vb)) >= 64
    n = math.trunc(va / vb)
    return val(raw) == va - n * vb and q & 7 == abs(n) & 7 and sign(raw) == sign(a) and not fl & ~DE


def check_compare(a, b):
    va, vb = val(a), val(b)
    if "nan" in (va, vb):
        return None
    fa, fb = ((float("-inf") if sign(x) else float("inf")) if v == "inf" else v for v, x in ((va, a), (vb, b)))
    return x87.compare(a, b)[0] == (fa > fb) - (fa < fb)


def check_consts():
    """The five constants under each rounding mode, against decimal's own logarithms and a second formula for pi."""
    decimal.getcontext().prec = 70
    d = decimal.Decimal
    ln2, ln10 = d(2).ln(), d(10).ln()

    def atan_inv(n, terms=60):
        return sum(Fraction((-1) ** k, (2 * k + 1) * n ** (2 * k + 1)) for k in range(terms))
    pi = 24 * atan_inv(8) + 8 * atan_inv(57) + 4 * atan_inv(239)
    vals = {"fldpi": pi, "fldln2": Fraction(ln2), "fldl2t": Fraction(ln10 / ln2), "fldl2e": Fraction(1 / ln2),
            "fldlg2": Fraction(ln2 / ln10)}
    bad = 0
    for name, q in vals.items():
        for rc in range(4):
            bad += x87.const(name, rc) != encode(0, oround(q, 64, rc)[0])
    return bad, 20


def run(n=300, seed=0x5887):
    """{operation: (disagreements, checked)}; the first few disagreements are in run.examples."""
    r = random.Random(seed)
    out, examples = collections.OrderedDict(), []

    def note(op, ok, *what):
        if ok is None:
            return
        bad, tot = out.get(op, (0, 0))
        out[op] = (bad + (not ok), tot + 1)
        if not ok and len(examples) < 12:
            examples.append((op, *what))
    for _ in range(n):
        a = operand(r)
        b = operand(r, a)
        for p in (24, 53, 64):
            for rc in range(4):
                for name in ("add", "sub", "mul", "div"):
                    try:
                        note("f" + name, check_binop(name, a, b, p, rc), a, b, p, rc)
                    except x87.Unspecified:
                        pass
                try:
                    note("fsqrt", check_sqrt(a, p, rc), a, p, rc)
                except x87.Unspecified:
                    pass
        for rc in range(4):
            for fmt, nm in ((F32, "fst m32"), (F64, "fst m64")):
                note(nm, check_store(a, fmt, rc), a, rc)
            for bits in (16, 32, 64):
                note("fist m%d, frndint" % bits, check_int(a, bits, rc), a, bits, rc)
        u = r.getrandbits(64)
        note("fld m32", check_load(u & 0xFFFFFFFF if r.random() < 0.8 else u & 0x807FFFFF, F32), u)
        note("fld m64", check_load(u if r.random() < 0.8 else u & 0x800FFFFFFFFFFFFF, F64), u)
        note("fild", val(x87.from_int(u - (1 << 63))) == u - (1 << 63), u)
        note("fprem", check_prem(a, b), a, b)
        note("fcom", check_compare(a, b), a, b)
    out["constants"] = check_consts()
    run.examples = examples
    return out


def quick():
    """The check slice_ref makes before every reference run."""
    res = run(12)
    bad = {k: v for k, v in res.items() if v[0]}
    assert not bad, "xbref's x87 arithmetic disagrees with its second oracle: %r %r" % (bad, run.examples[:3])
