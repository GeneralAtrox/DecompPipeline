"""Dreamcast Card 1 (dc-cov-unlock): a boot on a workspace brought back from an AWS coverage run.
  hydrate    the boot file read again from the disc when absent, refused unless its sha256 is project.json's
             (tools/AutoOnboard/onboard_dc_hydrate.py);
  edges      dc-wince and dc-multiprogram raised as StageErrors whose numbers match tools/AutoOnboard/support.json;
  first boot no Ghidra rebuild for uncalled functions with no harness, only for stubs a boot run called
             (onboard_dc_rejudge.ghidra_wanted / restore_ghidra);
  routing    the Game Monitor's Boot on laptop2 with no LOCATIONS.md row there takes the new-game folder
             (gm_onboard.step_path), and the remote sync sends the lean workspace once (onboard_seed_sync).
Pure Python, a fake disc, no ssh. Run: py -3.12 -m unittest tests/test_dc_cov_unlock.py
"""
import hashlib
import json
import pathlib
import sys
import tarfile
import tempfile
import types
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
for p in (ROOT / "tools" / "GameMonitor" / "app", ROOT / "tools", ROOT / "tools" / "AutoOnboard", ROOT):
    sys.path.insert(0, str(p))
import onboard_dc_bootsplit as BS  # noqa: E402
import onboard_dc_hydrate as H  # noqa: E402
import onboard_dc_rejudge as R  # noqa: E402
import onboard_seed_sync as SEED  # noqa: E402
import onboard_stages as S  # noqa: E402
import onboard_support  # noqa: E402

BOOT = b"\x09\x00" * 4096  # the boot file's bytes on the fake disc


class FakeDisc:
    ip_ = {"boot_file": "1ST_READ.BIN", "peripherals": "E000F10"}

    def __init__(self, image):
        self.files = {}

    def ip(self):
        return dict(self.ip_)

    def walk(self):
        return [("1ST_READ.BIN", 100, len(BOOT)), ("MAIN.BIN", 900, 16)]

    def read(self, lba, size):
        return BOOT[:size] if lba == 100 else b"\0" * size


def fake_gdrom(wince=False):
    return types.SimpleNamespace(Disc=FakeDisc, wince=lambda ip: wince)


def write(p, data):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data), encoding="utf-8")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.proj = pathlib.Path(self.tmp.name)
        self.ws = self.proj / "decomp"
        self.cfg = {"name": "T", "target": "dreamcast_sh4", "ghidra_name": "T", "binary": "disc/1ST_READ.BIN",
                    "binary_sha256": hashlib.sha256(BOOT).hexdigest()}
        write(self.ws / "project.json", self.cfg)
        self.image = self.proj / "game.gdi"
        self.image.write_text("1\n", encoding="utf-8")
        self.ctx = types.SimpleNamespace(project=self.proj, tool=ROOT, disc=str(self.image), verdicts={}, name="T")

    def tearDown(self):
        self.tmp.cleanup()


class Hydrate(Base):
    def test_absent_boot_file_read_from_disc(self):
        with mock.patch.object(H, "_gdrom", lambda: fake_gdrom()):
            got = H.hydrate(self.ctx, self.ws)
        self.assertIn("read again from game.gdi", got)
        self.assertEqual((self.ws / "disc" / "1ST_READ.BIN").read_bytes(), BOOT)
        with mock.patch.object(H, "_gdrom", lambda: fake_gdrom()):
            self.assertIsNone(H.hydrate(self.ctx, self.ws))  # there now: nothing to do

    def test_wrong_sha_refused(self):
        write(self.ws / "project.json", dict(self.cfg, binary_sha256="0" * 64))
        with mock.patch.object(H, "_gdrom", lambda: fake_gdrom()), self.assertRaises(S.StageError) as e:
            H.hydrate(self.ctx, self.ws)
        self.assertIn("not this workspace's boot file", str(e.exception))
        self.assertFalse((self.ws / "disc" / "1ST_READ.BIN").exists())

    def test_no_disc_no_boot_file(self):
        self.ctx.disc = None
        with mock.patch.object(H, "image", lambda ctx: None), self.assertRaises(S.StageError) as e:
            H.hydrate(self.ctx, self.ws)
        self.assertIn("no disc image", str(e.exception))


class Edges(Base):
    def edge_of(self, fn):
        with self.assertRaises(S.StageError) as e:
            fn()
        row = onboard_support.edge("dreamcast", "boot", {"status": "error", "numbers": e.exception.numbers})
        self.assertIsNotNone(row, e.exception.numbers)
        return row["id"]

    def test_wince_from_project_json(self):
        write(self.ws / "project.json", dict(self.cfg, binary="disc/GAME.img", pe={"image_base": "00010000"}))
        with mock.patch.object(H, "_gdrom", lambda: fake_gdrom()):
            self.assertEqual(self.edge_of(lambda: H.hydrate(self.ctx, self.ws)), "dc-wince")

    def test_wince_from_ip(self):
        with mock.patch.object(H, "_gdrom", lambda: fake_gdrom(wince=True)):
            self.assertEqual(self.edge_of(lambda: H.hydrate(self.ctx, self.ws)), "dc-wince")
        self.assertFalse((self.ws / "disc" / "1ST_READ.BIN").exists())  # the edge comes before any hydration

    def test_multiprogram(self):
        main = {"program": {"disc_path": "MAIN.BIN", "load_address": "8c010000", "kind": "program"}}
        write(self.proj / "decomp-MAIN" / "project.json", main)
        write(self.proj / "decomp-OVL" / "project.json", {"program": {"load_address": "8ce30000", "kind": "overlay"}})
        self.assertEqual(H.replacing(self.proj), ["decomp-MAIN"])
        with mock.patch.object(H, "_gdrom", lambda: fake_gdrom()):
            self.assertEqual(self.edge_of(lambda: H.hydrate(self.ctx, self.ws)), "dc-multiprogram")
        write(self.proj / "port" / "overlays.json", {"overlays": [{"id": "main", "decomp": "../decomp-MAIN"}]})
        self.assertEqual(H.replacing(self.proj), [])  # joined by a person: no edge

    def test_plain_game_no_edge(self):
        self.assertIsNone(H.edge(self.proj, self.cfg, FakeDisc.ip_))


class FirstBoot(Base):
    def setUp(self):
        super().setUp()
        cat = [{"addr": "8c010000", "hw_refs": 3}, {"addr": "8c020000"}, {"addr": "8c030000", "sys_ops": 1}]
        write(self.ws / "state" / "catalog.json", {"functions": cat})
        write(self.ws / "harness" / "8c020000" / "meta.json", {})
        write(self.ws / "oracle" / "TcInputs.java", {})
        self.ctx.seconds, self.ctx.t0 = 6000, __import__("time").time()

    def test_uncalled_functions_rebuild_nothing(self):
        """No boot run yet: two catalog functions with no harness (hardware ones), no Ghidra project, and no rebuild."""
        self.assertFalse(R.has_ghidra(self.ws))
        self.assertIsNone(R.ghidra_wanted(self.ctx, self.ws))
        with mock.patch.object(S, "run_tool", side_effect=AssertionError("no Ghidra rebuild on a first boot")):
            self.assertIsNone(R.restore_ghidra(self.ctx, self.ws))

    def test_called_stub_wants_ghidra(self):
        log = BS.rdir(self.proj / "port") / "port.log"
        log.parent.mkdir(parents=True)
        log.write_text("STUB #1 8c030000 fn_8c030000\n", encoding="utf-8")
        self.assertEqual(R.ghidra_wanted(self.ctx, self.ws), "1 catalog function(s) with no harness")


class Routing(Base):
    def test_step_path(self):
        import gm_onboard
        game = {"dir": str(self.proj), "loc": {}, "console": "Dreamcast"}
        with mock.patch.object(gm_onboard, "remote_path", lambda g, m: None), \
                mock.patch.object(gm_onboard.gm_hosts, "new_game_dir", lambda g, m: "remote-games/X/" + m):
            self.assertTrue(gm_onboard.coverage_seed(game))
            self.assertEqual(gm_onboard.step_path(game, "laptop2", 2), "remote-games/X/laptop2")
            self.assertIsNone(gm_onboard.step_path(game, "laptop2", 1))  # Raw C keeps its recorded folder only
            self.assertIsNone(gm_onboard.step_path(game, "MAGNUS", 2))
            (self.ws / "ghidra").mkdir()
            (self.ws / "ghidra" / "T.gpr").write_text("", encoding="utf-8")
            self.assertIsNone(gm_onboard.step_path(game, "laptop2", 2))  # a full workspace: not a coverage seed
        with mock.patch.object(gm_onboard, "remote_path", lambda g, m: "recorded-folder"):
            self.assertEqual(gm_onboard.step_path(game, "laptop2", 2), "recorded-folder")  # a LOCATIONS.md row wins

    def test_seed_members_and_send(self):
        write(self.ws / "state" / "catalog.json", {"functions": []})
        write(self.ws / "readable" / "names" / "onboard.json", {})
        write(self.ws / "harness" / "8c020000" / "meta.json", {})
        (self.ws / "harness" / "8c020000" / "vectors.txt").write_text("x", encoding="utf-8")
        od = self.proj / ".work" / "onboard"
        write(od / "census.json", {"stage": "census", "status": "ok"})
        write(od / "boot.json", {"stage": "boot", "status": "not-applicable", "coverage": True})
        rels = [r for r, _ in SEED.members(self.proj)]
        self.assertEqual(rels, [".work/onboard/census.json", "decomp/harness/8c020000/meta.json", "decomp/project.json",
                                "decomp/readable/names/onboard.json", "decomp/state/catalog.json"])
        notes = []
        self.assertIsNone(SEED.send("laptop2", self.proj, "remote-proj", {SEED.MARK: 10}, 60, notes))  # there already
        sent = {}

        def scp(host, sources, dest, seconds):
            with tarfile.open(sources[0]) as t:
                sent["names"] = sorted(t.getnames())
                sent["game"] = json.loads(t.extractfile(SEED.GAME).read())
        write(self.proj / "port" / "game.json", {"entry": {"name": "Main", "addr": "8c010100"}, "disc": "elsewhere/g.cue"})
        import onboard_remote
        with mock.patch.object(onboard_remote, "_scp", scp), \
                mock.patch.object(onboard_remote, "_ssh", lambda *a, **k: {"files": 6, "kept": 0}):
            self.assertIsNone(SEED.send("laptop2", self.proj, "remote-proj", {SEED.MARK: None}, 60, notes, "g.cue"))
        self.assertEqual(sent["names"], sorted(rels + [SEED.GAME]))
        self.assertEqual(sent["game"], {"entry": {"name": "Main", "addr": "8c010100"}, "disc": "../g.cue"})  # the synced disc
        self.assertTrue(notes[0].startswith("lean workspace sent: 6 of 6 files unpacked (0 there already)"), notes)
        self.assertEqual(list(od.glob("onboard-seed-*")), [])  # the local .tgz goes

    def test_seed_disc_in_subfolder(self):
        """The Game Monitor's Boot names no --disc and the disc is in a subfolder: the seed's sync takes port/game.json's."""
        sub = self.proj / "Game (USA)" / "game.cue"
        sub.parent.mkdir()
        sub.write_text("", encoding="utf-8")
        self.assertIsNone(SEED.disc_of(self.proj))
        write(self.proj / ".work" / "onboard" / "disc.json", {"paths": {"image": str(sub)}})
        self.assertEqual(SEED.disc_of(self.proj), str(sub.resolve()))
        (self.ws / "ghidra").mkdir()
        (self.ws / "ghidra" / "T.gpr").write_text("", encoding="utf-8")
        self.assertIsNone(SEED.disc_of(self.proj))  # not a lean workspace: the sync keeps its own rule


if __name__ == "__main__":
    unittest.main()
