"""sat_gpu_scenes.py: synthetic Saturn gpu_pack_v1 scenes for the GPU oracle's checks (tests/test_sat_gpu_oracle.py and
targets/saturn_sh2/tools/sat_gpu_oracle.py), each built from the chips' registers and memories with sat_gpu_pack.py's
assembler and a fixed seed, so a scene is the same bytes on every machine.

  layers   VDP1: system clip, local coordinates, a Gouraud polygon driven past both ends of 0..31, normal (16-colour bank,
           h-flip), scaled (256-colour bank, zoom point, v-flip), distorted (RGB, Gouraud) and colour-table sprites,
           half-transparent, half-luminance, shadow and mesh polygons, a user clip with an outside-only polygon, a
           polyline, a line, a skipped command, a call and return. VDP2: NBG0 16-colour cells (1-word, scrolled, colour
           offset A), NBG1 256-colour bitmap (zoomed, colour calculation 10/32), NBG2 256-colour 16-dot cells, NBG3
           2-word flipped cells, mixed RGB/palette sprites (type 3) tied in priority with NBG0 and NBG1, sprite colour
           calculation and offset B, a back screen colour per line.
  add      the add colour calculation (CCMD), 2048-colour and RGB planes, sprite type 0, a framebuffer that is not one
           colour before the list (mem/vdp1_fb.bin).
  probe_clip_inside, probe_2word_16   one feature each where the kit once disagreed with the VDP manuals (regressions).
  sat_gpu_scenes_v2.py's: windows, line_scroll, rbg0, rbg0_bitmap, probe_cell_16bit (VDP2's windows, line scroll, RBG0).

Nearest existing: port/saturn/tools/sat_gpu_pack.py - the format and its assembler; no Saturn scene was built from
registers before (games' packs come from SAT_WRITE_GPUPACK).
"""
import random
import struct

from sat_gpu_pack import Pack, V1List, w16, w32

TEX16, TEX256, TEXRGB, LUT, GOUR = 0x10000, 0x11000, 0x12000, 0x13000, 0x14000


def _vdp2_base(p, rnd, cram_mode=1):
    p.set2(0x00, 0x8000)  # display on, 320 x 224
    p.set2(0x0E, cram_mode << 12)
    for i in range(1024 if cram_mode == 2 else 2048):
        if cram_mode == 2:
            w32(p.cram, i * 4, rnd.getrandbits(32))
        else:
            w16(p.cram, i * 2, rnd.getrandbits(16) | 0x0421)
    p.set2(0xAC, 0x8003), p.set2(0xAE, 0xF800)  # the back screen: a colour per line at 0x7F000
    for y in range(256):
        w16(p.v2_vram, 0x7F000 + 2 * y, (y & 31) | ((31 - (y & 31)) << 10) | ((y >> 3) & 31) << 5)
    for c in range(65):  # 16-colour 8x8 characters 0..63 at 0, character 64 clear
        for b in range(32):
            hi, lo = rnd.randrange(16), rnd.randrange(16)
            p.v2_vram[c * 32 + b] = 0 if c == 64 else (hi if rnd.random() > 0.3 else 0) << 4 | (lo if rnd.random() > 0.3 else 0)


def _texture(p, rnd, at, nbytes, zero=0.25, avoid=None):
    for i in range(nbytes):
        v = rnd.randrange(256)
        if avoid is not None:
            v = (v & 0xEE) if avoid == 4 else min(v, 254)  # no end codes: 0xF nibbles (4-bit) or 0xFF (8-bit)
        p.v1_vram[at + i] = 0 if rnd.random() < zero else v


def _gour(p, at, words):
    for i, g in enumerate(words):
        w16(p.v1_vram, at + 2 * i, g)
    return at


def _g(r, g, b):
    return 0x8000 | b << 10 | g << 5 | r


def layers():
    p, rnd = Pack(), random.Random(5)
    p.scene = "layers"
    _vdp2_base(p, rnd)
    p.set2(0x20, 0x000F)  # NBG0..NBG3 on
    p.set2(0x28, 0x1200), p.set2(0x2A, 0x0003)  # NBG0 16-colour cells; NBG1 256-colour 512x256 bitmap; NBG2 16-dot 256-colour; NBG3 16-colour
    p.set2(0x30, 0x8000), p.set2(0x34, 0x8000), p.set2(0x36, 0x0000)  # 1-word names for NBG0, NBG2; 2-word for NBG3
    p.set2(0x3C, 0x0020)  # NBG1's bitmap at 0x40000
    p.set2(0x40, 0x0808), p.set2(0x42, 0x0808), p.set2(0x48, 0x2828), p.set2(0x4A, 0x2828), p.set2(0x4C, 0x0606), p.set2(0x4E, 0x0606)
    for i in range(64 * 64):  # NBG0's page at 0x10000, NBG2's at 0x14000, NBG3's at 0x18000
        w16(p.v2_vram, 0x10000 + 2 * i, rnd.randrange(16) << 12 | rnd.randrange(4) << 10 | rnd.randrange(64))
        if i < 32 * 32:
            w16(p.v2_vram, 0x14000 + 2 * i, rnd.randrange(8) << 12 | rnd.randrange(4) << 10 | (256 + 2 * rnd.randrange(16)))
        cell = rnd.randrange(64) if rnd.random() < 0.3 else 64
        w32(p.v2_vram, 0x18000 + 4 * i, rnd.randrange(4) << 30 | rnd.randrange(128) << 16 | cell)
    for i in range(16 * 256):  # NBG2's 16-dot characters at 0x8000
        p.v2_vram[0x8000 + i] = rnd.randrange(1, 256) if rnd.random() > 0.4 else 0
    for y in range(256):  # NBG1's bitmap: mostly clear, so the planes under it show
        for x in range(512):
            if (x // 8 + y // 8) % 5 == 0:
                p.v2_vram[0x40000 + y * 512 + x] = rnd.randrange(1, 256)
    p.set2(0x70, 5), p.set2(0x74, 3), p.set2(0x90, 7), p.set2(0x92, 2)  # scroll NBG0, NBG2
    p.set2(0x88, 0), p.set2(0x8A, 0xC000)  # NBG1 across at 0.75 (zoomed in)
    p.set2(0xF8, 0x0403), p.set2(0xFA, 0x0502)  # NBG0 3, NBG1 4, NBG2 2, NBG3 5
    p.set2(0xF0, 0x0403), p.set2(0xF2, 0x0206)  # sprite priorities S0 3 (ties NBG0), S1 4 (ties NBG1), S2 6, S3 2
    p.set2(0xE0, 0x0323)  # sprite type 3, RGB dots, colour calculation where priority <= 3
    p.set2(0xE4, 0x0210)  # colour RAM offsets: NBG1 0x100, NBG2 0x200
    p.set2(0xEC, 0x0042)  # colour calculation: NBG1 and the sprite
    p.set2(0x100, 0x0C0C), p.set2(0x108, 0x0A00)
    p.set2(0x110, 0x0041), p.set2(0x112, 0x0040)  # offset A on NBG0, B on the sprite
    for k, v in enumerate((-40, 0, 30, 20, -20, 0)):
        p.set2(0x114 + 2 * k, v & 0x1FF)
    _texture(p, rnd, TEX16, 16 * 16 // 2, avoid=4)
    _texture(p, rnd, TEX256, 8 * 8, avoid=8)
    for i in range(16 * 8):
        w16(p.v1_vram, TEXRGB + 2 * i, 0 if rnd.random() < 0.2 else 0x8000 | rnd.getrandbits(15))
    for i in range(16):
        w16(p.v1_vram, LUT + 2 * i, 0 if i == 0 else (0x4000 | (0x180 + i)) if i & 1 else _g(i * 2, 31 - i, 9))
    _texture(p, rnd, LUT + 0x40, 16 * 8 // 2, avoid=4)
    v = V1List(p)
    v.cmd(9, xy=((0, 0), (0, 0), (319, 223)))
    v.cmd(10, xy=((8, 4),))
    v.cmd(4, pmod=4, colr=_g(30, 3, 28), xy=((10, 10), (150, 20), (140, 120), (0, 100)), grda=_gour(p, GOUR, (0xFFFF, 0x8000, 0x801F | 16 << 10, 0x83E0 | 16 << 10)))
    v.cmd(0x10, pmod=0x00, colr=0x2100, srca=TEX16, size=2 << 8 | 16, xy=((40, 30),))
    v.cmd(0x0A21, pmod=4 << 3, colr=0x4200, srca=TEX256, size=1 << 8 | 8, xy=((200, 60), (30, 20)))
    v.cmd(2, pmod=4 | 5 << 3, srca=TEXRGB, size=2 << 8 | 8, xy=((160, 120), (230, 110), (250, 170), (150, 190)),
          grda=_gour(p, GOUR + 8, (0xFFFF, 0x8000, 0xC210, 0x8318)))
    v.cmd(4, pmod=3, colr=_g(31, 31, 0), xy=((60, 60), (120, 50), (125, 150), (70, 140)))
    v.cmd(4, pmod=2, colr=_g(20, 30, 10), xy=((5, 150), (60, 150), (60, 200), (5, 200)))
    v.cmd(4, pmod=1, colr=_g(1, 1, 1), xy=((90, 15), (140, 15), (140, 60), (90, 60)))
    v.cmd(4, pmod=0x100, colr=_g(0, 31, 31), xy=((250, 10), (300, 10), (300, 50), (250, 50)))
    v.cmd(8, xy=((100, 60), (0, 0), (180, 140)))
    v.cmd(4, pmod=0x600, colr=_g(10, 10, 31), xy=((90, 50), (200, 50), (200, 150), (90, 150)))
    v.cmd(5, pmod=4, colr=_g(31, 0, 0), xy=((210, 190), (300, 180), (290, 215), (220, 210)), grda=_gour(p, GOUR + 16, (0x8000, 0xFFFF, 0x8210, 0x8000)))
    v.cmd(6, colr=_g(31, 31, 31), xy=((0, 0), (300, 210)))
    v.cmd(0x4004, colr=_g(31, 0, 31), xy=((0, 0), (319, 0), (319, 223), (0, 223)))  # skipped: never drawn
    v.cmd(0x2004, link=0x3000, colr=0x6000 | 0x1FF, xy=((260, 140), (300, 140), (300, 170), (260, 170)))  # draws, then calls 0x3000
    v.end()
    sub = V1List(p)
    sub.at = 0x3000
    sub.cmd(1 | 0x10, pmod=1 << 3, colr=LUT // 8, srca=LUT + 0x40, size=2 << 8 | 8, xy=((20, 170), (0, 0), (60, 195)))
    sub.cmd(0x7000)  # skip + return: the list carries on after the call
    return p


def add():
    p, rnd = Pack(), random.Random(9)
    p.scene = "add"
    _vdp2_base(p, rnd, cram_mode=0)
    p.set2(0x20, 0x0103)  # NBG0, NBG1; NBG0's transparent dots shown (TPON)
    p.set2(0x28, 0x2032)  # NBG0 RGB 512x256 bitmap; NBG1 2048-colour cells
    p.set2(0x32, 0x8000), p.set2(0x3C, 0x0001), p.set2(0x44, 0x0404), p.set2(0x46, 0x0404)
    for i in range(512 * 256):
        x, y = i % 512, i // 512
        w16(p.v2_vram, 0x20000 + 2 * i, (0x8000 | x & 31 | (y & 31) << 5 | ((x ^ y) & 31) << 10) if (x + y) % 3 else 0)
    for i in range(64 * 64):
        w16(p.v2_vram, 0x8000 + 2 * i, rnd.randrange(32))
    for i in range(32 * 128):
        w16(p.v2_vram, i * 2, rnd.randrange(2048) if rnd.random() > 0.3 else 0)
    p.set2(0xF8, 0x0302), p.set2(0xF0, 0x0503), p.set2(0xF2, 0x0101), p.set2(0xE0, 0x0000)
    p.set2(0xEC, 0x0101), p.set2(0x108, 0x0004), p.set2(0x110, 0x0003), p.set2(0x112, 0x0002)
    for k, v in enumerate((25, -30, 10, -60, 40, 255)):
        p.set2(0x114 + 2 * k, v & 0x1FF)
    p.fb = bytearray(struct.pack(">131072H", *[(0x8000 | ((i * 7) & 0x7FFF)) if (i // 512) % 3 else 0x0105 for i in range(0x20000)]))
    _texture(p, rnd, TEX16, 16 * 16 // 2, avoid=4)
    v = V1List(p)
    v.cmd(0, pmod=0, colr=0x4030, srca=TEX16, size=2 << 8 | 16, xy=((30, 40),))
    v.cmd(4, pmod=3, colr=_g(31, 0, 0), xy=((20, 20), (200, 30), (180, 150), (10, 120)))
    v.cmd(4, pmod=1, colr=0, xy=((100, 100), (300, 90), (310, 200), (90, 210)))
    v.end()
    return p


def probe_clip_inside():
    """A user clip with its enable bit (CMDPMOD bit 10) alone: the manual draws inside the window only (the kit once read
    bit 9 as the enable and drew the whole polygon)."""
    p = Pack()
    p.scene = "probe_clip_inside"
    p.set2(0x00, 0x8000), p.set2(0xE0, 0x0020), p.set2(0xF0, 0x0007)
    v = V1List(p)
    v.cmd(8, xy=((50, 50), (0, 0), (100, 100)))
    v.cmd(4, pmod=0x400, colr=_g(31, 31, 0), xy=((20, 20), (150, 20), (150, 150), (20, 150)))
    v.end()
    return p


def probe_2word_16():
    """NBG0 with 2-word names and 16-dot characters: the manual takes the character number as it is (the kit once shifted
    it left by 2)."""
    p, rnd = Pack(), random.Random(3)
    p.scene = "probe_2word_16"
    _vdp2_base(p, rnd)
    p.set2(0x20, 0x0001), p.set2(0x28, 0x0001), p.set2(0x30, 0x0000), p.set2(0xF8, 0x0001), p.set2(0x40, 0x0404), p.set2(0x42, 0x0404)
    for i in range(32 * 32):
        w32(p.v2_vram, 0x4000 + 4 * i, rnd.randrange(16) << 16 | (4 + 4 * rnd.randrange(8)))
    V1List(p).end()
    return p


from sat_gpu_scenes_v2 import SCENES_V2  # noqa: E402  windows, line scroll, RBG0 (that file imports this one late)

SCENES = {"layers": layers, "add": add, "probe_clip_inside": probe_clip_inside, "probe_2word_16": probe_2word_16, **SCENES_V2}
