"""Link translated ARM/Thumb C and the GBA kit against the shared Windows port base.

Nearest existing: port/tools/build_native.py - links the native-game console instead of the GBA bus and presenter.
"""
import argparse
from pathlib import Path
import shutil
import sys

PORT = Path(__file__).resolve().parents[1]
ROOT = PORT.parents[2]
BASE = ROOT / "port" / "base"
RUNTIME = PORT / "runtime"
sys.path.insert(0, str(ROOT / "port" / "tools"))
from build_native import build_saturn, cl_step, vcvars64  # noqa: E402


def build(exe, translated, *, sdl=None, jobs=4):
    exe = Path(exe).resolve()
    exe.parent.mkdir(parents=True, exist_ok=True)
    sc = build_saturn
    sdl = Path(sdl).resolve() if sdl else sc.sdl3(exe, "x64-windows")
    vc = vcvars64()
    base = sorted(BASE.glob("*.c")) + sorted(BASE.glob("*.cpp")) + sorted(BASE.glob("third_party/*.cpp"))
    gba = sorted(s for s in RUNTIME.glob("*.c") if s.stem != "gba_gpu_replay")
    gba += [Path(s).resolve() for s in translated]
    shared = [f"/MP{jobs}", f"/I{BASE}", f"/I{sdl / 'include'}"]
    strict = sc.FLAGS + ["/std:c11", "/utf-8", "/DWIN32_LEAN_AND_MEAN",
                         f"/I{PORT.parent / 'translator' / 'rt'}"]
    # Same warning boundary as build_native.py. The kit and translated C use /W4 /WX.
    base_flags = [f for f in sc.FLAGS if f not in ("/W4", "/WX")] + sc.CXX_FLAGS + ["/W3"]
    objects = []
    for name, flags, sources in (("base", base_flags, base), ("gba", strict, gba)):
        obj = exe.parent / f"obj_{name}"
        obj.mkdir(exist_ok=True)
        ok, log = cl_step(vc, name, flags + shared + ["/c", f"/Fo{obj}/"] + list(map(str, sources)),
                          exe.parent, 120)
        if not ok:
            raise RuntimeError("\n".join(log))
        objects.extend(obj / f"{s.stem}.obj" for s in sources)
    ok, log = cl_step(vc, "link", ["/nologo", f"/Fe{exe}"] + list(map(str, objects)),
                      exe.parent, 90, ["/link", "/WX", f"/LIBPATH:{sdl / 'lib'}", "SDL3.lib", *sc.KITLIBS])
    if not ok:
        raise RuntimeError("\n".join(log))
    shutil.copy2(sdl / "bin" / "SDL3.dll", exe.parent / "SDL3.dll")
    return exe


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", required=True)
    parser.add_argument("--sdl", help="preinstalled x64-windows SDL3 triplet")
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("translated", nargs="+", help="generated GBA translation units")
    args = parser.parse_args()
    print(build(args.exe, args.translated, sdl=args.sdl, jobs=args.jobs))


if __name__ == "__main__":
    main()
