"""xbref: exact binary floating point in rational arithmetic, for any precision. Every result is computed exactly
(fractions.Fraction) and rounded once, to nearest with ties to even, so nothing depends on the host's floating
point. Formats are (precision bits, exponent bits): F32 here; the x87 work uses the same rounding at 24, 53 and 64
bits of precision. Written from IEEE 754."""
import math
from fractions import Fraction

F32, F64 = (24, 8), (53, 11)


def unpack(u, fmt=F32):
    """(sign, kind, value): kind "nan", "inf", or "num" with the exact magnitude as a Fraction."""
    p, eb = fmt
    sign, e, m = u >> (p - 1 + eb), (u >> (p - 1)) & ((1 << eb) - 1), u & ((1 << (p - 1)) - 1)
    bias = (1 << (eb - 1)) - 1
    if e == (1 << eb) - 1:
        return sign, "nan" if m else "inf", None
    if e == 0:
        return sign, "num", Fraction(m, 1 << (bias - 1 + p - 1))
    return sign, "num", Fraction((1 << (p - 1)) | m) * Fraction(2) ** (e - bias - (p - 1))


def round_mag(q, p, emin, emax):
    """A positive Fraction rounded to p bits, nearest-even: (integer significand n, exponent e of its top bit), with
    e clamped at emin (a subnormal has n below 2**(p-1)), or None on overflow."""
    e = q.numerator.bit_length() - q.denominator.bit_length()
    if Fraction(2) ** e > q:
        e -= 1
    e = max(e, emin)
    scaled = q / Fraction(2) ** (e - (p - 1))
    n = scaled.numerator // scaled.denominator
    rem = scaled - n
    if rem > Fraction(1, 2) or (rem == Fraction(1, 2) and n & 1):
        n += 1
    if n == 1 << p:
        n, e = n >> 1, e + 1
    return None if e > emax else (n, e)


def pack(sign, q, fmt=F32):
    """The bit pattern of magnitude q (a Fraction, zero allowed) with the given sign, rounded to the format."""
    p, eb = fmt
    bias = (1 << (eb - 1)) - 1
    top = sign << (p - 1 + eb)
    if q == 0:
        return top
    r = round_mag(q, p, 1 - bias, bias)
    if r is None:
        return top | ((1 << eb) - 1) << (p - 1)
    n, e = r
    if n < 1 << (p - 1):
        return top | n
    return top | (e + bias) << (p - 1) | (n - (1 << (p - 1)))


def sqrt_mag(q):
    """A Fraction that rounds like the square root of q at any precision up to 64 bits (exact when q is a square)."""
    k = 80 + max(0, q.denominator.bit_length() - q.numerator.bit_length())
    t = q * (1 << (2 * k))
    n = t.numerator // t.denominator
    s = math.isqrt(n)
    exact = s * s == n and t.denominator == 1
    return Fraction(2 * s + (0 if exact else 1), 1 << (k + 1))
