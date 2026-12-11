"""Exercise GPU evidence through the official scorecard gates."""
import json
import tempfile
import unittest
from pathlib import Path

from tools import scorecard


class ScorecardGpuTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.spec = json.loads(scorecard.SPEC.read_text(encoding="utf-8"))
        self.sources = scorecard.sd.Sources(self.root)

    def write(self, path, data=""):
        path = self.root / path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data, encoding="utf-8")
        return path

    def test_toolset_requires_shared_tool_and_console_adapter_and_replay(self):
        def gpu_toolset(key):
            stages = scorecard.gate_toolset(self.sources, self.spec, self.spec["consoles"][key], self.root)
            return next(check for check in stages if check["name"] == "gpu_oracle")

        self.write("port/runtime/sh4_rt.c")
        self.write("targets/dreamcast_sh4/tools/dc_gpu_oracle.py")
        self.assertEqual(gpu_toolset("dreamcast")["status"], "fail")
        self.write("port/tools/gpu_oracle.py")
        self.assertIn("port/pvr/pvr_gpu_replay.c", gpu_toolset("dreamcast")["missing"])
        self.write("port/pvr/pvr_gpu_replay.c")
        self.assertEqual(gpu_toolset("dreamcast")["status"], "pass")
        self.assertEqual(gpu_toolset("saturn")["status"], "fail")
        self.assertEqual(gpu_toolset("xbox")["status"], "fail")
        self.write("targets/gamecube_ppc/port/runtime/gc_gx_pack.c")
        self.write("targets/gamecube_ppc/port/runtime/gc_gpu_replay.c")
        self.assertEqual(gpu_toolset("gamecube")["status"], "pass")
        self.write("targets/xbox360_ppc/port/tools/xb_gpu_pack.py")
        self.assertEqual(gpu_toolset("xbox360")["status"], "fail")

    def test_gate2_reads_reference_game_reports(self):
        game = Path(self.spec["consoles"]["saturn"]["roots"][0])
        workspace = game / "decomp" / "main"
        port_report = game / "port" / "state" / "gpu_oracle.json"
        workspace_report = workspace / "state" / "gpu_oracle.json"

        def gpu_verified():
            card = scorecard.scorecard(self.spec, self.sources, self.root, ["saturn"], scope=False)
            return next(check for check in card["saturn"]["gates"][1]["checks"] if check["name"] == "gpu_verified")

        self.assertEqual(gpu_verified()["status"], "unmeasured")
        self.write(workspace / "project.json", '{"target": "saturn_sh2"}')
        self.write(workspace / "state" / "ledger.json", "{}")
        self.write(game / "port" / "game.json", "{}")
        self.assertEqual(gpu_verified()["status"], "unmeasured")
        report = self.write(port_report, json.dumps(dict(format="gpu_oracle_result_v1", ok=True,
                                                          verification_kind="independent_oracle")))
        verified = gpu_verified()
        self.assertEqual(verified["status"], "pass")
        self.assertIn(str(report), verified["source"])
        cases = [
            ('{"result": "PASS", "pass": true, "verification_kind": "independent_oracle"}', "pass"),
            ('{"result": "PASS", "pass": true, "verification_kind": "self_replay_roundtrip"}', "partial"),
            ('{"format": "gpu_oracle_result_v1", "ok": true, "verification_kind": "self_replay_roundtrip"}', "partial"),
            ('{"result": "PASS", "pass": true}', "unmeasured"),
            ('{"result": "FAIL", "pass": false}', "fail"),
            ('{"result": "ERROR", "error": "replay failed"}', "fail"),
            ('{"result":', "unmeasured"),
            ('{"pass": 1}', "unmeasured"),
            ('{"result": "PASS", "pass": true, "verification_kind": "independent_oracle", "game": "synthetic"}', "partial"),
            ('{"result": "PASS", "pass": true, "verification_kind": "independent_oracle", "scope": "synthetic-only"}', "partial"),
            ('{"result": "PASS", "pass": true, "verification_kind": "independent_oracle", "game": "robo-pit"}', "partial"),
            ('{"result": "PASS", "pass": true, "verification_kind": "independent_oracle", "game": "dragon-force"}', "pass"),
            ('{"result": "PASS", "pass": true, "verification_kind": "independent_oracle", "warp": false}', "partial"),
            ('{"format": "gpu_oracle_result_v1", "ok": true, "verification_kind": "independent_oracle", '
             '"records": {"vdp1_draws": 1}, "renderer": "kit GPU renderer on WARP"}', "partial"),
            ('{"format": "gpu_oracle_result_v1", "ok": true, "verification_kind": "independent_oracle", '
             '"records": {"vdp1_draws": 576}, "renderer": "kit CPU renderer"}', "partial"),
            ('{"format": "gpu_oracle_result_v1", "ok": true, "verification_kind": "independent_oracle", '
             '"passes": {"pass_001": {"skipped": "mosaic"}}}', "partial"),
            ('{"format": "gpu_oracle_result_v1", "ok": false, "status": "unsupported", '
             '"verification_kind": "independent_oracle"}', "partial"),
            ('{"format": "gpu_oracle_result_v1", "ok": true, "verification_kind": "independent_oracle", "game": '
             '"dragon-force", "records": {"vdp1_draws": 576}, "renderer": "kit GPU renderer on WARP"}', "pass"),
        ]
        for data, status in cases:
            with self.subTest(status=status, data=data):
                self.write(workspace_report, data)
                verified = gpu_verified()
                self.assertEqual(verified["status"], status)
                self.assertIn(str(self.root / workspace_report), verified["missing"] or verified["source"])


if __name__ == "__main__":
    unittest.main()
