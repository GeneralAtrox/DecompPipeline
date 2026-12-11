"""Tests for the offline XeniaRedux pass comparator."""

import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "targets" / "xbox360_ppc" / "port" / "tools"
sys.path.insert(0, str(TOOLS))

import xb_xtr_diff as diff
import xb_xtr_trace as xtr


def record(*args):
    return struct.pack(f"<{len(args)}I", *args)


def raw(*args):
    return struct.pack(f">{len(args)}I", *args)


def packet(header, *args, nested=b""):
    return record(4, 0x1000, len(args) + 1) + raw(header, *args) + nested + record(5)


def command(op, *args, predicated=False, nested=b"", count=None):
    count = len(args) if count is None else count
    return packet(0xC0000000 | (count - 1) << 16 | op << 8 | predicated, *args, nested=nested)


def registers(start, *args):
    return packet((len(args) - 1) << 16 | start, *args)


def section(width):
    return (registers(0x2000, width, 0x10000, 0x10001)
            + registers(0x2104, 15) + registers(0x2200, 0x36, 0x10001)
            + registers(0x2208, 4) + registers(0x2205, 2)
            + registers(0x2081, 0, width | 180 << 16))


def draw(verts=3, predicated=False):
    return command(0x36, verts << 16 | 0x84, predicated=predicated)


def frame(body):
    return record(1) + b"0" * 40 + record(0) + body + record(9, 0)


def runtime_draw(**changes):
    return {
        "k": "draw", "drawn": True, "vs": "deadbeef", "ps": "cafebabe",
        "rt0": {"id": 90, "w": 320, "h": 180, "guest_fmt": 1},
        "rt1": 0, "rt2": 0, "rt3": 0,
        "depth": {"id": 99, "w": 320, "h": 180, "guest_fmt": 1},
        "blend": {"on": 0}, "z": {"on": 1, "func": 3, "write": 1}, "stencil": {"on": 0},
        "write_mask": "f", "cull": "2", "scissor": {"host_on": 0}, "textures": [],
        **changes,
    }


class TestTrace(unittest.TestCase):
    def test_trace_framing_and_shader_loads(self):
        # Literal then overlapping copy. Snapshot words are host-endian.
        snap = b"\x08\x0c" + record(0x10001) + b"\x01\x04"
        blob = (record(10, 0x2001, 2, 0, 1, len(snap)) + snap
                + record(11, 0, 1, 3) + b"abc" + record(8, 1, 2) + b"ab")
        primary = record(0, 0x4000, 1) + raw(0)
        vs, ps = raw(0x11223344), raw(0x88776655)
        read = record(6, 0x2000, 1, 6, 4) + b"\x04\x0c" + ps
        ptr_load = command(0x27, 0xA0002001, 1, nested=read)
        nested = record(2, 0x3000, 0) + ptr_load + draw() + record(3)
        body = primary + packet(0) + section(320) + blob
        body += command(0x2B, 0, 1, 0x11223344) + command(0x3F, 0x3000, count=2, nested=nested)
        events = xtr.parse_xtr(frame(body))  # Single-frame writer stops before the enclosing buffer end.
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["state"]["ucode_hash"], {"vs": xtr.fnv1a(vs), "ps": xtr.fnv1a(ps)})
        self.assertEqual(xtr.fnv1a(b"hello"), 0x4F9F2CAB)
        self.assertEqual(events[0]["targets"][0], (1, 1))

    def test_invalid_frame(self):
        with self.assertRaisesRegex(ValueError, "version 1"):
            xtr.parse_xtr(b"no header")
        with self.assertRaisesRegex(ValueError, "truncated trace payload"):
            xtr.parse_xtr(frame(packet(0x80000000))[:63])
        with self.assertRaisesRegex(ValueError, "inside a packet"):
            xtr.parse_xtr(frame(packet(0x80000000)[:-4]))
        with self.assertRaisesRegex(ValueError, "Snappy copy"):
            xtr.expand(b"\x04\x01\x00", 1, 4)

    def tiled(self, count, later_verts=6, later_mask=None):
        body = section(320) + draw(12) + command(0x50, 0, 0x3F)
        for tile in range(count):
            select = 3 << (tile * 2)
            body += command(0x62, select)
            if tile and later_mask is not None:
                body += command(0x60, later_mask)
            child = registers(0x2081, tile * 320, (tile + 1) * 320 | 180 << 16)
            child += draw(6 if tile == 0 else later_verts)
            body += command(0x3F, 0x4000, count=2, predicated=True,
                            nested=record(2, 0x4000, 0) + child + record(3)
                            if later_mask is None or select & later_mask else b"")
        return xtr.parse_xtr(frame(body + command(0x51, 0, 0xFFFFFFFF) + draw(9)))

    def test_2x_and_3x_tiles_with_nested_draws(self):
        for count in (2, 3):
            with self.subTest(count=count):
                recorded = self.tiled(count)
                events, groups = diff.collapse_tiles(recorded)
                self.assertEqual([e["args"][0] >> 16 for e in events], [12, 6, 9])
                self.assertEqual(diff.collapse_tiles(recorded), (events, groups))
                self.assertEqual(groups[0]["tile_zero_draws"], 1)
                self.assertEqual([b["bit"] for b in groups[0]["later_bins"]], list(range(2, count * 2, 2)))
                self.assertTrue(all(b["first_difference"] is None for b in groups[0]["later_bins"]))
                self.assertEqual(diff.xtr_passes(events)[0]["targets"]["rt0"]["width"], count * 320)

    def test_tile_mismatch_and_predicate_skip_are_reported(self):
        for options, count in (({"later_verts": 9}, 1), ({"later_mask": 3}, 0)):
            with self.subTest(options=options):
                _, groups = diff.collapse_tiles(self.tiled(2, **options))
                self.assertEqual(groups[0]["later_bins"], [{"bit": 2, "draws": count, "first_difference": 0}])
                self.assertFalse(diff.compare([], [], groups)["match"])

    def test_texture_loads_and_resolve_producers(self):
        dst = 0x190000
        fetch = (0xE6, dst | 18, 63 | 31 << 13, 62 << 13, 0, 1 << 9)
        data = raw(*fetch)
        read = record(6, 0x2100, 0, len(data), len(data)) + data
        body = section(320) + draw() + registers(0x2208, 6)
        body += registers(0x2318, 0, dst) + draw() + registers(0x2208, 4)
        body += command(0x2F, 0x2100, 1 << 16, 6, nested=read) + draw()
        events, bins = diff.collapse_tiles(xtr.parse_xtr(frame(body)))
        oracle = diff.xtr_passes(events)
        self.assertEqual([len(p["draws"]) for p in oracle], [1, 1])
        tex = oracle[1]["draws"][0]["textures"]["0"]
        self.assertEqual(tex, {"width": 64, "height": 32, "format": 18, "sign": (1, 2, 3, 0),
                               "exp_adjust": -2, "producer_pass_idx": 0})
        host_tex = {"slot": 0, "id": 3, "guest": "12340000", "w": 64, "h": 32,
                    "guest_fmt": "DXT1", "fetch_w0": "e6", "exp_adjust": -2, "source": "resolve"}
        host = diff.port_passes([runtime_draw(), {"k": "resolve", "done": True, "src": {"id": 90}, "dst": {"id": 3}},
                                runtime_draw(textures=[host_tex])])
        report = diff.compare(oracle, host, bins)
        self.assertTrue(report["match"], report["differences"])
        self.assertEqual(host[1]["draws"][0]["textures"]["0"], tex)
        host_tex.update(fetch_w0="02", guest_fmt="DXN", exp_adjust=0)
        changed = diff.port_passes([runtime_draw(), {"k": "resolve", "done": True, "src": {"id": 90}, "dst": {"id": 3}},
                                   runtime_draw(textures=[host_tex])])
        self.assertEqual({d["field"] for d in diff.compare(oracle, changed)["differences"]},
                         {"textures.0.format", "textures.0.sign", "textures.0.exp_adjust"})

    def test_shader_matching_and_port_state_differences(self):
        shader = xtr.fnv1a(raw(0x11223344))
        data = frame(section(320) + command(0x2B, 0, 1, 0x11223344) + draw())
        oracle = diff.xtr_passes(xtr.parse_xtr(data))
        for hashes in ({}, {"ucode_hash": {"vs": f"{shader:08x}"}}, {"vs_ucode_hash": shader}):
            report = diff.compare(oracle, diff.port_passes([runtime_draw(**hashes)]))
            self.assertTrue(report["match"], report["differences"])
            self.assertEqual("ucode_hash.vs" in report["unavailable_fields"], not hashes)
        changes = runtime_draw(
            ucode_hash={"vs": shader ^ 1}, cull="4", scissor={"host_on": 1, "host_rect": [0, 0, 19, 19]},
            blend={"on": 1}, z={"on": 0}, stencil={"on": 1},
            rt0={"id": 90, "w": 319, "h": 180, "guest_fmt": 2},
            depth={"id": 99, "w": 320, "h": 179, "guest_fmt": 0},
        )
        report = diff.compare(oracle, diff.port_passes([changes, changes]))
        self.assertEqual({d["field"] for d in report["differences"]}, {
            "ucode_hash.vs", "cull", "scissor.on", "blend.on", "z.on", "stencil.on", "draw_count",
            "targets.rt0.width", "targets.rt0.format", "targets.depth.height", "targets.depth.format",
        })

    def test_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            trace, capture = Path(tmp) / "frame.xtr", Path(tmp) / "frame.jsonl"
            trace.write_bytes(frame(section(320) + draw()))
            capture.write_text(json.dumps(runtime_draw()), encoding="utf-8")
            cli = [sys.executable, "-W", "error", str(TOOLS / "xb_xtr_diff.py"), str(trace), str(capture)]
            text = subprocess.run(cli, capture_output=True, text=True, check=True)
            self.assertIn("Passes  XTR 1  Port 1", text.stdout)
            result = subprocess.run([*cli, "--json"], capture_output=True, text=True, check=True)
            self.assertTrue(json.loads(result.stdout)["match"])
            capture.write_text(json.dumps(runtime_draw(cull="4")), encoding="utf-8")
            status = subprocess.run([*cli, "--json"], capture_output=True, text=True)
            self.assertEqual(status.returncode, 1)
            self.assertEqual(json.loads(status.stdout)["differences"][0]["field"], "cull")


class TestRealPortCapture(unittest.TestCase):
    def test_card2_frame(self):
        relative = Path("x360-gfx-card2/final-captures/capture/fcap_04654/frame.jsonl")
        path = next((p for p in (ROOT / ".work" / relative, ROOT.parent.parent / relative) if p.is_file()), None)
        if os.environ.get("XB_XTR_TEST_FRAME"):
            path = Path(os.environ["XB_XTR_TEST_FRAME"])
        if path is None:
            self.skipTest("card 2 frame capture unavailable (set XB_XTR_TEST_FRAME to fcap_04654/frame.jsonl)")
        with path.open(encoding="utf-8") as stream:
            host = diff.port_passes(json.loads(line) for line in stream)
        self.assertEqual(sum(len(p["draws"]) for p in host), 545)
        self.assertEqual(host[0]["targets"]["rt0"]["width"], 1280)
        self.assertEqual(host[0]["draws"][0]["textures"]["1"]["format"], 49)  # DXN
        self.assertIsNone(host[0]["draws"][0]["ucode_hash"]["vs"])
        oracle = diff.xtr_passes(xtr.parse_xtr(frame(section(320) + draw())))
        report = diff.compare(oracle, host)
        first = [d["field"] for d in report["differences"] if d["pass"] == 0]
        self.assertIn("targets.rt0.width", first)
        self.assertIn("draw_count", first)
        self.assertIn("targets.rt0.format", report["unavailable_fields"])
        self.assertIn("ucode_hash.vs", report["unavailable_fields"])


if __name__ == "__main__":
    unittest.main()
