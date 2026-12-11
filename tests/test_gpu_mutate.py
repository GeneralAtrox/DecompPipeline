"""Exercise GPU mutation selection and the isolated build-and-check command.

Nearest existing: test_gpu_oracle_plants.py - checks hand-planted faults with WARP, without source mutation.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from port.tools import gpu_mutate

SCRIPT = Path(gpu_mutate.__file__).resolve()
SHADER = """\
Texture2D<float4> color;
float4 shade(uint flags, float depth, bool cullEnabled) {
    // Ignore comparison >= and masks & 0x32 here.
    uint mode = (flags >> 8u) & 0x1fu;
    float alpha = clamp(depth - 0.25f, 0.0f, 1.0f);
    if (cullEnabled && (depth < alpha || depth <= alpha || depth > alpha ||
                        depth >= alpha || mode == 1u || mode != 3u))
        alpha = -alpha;
    return float4(color.Load(int3(0, 0, 0)).rgb, alpha);
}
"""
RENDERER = (b"unsigned shade(unsigned value) { /* \xe9 */\r\n"
            b"    unsigned mask = value & 0x0fu;\r\n"
            b"    return mask > value || mask < 2; }")

MOCK = """\
import sys
from pathlib import Path

source, work = map(Path, sys.argv[1:])
original = Path('render input.c')
assert work == source.parent and work.parent.parent == Path('scratch copies').resolve()
assert not source.samefile(original)
assert source.name == original.name
(work / 'built').touch(exist_ok=False)
data = source.read_bytes()
if work.name == 'baseline':
    assert data == original.read_bytes()
    raise SystemExit(0)
assert data != original.read_bytes() and data.count(b'\\r\\n') == 2 and b'\\xe9' in data
if b'mask = value |' in data:
    raise SystemExit(2)
if b'mask >= value' in data:
    raise SystemExit(1)
raise SystemExit(0)
"""


class GpuMutationTests(unittest.TestCase):
    def test_seeded_generation_is_single_edit_and_covers_operator_groups(self):
        mutants = list(gpu_mutate.generate(SHADER, seed=13))
        self.assertEqual(mutants, list(gpu_mutate.generate(SHADER, seed=13)))
        self.assertNotEqual(mutants, list(gpu_mutate.generate(SHADER, seed=14)))
        self.assertEqual(mutants[:6], list(gpu_mutate.generate(SHADER, seed=13, limit=6)))
        self.assertEqual([operator for operator, *_ in mutants[:6]], list(gpu_mutate.OPERATORS))
        comparisons = [edits[0] for operator, _, _, edits in mutants if operator == "compare"]
        self.assertEqual({SHADER[start:end]: replacement for start, end, replacement in comparisons},
                         {"<": "<=", "<=": "<", ">": ">=", ">=": ">", "==": "!=", "!=": "=="})
        self.assertTrue(all(first >= 4 and len(edits) == (2 if op == "condition" else 1)
                            for op, first, _, edits in mutants))
        changed = [gpu_mutate.apply(SHADER, edits) for _, _, _, edits in mutants]
        self.assertEqual(len(set(changed)), len(mutants))
        self.assertTrue(any("if (!(cullEnabled" in source for source in changed))
        self.assertTrue(any("depth + 0.25f" in source for source in changed))
        self.assertTrue(any("0.99f" in source for source in changed))
        self.assertTrue(any("& 0x1eu" in source for source in changed))
        self.assertTrue(any(">> 9u" in source for source in changed))

    def setUp(self):
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="gpu mutation test ")))
        self.original = self.work / "render input.c"
        self.original.write_bytes(RENDERER)
        (self.work / "mock oracle.py").write_text(MOCK, encoding="utf-8")
        self.report = self.work / gpu_mutate.REPORT

    def cli(self, *args, oracle='"mock oracle.py" "{src}" "{work}"'):
        command = f'"{sys.executable}" -W error {oracle}'
        return subprocess.run([sys.executable, "-W", "error", SCRIPT, self.original.name, "--copy-dir",
                               "scratch copies", "--cmd", command, *args], cwd=self.work,
                              capture_output=True, text=True, timeout=3, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})

    def test_cli_classifies_mutants_and_reports_exact_survivor_diffs(self):
        result = self.cli("--seed", "7", "--limit", "6")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.original.read_bytes(), RENDERER)
        self.assertEqual(list((self.work / "scratch copies").iterdir()), [])
        report = json.loads(self.report.read_text(encoding="utf-8"))
        self.assertEqual((report["killed"], report["survived"], report["uncompilable"]), (1, 2, 1))
        self.assertEqual(report["kill_rate_pct"], 1 / 3)
        self.assertIn("Mutation kill rate 33.33%", result.stdout)
        self.assertEqual({(m["status"], m["exit_code"]) for m in report["mutants"]},
                         {("killed", 1), ("survived", 0), ("uncompilable", 2)})
        survivors = sorted((m for m in report["mutants"] if m["status"] == "survived"), key=lambda m: m["line"])
        self.assertEqual([(m["file"], m["line"]) for m in survivors], [(self.original.name, 2), (self.original.name, 3)])
        headers = f"--- a/{self.original.name}\n+++ b/{self.original.name}\n"
        self.assertEqual(survivors[0]["diff"], headers + "@@ -2,1 +2,1 @@\n"
                         "-    unsigned mask = value & 0x0fu;\r\n+    unsigned mask = value & 0x0eu;\r\n")
        marker = "\n\\ No newline at end of file\n"
        self.assertEqual(survivors[1]["diff"], headers + "@@ -3,1 +3,1 @@\n"
                         "-    return mask > value || mask < 2; }" + marker +
                         "+    return mask > value || mask <= 2; }" + marker)

    def test_zero_scored_mutants_have_no_rate(self):
        result = self.cli("--limit", "0")
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(self.report.read_text(encoding="utf-8"))
        self.assertIsNone(report["kill_rate_pct"])
        self.assertEqual(report["mutants"], [])

    def test_failed_baseline_invalidates_the_run(self):
        result = self.cli(oracle='-c "raise SystemExit(1)" "{src}"')
        self.assertEqual(result.returncode, 2)
        self.assertIn("clean baseline exited 1", result.stderr)
        self.assertFalse(self.report.exists())
        self.assertEqual(self.original.read_bytes(), RENDERER)


if __name__ == "__main__":
    unittest.main()
