"""sat_gpu_scenes_v2.py: synthetic Saturn gpu_pack_v1 scenes for VDP2's windows, line scroll and RBG0 rotation, with a
fixed seed (sat_gpu_scenes.py's SCENES takes these in), for the oracle's checks of the CPU and GPU renderers.

  windows       NBG0 16-colour cells hidden inside W0 (a rectangle, half-dot X registers); NBG1 a 256-colour bitmap hidden
                outside W0 AND inside W1 (a line window: a diamond, one empty line); RGB sprites hidden outside W1 (OR).
  line_scroll   NBG0 cells with a horizontal line scroll on every line (fractions too) over its own scroll; NBG1 cells
                with a line scroll and a line zoom every 4 lines.
  rbg0          RBG0 256-colour cells through rotation parameter A (30 degrees, scale 0.8, a centre and a move, the map
                repeating over 16 planes), colour calculation over NBG0 and a W0 hole; RGB sprites over it.
  rbg0_bitmap   RBG0 a 32K-colour RGB bitmap sheared down the screen (dXst), kx 1.25, transparent outside its map
                (over mode 2), over NBG0.
  probe_cell_16bit   NBG0 2048-colour cells over NBG1 32K-colour RGB cells: the GPU's planes (sat_gpu_hlsl.c ps_v2) once
                showed each odd dot of a 16-bit cell as the even dot before it (a regression).

Nearest existing: port/saturn/tools/sat_gpu_scenes.py - the first scenes (VDP1 and NBG compose); split out because that
file holds its size limit, and these need the window, line scroll and rotation tables it has no helpers for.
"""
import math
import random

from sat_gpu_pack import Pack, V1List, w16, w32


def _base(p, rnd, cram_mode=1):
    import sat_gpu_scenes  # its VDP2 base (colours, back screen, 16-colour characters 0..64); imported late, it imports this
    sat_gpu_scenes._vdp2_base(p, rnd, cram_mode)


def _names16(p, rnd, at, n=64 * 64):
    for i in range(n):
        w16(p.v2_vram, at + 2 * i, rnd.randrange(16) << 12 | rnd.randrange(4) << 10 | rnd.randrange(64))


def _g(r, g, b):
    return 0x8000 | b << 10 | g << 5 | r


def _sprites(p, prio_reg=0x0005):
    p.set2(0xE0, 0x0020), p.set2(0xF0, prio_reg)  # type 0, RGB dots; RGB dots take S0's priority
    v = V1List(p)
    v.cmd(9, xy=((0, 0), (0, 0), (319, 223)))
    v.cmd(4, pmod=4, colr=_g(31, 8, 2), xy=((20, 20), (140, 40), (120, 160), (10, 120)), grda=0x14000)
    v.cmd(4, pmod=0, colr=_g(4, 31, 12), xy=((170, 100), (300, 90), (310, 210), (160, 200)))
    w16(p.v1_vram, 0x14000, 0xFFFF), w16(p.v1_vram, 0x14002, 0x8000), w16(p.v1_vram, 0x14004, 0xC210), w16(p.v1_vram, 0x14006, 0x8318)
    v.end()


def windows():
    p, rnd = Pack(), random.Random(21)
    p.scene = "windows"
    _base(p, rnd)
    p.set2(0x20, 0x0003), p.set2(0x28, 0x1200), p.set2(0x30, 0x8000), p.set2(0x3C, 0x0020)  # NBG0 cells, NBG1 256-colour bitmap at 0x40000
    p.set2(0x40, 0x0808), p.set2(0x42, 0x0808)
    _names16(p, rnd, 0x10000)
    for y in range(256):
        for x in range(512):
            p.v2_vram[0x40000 + y * 512 + x] = rnd.randrange(1, 256) if (x // 4 + y // 4) % 3 else 0
    p.set2(0xF8, 0x0304)  # NBG0 4, NBG1 3
    p.set2(0xC0, 81), p.set2(0xC2, 30), p.set2(0xC4, 399), p.set2(0xC6, 150)  # W0: dots 40..199, lines 30..150
    p.set2(0xCA, 60), p.set2(0xCE, 200), p.set2(0xDC, 0x8003), p.set2(0xDE, 0xF000)  # W1: lines 60..200 from its table at 0x7E000
    for y in range(224):
        half = 100 - abs(y - 130)
        xs, xe = (160 - half) * 2, (160 + half) * 2 + 1
        if y == 99:
            xs, xe = 300, 200  # an empty line
        w16(p.v2_vram, 0x7E000 + 4 * y, max(xs, 0)), w16(p.v2_vram, 0x7E002 + 4 * y, min(xe, 639))
    p.set2(0xD0, 0x8B02)  # NBG1: hidden outside W0 AND inside W1; NBG0: hidden inside W0
    p.set2(0xD4, 0x0C00)  # the sprite: hidden outside W1
    _sprites(p)
    return p


def line_scroll():
    p, rnd = Pack(), random.Random(22)
    p.scene = "line_scroll"
    _base(p, rnd)
    p.set2(0x20, 0x0003), p.set2(0x28, 0x0000), p.set2(0x30, 0x8000), p.set2(0x32, 0x8000)
    p.set2(0x40, 0x0808), p.set2(0x42, 0x0808), p.set2(0x44, 0x0A0A), p.set2(0x46, 0x0A0A)
    _names16(p, rnd, 0x10000), _names16(p, rnd, 0x14000)
    p.set2(0x70, 5), p.set2(0x72, 0x8000), p.set2(0x74, 3)  # NBG0 scrolled 5.5 across, 3 down
    p.set2(0xF8, 0x0203)
    p.set2(0x9A, 0x2A02)  # NBG0: X line scroll every line; NBG1: X scroll and zoom every 4 lines
    p.set2(0xA0, 0x0003), p.set2(0xA2, 0xE000), p.set2(0xA4, 0x0003), p.set2(0xA6, 0xE800)  # tables at 0x7C000, 0x7D000
    for y in range(224):
        w32(p.v2_vram, 0x7C000 + 4 * y, ((y * 3) % 50) << 16 | ((y * 37) & 0xFF) << 8)
    for i in range(56):
        w32(p.v2_vram, 0x7D000 + 8 * i, ((100 - i) & 0x7FF) << 16 | ((i * 53) & 0xFF) << 8)
        w32(p.v2_vram, 0x7D004 + 8 * i, (0xC0 + (i % 8) * 0x10) << 8)  # 0.75 .. 1.19 a dot
    V1List(p).end()
    return p


def _rot_table(p, at, theta=0.0, s=1.0, dxst=0.0, dyst=1.0, kx=1.0, ky=1.0, centre=(160, 112), move=(0.0, 0.0), xst=0.0):
    fx = lambda v: int(round(v * 65536)) & ~0x3F & 0xFFFFFFFF  # noqa: E731  a field with 10 fraction bits
    c, sn = math.cos(math.radians(theta)) * s, math.sin(math.radians(theta)) * s
    for o, v in ((0x00, xst), (0x04, 0.0), (0x08, 0.0), (0x0C, dxst), (0x10, dyst), (0x14, 1.0), (0x18, 0.0),
                 (0x1C, c), (0x20, sn), (0x24, 0.0), (0x28, -sn), (0x2C, c), (0x30, 0.0), (0x44, move[0]), (0x48, move[1])):
        w32(p.v2_vram, at + o, fx(v))
    for o, v in ((0x34, centre[0]), (0x36, centre[1]), (0x38, 0), (0x3C, centre[0]), (0x3E, centre[1]), (0x40, 0)):
        w16(p.v2_vram, at + o, v & 0x3FFF)
    w32(p.v2_vram, at + 0x4C, int(round(kx * 65536)) & 0xFFFFFF), w32(p.v2_vram, at + 0x50, int(round(ky * 65536)) & 0xFFFFFF)
    p.set2(0xBC, (at // 2) >> 16), p.set2(0xBE, (at // 2) & 0xFFFE)


def _nbg0_under(p, rnd):
    p.set2(0x30, 0x8000), p.set2(0x40, 0x0808), p.set2(0x42, 0x0808)
    _names16(p, rnd, 0x10000)


def rbg0():
    p, rnd = Pack(), random.Random(23)
    p.scene = "rbg0"
    _base(p, rnd)
    p.set2(0x20, 0x0011), p.set2(0x2A, 0x1000), p.set2(0x38, 0x8004)  # NBG0; RBG0 256-colour 8-dot cells, 1-word names, characters from 0x20000
    _nbg0_under(p, rnd)
    for i in range(8):  # planes A..P on pages 12..15 (0x18000..0x1FFFF)
        p.set2(0x50 + 2 * i, (12 + (2 * i + 1) % 4) << 8 | (12 + (2 * i) % 4))
    for i in range(4 * 64 * 64):
        w16(p.v2_vram, 0x18000 + 2 * i, rnd.randrange(8) << 12 | 2 * rnd.randrange(64))
    for i in range(64 * 64):
        p.v2_vram[0x20000 + i] = rnd.randrange(1, 256) if rnd.random() > 0.2 else 0
    _rot_table(p, 0x7E800, theta=30.0, s=0.8, move=(200.0, 150.25))
    p.set2(0xF8, 0x0002), p.set2(0xFC, 0x0004), p.set2(0xE6, 0x0001)  # NBG0 2, RBG0 4 (colours from 0x100)
    p.set2(0xEC, 0x0010), p.set2(0x10C, 0x0008)  # RBG0 colour calculation 8/32 over NBG0
    p.set2(0xC0, 40), p.set2(0xC2, 165), p.set2(0xC4, 200), p.set2(0xC6, 215), p.set2(0xD4, 0x0002)  # RBG0 hidden inside W0 (dots 20..100)
    _sprites(p, 0x0006)
    return p


def rbg0_bitmap():
    p, rnd = Pack(), random.Random(24)
    p.scene = "rbg0_bitmap"
    _base(p, rnd)
    p.set2(0x20, 0x0011), p.set2(0x2A, 0x3200), p.set2(0x3E, 0x0001), p.set2(0x3A, 0x0800)  # RBG0 RGB 512x256 bitmap at 0x20000; over mode 2
    _nbg0_under(p, rnd)
    for y in range(256):
        for x in range(512):
            w16(p.v2_vram, 0x20000 + 2 * (y * 512 + x), (0x8000 | (x & 31) | ((y & 31) << 5) | (((x ^ y) >> 3) & 31) << 10) if (x + 2 * y) % 7 else 0)
    _rot_table(p, 0x7E800, theta=-12.0, s=1.0, dxst=0.25, kx=1.25, centre=(100, 60), move=(30.0, -20.0), xst=-40.0)
    p.set2(0xF8, 0x0002), p.set2(0xFC, 0x0005)
    V1List(p).end()
    return p


def probe_cell_16bit():
    p, rnd = Pack(), random.Random(25)
    p.scene = "probe_cell_16bit"
    _base(p, rnd)
    p.set2(0x20, 0x0003), p.set2(0x28, 0x3020), p.set2(0x30, 0x8000), p.set2(0x32, 0x8000)  # NBG0 2048-colour, NBG1 32K RGB, 8-dot cells
    p.set2(0x40, 0x0808), p.set2(0x42, 0x0808), p.set2(0x44, 0x0A0A), p.set2(0x46, 0x0A0A)
    for i in range(64 * 64):  # characters of 128 bytes: 4 units of 0x20 each
        w16(p.v2_vram, 0x10000 + 2 * i, 0x100 + 4 * rnd.randrange(16)), w16(p.v2_vram, 0x14000 + 2 * i, 0x180 + 4 * rnd.randrange(16))
    for i in range(32 * 64):
        w16(p.v2_vram, 0x2000 + 2 * i, rnd.randrange(1, 2048) if i % 3 else 0)
        w16(p.v2_vram, 0x3000 + 2 * i, 0x8000 | rnd.getrandbits(15) if i % 5 else 0)
    p.set2(0xF8, 0x0203)
    V1List(p).end()
    return p


SCENES_V2 = {"windows": windows, "line_scroll": line_scroll, "rbg0": rbg0, "rbg0_bitmap": rbg0_bitmap, "probe_cell_16bit": probe_cell_16bit}
