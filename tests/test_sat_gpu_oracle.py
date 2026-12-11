"""test_sat_gpu_oracle.py: the Saturn GpuOracle adapter (Card G5). sat_gpu_replay.exe (the kit's own VDP1/VDP2 renderer,
no game code) must draw synthetic multi-layer gpu_pack_v1 scenes exactly as the integer reference does (VDP1's
framebuffer word for word, pass_000.png and pass_001.png dot for dot, the draw records), on the CPU renderer and on the
GPU one a play run shows (--gpu: sat_v1g.c, sat_v2p.c, sat_v2g.c and sat_gpu_hlsl.c's shaders on a headless WARP device,
no window), including VDP2 windows, line scroll and RBG0 rotation; and the oracle must catch each fault planted in a copy
of the kit's sources (PLANTS) or switched on in its GPU renderer (GPU_PLANTS). Builds with MSVC (skipped where there is
none); about 2 minutes, most of it the planted builds and WARP's shader compiles.

  py -3.12 -W error -m unittest tests/test_sat_gpu_oracle.py

Nearest existing: tests/ of the other kits' replays - none replays a Saturn video state or holds an independent reference.
"""
import json
import pathlib
import subprocess
import sys
import tempfile
import time
import unittest

TOOL = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOL / "targets" / "saturn_sh2" / "tools"))
import sat_gpu_oracle as oracle  # noqa: E402
import sat_gpu_pack  # noqa: E402  (on the path through sat_gpu_oracle)
import sat_gpu_scenes  # noqa: E402

KINDS = {"clear", "draw", "copy", "skip", "present"}
DRAW_FIELDS = {"prim", "vtx_count", "target", "viewport", "scissor", "blend", "depth", "alpha_test", "cull", "prog_hash", "textures", "bbox_px", "nan_inf"}


def records(folder):
    return [json.loads(line) for line in (pathlib.Path(folder) / "frame.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]


class SatGpuOracle(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not oracle.vcvars():
            raise unittest.SkipTest("no 32-bit Visual Studio environment to build sat_gpu_replay.exe")
        cls._tmp = tempfile.TemporaryDirectory(prefix="sat_gpu_oracle_test_")
        cls.tmp = pathlib.Path(cls._tmp.name)
        cls.exe = oracle.build(cls.tmp / "exe")
        cls.packs = {n: sat_gpu_pack.write_pack(f(), cls.tmp / "packs" / n) for n, f in sat_gpu_scenes.SCENES.items()}

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def out(self, name):
        return self.tmp / "out" / f"{self.id().rsplit('.', 1)[-1]}_{name}"

    def exact(self, res):
        self.assertTrue(res["ok"], json.dumps(res, indent=1))
        self.assertEqual({k: v["diff"] for k, v in res["passes"].items()}, {"vdp1_fb": 0, "pass_000": 0, "pass_001": 0})

    def test_scenes_match_the_integer_reference(self):
        """Every scene, on the CPU renderer, the GPU one on WARP, and the GPU's VDP1 and compose over the CPU's planes."""
        for name in sat_gpu_scenes.SCENES:
            for mode, gpu, args in (("cpu", False, ()), ("gpu", True, ()), ("gpusoft", True, ("--vdp2", "soft"))):
                if mode == "gpusoft" and name not in ("layers", "add", "windows", "rbg0"):
                    continue
                with self.subTest(scene=name, mode=mode):
                    res = oracle.check(self.exe, self.packs[name], self.out(f"{name}_{mode}"), gpu=gpu, gpu_args=args)
                    self.exact(res)
                    self.assertIn("WARP" if gpu else "CPU renderer", res["renderer"])
                    if name in ("layers", "add"):
                        self.assertGreater(res["records"]["vdp1_draws"], 2)
                    self.assertTrue(json.loads((self.out(f"{name}_{mode}") / "oracle.json").read_text(encoding="utf-8"))["ok"])

    def test_new_vdp2_features_change_the_picture(self):
        """The window, line-scroll and RBG0 scenes are not vacuous: switching each feature off changes the reference."""
        for name, regs in (("windows", ((0xD0, 0), (0xD4, 0))), ("line_scroll", ((0x9A, 0),)), ("rbg0", ((0x20, 0x0001),)),
                           ("rbg0", ((0xD4, 0),)), ("rbg0_bitmap", ((0x20, 0x0001),)), ("rbg0_bitmap", ((0x3A, 0),))):
            with self.subTest(scene=name, regs=regs):
                p = sat_gpu_scenes.SCENES[name]()
                a = oracle.reference(p)
                for reg, v in regs:
                    p.set2(reg, v)
                b = oracle.reference(p)
                self.assertEqual((a["unsupported"], b["unsupported"]), ([], []))
                self.assertGreater(int((a["frame"] != b["frame"]).sum()), 1000)

    def test_planted_faults_are_caught(self):
        where = {"priority": ("layers", "pass_001"), "gouraud_clamp": ("layers", "vdp1_fb"), "user_clip": ("layers", "vdp1_fb"),
                 "offset_sign": ("layers", "pass_001"), "window_area": ("windows", "pass_001"), "line_scroll_add": ("line_scroll", "pass_001"),
                 "rbg0_matrix": ("rbg0", "pass_001")}
        self.assertEqual(set(where) | {"vw2_two_bytes"}, set(oracle.PLANTS))
        for plant, (scene, pass_name) in where.items():
            with self.subTest(plant=plant):
                exe = oracle.build(self.tmp / f"plant_{plant}", plant)
                res = oracle.check(exe, self.packs[scene], self.out(plant))
                self.assertFalse(res["ok"], f"plant {plant} was not caught")
                self.assertGreater(res["passes"][pass_name]["diff"], 0)
                if pass_name == "pass_001":  # a compose fault leaves VDP1's framebuffer alone
                    self.assertEqual(res["passes"]["vdp1_fb"]["diff"], 0)

    def test_gpu_faults_are_caught(self):
        """The kit's own GPU plants, and the ps_v2 word read this oracle found (odd dots of 2048-colour and RGB cells drawn
        as their even neighbour, on WARP and on a real GPU alike): each differs from the reference on --gpu only."""
        for plant, (args, pass_name) in oracle.GPU_PLANTS.items():
            scene = "windows" if plant == "v2_window" else "layers"
            with self.subTest(plant=plant):
                res = oracle.check(self.exe, self.packs[scene], self.out(plant), gpu=True, gpu_args=args)
                self.assertFalse(res["ok"], f"GPU plant {plant} was not caught")
                self.assertGreater(res["passes"][pass_name]["diff"], 0)
        exe = oracle.build(self.tmp / "plant_vw2_two_bytes", "vw2_two_bytes")
        for scene in ("probe_cell_16bit", "add"):
            with self.subTest(plant="vw2_two_bytes", scene=scene):
                self.exact(oracle.check(exe, self.packs[scene], self.out(f"vw2_cpu_{scene}")))  # ps_v2 is not in the CPU path
                res = oracle.check(exe, self.packs[scene], self.out(f"vw2_gpu_{scene}"), gpu=True)
                self.assertGreater(res["passes"]["pass_001"]["diff"], 1000)
                self.assertEqual((res["passes"]["vdp1_fb"]["diff"], res["passes"]["pass_000"]["diff"]), (0, 0))

    def test_max_draw_cuts_the_list_and_bisects_a_fault(self):
        res = oracle.check(self.exe, self.packs["layers"], self.out("cut3"), max_draw=3)
        self.assertTrue(res["ok"], json.dumps(res["passes"]))
        recs = records(self.out("cut3"))
        self.assertEqual(sum(r["k"] == "draw" and r["pass_id"] == 0 for r in recs), 3)
        self.assertTrue(any(r["k"] == "skip" and r.get("why", "").startswith("max-draw") for r in recs))
        self.assertEqual(oracle.bisect(self.exe, self.packs["layers"], self.out("bisect_clean")), 0)
        exe = oracle.build(self.tmp / "plant_user_clip", "user_clip")
        self.assertEqual(oracle.bisect(exe, self.packs["layers"], self.out("bisect_clip")), 9)  # the outside-only polygon

    def test_pack_format_round_trips_through_the_c_writer(self):
        for name in ("layers", "add"):
            with self.subTest(scene=name):
                again = self.out(name) / "repacked"
                oracle.replay(self.exe, self.packs[name], self.out(name) / "cand", repack=again)
                a, b = sat_gpu_pack.read_pack(self.packs[name]), sat_gpu_pack.read_pack(again)
                for field in ("v1_vram", "v2_vram", "cram", "v1_reg", "v2_reg", "fb", "fill", "game", "scene"):
                    self.assertEqual(getattr(a, field), getattr(b, field), field)
                man = json.loads((again / "manifest.json").read_text(encoding="utf-8"))
                self.assertEqual((man["format"], man["console"], man["width"], man["height"], man["stream"]), ("gpu_pack_v1", "saturn", 320, 224, "stream.bin"))
                names = [blob["name"] for blob in man["blobs"]]
                self.assertEqual(names[:3], ["mem/vdp1_vram.bin", "mem/vdp2_vram.bin", "mem/cram.bin"])
                self.assertEqual("mem/vdp1_fb.bin" in names, name == "add")  # only a framebuffer that is not one fill word
                size = sum(p.stat().st_size for p in again.rglob("*.bin"))
                self.assertEqual(size, 0x100000 + 0x1000 + 576 + (0x40000 if name == "add" else 0))

    def test_records_and_outputs_keep_the_replay_contract(self):
        out = self.out("layers")
        t = time.perf_counter()
        summary = oracle.replay(self.exe, self.packs["layers"], out)
        wall = time.perf_counter() - t
        for f in ("frame.jsonl", "pass_000.png", "pass_001.png", "final.png", "summary.json", "vdp1_fb.bin"):
            self.assertTrue((out / f).is_file(), f)
        self.assertLess(summary["ms"], 100.0)
        self.assertLess(wall, 2.0)
        self.assertEqual((summary["warp"], "CPU renderer" in summary["renderer"]), (False, True))
        gpu = oracle.replay(self.exe, self.packs["layers"], self.out("layers_gpu"), warp=True)
        self.assertEqual((gpu["warp"], "sat_gpu_hlsl.c" in gpu["renderer"]), (True, True))
        self.assertEqual([(r["k"], r.get("prim")) for r in records(self.out("layers_gpu"))], [(r["k"], r.get("prim")) for r in records(out)])
        recs = records(out)
        self.assertEqual([r["n"] for r in recs], list(range(len(recs))))
        self.assertTrue(all(r["k"] in KINDS and r["pass_id"] in (0, 1) for r in recs))
        for r in (r for r in recs if r["k"] == "draw"):
            self.assertFalse(DRAW_FIELDS - set(r), r)
        prims = {r["prim"] for r in recs if r["k"] == "draw"}
        self.assertTrue({"polygon", "sprite_normal", "sprite_scaled", "sprite_distorted", "polyline", "line"} <= prims)
        self.assertTrue({"NBG0", "NBG1", "NBG2", "NBG3", "SPRITE", "BACK"} <= prims)
        copies = {r["dst_png"]: r for r in recs if r["k"] == "copy"}
        self.assertEqual(set(copies), {"pass_000.png", "pass_001.png"})
        self.assertEqual((copies["pass_000.png"]["pass_id"], copies["pass_001.png"]["kind"]), (0, "present"))
        self.assertEqual(set(copies["pass_001.png"]["stats"]), {"min", "max", "mean", "pct_zero", "pct_over_1", "nan_inf"})
        self.assertEqual(recs[-1]["k"], "present")
        clip = next(r for r in recs if r["k"] == "draw" and r["scissor"]["user_mode"] != "off")
        self.assertEqual((clip["scissor"]["user"], clip["scissor"]["user_mode"]), ([100, 60, 180, 140], "outside"))

    def test_unmodelled_vdp2_features_are_skipped_not_compared(self):
        p = sat_gpu_scenes.layers()
        p.set2(0x22, 0x0101)  # NBG0 mosaic, which the reference does not model
        d = sat_gpu_pack.write_pack(p, self.tmp / "packs" / "mosaic")
        res = oracle.check(self.exe, d, self.out("mosaic"))
        self.assertIn("mosaic", res["passes"]["pass_001"]["skipped"])
        self.assertEqual((res["ok"], res["status"], res["passes"]["vdp1_fb"]["diff"]), (False, "unsupported", 0))

    def test_manual_behaviours_found_by_the_oracle_now_match(self):
        """The two kit faults this oracle found against the VDP manuals, fixed: CMDPMOD bit 10 alone is the user clip on,
        inside only (the kit once read bit 9 as the enable and drew the whole polygon), and a 2-word pattern name's
        character number is used as it is with 16-dot characters (the kit once shifted it left by 2)."""
        res = oracle.check(self.exe, self.packs["probe_clip_inside"], self.out("clip"))
        self.assertTrue(res["ok"], json.dumps(res, indent=1))
        self.assertEqual({k: v["diff"] for k, v in res["passes"].items()}, {"vdp1_fb": 0, "pass_000": 0, "pass_001": 0})
        fb = oracle.reference(sat_gpu_pack.read_pack(self.packs["probe_clip_inside"]))["fb"]
        at = lambda x, y: fb[y * 512 + x]  # noqa: E731  the polygon covers (20,20)-(150,150), the window (50,50)-(100,100)
        self.assertNotEqual(at(75, 75), at(25, 25))  # drawn inside the window only, so the probe really tests the bits
        self.assertEqual((at(140, 140), at(25, 140)), (at(25, 25), at(25, 25)))
        rec = next(r for r in records(self.out("clip")) if r["k"] == "draw")
        self.assertEqual(rec["scissor"]["user_mode"], "inside")
        res = oracle.check(self.exe, self.packs["probe_2word_16"], self.out("pn2"))
        self.assertTrue(res["ok"], json.dumps(res, indent=1))
        self.assertEqual({k: v["diff"] for k, v in res["passes"].items()}, {"vdp1_fb": 0, "pass_000": 0, "pass_001": 0})

    def test_cli(self):
        r = subprocess.run([sys.executable, str(TOOL / "targets" / "saturn_sh2" / "tools" / "sat_gpu_oracle.py"), "check", "--pack", str(self.packs["add"]),
                            "--exe", str(self.exe), "--out", str(self.out("cli"))], capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("OK", r.stdout)
        bad = subprocess.run([str(self.exe), "--pack", str(self.tmp / "nowhere"), "--out", str(self.out("bad"))], capture_output=True, text=True, timeout=60)
        self.assertEqual(bad.returncode, 3)


if __name__ == "__main__":
    unittest.main()
