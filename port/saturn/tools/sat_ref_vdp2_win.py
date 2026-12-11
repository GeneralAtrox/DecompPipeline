"""sat_ref_vdp2_win.py: the integer reference's VDP2 windows and line scroll (sat_ref_vdp2.py's compose and
sat_ref_vdp2_plane.py use them), from the VDP2 manual's rules with NumPy.

Windows: the two rectangle windows W0 and W1 (WPSX/WPSY/WPEX/WPEY; in normal resolution the X registers count half dots,
so a dot is the register >> 1), each optionally a line window (LWTA bit 15: per screen line a start and end X word pair
from its table). A layer's control byte (WCTLA..WCTLC: sprite, NBG0..NBG3, RBG0) enables each window and picks its area
(0 inside, 1 outside) as where the layer is hidden; with both enabled, OR hides where either area is, AND where both
are. The sprite window (bit 5 enables it, bit 4 its area) joins them by the same logic, its dots given by the caller
(sat_ref_vdp2.py's sprite_fields). Line scroll (SCRCTL, LSTA; NBG0 and NBG1): one table entry per 1, 2, 4 or 8 lines holding, as enabled, a horizontal
scroll added to the plane's own, a vertical scroll and a horizontal step (line zoom) that replaces the plane's.

unsupported(p, h) names what this leaves out: the colour calculation and rotation parameter windows,
AND with no window enabled (the manual does not say what it hides), window X past 0x37F (negative), vertical line scroll
and vertical cell scroll.

Nearest existing: port/saturn/sat_vdp2_win.c - the kit's windows and line scroll under test (C, per line, Mednafen's
rules); a reference must not share its code to be an answer key.
"""
import numpy as np

LAYER_CTRL = (0xD4, 0xD1, 0xD0, 0xD3, 0xD2, 0xD5)  # the control byte of the sprite, NBG0..NBG3, RBG0 (WCTLC high, WCTLA low/high, ...)


def _words(p, addrs):
    """The big-endian VRAM words at even byte addresses addrs (an int64 array)."""
    v = p.v2_vram
    a = np.asarray(addrs, dtype=np.int64) & 0x7FFFE
    return np.array([v[i] << 8 | v[i + 1] for i in a.ravel()], dtype=np.int64).reshape(a.shape)


def _table(p, off):
    """A VRAM table's byte address from a register pair holding a word address (bits 18-16, then 15-1)."""
    return ((p.r2(off) & 7) << 16 | (p.r2(off + 2) & 0xFFFE)) * 2


def extents(p, d, h):
    """Window d's (first X, last X, raw start, raw end) per screen line: first > last where it covers no dot of the line."""
    r2, o = p.r2, 0xC0 + 8 * d
    if r2(0xD8 + 4 * d) & 0x8000:
        a = _table(p, 0xD8 + 4 * d) + 4 * p.vdp2_line(np.arange(h, dtype=np.int64))
        xs, xe = _words(p, a) & 0x3FF, _words(p, a + 2) & 0x3FF
    else:
        xs, xe = np.full(h, r2(o) & 0x3FF, dtype=np.int64), np.full(h, r2(o + 4) & 0x3FF, dtype=np.int64)
    rs, re = xs.copy(), xe.copy()
    if not r2(0) & 2:  # normal resolution: half-dot units
        xs, xe = xs >> 1, xe >> 1
    y = np.arange(h)
    off = (y < (r2(o + 2) & 0x1FF)) | (y > (r2(o + 6) & 0x1FF))
    return np.where(off, 1, xs), np.where(off, 0, xe), np.where(off, 0, rs), np.where(off, 0, re)


def hidden(p, li, w, h, sw=None):
    """Where layer li (0 sprite, 1..4 NBG0..NBG3, 5 RBG0) is hidden by its windows (h x w bool), None where none is on.
    sw: the sprite window's dots (h x w bool), None for none."""
    c = p.v2_reg[LAYER_CTRL[li]]
    acc = None
    if c & 0x20:
        acc = (np.zeros((h, w), dtype=bool) if sw is None else np.asarray(sw, dtype=bool)) ^ bool(c & 0x10)
    x = np.arange(w, dtype=np.int64)[None, :]
    for d in (0, 1):
        if not (c >> (1 + 2 * d)) & 1:
            continue
        xs, xe, _, _ = extents(p, d, h)
        area = ((x >= xs[:, None]) & (x <= xe[:, None])) ^ bool((c >> (2 * d)) & 1)
        acc = area if acc is None else (acc & area if c & 0x80 else acc | area)
    return acc


def line_scroll(p, n, h, scx, zx):
    """Plane n's horizontal scroll and step per screen line (11.8 fixed point, (h,) arrays), its line scroll applied."""
    lscx, lzx = np.full(h, scx, dtype=np.int64), np.full(h, zx, dtype=np.int64)
    if n > 1:
        return lscx, lzx
    sc = (p.r2(0x9A) >> (8 * n)) & 0xFF
    if not sc & 0x0E:
        return lscx, lzx
    a = _table(p, 0xA0 + 4 * n) + (p.vdp2_line(np.arange(h, dtype=np.int64)) >> ((sc >> 4) & 3)) * 4 * bin(sc & 0x0E).count("1")
    if sc & 2:
        lscx = lscx + ((_words(p, a) & 0x7FF) << 8 | _words(p, a + 2) >> 8)
        a = a + 4
    if sc & 4:
        a = a + 4  # vertical line scroll: named in unsupported()
    if sc & 8:
        lzx = (_words(p, a) & 7) << 8 | _words(p, a + 2) >> 8
    return lscx, lzx


def unsupported(p, h):
    r2, out, ctl = p.r2, [], [p.v2_reg[off] for off in LAYER_CTRL]
    if any(c & 0x80 and not c & 0x2A for c in ctl):
        out.append("window AND with no window enabled")
    if p.v2_reg[0xD6] & 0x2A and r2(0xEC):
        out.append("colour calculation window")
    if p.v2_reg[0xD7] & 0x2A and r2(0x20) & 0x30:
        out.append("rotation parameter window")
    for d in (0, 1):
        if any(c & (2 << (2 * d)) for c in ctl):
            _, _, rs, re = extents(p, d, h)
            if (rs >= 0x380).any() or (re >= 0x380).any():
                out.append("window X past 0x37F")
    sc = r2(0x9A)
    if sc & 0x0404:
        out.append("vertical line scroll")
    if sc & 0x0101:
        out.append("vertical cell scroll")
    return sorted(set(out))
