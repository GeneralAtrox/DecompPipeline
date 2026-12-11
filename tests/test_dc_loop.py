"""Bounded Dreamcast boot decisions with synthetic pass reports."""
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "AutoOnboard"))
import onboard_dc_boot as B  # noqa: E402
import onboard_dc_loop as loop  # noqa: E402
import onboard_dc_loop_pass as LP  # noqa: E402
from onboard_dc_loop import LEVELS, run_loop  # noqa: E402
from onboard_dc_loop_pass import stage_args  # noqa: E402
from onboard_dc_iso import DATA, HD_LBA, RAW, raw_image  # noqa: E402


def observed(rank=0, stubs=(), no_host=(), fault=None):
    return {"milestones": {m: i <= rank for i, m in enumerate(LEVELS, 1)}, "stubs": list(stubs),
            "no_host": list(no_host), "fault_key": fault, "vb": 0, "end": fault or "stop-at"}


def write_iso(iso):
    content = bytearray(20 * DATA)
    content[:15] = b"SEGA SEGAKATANA"
    content[16 * DATA + 1:16 * DATA + 6] = b"CD001"
    content[16 * DATA + 158:16 * DATA + 162] = (HD_LBA + 18).to_bytes(4, "little")
    iso.write_bytes(content)
    return content


class DreamcastLoopTests(unittest.TestCase):
    def run_passes(self, *rows, max_passes=4, **kwargs):
        runner = Mock(side_effect=rows)
        result = run_loop(runner, max_passes, emit=Mock(), **kwargs)
        self.assertEqual(runner.call_count, result["pass_count"])
        return result

    def test_stops_immediately_on_m4(self):
        result = self.run_passes(observed(4))
        self.assertEqual((result["status"], result["pass_count"]), ("PASS", 1))

    def test_changed_missing_calls_keep_running(self):
        result = self.run_passes(observed(1, ["a", "b"], ["d"]), observed(1, ["a"], ["d"]),
                                 observed(1, ["c"], ["d"]), observed(1, ["c"], ["e"]))
        self.assertEqual((result["status"], result["pass_count"]), ("LIMIT", 4))

    def test_identical_stubs_and_fault_stop_despite_order_and_duplicates(self):
        result = self.run_passes(observed(2, ["a", "b"], ["c"], "FAULT c0000005"),
                                 observed(2, ["b", "a", "b"], ["c", "c"], "FAULT c0000005"))
        self.assertEqual((result["status"], result["pass_count"], result["highest_milestone"]), ("STUCK", 2, "M2"))
        self.assertIn("same missing calls and fault", result["reason"])
        self.assertIn("FAULT c0000005", result["reason"])

    def test_milestone_improvement_with_identical_stubs_keeps_running(self):
        result = self.run_passes(observed(1, ["a"]), observed(3, ["a"]), observed(4, ["a"]))
        self.assertEqual((result["status"], result["pass_count"]), ("PASS", 3))

    def test_keeps_best_milestone_when_next_run_regresses(self):
        result = self.run_passes(observed(3, ["a"]), observed(1, ["a"]))
        self.assertEqual((result["status"], result["highest_milestone"]), ("STUCK", "M3"))

    def test_boot_uses_existing_translation_even_without_estimate(self):
        verdicts = {"census": {"status": "ok"}, "translate": {"status": "ok"}}
        self.assertEqual(stage_args(verdicts), ["--only", "boot"])
        verdicts["translate"]["status"] = "partial"
        self.assertEqual(stage_args(verdicts, allow_partial=True), ["--only", "boot"])
        self.assertEqual(stage_args(verdicts), ["--from", "translate", "--until", "translate"])
        self.assertEqual(stage_args({}), ["--from", "project", "--until", "translate"])

    def test_cold_disc_resumes_partial_slices_before_using_its_boot_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            outcomes = iter([("census", "partial", {}), ("translate", "partial", {"rows recorded": 40}),
                             ("translate", "partial", {"rows recorded": 75, "recorded this run": 0}),
                             ("translate", "ok", {"scope": 100}), ("boot", "ok", {}), ("boot", "ok", {})])
            stages = []

            def child(cmd, **kwargs):
                stage, status, numbers = next(outcomes)
                stages.append(cmd[cmd.index("--only"):] if "--only" in cmd else cmd[cmd.index("--from"):])
                if stage == "census":
                    for done in ("project", "disc", "extract"):
                        LP.AO.save(project, {"stage": done, "status": "ok"})
                if stage == "translate":
                    LP.AO.save(project, {"stage": "census", "status": "ok"})
                LP.AO.save(project, {"stage": stage, "status": status, "numbers": numbers})
                return SimpleNamespace(returncode=0 if status == "ok" else 2)

            args = SimpleNamespace(seconds=2900, dedicated=False)
            with patch.object(LP.subprocess, "run", side_effect=child), \
                    patch.object(LP, "read_boot", side_effect=[observed(3), observed(4)]):
                result = run_loop(lambda n, stalled: LP.boot_pass(project, None, args, n, stalled),
                                  max_passes=2, max_translate_passes=4, emit=Mock())
            self.assertEqual(stages, [
                ["--from", "project", "--until", "translate"], ["--from", "census", "--until", "translate"],
                ["--from", "translate", "--until", "translate"], ["--from", "translate", "--until", "translate"],
                ["--only", "boot"], ["--only", "boot"]])
            self.assertEqual((result["status"], result["translate_pass_count"], result["boot_pass_count"]), ("PASS", 4, 2))
            self.assertEqual([r["translated_rows"] for r in result["passes"]], [None, 40, 75, 100, 100, 100])

    def test_translate_slice_cap_and_stalled_fallback(self):
        increasing = dict(observed(), stage="translate", translated_rows_before=20, translated_rows=40)
        result = self.run_passes(increasing, max_passes=1, max_translate_passes=1)
        self.assertEqual((result["status"], result["boot_pass_count"]), ("LIMIT", 0))
        self.assertIn("translation limit", result["reason"])

        stalled = dict(increasing, translated_rows_before=40)
        runner = Mock(side_effect=[stalled, observed(4)])
        result = run_loop(runner, max_passes=1, max_translate_passes=1, emit=Mock())
        self.assertEqual((result["status"], result["boot_pass_count"]), ("PASS", 1))
        runner.assert_called_with(2, True)

    def test_lean_coverage_workspace_boots_from_partial_translation(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            ws = project / "decomp"
            ws.mkdir()
            (ws / "project.json").write_text('{"ghidra_name": "Seed"}', encoding="utf-8")
            verdicts = {"census": {"status": "ok"}, "translate": {"status": "partial"}}

            def boot(proj, disc, args, number, allow_partial):
                self.assertEqual(LP.stage_args(verdicts, allow_partial), ["--only", "boot"])
                if number == 1:
                    (ws / "ghidra").mkdir()
                    (ws / "ghidra" / "Seed.gpr").touch()
                return observed(number + 2)

            with patch.object(loop, "boot_pass", side_effect=boot) as run, redirect_stdout(io.StringIO()):
                self.assertEqual(loop.main(["--project", str(project)]), 0)
            self.assertEqual(run.call_count, 2)

    def test_iso_launcher_prefers_cached_disc_and_survives_move(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "Game with spaces"
            project.mkdir()
            iso = project / "game.iso"
            write_iso(iso)
            cached = raw_image(iso, LP.AO.state_dir(project))
            cue = project / "other.cue"
            cue.touch()

            def boot(proj, disc, *_):
                self.assertEqual(disc, cached)
                B.launcher(SimpleNamespace(project=proj, name="Game", disc=disc))
                return observed(4)

            with patch.object(loop, "boot_pass", side_effect=boot), redirect_stdout(io.StringIO()):
                self.assertEqual(loop.main(["--disc", str(iso)]), 0)
            start = (project / "Start Game.bat").read_text(encoding="ascii")
            rel = cached.relative_to(project)
            batch_path = str(rel).replace("/", "\\")
            self.assertIn(f'set "CUE=%~dp0{batch_path}"', start)
            self.assertNotIn(str(project), start)
            self.assertIn('--disc "%CUE%"', start)
            moved = project.rename(project.with_name("Moved Game"))
            LP.AO.state_dir(moved).joinpath("disc.txt").unlink()
            port = moved / "port"
            port.mkdir()
            (port / "game.json").write_text(json.dumps({"disc": f"../{rel.as_posix()}"}), encoding="utf-8")
            B.launcher(SimpleNamespace(project=moved, name="Game"))
            self.assertEqual((moved / "Start Game.bat").read_text(encoding="ascii"), start)
            if os.name == "nt":
                # Run the generated resolver without starting a window or running a game executable.
                exe = moved / B.DREAMCAST.default_dir / B.DREAMCAST.exe
                exe.parent.mkdir(parents=True)
                exe.touch()
                probe = moved / "resolve-disc.bat"
                probe.write_text(start.split('\nstart ""', 1)[0] + "\necho(%CUE%\nexit /b 0\n", encoding="ascii")
                cmd = [os.environ.get("COMSPEC", "cmd.exe"), "/d", "/c", f".\\{probe.name}"]
                got = subprocess.run(cmd, cwd=moved, capture_output=True, text=True, timeout=10,
                                     creationflags=subprocess.CREATE_NO_WINDOW)
                self.assertEqual(got.returncode, 0, got.stdout + got.stderr)
                self.assertEqual(Path(got.stdout.strip()), moved / rel)
                (moved / rel).unlink()
                got = subprocess.run(cmd, cwd=moved, capture_output=True, text=True, timeout=10,
                                     creationflags=subprocess.CREATE_NO_WINDOW)
                self.assertEqual(got.returncode, 0, got.stdout + got.stderr)
                self.assertEqual(Path(got.stdout.strip()), moved / cue.name)

    def test_cooked_iso_is_wrapped_without_changing_sector_payloads(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            iso = folder / "sample.iso"
            content = write_iso(iso)
            image = raw_image(iso, folder)
            self.assertEqual(image.read_text().splitlines(), ["1", f"3 {HD_LBA} 4 {RAW} track03.bin 0"])
            track = image.with_name("track03.bin").read_bytes()
            self.assertEqual(len(track), 20 * RAW)
            self.assertEqual(b"".join(track[i + 16:i + 16 + DATA] for i in range(0, len(track), RAW)), content)
            self.assertEqual(raw_image(iso, folder), image)
            content[16 * DATA + 158:16 * DATA + 162] = (18).to_bytes(4, "little")
            iso.write_bytes(content)
            with self.assertRaisesRegex(ValueError, "absolute directory LBAs"):
                raw_image(iso, folder)


if __name__ == "__main__":
    unittest.main()
