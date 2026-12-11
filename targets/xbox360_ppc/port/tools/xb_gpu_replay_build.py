"""Build the Xbox 360 GpuOracle replay with MSVC. Run with --out BUILD_DIR.

Nearest existing: xb_fetch_oracle.py - builds a fetch-test DLL, without the frame renderer.
"""

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys

TOOLS = Path(__file__).resolve().parent
TARGET = TOOLS.parents[1]
ROOT = TARGET.parents[1]


def build(out):
    sys.path.insert(0, str(ROOT))
    from core import toolcfg

    env = os.environ
    cl = shutil.which("cl.exe")
    if not cl:
        cfg = toolcfg.load(ROOT)
        vcvars = toolcfg.need(cfg, "vcvars").replace("/", "\\")
        result = subprocess.run(toolcfg.vcvars_command(vcvars, cfg), capture_output=True, text=True,
                                errors="replace", timeout=60, creationflags=subprocess.CREATE_NO_WINDOW)
        env = toolcfg.loaded(result.returncode, dict(line.split("=", 1) for line in result.stdout.splitlines()
                                                    if "=" in line and not line.startswith("=")), vcvars, cfg)
        cl = shutil.which("cl.exe", path=next((v for k, v in env.items() if k.upper() == "PATH"), ""))
        if not cl:
            raise RuntimeError("cl.exe not found in the Visual Studio environment")
    out = out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    # The state module compiles its guest setup functions too. Replay never calls them.
    (out / "xb_game.h").write_text("extern const unsigned xb_replay_no_guest_rows;\n"
                                   "#define XB_RS_ROWS xb_replay_no_guest_rows\n"
                                   "#define XB_SS_ROWS xb_replay_no_guest_rows\n", encoding="ascii")
    base = ROOT / "port" / "base"
    runtime = TARGET / "port" / "runtime"
    exe = out / "xb_gpu_replay.exe"
    cmd = [cl, "/nologo", "/std:c11", "/W4", "/WX", "/O2", "/Gy", "/DTC_PORT", "/DXB_GPU_REPLAY",
           "/D_CRT_SECURE_NO_WARNINGS",
           *(f"/I{p}" for p in (out, base, runtime, TARGET / "runtime")),
           "/DXB_REPLAY_SHADERS=64", "/DXB_REPLAY_SHADER_BASE=0x100", "/DXB_REPLAY_OBJECTS=64",
           str(TOOLS / "xb_gpu_replay.c"), str(TOOLS / "xb_gpu_replay_dv.c"), str(TOOLS / "xb_gpu_replay_host.c"),
           *(str(runtime / name) for name in ("xb_gpu.c", "xb_state.c")),
           *(str(base / name) for name in ("frame_capture.c", "path_utf8.c", "scene_host.c")),
           f"/Fe:{exe}", "/link", "/WX", "/OPT:REF", "d3d11.lib", "shell32.lib", "user32.lib"]
    print(subprocess.list2cmdline(cmd), flush=True)
    result = subprocess.run(cmd, cwd=out, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, errors="replace", timeout=120, creationflags=subprocess.CREATE_NO_WINDOW)
    print(result.stdout, end="", flush=True)
    if result.returncode:
        raise RuntimeError(f"MSVC exited {result.returncode}")
    return exe


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        print(build(args.out))
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"xb_gpu_replay_build: {exc}\n")


if __name__ == "__main__":
    main()
