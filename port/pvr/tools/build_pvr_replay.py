"""Build the game-free PowerVR replay using the kit's shader recipes and MSVC helpers.

Nearest existing: port/tools/build.py - compiles a port with a game and the normal presenter.
"""

from pathlib import Path
import re
import sys


ROOT = Path(__file__).resolve().parents[3]
PORT = ROOT / "port"
sys.path.insert(0, str(PORT / "tools"))
import build_native  # noqa: E402


def build(exe, source=None):
    """Build in the executable's directory. Tests can supply a temporary PVR tree."""
    exe = Path(exe).resolve()
    pvr = Path(source).resolve() if source else PORT / "pvr"
    out = exe.parent
    obj = out / "obj_pvr"
    obj.mkdir(parents=True, exist_ok=True)
    (obj / "port_config.h").write_text('#define PORT_GAME_ID "replay"\n', encoding="ascii")
    vc = build_native.vcvars64(32)
    cmake = (PORT / "CMakeLists.txt").read_text(encoding="utf-8")
    shaders = re.findall(r'/T (\w+_5_0) /E (\w+) /Vn (g_pvr_\w+) /Fh "\$\{PORT_SHADERS\}/(\w+\.h)"\s+'
                         r'"\$\{CMAKE_CURRENT_SOURCE_DIR\}/pvr/(\w+\.hlsl)"', cmake)
    if not shaders:
        raise RuntimeError("no PowerVR shader recipes in port/CMakeLists.txt")
    bat = obj / "shaders.bat"
    commands = ["@echo off", f'call "{vc[0]}"{vc[1]} >nul', "if errorlevel 1 exit /b 1"]
    for profile, entry, symbol, header, shader in shaders:
        commands += [f'fxc /nologo /O3 /WX /T {profile} /E {entry} /Vn {symbol} /Fh "{obj / header}" "{pvr / shader}"',
                     "if errorlevel 1 exit /b 1"]
    bat.write_text("\n".join(commands) + "\n", encoding="ascii")
    rc, log = build_native.bounded(bat, 60)
    if rc:
        raise RuntimeError(log)
    base = PORT / "base"
    paths = [obj, pvr, PORT / "runtime", base, ROOT / "targets/dreamcast_sh4/runtime_rd"]
    flags = ["/nologo", "/W4", "/WX", "/std:c11", "/O2", "/fp:strict", "/MT", "/Gy", "/utf-8", "/DWIN32_LEAN_AND_MEAN",
             "/D_CRT_SECURE_NO_WARNINGS", "/DPVR_GPU_REPLAY", *("/I" + str(p) for p in paths)]
    sources = sorted(pvr.glob("*.c")) + [pvr / "tools/replay_host.c"] + [
        base / name for name in ("frame_capture.c", "present_device.c", "present.c", "present_aspect.c", "path_utf8.c",
                                 "port_log.c", "scene_host.c")]
    ok, lines = build_native.cl_step(vc, "compile_pvr", flags + ["/MP4", "/c", "/Fo" + str(obj) + "\\"] +
                                     [str(path) for path in sources], out, 90)
    if not ok:
        raise RuntimeError("\n".join(lines))
    lib = ["d3d11.lib", "dxgi.lib", "dxguid.lib", "bcrypt.lib", "ole32.lib", "windowscodecs.lib", "shell32.lib", "user32.lib"]
    ok, lines = build_native.cl_step(vc, "link_pvr", ["/nologo", "/Fe" + str(exe)] +
                                     [str(obj / (s.stem + ".obj")) for s in sources], out, 60,
                                     ["/link", "/OPT:REF", "/WX", *lib])
    if not ok:
        raise RuntimeError("\n".join(lines))
    return exe
