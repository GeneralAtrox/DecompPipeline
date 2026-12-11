"""GX micro-scenes for bug classes players have seen: EFB copies read back through memory, early Z with the alpha test,
destination alpha without an alpha EFB, triangle strips and fans under a moved scissor with a second coordinate's scale.

Nearest existing: gc_gpu_scenes.py - the earlier synthetic scenes, on the same Scene recorder.
"""
import numpy as np
from gc_gpu_scenes import H, floats
from gc_gx_reference import efb_writeback, rgba8_texels, rgba8_tiles

RGBA8_COPY = 12 << 3  # BP 0x52 format bits 3..6 naming RGBA8 (t / 2 + (t & 1) * 8 == 6)
QUADS = ((0, 0, (200, 40, 30)), (4, 0, (30, 180, 60)), (0, 4, (40, 70, 220)), (4, 4, (230, 210, 20)))


def texture_stage(scene, coord=0):
    """One TEV stage passing map 0's colour and alpha, read at texture coordinate coord."""
    scene.b(0x28, 64 | coord << 3)
    scene.b(0xC0, 1 << 19 | 0xFFF8)
    scene.b(0xC1, 1 << 19 | 0xFFC0)


def raster_stage(scene):
    scene.texture = None
    scene.b(0x28, 0)
    scene.b(0xC0, 1 << 19 | 0xFFFA)
    scene.b(0xC1, 1 << 19 | 0xFFD0)


def copy_quads(scene, dst):
    """Four 4x4 colours drawn into an RGB8 EFB (alpha reads 255) and copied as an 8x8 RGBA8 texture to dst."""
    raster_stage(scene)
    scene.b(0x43, 0)
    for qx, qy, rgb in QUADS:
        scene.draw((*rgb, 255), (qx, qy, 4, 4))
    copied = scene.copy((0, 0, 8, 8), dst=dst, ctl=RGBA8_COPY, stride=4)
    copied[..., 3] = 255
    return rgba8_tiles(copied)


def sample(scene, addr, size, rect, memory):
    """Draw rect sampling the size (w, h) RGBA8 texture whose bytes memory holds at addr."""
    scene.texgens(3)
    scene.map_rect(rect)
    texture_stage(scene)
    scene.bind_texture(rgba8_texels(memory, *size), addr, raw=memory)
    scene.draw((255, 255, 255, 255), rect)


def efb_tile(scene):
    """A copy the game partly overwrites (one 32-byte tile) is read back from memory holding both; a second copy read
    at another size is read as its tiles in memory, not as the copied picture."""
    tiles = copy_quads(scene, 0x8000)
    patch = bytes((250 - 3 * i) & 255 for i in range(32))
    scene.blobs.append((0x8020, patch, len(scene.fifo)))
    blank = bytes(len(tiles))
    sample(scene, 0x8000, (8, 8), (64, 64, 256, 256), efb_writeback(blank[:32] + patch + blank[64:], blank, tiles))
    second = copy_quads(scene, 0xC000)
    sample(scene, 0xC000, (4, 8), (352, 64, 128, 256), efb_writeback(blank, blank, second)[:128])


def early_z(scene):
    """Early Z (BP 0x43 bit 6, left) writes depth for fragments the alpha test discards, late Z (right) does not: the
    yellow quad behind shows through the discarded cells only on the right."""
    scene.x(0x1024, *floats(.5, -.5))
    scene.b(0x51, 0xFFFFFF)
    scene.b(0x40, 1 | 1 << 1 | 1 << 4)
    checker = np.array([[(60 + 50 * x, 200 - 40 * y, 90 + 30 * (x ^ y), 255 * ((x + y) % 2 == 0))
                         for x in range(4)] for y in range(4)], dtype=np.uint8)
    scene.texgens(3)
    scene.bind_texture(checker)
    texture_stage(scene)
    scene.b(0xF3, 128 | 4 << 16 | 7 << 19)
    for early, rect in ((64, (0, 0, 320, H)), (0, (320, 0, 320, H))):
        scene.b(0x43, 1 | early)
        scene.map_rect(rect)
        scene.draw((255, 255, 255, 255), rect, zpos=-.5)
    raster_stage(scene)
    scene.b(0xF3, 63 << 16)
    scene.draw((240, 200, 40, 255), zpos=.5)


def dst_alpha(scene):
    """An RGB8 EFB (BP 0x43 = 0) reads destination alpha as 1 although the cleared alpha is 0x40: 1 - dst alpha fades
    keep the destination, dst alpha ones the source. Then RGBA6 with BP 0x42's constant alpha written while colour
    blends with the TEV's alpha, shown by a draw scaled by that destination alpha."""
    scene.b(0x4F, 0x40 << 8 | 20)
    scene.b(0x50, 90 << 8 | 160)
    scene.b(0x43, 0)
    scene.draw((70, 120, 30, 255))
    scene.b(0x41, 1 | 24 | 7 << 8 | 6 << 5)
    scene.draw((230, 40, 60, 255), (0, 0, 320, 240))
    scene.b(0x41, 1 | 24 | 6 << 8 | 7 << 5)
    scene.draw((230, 40, 60, 255), (0, 240, 320, 240))
    scene.b(0x43, 1)
    scene.b(0x42, 1 << 8 | 0x9C)
    scene.b(0x41, 1 | 24 | 4 << 8 | 5 << 5)
    scene.draw((200, 100, 50, 77), (320, 0, 320, H))
    scene.b(0x42, 0)
    scene.b(0x41, 1 | 8 | 6 << 8)
    scene.draw((255, 255, 255, 255), (480, 120, 160, 240))


def strip_scissor(scene):
    """A triangle strip and a fan under a scissor box with a non-default offset (BP 0x59, the viewport moved with it),
    the fan sampled at texture coordinate 1 whose setup-unit size (BP 0x32/0x33) doubles it; coordinate 0's differs."""
    ox, oy = 300, 320
    scene.b(0x59, ox // 2 | (oy // 2) << 10)
    scene.x(0x101D, *floats(ox + 320, oy + 240))
    scene.b(0x20, (ox + 64) << 12 | (oy + 48))
    scene.b(0x21, (ox + 575) << 12 | (oy + 431))
    scene.draw((60, 140, 220, 255), prim=0x98)
    image = np.array([[(30 + 60 * x, 20 + 70 * y, 200 - 40 * x, 255) for x in range(4)] for y in range(4)], dtype=np.uint8)
    scene.bind_texture(image)
    scene.b(0x30, 1)
    scene.b(0x31, 1)
    scene.b(0x32, 7)
    scene.b(0x33, 7)
    rect = (32, 16, 384, 256)
    scene.texgens(3, 6)
    scene.map_rect(rect, index=6)
    texture_stage(scene, coord=1)
    scene.draw((255, 255, 255, 255), rect, prim=0xA0)


PLAYER_SCENES = {"efb_tile": efb_tile, "early_z": early_z, "dst_alpha": dst_alpha, "strip_scissor": strip_scissor}
