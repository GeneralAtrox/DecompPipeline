"""sat_ref_vdp2_plane.py: the integer reference's scroll planes (sat_ref_vdp2.py composes them), from the VDP2 manual's
rules with NumPy: a plane's registers (NBG0..NBG3, RBG0) and its dots at given map coordinates. Cell planes: 1- and 2-word
pattern names, 8 and 16 dot characters, flips, 16/256/2048 colours, 32K and 16M RGB, maps of 2x2 (NBG) or 4x4 (RBG0)
planes of 1x1..2x2 pages; bitmaps of 512 or 1024 by 256 or 512 dots. Transparent dots (or TPON). layer() gives an NBG's
dots on the screen through its scroll, zoom and line scroll (sat_ref_vdp2_win.py), and RBG0's through its rotation
parameters (sat_ref_vdp2_rot.py).

Nearest existing: port/saturn/sat_vdp2.c nbg_dot and sat_vdp2_rot.c sat_rbg0_setup - the kit's decoding under test (C,
per dot, cached per cell); a reference must not share its code to be an answer key. This file is sat_ref_vdp2.py's
former _plane, split out with RBG0 added so each file stays under the size limit.
"""
import numpy as np

import sat_ref_vdp2_rot
import sat_ref_vdp2_win


def _vb(vram, a):
    return vram[a & 0x7FFFF]


def _vw(vram, a):
    return _vb(vram, a) << 8 | _vb(vram, a + 1)


def regs(p, n):
    """Plane n's registers (0..3 NBG0..NBG3, 4 RBG0) as a dict, or None when it is off or at priority 0."""
    r2 = p.r2
    bgon = r2(0x20)
    if not (bgon >> n) & 1:
        return None
    g = {"n": n, "tpon": (bgon >> (8 + n)) & 1, "maps": 2}
    if n < 2:
        ch = r2(0x28) >> (8 * n)
        g.update(cs=16 if ch & 1 else 8, bitmap=(ch >> 1) & 1, cc=(ch >> 4) & 7, bmw=1024 if (ch >> 3) & 1 else 512, bmh=512 if (ch >> 2) & 1 else 256)
        g["prio"] = (r2(0xF8) >> (8 * n)) & 7
    elif n < 4:
        ch = r2(0x2A) >> (4 * (n - 2))
        g.update(cs=16 if ch & 1 else 8, bitmap=0, cc=(ch >> 1) & 1, prio=(r2(0xFA) >> (8 * (n - 2))) & 7)
    else:
        ch = r2(0x2A) >> 8
        g.update(cs=16 if ch & 1 else 8, bitmap=(ch >> 1) & 1, cc=(ch >> 4) & 7, bmw=512, bmh=512 if (ch >> 2) & 1 else 256, prio=r2(0xFC) & 7, maps=4)
    if not g["prio"]:
        return None
    g["pnc"] = r2(0x38 if n == 4 else 0x30 + 2 * n)
    plsz = (r2(0x3A) >> (8 if n == 4 else 2 * n)) & 3
    g["plw"], g["plh"] = 2 if plsz & 1 else 1, 2 if plsz & 2 else 1
    mpof = r2(0x3E) & 7 if n == 4 else (r2(0x3C) >> (4 * n)) & 7
    g["bmbase"] = (mpof << 17) & 0x7FFFF
    g["bmpal"] = ((r2(0x2E) & 7) if n == 4 else (r2(0x2C) >> (8 * n)) & 7) << 4
    pagebytes = (4096 if g["cs"] == 8 else 1024) * (2 if (g["pnc"] >> 15) & 1 else 4)
    if n == 4:  # planes A..P; a 2x1 or 2x2 plane's map number has its low bit(s) ignored
        drop = (g["plw"] - 1) | (g["plh"] - 1) << 1
        ms = [((r2(0x50 + (i & ~1)) >> (8 * (i & 1))) & 63) & ~drop for i in range(16)]
    else:  # planes A..D
        ab, cd = r2(0x40 + 4 * n), r2(0x42 + 4 * n)
        ms = [ab & 63, (ab >> 8) & 63, cd & 63, (cd >> 8) & 63]
    g["map"] = np.array([(((mpof << 6) | m) * pagebytes) & 0x7FFFF for m in ms], dtype=np.int64)
    g["pagebytes"] = pagebytes
    g["craoff"] = ((r2(0xE6) & 7) if n == 4 else (r2(0xE4) >> (4 * n)) & 7) << 8
    g["ratio"] = r2(0x10C) & 31 if n == 4 else (r2(0x108 if n < 2 else 0x10A) >> (8 if n & 1 else 0)) & 31
    g["cce"] = (r2(0xEC) >> n) & 1
    return g


def dots(p, g, px, py, crgb, cmask, cmsb=None):
    """Plane g's visible dots, colours, and special-function inputs at map coordinates px, py."""
    vram = np.frombuffer(bytes(p.v2_vram), dtype=np.uint8).astype(np.int64)
    cs, cc, pnc = g["cs"], g["cc"], g["pnc"]
    if g["bitmap"]:
        bm = p.r2(0x2E) if g["n"] == 4 else p.r2(0x2C) >> (8 * g["n"])
        spr, scc = (bm >> 5) & 1, (bm >> 4) & 1
        bmw = g["bmw"]
        x, y, base, pal = px & (bmw - 1), py & (g["bmh"] - 1), g["bmbase"], g["bmpal"]
        lin, cx = y * bmw + x, x
    else:
        pn1w, plw, plh, mp = (pnc >> 15) & 1, g["plw"], g["plh"], g["maps"]
        x, y = px & (mp * 512 * plw - 1), py & (mp * 512 * plh - 1)
        plane = (y // (512 * plh)) * mp + x // (512 * plw)
        x, y = x & (512 * plw - 1), y & (512 * plh - 1)
        page = (y >> 9) * plw + (x >> 9)
        x, y, csh = x & 511, y & 511, 4 if cs == 16 else 3
        pna = g["map"][plane] + page * g["pagebytes"] + ((y >> csh) * (512 >> csh) + (x >> csh)) * (2 if pn1w else 4)
        scn, cnsm = pnc & 31, (pnc >> 14) & 1
        if pn1w:
            spr, scc = (pnc >> 9) & 1, (pnc >> 8) & 1
            pn = _vw(vram, pna)
            hf = vf = np.zeros_like(pn)
            if not cnsm:
                hf, vf = (pn >> 10) & 1, (pn >> 11) & 1
            if cs == 8:
                chn = (pn & 0xFFF) | (scn & 0x1C) << 10 if cnsm else (pn & 0x3FF) | (scn & 0x1F) << 10
            else:
                chn = ((pn & 0xFFF) << 2) | (scn & 3) | (scn & 0x10) << 10 if cnsm else ((pn & 0x3FF) << 2) | (scn & 3) | (scn & 0x1C) << 10
            pal = ((pn >> 12) & 7) << 4 if cc == 1 else ((pn >> 12) & 15) | ((pnc >> 5) & 7) << 4
        else:  # 2-word names: the character number is used as it is, 16 dot characters too (VDP2 manual)
            hi, lo = _vw(vram, pna), _vw(vram, pna + 2)
            spr, scc = (hi >> 13) & 1, (hi >> 12) & 1
            chn, pal, hf, vf = lo & 0x7FFF, hi & 0x7F, (hi >> 14) & 1, (hi >> 15) & 1
        cxx, cyy = px & (cs - 1), py & (cs - 1)
        cxx, cyy = np.where(hf == 1, cs - 1 - cxx, cxx), np.where(vf == 1, cs - 1 - cyy, cyy)
        cellbytes = (32, 64, 128, 128, 256)[min(cc, 4)]
        base = chn * 0x20 + (((cyy >> 3) * 2 + (cxx >> 3)) * cellbytes if cs == 16 else 0)
        cx, cy = cxx & 7, cyy & 7
        lin = cy * 8 + cx
    if cc == 0:
        b = _vb(vram, base + lin // 2)
        dot = np.where(cx & 1, b & 15, b >> 4)
    elif cc == 1:
        dot = _vb(vram, base + lin)
    elif cc in (2, 3):
        dot = _vw(vram, base + lin * 2)
    else:
        dot = _vw(vram, base + lin * 4) << 16 | _vw(vram, base + lin * 4 + 2)
    if cc == 3:
        shown, rgb, msb = (dot & 0x8000) != 0, rgb555(dot), (dot >> 15) & 1
    elif cc >= 4:
        shown, rgb, msb = (dot & 0x80000000) != 0, (dot & 0xFF) << 16 | (dot & 0xFF00) | ((dot >> 16) & 0xFF), (dot >> 31) & 1
    else:
        idx = (((pal & 0x7F) << 4) | dot) if cc == 0 else (((pal & 0x70) << 4) | dot) if cc == 1 else dot & 0x7FF
        shown = (dot & 0x7FF) != 0 if cc == 2 else dot != 0
        rgb = crgb[(idx + g["craoff"]) & cmask]
        msb = cmsb[(idx + g["craoff"]) & cmask] if cmsb is not None else np.zeros_like(rgb)
    codes = p.r2(0x26) >> (8 * ((p.r2(0x24) >> g["n"]) & 1))
    special_dot = ((codes >> ((dot >> 1) & 7)) & 1) if cc < 3 else 0
    return shown | bool(g["tpon"]), rgb, spr, scc, special_dot, msb


def rgb555(w):
    w = np.asarray(w, dtype=np.int64)
    e = lambda v: (v << 3) | (v >> 2)  # noqa: E731
    return e(w & 31) << 16 | e((w >> 5) & 31) << 8 | e((w >> 10) & 31)


def layer(p, n, w, h, crgb, cmask, cmsb=None):
    """Plane n's (shown, priority, rgb, colour calculation, ratio) per dot, or None when disabled."""
    g = regs(p, n)
    if g is None:
        return None
    r2 = p.r2
    if n == 4:
        px, py, ok = sat_ref_vdp2_rot.coords(p, g, w, h)
    else:
        if n < 2:
            o = 0x70 + 0x10 * n
            scx, scy = (r2(o) & 0x7FF) << 8 | r2(o + 2) >> 8, (r2(o + 4) & 0x7FF) << 8 | r2(o + 6) >> 8
            zx, zy = (r2(o + 8) & 7) << 8 | r2(o + 10) >> 8, (r2(o + 12) & 7) << 8 | r2(o + 14) >> 8
        else:
            scx, scy, zx, zy = (r2(0x90 + 4 * (n - 2)) & 0x7FF) << 8, (r2(0x92 + 4 * (n - 2)) & 0x7FF) << 8, 0, 0
        zx, zy = zx or 0x100, zy or 0x100
        lscx, lzx = sat_ref_vdp2_win.line_scroll(p, n, h, scx, zx)
        px = (lscx[:, None] + np.arange(w, dtype=np.int64)[None, :] * lzx[:, None]) >> 8
        py = np.broadcast_to((scy + p.vdp2_line(np.arange(h, dtype=np.int64))[:, None] * zy) >> 8, (h, w))
        ok = True
    shown, rgb, spr, scc, special_dot, msb = dots(p, g, px, py, crgb, cmask, cmsb)
    full = np.ones((h, w), dtype=np.int64)
    sfpr, sfcc = (r2(0xEA) >> (2 * n)) & 3, (r2(0xEE) >> (2 * n)) & 3
    priority = full * g["prio"]
    if sfpr in (1, 2):
        priority = (priority & 6) | (spr if sfpr == 1 else spr & special_dot)
    cce = (full * g["cce"]) & (1, scc, scc & special_dot, msb)[sfcc]
    return shown & ok, priority, rgb, cce, full * g["ratio"]
