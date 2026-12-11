"""A real game's frame capture as an Xbox 360 gpu_pack_v2 (XBR2) pack for xb_gpu_replay.exe, and the replay checked against the capture.

The capture is the kit's XB_FCAP_AT frame with XB_FCAP_DRAWS (draw_<n>.bin, XBDV) and XB_FCAP_TEX_SLOTS (tex_<n>_s<slot>.bin, XBTG) for its draws;
the shaders are the build's converted HLSL (gen/shaders.c, shader_convert.py). Each draw goes in with its XBDV vertices and constants, every
guest render-state word the frame sets (scissor.guest_states, 0 where a draw leaves one unset), its host sampler states and its textures'
XBTG blobs; clears, target binds, resolves and the present keep the capture's order and surfaces;
each colour resolve keeps its captured mode (clamp, tiled, unorm8), source box, destination point and destination guest format (op 6; op 4 for a
capture that recorded no box). The capture ran at an output scale (headless
0.5): the pack is made at that host size (viewports scaled), so every surface keeps the captured size and replays at scale 1; each draw keeps
the game size, which maps a draw whose vertices are the game's pixels (render state 304 off: xb_gpu_bind.h kit_regs) onto the scaled target.
A rectangle list (primitive 8) goes in as a triangle list with its fourth corners made from the inputs as the kit's geometry shader makes
them from the outputs (a + b - j, j the corner opposite the longest edge of attribute 0): the replay's shader rows carry no rectangle-list
geometry shader. Depth surfaces stay out (their clears, binds and resolves too; depth_unbound lists the draws that had one):
xb_gpu_replay_dv.c surfaces() makes a depth surface as a render target (xb_gpu_tex target 2), and the host refuses a render-target bind on
its R24G8_TYPELESS texture (CreateTexture2D E_INVALIDARG). Each resolve's picture the replay's kit writes (its frame.jsonl dst_picture, made by the same fcap_resolve_image from the same guest format;
pass_NNN.png when it has none) is compared with the capture's destination picture, and each replayed draw's
record with the captured one.

Nearest existing: xb_gpu_replay_dv.py - writes a synthetic XBR2 pack from its own fixed draws and shaders; this writes a game's.
"""
import json
from pathlib import Path
import re
import struct
import subprocess
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "port" / "tools"))
from dpimg import Image   # noqa: E402

NO = 0xFFFFFFFF
S_COLOUR, S_DEPTH, S_TEXTURE = 0, 1, 2
RGBA16F = 10
LITERAL = re.compile(r'"((?:[^"\\]|\\.)*)"', re.S)
ROW = re.compile(r"\{0x([0-9a-f]+)u, (\d+), (\d+), (\d+), (sh_\d+|0), (sh_\d+|0),")
PARITY = ("blend", "write_mask", "alpha_test", "z", "stencil", "cull", "rs304")


def shader_table(path):
    """{container address: (is_ps, n_inputs, hlsl or None)} from a build's gen/shaders.c."""
    text = Path(path).read_text(encoding="ascii", errors="replace")
    texts = {}
    for m in re.finditer(r"static const char (sh_\d+)\[\] =(.*?);\n", text, re.S):
        texts[m.group(1)] = "".join(bytes(s, "ascii").decode("unicode_escape") for s in LITERAL.findall(m.group(2)))
    return {int(m.group(1), 16): (int(m.group(2)), int(m.group(3)), texts.get(m.group(5))) for m in ROW.finditer(text)}


def xbdv(raw, scale, game):
    """The capture's XBDV with the viewport at the host scale and the game size game: (vertices, the bytes after them)."""
    nv, na = struct.unpack_from("<2I", raw, 4)
    verts = np.frombuffer(raw, np.float32, nv * na * 4, 12).reshape(nv, na, 4)
    tail = bytearray(raw[12 + verts.nbytes:])
    vp = np.frombuffer(bytes(tail[4096:4128]), np.float32).copy()
    vp[:4] *= scale
    vp[6:8] = game
    tail[4096:4128] = vp.astype(np.float32).tobytes()
    return verts, bytes(tail)


def rect_list(verts):
    out = []
    for r in range(len(verts) // 3):
        v = verts[3 * r:3 * r + 3].astype(np.float64)
        p = v[:, 0, :2]
        l01, l12, l20 = (float(np.sum((p[i] - p[k]) ** 2)) for i, k in ((0, 1), (1, 2), (2, 0)))
        j, a, b = (1, 0, 2) if l20 >= l01 and l20 >= l12 else (2, 0, 1) if l01 >= l12 else (0, 1, 2)
        d = v[a] + v[b] - v[j]
        out += [v[j], v[a], v[b], v[b], v[a], d]
    return np.asarray(out, np.float32)


def states(row):
    return {int(i): int(v, 16) for i, v in (p.split(":") for p in ((row.get("scissor") or {}).get("guest_states") or "").split())}


def write(src, out, shaders_c, frame=0, limit=None):
    """Write the XBR2 pack; returns its notes (what went in, what was left and why, the resolve pictures to compare). limit: keep only
    the first limit ops before the present (to find the op a replay refuses)."""
    src, out = Path(src), Path(out)
    out.mkdir(parents=True, exist_ok=True)
    rows = [json.loads(line) for line in (src / "frame.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    table = shader_table(shaders_c)
    drawn = [r for r in rows if r.get("k") == "draw" and r.get("drawn") and (src / ("draw_%d.bin" % r["n"])).is_file()]
    if not drawn:
        raise ValueError("no captured draw has an XBDV blob (XB_FCAP_DRAWS)")
    d0 = drawn[0]
    scale = d0["host_viewport"][2] / d0["viewport"][2]
    game = next((r["game"] for r in rows if r.get("k") == "present" and r.get("game")), (1280, 720))
    width, height = round(game[0] * scale), round(game[1] * scale)
    surf, kinds = {}, {}

    def sid(cid, kind, w, h, fmt):
        if cid not in surf:
            if len(surf) >= 31:
                raise ValueError("more than 31 surfaces")
            surf[cid] = len(surf) + 1
            kinds[cid] = [kind, max(1, w), max(1, h), fmt]
        return surf[cid]

    shaders, notes = [], {"scale": scale, "width": width, "height": height, "draws": [], "left": [], "resolves": [], "rect_lists": 0,
                       "depth_unbound": []}
    union = sorted({i for r in drawn for i in states(r)})

    def shader(addr):
        key = int(addr, 16)
        if key not in table or not table[key][2]:
            return None
        if key not in [s[0] for s in shaders]:
            shaders.append((key,) + table[key])
        return [s[0] for s in shaders].index(key)

    ops, bound = [], None
    for r in rows:
        k = r.get("k")
        if k in ("clear", "draw"):
            rt, dz = r.get("rt0") or {}, r.get("depth")
            dz_id = dz.get("id") if isinstance(dz, dict) else dz
            dz_wh = (dz.get("w"), dz.get("h")) if isinstance(dz, dict) else (rt.get("w"), rt.get("h"))
            if k == "draw" and r not in drawn:
                notes["left"].append({"n": r["n"], "why": r.get("why") or "no XBDV blob"})
                continue
            if dz_id:
                notes["depth_unbound"].append(r["n"])
            want = (sid(rt["id"], S_COLOUR, rt["w"], rt["h"], RGBA16F), 0,
                    rt.get("exp_bias", 0), rt.get("guest_fmt", -1))
            if want != bound:
                ops.append(struct.pack("<3I2i", 2, *want))
                bound = want
            if k == "clear":
                ops.append(struct.pack("<2I5fI", 1, int(r["flags"], 16), *r["rgba"], r["z"], r["stencil"]))
                continue
            vs, ps = shader(r["vs"]), shader(r["ps"]) if int(r["ps"], 16) else NO
            if vs is None or ps is None:
                notes["left"].append({"n": r["n"], "why": "no converted HLSL for vs %s / ps %s" % (r["vs"], r["ps"])})
                continue
            verts, tail = xbdv((src / ("draw_%d.bin" % r["n"])).read_bytes(), scale, game)
            prim = r["prim"]
            if prim == 8:
                verts, prim = rect_list(verts), 4
                notes["rect_lists"] += 1
            (out / ("draw_%d.bin" % r["n"])).write_bytes(struct.pack("<3I", 0x56444258, verts.shape[0], verts.shape[1]) + verts.tobytes() + tail)
            st = states(r)
            rs = b"".join(struct.pack("<2I", i, st.get(i, 0)) for i in union)
            ss, tex = [], []
            for t in r.get("textures") or []:
                s = t["slot"]
                ss += [(s, 0, t["host_ss_addr_uv"][0]), (s, 4, t["host_ss_addr_uv"][1]), (s, 16, t["host_ss_filter"][0]), (s, 20, t["host_ss_filter"][1])]
                blob = src / ("tex_%d_s%d.bin" % (r["n"], s))
                if not blob.is_file() or struct.unpack_from("<2I", blob.read_bytes(), 32) == (0, 0):
                    notes["left"].append({"n": r["n"], "why": "texture slot %d has no XBTG blob (XB_FCAP_TEX_SLOTS)" % s})
                    continue
                (out / blob.name).write_bytes(blob.read_bytes())
                tex.append((s, 0, 0))
            ops.append(struct.pack("<10I", 3, r["n"], vs, ps, prim, NO, NO, NO, NO, NO) + struct.pack("<I", len(union)) + rs
                       + struct.pack("<I", len(ss)) + b"".join(struct.pack("<3I", *t) for t in ss)
                       + struct.pack("<I", len(tex)) + b"".join(struct.pack("<3I", *t) for t in tex))
            notes["draws"].append(r["n"])
        elif k == "resolve" and r.get("done"):
            s, d = r["src"], r["dst"]
            kind = 1 if s.get("depth") else 0
            if kind:
                notes["left"].append({"n": r["n"], "why": "depth resolve: the replay makes no depth surface (see the docstring)"})
                continue
            a = sid(s["id"], S_COLOUR, s["w"], s["h"], RGBA16F)
            b = sid(d["id"], S_TEXTURE, d["w"], d["h"], r.get("dst_host_fmt", RGBA16F))
            mode, box = r.get("mode", 0) & 7, r.get("box")
            if box:
                ops.append(struct.pack("<4IiII6Ii", 6, kind, a, b, r.get("exp_bias", 0), mode, 0, *box, *(r.get("at") or [0, 0]), r.get("dst_fmt", -1)))
            else:
                ops.append(struct.pack("<4IiII", 4, kind, a, b, r.get("exp_bias", 0), mode, 0))
            notes["resolves"].append({"n": r["n"], "picture": r.get("dst_picture"), "kind": "depth" if kind else "colour"})
        elif k == "resolve":
            notes["left"].append({"n": r["n"], "why": "resolve not done: %s" % r.get("why")})
        elif k == "present":
            if limit is not None:
                ops = ops[:limit]
            ops.append(struct.pack("<2I", 5, sid(r["src"]["id"], S_TEXTURE, r["src"]["w"], r["src"]["h"], RGBA16F)))
            break
    body = [struct.pack("<4s4I", b"XBR2", frame, width, height, len(ops)), struct.pack("<I", len(shaders))]
    for _, is_ps, n_in, text in shaders:
        raw = text.encode("ascii")
        body.append(struct.pack("<3I", is_ps, n_in, len(raw)) + raw + bytes(-len(raw) % 4))
    order = sorted(surf, key=surf.get)
    body.append(struct.pack("<I", len(order)) + b"".join(struct.pack("<4I", *kinds[c]) for c in order))
    (out / "stream.bin").write_bytes(b"".join(body + ops))
    notes["shaders"] = ["%08x" % s[0] for s in shaders]
    notes["surfaces"] = {str(c): [surf[c]] + kinds[c] for c in order}
    blobs = sorted(p.name for p in out.glob("*.bin") if p.name != "stream.bin")
    manifest = dict(format="gpu_pack_v2", console="xbox360", game="capture", scene="capture", frame=frame, width=width, height=height,
                    stream="stream.bin", blobs=blobs, source="port_frame_capture", notes=notes)
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8")
    return notes


def picture(path):
    a = np.asarray(Image.open(path)).astype(np.int64)
    return a if a.ndim == 3 else a[:, :, None]


def check(exe, pack, out, capture, notes):
    """Replay the pack on WARP with no window; compare each resolve with the capture's picture and each draw record with the captured one."""
    run = subprocess.run([str(exe), "--pack", str(pack), "--out", str(out), "--warp"], capture_output=True, text=True, timeout=300,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    result = {"exit": run.returncode, "tail": (run.stdout + run.stderr).strip().splitlines()[-3:], "resolves": [], "state": {}}
    if run.returncode:
        return result
    made = [json.loads(x) for x in (Path(out) / "frame.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    made = [r.get("dst_picture") for r in made if r.get("k") == "resolve"]
    for i, rv in enumerate(notes["resolves"]):
        mine = "%s.png" % made[i] if len(made) == len(notes["resolves"]) and made[i] else "pass_%03d.png" % i
        got, want = picture(Path(out) / mine), picture(Path(capture) / ("%s.png" % rv["picture"]))
        if got.shape[:2] != want.shape[:2]:
            result["resolves"].append({"n": rv["n"], "shape": [list(got.shape), list(want.shape)]})
            continue
        c = min(got.shape[2], want.shape[2])
        diff = np.abs(got[:, :, :c] - want[:, :, :c])
        result["resolves"].append({"n": rv["n"], "kind": rv["kind"], "max": int(diff.max()), "pct_over_1": round(100.0 * float((diff.max(2) > 1).mean()), 3)})
    cap = {r["n"]: r for r in (json.loads(x) for x in (Path(capture) / "frame.jsonl").read_text(encoding="utf-8").splitlines() if x.strip())}
    rep = [json.loads(x) for x in (Path(out) / "frame.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    rep = [r for r in rep if r.get("k") == "draw"]
    result["state"]["drawn"] = sum(bool(r.get("drawn")) for r in rep)
    for n, r in zip(notes["draws"], rep):
        c = cap[n]
        fields = list(PARITY) + ["host_viewport", "rt0", "textures", "guest_states"]
        for f in fields:
            a, b = (c.get(f), r.get(f)) if f != "guest_states" else (c["scissor"].get(f), r["scissor"].get(f))
            if f == "rt0":
                a, b = ([(x or {}).get(k) for k in ("w", "h", "exp_bias")] for x in (a, b))
            if f == "textures":
                keys = ("slot", "w", "h", "guest_fmt", "fetch_w0", "fetch_w5", "clamp_xyz", "host_ss_addr_uv", "host_ss_filter", "exp_adjust")
                a, b = ([{k: t.get(k) for k in keys} for t in x or []] for x in (a, b))
            same = a == b
            result["state"].setdefault(f, [0, 0])[0 if same else 1] += 1
            if not same:
                result["state"].setdefault("first_diff", {}).setdefault(f, {"n": n, "capture": a, "replay": b})
    return result
