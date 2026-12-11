"""Write synthetic DCTA GpuPacks: the CLX2 probe scene and the sprite, user clip and mip-mapped texture scene.

Nearest existing: port/pvr/pvr_gpu_pack.c - writes a pack from a running game's TA lists, so it cannot pose the
exact corner cases (depth ties, Morton swaps, skewed sprites, mip levels) the oracle tests need.
"""

from hashlib import sha256
import json
import struct

import numpy as np

try:
    from . import dc_gpu_oracle as dc
except ImportError:
    import dc_gpu_oracle as dc


BG = 0xff192734
FOG_OFF, USE_ALPHA = 2 << 22, 1 << 20
BLEND = (4 << 29) | (5 << 26)


def triangle(list_id, x, y, *, base=0x9bc4b160, tsp=USE_ALPHA, tex=None, offset=0, cmp=6, z=(1., 1., 1.), fog=FOG_OFF):
    pcw = (4 << 29) | (list_id << 24) | 2  # packed Gouraud
    if tex is not None:
        pcw |= 8
    if offset:
        pcw |= 4
    result = struct.pack("<8I", pcw, cmp << 29, fog | tsp, tex or 0, 0, 0, 0, 0)
    for i, (a, b) in enumerate(((x, y), (x + 23, y), (x, y + 17))):
        result += struct.pack("<I5f2I", (7 << 29) | ((i == 2) << 28), a, b, z[i], .3125, .4375, base, offset)
    return result


def fixture(directory, *, hardware_depth_probe=False):
    vram = bytearray(dc.VRAM_SIZE)
    pal = [0] * 1024
    # Texel (2,3) is Morton index 13. Swapping the X and Y interleave produces 14.
    struct.pack_into("<H", vram, 26, 0xa4ce)
    vram[512 + 2048 + 3] = 4  # block (1,1) selects code 4
    struct.pack_into("<H", vram, 512 + 4*8 + 2, 0xf21a)
    vram[3072 + 6] = 0x70
    pal[3*16 + 7] = 0xdf31e475
    vram[3200 + 13] = 23
    pal[256 + 23] = 0xef6e9171
    struct.pack_into("<H", vram, 3328 + 26, 0xfec3)
    opaque = b"".join(triangle(0, 16 + mode * 32, 16, tex=(2 << 27), tsp=USE_ALPHA | (mode << 6),
                               offset=0x7f290e12) for mode in range(4))
    opaque += triangle(0, 146, 16, tex=(2 << 27), tsp=3 << 6)
    opaque += triangle(0, 178, 16, tex=(2 << 27) | (1 << 30) | (512 // 8))
    opaque += triangle(0, 210, 16, tex=(5 << 27) | (3 << 21) | (3072 // 8))
    opaque += triangle(0, 242, 16, tex=(6 << 27) | (16 << 21) | (3200 // 8))
    opaque += triangle(0, 16, 48, base=0xff4466dd, cmp=4, z=(2.,)*3)
    opaque += triangle(0, 16, 48, base=0xff00ff00, cmp=4)
    if hardware_depth_probe:
        opaque += triangle(0, 80, 48, base=BG) + triangle(0, 144, 55, base=BG)
    punch = triangle(4, 48, 48, tex=(2 << 27), tsp=0)
    punch += triangle(4, 80, 48, tex=(2 << 27) | (3328 // 8), tsp=0, cmp=0 if hardware_depth_probe else 6)
    trans = triangle(2, 112, 55, tsp=USE_ALPHA | BLEND, base=0x88ff0000, z=(3., 1., 1.))
    trans += triangle(2, 112, 55, tsp=USE_ALPHA | BLEND, base=0x880000ff, z=(1.125, 3.125, 1.125))
    trans += triangle(2, 144, 55, tsp=USE_ALPHA | BLEND, base=0x8870ff40, cmp=0 if hardware_depth_probe else 6)
    presort = b""
    if hardware_depth_probe:
        # ALWAYS must still fail behind the background. NEVER above must pass at equal depth.
        punch += triangle(4, 208, 48, tex=(2 << 27) | (3328 // 8), tsp=0, cmp=7, z=(.125,)*3)
        trans += triangle(2, 240, 55, tsp=USE_ALPHA | BLEND, base=0x8870ff40, cmp=7, z=(.125,)*3)
        presort += triangle(2, 272, 55, tsp=USE_ALPHA | BLEND, cmp=0)
    presort += triangle(2, 176, 55, tsp=USE_ALPHA | BLEND, base=0x8830ff70, cmp=1 if hardware_depth_probe else 6)
    passes = ((1, (opaque, b"", trans, b"", punch)), (0, (b"", b"", presort, b"", b"")))
    write_pack(directory, passes, vram, pal)


def write_pack(directory, passes, vram, pal=(0,) * 1024, *, fog_table=(0,) * 128, fog_color=0xff000000, fog_density=0):
    header = dc.HEADER.pack(b"DCTA", 1, 0, len(passes), *fog_table, 0, fog_color, fog_density,
                            0., 0., .25, 640., 0., .25, 0., 480., .25, BG, BG, BG,
                            0, 0, 639, 479, 0, 0, -1, 3, *pal)
    stream = header + b"".join(dc.PASS.pack(sort, 0, *map(len, lists)) + b"".join(lists) for sort, lists in passes)
    (directory / "mem").mkdir(parents=True)
    (directory / "stream.bin").write_bytes(stream)
    (directory / "mem/vram.bin").write_bytes(vram)
    manifest = {"format": "gpu_pack_v1", "console": "dreamcast", "game": "synthetic", "scene": "clx2",
                "frame": 0, "width": dc.WIDTH, "height": dc.HEIGHT, "stream": "stream.bin",
                "blobs": [{"name": "mem/vram.bin", "addr": "0x05000000", "size": len(vram), "sha256": sha256(vram).hexdigest()}]}
    (directory / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")


def uv16(u, v):
    bits = struct.unpack("<2I", struct.pack("<2f", u, v))
    return (bits[0] & 0xffff0000) | (bits[1] >> 16)


def sprite(x, y, w, h, tsp, tcw, *, skew=0., z=1.):
    """A textured opaque sprite: A top left, B top right, C bottom right, D bottom left (D shifted by skew)."""
    head = struct.pack("<8I", (5 << 29) | 8, 6 << 29, FOG_OFF | tsp, tcw, 0, 0, 0, 0)
    return head + struct.pack("<I11f4I", (7 << 29) | (1 << 28), x, y, z, x + w, y, z, x + w, y + h, z,
                              x + skew, y + h, 0, uv16(0, 0), uv16(1, 0), uv16(1, 1))


MIP_COLOURS = (0xf800, 0x07e0, 0x001f, 0xffe0, 0xf81f)  # 565 colour of the 1x1, 2x2, 4x4, 8x8 and 16x16 level


def sprite_fixture(directory):
    vram = bytearray(dc.VRAM_SIZE)
    for y in range(8):  # 8x8 rectangle 4444 gradient at 0x10000
        for x in range(8):
            struct.pack_into("<H", vram, 0x10000 + 2 * (y * 8 + x), 0xf000 | (x * 2 << 8) | (y * 2 << 4) | 8)
    for k, colour in enumerate(MIP_COLOURS):  # 16x16 twiddled mip 565 at 0x20000, VQ mip 565 at 0x30000
        at = 0x20000 + 6 + 2 * (4**k - 1) // 3
        vram[at:at + 2 * 4**k] = struct.pack("<H", colour) * 4**k
        struct.pack_into("<4H", vram, 0x30000 + 8 * k, *[colour] * 4)
        at = 0x30000 + 2048 + (0 if k == 0 else 1 + (4**(k - 1) - 1) // 3)
        vram[at:at + max(4**(k - 1), 1)] = bytes([k]) * max(4**(k - 1), 1)
    clip = struct.pack("<8I", 1 << 29, 0, 0, 0, 0, 0, 3, 1)
    tri = bytearray(triangle(0, 8, 8, base=0xffd0a020))
    struct.pack_into("<I", tri, 0, struct.unpack_from("<I", tri)[0] | (2 << 16))  # user clip inside
    struct.pack_into("<f", tri, 32 + 32 + 4, 300.)  # second vertex far right of the 128-pixel clip
    rect, mip = 1 << 26, (1 << 13) | (4 << 8) | (1 << 3) | 1  # non-twiddled; bilinear, D adjust 1.0, 16x16
    gradient = (2 << 27) | rect | (0x10000 >> 3)
    opaque = bytes(clip + tri) + sprite(140, 10, 60, 40, 0, gradient) + sprite(300, 10, 60, 40, 0, gradient, skew=20.)
    opaque += sprite(220, 10, 4, 4, mip, (1 << 31) | (1 << 27) | (0x20000 >> 3))
    opaque += sprite(240, 10, 4, 4, mip, (1 << 31) | (1 << 30) | (1 << 27) | (0x30000 >> 3))
    write_pack(directory, ((0, (opaque, b"", b"", b"", b"")),), vram)


def rgb565(colour):
    return tuple(int(v) for v in np.rint(np.array([colour >> 11, (colour >> 5) & 63, colour & 31]) * 255 / (31, 63, 31)))


def _colour_triangle(x, colour, base, offset=(0.,) * 4, *, tex=0, uv_short=False, fog=FOG_OFF, faces=(),
                     depths=(1., 1., 1.), offset_alpha=None):
    pcw = (4 << 29) | (colour << 4) | 2 | int(uv_short)
    if tex:
        pcw |= 12  # textured with offset
    result = struct.pack("<4I", pcw, 6 << 29, USE_ALPHA | fog | (3 << 6), tex)
    if faces and tex:
        result += bytes(16) + struct.pack("<8f", *faces[0], *faces[1])
    else:
        result += struct.pack("<4f", *(faces[0] if faces else (0.,) * 4))
    for i, (a, b) in enumerate(((x, 16), (x + 23, 16), (x, 33))):
        result += struct.pack("<I3f", (7 << 29) | ((i == 2) << 28), a, b, depths[i])
        if colour == 1 and not tex:
            result += struct.pack("<4f", *base)
            continue
        uv = struct.pack("<2I", uv16(.3125, .4375), 0) if uv_short else struct.pack("<2f", .3125, .4375)
        if colour == 1:
            off = offset if offset_alpha is None else (offset_alpha[i], *offset[1:])
            result += uv + bytes(8) + struct.pack("<8f", *base, *off)
        else:
            result += uv + struct.pack("<2f", base, offset)
    return result


def fog_colour_fixture(directory, *, vertex_fog=True):
    """Exercise fog interpolation and clamps, plus every single-volume TA colour layout."""
    table = [0] * 128
    table[0], table[16], table[127] = 0x3050, 0x40c0, 0x80e0
    vram = bytearray(dc.VRAM_SIZE)
    vram[:128] = struct.pack("<H", 0xf884) * 64
    tex = 2 << 27
    opaque = triangle(0, 16, 16, base=0xffe04020, fog=0, z=(3.25,) * 3)
    opaque += triangle(0, 48, 16, fog=3 << 22, z=(3.25,) * 3)
    opaque += triangle(0, 80, 16, fog=3 << 22, z=(500.,) * 3)
    opaque += triangle(0, 112, 16, fog=3 << 22, z=(.5,) * 3)
    opaque += triangle(0, 144, 16, tex=tex, offset=0x80200020, fog=(1 << 22) if vertex_fog else FOG_OFF)
    opaque += _colour_triangle(176, 1, (.25, .5, -.25, 1.25))
    opaque += _colour_triangle(208, 1, (.5, 1., .5, .75), (.75, .8, .125, .25),
                               tex=tex, fog=0, depths=(3.25,) * 3)
    opaque += _colour_triangle(240, 1, (1., .5, .5, .5), (0., .25, .125, .25), tex=tex, uv_short=True,
                               fog=(1 << 22) if vertex_fog else FOG_OFF, depths=(1., 2., 4.),
                               offset_alpha=(0., .5, 1.))
    opaque += _colour_triangle(272, 2, .5, 0., faces=((.75, 1., .5, .25),))
    opaque += _colour_triangle(304, 2, .5, .25, tex=tex, faces=((.75, .5, 1., .25), (.25, 1., .5, .75)))
    opaque += _colour_triangle(336, 3, 1., .5, tex=tex)
    opaque += _colour_triangle(368, 3, .25, 1., tex=tex, uv_short=True)
    write_pack(directory, ((0, (opaque, b"", b"", b"", b"")),), vram, fog_table=table,
               fog_color=0xff2060e0, fog_density=0xa0ff)
