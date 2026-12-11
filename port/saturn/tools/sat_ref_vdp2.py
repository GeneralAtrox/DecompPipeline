"""sat_ref_vdp2.py: an integer reference for the Saturn's VDP2 compose, written from the VDP2 manual's rules with NumPy,
for the GPU oracle (targets/saturn_sh2/tools/sat_gpu_oracle.py) to check port/saturn/sat_vdp2.c against.

compose(pack, fb_words) -> (h x w uint32 0x00RRGGBB, unsupported list). NBG0..NBG3 and RBG0 (sat_ref_vdp2_plane.py:
cell planes and bitmaps, every colour mode; NBG scroll, NBG0/1 zoom and line scroll; RBG0 through rotation parameter A
and its coefficient table, sat_ref_vdp2_rot.py); windows W0/W1 and line windows on every layer (sat_ref_vdp2_win.py); the colour RAM modes;
transparent dots (or TPON); the sprite layer from VDP1's framebuffer (sprite
types 0-7 and the 8-bit types 8-15 read from each word's low byte, RGB dots with SPCLMD in types 0-7, priorities
PRISA..PRISD, colour calculation by SPCCCS/SPCCN and CCRSA..CCRSD); the sprite window (SPWINEN: in types 2-7 the dots
whose bit 15, SD, is set and that are not RGB dots; its enable and area in each layer's window control byte, with W0 and
W1 through the AND/OR logic); special colour calculation by the colour's MSB (SFCCMD mode 3); per dot
the top two layers by priority (a later layer in sprite, NBG0..NBG3 order only wins with a higher one; 0 hides); the
top layer's colour calculation with the second (ratio (31-r):(r+1) of 32, or added and held at 255: CCMD); colour offset
A or B (9-bit signed, held at 0..255) by CLOFEN/CLOFSL; the back screen (one colour or per line). 5-bit channels show
as c << 3 | c >> 2. A pack using what this does not model (RBG1, rotation parameter B, coefficients in colour RAM or their line colour, the
colour calculation or rotation parameter windows, vertical line or cell scroll, special priority modes, special colour
calculation per character or per dot (SFCCMD 1 and 2), mosaic, line colour or shadow screens, an 8-bit VDP1 framebuffer
(TVMR bit 0), and a sprite window that holds any dot: the manual this follows does not settle whether an SD dot also
shows, so a frame whose sprite window is not empty is not compared; the helpers' own lists) is named in unsupported and
the oracle does not compare its picture. v1_view(pack, fb_words) is pass_000.png's picture.

Nearest existing: port/saturn/sat_vdp2.c - the composer under test (C, banded, windows, RBG0, Clearer text); a
reference must not share its code to be an answer key.
"""
import numpy as np

import sat_ref_vdp2_plane
import sat_ref_vdp2_rot
import sat_ref_vdp2_win
from sat_ref_vdp2_plane import rgb555

SHIFTS = {0: (14, 3, 11, 7, 0x7FF), 1: (13, 7, 11, 3, 0x7FF), 2: (14, 1, 11, 7, 0x7FF), 3: (13, 3, 11, 3, 0x7FF),
          4: (13, 3, 10, 7, 0x3FF), 5: (12, 7, 11, 1, 0x7FF), 6: (12, 7, 10, 3, 0x3FF), 7: (12, 7, 9, 7, 0x1FF),
          # the 8-bit types, on the word's low byte: (priority shift, its mask, calculation shift, its mask, dot code mask)
          8: (7, 1, 0, 0, 0x7F), 9: (7, 1, 6, 1, 0x3F), 10: (6, 3, 0, 0, 0x3F), 11: (0, 0, 6, 3, 0x3F),
          12: (7, 1, 0, 0, 0xFF), 13: (7, 1, 6, 1, 0xFF), 14: (6, 3, 0, 0, 0xFF), 15: (0, 0, 6, 3, 0xFF)}


def sprite_fields(p, word):
    """A framebuffer word's (priority number, calculation number, dot code, RGB dot, sprite window bit SD)."""
    spctl = p.r2(0xE0)
    t = spctl & 15
    ps, pm, cs, cmk, dmask = SHIFTS[t]
    d = word & 0xFF if t >= 8 else word
    none = np.zeros(np.shape(word), dtype=bool)
    is_rgb = (((spctl & 0x20) != 0) & ((word & 0x8000) != 0)) if t < 8 else none
    sd = ((word >> 15) & 1) != 0 if 2 <= t <= 7 else none
    return (d >> ps) & pm, (d >> cs) & cmk, d & dmask, is_rgb, sd & ~is_rgb


def cram_table(p):
    """Colour RAM as (0x00RRGGBB per entry, MSB per entry, index mask)."""
    mode = (p.r2(0x0E) >> 12) & 3
    c = np.frombuffer(bytes(p.cram), dtype=np.uint8).astype(np.int64)
    if mode == 2:
        q = c.reshape(-1, 4)
        return q[:, 3] << 16 | q[:, 2] << 8 | q[:, 1], q[:, 0] >> 7, 1023
    words = c[0::2] << 8 | c[1::2]
    return rgb555(words), words >> 15, 2047 if mode == 1 else 1023


def unsupported(p):
    r2, out = p.r2, sat_ref_vdp2_rot.unsupported(p) + sat_ref_vdp2_win.unsupported(p, p.size()[1])
    if r2(0xEA):
        out.append("special priority mode")
    if any(((r2(0xEE) >> (2 * n)) & 3) in (1, 2) for n in range(5)):
        out.append("special colour calculation per character or per dot")
    for off, name in ((0x22, "mosaic"), (0xE8, "line colour screen"), (0xE2, "shadow")):
        if r2(off):
            out.append(name)
    if p.v1_reg[1] & 1:
        out.append("8-bit VDP1 framebuffer")
    if ((r2(0) >> 6) & 3) == 3:
        out.append("double-density interlace")
    return out


def _fb_array(fb_words):
    return np.asarray(fb_words, dtype=np.int64).reshape(256, 512)


def _sprite(p, fbw, w, h, crgb, cmsb, cmask):
    r2 = p.r2
    spctl = r2(0xE0)
    xs = np.arange(w) // 2 if w > 512 else np.arange(w)
    word = fbw[:h, :][:, xs]
    pr, ccb, dc, is_rgb, sd = sprite_fields(p, word)
    idx = (dc + ((r2(0xE6) >> 4) & 7) * 256) & cmask
    rgb = np.where(is_rgb, rgb555(word), crgb[idx])
    msb = np.where(is_rgb, 1, cmsb[idx])
    pr = np.where(is_rgb, 0, pr)
    ccb = np.where(is_rgb, 0, ccb)
    shown = is_rgb | (dc != 0)
    prio_tab = np.array([(r2(0xF0 + (i & 6)) >> (8 * (i & 1))) & 7 for i in range(8)])
    ratio_tab = np.array([(r2(0x100 + (i & 6)) >> (8 * (i & 1))) & 31 for i in range(8)])
    prio = prio_tab[pr & 7]
    cce = np.zeros_like(prio)
    if r2(0xEC) & 0x40:
        n, mode = (spctl >> 8) & 7, (spctl >> 12) & 3
        cce = (prio <= n, prio == n, prio >= n, msb != 0)[mode].astype(np.int64)
    return (shown & (prio > 0), prio, rgb, cce, ratio_tab[ccb & 7]), sd & bool(spctl & 0x10)


def compose(p, fb_words):
    w, h = p.size()
    if not p.r2(0) & 0x8000:
        return np.zeros((h, w), dtype=np.uint32), []
    crgb, cmsb, cmask = cram_table(p)
    r2, vram = p.r2, p.v2_vram
    bk = ((r2(0xAC) & 7) << 16 | r2(0xAE)) * 2
    lines = np.arange(h) * 2 if r2(0xAC) & 0x8000 else np.zeros(h, dtype=np.int64)
    back = rgb555(np.array([vram[(bk + o) & 0x7FFFF] << 8 | vram[(bk + o + 1) & 0x7FFFF] for o in lines]))[:, None] * np.ones((1, w), dtype=np.int64)
    sprite, sw = _sprite(p, _fb_array(fb_words), w, h, crgb, cmsb, cmask)
    layers = [sprite] + [sat_ref_vdp2_plane.layer(p, n, w, h, crgb, cmask, cmsb) for n in range(5)]
    extra = ["sprite window holding dots"] if sw.any() else []
    best = np.full((h, w), -1)
    second, pb, ps, cb, cs, cce, rat = best.copy(), *(np.zeros((h, w), dtype=np.int64) for _ in range(6))
    for li, lay in enumerate(layers):
        if lay is None:
            continue
        m, pr, rgb, lcce, lrat = lay
        m = m & (pr > 0)
        hid = sat_ref_vdp2_win.hidden(p, li, w, h, sw)  # its windows (li: sprite, NBG0..NBG3, RBG0)
        if hid is not None:
            m = m & ~hid
        up = m & ((best < 0) | (pr > pb))
        sec = m & ~up & ((second < 0) | (pr > ps))
        second, ps, cs = np.where(up, best, np.where(sec, li, second)), np.where(up, pb, np.where(sec, pr, ps)), np.where(up, cb, np.where(sec, rgb, cs))
        best, pb, cb = np.where(up, li, best), np.where(up, pr, pb), np.where(up, rgb, cb)
        cce, rat = np.where(up, lcce, cce), np.where(up, lrat, rat)
    under = np.where(second >= 0, cs, back)
    chans = [(s, (cb >> s) & 255, (under >> s) & 255) for s in (16, 8, 0)]
    mixed = sum((np.minimum(a + b, 255) if r2(0xEC) & 0x100 else (a * (31 - rat) + b * (rat + 1)) // 32) << s for s, a, b in chans)
    out = np.where(best < 0, back, np.where(cce != 0, mixed, cb))
    bit = np.where(best < 0, 5, np.where(best == 0, 6, best - 1))
    offs = [[(((r2(0x114 + 6 * k + 2 * c) & 0x1FF) ^ 0x100) - 0x100) for c in range(3)] for k in range(2)]
    on, sel = (r2(0x110) >> bit) & 1, (r2(0x112) >> bit) & 1
    for c, s in enumerate((16, 8, 0)):
        v = (out >> s) & 255
        v2 = np.clip(v + np.where(sel == 1, offs[1][c], offs[0][c]), 0, 255)
        out = (out & ~(255 << s)) | (np.where(on == 1, v2, v) << s)
    return out.astype(np.uint32), sorted(set(unsupported(p) + extra))


def v1_view(p, fb_words):
    """pass_000.png's picture: (h x w x 4 uint8) VDP1's words through the sprite layer's colours, alpha 0 where no dot."""
    w, h = p.size()
    crgb, _, cmask = cram_table(p)
    xs = np.arange(w) // 2 if w > 512 else np.arange(w)
    word = _fb_array(fb_words)[:h, :][:, xs]
    _, _, dc, is_rgb, _ = sprite_fields(p, word)
    rgb = np.where(is_rgb, rgb555(word), crgb[(dc + ((p.r2(0xE6) >> 4) & 7) * 256) & cmask])
    on = is_rgb | (dc != 0)
    rgba = np.stack([(rgb >> 16) & 255, (rgb >> 8) & 255, rgb & 255, np.full_like(rgb, 255)], axis=-1)
    return np.where(on[..., None], rgba, 0).astype(np.uint8)
