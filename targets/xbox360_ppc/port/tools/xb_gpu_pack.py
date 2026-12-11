"""Canonical GpuOracle adapter for the Xbox 360: turns a port frame capture (a frame_capture folder: frame.jsonl and the resolve
pictures, xb_gpu_fcap.h) or a XeniaRedux .xtr frame into a gpu_pack_v1 folder: manifest.json, stream.bin (the source as it was),
the normalized Tier-2 frame.jsonl that port/tools/gpu_oracle.py and gpu_schema.py read, and each resolve's picture as pass_<n>.png.
Then it checks the pack with gpu_schema (load_pack, load_frame, audit) and prints the pass graph and the findings.

  py -3.12 -W error xb_gpu_pack.py CAPTURE_DIR|TRACE.xtr --out PACK --game fullauto --scene race [--frame 0] [--allow allow.json]

Passes: a pass starts when a clear or draw binds another (colour 0, depth) pair, or after a resolve or present; skipped draws and
resolves stay in the pass they follow. Recorded as not captured, never guessed: draw nan_inf 0 (the capture does not test vertex
data), texture mips 1, depth bias 0, logic_op copy. With XBDV blobs and matching shaders (--image, --blobs, --raw, --packs),
bbox_px is the projection of the clipped primitives. bbox_source records when it falls back to viewport/scissor bounds. prog_hash is the vertex and pixel ucode_hash (FNV-1a of the microcode, as in shaders.json and the .xtr); a capture made
before xb_gpu_fcap.h recorded them falls back to the two shader keys, and the summary says which. A .xtr pack has no pictures,
so its resolves are listed in the manifest ("resolves") instead of copy records.

Nearest existing: targets/xbox360_ppc/port/tools/xb_xtr_diff.py - compares an .xtr with a port capture in its own pass shape;
this writes either one in the console-free gpu_pack_v1 shape (reusing that file's port_draw, format names and tile collapse).
"""
import argparse
import hashlib
import json
import pathlib
import shutil
import struct
import sys

from xb_xtr_diff import FORMATS, collapse_tiles, port_draw
from xb_xtr_trace import read_xtr

BLEND = ("ZERO", "ONE", "F2", "F3", "SRC_COLOR", "INV_SRC_COLOR", "SRC_ALPHA", "INV_SRC_ALPHA", "DST_COLOR", "INV_DST_COLOR",
         "DST_ALPHA", "INV_DST_ALPHA", "BLEND_FACTOR", "INV_BLEND_FACTOR", "CONSTANT_ALPHA", "INV_CONSTANT_ALPHA", "SRC_ALPHA_SAT")
OPS = ("ADD", "SUBTRACT", "MIN", "MAX", "REV_SUBTRACT")
CMPF = ("never", "less", "equal", "lequal", "greater", "notequal", "gequal", "always")
CLAMP = ("repeat", "mirror", "clamp_last", "mirror_clamp_last", "clamp_half", "mirror_clamp_half", "clamp_border", "mirror_clamp_border")
CULL = ("none", "front", "back", "back")   # PA_SU_SC_MODE_CNTL bits 0 (front) and 1 (back); both culls all, kept as back
STATS = ("min", "max", "mean", "pct_zero", "pct_over_1", "nan_inf")


def name(table, i):
    return table[i] if isinstance(i, int) and 0 <= i < len(table) else "x%s" % i


def blend(b, mask):
    f = b["factors"] if b and b.get("on") else (1, 0, 0, 1, 0, 0)
    return {"enable": bool(b and b.get("on")), "src_rgb": name(BLEND, f[0]), "dst_rgb": name(BLEND, f[1]), "op_rgb": name(OPS, f[2]),
            "src_a": name(BLEND, f[3]), "dst_a": name(BLEND, f[4]), "op_a": name(OPS, f[5]), "logic_op": "copy", "write_mask": mask & 15}


def depth(z):
    on = bool(z and z.get("on"))
    return {"enable": on, "write": bool(on and z.get("write")), "func": name(CMPF, z.get("func", 7) if on else 7), "bias": 0.0}


def bbox(vp, rect, w, h):
    x0, y0 = max(vp[0], rect[0], 0.0), max(vp[1], rect[1], 0.0)
    x1, y1 = min(vp[0] + vp[2], rect[2], float(w)), min(vp[1] + vp[3], rect[3], float(h))
    return [x0, y0, max(x0, x1), max(y0, y1)]


def digest(desc):
    return hashlib.sha256(json.dumps(desc, sort_keys=True, default=str).encode()).hexdigest()


class Passes:
    def __init__(self):
        self.id, self.key = -1, None

    def at(self, key):
        if self.key is None or key != self.key:
            self.id, self.key = self.id + 1, key
        return self.id

    def end(self):
        pid, self.key = max(self.id, 0), None
        return pid


def port_draw_row(row, passes, size, producer, notes, src_dir, projector):
    rt, dz = row.get("rt0") or {}, row.get("depth") or {}
    w, h = rt.get("w") or dz.get("w") or size[0], rt.get("h") or dz.get("h") or size[1]
    pd = port_draw(row, {})
    host_vp = row.get("host_viewport")
    vp = [float(v) for v in (host_vp if host_vp and host_vp[2] > 0 and host_vp[3] > 0
                             else row.get("viewport") or (0, 0, w, h, 0, 1))]
    sc = pd["scissor"] or {}
    rect = [float(v) for v in sc["rect"]] if sc.get("on") and sc.get("rect") else [0.0, 0.0, float(w), float(h)]
    hashes = pd["ucode_hash"]
    if hashes.get("vs") is not None or hashes.get("ps") is not None:
        prog, notes["prog_hash_from"] = "%08x%08x" % (hashes["vs"] or 0, hashes["ps"] or 0), "ucode_hash"
    else:
        prog, notes["prog_hash_from"] = "%s%s" % (row.get("vs") or "0", row.get("ps") or "0"), "shader keys (capture predates ucode_hash)"
    tex = []
    for t in row.get("textures") or []:
        desc = {k: t.get(k) for k in ("guest", "fetch_w0", "fetch_w5", "guest_fmt", "w", "h", "hash")}
        tex.append({"slot": t["slot"], "fmt": str(t.get("guest_fmt") or "?"), "w": max(1, t.get("w") or 1), "h": max(1, t.get("h") or 1),
                    "mips": 1, "wrap": [name(CLAMP, c) for c in (t.get("clamp_xyz") or [0, 0])[:2]],
                    "filter": "mag%s_min%s" % tuple((t.get("host_ss_filter") or [0, 0])[:2]), "sha256": digest(desc),
                    "source": t.get("source"), "producer_pass": producer.get(t.get("id"), -1)})
    at, gf = row.get("alpha_test") or {}, rt.get("guest_fmt", -1)
    bounds, source = projector.project(row, src_dir / ("draw_%d.bin" % row["n"]), vp, bbox(vp, rect, w, h))
    counts = notes["bbox_sources"]
    counts[source] = counts.get(source, 0) + 1
    return {"n": row["n"], "k": "draw", "pass_id": passes.at((rt.get("id"), dz.get("id"))), "prim": row.get("prim", 0),
            "vtx_count": row.get("verts", 0), "target": {"id": rt.get("id", 0), "w": w, "h": h, "fmt": name(FORMATS, gf) if gf >= 0 else "host"},
            "viewport": vp, "scissor": rect, "blend": blend(pd["blend"], int(row.get("write_mask") or "f", 16)), "depth": depth(pd["z"]),
            "alpha_test": {"enable": bool(at.get("on")), "func": name(CMPF, at.get("func", 7)), "ref": float(at.get("ref", 0))},
            "cull": CULL[(pd["cull"] or 0) & 3], "prog_hash": prog, "textures": tex, "bbox_px": bounds, "bbox_source": source, "nan_inf": 0,
            "vs": row.get("vs"), "ps": row.get("ps")}


def port_rows(rows, size, src_dir, out_dir, allow=(), containers=()):
    from xb_gpu_bounds import DrawBounds

    projector = DrawBounds(containers)
    passes, made, producer = Passes(), [], {}
    notes = {"resolve_skips": [], "pictures_missing": 0, "prog_hash_from": "none", "bbox_sources": {}}
    for row in rows:
        k, n = row.get("k"), row.get("n")
        if k == "clear":
            rt = row.get("rt0") or {}
            made.append({"n": n, "k": "clear", "pass_id": passes.at((rt.get("id"), row.get("depth"))), "target": rt.get("id"),
                         "rgba": row.get("rgba"), "z": row.get("z"), "flags": row.get("flags")})
        elif k == "draw" and not row.get("drawn", True):
            why = row.get("why") or "unknown"
            made.append({"n": n, "k": "skip", "pass_id": max(passes.id, 0), "reason": why, "expected": any(a in why for a in allow),
                         "vs": row.get("vs"), "ps": row.get("ps")})
        elif k == "draw":
            made.append(port_draw_row(row, passes, size, producer, notes, src_dir, projector))
        elif k == "resolve" and row.get("done"):
            pid, png = passes.end(), "pass_%05d.png" % n
            pic = src_dir / ("%s.png" % row.get("dst_picture")) if row.get("dst_picture") else None
            if pic and pic.is_file():
                shutil.copyfile(pic, out_dir / png)
            else:
                notes["pictures_missing"] += 1
            producer[row["dst"].get("id")] = pid
            made.append({"n": n, "k": "copy", "pass_id": pid, "kind": "depth" if row["src"].get("depth") else "color", "dst_png": png,
                         "stats": {s: row.get(s, 0) for s in STATS}, "fmt": name(FORMATS, row.get("dst_fmt")), "src": row["src"].get("id"),
                         "dst": row["dst"].get("id")})
        elif k == "resolve":
            notes["resolve_skips"].append({"n": n, "why": row.get("why")})
        elif k == "present":
            made.append({"n": n, "k": "present", "pass_id": passes.end(), "src": (row.get("src") or {}).get("id")})
    return made, notes


def xtr_rows(events):
    passes, made, notes = Passes(), [], {"resolves": [], "prog_hash_from": "ucode_hash", "pictures_missing": 0}
    kept, tiles = collapse_tiles(events)
    notes["tile_groups"] = len(tiles)
    for n, e in enumerate(kept):
        if e["kind"] == "resolve":
            notes["resolves"].append({"n": n, "pass_id": passes.end(), "source": e["source"], "dest": e["dest"]})
        elif e["kind"] == "swap":
            made.append({"n": n, "k": "present", "pass_id": passes.end()})
        elif e["kind"] == "draw":
            st, (vw, vh) = e["state"], e["viewport"]
            tgt = e["targets"].get(0)
            w, h = max(1, e["pitch"] or vw), max(1, vh or st["scissor"][3])
            vp, rect = [0.0, 0.0, float(vw or w), float(vh or h), 0.0, 1.0], [float(v) for v in st["scissor"]]
            al = e.get("alpha") or {}
            hs = st["ucode_hash"]
            tex = [{"slot": s, "fmt": name(FORMATS, t["format"]), "w": t["width"], "h": t["height"], "mips": 1, "wrap": ["unknown", "unknown"],
                    "filter": "unknown", "sha256": digest({k: v for k, v in t.items()})} for s, t in sorted(e["textures"].items())]
            made.append({"n": n, "k": "draw", "pass_id": passes.at((tgt, e["targets"].get(4))), "prim": e["args"][0] & 0x3F,
                         "vtx_count": e["args"][0] >> 16, "target": {"id": tgt[0] if tgt else 0, "w": w, "h": h,
                                                                       "fmt": "color_target_%d" % tgt[1] if tgt else "none"},
                         "viewport": vp, "scissor": rect, "blend": blend(st["blend"], 15 if 0 in e["written"] else 0), "depth": depth(st["z"]),
                         "alpha_test": {"enable": bool(al.get("on")), "func": name(CMPF, al.get("func", 7)), "ref": float(al.get("ref", 0))},
                         "cull": CULL[st["cull"] & 3], "prog_hash": "%08x%08x" % (hs.get("vs") or 0, hs.get("ps") or 0), "textures": tex,
                         "bbox_px": bbox(vp, rect, w, h), "bbox_source": "viewport_scissor: no vertex blob", "nan_inf": 0})
    notes["bbox_sources"] = {"viewport_scissor: no vertex blob": sum(r["k"] == "draw" for r in made)}
    return made, notes


def build(src, out, game, scene, frame=0, allow=(), containers=()):
    src, out = pathlib.Path(src), pathlib.Path(out)
    out.mkdir(parents=True, exist_ok=True)
    if src.suffix.lower() == ".xtr":
        rows, notes = xtr_rows(read_xtr(src))
        shutil.copyfile(src, out / "stream.bin")
        draws = [r for r in rows if r["k"] == "draw"]
        size = (draws[0]["target"]["w"], draws[0]["target"]["h"]) if draws else (1280, 720)
    else:
        with (src / "frame.jsonl").open(encoding="utf-8") as stream:
            raw = [json.loads(line) for line in stream if line.strip()]
        game_size = next((r["game"] for r in raw if r.get("k") == "present" and r.get("game")), None)
        size = tuple(game_size) if game_size and all(game_size) else (1280, 720)
        rows, notes = port_rows(raw, size, src, out, allow, containers)
        shutil.copyfile(src / "frame.jsonl", out / "stream.bin")
    with (out / "frame.jsonl").open("w", encoding="utf-8", newline="\n") as f:
        for r in rows:
            f.write(json.dumps(r, separators=(",", ":")) + "\n")
    manifest = {"format": "gpu_pack_v1", "console": "xbox360", "game": game, "scene": scene, "frame": frame, "width": int(size[0]),
                "height": int(size[1]), "stream": "stream.bin", "blobs": [], "source": "xeniaredux_xtr" if src.suffix.lower() == ".xtr"
                else "port_frame_capture", "notes": notes}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8", newline="\n")
    return rows, notes


def check(out):
    """gpu_schema's pack and frame checks and audit findings: (error text or None, findings)."""
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[4] / "port" / "tools"))
    import gpu_schema
    try:
        gpu_schema.load_pack(out)
        rows = gpu_schema.load_frame(pathlib.Path(out) / "frame.jsonl")
    except ValueError as e:
        return str(e), []
    return None, gpu_schema.audit(rows)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("source", help="a frame capture folder (frame.jsonl) or a XeniaRedux .xtr frame")
    ap.add_argument("--out", required=True)
    ap.add_argument("--game", required=True)
    ap.add_argument("--scene", default="frame")
    ap.add_argument("--frame", type=int, default=0)
    ap.add_argument("--allow", help="xb_frame_audit allow-list JSON: its expected_skips mark skipped draws expected")
    ap.add_argument("--image", help="loaded game image containing the captured vertex shaders")
    ap.add_argument("--base", default="0x82000000", help="loaded game image base")
    ap.add_argument("--blobs", action="append", help="directory of captured <key>.bin shader containers (repeatable)")
    ap.add_argument("--raw", help="raw asset folder containing shader containers")
    ap.add_argument("--packs", help="game data folder containing .gz shader packs")
    ap.add_argument("--xbr2", help="also write the capture as a gpu_pack_v2 (XBR2) replay pack here (xb_gpu_pack_dv.py)")
    ap.add_argument("--shaders", help="with --xbr2: the build's gen/shaders.c (the converted HLSL)")
    ap.add_argument("--replay", help="with --xbr2: xb_gpu_replay.exe, to replay the pack on WARP and check it against the capture")
    a = ap.parse_args(argv)
    if a.xbr2:
        import xb_gpu_pack_dv
        notes = xb_gpu_pack_dv.write(a.source, a.xbr2, a.shaders, a.frame)
        print("XBR2 %s: %d draws (%d rectangle lists as triangles), %d resolves, %d shaders, %d surfaces at %dx%d; left %d" % (
            a.xbr2, len(notes["draws"]), notes["rect_lists"], len(notes["resolves"]), len(notes["shaders"]), len(notes["surfaces"]),
            notes["width"], notes["height"], len(notes["left"])))
        if a.replay:
            res = xb_gpu_pack_dv.check(a.replay, a.xbr2, pathlib.Path(a.xbr2 + "_replay"), a.source, notes)
            (pathlib.Path(a.xbr2) / "check.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
            print("replay exit %d %s" % (res["exit"], " | ".join(res["tail"]) if res["exit"] else ""))
            for rv in res["resolves"]:
                print("  resolve %s" % json.dumps(rv))
            print("  state parity (same, differ): %s" % json.dumps({k: v for k, v in res["state"].items() if k != "first_diff"}))
    allow = json.loads(pathlib.Path(a.allow).read_text(encoding="utf-8")).get("expected_skips", []) if a.allow else []
    containers = ()
    if any((a.image, a.blobs, a.raw, a.packs)):
        from xb_shader_oracle import corpus
        containers = corpus(a, dedup=False)
    rows, notes = build(a.source, a.out, a.game, a.scene, a.frame, allow, containers)
    print("bbox sources: " + ", ".join("%s (%d)" % item for item in sorted(notes["bbox_sources"].items())))
    kinds = {}
    for r in rows:
        kinds[r["k"]] = kinds.get(r["k"], 0) + 1
    error, findings = check(a.out)
    print("%s: %d records (%s), %d passes; prog_hash from %s; pictures missing %d" % (
        a.out, len(rows), ", ".join("%s %d" % kv for kv in sorted(kinds.items())), len({r["pass_id"] for r in rows}),
        notes["prog_hash_from"], notes["pictures_missing"]))
    by = {}
    for f in findings:
        by.setdefault((f["field"], f["reason"][:60]), []).append(f["record"])
    print("schema errors %d%s; audit findings %d" % (1 if error else 0, " (%s)" % error if error else "", len(findings)))
    for (field, reason), recs in sorted(by.items(), key=lambda kv: -len(kv[1]))[:8]:
        print("  %4d x %s: %s (records %s)" % (len(recs), field, reason, " ".join(map(str, recs[:5]))))
    return 1 if error else 0


if __name__ == "__main__":
    sys.exit(main())
