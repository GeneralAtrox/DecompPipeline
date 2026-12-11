"""Normalize independently evaluated Xbox draw state for gpu_schema.py.

Nearest existing: xbp_d3d_fcap.c, which records the candidate's D3D11 draws.
"""

import hashlib
import struct

import numpy as np

from xbp_gpu_raster import LINEAR

_BLEND = dict(enumerate(("src_color", "inv_src_color", "src_alpha", "inv_src_alpha", "dst_alpha",
                         "inv_dst_alpha", "dst_color", "inv_dst_color", "src_alpha_sat"), 0x300))
_BLEND.update(dict(enumerate(("const_color", "inv_const_color", "const_alpha", "inv_const_alpha"), 0x8001)))
_BLEND.update({0: "zero", 1: "one"})
_ALPHA_EQUIV = {0x300: 0x302, 0x301: 0x303, 0x306: 0x304, 0x307: 0x305, 0x308: 1}
_OPS = {0x8006: "add", 0x800A: "subtract", 0x800B: "rev_subtract", 0x8007: "min", 0x8008: "max"}
_COMPARE = dict(enumerate(("never", "less", "equal", "less_equal", "greater", "not_equal", "greater_equal", "always"), 0x200))
_WRAP = {2: "mirror", 3: "clamp", 4: "border", 5: "clamp"}


def record(rows, record_type, **fields):
    if rows is not None:
        rows.append(dict(n=len(rows), k=record_type, pass_id=0, **fields))


def _blend(simple):
    src, dst, _, op, _, mask = simple[0x11:0x17]
    channels = sum(((mask >> shift) & 1) << i for i, shift in enumerate((16, 8, 0, 24)))
    return dict(enable=bool(simple[1] & 1), src_rgb=_BLEND.get(src, "unknown"), dst_rgb=_BLEND.get(dst, "unknown"),
                src_a=_BLEND.get(_ALPHA_EQUIV.get(src, src), "unknown"), dst_a=_BLEND.get(_ALPHA_EQUIV.get(dst, dst), "unknown"),
                op_rgb=_OPS.get(op, "unknown"), op_a=_OPS.get(op, "unknown"), logic_op="none", write_mask=channels)


def _textures(ref):
    resource = ref.tex[0]
    if not resource:
        return []
    addr, fmt, size = (ref.rd32(resource + offset) for offset in (4, 12, 16))
    code, levels = fmt >> 8 & 255, max(fmt >> 16 & 15, 1)
    if size:
        w, h = (size & 0xFFF) + 1, (size >> 12 & 0xFFF) + 1
    else:
        w, h = 1 << (fmt >> 20 & 15), 1 << (fmt >> 24 & 15)
    if code in (0x0C, 0x0E, 0x0F):
        count = ((w + 3) // 4) * ((h + 3) // 4) * (8 if code == 0x0C else 16)
    else:
        bpp = {2: 2, 3: 2, 4: 2, 5: 2, 6: 4, 7: 4, 0x0B: 1}.get(LINEAR.get(code, code))
        if bpp is None or (code == 0x0B and not ref.pal[0]):
            return []
        count = ((size >> 24) + 1) * 64 * h if size and code in LINEAR else w * h * bpp
    return [dict(slot=0, fmt=f"nv2a_0x{code:02x}", w=w, h=h, mips=levels,
                 wrap=[_WRAP.get(x, "wrap") for x in ref.tss[0][:2]], filter="linear",
                 sha256=hashlib.sha256(ref.rd(addr, count)).hexdigest())]


def _program_hash(ref, textured):
    code = ref.vsh[ref.shader][1] if ref.shader & 1 else None
    vertex = code.tobytes() if code is not None else struct.pack("<I", ref.shader)
    state = struct.pack("<10I", *ref.tss[0][12:20], int(textured), ref.tfactor)
    value = 0xCBF29CE484222325
    for byte in vertex + ref.ps_definition() + state:
        value = ((value ^ byte) * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
    return f"{value:016x}"


def draw(ref, count, sx, sy, sz, iw, uv):
    pre = ref.pretransformed()
    viewport = [0, 0, ref.w, ref.h, 0, 1] if pre else [float(f"{v:g}") for v in ref.vp]
    valid = np.isfinite(sx) & np.isfinite(sy)
    if np.any(iw <= 0):
        x, y, w, h = viewport[:4]
        bounds = (x, y, x + w, y + h)
    elif valid.any():
        bounds = (np.floor(sx[valid].min() + .001), np.floor(sy[valid].min() + .001),
                  np.ceil(sx[valid].max() - .001), np.ceil(sy[valid].max() - .001))
    else:
        bounds = (0, 0, 0, 0)
    box = np.clip(bounds, 0, [ref.w, ref.h, ref.w, ref.h]).astype(int).tolist()
    box[2:] = [max(box[i], box[i + 2]) for i in range(2)]
    textures = _textures(ref)
    simple = ref.simple
    bad = sum(int(np.count_nonzero(~np.isfinite(x))) for x in (sx, sy, sz, iw, uv[:, :2]))
    record(ref.records, "draw", prim="triangles", vtx_count=count, target=dict(w=ref.w, h=ref.h, fmt="x8r8g8b8"),
           viewport=viewport, scissor=[0, 0, ref.w, ref.h], blend=_blend(simple),
           depth=dict(enable=bool(ref.zenable), write=bool(simple[0x17]), func=_COMPARE.get(simple[0x15], "unknown"), bias=0),
           alpha_test=dict(enable=bool(simple[0] & 1), func=_COMPARE.get(simple[0xF], "unknown"), ref=simple[0x10] & 255),
           cull={0x900: "front", 0x901: "back"}.get(ref.cull, "none"), prog_hash=_program_hash(ref, bool(textures)),
           textures=textures, bbox_px=box, nan_inf=bad, pretransformed=pre)


def present(rows, frame, image):
    if rows is None:
        return
    rgb = image[..., :3]
    h, w = rgb.shape[:2]
    stats = dict(min=round(int(rgb.min()) / 255, 6), max=round(int(rgb.max()) / 255, 6),
                 mean=round(float(rgb.mean()) / 255, 6), pct_zero=round(100 * float(np.mean(~rgb.any(axis=2))), 4),
                 pct_over_1=0, nan_inf=0)
    record(rows, "copy", kind="present", dst_png="pass_000.png", w=w, h=h, stats=stats)
    record(rows, "present", w=w, h=h, frame=frame)
