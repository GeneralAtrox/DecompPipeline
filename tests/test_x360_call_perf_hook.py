"""The Xbox 360 kit's xb_call.c against the Core's perf.h (runtime/xb_call.c: the sampler hook in thread_listed).
The hook calls PERF_ANY and perf_thread_stack, which only the multi-thread perf.h (Too Human's kit line) has; master's perf.h has
PERF_GAME and PERF_SHOW only, and the kit's `__has_include("perf.h")` took the hook there too, so the kit stopped compiling on master.
Syntax-only compile (x64 MSVC, /Zs) of xb_call.c, two ways: with master's real perf.h (must compile, hook off), and with a stand-in
perf.h that has PERF_ANY and perf_thread_stack (must compile, hook on: the plant is that the stand-in's call is seen).
Nearest existing: tests/test_x360_thread_list.py - the same cut-and-compile pattern, but it cuts the thread list out and
never includes perf.h, so it could not see this break.
Run: python -W error tests/test_x360_call_perf_hook.py"""
import os
import pathlib
import subprocess
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from test_xbox360_ppc import X360, tmpdir  # noqa: E402
from test_xbox360_glue import vcvars64  # noqa: E402

ROOT = X360.parents[1]
RT = X360 / "port" / "runtime"
STAND_IN = r'''#ifndef PERF_H
#define PERF_H
#include "base.h"
#define PERF_ANY (-1)
extern int g_perf_on;
void perf_thread(int which);
void perf_thread_stack(const u32 *ring, const volatile unsigned *depth, unsigned mask);
#endif
'''


def compile_call(d, extra_inc):
    vc = str(vcvars64()).replace("/", "\\")
    inc = " ".join(f'/I"{p}"' for p in extra_inc + [ROOT / "port" / "base", RT, X360 / "runtime", X360 / "port" / "games" / "too_human"])
    r = subprocess.run(f'cmd /d /s /c ""{vc}" >nul 2>&1 && cl /nologo /Zs /TC /W3 /DTC_PORT=1 {inc} "{RT / "xb_call.c"}""', cwd=d,
                       capture_output=True, text=True, errors="replace", timeout=300)
    return r.returncode, r.stdout


@unittest.skipUnless(os.name == "nt" and vcvars64(), "no Visual Studio tools on this machine")
class CallPerfHook(unittest.TestCase):
    def test_master_perf_h(self):
        d = tmpdir("x360ph_")
        rc, out = compile_call(d, [])
        self.assertEqual(rc, 0, out[-3000:])

    def test_multi_thread_perf_h(self):
        d = tmpdir("x360ph2_")
        (d / "perf.h").write_text(STAND_IN, encoding="utf-8")
        rc, out = compile_call(d, [d])
        self.assertEqual(rc, 0, out[-3000:])


if __name__ == "__main__":
    unittest.main()
