"""Build and compare headless GBA replay to an independent NumPy LCD reference.

Nearest existing: port/tools/gpu_oracle.py - its polygon schema has no GBA scanline records.
"""
import argparse
import json
from pathlib import Path
import subprocess
import sys

import numpy as np

from gba_ppu_ref import BANK_SIZES, HEIGHT, LCD_BYTES, MAGIC, WIDTH, render

PORT = Path(__file__).resolve().parents[1]
ROOT = PORT.parents[2]
RUNTIME = PORT / "runtime"
BASE = ROOT / "port" / "base"
sys.path.insert(0, str(ROOT / "port" / "tools"))
from build_native import cl_step, vcvars64  # noqa: E402
from gpu_compare import compare, errors, write_heatmap  # noqa: E402


def compile_c(out, name, sources, *, link=False, defines=(), includes=()):
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    flags = ["/nologo", "/std:c11", "/W4", "/WX", "/O2", "/utf-8", "/DWIN32_LEAN_AND_MEAN",
             f"/I{RUNTIME}", f"/I{BASE}", f"/Fo{out}/"]
    flags += [f"/D{item}" for item in defines]
    flags += [f"/I{item}" for item in includes]
    exe = out / f"{name}.exe"
    flags += [f"/Fe{exe}"] if link else ["/c"]
    ok, log = cl_step(vcvars64(), name, flags + [str(Path(src).resolve()) for src in sources],
                      out, 90, ("/WX",) if link else ())
    if not ok:
        raise RuntimeError("\n".join(log))
    return exe


def build(exe, *, plants=False):
    exe = Path(exe).resolve()
    defines = ("GBA_REPLAY_TESTS",) if plants else ()
    sources = [RUNTIME / s for s in ("gba_ppu.c", "gba_gpu_replay.c")]
    sources.append(PORT / "tools" / "gba_replay_main.c")
    return compile_c(exe.parent, exe.stem, sources,
                     link=True, defines=defines)


def write_pack(path, lines):
    """Write (little-endian LCD registers, 4 affine origins, 3 banks) for each line."""
    import struct

    lines = list(lines)
    if len(lines) != HEIGHT:
        raise ValueError(f"expected {HEIGHT} scanlines")
    previous = None
    with Path(path).open("wb") as out:
        out.write(MAGIC)
        for io, origin, banks in lines:
            banks = tuple(bytes(bank) for bank in banks)
            if len(io) != LCD_BYTES or tuple(map(len, banks)) != BANK_SIZES:
                raise ValueError("invalid bank or LCD register size")
            changes = [i for i in range(3) if previous is None or banks[i] != previous[i]]
            out.write(bytes([sum(1 << i for i in changes)]))
            out.write(io)
            out.write(struct.pack("<4i", *origin))
            for i in changes:
                out.write(banks[i])
            previous = banks
    return Path(path)


def replay(exe, pack, output, *, plant=None, heatmap=None):
    """Report exact differences and the first pixel's scanline, column and RGBA values."""
    pack, output = Path(pack), Path(output)
    if pack.is_dir():
        pack /= "gba_scanlines.bin"
    expected = render(pack)
    args = [str(Path(exe).resolve()), str(pack), str(output)]
    if plant is not None:
        args += ["--plant", plant]
    subprocess.run(args, check=True, timeout=30)
    actual = np.frombuffer(output.read_bytes(), dtype=np.uint8).reshape(HEIGHT, WIDTH, 4)
    metrics = compare(expected, actual, exact=True)
    mismatches = np.argwhere(np.any(expected != actual, axis=2))
    metrics["failed_checks"] = metrics.pop("failures")
    result = {"pass": len(mismatches) == 0, "verification_kind": "independent_oracle",
              "failures": len(mismatches), **metrics}
    if not result["pass"]:
        y, x = map(int, mismatches[0])
        result["first_failure"] = dict(scanline=y, column=x,
                                       expected=expected[y, x].tolist(), actual=actual[y, x].tolist())
        if heatmap:
            write_heatmap(heatmap, errors(expected, actual))
    return result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--pack", type=Path, required=True)
    cli.add_argument("--exe", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--heatmap", type=Path)
    cli.add_argument("--build", action="store_true")
    args = cli.parse_args()
    exe = build(args.exe) if args.build else args.exe
    result = replay(exe, args.pack, args.out, heatmap=args.heatmap)
    print(json.dumps(result, indent=2))
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
