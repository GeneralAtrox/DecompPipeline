"""Compare a GBA capture with an independent mGBA screenshot.

Nearest existing: gba_gpu_oracle.py - compares two renderers using the port's
scanline state, whereas this tool accepts a screenshot from an independent run.
"""
import argparse
import base64
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

SIZE = (240, 160)


def probe(host):
    """Find Windows mGBA front ends and the headless screenshot helper over SSH."""
    script = r"""
$ErrorActionPreference = 'Stop'
$names = 'mgba', 'mgba-qt', 'mgba-headless', 'gba-walk'
$found = @(Get-Command $names -CommandType Application -ErrorAction SilentlyContinue |
    Select-Object -ExpandProperty Source)
$roots = $env:ProgramFiles, ${env:ProgramFiles(x86)}, "$env:LOCALAPPDATA\Programs"
foreach ($root in $roots) {
    if ($root) {
        $found += @(Get-ChildItem "$root\mGBA\*.exe" -ErrorAction SilentlyContinue |
            Select-Object -ExpandProperty FullName)
    }
}
$found | Sort-Object -Unique
"""
    encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
    result = subprocess.run(
        ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", host,
         "powershell.exe", "-NoProfile", "-EncodedCommand", encoded],
        capture_output=True, text=True, timeout=15,
    )
    if result.returncode:
        raise RuntimeError(f"SSH mGBA probe failed on {host}: {result.stderr.strip()}")
    return result.stdout.splitlines()


def compare(capture, screenshot):
    """Compare RGB pixels at native resolution, reporting the first mismatch."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "port" / "tools"))
    from dpimg import Image  # noqa: PLC0415

    paths = [Path(capture), Path(screenshot)]
    if paths[0].is_dir():
        paths[0] /= "final.png"
    pixels = []
    for path in paths:
        image = Image.open(path).convert("RGBA")
        if image.size != SIZE:
            raise ValueError(f"{path}: expected {SIZE[0]}x{SIZE[1]} pixels, found {image.size}")
        pixels.append(image.tobytes())
    lhs, rhs = pixels
    differing, first, max_delta = 0, None, 0
    for i in range(0, len(lhs), 4):
        a, b = lhs[i:i + 3], rhs[i:i + 3]
        if a != b:
            differing += 1
            max_delta = max(max_delta, *(abs(x - y) for x, y in zip(a, b)))
            if first is None:
                y, x = divmod(i // 4, SIZE[0])
                first = {"x": x, "y": y, "capture": list(a), "mgba": list(b)}
    return {"match": not differing, "pixels": SIZE[0] * SIZE[1],
            "differing": differing, "max_channel_delta": max_delta, "first_difference": first}


def headless_compare(capture, rom, steps):
    runner = shutil.which("gba-walk")
    if not runner:
        raise RuntimeError("gba-walk (headless mGBA screenshot helper) is unavailable")
    with tempfile.TemporaryDirectory(prefix="gba_mgba_") as folder:
        out = Path(folder)
        local_rom = out / "game.gba"
        shutil.copyfile(rom, local_rom)
        env = dict(os.environ, SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy")
        subprocess.run([runner, str(local_rom), str(out), *steps, "snap:oracle"],
                       check=True, timeout=120, cwd=out, env=env)
        return compare(capture, out / "oracle.png")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", nargs="?", help="port PNG or capture pack directory")
    parser.add_argument("screenshot", nargs="?", help="independent mGBA PNG")
    parser.add_argument("--probe", metavar="HOST", help="check Windows mGBA availability over SSH")
    parser.add_argument("--rom", type=Path, help="produce a PNG with local headless gba-walk")
    parser.add_argument("--step", action="append", default=[], metavar="STEP",
                        help="gba-walk step such as run:120 or press:START:2, repeatable")
    args = parser.parse_args()
    if args.capture and bool(args.screenshot) == bool(args.rom):
        parser.error("supply an mGBA screenshot or --rom with a capture")
    if not args.capture and (not args.probe or args.rom or args.screenshot):
        parser.error("supply a capture or --probe HOST")
    if args.step and not args.rom:
        parser.error("--step requires --rom")
    try:
        if args.probe:
            paths = probe(args.probe)
            print(f"{args.probe}: " + (", ".join(paths) if paths else
                  "mGBA and gba-walk unavailable on PATH and in standard install folders"))
        if not args.capture:
            return 0
        result = (headless_compare(args.capture, args.rom, args.step or ["run:1"])
                  if args.rom else compare(args.capture, args.screenshot))
        print(json.dumps(result, indent=2))
        return 0 if result["match"] else 1
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        print(f"mGBA oracle: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
