"""sat_ref_vdp1.py: an integer reference for the Saturn's VDP1, written from the VDP1 manual's rules, for the GPU oracle
(targets/saturn_sh2/tools/sat_gpu_oracle.py) to check the kit's renderer (port/saturn/sat_vdp1.c) against.

draw(pack, cut=0) walks the command list from VRAM 0 (skip, end, jump/call/return) and draws into the 256 KiB
framebuffer, returning (big-endian words, drawn). Rows hold 512 words or 1024 bytes. Double interlace draws one
selected parity into the field. Commands include normal, scaled and distorted sprites, polygons,
polylines and lines; 4/8/16-bit colour banks, colour tables and RGB textures with SPD and end codes and flips; Gouraud
(+/-16 per channel, held at 0..31), shadow, half-luminance, half-transparency, mesh; system clip, user clip (CMDPMOD
bit 10 on, bit 9 outside) and local coordinates. A quad is drawn as the chip does: its two long edges walked together and
a line between the walkers per step (textured: one texture row a step, steps at least the texture's height; polygons
round the edge walk to the nearest, lines add a pixel at each minor-axis step so neighbours leave no holes).
cut > 0: drawing commands past the first cut are not drawn (sat_gpu_replay --max-draw). Texture reads wrap at the end
of VRAM, as the chip's address does.

Nearest existing: port/saturn/sat_vdp1.c - the renderer under test (C, banded, wide twins, the GPU path); a reference
must not share its code to be an answer key.
"""
NEUTRAL = 0x8210  # a Gouraud word of 16, 16, 16: no change


def _tdiv(a, b):
    """C's integer division (toward zero)."""
    q = abs(a) // abs(b)
    return q if (a >= 0) == (b > 0) else -q


def _step(start, span, den, i, half=0):
    """start + sign(span) * floor((|span| * i + half) / den): the chip's edge and texel walk."""
    return start + (1 if span >= 0 else -1) * ((abs(span) * i + half) // den)


def _s13(v):
    v &= 0x1FFF
    return v - 0x2000 if v & 0x1000 else v


class _Vdp1:
    def __init__(self, pack):
        self.vram, self.fb = pack.v1_vram, pack.fb_words()
        self.bytes = bool(pack.v1_reg[1] & 1)
        self.interlace = bool(pack.v1_reg[3] & 8)
        self.parity = (pack.v1_reg[3] >> 2) & 1
        self.width = 1024 if self.bytes else 512
        self.height = 512 if self.interlace else 256
        self.sysx, self.sysy = self.width - 1, self.height - 1
        self.uclip, self.lx, self.ly = (0, 0, self.sysx, self.sysy), 0, 0

    def w(self, a):
        a &= 0x7FFFE
        return self.vram[a] << 8 | self.vram[a + 1]

    # ---- one pixel ----
    def plot(self, x, y, c, g):
        pm = self.pm
        if x < 0 or y < 0 or x > self.sysx or y > self.sysy:
            return
        on, out = (pm >> 10) & 1, (pm >> 9) & 1  # CMDPMOD bit 10: user clip on; bit 9: draw outside it only
        if on:
            ux0, uy0, ux1, uy1 = self.uclip
            inside = ux0 <= x <= ux1 and uy0 <= y <= uy1
            if inside == bool(out):
                return
        if pm & 0x100 and (x ^ y) & 1:
            return
        if self.interlace and (y & 1) != self.parity:
            return
        if (self.bytes or self.interlace) and (x >= self.width or y >= self.height):
            return
        row = (y >> self.interlace) & 255
        if self.bytes:
            o, shift = row * 512 + x // 2, 8 * (1 - x % 2)
            self.fb[o] = (self.fb[o] & ~(255 << shift)) | ((c & 255) << shift)
            return
        cc, o = pm & 7, ((row << 9) + x) & 0x1FFFF
        if cc in (4, 6, 7):
            ch = [min(31, max(0, ((c >> s) & 31) + ((g >> s) & 31) - 16)) for s in (0, 5, 10)]
            c = (c & 0x8000) | ch[2] << 10 | ch[1] << 5 | ch[0]
        if cc == 1:
            b = self.fb[o]
            c = ((b & 0x7BDE) >> 1) | (b & 0x8000)
        elif cc in (2, 6):
            c = ((c & 0x7BDE) >> 1) | (c & 0x8000)
        elif cc in (3, 7) and self.fb[o] & 0x8000:
            c = (((c & 0x7BDE) >> 1) + ((self.fb[o] & 0x7BDE) >> 1)) | 0x8000
        self.fb[o] = c

    @staticmethod
    def gmix(a, b, num, den):
        out = 0
        for s in (0, 5, 10):
            ca, cb = (a >> s) & 31, (b >> s) & 31
            out |= (ca + _tdiv((cb - ca) * num, den)) << s
        return out

    # ---- texels ----
    def texel(self, u, v):
        """The framebuffer word for texel (u, v): None transparent, "end" an end code."""
        cm, ecd, spd, tw, base = (self.pm >> 3) & 7, (self.pm >> 7) & 1, (self.pm >> 6) & 1, self.tw, self.tex
        if cm == 5:
            a = (base + (v * tw + u) * 2) & 0x7FFFF
            word = self.vram[a] << 8 | self.vram[(a + 1) & 0x7FFFF]
            return None if word == 0 and not spd else word
        if cm <= 1:
            byte = self.vram[(base + ((v * tw + u) >> 1)) & 0x7FFFF]
            dot = byte & 15 if u & 1 else byte >> 4
            if dot == 15 and not ecd:
                return "end"
        else:
            dot = self.vram[(base + v * tw + u) & 0x7FFFF]
            if dot == 255 and not ecd:
                return "end"
        if dot == 0 and not spd:
            return None
        colr = self.colr
        if cm == 0:
            return (colr & 0xFFF0) | dot
        if cm == 1:
            return self.w(colr * 8 + dot * 2)
        return (colr & {2: 0xFFC0, 3: 0xFF80}.get(cm, 0xFF00)) | (dot & {2: 63, 3: 127}.get(cm, 255))

    # ---- lines ----
    def span(self, x0, y0, x1, y1, v, g0, g1, textured):
        steps = max(abs(x1 - x0), abs(y1 - y0)) + 1
        den = steps - 1 if steps > 1 else 1
        lastx = lasty = -99999
        for i in range(steps):
            x, y = _step(x0, x1 - x0, den, i), _step(y0, y1 - y0, den, i)
            g = self.gmix(g0, g1, i, den) if self.gouraud else NEUTRAL
            if not textured:
                self.plot(x, y, self.colr, g)
                continue
            u = _step(0, self.tw, steps, i)
            c = self.texel(self.tw - 1 - u if self.hflip else u, v)
            if c == "end":
                return
            if c is not None:
                if x != lastx and y != lasty and i > 0:  # no holes: a pixel at the corner the line turned
                    self.plot(*((lastx, y) if (x > lastx) == (y > lasty) else (x, lasty)), c, g)
                self.plot(x, y, c, g)
            lastx, lasty = x, y

    def poly_line(self, x0, y0, x1, y1, g0, g1):
        dx, dy, xi, yi = abs(x1 - x0), abs(y1 - y0), -1 if x1 < x0 else 1, -1 if y1 < y0 else 1
        major, ymaj = max(dx, dy), dy > dx
        err, minor2, x, y = -1 - major, 2 * (dx if ymaj else dy), x0, y0
        for i in range(major + 1):
            g = self.gmix(g0, g1, i, major or 1) if self.gouraud else NEUTRAL
            err += minor2
            self.plot(x, y, self.colr, g)
            if err >= 0:
                err -= 2 * major
                self.plot(*((x, y + yi) if xi == yi else (x + xi, y)), self.colr, g)
                x, y = (x + xi, y) if ymaj else (x, y + yi)
            x, y = (x, y + yi) if ymaj else (x + xi, y)

    def quad(self, p, gs, textured):
        n = max(max(abs(p[3][0] - p[0][0]), abs(p[3][1] - p[0][1])), max(abs(p[2][0] - p[1][0]), abs(p[2][1] - p[1][1]))) + 1
        steps = max(n, self.th) if textured else n
        sc = steps - 1 if steps > 1 else 1
        half = 0 if textured else sc // 2
        for i in range(steps):
            l = [_step(p[0][k], p[3][k] - p[0][k], sc, i, half) for k in (0, 1)]
            r = [_step(p[1][k], p[2][k] - p[1][k], sc, i, half) for k in (0, 1)]
            gl = self.gmix(gs[0], gs[3], i, sc) if self.gouraud else NEUTRAL
            gr = self.gmix(gs[1], gs[2], i, sc) if self.gouraud else NEUTRAL
            if textured:
                v = _step(0, self.th, steps, i)
                self.span(l[0], l[1], r[0], r[1], self.th - 1 - v if self.vflip else v, gl, gr, True)
            else:
                self.poly_line(l[0], l[1], r[0], r[1], gl, gr)

    # ---- commands ----
    def command(self, a, ctrl):
        comm, w = ctrl & 15, self.w
        pts = [(_s13(w(a + 12 + 4 * i)) + self.lx, _s13(w(a + 14 + 4 * i)) + self.ly) for i in range(4)]
        if comm == 8:
            self.uclip = (_s13(w(a + 12)), _s13(w(a + 14)), _s13(w(a + 20)), _s13(w(a + 22)))
        elif comm == 9:
            self.sysx, self.sysy = _s13(w(a + 20)), _s13(w(a + 22))
        elif comm == 10:
            self.lx, self.ly = _s13(w(a + 12)), _s13(w(a + 14))
        if comm not in (0, 1, 2, 4, 5, 6):
            return
        self.pm, self.colr, size = w(a + 4), w(a + 6), w(a + 10)
        self.tex, self.tw, self.th = (w(a + 8) * 8) & 0x7FFFF, ((size >> 8) & 63) * 8, size & 255
        self.hflip, self.vflip = (ctrl >> 4) & 1, (ctrl >> 5) & 1
        self.gouraud = (self.pm & 7) in (4, 6, 7)
        gs = [w(w(a + 28) * 8 + 2 * i) for i in range(4)] if self.gouraud else [NEUTRAL] * 4
        if comm == 0:
            (x, y), tw, th = pts[0], self.tw, self.th
            pts = [(x, y), (x + tw - 1, y), (x + tw - 1, y + th - 1), (x, y + th - 1)]
        elif comm == 1:
            zp, (xa, ya) = (ctrl >> 8) & 15, pts[0]
            if zp == 0:
                x0, y0, (x1, y1) = xa, ya, pts[2]
            else:
                zw, zh = _s13(w(a + 16)), _s13(w(a + 18))
                x0 = xa if zp & 3 == 1 else xa - _tdiv(zw, 2) if zp & 3 == 2 else xa - zw
                y0 = ya if zp >> 2 == 1 else ya - _tdiv(zh, 2) if zp >> 2 == 2 else ya - zh
                x1, y1 = x0 + zw, y0 + zh
            pts = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
        if comm <= 2:
            self.quad(pts, gs, True)
        elif comm == 4:
            self.quad(pts, gs, False)
        else:
            for k in ((0, 1),) if comm == 6 else ((0, 1), (1, 2), (2, 3), (3, 0)):
                (xa, ya), (xb, yb) = pts[k[0]], pts[k[1]]
                self.span(xa, ya, xb, yb, 0, gs[k[0]], gs[k[1]], False)


def draw(pack, cut=0):
    """(framebuffer words after the list, drawing commands drawn)."""
    v = _Vdp1(pack)
    a = ret = n = called = nd = drawn = 0
    while n < 20000:
        ctrl, link = v.w(a), v.w(a + 2) * 8
        if ctrl & 0x8000:
            break
        n += 1
        if not ctrl & 0x4000:
            if (ctrl & 15) < 8:
                nd += 1
            if (ctrl & 15) >= 8 or not cut or nd <= cut:
                drawn += (ctrl & 15) in (0, 1, 2, 4, 5, 6)
                v.command(a, ctrl)
        jump = (ctrl >> 12) & 3
        if jump == 1:
            a = link
        elif jump == 2:
            ret, called, a = (a + 0x20 if not called else ret), 1, link
        elif jump == 3:
            a, called = (ret if called else a + 0x20), 0
        else:
            a += 0x20
        a &= 0x7FFE0
    return v.fb, drawn
