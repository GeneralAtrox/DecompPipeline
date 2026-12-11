"""Build the Dreamcast GPU replay or render a small DCTA pack with the CPU reference.

Nearest existing: port/tools/emu_capture.py - captures a running game instead of rendering an isolated TA scene.
The reference (dc_ta_ref.py, dc_raster_ref.py) covers packed, float and intensity colours, fog, sprites, user tile clips,
point and bilinear sampling of twiddled, VQ, palette and mip-mapped textures and the primary accumulation
buffer; any other mode stops the render with UNSUPPORTED and its name. CLX2 rules follow Dreamcast/Dev.Box
System Architecture, §3.4 (https://segaretro.org/images/7/78/DreamcastDevBoxSystemArchitecture.pdf).

`reference --flycast-ref` also scores the render against an independent FlycastRedux frame: a PNG, or the
folder port/tools/emu_capture.py wrote (emu_<frame>.png, the port's frame numbering, as the pack's). Capture it
on laptop2 or MAGNUS (Flycast opens a window). `--replay` scores it against a pvr_gpu_replay capture. Scores
are port/tools/gpu_compare.py's on RGB (Flycast frames have no alpha); exit 1 on a failed limit.
Use a directory for --out to write a normalized capture, or a PNG path for image-only output.
"""

import argparse
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import struct
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
WIDTH, HEIGHT, VRAM_SIZE = 640, 480, 8 << 20
HEADER = struct.Struct("<4sIII128H3I9f3I4I2Ii1025I")
PASS = struct.Struct("<7I")
PARAM = struct.Struct("<8I")


@dataclass
class Pack:
    passes: list
    vram: bytes
    palette: tuple
    palette_format: int
    bg_argb: int
    bg_z: float
    clip: tuple
    frame: int = 0
    fog_table: tuple = (0,) * 128
    fog_color: int = 0
    fog_density: int = 0
    stride: int = 0
    varying_background: bool = False


def load_pack(folder):
    folder = Path(folder)
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    if (manifest["format"], manifest["console"], manifest["width"], manifest["height"]) != (
        "gpu_pack_v1", "dreamcast", WIDTH, HEIGHT
    ):
        raise ValueError("expected a 640x480 Dreamcast GpuPack")
    vram = (folder / "mem/vram.bin").read_bytes()
    blob, = manifest["blobs"]
    if not (blob["name"] == "mem/vram.bin" and blob["addr"] == "0x05000000"
            and len(vram) == blob["size"] == VRAM_SIZE and hashlib.sha256(vram).hexdigest() == blob["sha256"].lower()):
        raise ValueError("VRAM blob does not match the manifest")
    if manifest["stream"] != "stream.bin":
        raise ValueError("expected stream.bin")
    data = memoryview((folder / "stream.bin").read_bytes())
    h = HEADER.unpack_from(data)
    if h[:3] != (b"DCTA", 1, manifest["frame"]) or h[3] > 8:
        raise ValueError("invalid DCTA header")
    pos, passes = HEADER.size, []
    for _ in range(h[3]):
        autosort, clear, *sizes = PASS.unpack_from(data, pos)
        pos += PASS.size
        lists = []
        for size in sizes:
            if size % PARAM.size or pos + size > len(data):
                raise ValueError("invalid TA list length")
            lists.append(data[pos:pos + size])
            pos += size
        passes.append((autosort, clear, lists))
    if pos != len(data):
        raise ValueError("unexpected data after last TA list")
    return Pack(passes, vram, h[-1024:], h[-1025], h[144], h[137], h[147:151], manifest["frame"],
                fog_table=h[4:132], fog_color=h[133], fog_density=h[134], stride=h[152],
                varying_background=len(set(h[137:144:3])) > 1 or len(set(h[144:147])) > 1)


def render(pack, *, capture=None):
    from dc_raster_ref import rasterize
    return rasterize(pack, capture=capture)


def reference(pack, out, max_draw=None):
    """Write the independent PNG or a capture directory with the standard replay layout."""
    from dc_frame_ref import FrameCapture
    from dpimg import Image

    out = Path(out)
    image_only = out.suffix.lower() == ".png"
    capture = FrameCapture(pack, max_draw) if not image_only or max_draw is not None else None
    pixels = render(pack, capture=capture)
    image = Image.frombytes("RGBA", (WIDTH, HEIGHT), pixels.tobytes())
    if image_only:
        image.save(out)
    else:
        out.mkdir(parents=True, exist_ok=True)
        image.save(out / "final.png")
        image.save(out / "pass_000.png")
        capture.present(pixels)
        (out / "frame.jsonl").write_text("".join(json.dumps(row) + "\n" for row in capture.rows), encoding="utf-8")
        metadata = dict(console="dreamcast", verification_kind="independent_oracle", renderer="clx2_numpy",
                        frame=pack.frame, max_draw=max_draw)
        (out / "oracle_meta.json").write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    return pixels


def flycast_frame(path, frame):
    """A FlycastRedux PNG, or emu_capture.py's emu_<frame>.png in the folder given."""
    path = Path(path)
    return path / f"emu_{frame:06d}.png" if path.is_dir() else path


def score(pixels, path):
    from gpu_compare import compare, load
    if not Path(path).is_file():
        return {"image": str(path), "failures": ["missing image"]}
    other = load(path)
    if other.ndim == 3 and other.shape[2] == 3:
        other = np.dstack((other, np.full(other.shape[:2], 255, np.uint8)))
    opaque = pixels.copy()
    opaque[..., 3] = 255
    if other.shape == opaque.shape:
        other = other.copy()
        other[..., 3] = 255
    return {"image": str(path), **compare(opaque, other)}


def build(exe, source=None):
    from build_pvr_replay import build as compile_replay
    return compile_replay(exe, source)


sys.path[:0] = [str(Path(__file__).resolve().parent), str(ROOT / "port/pvr/tools"), str(ROOT / "port/tools")]


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("build").add_argument("--exe", required=True)
    ref = commands.add_parser("reference")
    ref.add_argument("--pack", required=True)
    ref.add_argument("--out", type=Path, required=True, help="output capture directory or PNG")
    ref.add_argument("--max-draw", type=int, help="limit to this many draw or skip records")
    ref.add_argument("--flycast-ref", type=Path, help="FlycastRedux PNG, or emu_capture.py's output folder")
    ref.add_argument("--replay", type=Path, help="pvr_gpu_replay capture folder (final.png) or PNG")
    args = parser.parse_args()
    if args.action == "build":
        print(build(args.exe))
        return 0
    from dc_ta_ref import Unsupported
    if args.max_draw is not None and args.max_draw < 0:
        ref.error("--max-draw must be non-negative")
    pack = load_pack(args.pack)
    try:
        pixels = reference(pack, args.out, args.max_draw)
    except Unsupported as exc:
        print(json.dumps({"result": "UNSUPPORTED", "mode": str(exc)}, indent=2))
        return 3
    scores = {}
    if args.flycast_ref:
        scores["flycast"] = score(pixels, flycast_frame(args.flycast_ref, pack.frame))
    if args.replay:
        scores["replay"] = score(pixels, args.replay / "final.png" if args.replay.is_dir() else args.replay)
    failed = any(s["failures"] for s in scores.values())
    print(json.dumps({"result": "FAIL" if failed else "PASS", "reference": str(args.out), **scores}, indent=2))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
