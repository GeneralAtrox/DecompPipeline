import hashlib
import json
from pathlib import Path
import struct
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "AutoOnboard"))
import onboard_dc_bootsplit as BS  # noqa: E402
import onboard_dc_checks as checks  # noqa: E402
import onboard_prove as prove  # noqa: E402
import onboard_remote as remote  # noqa: E402


def rgb_png(pixel):
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes([0, pixel, 0, 0]))) + chunk(b"IEND", b""))


class BootTruthTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project = Path(tmp.name)
        self.port = self.project / "port"
        self.run_dir = BS.rdir(self.port)
        self.run_dir.mkdir(parents=True)
        self.stage = self.project / ".work" / "onboard"
        self.stage.mkdir(parents=True)

    def test_scene_counters_and_fallback(self):
        log = self.run_dir / "port.log"
        log.write_text("ta: scene 0\nta: scene 2\nta: scene 2\n", encoding="utf-8")
        self.assertEqual(BS.port_log_facts(log)["scenes"], 3)
        with log.open("a", encoding="utf-8") as out:
            out.write("kamui_ta: vblank 300: 140 scenes drawn, 10 DMAs\n"
                      "kamui_ta: vblank 4800: 2341 scenes drawn, 20 DMAs\n")
        self.assertEqual(BS.port_log_facts(log)["scenes"], 2341)
        self.assertEqual(BS.port_log_facts(self.run_dir / "missing.log")["scenes"], 0)

    def test_gap_run_publishes_atomically_before_or_after_gate_verdict(self):
        path = self.stage / "boot.json"
        gate_log = self.run_dir / BS.GATE_LOG
        bdir = self.port / "build" / BS.BOOT_DIR
        bdir.mkdir()
        (bdir / "port.map").touch()
        fault = "FAULT c0000005 at 00ff00ff (read 93000000)"

        def run(cmd, seconds, cwd=None, log=None):
            if log:
                log.write_text("symbolized log", encoding="utf-8")
                return 0, ""
            (cwd / "port.log").write_text("STUB #1 8c010000 pending_fn\n"
                                          "tx: call 0c09b48c from port.exe+1234: no host function\n"
                                          "kamui_ta: vblank 1200: 1087 scenes drawn\n" + fault + "\n", encoding="utf-8")
            return 3, ""

        cfg = {"disc": "test.cue", "fsca_table": None, "must_work": None}
        modules = {"build": SimpleNamespace(run=run),
                   "game_config": SimpleNamespace(find_game=str, load=lambda _: cfg)}
        for gate_first in (True, False):
            with self.subTest(gate_first=gate_first):
                path.unlink(missing_ok=True)
                BS._mark(self.port, state="pending")
                verdict = {"console": "dreamcast", "status": "ok", "message": "gate passed", "launch": {"dir": "port"},
                           "numbers": {"vertical blanks": 600, **BS.pending_nums(gate_log)},
                           "paths": {"port.log": str(gate_log)}}
                if gate_first:
                    BS.save_boot(self.project, verdict)
                replaced = []
                real_replace = BS.os.replace

                def replace(src, dest):
                    if dest == path:
                        replaced.append(json.loads(path.read_text(encoding="utf-8")) if path.exists() else None)
                        self.assertEqual(Path(src).parent, path.parent)
                        self.assertEqual(json.loads(Path(src).read_text(encoding="utf-8"))["numbers"]["deep_fault"], fault)
                    return real_replace(src, dest)

                with patch.dict(sys.modules, modules), patch.object(BS.os, "replace", side_effect=replace), \
                        patch.object(checks, "start_check", return_value=({"non_black_frame": True}, {})):
                    self.assertEqual(BS.gap_run(self.port, 170, ["--stop-at", "4800"], "Test"), 0)
                    if not gate_first:
                        self.assertFalse(path.exists())
                        BS.save_boot(self.project, verdict)
                self.assertEqual(len(replaced), 1)
                if gate_first:
                    self.assertEqual(replaced[0]["numbers"]["stubs hit"], "pending (gap boot)")
                result = json.loads(path.read_text(encoding="utf-8"))
                self.assertEqual(result["status"], "ok")
                self.assertEqual(result["launch"], {"dir": "port"})
                self.assertIn(fault, result["message"])
                self.assertEqual(result["numbers"], {
                    "stubs hit": 1, "first stubs": "8c010000 pending_fn", "gap boot": "complete",
                    "no_host_calls": 1, "deep_vb": 1200, "deep_exit": "no EXIT line (rc 3)", "deep_fault": fault,
                    "scenes drawn": 1087, "non_black_frame": True, "vertical blanks": 600})
                self.assertEqual(BS.gap_evidence(self.project)["port_sym.log"], "port/build/onboard_run/port_sym.log")

    def test_remote_wait_observes_budget_and_report_publisher(self):
        with patch.object(BS, "read_pid", return_value=12) as pid, \
                patch.object(BS, "state", side_effect=["pending", "complete", "complete"]), \
                patch.object(BS, "_alive", side_effect=[True, False]), patch.object(BS.time, "sleep") as sleep:
            BS.wait_in_press(self.port, 239)
            pid.assert_not_called()
            BS.wait_in_press(self.port, 240)
            self.assertEqual(sleep.call_count, 2)

    def test_remote_copy_brings_deep_artifacts_and_localizes_paths(self):
        evidence = {"port_sym.log": "port/build/onboard_run/port_sym.log", "gaps": ".work/onboard/GAPS.md",
                    "picture frame": ".work/onboard/start_check/picture.png"}
        boot = {"paths": dict.fromkeys(evidence, "remote-only")}

        def fetch(host, remote_dir, names, local_dir):
            self.assertEqual(host, "laptop2")
            self.assertTrue(remote_dir.startswith("D:/games/Test/"))
            local_dir.mkdir(parents=True, exist_ok=True)
            for name in names:
                (local_dir / name).write_text(name, encoding="utf-8")

        with patch.object(remote, "fetch", side_effect=fetch):
            self.assertIsNone(remote.bring_gap_evidence(self.project, "laptop2", "D:/games/Test", boot, evidence))
        for key, relative in evidence.items():
            path = self.project / relative
            self.assertEqual(boot["paths"][key], str(path))
            self.assertEqual(path.read_text(encoding="utf-8"), path.name)

    def test_headless_check_matches_vblanks_not_rendered_frame_numbers(self):
        def run(cmd, **kwargs):
            out = Path(cmd[cmd.index("--dump-dir") + 1])
            pressed = "--input" in cmd
            self.assertIn("--headless", cmd)
            self.assertNotIn("--window", cmd)
            self.assertEqual(cmd[cmd.index("--vmu") + 1], "A1")
            self.assertEqual(Path(cmd[cmd.index("--data-directory") + 1]), out / "data")
            if pressed:
                self.assertIn("A@300+10,START@600+10", cmd[-1])
            frame = 192 if pressed else 195
            (out / f"frame_{frame:06d}.png").write_bytes(rgb_png(40 if pressed else 0))
            (out / "port.log").write_text(f"gfx: frame {frame} dumped (vblank 423)\n", encoding="utf-8")
            return SimpleNamespace(returncode=0)

        with patch.object(checks.subprocess, "run", side_effect=run) as command:
            nums, paths = checks.start_check(self.port / "port.exe", self.project / "disc.gdi", self.stage / "frames",
                                             advance=False, save_state=False)
        self.assertEqual(command.call_count, 2)
        self.assertTrue(nums["non_black_frame"])
        self.assertTrue(nums["start_responds"])
        self.assertEqual((nums["start_press_vb"], nums["start_compare_vb"]), (300, 423))
        self.assertEqual(Path(paths["start frame pressed"]).read_bytes(), rgb_png(40))
        idle = Path(paths["start frame idle"])
        self.assertEqual(idle.read_bytes(), rgb_png(0))
        self.assertEqual(checks.response_frame({425: idle}, {423: Path(paths["start frame pressed"])}), (None, None))

    def test_prove_uses_dreamcast_launch_and_optional_image(self):
        (self.stage / "boot.json").write_text(json.dumps({"console": "dreamcast", "status": "ok",
            "launch": {"dir": "port/build/test", "args": ["--vmu", "A1"]}}), encoding="utf-8")
        exe, args, img, _ = prove.build_of(self.project)
        self.assertEqual(exe, self.port / "build/test/port.exe")
        self.assertEqual(args, ["--vmu", "A1"])
        self.assertEqual(prove.build_of(self.project, "saturn")[0].name, "game.exe")
        exe.parent.mkdir(parents=True)
        exe.touch()
        data = rgb_png(20)

        def bounded(cmd, seconds, why, changed, log):
            self.assertEqual(cmd[0], exe)
            self.assertNotIn("--image", cmd)
            self.assertEqual(cmd[cmd.index("--stop-at") + 1], "750")
            (Path(cmd[cmd.index("--dump-dir") + 1]) / "frame_000300.png").write_bytes(data)
            return 0

        ref = {"vb": 300, "sha": hashlib.sha256(data).hexdigest(), "input": None}
        with patch.object(prove, "bounded", side_effect=bounded):
            self.assertTrue(prove.check_title(self.project, ref, 30, self.stage, 750)["ok"])
        img.touch()
        self.assertEqual(prove.image_args(img), ["--image", img])
