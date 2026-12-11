"""Compare GameCube WARP replay to a NumPy reference and exercise planted GX faults.

Nearest existing: test_gpu_oracle_plants.py - covers generic replay records without the GX renderer.
"""
import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "targets" / "gamecube_ppc" / "port" / "tools")]
from gc_gpu_oracle import SCENES, bp, build, cp, export_dff, import_dff, write_pack, xf  # noqa: E402
from gc_dolphin_ref import dolphin_ref, find_dolphin  # noqa: E402
from gc_gpu_scenes import Scene, make_scene  # noqa: E402
from gc_gx_reference import tev_combine  # noqa: E402
import gpu_bisect  # noqa: E402
import gpu_compare  # noqa: E402
import gpu_oracle  # noqa: E402
import gpu_schema  # noqa: E402


def dolphin_file(path, frames):
    """A DFF v6 with actual frame tables, one CP register block, and timed writes."""
    raw = bytearray(128 + len(frames) * 64)
    cp_offset = len(raw)
    raw += struct.pack("<256I", *([0] * 0x50 + [0x2A00] + [0] * (255 - 0x50)))
    for i, scene in enumerate(frames):
        fifo_at = len(raw)
        raw += scene.fifo
        mem_at = len(raw)
        raw += bytes(24 * len(scene.blobs))
        for j, (addr, contents, pos) in enumerate(scene.blobs):
            struct.pack_into("<IIQIB3x", raw, mem_at + j * 24, pos, addr, len(raw), len(contents), 4)
            raw += contents
        struct.pack_into("<QIIIQI", raw, 128 + i * 64, fifo_at, len(scene.fifo), 0, 0, mem_at, len(scene.blobs))
    struct.pack_into("<III" + "QI" * 5 + "IQIII8s24x", raw, 0,
                     0x0D01F1F0, 6, 1, 0, 0, cp_offset, 256, 0, 0, 0, 0,
                     128, len(frames), 0, 0, 0, 0x01800000, 0, b"G2TEST")
    path.write_bytes(raw)


@unittest.skipUnless(sys.platform == "win32", "WARP requires Windows")
class GameCubeReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory(prefix="gc-oracle-")
        cls.addClassCleanup(folder.cleanup)
        cls.root = Path(folder.name)
        cls.exe = build(cls.root / "bin" / "gc_gpu_replay.exe", plants=True)
        cls.scenes = {}
        for name in SCENES:
            pack, ref = cls.root / name / "pack", cls.root / name / "ref"
            scene = make_scene(name)
            scene.save(pack, ref, name)
            cls.scenes[name] = pack, ref

    def compare(self, group, pack, ref):
        out = self.root / group
        args = gpu_oracle.parse(["replay", "--pack", str(pack), "--ref", str(ref), "--out", str(out),
                                 "--replay-exe", str(self.exe)])
        return gpu_oracle.replay(args)

    def test_warp_matches_reference_state_and_pixels(self):
        for name, (pack, ref) in self.scenes.items():
            with self.subTest(scene=name), patch.dict(os.environ, {"GC_REPLAY_PLANT": ""}):
                result = self.compare(f"candidate-{name}", pack, ref)
                self.assertTrue(result["pass"], result)
                self.assertTrue(all(image["max_delta"] == 0 for image in result["images"]), result)
                self.assertFalse(gpu_schema.json_file(Path(result["candidate"]) / "summary.json")["truncated"])

    def test_warp_plants_are_detected_in_pixels(self):
        for plant, name in enumerate(("logic", "cull", "lighting", "uv"), 1):
            with self.subTest(plant=name), patch.dict(os.environ, {"GC_REPLAY_PLANT": str(plant)}):
                result = self.compare(f"plant-{name}", *self.scenes[name])
                self.assertFalse(result["pass"], result)
                final = next(image for image in result["images"] if image["image"] == "final.png")
                self.assertTrue(final["failures"], result)
                self.assertGreater(final["max_delta"], 50)
                self.assertIn(result["first_failure"]["draw_index"], (1, 2))
                self.assertTrue((Path(result["repair_pack"]) / "diff_heatmap.png").is_file())

    def test_warp_player_bug_plants_are_detected(self):
        """Early Z aliased to late Z, a copy written over the game's tile, destination alpha read from an RGB8 EFB,
        coordinate 1 scaled by coordinate 0's setup-unit size, and the scissor offset ignored."""
        for plant, name in ((5, "early_z"), (6, "efb_tile"), (7, "dst_alpha"), (8, "strip_scissor"), (9, "strip_scissor")):
            with self.subTest(plant=plant, scene=name), patch.dict(os.environ, {"GC_REPLAY_PLANT": str(plant)}):
                result = self.compare(f"plant-{plant}-{name}", *self.scenes[name])
                self.assertFalse(result["pass"], result)
                final = next(image for image in result["images"] if image["image"] == "final.png")
                self.assertTrue(final["failures"], result)
                self.assertGreater(final["max_delta"], 50)

    def test_nested_display_list_draw_cutoffs(self):
        pack, _ = self.scenes["logic"]
        for cutoff, color in ((0, (0, 0, 0, 255)), (1, (0x53, 0xA1, 0x29, 255)), (2, (249, 253, 248, 255))):
            with self.subTest(cutoff=cutoff):
                out = self.root / f"cutoff-{cutoff}"
                gpu_bisect.run_replay(self.exe, pack, out, cutoff)
                rows = gpu_schema.load_frame(out / "frame.jsonl")
                self.assertEqual(sum(row["k"] == "draw" for row in rows), cutoff)
                image = gpu_compare.load(out / "final.png")
                self.assertTrue(np.all(image == color), image[0, 0])

    def test_dff_import_warmup_and_native_pack_roundtrip(self):
        source = self.root / "capture.dff"
        dolphin_file(source, [make_scene("uv"), make_scene("logic")])
        imported = import_dff(source, self.root / "dff-pack", frame=1)
        manifest = gpu_schema.load_pack(imported)
        self.assertEqual((manifest["game"], manifest["frame"]), ("G2TEST", 1))
        self.assertEqual(len(manifest["blobs"]), 2)
        self.assertTrue(all(b["fifo_offset"] >= manifest["capture_offset"] for b in manifest["blobs"]))
        native = self.root / "native-pack"
        source_output = self.root / "native-source"
        with patch.dict(os.environ, {"GC_WRITE_GPUPACK": str(native), "GC_GPUPACK_FRAME": "2"}):
            gpu_bisect.run_replay(self.exe, imported, source_output)
        native_manifest = gpu_schema.load_pack(native)
        self.assertEqual(native_manifest["frame"], 2)
        addresses = [blob["addr"] for blob in native_manifest["blobs"]]
        self.assertEqual(addresses.count("0x00001000"), 2)
        for address in ("0x10000000", "0x10000001", "0x10000002", "0x10000003"):
            self.assertIn(address, addresses)
        self.assertEqual(gpu_schema.load_frame(source_output / "frame.jsonl")[0]["k"], "draw")
        result = self.compare("native-replay", native, source_output)
        self.assertTrue(result["pass"], result)
        np.testing.assert_array_equal(gpu_compare.load(source_output / "final.png"),
                                      gpu_compare.load(self.scenes["logic"][1] / "final.png"))

    def test_dff_export_flattens_lists_and_preserves_timed_updates(self):
        pack, ref = self.scenes["logic"]
        dff = export_dff(pack, self.root / "exported.dff")
        imported = import_dff(dff, self.root / "exported-pack")
        manifest = gpu_schema.load_pack(imported)
        self.assertEqual(manifest["game"], "syntheti")
        self.assertEqual([b["addr"] for b in manifest["blobs"]],
                         ["0x10000000", "0x00001000", "0x00001000"])
        self.assertLess(manifest["blobs"][1]["fifo_offset"], manifest["blobs"][2]["fifo_offset"])
        result = self.compare("export-replay", imported, ref)
        self.assertTrue(result["pass"], result)

    def test_dff_export_keeps_warmup_and_target_frame(self):
        dff = self.root / "flagship.dff"
        dolphin_file(dff, [make_scene("uv"), make_scene("logic")])
        original = import_dff(dff, self.root / "original-split", frame=1)
        exported = export_dff(original, self.root / "exported-split.dff")
        restored = import_dff(exported, self.root / "roundtrip-split", frame=1)
        manifest = gpu_schema.load_pack(restored)
        self.assertEqual(manifest["frame"], 1)
        self.assertTrue(all(b["fifo_offset"] >= manifest["capture_offset"]
                            for b in manifest["blobs"] if b["addr"] == "0x00001000"))
        baseline = self.root / "original-split-capture"
        gpu_bisect.run_replay(self.exe, original, baseline)
        self.assertTrue(self.compare("split-replay", restored, baseline)["pass"])

    def test_unhandled_gx_features_are_visible_in_draw_records(self):
        scene = Scene()
        scene.b(0, 1 << 16)
        scene.b(0x10, 1 << 9)
        scene.b(0xF5, 2 << 2)
        scene.draw((40, 99, 193, 255))
        scene.b(0x10, 0)
        scene.b(0xF5, 0)
        scene.draw((40, 99, 193, 255))
        scene.copy(present=True)
        pack = write_pack(self.root / "features", scene.fifo)
        out = self.root / "features-capture"
        gpu_bisect.run_replay(self.exe, pack, out)
        draws = [r for r in gpu_schema.load_frame(out / "frame.jsonl") if r["k"] == "draw"]
        self.assertEqual(draws[0]["gx_unhandled"], ["indirect TEV", "Z-texture"])
        self.assertNotIn("gx_unhandled", draws[1])
        self.assertNotEqual(draws[0]["prog_hash"], draws[1]["prog_hash"])

    def test_native_pack_captures_vertex_texture_and_tlut_pages(self):
        scene = Scene()
        scene.fifo += cp(0x50, 0x2C00) + cp(0xA0, 0x3000) + cp(0xB0, 12)
        scene.fifo += bp(0x28, 64) + bp(0x88, 8 << 20) + bp(0x94, 0x4000 >> 5)
        scene.fifo += bp(0xC0, 0x8FFF8) + bp(0xC1, 0x8FFC0)
        scene.fifo += bp(0x64, 0x5000 >> 5) + bp(0x65, 1 << 10)
        scene.fifo += b"\x80\0\x04"
        for i in range(4):
            scene.fifo += struct.pack(">B3f4B", i, 0, 0, 1, 255, 255, 255, 255)
        scene.copy(present=True)
        positions = struct.pack(">12f", -1, 1, 0, 1, 1, 0, 1, -1, 0, -1, -1, 0)
        palette = bytes((0, 0, 255, 120)) + bytes(28)
        source = write_pack(self.root / "indexed", scene.fifo,
                            [(0x3000, positions, 0), (0x4000, b"\x11" * 32, 0), (0x5000, palette, 0)])
        native = self.root / "indexed-native"
        capture = self.root / "indexed-source"
        with patch.dict(os.environ, {"GC_WRITE_GPUPACK": str(native), "GC_GPUPACK_FRAME": "1"}):
            gpu_bisect.run_replay(self.exe, source, capture)
        blobs = gpu_schema.load_pack(native)["blobs"]
        self.assertEqual({b["addr"] for b in blobs}, {"0x10000000", "0x00003000", "0x00004000", "0x00005000"})
        self.assertTrue(np.all(gpu_compare.load(capture / "final.png") == (120, 120, 120, 255)))
        result = self.compare("indexed-roundtrip", native, capture)
        self.assertTrue(result["pass"], result)

    def test_pack_rejects_bad_sha256(self):
        pack = write_pack(self.root / "corrupt", b"\0", [(0, b"abc", 0)])
        next((pack / "mem").iterdir()).write_bytes(b"xyz")
        with self.assertRaisesRegex(ValueError, "invalid GameCube pack"):
            gpu_bisect.run_replay(self.exe, pack, self.root / "corrupt-out")


class ReferenceTests(unittest.TestCase):
    def test_dolphin_unavailable_and_gui_only(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            gui = root / "Dolphin.exe"
            gui.touch()
            with patch("gc_dolphin_ref.subprocess.run") as run:
                result = dolphin_ref(root / "unused.dff", root / "out", configured=gui)
            self.assertEqual(result["status"], "unavailable")
            self.assertIn("no headless DolphinNoGUI sibling", result["reason"])
            run.assert_not_called()
            nogui = gui.with_name("DolphinNoGUI.exe")
            nogui.touch()
            self.assertEqual(find_dolphin(gui), (nogui, ""))

    def test_dff_export_splits_xf_bursts_and_reports_native_surfaces(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = write_pack(root / "pack", xf(0, list(range(19))), [(0x10000001, b"unused", 0)])
            notes = set()
            exported = export_dff(source, root / "split.dff", notes=notes)
            self.assertTrue(any("native EFB" in note for note in notes))
            data = exported.read_bytes()
            fifo_at, fifo_size = struct.unpack_from("<QI", data, 128)
            self.assertEqual(data[fifo_at:fifo_at + fifo_size], xf(0, list(range(16))) + xf(16, list(range(16, 19))))

    def test_tev_compare_and_subtract(self):
        clamp = 1 << 19
        np.testing.assert_array_equal(tev_combine(clamp | (3 << 16) | (1 << 20),
                                                  [2, 4, 0], [1, 5, 0], [10, 20, 30], [1, 2, 3]), [1, 2, 3])
        self.assertEqual(int(tev_combine(clamp | (1 << 18), 0, 80, 255, 100)), 20)
        self.assertEqual(int(tev_combine(clamp | (1 << 16), 0, 0, 0, 10)), 138)


if __name__ == "__main__":
    unittest.main()
