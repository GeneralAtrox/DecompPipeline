"""Focused Kamui 1 autobinding and Dreamcast boot retry checks."""
import json
from pathlib import Path
import struct
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT), str(ROOT / "tools/AutoOnboard"), str(ROOT / "port/tools")]

import libkamui
import onboard_dc_rejudge as retry
import sdk_auto
from core import kill_limit


class Image:
    def __init__(self):
        self.base = 0x8C010000
        self.data = bytearray(0x200)
        self.table = 0x8C080000
        self.names = {"kmGetCurrentVertexOffset": self.base, "kmChangeVertexOffset": self.base + 0x20,
                      "kmSetSystemConfiguration": self.base + 0x60,
                      "kmFlipFrameBuffer": self.base + 0xA0, "kmRender": self.base + 0xB0}
        struct.pack_into("<5H", self.data, 0, 0xD303, 0x4408, 0x6543, 0x6032, 0x024E)
        struct.pack_into("<H", self.data, 0x20, 0xD303)
        struct.pack_into("<3H", self.data, 0x60, 0xDB03, 0xD510, 0x2B82)
        for pool in (0x10, 0x30, 0x70):
            struct.pack_into("<I", self.data, pool, self.table)

    def in_image(self, addr, size=2):
        return self.base <= addr and addr + size <= self.base + len(self.data)

    def u16(self, addr):
        return struct.unpack_from("<H", self.data, addr - self.base)[0]

    def u32(self, addr):
        return struct.unpack_from("<I", self.data, addr - self.base)[0]


class Kamui(unittest.TestCase):
    def test_relocates_and_auto_loads_scene(self):
        img = Image()
        rows = {f"{addr:08x}": {"proto": f"u32 {name}(void)"} for name, addr in img.names.items()}
        with tempfile.TemporaryDirectory() as tmp:
            game = Path(tmp) / "game.json"
            game.write_text('{"sdk": []}', encoding="utf-8")
            state = Path(tmp) / "state"
            state.mkdir()
            (state / "function_bodies.txt").write_text("8c010060 8c010060 8c010066\n", encoding="utf-8")
            with patch.object(libkamui.xmatch, "Image", return_value=img), \
                 patch.object(libkamui.libmatch, "registry", return_value=rows):
                self.assertIn("8c080000", libkamui.configure(tmp, game))
                self.assertIsNone(libkamui.configure(tmp, game))
            cfg = json.loads(game.read_text(encoding="utf-8"))
        self.assertEqual(cfg["kamui1"], {"list_word": "8c080000"})
        self.assertEqual(cfg["sdk"], [])
        added = sdk_auto.extend(cfg, set(img.names) | {"kmSetVertex"}, set(), log=lambda _: None)
        self.assertEqual(set(added), {"kamui1_scene", "kamui1_state"})

    def test_refuses_unproven_state_and_missing_setup(self):
        img = Image()
        struct.pack_into("<H", img.data, 0x64, 0x2C82)
        self.assertIsNone(libkamui.list_word(img, img.names, {"8c010060": [(0x8C010060, 0x8C010066)]}))
        cfg = {"sdk": [], "kamui1": {"list_word": "8c080000"}}
        self.assertEqual(sdk_auto.extend(cfg, {"kmFlipFrameBuffer", "kmSetVertex"}, set(), log=lambda _: None), [])


class Retry(unittest.TestCase):
    def test_pace_and_wall_deadline(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / "project.json").write_text('{"ghidra_timeout_s": 1260}', encoding="utf-8")
            ctx = SimpleNamespace(tool=ROOT, project=ws)
            addrs = ["8c010000"]
            with patch.object(retry, "retry_pace", return_value=0.6), patch.object(kill_limit, "tree_cpu", return_value=1):
                self.assertEqual(retry.fitting_retries(ctx, ws, addrs, 1500, 1900), [])
                self.assertEqual(retry.fitting_retries(ctx, ws, addrs, 1500, 2000), addrs)
                self.assertEqual(retry.fitting_retries(ctx, ws, addrs, 1000, 2200), [])
            self.assertIn("needs ~2000 s, 1900 s available", retry.S.log_path(ctx, "boot").read_text("utf-8"))

    def test_boot_leaves_deferred_retry_unstarted(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / "project.json").write_text('{"ghidra_timeout_s": 1260}', encoding="utf-8")
            ctx = SimpleNamespace(tool=ROOT, project=ws)
            addrs = ["8c010000"]
            with (
                patch.object(retry, "has_ghidra", return_value=True),
                patch.object(retry, "bound", return_value=1960),
                patch.object(retry, "wanting", return_value=([], addrs, addrs)),
                patch.object(retry, "retry_pace", return_value=0.6),
                patch.object(kill_limit, "tree_cpu", return_value=1),
                patch.object(retry.S, "run_tool") as run,
            ):
                self.assertIsNone(retry.prepare_new(ctx, ws))
                run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
