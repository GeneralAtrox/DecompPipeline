"""sat_ref_vdp2_rot.py: the integer reference's RBG0 rotation (sat_ref_vdp2_plane.py draws its dots), from the VDP2
manual's rotation parameter table and formulas with NumPy: rotation parameter A (its table at RPTA), per screen line v
and dot h

  Xsp = A(Xst + dXst v - Px) + B(Yst + dYst v - Py) + C(Zst - Pz)     Ysp likewise with D, E, F
  Xp  = A(Px - Cx) + B(Py - Cy) + C(Pz - Cz) + Cx + Mx                Yp likewise with D, E, F, Cy, My
  dX  = A dX + B dY                                                    dY = D dX + E dY
  X   = kx (Xsp + dX h) + Xp                                           Y  = ky (Ysp + dY h) + Yp

and the map dot is (floor X, floor Y). Each table field is read at the manual's width (Xst 13.10, dXst and dX 3.10, A..F
4.10, Px..Cz 14-bit integers, Mx 14.10, kx 8.16) and held as 16.16 fixed point; the manual does not give the chip's
precision between the steps, so this one forms each sum of products exactly and floors it to 16 fraction bits once (Xsp,
Ysp, dX, dY, and kx times the bracket). Over modes 0 (the map repeats), 2 (transparent outside the map) and 3
(transparent outside 512 x 512).

The coefficient table (KTCTL bit 0, RAKTE): per dot the table address KA = KAst + dKAst v + dKAx h (KAst unsigned 16.10,
dKAst and dKAx signed 10.10, at 0x54, 0x58, 0x5C of the parameter table), whose integer part, with KTAOF's 3 offset bits
above it, picks a coefficient in VRAM: 2 words (KTCTL bit 1 clear: bit 31 the MSB, bits 23..0 signed 8.16) or 1 word
(bit 15 the MSB, bits 14..0 signed 4.10). A coefficient with its MSB set makes the dot transparent; otherwise by RAKMD
(KTCTL bits 3..2) it replaces kx and ky (0), kx (1), ky (2) or Xp (3). unsupported(p) names what this leaves out:
rotation parameter B and its switching (RPMD), coefficients in colour RAM (RAMCTL CRKTE), the coefficient table's line
colour (RAKLCE), over mode 1 (the screen-over pattern), RBG1.

Nearest existing: port/saturn/sat_vdp2_rot.c - the kit's RBG0 coordinates under test (C, per line and dot); a reference
must not share its code to be an answer key.
"""
import numpy as np


def _w(v, a):
    return v[a & 0x7FFFF] << 8 | v[(a + 1) & 0x7FFFF]


def _sx(x, bits):
    x &= (1 << bits) - 1
    return x - (1 << bits) if x >> (bits - 1) else x


def table(p):
    """Rotation parameter A's fields (dict of ints: 16.16 fixed point, Px..Cz plain integers)."""
    v, r2 = p.v2_vram, p.r2
    t = ((r2(0xBC) & 7) << 16 | (r2(0xBE) & 0xFFFE)) * 2
    lng = lambda o: _w(v, t + o) << 16 | _w(v, t + o + 2)  # noqa: E731
    fx = lambda o, bits: _sx(lng(o) & ~0x3F, bits)  # noqa: E731  the field's bits above the 6 the chip ignores
    q = {k: fx(o, 29) for k, o in (("xst", 0), ("yst", 4), ("zst", 8))}
    q.update({k: fx(o, 19) for k, o in (("dxst", 0x0C), ("dyst", 0x10), ("dx", 0x14), ("dy", 0x18))})
    q.update({k: fx(0x1C + 4 * i, 20) for i, k in enumerate("abcdef")})
    q.update({k: _sx(_w(v, t + o), 14) for k, o in (("px", 0x34), ("py", 0x36), ("pz", 0x38), ("cx", 0x3C), ("cy", 0x3E), ("cz", 0x40))})
    q.update(mx=fx(0x44, 30), my=fx(0x48, 30), kx=_sx(lng(0x4C), 24), ky=_sx(lng(0x50), 24))
    q.update(kast=lng(0x54) & 0xFFFFFFC0, dkast=fx(0x58, 26), dkax=fx(0x5C, 26))
    return q


def coefficients(p, q, w, h):
    """The coefficient table's value (16.16) and transparency per screen dot, as h x w arrays, or None when it is off."""
    r2, v = p.r2, np.frombuffer(bytes(p.v2_vram), dtype=np.uint8).astype(np.int64)
    ktctl = r2(0xB4)
    if not ktctl & 1:
        return None
    ka = q["kast"] + q["dkast"] * p.vdp2_line(np.arange(h, dtype=np.int64))[:, None] + q["dkax"] * np.arange(w, dtype=np.int64)[None, :]
    addr = (r2(0xB6) & 7) << 16 | ((ka >> 16) & 0xFFFF)
    if ktctl & 2:  # 1 word: MSB, then signed 4.10
        a = (addr * 2) & 0x7FFFF
        raw = v[a] << 8 | v[(a + 1) & 0x7FFFF]
        val = ((raw & 0x7FFF) ^ 0x4000) - 0x4000
        return val << 6, (raw >> 15) != 0
    a = (addr * 4) & 0x7FFFF
    raw = v[a] << 24 | v[(a + 1) & 0x7FFFF] << 16 | v[(a + 2) & 0x7FFFF] << 8 | v[(a + 3) & 0x7FFFF]
    return ((raw & 0xFFFFFF) ^ 0x800000) - 0x800000, (raw >> 31) != 0


def coords(p, g, w, h):
    """RBG0's map dot (X, Y) per screen dot and where it shows (over mode), as h x w arrays."""
    q = table(p)
    v = p.vdp2_line(np.arange(h, dtype=np.int64))[:, None]
    hx = np.arange(w, dtype=np.int64)[None, :]
    xs = q["xst"] + q["dxst"] * v - (q["px"] << 16)
    ys = q["yst"] + q["dyst"] * v - (q["py"] << 16)
    zs = q["zst"] - (q["pz"] << 16)
    xsp = (q["a"] * xs + q["b"] * ys + q["c"] * zs) >> 16
    ysp = (q["d"] * xs + q["e"] * ys + q["f"] * zs) >> 16
    ox, oy, oz = q["px"] - q["cx"], q["py"] - q["cy"], q["pz"] - q["cz"]
    xp = q["a"] * ox + q["b"] * oy + q["c"] * oz + (q["cx"] << 16) + q["mx"]
    yp = q["d"] * ox + q["e"] * oy + q["f"] * oz + (q["cy"] << 16) + q["my"]
    ddx = (q["a"] * q["dx"] + q["b"] * q["dy"]) >> 16
    ddy = (q["d"] * q["dx"] + q["e"] * q["dy"]) >> 16
    kx, ky, ok = q["kx"], q["ky"], np.ones((h, w), dtype=bool)
    k = coefficients(p, q, w, h)
    if k is not None:
        val, ok = k[0], ~k[1]
        mode = (p.r2(0xB4) >> 2) & 3
        kx = val if mode in (0, 1) else kx
        ky = val if mode in (0, 2) else ky
        xp = val if mode == 3 else xp
    X = (((kx * (xsp + ddx * hx)) >> 16) + xp) >> 16
    Y = (((ky * (ysp + ddy * hx)) >> 16) + yp) >> 16
    ovr = (p.r2(0x3A) >> 10) & 3
    mw = 512 if g["bitmap"] else 2048 * g["plw"]
    mh = g["bmh"] if g["bitmap"] else 2048 * g["plh"]
    if ovr == 2:
        ok = ok & (X >= 0) & (Y >= 0) & (X < mw) & (Y < mh)
    elif ovr == 3:
        ok = ok & (X >= 0) & (Y >= 0) & (X < 512) & (Y < 512)
    return X, Y, ok


def unsupported(p):
    r2, out = p.r2, []
    bgon = r2(0x20)
    if bgon & 0x20:
        out.append("RBG1")
    if bgon & 0x10:
        if r2(0xB0) & 3:
            out.append("rotation parameter B (RPMD)")
        if r2(0xB4) & 1 and r2(0x0E) & 0x8000:
            out.append("rotation coefficients in colour RAM")
        if r2(0xB4) & 0x11 == 0x11:
            out.append("rotation coefficient line colour")
        if ((r2(0x3A) >> 10) & 3) == 1:
            out.append("RBG0 screen-over pattern")
    return out
