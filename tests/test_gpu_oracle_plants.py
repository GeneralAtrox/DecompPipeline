"""Exercise nine GPU faults against independent pixel and normalized-state references.

Nearest existing: test_xb_visual_gate.py - checks screenshot metrics without WARP, draw prefixes or repair packs.
"""
import hashlib
import io
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "port" / "tools"
sys.path[:0] = [str(ROOT), str(TOOLS)]
from core import toolcfg
from dpimg import Image
from gpu_compare import compare
from gpu_coverage import coverage
from gpu_oracle import main as oracle_main

HLSL = """
Texture2D tex0 : register(t0);
SamplerState samp : register(s0);
cbuffer Light : register(b0) { float4 diffuse; };
float4 vs(uint i : SV_VertexID) : SV_Position { return float4((i & 1) ? 1 : -1, (i & 2) ? -1 : 1, 0, 1); }
float4 clean(float4 p : SV_Position) : SV_Target { return tex0.Load(int3(p.xy, 0)); }
uint4 logic(float4 p : SV_Position) : SV_Target { return (uint4)round(clean(p) * 255) ^ uint4(85, 85, 85, 0); }
float4 alpha(float4 p : SV_Position) : SV_Target { return float4(clean(p).rgb, 1); }
float4 dark(float4 p : SV_Position) : SV_Target { return clean(p) * diffuse; }
float4 bleed(float4 p : SV_Position) : SV_Target { return tex0.Sample(samp, (p.xy + float2(0.5, 0)) / 64); }
float4 zero_depth() : SV_Target { return float4(0, 0, 0, 1); }
float4 hdr(float4 p : SV_Position) : SV_Target { return clean(p) * float4(1, 1, 1, 1.5); }
float4 swizzle(float4 p : SV_Position) : SV_Target { return clean(p).bgra; }
struct Outputs { float4 color : SV_Target0; float4 aux : SV_Target1; };
Outputs mrt(float4 p : SV_Position) { Outputs r; r.color = r.aux = clean(p); return r; }
"""
PLANTS = {
    "ignored_logic_op": ("logic", {"clear_rgba": 0x55555500, "rt_uint": 1}, "pass_001.png", "blend.logic_op"),
    "opaque_alpha": ("alpha", {}, "pass_001.png", None),
    "lighting_channel": ("dark", {}, "pass_001.png", None),
    "half_texel": ("bleed", {"filter": 0x14, "wrap_u": 1}, "pass_001.png", None),
    "zero_depth": ("zero_depth", {}, "pass_003.png", "stats.pct_zero"),
    "hdr_leak": ("hdr", {}, "pass_001.png", "stats.pct_over_1"),
    "missing_mrt": ("clean", {"targets": 2, "out_target": 1}, "pass_002.png", None),
    "texture_swizzle": ("swizzle", {}, "pass_001.png", "textures[0].fmt"),
    "small_localized_defect": (None, {}, "pass_001.png", None),
}


def save_json(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")


def frame_draw(pid, bbox, w, h):
    return {"k": "draw", "pass_id": pid, "prim": "triangle_strip", "vtx_count": 4,
            "target": {"w": w, "h": h, "fmt": "rgba8_unorm"}, "viewport": [0, 0, w, h, 0, 1],
            "scissor": [0, 0, w, h], "blend": {"enable": False, "src_rgb": "one", "dst_rgb": "zero",
                "op_rgb": "add", "src_a": "one", "dst_a": "zero", "op_a": "add", "logic_op": "xor", "write_mask": 15},
            "depth": {"enable": False, "write": False, "func": "always", "bias": 0.0},
            "alpha_test": {"enable": False, "func": "always", "ref": 0}, "cull": "none", "prog_hash": "deadbeef",
            "textures": [{"slot": 0, "fmt": "rgba8", "w": 64, "h": 64, "mips": 1, "wrap": ["clamp", "clamp"],
                          "filter": "point", "sha256": hashlib.sha256(b"plant").hexdigest()}],
            "bbox_px": bbox, "nan_inf": 0}


def capture(pack, out, limit, fault=None):
    out.mkdir(parents=True, exist_ok=True)
    active = fault if limit >= 3 else None
    manifest = json.loads((pack / "manifest.json").read_text(encoding="utf-8"))
    w, h = manifest["width"], manifest["height"]
    stats = dict(min=0, max=1, mean=0.4, pct_zero=1, pct_over_1=0, nan_inf=0)
    rows = [{"k": "clear", "pass_id": 0}]
    for i in range(1, limit + 1):
        row = frame_draw(int(i > 1), [0, 0, 16, 16] if i < 3 else [0, 0, w, h], w, h)
        if i == 5:
            row = dict(k="skip", pass_id=1, reason="empty draw", expected=True)
        if i == 3 and active == "ignored_logic_op":
            row["blend"]["logic_op"] = "none"
        if i == 3 and active == "texture_swizzle":
            row["textures"][0]["fmt"] = "bgra8"
        rows.append(row)
        if i == 1:
            rows.append(dict(k="copy", pass_id=0, kind="color", dst_png="pass_000.png", stats=stats))
    for index in range(1, 4):
        current = stats.copy()
        if active == "zero_depth" and index == 3:
            current.update(max=0, mean=0, pct_zero=100)
        if active == "hdr_leak" and index == 1:
            current.update(max=1.5, pct_over_1=12.5)
        rows.append({"k": "copy", "pass_id": 1, "kind": "depth" if index == 3 else "color",
                     "dst_png": f"pass_{index:03}.png", "stats": current})
    rows.append({"k": "present", "pass_id": 1})
    (out / "frame.jsonl").write_text("".join(json.dumps(dict(n=n, **r)) + "\n" for n, r in enumerate(rows)),
                                   encoding="utf-8")
    for name in ("pass_000.png", "pass_001.png", "pass_002.png", "pass_003.png", "final.png"):
        bad = active and PLANTS[active][2] == ("pass_001.png" if name == "final.png" else name)
        shutil.copyfile(pack / (f"{active}.png" if bad else "good.png"), out / name)
    save_json(out / "summary.json", {"draws": limit})


@unittest.skipUnless(os.name == "nt", "D3D11 WARP requires Windows")
class GpuOraclePlants(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.work = Path(cls.enterClassContext(tempfile.TemporaryDirectory(prefix="gpu-oracle-")))
        cfg = toolcfg.load(ROOT)
        bat = toolcfg.need(cfg, "vcvars")
        loaded = subprocess.run(toolcfg.vcvars_command(bat, cfg), capture_output=True, text=True, timeout=60)
        env = dict(line.split("=", 1) for line in loaded.stdout.splitlines() if "=" in line and not line.startswith("="))
        toolcfg.loaded(loaded.returncode, env, bat, cfg)
        cl = shutil.which("cl", path=next(v for k, v in env.items() if k.upper() == "PATH"))
        cls.unit_exe = cls.work / "unit.exe"
        cmd = [cl, "/nologo", "/W4", "/WX", TOOLS / "gpu_unit_d3d11.c", f"/Fe{cls.unit_exe}",
               "d3d11.lib", "d3dcompiler.lib", "dxgi.lib"]
        subprocess.run(cmd, cwd=cls.work, env=env, check=True, timeout=60)
        cls.hlsl = cls.work / "plant.hlsl"
        cls.hlsl.write_text(HLSL, encoding="utf-8")
        cls.cb = cls.work / "cb.bin"
        cls.cb.write_bytes(struct.pack("<4f", 0.25, 0.25, 0.25, 1.0))
        cls.tex = cls.work / "tex.rgba"
        y, x = np.indices((64, 64))
        rgba = np.stack((np.where(x < 32, 232, 32), 96 + y, 48 + x, np.where(x < 32, 255, 0)), axis=-1).astype(np.uint8)
        cls.tex.write_bytes(rgba.tobytes())
        cls.pack, cls.ref = cls.work / "pack", cls.work / "ref"
        (cls.pack / "mem").mkdir(parents=True)
        (cls.pack / "stream.bin").write_bytes(b"synthetic GPU commands")
        shutil.copyfile(cls.tex, cls.pack / "mem" / "tex.rgba")
        save_json(cls.pack / "manifest.json", dict(format="gpu_pack_v1", console="gamecube", game="plants", scene="quad",
                  frame=9, width=64, height=64, stream="stream.bin", blobs=[dict(name="mem/tex.rgba", addr="0x0",
                  size=rgba.nbytes, sha256=hashlib.sha256(rgba.tobytes()).hexdigest())]))
        Image.fromarray(rgba).save(cls.pack / "good.png")
        capture(cls.pack, cls.ref, 5)
        for i in range(1, 6):
            capture(cls.pack, cls.ref / "prefixes" / f"draw_{i}", i)

    @classmethod
    def unit_args(cls, ps, state, out):
        state_file = cls.work / f"{out.stem}.json"
        save_json(state_file, state)
        return ["--hlsl", cls.hlsl, "--vs", "vs", "--ps", ps, "--state", state_file, "--cb", cls.cb,
                "--tex0", cls.tex, "--out", out]

    def oracle(self, mode, *args, fault=None, status=0):
        self.replay_calls = []
        def run_replay(exe, pack, out, max_draw=5):
            self.replay_calls.append(max_draw)
            capture(pack, out, max_draw, fault)

        output = io.StringIO()
        if mode in ("replay", "bisect"):
            args += ("--replay-exe", "mock")
        with patch("gpu_bisect.run_replay", run_replay), redirect_stdout(output):
            code = oracle_main([mode, *map(str, args)])
        self.assertEqual(code, status, output.getvalue())
        return json.loads(output.getvalue())

    def test_unit_matches_independent_reference(self):
        for ps, state, ext in (("clean", {}, "rgba"), ("logic", {"logic_op": 11, "clear_rgba": 0x55555500}, "png"),
                               ("mrt", {"targets": 2, "out_target": 1}, "png")):
            with self.subTest(shader=ps):
                args = self.unit_args(ps, state, self.work / f"unit_{ps}.{ext}")
                self.oracle("unit", "--unit-exe", self.unit_exe, "--ref", self.tex, *args)
        self.oracle("unit", "--unit-exe", self.unit_exe, "--ref", self.tex, "--heatmap", self.work / "unit_diff.png",
                    *self.unit_args("alpha", {}, self.work / "unit_bad.png"), status=1)

    def test_clean_replay_state_and_coverage_ledger(self):
        result = self.oracle("replay", "--pack", self.pack, "--ref", self.ref, "--out", self.work / "clean")
        self.assertEqual(len(result["images"]), 5)
        self.assertEqual(result["verification_kind"], "independent_oracle")
        self.oracle("state", "--ref", self.ref, "--cand", result["candidate"])
        other = self.work / "other"
        shutil.copyfile(self.pack / "good.png", self.pack / "texture_swizzle.png")
        capture(self.pack, other, 5, "texture_swizzle")
        save_json(other / "summary.json", {"format": "port_frame_capture_v1"})
        own = self.oracle("bisect", "--pack", self.pack, "--ref", other, "--cand", other)
        self.assertEqual(own["verification_kind"], "self_replay_roundtrip")
        reports = [self.work / f"{name}.json" for name in ("independent", "self")]
        for path, report in zip(reports, (result, own)):
            save_json(path, report)
        ledger = coverage([self.ref / "frame.jsonl", other / "frame.jsonl"], reports)
        self.assertEqual((ledger["total_states"], ledger["verified_states"], ledger["coverage_pct"]), (2, 1, 50.0))
        self.assertEqual((ledger["skipped_draws"], ledger["skip_reasons"]), (2, {"empty draw": 2}))
        self.assertEqual([state[-1] for state in ledger["unverified_states"]], [((0, "bgra8"),)])

    def test_all_nine_plants_fail_at_draw_three(self):
        for fault, (shader, state, image, field) in PLANTS.items():
            with self.subTest(fault=fault):
                pack, ref = self.pack, self.ref
                if shader:
                    subprocess.run([self.unit_exe, *self.unit_args(shader, state, pack / f"{fault}.png")],
                                   check=True, timeout=60)
                else:
                    pack, ref = self.small_defect_capture(fault)
                result = self.oracle("replay", "--pack", pack, "--ref", ref, "--out", self.work / fault,
                                     fault=fault, status=1)
                first = result["first_failure"]
                self.assertEqual((first["pass_id"], first["pass_draw"], first["draw_index"], first["image"]), (1, 2, 3, image))
                if field:
                    self.assertEqual(first["field"], field)
                else:
                    self.assertEqual(first["attribution"], "prefix")
                    self.assertTrue(first["bbox_scores"])
                if fault == "half_texel":
                    self.assertIn("uv_border_step", next(p["failures"] for p in result["images"] if p["image"] == image))
                if not shader:
                    scores = next(p for p in result["images"] if p["image"] == image)
                    self.assertEqual((scores["failures"], scores["max_interior_cluster_px"]), (["interior_cluster"], 80))
                self.assertEqual(self.replay_calls[0], 5)
                self.assertIn(2, self.replay_calls[1:])
                repair = Path(result["repair_pack"])
                self.assertEqual(repair.name, "plants_f9_d3")
                self.assertEqual({p.name for p in repair.iterdir()},
                                 {"manifest.json", "draw.json", "ref_crop.png", "cand_crop.png", "diff_heatmap.png"})
                if fault == "opaque_alpha":
                    bbox = self.oracle("bisect", "--pack", pack, "--ref", ref, "--cand", result["candidate"],
                                       "--ref-prefixes", self.work / "absent", status=1)["first_failure"]
                    self.assertEqual((bbox["attribution"], bbox["draw_index"]), ("bbox_overlap", 3))

    def small_defect_capture(self, fault):
        pack, ref = self.work / "large_pack", self.work / "large_ref"
        shutil.copytree(self.pack, pack, ignore=shutil.ignore_patterns("*.png"))
        manifest = pack / "manifest.json"
        save_json(manifest, json.loads(manifest.read_text(encoding="utf-8")) | dict(width=640, height=480))
        scene = np.full((480, 640, 4), (90, 90, 90, 255), dtype=np.uint8)
        scene[60:84, 80:100] = (140, 140, 140, 191)
        edge = scene.copy()
        edge[60:84, 79] = (115, 115, 115, 223)
        self.assertEqual(compare(scene, edge)["failures"], [])
        bad = scene.copy()
        bad[26:34, 35:45] = (110, 90, 90, 0)
        Image.fromarray(scene).save(pack / "good.png")
        Image.fromarray(bad).save(pack / f"{fault}.png")
        capture(pack, ref, 5)
        for i in (2, 3, 5):
            capture(pack, ref / "prefixes" / f"draw_{i}", i)
        return pack, ref


if __name__ == "__main__":
    unittest.main()
