"""Compare synthetic TA packs against WARP and planted renderer faults.

The second pack covers the real-game modes the first lacks: sprites, user tile clip, bilinear mip-mapped
twiddled and VQ textures. DC_GPU_REAL_PACK=<a game's gpu_pack_v1 folder> also scores the reference on it.

Nearest existing: tests/test_pvr_decode_same.py - compares decoded texels without rasterizing or blending.
"""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from time import perf_counter
import unittest

import numpy as np

from targets.dreamcast_sh4.tools import dc_gpu_oracle as dc
from targets.dreamcast_sh4.tools.dc_ta_packs import MIP_COLOURS, fixture, fog_colour_fixture, rgb565, sprite_fixture

sys.path.insert(0, str(dc.ROOT / "port/tools"))
from dpimg import Image  # noqa: E402


def picture(path):
    image = Image.open(path)
    return np.frombuffer(image.tobytes(), dtype=np.uint8).reshape((dc.HEIGHT, dc.WIDTH, 4))


class DreamcastReferenceTests(unittest.TestCase):
    def test_d_lies_on_the_plane_of_a_b_c(self):
        from dc_ta_ref import sprite_d
        a, b, c = (10., 10., 1., 0., 0.), (50., 10., 2., 1., 0.), (50., 30., 4., 1., 1.)
        np.testing.assert_allclose(sprite_d(a, b, c, 10., 30.), (10., 30., 3., 0., 1.))  # parallelogram: A + C - B
        np.testing.assert_allclose(sprite_d(a, b, c, 20., 30.), (20., 30., 3.25, .25, 1.))  # skewed D

    def test_vertex_fog_requires_offset_enable(self):
        from dc_raster_ref import shade
        base = np.array([[.75, .5, .25, 1.]])
        offset = np.array([[.1, .2, .3, 1.]])
        tex = np.ones((1, 4))
        tsp = (1 << 22) | (1 << 20) | (3 << 6)
        np.testing.assert_array_equal(shade(None, 8, tsp, base, offset, tex, np.ones(1)), base)


@unittest.skipUnless(sys.platform == "win32", "D3D11 WARP requires Windows")
class DreamcastGpuOracleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temporary = tempfile.TemporaryDirectory(prefix="dc_gpu_oracle_")
        cls.addClassCleanup(temporary.cleanup)
        cls.root = Path(temporary.name)
        cls.pack = cls.root / "pack"
        fixture(cls.pack)
        cls.reference = dc.render(dc.load_pack(cls.pack))
        cls.fog_pack = cls.root / "fog"
        fog_colour_fixture(cls.fog_pack)
        cls.fog_reference = dc.render(dc.load_pack(cls.fog_pack))
        cls.exe = dc.build(cls.root / "bin/pvr_gpu_replay.exe")

    def replay(self, name, *, exe=None, pack=None, extra=(), snapshot=None):
        out = self.root / name
        env = {key: value for key, value in os.environ.items() if key != "PVR_WRITE_GPUPACK"}
        if snapshot is not None:
            env["PVR_WRITE_GPUPACK"] = str(snapshot)
        run = subprocess.run([exe or self.exe, "--pack", pack or self.pack, "--out", out, "--warp", *extra],
                             capture_output=True, text=True, env=env, timeout=20)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        return out

    def test_warp_matches_clx2(self):
        from gpu_schema import diff, load_frame, load_pack
        load_pack(self.pack)
        started = perf_counter()
        out = self.replay("unmodified")
        elapsed_ms = (perf_counter() - started) * 1000
        pixels = picture(out / "final.png")
        np.testing.assert_array_equal(pixels, picture(out / "pass_000.png"))
        error = abs(pixels.astype(np.int16) - self.reference)
        self.assertLessEqual(int(error.max()), 1, f"{np.count_nonzero(error > 1)} channels differ")
        self.assertEqual(tuple(pixels[50, 18]), (68, 102, 221, 255))
        self.assertEqual(tuple(pixels[50, 50]), (25, 39, 52, 255))
        self.assertEqual(tuple(pixels[50, 82]), (238, 204, 51, 255))
        self.assertGreater(int(pixels[57, 114, 0]), int(pixels[57, 114, 2]))
        self.assertLess(int(pixels[57, 128, 0]), int(pixels[57, 128, 2]))
        rows = load_frame(out / "frame.jsonl")
        ref = self.root / "clx2-ref"
        dc.reference(dc.load_pack(self.pack), ref)
        self.assertIsNone(diff(load_frame(ref / "frame.jsonl"), rows))
        self.assertEqual({r["pass_id"] for r in rows if r["k"] == "draw"}, {0, 2, 4})
        self.assertEqual(rows[-2]["dst_png"], "pass_000.png")
        self.assertEqual(rows[-1]["k"], "present")
        summary = json.loads((out / "summary.json").read_text())
        self.assertEqual(summary["final_png"], "final.png")
        self.assertFalse(summary["truncated"])
        print(f"\nDC WARP render and capture: {summary['render_ms']:.1f} ms, standalone: {elapsed_ms:.1f} ms", flush=True)

    def test_cutoff_and_snapshot_round_trip(self):
        out = self.replay("cutoff", extra=("--max-draw", "0"), snapshot=self.root / "snapshot")
        self.assertTrue(np.all(picture(out / "final.png") == [25, 39, 52, 255]))
        rows = [json.loads(l) for l in (out / "frame.jsonl").read_text().splitlines()]
        self.assertFalse(any(row["k"] in ("draw", "skip") for row in rows))
        first_draw = self.replay("first-draw", extra=("--max-draw", "1"))
        first_rows = [json.loads(l) for l in (first_draw / "frame.jsonl").read_text().splitlines()]
        self.assertEqual(sum(row["k"] == "draw" for row in first_rows), 1)
        pixels = picture(first_draw / "final.png")
        np.testing.assert_array_equal(pixels[18, 18], self.reference[18, 18])
        self.assertEqual(tuple(pixels[18, 50]), (25, 39, 52, 255))
        restored = self.root / "snapshot"
        self.assertEqual((restored / "stream.bin").read_bytes(), (self.pack / "stream.bin").read_bytes())
        replay = self.replay("round-trip", pack=restored)
        self.assertLessEqual(int(abs(picture(replay / "final.png").astype(np.int16) - self.reference).max()), 1)

    def test_clx2_forces_punch_and_autosort_depth_compare(self):
        pack = self.root / "depth-probe"
        fixture(pack, hardware_depth_probe=True)
        reference = dc.render(dc.load_pack(pack))
        out = self.replay("depth-probe-out", pack=pack)
        pixels = picture(out / "final.png")
        for y, x, color in (
            (50, 82, (238, 204, 51, 255)),  # punch-through at equal depth
            (57, 146, None),  # autosorted translucency at equal depth
            (50, 210, (25, 39, 52, 255)),  # punch-through behind the background
            (57, 242, (25, 39, 52, 255)),  # autosorted translucency behind the background
            (50, 18, (68, 102, 221, 255)),  # opaque GREATER
            (57, 178, (25, 39, 52, 255)),  # presorted LESS
        ):
            with self.subTest(x=x, y=y):
                if color is None:
                    self.assertGreater(int(reference[y, x, 1]), 100)
                else:
                    self.assertEqual(tuple(reference[y, x]), color)
                self.assertLessEqual(int(abs(pixels[y, x].astype(np.int16) - reference[y, x]).max()), 1)
        self.assertLessEqual(int(abs(pixels.astype(np.int16) - reference).max()), 1)
        from gpu_schema import DRAW_KINDS, load_frame
        attempts = [r for r in load_frame(out / "frame.jsonl") if r["k"] in DRAW_KINDS]
        forced = [r for r in attempts if r["pass_id"] == 4 or (r["pass_id"] == 2 and r["scene_pass"] == 0)]
        self.assertTrue(forced)
        self.assertEqual({(r["k"], r.get("depth", {}).get("func")) for r in forced}, {("draw", "greater_equal")})
        self.assertEqual([r["depth"]["func"] for r in attempts if r["k"] == "draw" and r["scene_pass"] == 1], ["less"])
        limit = next(i for i, r in enumerate(attempts, 1) if r["k"] == "skip")
        self.assertEqual((attempts[limit - 1]["scene_pass"], attempts[limit - 1]["reason"]), (1, "depth never"))
        prefix = self.replay("depth-prefix", pack=pack, extra=("--max-draw", str(limit)))
        records = load_frame(prefix / "frame.jsonl")
        self.assertEqual([r for r in records if r["k"] in DRAW_KINDS], attempts[:limit])

    def test_sprites_clip_and_mip_match_clx2(self):
        pack = self.root / "sprites"
        sprite_fixture(pack)
        reference = dc.render(dc.load_pack(pack))
        pixels = picture(self.replay("sprites-out", pack=pack) / "final.png")
        self.assertEqual(tuple(reference[10, 120, :3]), (208, 160, 32))
        self.assertEqual(tuple(reference[10, 130]), (25, 39, 52, 255))  # past the user clip's 128 pixels
        self.assertEqual(tuple(reference[12, 222, :3]), rgb565(MIP_COLOURS[2]))  # 16 texels over 4 pixels: 4x4
        self.assertEqual(tuple(reference[12, 242, :3]), rgb565(MIP_COLOURS[2]))
        error = abs(pixels.astype(np.int16) - reference)
        self.assertLessEqual(int(error.max()), 1, f"{np.count_nonzero(error > 1)} channels differ")

    def test_fog_and_vertex_colours_match_warp(self):
        reference = self.fog_reference
        for x, expected in (
            (18, (152, 76, 104, 255)),        # table lookup between the two stored coefficients
            (50, (32, 96, 224, 96)),          # table 2 puts the coefficient in alpha
            (82, (32, 96, 224, 224)),         # upper table clamp
            (114, (32, 96, 224, 48)),         # lower table clamp
            (146, (100, 116, 162, 255)),      # packed offset RGB and vertex fog from offset alpha
            (178, (128, 0, 255, 64)),         # untextured float ARGB conversion
            (210, (224, 99, 156, 128)),       # add offset before fog, saturate afterwards
            (274, (128, 64, 32, 191)),        # intensity scales face RGB and preserves face alpha
            (306, (98, 100, 57, 191)),        # separate base and offset face colours
            (338, (196, 200, 113, 191)),      # type 3 reuses both face colours
            (370, (255, 162, 195, 191)),      # previous faces with 16-bit UVs
        ):
            with self.subTest(x=x):
                np.testing.assert_allclose(reference[18, x], expected, atol=1, rtol=0)
        self.assertGreater(int(reference[27, 241, 2]), int(reference[17, 241, 2]))
        pixels = picture(self.replay("fog-out", pack=self.fog_pack) / "final.png")
        error = abs(pixels.astype(np.int16) - reference)
        self.assertLessEqual(int(error.max()), 1, f"{np.count_nonzero(error > 1)} channels differ")

    def test_reference_capture_supports_bisect_and_coverage(self):
        from argparse import Namespace
        from gpu_coverage import coverage
        from gpu_oracle import replay
        from gpu_schema import load_frame

        pack = self.root / "table-fog"
        fog_colour_fixture(pack, vertex_fog=False)
        ref = self.root / "table-fog-ref"
        script = dc.ROOT / "targets/dreamcast_sh4/tools/dc_gpu_oracle.py"
        run = subprocess.run([sys.executable, script, "reference", "--pack", pack, "--out", ref],
                             capture_output=True, text=True, timeout=20)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        candidate = self.replay("table-fog-out", pack=pack)
        args = Namespace(ref=ref, cand=candidate, pack=pack, ref_prefixes=None, repair_dir=None)
        result = replay(args)
        self.assertTrue(result["pass"], result)
        self.assertEqual(result["verification_kind"], "independent_oracle")
        report = self.root / "gpu-result.json"
        report.write_text(json.dumps(dict(result, result="PASS")), encoding="utf-8")
        ledger = coverage([candidate / "frame.jsonl"], [report])
        self.assertGreater(ledger["total_states"], 0)
        self.assertEqual(ledger["coverage_pct"], 100.)
        prefix = self.root / "table-fog-prefix"
        dc.reference(dc.load_pack(pack), prefix, max_draw=2)
        ref_rows = load_frame(prefix / "frame.jsonl")
        cutoff = self.replay("table-fog-cutoff", pack=pack, extra=("--max-draw", "2"))
        self.assertEqual(sum(row["k"] == "draw" for row in ref_rows), 2)
        self.assertEqual(ref_rows[2:-2], load_frame(cutoff / "frame.jsonl")[2:-2])
        np.testing.assert_array_equal(picture(prefix / "final.png"), picture(cutoff / "final.png"))

    def test_reference_scores_flycast_frames(self):
        pack = self.root / "sprites-cli"
        sprite_fixture(pack)
        frames = self.root / "emu"
        frames.mkdir()
        rgb = dc.render(dc.load_pack(pack))[..., :3]
        Image.frombytes("RGB", (dc.WIDTH, dc.HEIGHT), rgb.tobytes()).save(frames / "emu_000000.png")
        script = dc.ROOT / "targets/dreamcast_sh4/tools/dc_gpu_oracle.py"
        for folder, code in ((frames, 0), (self.root / "no-frames", 1)):
            with self.subTest(folder=folder.name):
                run = subprocess.run([sys.executable, script, "reference", "--pack", pack, "--out",
                                      self.root / "cli.png", "--flycast-ref", folder], capture_output=True, text=True,
                                     timeout=120)
                self.assertEqual(run.returncode, code, run.stdout + run.stderr)
                self.assertEqual(json.loads(run.stdout)["result"], "PASS" if code == 0 else "FAIL")

    @unittest.skipUnless(os.environ.get("DC_GPU_REAL_PACK"), "set DC_GPU_REAL_PACK to a game's GpuPack")
    def test_real_game_pack(self):
        from gpu_compare import compare
        pack = Path(os.environ["DC_GPU_REAL_PACK"])
        started = perf_counter()
        reference = dc.render(dc.load_pack(pack))
        seconds = perf_counter() - started
        pixels = picture(self.replay("real-out", pack=pack) / "final.png")
        scores = compare(reference, pixels)
        print(f"\nreal pack {pack.name}: reference {seconds:.1f} s, SSIM {scores['ssim']:.4f}", flush=True)
        self.assertEqual(scores["failures"], [], scores)

    def test_catches_planted_renderer_faults(self):
        faults = (
            ("shade-alpha", "pvr.hlsl", "c = t * col;", "c = float4(t.rgb * col.rgb, t.a);", (18, 114)),
            ("blend-factor", "pvr_oit.hlsl", "case 4u: return src.a;", "case 4u: return dst.a;", (57, 114)),
            ("depth-compare", "pvr_states.c", "D3D11_COMPARISON_GREATER, D3D11_COMPARISON_NOT_EQUAL",
             "D3D11_COMPARISON_LESS, D3D11_COMPARISON_NOT_EQUAL", (50, 18)),
            ("twiddle", "pvr_twiddle.c", "spread(y & (side - 1u)) | spread(x & (side - 1u))",
             "spread(x & (side - 1u)) | spread(y & (side - 1u))", (18, 18)),
            ("fog-lookup", "pvr.hlsl", "frac(m));", "0.0);", (18, 18)),
        )
        for name, filename, before, after, (y, x) in faults:
            with self.subTest(fault=name):
                source = self.root / name / "source"
                source.parent.mkdir()
                shutil.copytree(dc.ROOT / "port/pvr", source, ignore=shutil.ignore_patterns("__pycache__"))
                path = source / filename
                text = path.read_text(encoding="utf-8")
                self.assertEqual(text.count(before), 1)
                path.write_text(text.replace(before, after), encoding="utf-8")
                exe = dc.build(source.parent / "pvr_gpu_replay.exe", source=source)
                fog_fault = name == "fog-lookup"
                out = self.replay(f"{name}-out", exe=exe, pack=self.fog_pack if fog_fault else self.pack)
                reference = self.fog_reference if fog_fault else self.reference
                delta = abs(picture(out / "final.png")[y, x].astype(np.int16) - reference[y, x])
                self.assertGreater(int(delta.max()), 1)
