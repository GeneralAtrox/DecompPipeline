"""Build the standalone GX replay executable and its shaders with MSVC.

Nearest existing: gen_gc.py - compiles a game's translated code and the full port host.
"""
import ast
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
RUNTIME = HERE.parent / "runtime"
ROOT = HERE.parents[3]
BASE = ROOT / "port" / "base"
sys.path.insert(0, str(ROOT / "port" / "tools"))
from build_native import bounded, cl_step, vcvars64  # noqa: E402


def shader_source(file, symbol):
    text = (RUNTIME / file).read_text(encoding="utf-8").split(f"{symbol}[] =", 1)[1].splitlines()
    source = []
    for line in text:
        part = re.search(r'"(?:[^"\\]|\\.)*"', line)
        if part:
            source.append(ast.literal_eval(part.group()))
            if line[part.end():].lstrip().startswith(";"):
                return "".join(source)
    raise ValueError(f"could not extract shader {symbol} from {file}")


def shaders(vc, out, plants):
    sources = {"tev": shader_source("gc_gx_tev.c", "gx_tev_hlsl"),
               "blit": shader_source("gc_gx_d3d.c", "k_blit")}
    if plants:
        old = "clamp(i.uv, rect.xy + h, rect.xy + rect.zw - h)"
        assert old in sources["blit"]
        sources["uv"] = sources["blit"].replace(old, "i.uv")
    lines = ["@echo off", f'call "{vc[0]}"{vc[1]} >nul', "if errorlevel 1 exit /b 1"]
    for name, source in sources.items():
        src = out / f"gx_{name}.hlsl"
        src.write_text(source, encoding="ascii")
        entries = {"vs": "vs_main", "ps": "ps_main"} if name != "uv" else {"ps": "ps_main"}
        if name == "tev":
            # Early-Z draws (BP 0x43 bit 6) need their own [earlydepthstencil] entries, not the late-Z ones.
            entries.update(early="ps_early", logic="ps_logic", logic_early="ps_logic_early")
        for suffix, entry in entries.items():
            symbol, stage = f"gx_{name}_{suffix}", entry[:2]
            lines.extend([f'"%WindowsSdkVerBinPath%x64\\fxc.exe" /nologo /WX /O3 /T {stage}_5_0 /E {entry} '
                          f'/Fh "{out / (symbol + ".h")}" /Vn {symbol} "{src}"',
                          "if errorlevel 1 exit /b 1"])
    bat = out / "gx_shaders.bat"
    bat.write_bytes(("\r\n".join(lines) + "\r\n").encode("ascii"))
    code, log = bounded(bat, timeout=60)
    if code != 0:
        raise RuntimeError(f"GX shader build failed\n{log}")


def build(exe, *, plants=False):
    exe = Path(exe).resolve()
    out = exe.parent
    out.mkdir(parents=True, exist_ok=True)
    vc = vcvars64()
    shaders(vc, out, plants)
    sources = sorted(RUNTIME.glob("gc_gx_*.c"))
    sources += [RUNTIME / file for file in ("gc_gpu_replay.c", "gc_replay_pack.c")]
    sources += [HERE / "gc_replay_host.c", BASE / "frame_capture.c", BASE / "present_aspect.c"]
    flags = ["/nologo", "/std:c11", "/W4", "/WX", "/O2", "/fp:strict", "/utf-8", "/DWIN32_LEAN_AND_MEAN",
             "/DGC_GPU_REPLAY", f"/I{out}", f"/I{RUNTIME}", f"/I{BASE}", f"/I{RUNTIME.parents[1] / 'runtime'}"]
    if plants:
        flags.append("/DGC_REPLAY_TESTS")
    ok, log = cl_step(vc, "gc_gpu_replay", flags + [f"/Fe{exe}", f"/Fo{out}/"] + list(map(str, sources)),
                      out, 90, ("/WX", "d3d11.lib", "d3dcompiler.lib", "dxguid.lib", "bcrypt.lib", "shell32.lib"))
    if not ok:
        raise RuntimeError("GX replay build failed\n" + "\n".join(log))
    return exe
