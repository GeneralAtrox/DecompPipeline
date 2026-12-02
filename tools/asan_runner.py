"""Builds the judge's harness runner (targets/<cpu>/runtime + work.c + thunk.c) with AddressSanitizer and runs it over a small
fixed set of starts of one game; prints one `RESULT starts worst_exit asan_errors [first error]` line. Run by asan_run.py.

Nearest existing: core/check.py (build, gen_thunk) - it builds the runner as the judge does (/MT, no ASan) and needs vectors
from a judge pass; this reuses its thunk, flags and environment and adds /MD /fsanitize=address with synthetic vectors.

    py -3.12 tools/asan_runner.py --project <game decomp folder> --image <game binary> --work <folder> [--count 12]

The starts: the first COUNT functions (by address) of the game's matched/ C whose harness meta has no callees, each run twice
(plain, and with the list reset, DP_JUDGE_LIST_RESET=1) over five fixed vectors, then once more with the junk-RAM pass in
the same start (core/onestart: the game image, then its junk image after "go", list reset on). The runner is kept per content, so only a
changed runtime or work.c is compiled again. ASan libraries (static runtime thunk and dynamic DLL for x64) are found in an
installed Visual Studio of the compiler's own toolset version (any edition), by a glob: nothing is installed or downloaded.
"""
import argparse
import glob
import hashlib
import json
import os
import pathlib
import re
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
THUNK_LIB = "clang_rt.asan_static_runtime_thunk-x86_64.lib"
VECTORS = [(0, 0, 0, 0), (1, 2, 3, 4), (0x8c010000, 0x10, 0x8c020000, 0), (0xFFFFFFFF, 0x7FFFFFFF, 0x80000000, 1),
           (0x8c200000, 0x8c200010, 4, 8)]
FLAGS = ["/nologo", "/MD", "/Zi", "/FS", "/fsanitize=address", "/O1", "/fp:strict", "/W4"]


def find_libs(env):
    """(lib\\x64 folder, bin\\HostX64\\x64 folder) with the ASan x64 libraries, of the compiler's toolset version first."""
    ver = next((v for k, v in env.items() if k.upper() == "VCTOOLSVERSION"), "").strip("\\") or "*"
    pats = [f"{pf}/Microsoft Visual Studio/*/*/VC/Tools/MSVC/{v}/lib/x64/{THUNK_LIB}"
            for v in (ver, "*") for pf in (os.environ.get("ProgramFiles", ""), os.environ.get("ProgramFiles(x86)", "")) if pf]
    for p in pats:
        for hit in sorted(glob.glob(p), reverse=True):
            lib = pathlib.Path(hit).parent
            dll = lib.parents[1] / "bin" / "HostX64" / "x64"
            if (dll / "clang_rt.asan_dynamic-x86_64.dll").is_file():
                return lib, dll
    raise RuntimeError(f"no Visual Studio with the ASan x64 libraries ({THUNK_LIB}) found for toolset {ver}")


def starts(ws, count):
    """[(addr, meta)] of the first count leaf functions with matched C, by address."""
    out = []
    for c in sorted((ws / "matched").glob("*.c")):
        m = ws / "harness" / c.stem / "meta.json"
        if m.is_file():
            meta = json.loads(m.read_text(encoding="utf-8"))
            if not meta.get("callees") and not meta.get("unsupported") and not meta.get("globals"):
                out.append((c.stem, meta))
        if len(out) == count:
            break
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True)
    ap.add_argument("--image", required=True)
    ap.add_argument("--work", required=True)
    ap.add_argument("--count", type=int, default=12)
    a = ap.parse_args()
    os.environ["DECOMP_PROJECT"] = a.project
    sys.path.insert(0, str(ROOT))
    from core import check, junk_ram, paths  # noqa: E402  (they read DECOMP_PROJECT)
    ws, work = pathlib.Path(a.project), pathlib.Path(a.work)
    cfg = paths.config()
    env = dict(check.msvc_env(cfg))
    cl = next(pathlib.Path(p) / "cl.exe" for p in next(v for k, v in env.items() if k.upper() == "PATH").split(os.pathsep)
              if (pathlib.Path(p) / "cl.exe").is_file())
    lib, dll = find_libs(env)
    env["LIB"] = os.pathsep.join([str(lib), next(v for k, v in env.items() if k.upper() == "LIB")])
    env["PATH"] = os.pathsep.join([str(dll), next(v for k, v in env.items() if k.upper() == "PATH")])
    chosen = starts(ws, a.count)
    if len(chosen) < a.count:
        sys.exit(f"RESULT 0 refused 1 only {len(chosen)} leaf functions with matched C in {ws}")
    rt = paths.RUNTIME
    rtkey = hashlib.sha256(b"".join(f.name.encode() + f.read_bytes() for f in sorted(rt.iterdir()) if f.is_file())
                           + repr((FLAGS, str(cl))).encode()).hexdigest()[:16]
    rtd = work / "rt" / rtkey
    objs = [rtd / f"{s[:-2]}.obj" for s in check.RUNTIME_SRCS]
    t0 = time.time()
    if not all(o.is_file() for o in objs):
        rtd.mkdir(parents=True, exist_ok=True)
        rc, out, why = paths.run_bounded([str(cl), "/c", *FLAGS, "/TC", f"/I{rt}", f"/Fo{rtd}\\", f"/Fd{rtd}\\rt.pdb",
                                          *(str(rt / s) for s in check.RUNTIME_SRCS)], 300, cwd=rtd, env=env)
        if rc != 0 or why:
            sys.exit(f"RESULT 0 build 1 runtime does not build under ASan: {' '.join(out.split())[-300:]}")
    (work / "tmp").mkdir(parents=True, exist_ok=True)
    table = paths.fsca_table() if cfg.get("fsca_table") else paths.FSCA_TABLE
    n = worst = errs = 0
    jimg = work / "junk_image.bin"  # core/junk_ram's padding of the game image: the onestart run's second image
    jimg.write_bytes(junk_ram.junk_image(pathlib.Path(a.image).read_bytes()))
    first = ""
    for addr, meta in chosen:
        d = work / "fn" / addr
        d.mkdir(parents=True, exist_ok=True)
        (d / "work.c").write_bytes((ws / "matched" / f"{addr}.c").read_bytes())
        (d / "thunk.c").write_text(check.gen_thunk(meta), encoding="utf-8")
        key = hashlib.sha256((rtkey + (d / "work.c").read_text(errors="replace") + (d / "thunk.c").read_text()).encode()).hexdigest()
        exe = d / "runner.exe"
        if not (exe.is_file() and (d / "key").is_file() and (d / "key").read_text() == key):
            rc, out, why = paths.run_bounded([str(cl), *FLAGS, f"/I{rt}", f"/Fo{d}\\", f"/Fd{d}\\r.pdb", f"/Fe{exe}", "/Tc",
                                              str(d / "work.c"), "/Tc", str(d / "thunk.c"), *map(str, objs)], 300, cwd=d, env=env)
            if rc != 0 or why:
                sys.exit(f"RESULT {n} build 1 {addr} does not build under ASan: {' '.join(out.split())[-300:]}")
            (d / "key").write_text(key)
        (d / "vectors.txt").write_text("".join(f"V {i} dev\nR {x:x} {y:x} {z:x} {w:x}\nF 0 0 0 0 0 0 0 0\nE\n"
                                               for i, (x, y, z, w) in enumerate(VECTORS)))
        for reset in (False, True, "onestart"):
            renv = dict(env, TEMP=str(work / "tmp"), TMP=str(work / "tmp"), ASAN_OPTIONS="continue_on_error=1")
            if reset:
                renv["DP_JUDGE_LIST_RESET"] = "1"
            two = [str(jimg), str(d / "actual_junk.txt")] if reset == "onestart" else []
            rc, out, why = paths.run_bounded([str(exe), a.image, str(paths.CODE_RANGES), str(table), str(d / "vectors.txt"),
                                              "dev", str(d / "actual.txt"), *two], 120, cwd=d, env=renv,
                                             stdin_text="go\n" if two else None)
            e = re.findall(r"ERROR: AddressSanitizer: [^\n]*", out)
            n += 1
            errs += len(e)
            if rc not in (0, paths.LIST_RESET_RC) or why:  # a reset-check failure is the judge's own verdict, not ASan's
                worst = rc if rc is not None else why
            first = first or (e[0][:160] if e else "")
    print(f"RESULT {n} {worst} {errs} {first}".rstrip(), f"built/ran in {time.time() - t0:.0f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
