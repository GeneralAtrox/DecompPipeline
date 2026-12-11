"""Run synthetic GBA LCD packs and hardware vectors through the MSVC runtime.

Nearest existing: test_gc_gpu_oracle.py - compares GX polygon replays instead of GBA scanlines.
"""
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "targets" / "gba_arm7" / "port" / "tools"
sys.path.insert(0, str(TOOLS))
from gba_gpu_oracle import RUNTIME, build, compile_c, replay, write_pack  # noqa: E402
from gba_ppu_ref import HEIGHT, WIDTH, render  # noqa: E402


def put(memory, offset, *words):
    struct.pack_into(f"<{len(words)}H", memory, offset, *words)


def scene(mode):
    io, vram, pram, oam = map(bytearray, (0x56, 0x18000, 1024, 1024))
    colors = [0x4210, 0x001F, 0x03E0, 0x7C00, 0x03FF, 0x7FE0]
    put(pram, 0, *colors)
    put(pram, 512, *colors)
    oam[1::8] = bytes([2]) * 128
    put(io, 0x20, 256, 0, 0, 256)
    put(io, 0x30, 256, 0, 0, 256)
    if mode <= 2:
        # Checkerboard, transparent pixels, palette banks and map flip bits.
        vram[32:64] = bytes([0x01, 0x21, 0x12, 0x10] * 8)
        vram[0x4040:0x4080] = bytes([0, 3, 3, 4, 4, 3, 3, 0] * 8)
        vram[0x8040:0x8080] = bytes([2, 2, 2, 0, 5, 5, 5, 0] * 8)
        put(pram, 32, *colors[::-1])
        put(io, 0x8, 0x0901, 0x0A87, 0x2BC8, 0x0C4A)
        for n in range(1024):
            put(vram, 0x4800 + n * 2, 1 | ((n & 3) << 10) | ((n & 1) << 12))
            put(vram, 0x5000 + n * 2, 1 | (n % 2 << 10))
        for m in (0x5800, 0x6000):
            vram[m:m + 1024] = bytes([1, 1, 0, 1] * 256)
        put(io, 0x4C, 0x1122)
    if mode in (0, 1):
        # Normal semitransparent OBJ, double-size affine OBJ and OBJ window.
        put(io, 0, mode | (0xf741 if mode == 1 else 0xf740))
        put(oam, 0, 0x140A, 8 | 0x4000 | 0x1000, 8)
        put(oam, 8, 0x2328, 56 | 0x4000 | (1 << 9), 12)
        put(oam, 16, 0x0828, 52 | 0x4000, 8)
        for n, m in enumerate((180, 250, (-200) & 65535, 240)):
            put(oam, 32 + 6 + n * 8, m)
        vram[0x10100:0x10180] = bytes([0x50, 0x53, 0x35, 0x55] * 32)
        vram[0x10180:0x10280] = bytes([3, 0, 1, 0, 3, 2, 1, 3] * 32)
        put(io, 0x40, (10 << 8) | 125, (200 << 8) | 4, (5 << 8) | 28, (20 << 8) | 70)
        put(io, 0x48, 0x1123, 0x3702)
        put(io, 0x50, 0x2251, 0x0808, 9)
    elif mode == 2:
        put(io, 0, 0x0C02)
        put(io, 0x20, 0x00D0, 0x00A0, 0x0020, 0x0120)
        put(io, 0x30, 0x00E0, 0x000B, 0xFFE0, 0x00F0)
        put(io, 0x50, 0x0084, 0, 13)
    elif mode in (3, 5):
        put(io, 0, 0x0403 if mode == 3 else 0x0415)
        w, h, base = (WIDTH, HEIGHT, 0) if mode == 3 else (160, 128, 0xA000)
        pixels = np.frombuffer(vram, dtype="<u2", count=w * h, offset=base).reshape(h, w)
        x, y = np.meshgrid(np.arange(w), np.arange(h))
        pixels[:] = (x % 32) | ((y % 32) << 5) | (((x + y) % 32) << 10)
        put(io, 0x50, 0x00C4 if mode == 5 else 0, 0, 11)
    else:
        put(io, 0, 0x1414)
        x, y = np.meshgrid(np.arange(WIDTH), np.arange(HEIGHT))
        vram[0xA000:0xA000 + WIDTH * HEIGHT] = ((x + y) % 6).astype(np.uint8).tobytes()
        put(oam, 0, 10, 10 | 0x4000, 0x0600)
        vram[0x14000:0x14440] = bytes([0x33] * 0x440)

    banks = (vram, pram, oam)
    for y in range(HEIGHT):
        regs = io.copy()
        if mode <= 1:
            put(regs, 0x10, 250 + y // 8, y // 20, 7 + y // 4, 0)
        if mode == 2:
            grouped = y - y % 3
            origins = (-1024 + grouped * 160, grouped * 288, -1000 + grouped * 11, grouped * 240)
        else:
            origins = (0, y * 256, 0, y * 256)
        if y == 100 and mode == 1:
            put(regs, 0, 0x0080)
        yield regs, origins, banks


@unittest.skipUnless(sys.platform == "win32", "requires MSVC")
class GbaReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory(prefix="gba-oracle-")
        cls.addClassCleanup(directory.cleanup)
        cls.out = Path(directory.name)
        cls.exe = build(cls.out / "replay" / "gba_gpu_replay.exe", plants=True)
        cls.packs = [write_pack(cls.out / f"mode{mode}.bin", scene(mode)) for mode in range(6)]

    def test_modes_match_exactly(self):
        for mode, pack in enumerate(self.packs):
            with self.subTest(mode=mode):
                result = replay(self.exe, pack, self.out / f"mode{mode}.rgba")
                self.assertTrue(result["pass"], result)
                self.assertEqual(result["failures"], 0)
                self.assertEqual(result["max_delta"], 0)
        m1 = render(self.packs[1])
        m3 = render(self.packs[3])
        m5 = render(self.packs[5])
        np.testing.assert_array_equal(m1[100], np.full((WIDTH, 4), 255, dtype=np.uint8))
        np.testing.assert_array_equal(m3[9, 7], [57, 74, 132, 255])
        np.testing.assert_array_equal(m5[159, 239], [132, 132, 132, 255])

    def test_window_and_color_effect_plants(self):
        for plant in ("window", "effects"):
            with self.subTest(plant=plant):
                heatmap = self.out / f"{plant}.png"
                result = replay(self.exe, self.packs[0], self.out / f"{plant}.rgba", plant=plant, heatmap=heatmap)
                self.assertFalse(result["pass"], result)
                self.assertGreater(result["failures"], 10)
                self.assertGreater(result["max_delta"], 20)
                self.assertTrue(heatmap.is_file())
                self.assertIn(result["first_failure"]["scanline"], range(HEIGHT))

    def test_truncated_pack_is_refused(self):
        path = self.out / "truncated.bin"
        path.write_bytes(self.packs[0].read_bytes()[:-1])
        result = subprocess.run([str(self.exe), str(path), str(self.out / "truncated.rgba")],
                                capture_output=True, timeout=10)
        self.assertNotEqual(result.returncode, 0)
        with self.assertRaises(ValueError):
            render(path)

    def test_strict_runtime_build_and_hardware_vectors(self):
        compile_c(self.out / "objects", "gba_objects",
                  sorted(path for path in RUNTIME.glob("*.c") if path.stem != "gba_gpu_replay"))
        files = ("gba_mem.c", "gba_io.c", "gba_apu.c", "gba_bios.c", "gba_ppu.c", "gba_fcap.c")
        exe = compile_c(self.out / "runtime", "gba_runtime_check",
                        [TOOLS / "gba_runtime_check.c", *(RUNTIME / f for f in files)], link=True)
        capture = self.out / "gba_scanlines.bin"
        subprocess.run([str(exe), str(capture)], check=True, timeout=10)
        result = replay(self.exe, capture, self.out / "capture.rgba")
        self.assertTrue(result["pass"], result)
        image = render(capture)
        np.testing.assert_array_equal(image[0, 0], [255, 0, 0, 255])
        np.testing.assert_array_equal(image[1, 0], [0, 0, 255, 255])
