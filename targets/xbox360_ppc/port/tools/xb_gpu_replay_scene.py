"""Write an Xbox 360 replay pack and independently compute its rectangle images and draw prefixes.

Nearest existing: xb_gpu_pack.py - normalizes title captures, which lack the draw inputs for a replay.
"""

import argparse
import json
from pathlib import Path
import struct
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "port" / "tools"))
from dpimg import Image

SIZE = 64
RED, GREEN, BLUE, WHITE = (1, 0, 0, 1), (0, 1, 0, 1), (0, 0, 1, 1), (1, 1, 1, 1)
PASSES = (
    (BLUE, (((0, 0, 32, 64), RED), ((32, 0, 64, 64), GREEN))),
    (RED, (((16, 16, 48, 48), WHITE),)),
)


def rectangle(box):
    x0, y0, x1, y1 = box
    points = ((x0, y0), (x0, y1), (x1, y0), (x1, y0), (x0, y1), (x1, y1))
    return b"".join(struct.pack("<4f", x * 2 / SIZE - 1, 1 - y * 2 / SIZE, 0.5, 1) for x, y in points)


def pack(out, plant):
    out.mkdir(parents=True, exist_ok=True)
    with (out / "stream.bin").open("wb") as f:
        f.write(struct.pack("<4s4I", b"XBR1", 0, SIZE, SIZE, len(PASSES)))
        draw = 0
        for clear, draws in PASSES:
            f.write(struct.pack("<4fI", *clear, len(draws)))
            for box, color in draws:
                draw += 1
                f.write(struct.pack("<I4f", 6, *(WHITE if plant == draw else color)))
                f.write(rectangle(box))
    manifest = dict(format="gpu_pack_v1", console="xbox360", game="synthetic", scene="rectangles", frame=0,
                    width=SIZE, height=SIZE, stream="stream.bin", blobs=[])
    (out / "manifest.json").write_text(json.dumps(manifest) + "\n", encoding="utf-8")


def draw_row(box):
    blend = dict(enable=False, src_rgb="ONE", dst_rgb="ZERO", op_rgb="ADD", src_a="ONE", dst_a="ZERO",
                 op_a="ADD", logic_op="copy", write_mask=15)
    return dict(prim=4, vtx_count=6, target=dict(id=1, w=SIZE, h=SIZE, fmt="RGBA8"),
                viewport=[0, 0, SIZE, SIZE, 0, 1], scissor=[0, 0, SIZE, SIZE], blend=blend,
                depth=dict(enable=False, write=False, func="always", bias=0),
                alpha_test=dict(enable=False, func="always", ref=0), cull="none", prog_hash="0000000100000002",
                textures=[], bbox_px=list(box), nan_inf=0)


def reference(out, limit):
    out.mkdir(parents=True, exist_ok=True)
    rows = []

    def record(k, **fields):
        rows.append(dict(n=len(rows), k=k, pass_id=pid, **fields))

    for pid, (clear, draws) in enumerate(PASSES):
        pixels = np.empty((SIZE, SIZE, 4), dtype=np.uint8)
        pixels[:] = np.array(clear) * 255
        record("clear", target=1, rgba=clear, z=1, flags="10")
        for box, color in draws[:limit]:
            x0, y0, x1, y1 = box
            pixels[y0:y1, x0:x1] = np.array(color) * 255
            record("draw", **draw_row(box))
            limit -= 1
        image = Image.fromarray(pixels)
        name = f"pass_{pid:03d}.png"
        image.save(out / name)
        rgb = pixels[:, :, :3]
        stats = dict(min=int(rgb.min()) / 255, max=int(rgb.max()) / 255, mean=int(rgb.sum()) / (255.0 * rgb.size),
                     pct_zero=100.0 * (rgb.size - np.count_nonzero(rgb)) / rgb.size, pct_over_1=0, nan_inf=0)
        record("copy", kind="color", dst_png=name, fmt="RGBA8", src=1, dst=2, stats=stats)
        if limit == 0:
            break
    record("present", src=2)
    image.save(out / "final.png")
    (out / "frame.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    pack(args.out / "pack", 0)
    pack(args.out / "plant_draw_2", 2)
    ref = args.out / "reference"
    total = sum(len(draws) for _, draws in PASSES)
    reference(ref, total)
    for i in range(total + 1):
        reference(ref / "prefixes" / f"draw_{i}", i)


if __name__ == "__main__":
    main()
