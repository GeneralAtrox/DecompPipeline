"""The port base's netplay framework (port/base/netplay.c, np_udp.c) with no game: tests/netplay_check.c drives a fake
deterministic game through the adapter as 2, 3 and 4 copies in one process, over real UDP on 127.0.0.1.

- clean2/3/4: every copy runs every tick and ends with the same state; later joiners replay and take their own seats;
- bad2/3/4: the same under a planted bad network on every copy (10% loss, 30 ms lag, up to 20 ms jitter);
- desync3: a divergence planted on one copy stops every copy at the next state check;
- drop3, leave3: a player whose link goes, or who says goodbye, leaves an empty seat while the rest play on in step;
- hostleave3: the host leaving stops every joiner at the same tick;
- full2: a caller for a full room is turned away; version2: a copy with other game data is refused.

Not in the suite (about 4 minutes): `netplay_check soak2 PORT`, Robo Pit's bad-network run without the game (two copies,
unpaced, 6000 ticks, a check every 50, 5 s drop time, 10% loss, 30 ms lag, up to 20 ms jitter).

Only where Visual Studio's 32-bit tools are found (tests/test_lockstep.py NO_VC says how), skipped elsewhere. Uses UDP
ports 39700-39720 on loopback. Run on laptop2 or MAGNUS, not the main laptop.

usage: python -W error tests/test_netplay.py
"""
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

TOOL = pathlib.Path(__file__).resolve().parents[1]
BASE = TOOL / "port" / "base"
sys.path.insert(0, str(TOOL / "port" / "tools"))
sys.path.insert(0, str(TOOL / "tests"))

import game_config  # noqa: E402
from test_lockstep import HAVE_VC, NO_VC  # noqa: E402

SOURCES = ["netplay.c", "np_udp.c", "net_link.c", "net_inputs.c"]
SCENARIOS = ["clean2", "clean3", "clean4", "bad2", "bad3", "bad4", "desync3", "drop3", "leave3", "hostleave3", "full2", "version2"]


@unittest.skipUnless(HAVE_VC, NO_VC)
class Netplay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = pathlib.Path(tempfile.mkdtemp(prefix="netplay_"))
        shutil.copy(TOOL / "tests" / "netplay_check.c", cls.d)
        vc = str(game_config.vcvars32()).replace("/", "\\")
        src = " ".join(f'"{BASE / s}"' for s in SOURCES)
        r = subprocess.run(f'cmd /d /s /c ""{vc}" >nul 2>&1 && cl /nologo /TC /std:c11 /W4 /WX /O2 /I"{BASE}" '
                           f'netplay_check.c {src} /Fe:netplay_check.exe"', cwd=cls.d, capture_output=True, text=True, timeout=300)
        if r.returncode:
            raise AssertionError("netplay_check did not build:\n" + r.stdout[-4000:] + r.stderr[-2000:])

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.d, ignore_errors=True)

    def test_scenarios(self):
        for i, s in enumerate(SCENARIOS):
            with self.subTest(scenario=s):
                r = subprocess.run([str(self.d / "netplay_check.exe"), s, str(39700 + i)], capture_output=True, text=True, timeout=150)
                print(r.stdout.strip())
                self.assertEqual(r.returncode, 0, r.stdout[-3000:] + r.stderr[-1000:])
                self.assertIn(f"PASS {s}", r.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
