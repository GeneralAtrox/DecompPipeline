"""Render recorded GBA scanlines using NumPy layer masks and integer RGB555 math.

Nearest existing: gc_gx_reference.py - models a 3D GX pipeline instead of the GBA LCD.
"""
from dataclasses import dataclass
from pathlib import Path
import struct

import numpy as np

WIDTH, HEIGHT = 240, 160
LCD_BYTES = 0x56
MAGIC = b"GBAP\x01\x00\x00\x00"
BANK_SIZES = (0x18000, 1024, 1024)
X = np.arange(WIDTH, dtype=np.int32)
ABSENT = -1
BACKDROP = 5


def half(data, off):
    return int.from_bytes(data[off:off + 2], "little")


def signed(value, bits):
    sign = 1 << (bits - 1)
    return ((value & (2 * sign - 1)) ^ sign) - sign


@dataclass(frozen=True)
class Scanline:
    io: bytes
    origins: tuple
    vram: bytes
    pram: bytes
    oam: bytes

    def lcd(self, off):
        return half(self.io, off)


def unpack(path):
    data = memoryview(Path(path).read_bytes())
    if data[:8] != MAGIC:
        raise ValueError("invalid GBAP header")
    pos, banks = 8, [None] * 3
    for y in range(HEIGHT):
        end = pos + 1 + LCD_BYTES + 16
        if end > len(data):
            raise ValueError(f"missing scanline {y}")
        flags = data[pos]
        if flags > 7 or (y == 0 and flags != 7):
            raise ValueError(f"invalid scanline bank flags at {y}")
        regs = bytes(data[pos + 1:pos + 1 + LCD_BYTES])
        origins = struct.unpack_from("<4i", data, pos + 1 + LCD_BYTES)
        pos = end
        for i, size in enumerate(BANK_SIZES):
            if flags & (1 << i):
                if pos + size > len(data):
                    raise ValueError(f"truncated bank {i} at scanline {y}")
                banks[i] = bytes(data[pos:pos + size])
                pos += size
        yield Scanline(regs, origins, *banks)
    if pos != len(data):
        raise ValueError("trailing bytes in GBAP")


def packed_tile(vram, base, x, y, depth):
    if depth == 8:
        return vram[base + 8 * y + x]
    return (vram[base + 4 * y + x // 2] >> (4 * (x % 2))) & 15


def regular(line, bg, ctrl, x, y, vram, palette):
    wide, tall = bool(ctrl & 0x4000), bool(ctrl & 0x8000)
    depth = 8 if ctrl & 128 else 4
    x = (x + line.lcd(0x10 + 4 * bg)) % (512 if wide else 256)
    y = (y + line.lcd(0x12 + 4 * bg)) % (512 if tall else 256)
    cell_x, cell_y = x // 8, y // 8
    screen = (ctrl >> 8 & 31) + cell_x // 32 + cell_y // 32 * (2 if wide else 1)
    offset = (screen * 1024 + (cell_y % 32) * 32 + cell_x % 32) % 32768
    entry = vram[:65536].view("<u2")[offset].astype(np.int32)
    tx = np.where(entry & 0x400, 7 - x % 8, x % 8)
    ty = np.where(entry & 0x800, 7 - y % 8, y % 8)
    addr = (ctrl >> 2 & 3) * 16384 + (entry % 1024) * (8 * depth)
    index = packed_tile(vram, addr % 65536, tx, ty, depth)
    bank = (entry >> 12) * 16 if depth == 4 else 0
    return np.where((addr < 65536) & (index != 0), palette[bank + index], ABSENT)


def rotated(line, bg, ctrl, mode, dc, x, vram, palette):
    reg = 0x20 + (bg - 2) * 16
    bx, by = line.origins[(bg - 2) * 2:(bg - 1) * 2]
    u = signed(bx + signed(line.lcd(reg), 16) * x, 28) // 256
    v = signed(by + signed(line.lcd(reg + 4), 16) * x, 28) // 256
    if mode < 3:
        edge = 128 << (ctrl >> 14)
        valid = (u >= 0) & (v >= 0) & (u < edge) & (v < edge)
        u, v = u % edge, v % edge
        screen = (ctrl >> 8 & 31) * 2048
        tile = vram[(screen + v // 8 * (edge // 8) + u // 8) % 65536].astype(np.int32)
        index = vram[(ctrl >> 2 & 3) * 16384 + tile * 64 + (v % 8) * 8 + u % 8]
        return np.where((valid | bool(ctrl & 0x2000)) & (index != 0), palette[index], ABSENT)
    w, h = (160, 128) if mode == 5 else (WIDTH, HEIGHT)
    visible = (u >= 0) & (v >= 0) & (u < w) & (v < h)
    page = 0xA000 if dc & 16 and mode in (4, 5) else 0
    index = np.clip(v, 0, h - 1) * w + np.clip(u, 0, w - 1)
    if mode == 4:
        entry = vram[page + index]
        return np.where(visible & (entry > 0), palette[entry], ABSENT)
    return np.where(visible, vram[page:].view("<u2")[index].astype(np.int32) & 0x7fff, ABSENT)


SHAPES = (
    ((8, 8), (16, 16), (32, 32), (64, 64)),
    ((16, 8), (32, 8), (32, 16), (64, 32)),
    ((8, 16), (8, 32), (16, 32), (32, 64)),
)


def objects(line, y, dc, vram, palette):
    color = np.full(WIDTH, ABSENT)
    priority = np.zeros(WIDTH, dtype=np.int32)
    semi = np.zeros(WIDTH, dtype=bool)
    objwin = np.zeros(WIDTH, dtype=bool)
    attr = np.frombuffer(line.oam, dtype="<u2").reshape((128, 4))
    clocks = 954 if dc & 32 else 1210
    for a, b, c, _ in attr.tolist():
        affine, double = bool(a & 256), bool(a & 512)
        kind, shape = a >> 10 & 3, a >> 14
        if kind == 3 or shape == 3 or (double and not affine):
            continue
        w, h = SHAPES[shape][b >> 14]
        dw, dh = (w * 2, h * 2) if double else (w, h)
        dy = (y - a) % 256
        if dy >= dh:
            continue
        setup, rate = (10, 2) if affine else (0, 1)
        stop = min(dw, (clocks - setup) // rate)
        clocks -= setup + dw * rate
        x_left = signed(b & 511, 9)
        visible = X[(X >= x_left) & (X < x_left + stop)]
        dx = visible - x_left
        if a & 0x1000:
            my, mx = (line.io[0x4D] >> 4) + 1, (line.io[0x4D] & 15) + 1
            dy = max(dy - y % my, 0)
            dx = np.maximum(dx - visible % mx, 0)
        if affine:
            k = (b >> 9 & 31) * 4
            pa, pb, pc, pd = attr[k:k + 4, 3].view("<i2").astype(np.int32)
            ox, oy = dx - dw // 2, dy - dh // 2
            tx = (pa * ox + pb * oy) // 256 + w // 2
            ty = (pc * ox + pd * oy) // 256 + h // 2
        else:
            tx = w - 1 - dx if b & 4096 else dx
            ty = np.full(dx.shape, h - 1 - dy if b & 8192 else dy)
        depth = 8 if a & 8192 else 4
        tile_size = depth // 4
        start_tile = c & 1023
        if depth == 8 and not dc & 64:
            start_tile &= ~1
        pitch = w // 8 * tile_size if dc & 64 else 32
        tile = (start_tile + ty // 8 * pitch + tx // 8 * tile_size) % 1024
        obj_vram = vram[0x10000:]
        byte = (tile * 32 + ty % 8 * depth + tx % 8 * depth // 8) % len(obj_vram)
        if depth == 8:
            index = obj_vram[byte]
        else:
            # For packed tiles the column byte is floor(x / 2).
            index = (obj_vram[byte] >> (tx % 2 * 4)) & 15
        valid = (index > 0) & (tx >= 0) & (tx < w) & (ty >= 0) & (ty < h)
        if dc & 7 >= 3:
            valid &= tile >= 512
        if kind == 2:
            objwin[visible[valid]] = True
        else:
            keep = valid & (color[visible] == ABSENT)
            targets = visible[keep]
            bank = 0 if depth == 8 else (c >> 12) * 16
            color[targets] = palette[256 + bank + index[keep].astype(np.int32)]
            priority[targets] = ((c >> 10) & 3) * 8
            semi[targets] = kind == 1
        if clocks <= 0:
            break
    return color, priority, semi, objwin


def in_window(value, span):
    left, right = span >> 8, span & 255
    return ((value >= left) & (value < right)) if left <= right else ((value >= left) | (value < right))


def windows(line, dc, y, sprite):
    if not dc & 0xE000:
        return np.full(WIDTH, 63)
    mask = np.full(WIDTH, line.io[0x4A])
    if dc & 0x8000:
        mask[sprite] = line.io[0x4B]
    for n in (1, 0):
        if dc & (0x2000 << n) and in_window(y, line.lcd(0x44 + 2*n)):
            mask[in_window(X, line.lcd(0x40 + 2*n))] = line.io[0x48 + n]
    return mask


def color_effect(line, layers, rgb, semi, mask):
    control = line.lcd(0x50)
    effect = control >> 6 & 3
    top, lower = layers
    targets = (control >> top) & 1 != 0
    allowed = (mask & 32) != 0
    second = ((control >> (8 + lower)) & 1 != 0) & (lower != 6)
    mix = second & (semi | (allowed & targets & (effect == 1)))
    eva, evb, fade = (min(line.io[i] & 31, 16) for i in (0x52, 0x53, 0x54))
    shifts = np.array([0, 5, 10])
    a, b = (((color[:, None] >> shifts) & 31) for color in rgb)
    lit = a.copy()
    if effect == 2:
        lit += (31 - a) * fade // 16
    elif effect == 3:
        lit -= a * fade // 16
    a = np.where((allowed & targets)[:, None], lit, a)
    # The alpha path takes the original top color, even in brightness modes.
    a = np.where(mix[:, None], np.minimum(31, (((rgb[0][:, None] >> shifts) & 31)*eva + b*evb)//16), a)
    return np.column_stack(((a * 8 + a // 4).astype(np.uint8), np.full(WIDTH, 255, dtype=np.uint8)))


def scanline(line, y):
    dc = line.lcd(0)
    if dc & 128:
        return np.full((WIDTH, 4), 255, dtype=np.uint8)
    mode = dc & 7
    vram = np.frombuffer(line.vram, dtype=np.uint8)
    palette = np.frombuffer(line.pram, dtype="<u2").astype(np.int32) & 0x7fff
    colors = np.full((7, WIDTH), ABSENT, dtype=np.int32)
    order = np.full_like(colors, 65)
    semi = objwin = np.zeros(WIDTH, dtype=bool)
    if dc & 4096:
        colors[4], order[4], semi, objwin = objects(line, y, dc, vram, palette)
    mask = windows(line, dc, y, objwin)
    for bg in ((0, 1, 2, 3), (0, 1, 2), (2, 3), (2,), (2,), (2,), (), ())[mode]:
        if not dc & (256 << bg):
            continue
        ctrl = line.lcd(8 + 2 * bg)
        mx, my = (line.io[0x4C] & 15) + 1, (line.io[0x4C] >> 4) + 1
        cols, row = (X - X % mx, y - y % my) if ctrl & 64 else (X, y)
        if mode == 0 or (mode == 1 and bg in (0, 1)):
            colors[bg] = regular(line, bg, ctrl, cols, row, vram, palette)
        else:
            colors[bg] = rotated(line, bg, ctrl, mode, dc, cols, vram, palette)
        order[bg] = 8 * (ctrl & 3) + bg + 1
    for layer in range(5):
        order[layer, (mask & (1 << layer) == 0) | (colors[layer] == ABSENT)] = 65
    colors[BACKDROP] = palette[0]
    order[BACKDROP] = 32
    order[6] = 33
    layers = np.argsort(order, axis=0)[:2]
    rgb = np.take_along_axis(colors, layers, axis=0)
    return color_effect(line, layers, rgb, semi & (layers[0] == 4), mask)


def render(path):
    return np.stack([scanline(row, y) for y, row in enumerate(unpack(path))])
