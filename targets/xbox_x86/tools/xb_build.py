"""Build and run the original Xbox C runner: many functions at once (the slice judge: slice_judge.py) or one function
on its harness (the kit's check: ../xb_check.py), with the judge's compiler through core/ccdriver: MSVC on Windows,
clang elsewhere, DP_JUDGE_CC=clang|msvc picks one. Flags are the driver's (/O1 /fp:strict /W4 /WX, or clang's
equivalents): a warning fails that function alone.

One function's build links the target's runtime as objects made once per content (core/check.runtime_objs: the
runtime's files, the compiler and its flags), so a check compiles only the function and a one-line address table.
Nearest existing: core/check.build - it builds the SH-4 thunk and runner (runner.c, tc_rt.c), not this target's
xb_runner.c and its function table; slice_judge.py held this code before and is now its caller, so the kit's check
never imports the slice judge.
"""
import concurrent.futures
import json
import os
import pathlib
import re
import shutil
import time

HERE = pathlib.Path(__file__).resolve().parent
DP = HERE.parents[2]
RT = HERE.parent / "runtime"
MSVC_DIAG = re.compile(r"([0-9a-f]{8})\.c\((\d+)\) ?: (?:fatal )?(error|warning) (\w+): (.*)")
CLANG_DIAG = re.compile(r"[0-9a-f]{8}\.c[:]\d+[:]\d+[:] (?:fatal )?(error|warning): (.*)")


def kit(ws_dir):
    """core/paths, ccdriver and the config, bound to the workspace as the kit's project (core/paths needs one)."""
    import sys
    if str(DP) not in sys.path:
        sys.path.insert(0, str(DP))
    os.environ["DECOMP_PROJECT"] = str(pathlib.Path(ws_dir).resolve())
    from core import ccdriver, paths, toolcfg
    return ccdriver, paths, toolcfg.load(DP)


def table_c(built):
    """The sorted address table the runner searches, of the functions that built."""
    table = ['#include "xb_rt.h"'] + ["void xb_fn_%s(XbCpu *c);" % a for a in built]
    table += ["const XbEntry xb_table[] = {"] + ["    {0x%su, xb_fn_%s}," % (a, a) for a in built]
    return "\n".join(table + ["    {0xffffffffu, 0}", "};", "const u32 xb_table_n = %du;" % len(built), ""])


def _compile_each(paths, cc, flags, env, out, units, obj, ext):
    """Each unit as its own translation unit, in a bounded pool of the compiler's processes: {stem: (rc, output)}."""
    def one(u):
        cmd = [cc, "-c", *flags, "-o", str(obj / (u.stem + ext)), str(u)]
        rc, text, reason = paths.run_bounded(cmd, 300, cwd=str(out), env=env)
        return u.stem, (rc if not reason else -1, text)

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, min(os.cpu_count() or 2, 16))) as pool:
        return dict(pool.map(one, units))


def _build_clang(drv, cfg, paths, out, cdir):
    """The clang route: one compile per function (-c, in a pool), the warning of a function fails that function alone."""
    env = drv.env(cfg)
    cc = drv.find(env, cfg)
    obj = out / "obj"
    obj.mkdir(parents=True, exist_ok=True)
    for f in [*obj.glob("*.obj"), *obj.glob("*.o")]:
        f.unlink()
    srcs = sorted(cdir.glob("*.c"))
    flags = [*drv.flags(), f"-I{RT}"]
    done = _compile_each(paths, cc, flags, env, out, srcs, obj, drv.obj)
    errors = {}
    for stem, (rc, text) in done.items():
        if rc != 0:
            m = CLANG_DIAG.search(text)
            errors[stem] = "%s: %s" % (m.group(1), m.group(2).strip()) if m else "build failed: " + text.strip()[-200:]
    built = sorted(s.stem for s in srcs if s.stem not in errors and (obj / (s.stem + drv.obj)).exists())
    (out / "xb_table.c").write_text(table_c(built), encoding="utf-8")
    rts = sorted(RT.glob("*.c"))
    done = _compile_each(paths, cc, flags, env, out, [out / "xb_table.c", *rts], obj, drv.obj)
    bad = [t for r, t in done.values() if r != 0]
    if bad:
        print(bad[0][-3000:])
        return None, errors
    exe = out / ("runner.exe" if os.name == "nt" else "runner")
    names = [obj / (a + drv.obj) for a in built + ["xb_table"] + [r.stem for r in rts]]
    (out / "obj.rsp").write_text("\n".join('"%s"' % n.as_posix() for n in names), encoding="utf-8")
    rc, text3, reason = paths.run_bounded([cc, "-o", str(exe), "@" + str(out / "obj.rsp"), *drv.LIBM], 300, cwd=str(out), env=env)
    if rc != 0:
        print(text3[-3000:])
        return None, errors
    return exe, errors


def build(out, cdir, ws_dir):
    """The runner (runner.exe on Windows, runner elsewhere) from every C file of cdir; returns (runner or None, {addr: build error})."""
    ccdriver, paths, cfg = kit(ws_dir)
    drv = ccdriver.get(cfg)
    if drv.name != "msvc":
        return _build_clang(drv, cfg, paths, out, cdir)
    env = drv.env(cfg)
    cl = drv.find(env, cfg)
    obj = out / "obj"
    obj.mkdir(parents=True, exist_ok=True)
    for f in obj.glob("*.obj"):
        f.unlink()
    srcs = sorted(cdir.glob("*.c"))
    (out / "c.rsp").write_text("\n".join('"%s"' % s for s in srcs), encoding="utf-8")
    head = [cl, *drv.flags(), "/c", "/MP", f"/I{RT}", f"/Fo{obj}\\"]
    rc, text, reason = paths.run_bounded([*head, "@" + str(out / "c.rsp")], 840, cwd=str(out), env=env)
    errors = {}
    for m in MSVC_DIAG.finditer(text):
        if m.group(4) != "C2220":  # "warning treated as an error": the warning itself follows
            errors.setdefault(m.group(1), "%s %s: %s" % (m.group(3), m.group(4), m.group(5).strip()))
    built = sorted(s.stem for s in srcs if (obj / (s.stem + ".obj")).exists() and s.stem not in errors)
    (out / "xb_table.c").write_text(table_c(built), encoding="utf-8")
    rts = sorted(RT.glob("*.c"))
    rc, text2, reason = paths.run_bounded([*head, str(out / "xb_table.c"), *map(str, rts)], 300, cwd=str(out), env=env)
    if rc != 0:
        print(text2[-3000:])
        return None, errors
    (out / "obj.rsp").write_text("\n".join('"%s"' % (obj / (a + ".obj")) for a in built + ["xb_table"] + [r.stem for r in rts]),
                                 encoding="utf-8")
    exe = out / "runner.exe"
    rc, text3, reason = paths.run_bounded([cl, "/nologo", f"/Fe{exe}", "@" + str(out / "obj.rsp")], 300, cwd=str(out), env=env)
    if rc != 0:
        print(text3[-3000:])
        return None, errors
    return exe, errors


def run(out, ws_dir, cdir=None, job=None, mem=None, got="got.txt"):
    """Build every C file of cdir (default OUT/c) and run the job: OUT/got.txt. None when it did not build or run."""
    paths = kit(ws_dir)[1]
    out, ws = pathlib.Path(out).resolve(), pathlib.Path(ws_dir).resolve()
    t0 = time.perf_counter()
    exe, errors = build(out, pathlib.Path(cdir or out / "c").resolve(), ws_dir)
    t1 = time.perf_counter()
    (out / "build_errors.json").write_text(json.dumps(errors, indent=1), encoding="utf-8")
    if exe is None:
        return None
    base = json.loads((ws / "image.json").read_text(encoding="utf-8"))["base"]
    rc, text, reason = paths.run_bounded([str(exe), str(ws / "image.bin"), "%x" % base, str(job or out / "job.txt"),
                                          str(mem or out / "mem.bin"), str(out / got)], 840, cwd=str(out))
    t2 = time.perf_counter()
    if rc != 0:
        print("runner failed:", rc, reason, text[-2000:])
        return None
    return dict(build_s=round(t1 - t0, 1), run_s=round(t2 - t1, 1), build_errors=len(errors))


def build_one(cfg, bdir, work_file, addr, include_dirs=()):
    """bdir/runner.exe from one function's C (its own name ADDR.c, a one-entry table and the cached runtime objects);
    (runner or None, [messages]): any warning or error fails it."""
    from core import ccdriver, paths
    from core import check as core_check
    drv = ccdriver.get(cfg)
    env = drv.env(cfg)
    cc = drv.find(env, cfg)
    rts = tuple(sorted(p.name for p in RT.glob("*.c")))
    rt = core_check.runtime_objs(cc, env, srcs=rts, extra=None, drv=drv)  # build/runtime_obj/KEY: once per content
    bdir = pathlib.Path(bdir)
    shutil.copyfile(work_file, bdir / f"{addr}.c")
    (bdir / "xb_table.c").write_text(table_c([addr]), encoding="utf-8")
    units = [bdir / f"{addr}.c", bdir / "xb_table.c"]
    others = list(map(str, rt)) if rt else [str(RT / s) for s in rts]
    exe = bdir / "runner.exe"
    if drv.name == "msvc":
        cmd = [cc, *drv.flags(), *(f"/I{d}" for d in (*include_dirs, RT)), f"/Fo{bdir}\\", f"/Fe{exe}",
               *(x for u in units for x in ("/Tc", str(u))), *others]
    else:
        cmd = [cc, *drv.flags(), "-Wno-unused-command-line-argument", *(f"-I{d}" for d in (*include_dirs, RT)),
               "-o", str(exe), *map(str, units), *others, *drv.LIBM]
    rc, text, reason = paths.run_bounded(cmd, 300, cwd=str(bdir), env=env)
    msgs = [re.sub(r"^.*[\\/]([0-9a-f]{8}\.c)", r"\1", ln.strip()) for ln in text.splitlines()
            if ("error" in ln or "warning" in ln) and ".c" in ln and "C2220" not in ln][:20]
    if rc != 0 or reason or msgs or not exe.is_file():
        return None, msgs or [f"build failed ({reason or rc}): " + " | ".join(text.strip().splitlines()[-4:])[-300:]]
    return exe, []


def run_one(cfg, exe, ws_dir, job, mem, got):
    """(rc, output, reason) of the runner on one job, bounded by config "check_timeout_s"."""
    from core import paths
    ws = pathlib.Path(ws_dir)
    base = json.loads((ws / "image.json").read_text(encoding="utf-8"))["base"]
    return paths.run_bounded([str(exe), str(ws / "image.bin"), "%x" % base, str(job), str(mem), str(got)],
                             int(cfg.get("check_timeout_s") or 60), cwd=str(pathlib.Path(exe).parent))
