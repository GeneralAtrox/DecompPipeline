"""Write an Xbox 360 gpu_pack_v2 (XBR2) replay pack in the frame capture's own blob formats, compute its resolves independently, and
check xb_gpu_replay.exe against them, planted faults included. Headless: the replay runs on WARP with no window.

The pack's shaders are shader_convert.py's HLSL for Xenos microcode (a vertex fetch of the position, constant colour and texture
coordinate exports; a constant-times-interpolator pixel shader and a texture-fetch one). Its draws are XBDV blobs (xb_gpu_fcap.h
fcap_draw_data's layout: vertices, 256 vertex constants, viewport and game size, 256 pixel constants, bools) and its texture an XBTG
blob (fcap_tex_guest's: fetch words, then the host's level 0), with render-state words for the colour write mask, packed blend words,
and resolves with exponent biases 0, -1 and +1 (the last into a cube face). The reference runs the same microcode in xb_shader_ref.py
and rasterises, blends, masks and resolves in numpy; each resolve and the presented frame must agree within one step per channel.

  py -3.12 -W error xb_gpu_replay_dv.py --out DIR --exe BUILD\\xb_gpu_replay.exe

Nearest existing: xb_gpu_replay_scene.py - writes XBR1 clip-space rectangles for two fixed shaders, with no textures, render states,
blends or biased resolves; it stays for XBR1.
"""
import argparse
import json
from pathlib import Path
import struct
import subprocess
import sys

import numpy as np

import shader_convert as sc
import xb_fetch_oracle as fo
import xb_shader_oracle as so
import xb_shader_ref as ref

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "port" / "tools"))
from dpimg import Image   # noqa: E402

SIZE, NO = 64, 0xFFFFFFFF
CLEAR = (0.2, 0.4, 0.6, 1.0)
NO_BLEND = 0x00010001
# draws: rectangle in the game's pixels, vertex c4 (interpolator 0), pixel c0, pixel shader, packed blend word, render state 212
DRAWS = (
    dict(rect=(4, 4, 36, 36), c4=(1, 1, 1, 1), c0=(0.8, 0.1, 0.3, 1.0), ps=1, blend=NO_BLEND, mask=15),
    dict(rect=(20, 20, 52, 52), c4=(1, 1, 1, 1), c0=(0.0, 0.9, 0.9, 0.5), ps=1, blend=NO_BLEND, mask=9),          # red and alpha only
    dict(rect=(10, 40, 60, 60), c4=(0.5, 1, 1, 1), c0=(0.2, 1.0, 0.2, 0.5), ps=1, blend=0x00010706, mask=15),   # src alpha over
    dict(rect=(44, 4, 60, 20), c4=(1, 1, 1, 1), c0=(1, 1, 1, 1), ps=2, blend=NO_BLEND, mask=15),                  # the XBTG texture
    dict(rect=(0, 28, 64, 34), c4=(1, 1, 1, 1), c0=(0.5, 0.5, 0.5, 0.5), ps=1, blend=0x00010101, mask=6),       # add, green and blue
)
RESOLVES = ((0, 2, 0, 0), (0, 3, -1, 0), (2, 4, 1, 2))   # kind, destination surface, exponent bias, cube face; source surface 1


def shaders():
    idn = fo.swizzled(fo.IDENTITY)
    vs = so.container([(1 << 19, idn | 38 << 16, 4), so.alu(0, 50, 62, 15, export=1, regs=(0, 63, 0)),
                       so.alu(2, 50, 0, 15, export=1, regs=(4, 4, 0), sel=(0, 0, 1)),
                       so.alu(11, 50, 1, 15, export=1, regs=(0, 5, 6), sel=(1, 0, 0))], 0x1000, fetch_slots=(0,), kind="vs")
    ps = so.container([so.alu(1, 50, 0, 15, export=1, regs=(0, 0, 0), sel=(1, 0, 1))], 0x1001)
    pt = so.container([(1 | 1 << 5 | 1 << 12 | 1 << 28, idn, 1 << 14), so.alu(2, 50, 0, 15, export=1, regs=(1, 1, 0))], 0x1002,
                      fetch_slots=(0,))
    out = []
    for c in (vs, ps, pt):
        sh = sc.Shader(c)
        out.append((sh, sh.hlsl()))
    return out


def texture():
    t = np.zeros((16, 16, 4), np.uint8)
    for y in range(16):
        for x in range(16):
            bx, by = x // 4, y // 4
            t[y, x] = (bx * 60 + 20, by * 60 + 20, (bx + by) * 30 + 10, 255)
    return t


def vertices(rect):
    x0, y0, x1, y1 = rect
    return [(x, y, 0.5, 1.0) for x, y in ((x0, y0), (x0, y1), (x1, y0), (x1, y0), (x0, y1), (x1, y1))]


def constants(d):
    vc, pc = np.zeros((256, 4), np.float32), np.zeros((256, 4), np.float32)
    x0, y0 = d["rect"][:2]
    vc[4], vc[5], vc[6] = d["c4"], (1 / 16, 1 / 16, 0, 0), ((0.5 - x0) / 16, (0.5 - y0) / 16, 0, 0)
    pc[0] = d["c0"]
    return vc, pc


def xbdv(d):
    vc, pc = constants(d)
    v = vertices(d["rect"])
    return (struct.pack("<3I", 0x56444258, len(v), 1) + b"".join(struct.pack("<4f", *p) for p in v) + vc.tobytes()
            + struct.pack("<8f", 0, 0, SIZE, SIZE, 0, 1, SIZE, SIZE) + pc.tobytes() + bytes(32))


def xbtg(t):
    h, w = t.shape[:2]
    return struct.pack("<12I", 0x47544258, 0, 6, (w - 1) | (h - 1) << 13, 0, 0, 1, 0, w, h, 0, 28) + t.tobytes()


def pack(out, draws):
    out.mkdir(parents=True, exist_ok=True)
    blobs, ops = [], []
    for n, d in enumerate(draws, 1):
        (out / ("draw_%d.bin" % n)).write_bytes(xbdv(d))
        blobs.append("draw_%d.bin" % n)
        tex = []
        if d["ps"] == 2:
            (out / ("tex_%d_s0.bin" % n)).write_bytes(xbtg(texture()))
            blobs.append("tex_%d_s0.bin" % n)
            tex = [(0, 0, 0)]
        ops.append(struct.pack("<10I", 3, n, 0, d["ps"], 4, NO, NO, NO, NO, d["blend"]) + struct.pack("<3I", 1, 212, d["mask"])
                   + struct.pack("<2I", 0, len(tex)) + b"".join(struct.pack("<3I", *t) for t in tex))
    ops = [struct.pack("<5I", 2, 1, 0, 0, 6), struct.pack("<2I4ffI", 1, 0x10, *CLEAR, 1.0, 0)] + ops
    ops += [struct.pack("<4IiII", 4, kind, 1, dst, bias, 0, face) for kind, dst, bias, face in RESOLVES]
    ops.append(struct.pack("<2I", 5, 3))
    body = [struct.pack("<4s4I", b"XBR2", 0, SIZE, SIZE, len(ops))]
    sh = shaders()
    body.append(struct.pack("<I", len(sh)))
    for s, text in sh:
        raw = text.encode("ascii")
        body.append(struct.pack("<3I", int(s.kind == "ps"), len(s.vfetch), len(raw)) + raw + bytes(-len(raw) % 4))
    surfaces = [(0, SIZE, SIZE, 28), (2, SIZE, SIZE, 28), (2, SIZE, SIZE, 28), (3, SIZE, SIZE, 28)]
    body.append(struct.pack("<I", len(surfaces)) + b"".join(struct.pack("<4I", *s) for s in surfaces))
    (out / "stream.bin").write_bytes(b"".join(body + ops))
    manifest = dict(format="gpu_pack_v2", console="xbox360", game="synthetic", scene="xbdv_states", frame=0, width=SIZE, height=SIZE,
                    stream="stream.bin", blobs=blobs)
    (out / "manifest.json").write_text(json.dumps(manifest) + "\n", encoding="utf-8")


def factor(k, src, dst, alpha):
    if alpha:
        k = {4: 6, 5: 7, 8: 10, 9: 11, 16: 1}.get(k, k)
    table = {0: 0.0, 1: 1.0, 4: src, 5: 1 - src, 6: src[3], 7: 1 - src[3], 8: dst, 9: 1 - dst, 10: dst[3], 11: 1 - dst[3]}
    return np.broadcast_to(np.asarray(table[k], np.float64), 4)


def blend(word, src, dst):
    if (word & 0x1FFF1FFF) == NO_BLEND:
        return src
    out = np.empty(4)
    for lanes, s, op, dd, alpha in ((slice(0, 3), word & 31, word >> 5 & 7, word >> 8 & 31, False),
                                    (slice(3, 4), word >> 16 & 31, word >> 21 & 7, word >> 24 & 31, True)):
        a, b = src * factor(s, src, dst, alpha), dst * factor(dd, src, dst, alpha)
        out[lanes] = {0: a + b, 1: a - b, 4: b - a}[op][lanes]
    return np.clip(out, 0, 1)


def reference(draws):
    sh = shaders()
    target = np.empty((SIZE, SIZE, 4), np.float64)
    target[:] = np.rint(np.array(CLEAR) * 255)
    tex = texture().astype(np.float32) / 255

    def sample(f, coords, lod):
        u, v = (min(15, max(0, int(np.floor(float(c) * 16)))) for c in coords[:2])
        return tex[v, u]

    for d in draws:
        vc, pc = constants(d)
        outs = []
        for p in vertices(d["rect"]):
            inp = np.zeros((16, 4), np.float32)
            inp[0] = p
            outs.append(ref.run(sh[0][0], inp, vc, [0] * 8)[0])
        xs, ys = [o["pos"][0] for o in outs], [o["pos"][1] for o in outs]
        x0, y0, x1, y1 = int(min(xs)), int(min(ys)), int(max(xs)), int(max(ys))
        corner = {(int(o["pos"][0]), int(o["pos"][1])): o for o in outs}
        a, bx, by = corner[(x0, y0)], corner[(x1, y0)], corner[(x0, y1)]
        mask = [d["mask"] >> c & 1 for c in range(4)]
        for y in range(y0, y1):
            for x in range(x0, x1):
                inp = np.zeros((16, 4), np.float32)
                inp[0] = a["i0"]
                inp[1] = a["i1"] + (bx["i1"] - a["i1"]) * np.float32((x - x0) / (x1 - x0)) + (by["i1"] - a["i1"]) * np.float32((y - y0) / (y1 - y0))
                src = np.clip(ref.run(sh[d["ps"]][0], inp, pc, [0] * 8, {0: sample})[0]["c0"].astype(np.float64), 0, 1)
                out = np.rint(blend(d["blend"], src, target[y, x] / 255) * 255)
                target[y, x] = [out[c] if mask[c] else target[y, x, c] for c in range(4)]
    passes = [target.copy(), target * 0.5, np.minimum(255, target * 2)]
    return passes, passes[1]


def picture(path):
    a = np.asarray(Image.open(path)).astype(np.int64)
    return a if a.ndim == 3 else a[:, :, None]


def replay(exe, pack_dir, out):
    run = subprocess.run([str(exe), "--pack", str(pack_dir), "--out", str(out), "--warp"], capture_output=True, text=True, timeout=180,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return run.returncode, (run.stdout + run.stderr).strip().splitlines()[-3:]


def compare(out, passes, final):
    """(the largest difference of any channel in any resolve or the final frame, in steps of 2^bias for a resolve with a positive
    exponent bias, and the number of draws the kit drew)."""
    worst = 0
    for i, want in enumerate(passes + [final]):
        got = picture(out / ("pass_%03d.png" % i if i < len(passes) else "final.png"))
        c = 3 if i == len(passes) else min(got.shape[2], 4)   # the presented frame shows colour, alpha 1
        step = max(1, 2 ** RESOLVES[i][2]) if i < len(passes) else 1   # a biased resolve scales the target's one-step store rounding
        worst = max(worst, -(-int(np.abs(got[:, :, :c] - np.rint(want[:, :, :c])).max()) // step))
    rows = [json.loads(line) for line in (out / "frame.jsonl").read_text(encoding="utf-8").splitlines()]
    return worst, sum(r.get("k") == "draw" and r.get("drawn") is True for r in rows)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--exe", type=Path, help="xb_gpu_replay.exe: replay the packs and check them")
    a = ap.parse_args()
    plants = {"plant_write_mask": dict(index=1, mask=15), "plant_packed_blend": dict(index=2, blend=NO_BLEND)}
    pack(a.out / "pack", DRAWS)
    for name, p in plants.items():
        draws = [dict(d) for d in DRAWS]
        draws[p["index"]].update({k: v for k, v in p.items() if k != "index"})
        pack(a.out / name, draws)
    if not a.exe:
        return 0
    passes, final = reference(DRAWS)
    ok = True
    for name in ["pack"] + list(plants):
        code, tail = replay(a.exe, a.out / name, a.out / ("replay_" + name))
        if code:
            print("%s: replay exited %d: %s" % (name, code, " | ".join(tail)))
            ok = False
            continue
        worst, drawn = compare(a.out / ("replay_" + name), passes, final)
        want_match = name == "pack"
        good = (worst <= 1 and drawn == len(DRAWS)) if want_match else worst > 1
        ok &= good
        print("%s: max channel difference %d over %d resolves and the final frame, %d of %d draws drawn: %s" % (
            name, worst, len(passes), drawn, len(DRAWS), ("matches the reference" if worst <= 1 else "DIFFERS") + ("" if good else " (WRONG)")))
    print("XBR2 replay check: %s" % ("PASS" if ok else "FAIL"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
