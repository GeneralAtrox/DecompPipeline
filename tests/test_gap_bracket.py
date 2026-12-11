import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest

from tools import gap_bracket as bracket


class GapBracketTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.game = self.root / "DreamCast" / "TestGame"
        self.ws = self.game / "decomp"
        self.port = self.game / "port"
        self.addrs = [f"8c0100{i:02x}" for i in range(0, 26, 2)]
        self.write_json(self.ws / "project.json", {"name": "Test Game", "target": "dreamcast_sh4"})
        self.write_json(self.ws / bracket.CATALOG, {"functions": [{"addr": a} for a in self.addrs]})

    def write(self, path, content):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def write_json(self, path, content):
        return self.write(path, json.dumps(content))

    def test_partitions_functions_by_evidence(self):
        raw, readable, low, no_vectors, missing, failed, native, sdk, imp, no_proof, changed, stub, port_pass = self.addrs
        self.write(self.ws / "matched" / f"{raw}.c", "/* C */")
        self.write(self.ws / "readable/src" / f"{readable}.c", "/* judged readable C with machine names */")
        self.write_json(self.ws / "state/readable.json", {
            readable: {"status": "readable", "attempts": [{"verdict": "PASS"}], "readable_by": "machine"}})
        self.write_json(self.ws / "state/ledger.json", {"functions": {
            raw: {"status": "matched", "verdict_detail": "PASS"},
            low: {"status": "matched", "verdict_detail": "PASS", "proof": {"state": "matched_low_coverage"}},
            failed: {"status": "queued", "translated_fail": {"att": {
                "verdict": "FAIL", "stage": "compare", "dev_failing": 0, "dev_total": 48,
                "hidden_failing": 1, "hidden_total": 48}}},
            stub: {"status": "matched", "verdict_detail": "PASS"},
        }})
        self.write_json(self.ws / bracket.CATALOG, {"functions": [
            {"addr": a, "kind": "import" if a == imp else "function"} for a in self.addrs]})
        for a in (failed, no_proof, no_vectors):
            self.write_json(self.ws / "harness" / a / "meta.json", {})
        self.write_json(self.port / "game.json", {"hardware": {native: "replace", sdk: "memset"},
                                                 "sources": ["src/replace.c"]})
        self.write(self.port / "src/replace.c", "void replace(void) {\n}\n")
        tx = self.ws / "translated_port"
        subject = self.write(tx / "translated_sp/TestGame" / f"{port_pass}.c", "/* exact C */")
        digest = hashlib.sha256(subject.read_bytes()).hexdigest()
        self.write(tx / "translated_sp/TestGame" / f"{changed}.c", "/* edited C */")
        self.write_json(tx / "results_translated_sp_TestGame_all.json", [
            {"addr": a, "verdict": "PASS", "sha256": digest} for a in (port_pass, changed)] + [
            {"addr": no_vectors, "verdict": "FAIL", "stage": "compare", "failing": 0, "total": 0}])
        self.write(self.game / "port.log", f"STUB #1 {stub} missing_in_build\nSTUB #2 8c019998 uncatalogued\n")
        before = set(p for p in self.root.rglob("*") if p.is_file())

        result = bracket.game_report(self.game, self.ws)

        self.assertEqual(result["floor_sources"], {"raw": 1, "readable": 1, "native": 1, "kit": 1, "port_translation": 1})
        self.assertEqual(result["counts"], {"runtime_stub_hit": 2, "judge_fail": 1, "low_coverage": 1,
                                            "unproven": 3, "never_prepared": 1, "kit_or_boundary": 1})
        self.assertEqual(result["floor"] + result["known_gap"], len(self.addrs) + 1)
        self.assertEqual(result["native_share"], 5 / 14)
        self.assertEqual(result["gaps"]["never_prepared"][0]["addr"], missing)
        self.assertEqual(result["gaps"]["judge_fail"][0]["ratio"], 1 / 96)
        hits = result["gaps"]["runtime_stub_hit"]
        self.assertEqual([r["addr"] for r in hits], [stub, "8c019998"])
        self.assertEqual(hits[0]["underlying"], {"floor": "pass_record_only"})
        self.assertEqual(set(p for p in self.root.rglob("*") if p.is_file()), before)

    def test_uses_latest_remote_boot_with_a_partial_address_list(self):
        first, second, third, old = self.addrs[:4]
        stage = self.game / bracket.STATE_DIR
        self.write(self.game / "port.log", f"STUB #1 {old} from_previous_run\n")
        os.utime(self.game / "port.log", (10, 10))
        self.write_json(stage / "boot.json", {
            "numbers": {"stubs hit": 4, "first stubs": f"{first} one, {second} two, {third} three"},
            "message": f"boot failed; {second} two: the judge found its translated C wrong (1 of 101 tests differ)",
        })
        report = bracket.game_report(self.game, self.ws)
        self.assertEqual(report["runtime"]["reported"], 4)
        self.assertEqual(report["runtime"]["unidentified"], 1)
        hits = report["gaps"]["runtime_stub_hit"]
        self.assertEqual([r["addr"] for r in hits], [first, second, third])
        self.assertEqual(hits[1]["ratio"], 1 / 101)

    def test_complete_gap_boot_and_markdown_fallback(self):
        first, second = self.addrs[:2]
        stage, run = self.game / bracket.STATE_DIR, bracket.boot_split.rdir(self.port)
        boot = self.write_json(stage / "boot.json", {"numbers": {"stubs hit": 1, "first stubs": f"{first} gate"}})
        mark = self.write_json(run / "gaps.json", {"state": "complete", "stubs": 1, "finished": 20})
        log = self.write(run / "port.log", f"STUB #1 {second} deep\n")
        os.utime(boot, (10, 10))
        self.assertEqual(list(bracket.runtime_evidence(self.game, self.port)[1]), [second])
        log.unlink()
        mark.unlink()
        gaps = self.write_json(stage / "gaps.json", {"status": "ok"})
        markdown = self.write(stage / "GAPS.md", "## Boot\n- functions called with no C (STUB lines, in call order): 1\n"
                              f"  - `{second}` from_report\n")
        os.utime(markdown, (30, 30))
        os.utime(gaps, (30, 30))
        self.assertEqual(bracket.runtime_evidence(self.game, self.port)[1], {second: "from_report"})

    def test_console_and_explicit_paths_report_the_same_workspace(self):
        a, b = self.addrs[:2]
        self.write(self.ws / "state/wave_game_translate.tsv",
                   f"{a}\tPASS\tcompare\tcurrent\tdev 48/48 match, hidden 48/48 match\n"
                   f"{b}\tFAIL\tcompare\tcurrent\tdev 46/48 match, hidden 47/48 match\n")
        for args in (["--console", "dreamcast", "--integrations", str(self.root)],
                     ["--game", str(self.game), str(self.ws)]):
            with self.subTest(args=args), contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(bracket.main(args + ["--json"]), 0)
                rows = json.loads(out.getvalue())
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["floor_sources"], {"pass_record_only": 1})
                self.assertEqual(rows[0]["gaps"]["judge_fail"][0]["failing"], 3)
                self.assertEqual(rows[0]["native_share"], 1 / len(self.addrs))

    def test_runtime_no_host_and_fault_in_raw_or_symbolized_log(self):
        run = bracket.boot_split.rdir(self.port)
        known = self.addrs[0]
        mirror = "0" + known[1:]
        absent = "0c09b48c"
        fault = "FAULT c0000005 at 5b1a7472 (read 93000000)"
        for name in ("port.log", "port_sym.log"):
            with self.subTest(log=name):
                log = self.write(run / name, f"tx: call {absent} from port.exe+00fadda7: no host function; returns 0\n"
                                 f"tx: call {absent} from port.exe+00111111: no host function; returns 0\n"
                                 f"tx: call {mirror} from port.exe+00111111: no host function; returns 0\n"
                                 "STUBS: 0 distinct stubbed functions called\n" + fault + "\n")
                report = bracket.game_report(self.game, self.ws)
                self.assertEqual(report["runtime"]["fault"], fault)
                self.assertEqual(report["runtime"]["reported"], 2)
                self.assertEqual(report["runtime"]["source"], str(log))
                hits = {row["addr"]: row["boot_reason"] for row in report["gaps"]["runtime_stub_hit"]}
                self.assertEqual(hits, {known: "no host function", absent: "no host function (absent from catalog)"})
                log.unlink()

    def test_overlay_counts_its_own_code_and_leaves_boot_hits_on_main(self):
        copied, same_addr, end = self.addrs[:3]
        overlay = self.game / "decomp-STAGE"
        self.write_json(overlay / "project.json", {"target": "dreamcast_sh4", "game_ranges": [[same_addr, end]]})
        self.write_json(overlay / bracket.CATALOG, {"functions": [{"addr": copied}, {"addr": same_addr}]})
        self.write_json(self.game / bracket.STATE_DIR / "programs.json", {"programs": [
            {"kind": "overlay", "path": "STAGE.BIN", "scanned": True, "functions": 1}]})
        self.write(self.game / "port.log", f"STUB #1 {same_addr} from_boot\n")
        report = bracket.game_report(self.game, self.ws)
        self.assertEqual(report["workspaces"], [str(self.ws), str(overlay)])
        self.assertEqual(report["known_gap"], len(self.addrs) + 1)
        self.assertEqual(report["counts"]["runtime_stub_hit"], 1)
        self.assertEqual(report["gaps"]["runtime_stub_hit"][0]["workspace"], str(self.ws))


if __name__ == "__main__":
    unittest.main()
