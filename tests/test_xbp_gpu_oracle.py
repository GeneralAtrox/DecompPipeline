"""The Xbox GPU oracle: xbp_gpu_replay.exe draws synthetic gpu_pack_v1 packs through the kit's D3D8 the same as the
clean-room NV2A reference (whole picture within 2 of 255), in under 200 ms, with valid frame records; --max-draw and a
pack written from a replay round-trip; each planted kit fault is caught; LIN_* texel addressing and a screen-space program under a quarter-screen viewport
match the reference exactly.

Nearest existing: tests/test_dc_gpu_oracle.py - the Dreamcast's PowerVR replay and reference, not D3D8.
"""

import json
import os
import shutil
import struct
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "targets/xbox_x86/port/tools"))
sys.path.insert(0, str(ROOT / "port/tools"))
import gpu_schema  # noqa: E402
from gpu_coverage import pipeline_states  # noqa: E402
import xbp_gpu_oracle as oracle  # noqa: E402
import xbp_gpu_ref as ref  # noqa: E402
import xbp_gpu_scenes as scenes  # noqa: E402

TOLERANCE = 2
FAULTS = {  # name: (file, original, planted, scene)
    "uv offset": ("xbp_d3d_draw.c", "memcpy(coords[k], v + off,", "memcpy(coords[k], v + off + 4u,", "tex_swizzled"),
    "wrong blend": ("xbp_d3d_gpu.c", "case 0x302: return D3D11_BLEND_SRC_ALPHA;", "case 0x302: return D3D11_BLEND_INV_SRC_ALPHA;", "blend"),
    "null blend factor": ("xbp_d3d_gpu.c", "blend_state(), factor,", "blend_state(), NULL,", "blend_constant"),
    "VP1.1 constant": ("xbp_d3d_vsh.c", "s32 ci = (s32)F(1, 13, 8) +", "s32 ci = (s32)F(1, 13, 8) + 1 +", "vp11"),
    "texture format": ("xbp_d3d_tex.c", "expand(v >> 11, 5) << 16 | expand(v >> 5 & 63u, 6) << 8 | expand(v & 31u, 5)",
                       "expand(v & 31u, 5) << 16 | expand(v >> 5 & 63u, 6) << 8 | expand(v >> 11, 5)", "tex_r565"),
}


def difference(a, b):
    return int(np.abs(a.astype(np.int32) - b.astype(np.int32)).max())


class XbpGpuOracle(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        work = ROOT / ".work" / "tmp"
        work.mkdir(parents=True, exist_ok=True)
        cls.tmp = tempfile.TemporaryDirectory(prefix="xbp_gpu_", dir=work)
        cls.dir = Path(cls.tmp.name)
        cls.exe = oracle.build(cls.dir / "base" / "xbp_gpu_replay.exe")
        cls.packs = {}
        for name, make in scenes.SCENES.items():
            calls, blobs = make()
            oracle.write_pack(cls.dir / "packs" / name, calls, blobs, scene=name)
            cls.packs[name] = cls.dir / "packs" / name

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def replay(self, scene, exe=None, max_draw=None, env=None, pack=None):
        out = Path(tempfile.mkdtemp(prefix=scene + "_", dir=self.dir))
        saved = dict(os.environ)
        os.environ.update(env or {})
        try:
            rc, err = oracle.replay(exe or self.exe, pack or self.packs[scene], out, max_draw)
        finally:
            os.environ.clear()
            os.environ.update(saved)
        self.assertEqual(rc, 0, err)
        return out, ref.read_png(out / "final.png")

    def test_two_texture_stages_and_nv2a_fog(self):
        calls, blobs = scenes.start()
        t0, t1 = scenes.TEX, scenes.TEX + 32
        for texture, data, color in ((t0, scenes.TEX_DATA, 0xFF204060),
                                     (t1, scenes.TEX_DATA + 32, 0xFF102030)):
            blobs[texture] = struct.pack("<6I", 0x00040001, data, 0, 0x00010621, 0, 0)
            blobs[data] = struct.pack("<I", color)
        stage = "D3DDevice_SetTextureStageState"
        calls += [("D3DDevice_SetTexture", [0, t0]), ("D3DDevice_SetTexture", [1, t1]),
                  (stage, [0, 12, 2]), (stage, [0, 14, 2]),
                  (stage, [1, 12, 7]), (stage, [1, 14, 1]), (stage, [1, 15, 2]),
                  (stage, [1, 16, 2]), (stage, [1, 18, 2]),
                  scenes.rs(0x300, 1), scenes.rs(0x33C, 0x204), scenes.rs(0x340, 0xA0),
                  scenes.rs(0x029C, 0x2601), scenes.rs(0x02A8, 0xFF4020E0),
                  scenes.rs(0x09C0, scenes.f32(1.0)), scenes.rs(0x09C4, scenes.f32(1.0)),
                  scenes.rs(0x02A4, 1)]

        def draw(x, address):
            raw = scenes.quad(x, 64, x + 64, 128, color=0x804080C0)
            data = b"".join(raw[i:i + 20] + struct.pack("<I", 0x80000000) + raw[i + 20:i + 28]
                            for i in range(0, len(raw), 28))
            scenes.draw_quad(calls, blobs, address, data, fvf=0x1C4)

        draw(96, scenes.VB_DATA)
        calls.append(scenes.rs(0x02A4, 0))
        draw(160, scenes.VB_DATA + 128)
        pack = self.dir / "two_texture_stages_and_fog"
        oracle.write_pack(pack, calls, blobs)
        _, frame = self.replay("two_texture_stages_and_fog", pack=pack)
        np.testing.assert_allclose(frame[96, 128], [136, 64, 104, 255], atol=1)
        np.testing.assert_allclose(frame[96, 192], [48, 96, 144, 255], atol=1)

    def test_color_blend_preserves_destination(self):
        calls, blobs = scenes.start(clear=0xFF204060)
        calls += scenes.diffuse_stage()
        calls += [scenes.rs(0x304, 1), scenes.rs(0x344, 0x300), scenes.rs(0x348, 1)]
        scenes.draw_quad(calls, blobs, scenes.VB_DATA, scenes.quad(96, 64, 160, 128, 0x80406080), fvf=0x44)
        pack = self.dir / "color_blend"
        oracle.write_pack(pack, calls, blobs)
        _, frame = self.replay("color_blend", pack=pack)
        self.assertLessEqual(difference(frame, ref.render_pack(pack)), TOLERANCE)
        np.testing.assert_allclose(frame[96, 128], [48, 100, 160, 255], atol=1)

    def test_scenes_match_reference(self):
        for scene in scenes.SCENES:
            with self.subTest(scene=scene):
                out, got = self.replay(scene)
                want = ref.render_pack(self.packs[scene])
                self.assertLessEqual(difference(got, want), TOLERANCE)
                rows = gpu_schema.load_frame(out / "frame.jsonl")
                kinds = [r["k"] for r in rows]
                self.assertEqual(kinds[-2:], ["copy", "present"])
                self.assertGreaterEqual(kinds.count("draw"), 1)
                self.assertNotIn("skip", kinds)
                self.assertTrue((out / "pass_000.png").is_file())
                self.assertLess(json.loads((out / "summary.json").read_text(encoding="utf-8"))["render_ms"], 200.0)

    def test_draw_records(self):
        out, _ = self.replay("tex_swizzled")
        draw = [r for r in gpu_schema.load_frame(out / "frame.jsonl") if r["k"] == "draw"][0]
        self.assertEqual(draw["bbox_px"], [96, 64, 160, 128])
        self.assertEqual(draw["textures"][0]["fmt"], "nv2a_0x06")
        self.assertEqual((draw["textures"][0]["w"], draw["textures"][0]["h"]), (64, 64))
        self.assertEqual(draw["cull"], "none")
        out, _ = self.replay("blend")
        draws = [r for r in gpu_schema.load_frame(out / "frame.jsonl") if r["k"] == "draw"]
        self.assertEqual((draws[0]["blend"]["enable"], draws[1]["blend"]["enable"]), (False, True))
        self.assertEqual((draws[1]["blend"]["src_rgb"], draws[1]["blend"]["dst_rgb"]), ("src_alpha", "inv_src_alpha"))

    def test_max_draw(self):
        for limit in (0, 1):
            with self.subTest(max_draw=limit):
                out, got = self.replay("depth", max_draw=limit)
                self.assertLessEqual(difference(got, ref.render_pack(self.packs["depth"], max_draw=limit)), TOLERANCE)
                rows = gpu_schema.load_frame(out / "frame.jsonl")
                self.assertEqual(sum(r["k"] == "draw" for r in rows), limit)
                self.assertEqual(sum(r["k"] == "skip" and r["expected"] for r in rows), 3 - limit)

    def test_reference_capture(self):
        for scene in ("tex_swizzled", "vp11", "depth", "blend_constant"):
            with self.subTest(scene=scene):
                limit = 1 if scene == "depth" else None
                replay, _ = self.replay(scene, max_draw=limit)
                out = self.dir / ("reference_" + scene)
                self.assertEqual(oracle.main(["reference", "--pack", str(self.packs[scene]), "--out", str(out)]
                                             + (["--max-draw", str(limit)] if limit is not None else [])), 0)
                rows = gpu_schema.load_frame(out / "frame.jsonl")
                expected = gpu_schema.load_frame(replay / "frame.jsonl")
                self.assertEqual(gpu_schema.audit(rows), [])
                self.assertIsNone(gpu_schema.diff(rows, expected))
                self.assertEqual(pipeline_states(rows), pipeline_states(expected))
                self.assertEqual(json.loads((out / "oracle_meta.json").read_text(encoding="utf-8"))["verification_kind"],
                                 "independent_oracle")
                self.assertTrue((out / "pass_000.png").is_file())

    def test_snapshot_pack(self):
        calls, blobs = scenes.vp11_scene()
        pack = self.dir / "snapshot"
        oracle.write_pack(pack, [calls[3], calls[-1]], blobs)
        # The frame starts with a bound VP1.1 program, its stream and live constants, without setup calls.
        state = bytearray(1876)
        struct.pack_into("<2I", state, 24, 640, 480)
        struct.pack_into("<I", state, 64, scenes.VB)
        struct.pack_into("<I", state, 128, 24)
        struct.pack_into("<I", state, 200, 0x10001)
        struct.pack_into("<6f", state, 844, 0, 0, 640, 480, 0, 1)
        struct.pack_into("<9I", state, 868 + 0xF * 4, 0x207, 0, 1, 0, 0, 0x8006, 0x203, 0x01010101, 1)
        struct.pack_into("<I", state, 317 * 4, 0xFFFFFFFF)
        struct.pack_into("<8I", state, (321 + 12) * 4, 2, 0, 0, 1, 2, 0, 0, 1)
        constants = bytearray(3072)
        constants[96 * 16:101 * 16] = blobs[scenes.CONSTS]
        program = bytearray(2440)
        code = blobs[scenes.FUNC][4:]
        struct.pack_into("<2I", program, 0, len(code) // 16, 0)
        program[8:8 + len(code)] = code
        for reg, offset, fmt in ((0, 0, 0x32), (3, 12, 0x40), (9, 16, 0x22)):
            struct.pack_into("<4I", program, 2184 + reg * 16, 1, 0, offset, fmt)
        stream = pack / "stream.bin"
        data = bytearray(stream.read_bytes())
        struct.pack_into("<2I", data, 24, len(state), 1)
        stream.write_bytes(data[:48] + state + constants + program + data[48:])
        _, got = self.replay("snapshot", pack=pack)
        _, normal = self.replay("vp11")
        self.assertEqual(difference(got, normal), 0)
        self.assertLessEqual(difference(got, ref.render_pack(pack)), TOLERANCE)

    def test_general_combiner_and_final_inputs(self):
        calls, blobs = scenes.font_quad_scene()
        shader = next(args[0] for name, args, *_ in calls if name == "D3DDevice_SetPixelShader")
        words = list(struct.unpack("<63I", blobs[shader]))
        # Stage 0 copies diffuse into R1. Stage 1 uses C0 to select R0.rgb.
        words[3:63] = [0] * 60
        for i, value in {34: 0x04200000, 45: 0xD0, 35: 0x0D010000, 46: 0xC0, 11: 0xFF804000,
                         8: 0x010C020F, 9: 0x01021C80, 43: 0xFF804020, 44: 0xFF204080,
                         53: 0x1002, 0: 0x14200000, 26: 0xC0}.items():
            words[3 + i] = value
        blobs[shader] = struct.pack("<63I", *words)
        pack = self.dir / "general_combiner"
        oracle.write_pack(pack, calls, blobs)
        frame = ref.render_pack(pack)
        # A*B + (1-A)*C + D, with D = E*F and alpha from R0.
        a, c = np.array([128, 64, 32]) / 255, np.array([32, 64, 128]) / 255
        b = np.array([48, 224, 160]) * np.array([128, 64, 0]) / (255 * 255)
        expected = (a * b + (1 - a) * c + a * c) * 255 + np.array([25, 52, 77]) * (63 / 255)
        np.testing.assert_allclose(frame[80, 112, :3], expected, atol=1)

    def test_pack_round_trip(self):
        again = self.dir / "round_trip"
        _, first = self.replay("vp11", env={"XBP_WRITE_GPUPACK": str(again)})
        manifest, head, calls, _ = oracle.read_pack(again)
        self.assertEqual((manifest["format"], manifest["console"], head["xd_size"]), ("gpu_pack_v1", "xbox", 0))
        self.assertEqual([c[0] for c in calls], [c[0] for c in scenes.vp11_scene()[0]])
        self.assertTrue(manifest["blobs"])
        _, second = self.replay("vp11", pack=again)
        self.assertEqual(difference(first, second), 0)

    def test_planted_faults_are_caught(self):
        for name, (leaf, original, planted, scene) in FAULTS.items():
            with self.subTest(fault=name):
                src = self.dir / ("fault_" + name.replace(" ", "_"))
                shutil.copytree(oracle.RUNTIME, src / "runtime")
                path = src / "runtime" / leaf
                text = path.read_text(encoding="utf-8")
                self.assertEqual(text.count(original), 1)
                path.write_text(text.replace(original, planted), encoding="utf-8")
                exe = oracle.build(src / "bin" / "xbp_gpu_replay.exe", src / "runtime")
                _, got = self.replay(scene, exe=exe)
                want = ref.render_pack(self.packs[scene])
                self.assertGreater(difference(got, want), TOLERANCE)

    def test_linear_texture_addressing(self):
        """NV2A addresses LIN_* textures in texels (0..W, 0..H): the replay meets the reference's texel addressing, not
        normalised UVs (a regression to normalised UVs is caught)."""
        _, got = self.replay("tex_linear")
        self.assertLessEqual(difference(got, ref.render_pack(self.packs["tex_linear"])), TOLERANCE)
        self.assertGreater(difference(got, ref.render_pack(self.packs["tex_linear"], linear_normalized=True)), TOLERANCE)

    def test_viewport_on_screen_space_program(self):
        """A VP1.1 program without the viewport step writes screen positions: a quarter-screen viewport neither moves
        nor shrinks the draw (the D3D viewport is not applied a second time)."""
        calls, blobs = scenes.vp11_scene((320, 0, 320, 240))
        pack = self.dir / "packs" / "vp11_quarter"
        oracle.write_pack(pack, calls, blobs)
        _, got = self.replay("vp11", pack=pack)
        self.assertLessEqual(difference(got, ref.render_pack(pack)), TOLERANCE)
        _, full = self.replay("vp11")
        self.assertEqual(difference(got, full), 0)


if __name__ == "__main__":
    unittest.main()
