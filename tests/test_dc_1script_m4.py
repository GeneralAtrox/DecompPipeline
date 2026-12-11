"""Dreamcast Card 3 (dc-1script-m4): a coverage workspace chooses its entry with no Ghidra, a boot's calls with no host
function feed the next boot, and the headless checks report M2, M3 and M4 with a checkpoint.
  entry      follow() passes a start no catalog function holds when it only jumps on (gap_jump: Crazy Taxi's 8c020000);
             on a workspace with no Ghidra project a C start that calls on is resolved by no_ghidra_start (the library
             names' Sy_StartupMain or main, else its last catalog call), and set_entry runs no Ghidra catalog job
             (onboard_dc_entry.py, onboard_dc_boot.set_entry); the workspace is shaped as an AWS coverage one (project.json,
             state/catalog.json, readable/names, the boot file hydrated, no ghidra/), as Speed Devils' or Vigilante 8's.
  no host    the last boot log is the whole run's after its gap boot, else the gate's (onboard_dc_bootsplit.last_log); its
             calls with no host function follow the STUB lines in last_stubs (prepared first) and reach auto_entries.
  checks     live_window and start_check's advance runs and checkpoint (onboard_dc_checks.py).
Pure Python, synthetic SH-4 bytes and PNGs, no Ghidra, no port.exe. Run: py -3.12 -W error -m unittest tests/test_dc_1script_m4.py
"""
import json
import pathlib
import struct
import sys
import tempfile
import types
import unittest
from unittest import mock
import zlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
for p in (ROOT / "tools", ROOT / "tools" / "AutoOnboard", ROOT):
    sys.path.insert(0, str(p))
import onboard_dc_boot as B  # noqa: E402
import onboard_dc_bootsplit as BS  # noqa: E402
import onboard_dc_checks as C  # noqa: E402
import onboard_dc_entry as E  # noqa: E402
import onboard_dc_rejudge as R  # noqa: E402
import onboard_stages as S  # noqa: E402

LOAD = 0x8C010000


def image(parts, size=0x400):
    """A boot file: {offset: halfwords or bytes} written into size bytes of nop."""
    b = bytearray(b"\x09\x00" * (size // 2))
    for off, v in parts.items():
        data = v if isinstance(v, bytes) else b"".join(struct.pack("<H", h) for h in v)
        b[off:off + len(data)] = data
    return bytes(b)


def lit(addr):
    return struct.pack("<I", addr)


# 8c010000: a hardware start (catalog, hw_refs) that jumps to 8c010100 (mov.l @(1,PC),r0; jmp @r0; nop; .. lit)
HW_START = {0x000: [0xD001, 0x402B, 0x0009, 0x0009], 0x008: lit(0x8C010100)}
# 8c010100, no catalog function: sets the cache (mov.l CCR,r1; mov #9,r2; mov.l r2,@r1) and jumps to 0c010200 (P0)
STUB = {0x100: [0xD102, 0xE209, 0x2122, 0xD002, 0x402B, 0x0009], 0x10C: lit(0xFF00001C), 0x110: lit(0x0C010200)}
# 8c010100, no catalog function: a C start calling 8c010200 then 8c010300 (jsr @r0 each), then bra to itself
CSTART = {0x100: [0xD003, 0x400B, 0x0009, 0xD003, 0x400B, 0x0009, 0xAFFE, 0x0009], 0x110: lit(0x8C010200),
          0x114: lit(0x8C010300)}


def row(addr, size=4, hw=0):
    return {"addr": addr, "bytes": size, "hw_refs": hw, "sys_ops": 0}


class Coverage(unittest.TestCase):
    """An AWS coverage workspace's shape (Speed Devils, Vigilante 8): no ghidra/, the boot file back from the disc."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.proj = pathlib.Path(tmp.name)
        self.ws = self.proj / "decomp"
        self.cfg = {"name": "Speed Devils", "target": "dreamcast_sh4", "ghidra_name": "SpeedDevils",
                    "binary": "disc/1ST_READ.BIN"}
        self.put(self.ws / "project.json", self.cfg)
        self.ctx = types.SimpleNamespace(project=self.proj, tool=ROOT, name="Speed Devils")

    def put(self, p, data):
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data), encoding="utf-8")

    def shape(self, parts, cat, names=None):
        (self.ws / "disc").mkdir(parents=True, exist_ok=True)
        (self.ws / "disc" / "1ST_READ.BIN").write_bytes(image(parts))
        self.put(self.ws / "state" / "catalog.json", {"functions": cat})
        if names is not None:
            self.put(self.ws / "readable" / "names" / "library.json", {"functions": names})
        return {f["addr"]: f for f in cat}

    def test_stub_that_only_jumps_on_is_passed(self):
        """Crazy Taxi's shape: the start chain passes the stub with no Ghidra, at any mirror of its jump."""
        self.shape({**HW_START, **STUB}, [row("8c010000", 12, hw=1), row("8c010200")])
        got = E.start_of(self.ws, self.cfg)
        self.assertEqual((got["addr"], got["gap"]), ("8c010200", False))
        self.assertEqual(got["chain"], ["8c010000", "8c010100", "8c010200"])

    def test_c_start_with_calls_stays_a_gap_for_follow(self):
        """A start that calls on is not passed by follow() (a Ghidra workspace makes it a function: start_gap)."""
        self.shape({**HW_START, **CSTART}, [row("8c010000", 12, hw=1), row("8c010200"), row("8c010300")])
        got = E.start_of(self.ws, self.cfg)
        self.assertEqual((got["addr"], got["gap"]), ("8c010100", True))

    def test_no_ghidra_start_last_call_then_names(self):
        cat = self.shape({**HW_START, **CSTART}, [row("8c010000", 12, hw=1), row("8c010200"), row("8c010300")])
        self.assertEqual(E.start_of(self.ws, self.cfg, {})["addr"], "8c010300")  # its last catalog call (main)
        named = {"8c010200": {"proto": "void Sy_StartupMain(void)"}}
        got = E.start_of(self.ws, self.cfg, named)
        self.assertEqual((got["addr"], got["gap"]), ("8c010200", False))
        self.assertIn("Sy_StartupMain", got["how"])
        self.assertEqual(E.start_of(self.ws, self.cfg, {"8c010300": {"proto": "int main(void)"}})["addr"], "8c010300")
        start = {"addr": "8c010100", "chain": ["8c010100"], "gap": True, "how": ""}
        self.assertEqual(E.no_ghidra_start(start, cat, b"", "8c010000", {}), start)  # no boot file: unchanged

    def test_set_entry_runs_no_ghidra_catalog_job(self):
        """set_entry on the coverage shape: the entry is chosen, a registry row written, and start_gap never runs."""
        self.shape({**HW_START, **CSTART}, [row("8c010000", 12, hw=1), row("8c010200"), row("8c010300")],
                   {"8c010300": {"proto": "void main(void)"}})
        gj = self.proj / "port" / "game.json"
        self.put(gj, {"name": "Speed Devils", "entry": {"name": None, "addr": None}})
        with mock.patch.object(B, "start_gap", side_effect=AssertionError("a Ghidra catalog job")), \
                mock.patch.object(S, "run_tool", side_effect=AssertionError("a job")):
            got = B.set_entry(self.ctx, gj)
        self.assertEqual(json.loads(gj.read_text(encoding="utf-8"))["entry"], {"name": "main", "addr": "8c010300"})
        self.assertIn("no Ghidra project", got)

    def test_kept_entry_gets_its_registry_row(self):
        """Crazy Taxi on laptop2: game.json's Sy_StartupMain 8c148960 with no registry row there gets one; a row of the
        library names is never replaced."""
        self.shape({**HW_START, **STUB}, [row("8c010000", 12, hw=1), row("8c010200")], {})
        gj = self.proj / "port" / "game.json"
        self.put(gj, {"name": "Crazy Taxi", "entry": {"name": "Sy_StartupMain", "addr": "8c010200"}})
        got = B.set_entry(self.ctx, gj)
        self.assertIn("a registry row 8c010200 void Sy_StartupMain(void)", got)
        self.assertEqual(B.registry(self.ws)["8c010200"]["proto"], "void Sy_StartupMain(void)")
        self.assertIsNone(B.set_entry(self.ctx, gj))  # there now: nothing more
        self.assertEqual(json.loads(gj.read_text(encoding="utf-8"))["entry"]["addr"], "8c010200")
        self.assertIsNone(E.entry_row(self.ws, {"name": "x y", "addr": "8c0a0000"}, B.REGISTRY, {}))

    def test_ghidra_workspace_still_makes_the_start_a_function(self):
        self.shape({**HW_START, **CSTART}, [row("8c010000", 12, hw=1), row("8c010200"), row("8c010300")])
        gj = self.proj / "port" / "game.json"
        self.put(gj, {"name": "Speed Devils", "entry": {"name": None, "addr": None}})
        with mock.patch.object(R, "has_ghidra", return_value=True), mock.patch.object(B, "start_gap") as gap:
            B.set_entry(self.ctx, gj)
        self.assertEqual(gap.call_args[0][2]["addr"], "8c010100")


NO_HOST = ["tx: call 0c09b6a0 from port.exe+00fadda7: no host function; returns 0 (r4..r7 0 0 0 0)",
           "tx: call 0c09b48c from port.exe+00fadda7: no host function; returns 0 (r4..r7 0 0 0 0)"]


class DiscHere(unittest.TestCase):
    """A workspace carried to a build box keeps the main laptop's disc path (Dynamite Cop on laptop2, 2026-12-09)."""

    def test_disc_moved_to_this_machines_image_once(self):
        import onboard_dc_hydrate as H
        with tempfile.TemporaryDirectory() as tmp:
            proj = pathlib.Path(tmp)
            (proj / "port").mkdir()
            cue = proj / "Game (Europe).cue"
            cue.write_text("FILE x BINARY\n", encoding="utf-8")
            gj = proj / "port" / "game.json"
            gj.write_text(json.dumps({"name": "G", "disc": "C:/elsewhere/Game/Game (Europe).cue"}), encoding="utf-8")
            ctx = types.SimpleNamespace(project=proj, disc=str(cue))
            note = H.disc_here(ctx, gj)
            self.assertIn("C:/elsewhere/Game/Game (Europe).cue is not on this machine", note)
            self.assertEqual(json.loads(gj.read_text(encoding="utf-8"))["disc"], "../Game (Europe).cue")
            self.assertIsNone(H.disc_here(ctx, gj))  # a disc that opens here is left alone
            self.assertEqual(json.loads(gj.read_text(encoding="utf-8"))["name"], "G")


class KitNames(unittest.TestCase):
    """The kit's library signatures win over a scan that lacks a game they name (laptop2's PenPen, 2026-12-09)."""

    def test_fewer_when_the_kit_names_a_game_not_here(self):
        import onboard_dclib as DCL
        with tempfile.TemporaryDirectory() as tmp:
            top = pathlib.Path(tmp)
            sigs = top / "library_signatures.json"
            sigs.write_text(json.dumps({"sources": {"A/decomp": 10, "B/decomp": 5, "Z/decomp/main": 0, "ref:x.map": 9}}),
                            encoding="utf-8")
            ctx = types.SimpleNamespace(project=top / "Game")
            own = top / "Game" / "decomp"
            with mock.patch.object(DCL, "KIT_SIGS", sigs):
                self.assertTrue(DCL.fewer([top / "A" / "decomp", top / "PenPen" / "decomp"], ctx, own))  # B is not here
                self.assertFalse(DCL.fewer([top / "A" / "decomp", top / "B" / "decomp", top / "PenPen" / "decomp"],
                                           ctx, own))  # every game the kit names is here, and one more: the scan
                self.assertFalse(DCL.fewer([top / "A" / "decomp"], types.SimpleNamespace(project=top / "B"),
                                           top / "B" / "decomp"))  # the game's own source is left out
                self.assertTrue(DCL.fewer([], ctx, own))


class NoHost(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.proj = pathlib.Path(tmp.name)
        self.rd = BS.rdir(self.proj / "port")
        self.rd.mkdir(parents=True)
        self.ctx = types.SimpleNamespace(project=self.proj, tool=ROOT, name="DynamiteCop")

    def log(self, name, lines):
        (self.rd / name).write_text("\n".join(lines) + "\n", encoding="utf-8")

    def mark(self, **m):
        (self.rd / BS.MARK).write_text(json.dumps(m), encoding="utf-8")

    def test_last_log_whole_then_gate(self):
        self.assertIsNone(BS.last_log(self.proj))
        self.log(BS.GATE_LOG, ["STUB #1 8c13ecbc fn"])
        self.mark(state="pending", started=0, deadline=1)  # its job gone past its deadline: failed
        self.assertEqual(BS.last_log(self.proj), self.rd / BS.GATE_LOG)
        self.mark(state="complete")
        self.log("port.log", ["STUB #1 8c13ecbc fn", *NO_HOST])
        self.assertEqual(BS.last_log(self.proj), self.rd / "port.log")

    def test_last_stubs_then_no_host_calls(self):
        """Dynamite Cop's 9 calls with no host function come after the STUB lines, in P1 form, each once."""
        self.mark(state="complete")
        self.log("port.log", ["STUB #2 8c01de5e fn", "STUB #1 8c13ecbc fn", *NO_HOST, NO_HOST[0]])
        self.assertEqual(R.last_stubs(self.ctx), ["8c13ecbc", "8c01de5e", "8c09b6a0", "8c09b48c"])

    def test_auto_entries_reads_the_whole_log(self):
        """The called list data_funcs --auto is given holds the gap boot's calls with no host function."""
        ws = self.proj / "decomp"
        (ws / "state").mkdir(parents=True)
        (ws / "state" / "catalog.json").write_text(json.dumps({"functions": [row("8c010000")]}), encoding="utf-8")
        self.mark(state="complete")
        self.log("port.log", NO_HOST)
        with mock.patch.object(S, "run_tool", return_value=(1, ["refused"])) as run:
            got = E.auto_entries(self.ctx, ws)
        lst = self.proj / S.STATE_DIR / "called_no_host.txt"
        self.assertEqual(lst.read_text(encoding="utf-8").split(), ["8c09b48c", "8c09b6a0"])
        self.assertIn(f"@{lst}", [str(x) for x in run.call_args[0][2]])
        self.assertIn("data_funcs exit 1", got)


def rgb_png(pixel):
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes([0, pixel, 0, 0]))) + chunk(b"IEND", b""))


class Checks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = pathlib.Path(tmp.name)

    def frames(self, tag, pixels):
        out = {}
        for vb, px in pixels.items():
            p = self.d / f"{tag}_{vb}.png"
            p.write_bytes(rgb_png(px))
            out[vb] = p
        return out

    def test_live_window(self):
        end, vbs = 1500, range(1620, 2101, 40)
        idle = self.frames("idle", {vb: 7 for vb in vbs})
        live = self.frames("live", {vb: 100 + i for i, vb in enumerate(vbs)})
        self.assertEqual(C.live_window(idle, live, end), list(vbs))
        still = self.frames("still", {vb: 100 + i % 3 for i, vb in enumerate(vbs)})  # a looping menu
        self.assertEqual(C.live_window(idle, still, end), [])
        attract = self.frames("attract", {vb: 7 if vb == 1700 else 100 + i for i, vb in enumerate(vbs)})
        self.assertEqual(C.live_window(idle, attract, end), [])
        black = self.frames("black", {vb: 0 if vb == 1660 else 100 + i for i, vb in enumerate(vbs)})
        self.assertEqual(C.live_window(idle, black, end), [])
        self.assertEqual(C.live_window({}, live, end), [])  # no idle frames there: nothing to tell it from
        self.assertEqual(C.live_window(idle, {vb: live[vb] for vb in list(vbs)[:3]}, end), [])  # under LIVE_MIN

    def check_with_control(self, mode, save_state=True):
        calls = []

        def run(cmd, **kwargs):
            out = pathlib.Path(cmd[cmd.index("--dump-dir") + 1])
            tag, stop = out.name, int(cmd[cmd.index("--stop-at") + 1])
            calls.append((tag, cmd))
            self.assertIn("--headless", cmd)
            self.assertEqual(cmd[cmd.index("--vmu") + 1], "A1")
            if "--state-save" in cmd:
                self.assertEqual(cmd[cmd.index("--record") + 1], "on")
                st = out / "data" / "states" / "slot1.state"
                st.parent.mkdir(parents=True)
                st.write_bytes(b"PGSTATE")
                return types.SimpleNamespace(returncode=0)
            if "--state-load" in cmd:
                vb_text, state = cmd[cmd.index("--state-load") + 1].split(":", 1)
                vb = int(vb_text)
                self.assertEqual(pathlib.Path(state).read_bytes(), b"PGSTATE")
                self.assertEqual(stop, vb + C.CONTROL_VB)
                self.assertEqual(cmd[cmd.index("--record") + 1], "off")
                pressed = tag.startswith("control_pressed")
                if pressed:
                    self.assertIn(f"LSLEFT@{vb + C.CONTROL_DELAY}+", cmd[-1])
                    self.assertIn(f",R@{vb + C.CONTROL_DELAY}+", cmd[-1])
                else:
                    self.assertNotIn("--input", cmd)
                state_ok = "DIFFERS from the state" if pressed and mode == "unverified" else "the machine is the state's"
                lines = [f"state: check at vertical blank {vb}: {state_ok}"]
                for i, at in enumerate((vb + 30, vb + 90, vb + 150), 80 if pressed else 79):
                    offset = 80 if pressed and (mode in ("responds", "unverified", "fault") or
                                                mode == "later" and vb >= 2400) else 0
                    (out / f"frame_{i:06d}.png").write_bytes(rgb_png(1 + at % 100 + offset))
                    lines.append(f"gfx: frame {i} dumped (vblank {at})")
                if pressed and mode == "fault":
                    lines.append("FAULT c0000005 at 00000000")
                (out / "port.log").write_text("\n".join(lines) + "\n", encoding="utf-8")
                return types.SimpleNamespace(returncode=0)
            vbs = [423] if tag in ("idle", "pressed") else list(range(0, stop, 40))
            px = {"idle": 0, "pressed": 40, "late": 7}
            lines = []
            for i, vb in enumerate(vbs):
                active = tag == "adv1500" and 1620 <= vb <= 2100 or mode == "later" and tag == "adv2400" and 2520 <= vb <= 3000
                p = px.get(tag, 100 + vb // 40 % 100 if active else 50)
                (out / f"frame_{i:06d}.png").write_bytes(rgb_png(p))
                lines.append(f"gfx: frame {i} dumped (vblank {vb})")
            (out / "port.log").write_text("\n".join(lines) + "\n", encoding="utf-8")
            return types.SimpleNamespace(returncode=0)

        with mock.patch.object(C.subprocess, "run", side_effect=run):
            nums, paths = C.start_check(self.d / "port.exe", self.d / "disc.gdi", self.d / mode, save_state=save_state)
        return nums, paths, dict(calls)

    def test_start_check_m4_and_checkpoint(self):
        nums, paths, calls = self.check_with_control("responds")
        self.assertEqual(len(calls), 10)  # idle, pressed, late, 4 advance runs, checkpoint, 2 branches
        self.assertEqual(nums["milestone"], "M4")
        self.assertTrue(nums["gameplay_control_responds"])
        self.assertEqual((nums["gameplay_end_press_vb"], nums["gameplay_vb"]), (1500, 1640))
        self.assertTrue(pathlib.Path(paths["gameplay frame"]).is_file())
        self.assertEqual(pathlib.Path(paths["checkpoint"]).read_bytes(), b"PGSTATE")
        self.assertEqual(nums["checkpoint"], "m4_gameplay at vertical blank 1640")
        adv = calls["adv1500"]
        self.assertTrue(adv[-1].endswith("A@1500+10") and "START@1350+10" in adv[-1])
        self.assertFalse(any((self.d / "responds").glob("tmp*")))  # the runs' folders go

    def test_animated_window_without_verified_control_response_stays_at_m3(self):
        for mode in ("animated", "unverified", "fault"):
            with self.subTest(mode=mode):
                nums, paths, calls = self.check_with_control(mode)
                self.assertEqual(nums["milestone"], "M3")
                self.assertFalse(nums["gameplay_advance"])
                self.assertFalse(nums["gameplay_control_responds"])
                self.assertIn("control_pressed_1640", calls)
                self.assertNotIn("gameplay frame", paths)
                self.assertTrue(paths["checkpoint"].endswith("m3_menu_vb000423.state"))

    def test_m4_verifies_with_a_temporary_checkpoint_when_state_output_is_off(self):
        nums, paths, _ = self.check_with_control("responds", save_state=False)
        self.assertEqual(nums["milestone"], "M4")
        self.assertTrue(nums["gameplay_control_responds"])
        self.assertNotIn("checkpoint", paths)
        self.assertFalse(list((self.d / "responds").rglob("*.state")))

    def test_m4_looks_past_the_first_animated_window(self):
        nums, paths, calls = self.check_with_control("later")
        self.assertIn("control_pressed_1640", calls)
        self.assertIn("control_pressed_2520", calls)
        self.assertEqual((nums["milestone"], nums["gameplay_end_press_vb"]), ("M4", 2400))
        self.assertTrue(paths["checkpoint"].endswith("m4_gameplay_vb002520.state"))

    def test_m3_only_checkpoint_at_the_menu(self):
        def run(cmd, **kwargs):
            out = pathlib.Path(cmd[cmd.index("--dump-dir") + 1])
            if "--state-save" in cmd:
                self.assertEqual(cmd[cmd.index("--state-save") + 1], "423:1")
                self.assertTrue(cmd[-1].endswith("A@300+10"))
                (out / "data" / "states").mkdir(parents=True)
                (out / "data" / "states" / "slot1.state").write_bytes(b"S")
                return types.SimpleNamespace(returncode=0)
            (out / "frame_000001.png").write_bytes(rgb_png(40 if out.name == "pressed" else 9))
            (out / "port.log").write_text("gfx: frame 1 dumped (vblank 423)\n", encoding="utf-8")
            return types.SimpleNamespace(returncode=0)

        with mock.patch.object(C.subprocess, "run", side_effect=run):
            nums, paths = C.start_check(self.d / "port.exe", self.d / "disc.gdi", self.d / "out", advance=False)
        self.assertEqual((nums["milestone"], nums["checkpoint"]), ("M3", "m3_menu at vertical blank 423"))
        self.assertTrue(paths["checkpoint"].endswith("m3_menu_vb000423.state"))


if __name__ == "__main__":
    unittest.main()
