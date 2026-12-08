"""The judge's C compiler, one driver per compiler: MSVC on Windows (cl.exe: the very command lines check.py has always built) and clang
on Linux (the rented servers' Dreamcast coverage batches, .work/linux-audit/AUDIT.md area 7). check.py, junk_ram.py, verdict_memo.py and
the runtime warm-ups ask get() instead of naming cl.exe.

The clang flags stand for MSVC's /O1 /fp:strict /W4 /WX: -O1; -fno-strict-aliasing (MSVC assumes no strict aliasing);
-ffp-contract=off -frounding-math -ffp-exception-behavior=strict (/fp:strict: no fused multiply-add, the rounding mode and the FP flags are
honoured); -Wall -Wextra -Werror (clang-cl maps /W4 /WX to these); -Wno-self-assign (MSVC has no such warning: the one difference of the
clang study, .work/clang-test/RESULT.tsv, where clang-cl gave MSVC's verdict on 1,981 of 1,982 Saturn Bomberman functions);
-Wno-logical-op-parentheses (nor this one: the Dreamcast runtime's tc_rt.c has `a || b && c`, first Linux run, 2026-12-04);
-Wno-unused-function (MSVC's C4505 is off by default: the translator's unused static helpers, u2f and sq_wr8, failed 12 of 346 Pen Pen
functions at build under clang that pass under MSVC, same run); -Wno-unused-but-set-variable (MSVC has none: the Xbox 360 translator's
register locals set and never read, ctr, r0, r4, r5, failed 2 of 300 Too Human functions at build under clang that pass under MSVC,
MAGNUS 2026-12-04); -Wno-tautological-bitwise-compare (MSVC has none: an SH-4 `and #3,r0; cmp/eq #7,r0` is false in the game itself, and the
translator keeps the game's own compare with its load, `(rd32(r4) & 0x03u) == 0x7u`; Hydro Thunder 8c01c614 failed at build under clang
only, Linux 2026-12-06). Verdicts from
the two are kept apart: the clang identity goes into the judge stamp (verdict_memo.stamp_now), so a memo never mixes them.

DP_JUDGE_CC=clang (or msvc) picks the driver whatever the system: clang on Windows builds against the Visual Studio environment (its
headers, C runtime and link.exe, so _WIN32 code paths, as MSVC's) and takes no -lm; it is how a Windows machine compares the two compilers'
verdicts on one sample (the Xbox 360 judge's Linux readiness, 2026-12-04). Unset: MSVC on Windows, clang elsewhere, as before.

On Linux the runner keeps its name runner.exe (onestart, junk_ram and the build folders name it; Linux ignores the extension), objects are
.o, and the float min/max check reads the assembly clang wrote (work.s, then assembled into the runner: the listing is what runs, as MSVC's
/FA listing is of the object it links).

Nearest existing: core/toolcfg.py - it loads and pins the Visual Studio environment (vcvars, the SDK hash), not the command lines; check.py
built those inline for cl.exe only, and four tools repeated its runtime warm-up with cl.exe by name.
"""
import os
import shutil
import subprocess

from . import paths


def _path(env):
    return next((v for k, v in env.items() if k.upper() == "PATH"), "")


class Msvc:
    name, obj, listing = "msvc", ".obj", "work.asm"
    FLAGS = ("/nologo", "/O1", "/fp:strict", "/W4", "/WX")

    def env(self, cfg):
        from . import check
        return check.msvc_env(cfg)

    def find(self, env, cfg=None):
        cl = shutil.which("cl.exe", path=_path(env))
        if not cl:
            raise RuntimeError("cl.exe not found in the Visual Studio environment")
        return cl

    def flags(self, opt=None):
        """The judge's flags, or (the nativiser's copies) with opt for /O1; with the judge's C runtime (paths.judge_crt)."""
        return (*(self.FLAGS if not opt else (opt if f == "/O1" else f for f in self.FLAGS)), *paths.judge_crt())

    def runtime_cmd(self, cc, out_dir, srcs, extra):
        return [cc, "/c", *self.FLAGS, "/TC", *extra, f"/I{paths.RUNTIME}", f"/Fo{out_dir}\\", *srcs]

    def define(self, name, value):
        return f"/D{name}={value}"

    def plain_cmds(self, cc, bdir, extra, rt, srcs):
        """bdir/runner.exe from work.c, thunk.c and the runtime (objects rt, else sources srcs) at FLAGS plus extra, without the C runtime
        switch or a listing: the Xbox 360 judge's build (x360_check.build), the very command it built inline before this driver."""
        head = [cc, *self.FLAGS, *extra, f"/I{paths.RUNTIME}", f"/Fo{bdir}\\", f"/Fe{bdir / 'runner.exe'}"]
        return [[*head, "/Tc", str(bdir / "work.c"), "/Tc", str(bdir / "thunk.c"), *map(str, rt)] if rt else
                [*head, "/TC", str(bdir / "work.c"), str(bdir / "thunk.c"), *(str(paths.RUNTIME / s) for s in srcs)]]

    def build_cmds(self, cc, bdir, opt, rt, srcs):
        """The commands that build bdir/runner.exe from work.c, thunk.c and the runtime (its objects rt, else its sources srcs), leaving the
        listing of work.c (self.listing) beside them."""
        head = [cc, *self.flags(opt), f"/I{paths.RUNTIME}", f"/Fo{bdir}\\", "/FA", f"/Fa{bdir}\\", f"/Fe{bdir / 'runner.exe'}"]
        return [[*head, "/Tc", str(bdir / "work.c"), "/Tc", str(bdir / "thunk.c"), *map(str, rt)] if rt else
                [*head, "/TC", str(bdir / "work.c"), str(bdir / "thunk.c"), *(str(paths.RUNTIME / s) for s in srcs)]]

    def od_cmd(self, cc, bdir):
        """work.c alone, unoptimized (the float min/max fallback), into bdir/work + self.obj."""
        return [cc, "/nologo", "/c", "/Od", "/fp:strict", "/W4", "/WX", *paths.judge_crt(), "/TC", f"/I{paths.RUNTIME}",
                f"/Fo{bdir}\\", str(bdir / "work.c")]

    def link_cmd(self, cc, bdir, objs):
        return [cc, "/nologo", f"/Fe{bdir / 'runner.exe'}", *map(str, objs)]

    def identity(self, cfg=None):
        """None: MSVC's identity is verdict_memo's compiler line (the Visual Studio environment caches), as before this driver."""
        return None


class Clang:
    name, obj, listing = "clang", ".o", "work.s"
    FLAGS = ("-O1", "-fno-strict-aliasing", "-ffp-contract=off", "-frounding-math", "-ffp-exception-behavior=strict", "-Wall",
             "-Wextra", "-Werror", "-Wno-self-assign", "-Wno-logical-op-parentheses",
             "-Wno-unused-function", "-Wno-unused-but-set-variable", "-Wno-tautological-bitwise-compare") + (("--target=x86_64-pc-windows-msvc",) if os.name == "nt" else ())  # Windows: vcvars64's x64 libraries
    OPT = {"/O1": "-O1", "/O2": "-O2", "/Ox": "-O3", "/Od": "-O0"}  # the nativiser's MSVC levels (dp_judge.py --cl-opt)
    _IDS = {}

    LIBM = () if os.name == "nt" else ("-lm",)  # Windows: the C runtime holds the math functions

    def env(self, cfg):
        if os.name == "nt":  # DP_JUDGE_CC=clang on Windows: the Visual Studio headers, libraries and linker
            from . import check
            return check.msvc_env(cfg)
        return dict(os.environ)

    def find(self, env, cfg=None):
        """config "cc" (config.local.json: this machine's clang), else clang on PATH."""
        want = str((cfg or {}).get("cc") or "clang")
        cc = shutil.which(want, path=_path(env)) or (want if os.path.isfile(want) else None)
        if not cc:
            raise RuntimeError(f"clang not found ({want}): install it, or give its path as \"cc\" in config.local.json")
        return cc

    def flags(self, opt=None):
        if not opt:
            return self.FLAGS
        assert opt in self.OPT, f"no clang level for {opt!r} (known: {', '.join(self.OPT)})"
        return tuple(self.OPT[opt] if f == "-O1" else f for f in self.FLAGS)

    def runtime_cmd(self, cc, out_dir, srcs, extra):
        """extra: its clang flags (-D...: the Xbox 360 judge's define); MSVC's C runtime switch (/MD) is dropped. names.o in cwd out_dir."""
        return [cc, "-c", *self.FLAGS, *(e for e in extra if e.startswith("-")), f"-I{paths.RUNTIME}", "-x", "c", *srcs]

    def define(self, name, value):
        return f"-D{name}={value}"

    def plain_cmds(self, cc, bdir, extra, rt, srcs):
        return [[cc, *self.FLAGS, *extra, "-Wno-unused-command-line-argument", f"-I{paths.RUNTIME}", "-o", str(bdir / "runner.exe"),
                 str(bdir / "work.c"), str(bdir / "thunk.c"), *(map(str, rt) if rt else (str(paths.RUNTIME / s) for s in srcs)), *self.LIBM]]

    def build_cmds(self, cc, bdir, opt, rt, srcs):
        inc = f"-I{paths.RUNTIME}"
        return [[cc, *self.flags(opt), inc, "-S", "-o", str(bdir / self.listing), str(bdir / "work.c")],
                [cc, *self.flags(opt), "-Wno-unused-command-line-argument", inc, "-o", str(bdir / "runner.exe"), str(bdir / self.listing), str(bdir / "thunk.c"),
                 *(map(str, rt) if rt else (str(paths.RUNTIME / s) for s in srcs)), *self.LIBM]]

    def unit_cmd(self, cc, bdir, unit):
        """bdir/unit.c alone, at the judge's level, into bdir/unit.o (the unoptimized fallback's thunk)."""
        return [cc, "-c", *self.FLAGS, f"-I{paths.RUNTIME}", "-o", str(bdir / f"{unit}{self.obj}"), str(bdir / f"{unit}.c")]

    def od_cmd(self, cc, bdir):
        return [cc, "-c", *self.flags("/Od"), f"-I{paths.RUNTIME}", "-o", str(bdir / f"work{self.obj}"), str(bdir / "work.c")]

    def link_cmd(self, cc, bdir, objs):
        return [cc, "-o", str(bdir / "runner.exe"), *map(str, objs), *self.LIBM]

    def identity(self, cfg=None):
        """The judge stamp's line: clang's own version line, its file (path, size, mtime) and the flags."""
        try:  # the process environment, not env(): on Windows that loads the Visual Studio environment, whose cache check takes the stamp
            cc = self.find(dict(os.environ), cfg)
            st = os.stat(cc)
        except (RuntimeError, OSError) as e:
            return f"clang - ({e})"
        k = (cc, st.st_size, st.st_mtime_ns)
        if k not in self._IDS:
            r = subprocess.run([cc, "--version"], capture_output=True, text=True, timeout=60)
            self._IDS[k] = (r.stdout.splitlines() or ["-"])[0].strip()
        return f"clang {self._IDS[k]} file {k} flags {' '.join(self.FLAGS)}"


def get(cfg=None):
    """The judge's compiler on this machine: DP_JUDGE_CC (clang or msvc) when set, else MSVC on Windows, clang elsewhere."""
    want = os.environ.get("DP_JUDGE_CC", "").lower()
    assert want in ("", "msvc", "clang"), f"DP_JUDGE_CC={want!r}: clang or msvc"
    return Msvc() if (want or ("msvc" if os.name == "nt" else "clang")) == "msvc" else Clang()


def warm(cfg):
    """The shared runtime objects (build/runtime_obj) compiled once, before parallel builds race to make them. Nothing when the compiler is
    not found (each build then reports it)."""
    from . import check
    drv = get(cfg)
    env = drv.env(cfg)
    try:
        cc = drv.find(env, cfg)
    except RuntimeError:
        return
    check.runtime_objs(cc, env, drv=drv)
