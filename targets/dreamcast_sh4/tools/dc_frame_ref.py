"""Write normalized Dreamcast reference capture records from decoded DCTA batches.

Nearest existing: port/pvr/pvr_fcap.c - captures the renderer under test, while these records come from the CPU oracle.
"""

from hashlib import sha256
import struct

import numpy as np

from dc_raster_ref import HEIGHT, WIDTH, _level_offset
from dc_ta_ref import FOG_VERTEX, PCW_TEXTURE, argb

DEPTH = ("never", "less", "equal", "less_equal", "greater", "not_equal", "greater_equal", "always")
CULL = ("none", "none", "back", "front")
FACTORS = ("zero", "one", None, None, "src_alpha", "inv_src_alpha", "dst_alpha", "inv_dst_alpha")
FORMATS = ("ARGB1555", "RGB565", "ARGB4444", "YUV422", "BUMP", "PAL4", "PAL8", "RESERVED")
FILTERS = ("point", "bilinear", "trilinear_a", "trilinear_b")


def _f32_record(value):
    return float(f"{np.float32(value):.8g}")


def _factor(index, other, channel):
    if index in (2, 3):
        return ("inv_" if index == 3 else "") + f"{other}_{channel}"
    return FACTORS[index]


def _mode_hash(state):
    value = 2166136261
    for byte in struct.pack("<4I", *state):
        value = ((value ^ byte) * 16777619) & 0xffffffff
    return f"{value:08x}"


def _texture(pack, tsp, tcw):
    addr = ((tcw & 0x1fffff) << 3) % len(pack.vram)
    w, h = 8 << ((tsp >> 3) & 7), 8 << (tsp & 7)
    fmt = (tcw >> 27) & 7
    palette = b""
    level = w.bit_length() - 1
    mip = tcw >> 31 and (fmt in (5, 6) or not tcw & (1 << 26))
    if fmt in (5, 6):
        bank = (tcw >> 21) & 63
        first, count = (bank * 16, 16) if fmt == 5 else ((bank & 48) * 16, 256)
        palette = struct.pack(f"<{count + 1}I", pack.palette_format, *pack.palette[first:first + count])
        texels = w * h + (_level_offset(level, False) // 2 if mip else 0)
        size = (texels + 1) // 2 if fmt == 5 else texels
    elif tcw & (1 << 30):
        size = 2048 + w * h // 4 + (_level_offset(level, True) if mip else 0)
    elif tcw & (1 << 26):
        size = (pack.stride if tcw & (1 << 25) and pack.stride else w) * h * 2
    else:
        size = w * h * 2 + (_level_offset(level, False) if mip else 0)
    end = addr + size
    data = pack.vram[addr:end] + pack.vram[:max(0, end - len(pack.vram))] + palette
    wrap = ["clamp" if tsp & (1 << (15 + axis)) else "mirror" if tsp & (1 << (17 + axis)) else "repeat"
            for axis in (1, 0)]
    return dict(slot=0, fmt=FORMATS[fmt], addr=f"0x{0x05000000 + addr:08x}", tcw=f"{tcw:08x}",
                w=w, h=h, mips=level + 1 if mip else 1, wrap=wrap, filter=FILTERS[(tsp >> 13) & 3],
                sha256=sha256(data).hexdigest())


class FrameCapture:
    def __init__(self, pack, max_draw):
        self.pack = pack
        self.max_draw = max_draw
        self.attempts = 0
        self.rows = []

    def record(self, event, pass_id, **fields):
        self.rows.append(dict(n=len(self.rows), k=event, pass_id=pass_id, **fields))

    def attempt(self):
        if self.max_draw is not None and self.attempts >= self.max_draw:
            return False
        self.attempts += 1
        return True

    def skip(self, scene_pass, list_id, reason, expected=True):
        if self.attempt():
            self.record("skip", list_id, scene_pass=scene_pass, reason=reason, expected=expected)

    def prepare(self, scene):
        top = max(self.pack.bg_z, 0.)
        if self.pack.varying_background:
            self.skip(0, 0, "ISP_BACKGND_T: varying background plane rendered as a clear", expected=False)
        for i, (_, _, lists) in enumerate(scene):
            for list_id, batches in lists.items():
                for state, _, tris in batches:
                    if (state[2] >> 22) & 3 == FOG_VERTEX:
                        self.skip(i, list_id, "FOG_COL_VERT: uses the table fog colour", expected=False)
                    top = max(top, max((p[2] for tri in tris for p, _, _ in tri), default=0.))
        scale = np.float32(1 / top if top > 0 else 1)
        self.depth = min(np.float32(self.pack.bg_z) * scale, 1.)
        rgba = [_f32_record(v) for v in argb(self.pack.bg_argb | 0xff000000)]
        self.record("clear", 0, scene_pass=0, kind="background", rgba=rgba)

    def clear_depth(self, scene_pass):
        self.record("clear", 0, scene_pass=scene_pass, kind="depth_stencil", depth=_f32_record(self.depth))

    def batch(self, scene_pass, list_id, state, clip, tris, autosort, mode):
        if not tris or not mode:
            self.skip(scene_pass, list_id, "depth never" if tris else "empty or culled TA batch")
            return False
        if not self.attempt():
            return False
        pcw, isp, tsp, tcw = state
        trans = list_id == 2
        src, dst = (tsp >> 29, (tsp >> 26) & 7) if trans else (1, 0)
        blend = dict(enable=trans, src_rgb=_factor(src, "dst", "color"), dst_rgb=_factor(dst, "src", "color"),
                     op_rgb="add", src_a=_factor(src, "dst", "alpha"), dst_a=_factor(dst, "src", "alpha"),
                     op_a="add", logic_op="none", write_mask=15, autosort=autosort)
        depth = dict(enable=True, func=DEPTH[mode], write=not trans and not bool(isp & (1 << 26)), bias=0)
        points = np.array([p for tri in tris for p, _, _ in tri])
        xy = points[:, :2]
        finite = xy[np.isfinite(xy).all(axis=1)]
        box = [*finite.min(axis=0), *finite.max(axis=0)] if len(finite) else [0] * 4
        scissor = [clip[0], clip[1], clip[2] + 1, clip[3] + 1]
        textures = [_texture(self.pack, tsp, tcw)] if pcw & PCW_TEXTURE else []
        self.record("draw", list_id, scene_pass=scene_pass, draw=self.attempts, prim="triangle_list",
                    vtx_count=len(points), target=dict(w=WIDTH, h=HEIGHT, fmt="RGBA8"),
                    viewport=[0, 0, WIDTH, HEIGHT, 0, 1], scissor=scissor, blend=blend, depth=depth,
                    alpha_test=dict(enable=list_id == 4, func="greater_equal", ref=1),
                    cull=CULL[(isp >> 27) & 3], prog_hash=_mode_hash(state), textures=textures,
                    bbox_px=[float(v) for v in box], nan_inf=int((~np.isfinite(points).all(axis=1)).sum()))
        return True

    def present(self, pixels):
        stats = dict(min=float(pixels.min()) / 255, max=float(pixels.max()) / 255, mean=float(pixels.mean()) / 255,
                     pct_zero=100 * (pixels.size - np.count_nonzero(pixels)) / pixels.size, pct_over_1=0, nan_inf=0)
        self.record("copy", 0, kind="present", dst_png="pass_000.png", stats=stats)
        self.record("present", 0, dst_png="pass_000.png")
