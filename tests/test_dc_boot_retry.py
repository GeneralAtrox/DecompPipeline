"""Boot's retry of a called stub that a short Ghidra limit killed (tools/AutoOnboard/onboard_dc_rejudge.py retry_kill,
retry_list): the retry takes the limit the press has left (RETRY_KILL_S at most) and runs when that is at least
RETRY_FACTOR times the limit that killed the stub. PenPen, laptop2, 2026-12-09: a press left the prepare about 1,273 s,
the retry asked for 1,500 s plus MIN_S and never ran, so three stubs killed at 300 s stayed stubs at every boot.
failed_stubs: a called stub with a harness and a port-form FAIL row goes back to prepare_list, which prepares it anew when
its harness is not current (PenPen 8c13e9ac and 8c13ecbc: stale harnesses whose vectors today's oracle rejects, R8).
last_stubs: with the gap boot pending or failed, the gate's log gives the called stubs (the first of the whole run's).
Run: python -W error tests/test_dc_boot_retry.py.
"""
import json
import pathlib
import sys
import tempfile
import types
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools" / "AutoOnboard"))
sys.path.insert(0, str(ROOT))
import onboard_dc_bootsplit as BS  # noqa: E402
import onboard_dc_rejudge as R  # noqa: E402

REFS = {"8c141a88": {"kind": "timeout", "kill_s": 300}, "8c0cffae": {"kind": "timeout", "kill_s": 300},
        "8c000001": {"kind": "timeout", "kill_s": 1213},  # killed again at a retry's own limit: final
        "8c000002": {"kind": "timeout", "kill_s": 60},    # has a harness now
        "8c000003": {"kind": "error", "kill_s": 60},      # not a kill
        "8c000004": {"kind": "timeout", "kill_s": 60}}
CALLED = ["8c141a88", "8c000001", "8c000002", "8c000003", "8c0cffae", "8c141a88", "8c000004"]


class Retry(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = pathlib.Path(self.tmp.name)
        (self.ws / "harness" / "8c000002").mkdir(parents=True)
        (self.ws / "harness" / "8c000002" / "meta.json").write_text("{}", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def pick(self, b):
        return R.retry_list(REFS, CALLED, self.ws, R.retry_kill(b))

    def test_press_bound_fits(self):
        """The PenPen press: 1,273 s left; the 300 s kills are retried at 1,213 s, in call order, once each."""
        self.assertEqual(R.retry_kill(1273), 1273 - R.MIN_S)
        self.assertEqual(self.pick(1273), ["8c141a88", "8c0cffae", "8c000004"])

    def test_capped(self):
        self.assertEqual(R.retry_kill(1800), R.RETRY_KILL_S)
        self.assertEqual(self.pick(1800), ["8c141a88", "8c0cffae", "8c000004"])

    def test_short_press(self):
        """Too little left to double a 300 s kill: only the 60 s kill is tried; none when even that does not fit."""
        self.assertEqual(self.pick(400), ["8c000004"])
        self.assertEqual(self.pick(150), [])

    def test_retry_killed_is_final(self):
        """A stub killed at a retry's limit is never picked again, at any press's limit."""
        for b in (400, 1273, 1800, 10000):
            self.assertNotIn("8c000001", self.pick(b))

    def test_failed_stubs(self):
        """Called stubs with harness metadata and FAIL or NEEDS_INPUTS are selected once in call order.
        Passing, uncalled or missing-harness rows are left out."""
        self.assertEqual(R.failed_stubs(self.ws, CALLED), [])
        txd = self.ws / "translated_port"
        txd.mkdir()
        for a in ("8c13e9ac", "8c13ecbc", "8c000005"):
            (self.ws / "harness" / a).mkdir()
            (self.ws / "harness" / a / "meta.json").write_text("{}", encoding="utf-8")
        rows = [{"addr": "8c13ecbc", "verdict": "FAIL"}, {"addr": "8c13e9ac", "verdict": "NEEDS_INPUTS"},
                {"addr": "8c000002", "verdict": "PASS"}, {"addr": "8c141a88", "verdict": "FAIL"},
                {"addr": "8c000005", "verdict": "FAIL"}]
        (txd / "results_translated_sp_PenPen_all.json").write_text(json.dumps(rows), encoding="utf-8")
        called = ["8c13e9ac", "8c000002", "8c141a88", "8c13ecbc", "8c13e9ac"]
        self.assertEqual(R.failed_stubs(self.ws, called), ["8c13e9ac", "8c13ecbc"])

    def test_last_stubs_gate_log(self):
        """A gap boot that died (its deadline passed, no port.log): the gate's STUB lines; then the whole log's."""
        ctx, r = types.SimpleNamespace(project=self.ws), BS.rdir(self.ws / "port")
        self.assertEqual(R.last_stubs(ctx), [])
        r.mkdir(parents=True)
        (r / BS.MARK).write_text(json.dumps({"state": "pending", "started": 0, "deadline": 1, "gate_vb": 600}),
                                 encoding="utf-8")
        gate = ["STUB #1 8c13ecbc fn_8c13ecbc", "STUB #2 8c01de5e fn_8c01de5e",
                "EXIT: --stop-at reached after 600 vertical blanks"]
        (r / BS.GATE_LOG).write_text("\n".join(gate) + "\n", encoding="utf-8")
        self.assertEqual(R.last_stubs(ctx), ["8c13ecbc", "8c01de5e"])
        (r / BS.MARK).write_text(json.dumps({"state": "complete"}), encoding="utf-8")
        (r / "port.log").write_text("\n".join(gate[:2] + ["STUB #3 8c0b0850 fn_8c0b0850"]) + "\n", encoding="utf-8")
        self.assertEqual(R.last_stubs(ctx), ["8c13ecbc", "8c01de5e", "8c0b0850"])


if __name__ == "__main__":
    unittest.main()
