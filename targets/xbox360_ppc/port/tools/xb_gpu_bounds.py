"""Project captured XBDV rows through their vertex shader and bound the clipped geometry.

Nearest existing: xb_shader_ref.py - evaluates one vertex shader invocation without viewport or primitive clipping.
"""
import struct

import numpy as np

import shader_convert as sc
import shader_extra
import xb_shader_ref as ref

CLIP = np.array(((1, 0, 0, 1), (-1, 0, 0, 1), (0, 1, 0, 1), (0, -1, 0, 1),
                 (0, 0, 1, 0), (0, 0, -1, 1)))


def primitives(pos, prim):
    if prim == 3:
        return (pos[i:i + 2] for i in range(len(pos) - 1))
    if prim == 6:
        return (pos[i:i + 3] for i in range(len(pos) - 2))
    if prim == 8:
        def rectangles():
            for tri in pos[:len(pos) // 3 * 3].reshape(-1, 3, 4):
                if np.any(tri[:, 3] == 0):
                    raise ValueError("rectangle has zero clip-space w")
                xy = tri[:, :2] / tri[:, 3:4]
                # Host rectangle GS tie order: edge 20, then 01, then 12.
                pairs = ((0, 2, 1), (0, 1, 2), (1, 2, 0))
                a, b, j = max(pairs, key=lambda edge: np.sum((xy[edge[0]] - xy[edge[1]]) ** 2))
                yield np.array((tri[j], tri[a], tri[a] + tri[b] - tri[j], tri[b]))
        return rectangles()
    width = {1: 1, 4: 3}[prim]
    return pos[:len(pos) // width * width].reshape(-1, width, 4)


def clipped(poly, planes):
    for plane in planes:
        ds = poly @ plane
        if np.all(ds >= 0):
            continue
        if np.all(ds < 0):
            return poly[:0]
        out = []
        for i, d in enumerate(ds):
            j, prev = i - 1, ds[i - 1]
            if (prev < 0) != (d < 0):
                out.append(poly[j] + (poly[i] - poly[j]) * (prev / (prev - d)))
            if d >= 0:
                out.append(poly[i])
        poly = np.asarray(out)
    return poly[poly[:, 3] > 0]


def screen_bounds(pos, prim, vp, bounds):
    if not np.all(np.isfinite(pos)):
        raise ValueError("nonfinite clip positions")
    # Clip before dividing by w so edges crossing the eye or near plane retain their visible portion.
    # The host enables depth clipping. The set of vertices below is geometric coverage before rasterization.
    if bounds[0] >= bounds[2] or bounds[1] >= bounds[3]:
        return [*bounds[:2], *bounds[:2]]
    x0, y1 = ((np.asarray(bounds[:2]) - vp[:2]) / vp[2:4] - 0.5) * (2, -2)
    x1, y0 = ((np.asarray(bounds[2:]) - vp[:2]) / vp[2:4] - 0.5) * (2, -2)
    planes = np.array(((1, 0, 0, -x0), (-1, 0, 0, x1), (0, 1, 0, -y0), (0, -1, 0, y1),
                       *CLIP[4:]))
    inside, polygons = np.all(pos @ planes.T >= 0) and np.all(pos[:, 3] > 0), primitives(pos, prim)
    if inside and prim in (1, 3, 4, 6):
        count = len(pos) // 3 * 3 if prim == 4 else len(pos) if len(pos) >= {1: 1, 3: 2, 6: 3}[prim] else 0
        visible = pos[:count]
    else:
        parts = [p for poly in polygons if len(p := clipped(poly, planes))]
        visible = np.concatenate(parts) if parts else pos[:0]
    if not len(visible):
        return [*bounds[:2], *bounds[:2]]
    screen = (visible[:, :2] / visible[:, 3:4] * (0.5, -0.5) + 0.5) * vp[2:4] + vp[:2]
    lo = np.clip(np.floor(screen.min(axis=0)), bounds[:2], bounds[2:])
    hi = np.clip(np.ceil(screen.max(axis=0)), bounds[:2], bounds[2:])
    return [*lo.tolist(), *hi.tolist()]


class DrawBounds:
    def __init__(self, containers=()):
        self.by_key = {c["addr"]: c for c in containers if c["kind"] == "vs"}
        self.by_hash = {shader_extra.ucode_hash(c): c for c in self.by_key.values()}
        self.shaders = {}

    def shader(self, row):
        key = int(row.get("vs") or "0", 16)
        h = int((row.get("ucode_hash") or {}).get("vs") or "0", 16)
        c = self.by_key.get(key)
        if not c or (h and shader_extra.ucode_hash(c) != h):
            c = self.by_hash.get(h)
        if not c:
            raise ValueError("vertex shader unavailable")
        cache_key = (key, c["addr"])
        if cache_key not in self.shaders:
            sh = sc.Shader(dict(c, addr=key))
            sh.hlsl()
            if (sh.uses_mx or sh.vertex_misc or "pos" not in sh.outs
                    or any(kind == "fetch" and sc.fetch_fields(words)["op"] != 0 for kind, words, _ in sh.steps)):
                raise ValueError("vertex shader replay unsupported")
            self.shaders[cache_key] = sh
        return self.shaders[cache_key]

    def project(self, row, path, viewport, bounds):
        if not path.is_file():
            return bounds, "viewport_scissor: no vertex blob"
        try:
            raw = path.read_bytes()
            if len(raw) < 12:
                raise ValueError("truncated XBDV header")
            magic, count, attrs = struct.unpack_from("<4s2I", raw)
            end = 12 + count * attrs * 16
            bool_at = end + 2 * 4096 + 32
            if magic != b"XBDV" or count != row["verts"] or not count or attrs > 16 or len(raw) not in (bool_at, bool_at + 32):
                raise ValueError("invalid XBDV layout")
            if row["prim"] not in (1, 3, 4, 6, 8):
                raise ValueError("primitive replay unsupported")
            sh = self.shader(row)
            if attrs < len(sh.vfetch):
                raise ValueError("vertex shader inputs missing")
            if len(raw) == bool_at and any(d and (d["op"] in (3, 4, 13, 14) or
                                                   (d["op"] == 11 and not d["uncond"] and not d["pred"]))
                                           for kind, _, d in sh.steps if kind == "cf"):
                raise ValueError("boolean constants missing")
            bools = struct.unpack_from("<8I", raw, bool_at) if len(raw) > bool_at else (0,) * 8
            const = np.frombuffer(raw, "<f4", 1024, end).reshape(256, 4)
            capture_vp = np.frombuffer(raw, "<f4", 8, end + 4096)
            rows = np.frombuffer(raw, "<f4", count * attrs * 4, 12).reshape(count, attrs, 4)
            pos = np.array([ref.run(sh, v, const, bools)[0]["pos"] for v in rows], dtype=float)
            if int(row["rs304"], 16) == 0:
                if min(capture_vp[6:]) <= 0:
                    raise ValueError("screen-space dimensions missing")
                w = pos[:, 3:4]
                if not np.all(np.isfinite(w)):
                    raise ValueError("nonfinite clip positions")
                xy = np.clip(pos[:, :2], -8192 * abs(w), 8192 * abs(w))
                pos[:, :2] = ((xy + 0.5) * (2 / capture_vp[6:]) - w) * (1, -1)
            return screen_bounds(pos, row["prim"], viewport, bounds), "projected_vertices"
        except (OSError, ValueError, KeyError, IndexError, sc.Unsupported, ref.Refuse) as e:
            return bounds, "viewport_scissor: " + str(e)
