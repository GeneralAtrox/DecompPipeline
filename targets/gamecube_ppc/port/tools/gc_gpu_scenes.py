"""Build synthetic GX FIFO scenes and evaluate their reference captures.

Nearest existing: test_gpu_oracle_plants.py - plants faults in generic capture files rather than running GX FIFO.
"""
import hashlib
import json
import struct

import numpy as np
from gc_gpu_oracle import SCENES, bp, cp, write_pack, xf
from dpimg import Image
from gc_gx_reference import (alpha_visible, copy_rgba, culled, depth_stage, fog, lighting, pixel_engine, rgba8_tiles, tev,
                             texgen, z24)

W, H, EFB_H = 640, 480, 528
SCREEN = (0, 0, W, H)
CMP = ("never", "less", "equal", "lequal", "greater", "nequal", "gequal", "always")
LOGIC = ("clear", "and", "and_reverse", "copy", "and_inverted", "noop", "xor", "or", "nor", "equiv",
         "invert", "or_reverse", "copy_inverted", "or_inverted", "nand", "set")
FACTOR = ("zero", "one", "color", "inv_color", "src_alpha", "inv_src_alpha", "dst_alpha", "inv_dst_alpha")
# Corner order (top-left, top-right, bottom-right, bottom-left) per GX primitive: quads, triangle strip, triangle fan
PRIM_ORDER = {0x80: (0, 1, 2, 3), 0x98: (0, 1, 3, 2), 0xA0: (0, 1, 2, 3)}


def floats(*values):
    return struct.unpack(f">{len(values)}I", struct.pack(f">{len(values)}f", *values))


def rgba(value):
    return list(value.to_bytes(4, "big"))


class Scene:
    def __init__(self):
        self.fifo = bytearray(cp(0x50, 0x2A00) + cp(0x70, 1 | 4 << 1 | 4 << 10 | 5 << 14))
        self.efb = np.zeros((EFB_H, W, 4), dtype=np.uint8)
        self.zbuf = np.zeros((EFB_H, W), dtype=np.uint32)
        self.xf = [0] * 0x1058
        self.bp = [0] * 256
        self.colors, self.constants = [0] * 8, [0] * 8
        self.texture = None
        self.blobs, self.images, self.records = [], {}, []
        self.pass_id = 0
        self.initialized = False
        self.x(0, *floats(1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0))
        self.x(0x400, *floats(1, 0, 0, 0, 1, 0, 0, 0, 1))
        self.x(0x1009, 1)
        self.x(0x100E, 1, 0, 1)
        self.x(0x101A, *floats(320, -240, 0xFFFFFF, 662, 582, 0xFFFFFF))
        self.x(0x1020, *floats(1, 0, 1, 0, 0, -0.5), 1)
        self.b(0x20, 342 << 12 | 342)
        self.b(0x21, (342 + W - 1) << 12 | (342 + H - 1))
        self.b(0x40, 0)
        self.b(0x41, 24)
        self.b(0x43, 1)
        self.b(0x4F, 0xFF00)
        self.b(0xF3, 63 << 16)
        self.b(0xF6, 4)
        self.b(0xF7, 14)
        self.b(0xC0, 1 << 19 | 0xFFFA)
        self.b(0xC1, 1 << 19 | 0xFFD0)

    def x(self, reg, *values):
        self.xf[reg:reg + len(values)] = values
        self.fifo += xf(reg, values)

    def b(self, reg, value):
        self.bp[reg] = value
        self.fifo += bp(reg, value)
        if 0xE0 <= reg <= 0xE7:
            (self.constants if value & 0x800000 else self.colors)[reg - 0xE0] = value

    def record(self, kind, **state):
        self.records.append(dict(n=len(self.records), pass_id=self.pass_id, k=kind, **state))

    def program_hash(self):
        b = self.bp
        words = b[0xC0:0xE0:2] + b[0xC1:0xE0:2] + b[0x28:0x30] + b[0xF6:0xFE]
        for bank in (self.colors, self.constants):
            for ra, bg in zip(bank[::2], bank[1::2]):
                words += [((field & 2047) - (field & 1024) * 2) & 0xFFFFFFFF
                          for field in (ra, bg >> 12, bg, ra >> 12)]
        words += [(b[0] >> 10 & 15) + 1, b[0xF3]]
        if b[0xF1] >> 21:
            words += b[0xEE:0xF3]
        result = 0xCBF29CE484222325
        for word in words + self.xf:
            result = ((result ^ word) * 0x100000001B3) & ((1 << 64) - 1)
        return f"{result:016x}"

    def init_efb(self):
        if self.initialized:
            return
        ar, gb = self.bp[0x4F], self.bp[0x50]
        color = [ar & 255, gb >> 8, gb & 255, ar >> 8]
        self.efb[:] = color
        self.zbuf[:] = self.bp[0x51] & 0xFFFFFF
        self.record("clear", color=color, depth24=self.bp[0x51], color_write=True, depth_write=True)
        self.initialized = True

    def view(self):
        """The viewport and scissor box in EFB pixels, less the scissor offset (BP 0x59; 0 means 342)."""
        so, a, c = self.bp[0x59], self.bp[0x20], self.bp[0x21]
        ox, oy = ((so & 0x3FF) * 2, (so >> 10 & 0x3FF) * 2) if so else (342, 342)
        wd, ht, zr, xo, yo, fz = struct.unpack(">6f", struct.pack(">6I", *self.xf[0x101A:0x1020]))
        lo, hi = (min(max(v / 0xFFFFFF, 0), 1) for v in (fz - zr, fz))
        viewport = [xo - abs(wd) - ox, yo - abs(ht) - oy, 2 * abs(wd), 2 * abs(ht), min(lo, hi), hi]
        scissor = [max((a >> 12 & 0x7FF) - ox, 0), max((a & 0x7FF) - oy, 0),
                   (c >> 12 & 0x7FF) - ox + 1, (c & 0x7FF) - oy + 1]
        return viewport, scissor

    def texgens(self, *indices):
        """One regular texture coordinate per texture matrix index (CP 0x30 / XF 0x1018), from the position."""
        word = sum(index << (6 + 6 * c) for c, index in enumerate(indices))
        self.x(0x1018, word)
        self.fifo += cp(0x30, word)
        self.x(0x103F, len(indices))

    def map_rect(self, rect, index=3):
        """Texture matrix `index` mapping the screen rectangle's corners to coordinates 0..1."""
        x, y, w, h = rect
        self.x(index * 4, *floats(320 / w, 0, 0, (320 - x) / w, 0, -240 / h, 0, (240 - y) / h, 0, 0, 0, 1))

    def draw(self, color, rect=SCREEN, *, reverse=False, list_addr=None, zpos=0, prim=0x80):
        x, y, w, h = rect
        corners = [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]
        vertices = [corners[i] for i in PRIM_ORDER[prim]]
        if reverse:
            vertices.reverse()
        payload = bytearray((prim, 0, 4))
        for vx, vy in vertices:
            payload += struct.pack(">6f4B", vx / 320 - 1, 1 - vy / 240, zpos, 0, 0, 1, *color)
        if list_addr is None:
            self.fifo += payload
        else:
            self.blobs.append((list_addr, bytes(payload), len(self.fifo)))
            self.fifo += struct.pack(">BII", 0x40, list_addr, len(payload))
        self.init_efb()
        b = self.bp
        mode, z, a = b[0x41], b[0x40], b[0xF3]
        op = "reverse_subtract" if mode & 0x801 == 0x801 else "add"
        src, dst = FACTOR[mode >> 8 & 7], FACTOR[mode >> 5 & 7]
        logic = LOGIC[mode >> 12 & 15] if mode & 3 == 2 else "disabled"
        alpha = b[0x43] & 7 == 1
        viewport, scissor = self.view()
        assert viewport[:4] == [0, 0, W, H], "the reference rasterizes in EFB pixels"
        self.record("draw", prim=prim, vtx_count=4, target=dict(w=W, h=EFB_H, fmt="rgba8"),
                    viewport=viewport, scissor=scissor,
                    blend=dict(enable=bool(mode & 1), write_mask=(7 if mode & 8 else 0) | (8 if alpha and mode & 16 else 0),
                               src_rgb=src, dst_rgb=dst, op_rgb=op, src_a=src, dst_a=dst, op_a=op, logic_op=logic),
                    depth=dict(enable=bool(z & 1), write=bool(z & 16), func=CMP[z >> 1 & 7], bias=0),
                    alpha_test=dict(enable=a >> 16 != 63, func=f"{CMP[a >> 16 & 7]}:{a >> 8 & 255}:{CMP[a >> 19 & 7]}:{a >> 22 & 3}",
                                    ref=a & 255),
                    cull=("none", "back", "front")[b[0] >> 14 & 3], prog_hash=self.program_hash(),
                    textures=[self.texture[1]] if self.texture else [], bbox_px=[x, y, x + w, y + h], nan_inf=0)
        if culled(b[0], vertices[:3]):
            return
        light = [((0, 0, 1), rgba(self.xf[0x603]))]
        lit_rgb = lighting(self.xf[0x100E], rgba(self.xf[0x100C]), rgba(self.xf[0x100A]), color, (0, 0, 1), light)
        lit_a = lighting(self.xf[0x1010], rgba(self.xf[0x100C]), rgba(self.xf[0x100A]), color, (0, 0, 1), light)
        ras = np.array([[*lit_rgb[:3], lit_a[3]], [0] * 4])
        textures = None
        if self.texture:
            ras = np.broadcast_to(ras[:, None, None, :], (2, h, w, 4))
            textures = [self.sample_texture(rect, zpos)]
        shaded = tev(b, ras, textures, self.colors, self.constants)
        projection = struct.unpack(">2f", struct.pack(">2I", *self.xf[0x1024:0x1026]))
        z = z24(1 + projection[0] * zpos + projection[1])
        shaded = np.broadcast_to(fog(shaded, b, z), (h, w, 4))
        visible = np.broadcast_to(alpha_visible(shaded[..., 3], a), (h, w))
        left, top = max(x, scissor[0]), max(y, scissor[1])
        right, bottom = min(x + w, scissor[2], W), min(y + h, scissor[3], EFB_H)
        if right <= left or bottom <= top:
            return
        inner = (slice(top - y, bottom - y), slice(left - x, right - x))
        area = self.efb[top:bottom, left:right]
        reach = depth_stage(b[0x40], b[0x43] >> 6 & 1, z, self.zbuf[top:bottom, left:right], visible[inner])
        k = b[0x42] >> 2 & 63
        constant = (k << 2 | k >> 4) if b[0x42] >> 8 & 1 else None
        area[:] = np.where(reach[..., None], pixel_engine(shaded[inner], area, mode, alpha, constant), area)

    def bind_texture(self, image, addr=0x4000, raw=None):
        """Map 0 as RGBA8 at addr: image uploaded in GX tiles, or raw, the bytes memory already holds there."""
        h, w = image.shape[:2]
        if raw is None:
            raw = rgba8_tiles(image)
            self.blobs.append((addr, raw, len(self.fifo)))
        self.b(0x88, (w - 1) | (h - 1) << 10 | 6 << 20)
        self.b(0x94, addr >> 5)
        self.b(0x30, w - 1)
        self.b(0x31, h - 1)
        self.texture = (image, dict(slot=0, fmt="rgba8", w=w, h=h, mips=1, wrap=["clamp", "clamp"],
                                    filter="point/point", sha256=hashlib.sha256(raw).hexdigest()))

    def sample_texture(self, rect, zpos):
        x, y, w, h = rect
        source = [(vx / 320 - 1, 1 - vy / 240, zpos)
                  for vx, vy in ((x, y), (x + w, y), (x + w, y + h), (x, y + h))]

        def matrix(address):
            return struct.unpack(">12f", struct.pack(">12I", *self.xf[address:address + 12]))

        coord = self.bp[0x28] >> 3 & 7
        info, post = self.xf[0x1040 + coord], self.xf[0x1050 + coord]
        corners = texgen(source, matrix((self.xf[0x1018] >> (6 + 6 * coord) & 63) * 4), stq=bool(info & 2), abc1=bool(info & 4),
                     post=matrix(0x500 + (post & 63) * 4) if self.xf[0x1012] & 1 else None,
                     normalize=bool(post & 256))
        sx = (np.arange(w)[None, :, None] + .5) / w
        sy = (np.arange(h)[:, None, None] + .5) / h
        tl, tr, br, bl = corners
        stq = tl + np.where(sx >= sy, sx * (tr - tl) + sy * (br - tr), sy * (bl - tl) + sx * (br - bl))
        uv = np.divide(stq[..., :2], stq[..., 2:], out=stq[..., :2].copy(), where=stq[..., 2:] != 0)
        image = self.texture[0]
        size = np.array(image.shape[1::-1])
        su = (self.bp[0x30 + 2 * coord] & 0xFFFF, self.bp[0x31 + 2 * coord] & 0xFFFF)
        if any(su):  # the setup unit's size for this coordinate over the map's own (gc_gx_tev.c su())
            uv = uv * (np.array(su) + 1) / size
        ix, iy = np.clip(np.floor(size * uv), 0, size - 1).astype(int).transpose(2, 0, 1)
        return image[iy, ix]

    def copy(self, rect=SCREEN, *, present=False, dst=0x2000, ctl=0x20, stride=None):
        """Copy the EFB rectangle to the XFB, or to a texture at dst in BP 0x52 format ctl; returns what was copied."""
        x, y, w, h = rect
        self.b(0x49, y << 10 | x)
        self.b(0x4A, (h - 1) << 10 | (w - 1))
        self.b(0x4B, dst >> 5)
        self.b(0x4D, stride if stride is not None else ((w * 2 + 31) // 32) if present else ((w + 7) // 8))
        self.b(0x4E, 256)
        self.b(0x52, 0x4000 if present else ctl)
        self.init_efb()
        image = copy_rgba(self.efb, rect, (W, H) if present else (w, h))
        if present:
            image[..., 3] = 255
        name = f"pass_{self.pass_id:03d}.png"
        self.images[name] = image
        norm = lambda value: float(f"{value:.9g}")
        self.record("copy", kind_name="xfb" if present else "color", dst_png=name,
                    stats=dict(min=norm(int(image.min()) / 255), max=norm(int(image.max()) / 255),
                               mean=norm(int(image.sum()) / (255 * image.size)),
                               pct_zero=norm(100 * np.count_nonzero(image == 0) / image.size), pct_over_1=0, nan_inf=0))
        self.records[-1]["kind"] = self.records[-1].pop("kind_name")
        if present:
            self.images["final.png"] = image
            self.record("present")
        self.pass_id += 1
        return image.copy()

    def save(self, pack, ref, name):
        write_pack(pack, self.fifo, self.blobs, game="synthetic", scene=name)
        ref.mkdir(parents=True, exist_ok=True)
        for fname, image in self.images.items():
            Image.fromarray(image).save(ref / fname)
        (ref / "frame.jsonl").write_text("".join(json.dumps(r) + "\n" for r in self.records), encoding="utf-8")


def _tev_multi(scene):
    scene.b(0, 2 << 10)
    scene.b(0xE0, 0x800000 | 101 << 12 | 29)
    scene.b(0xE1, 0x800000 | 83 << 12 | 47)
    scene.b(0xE4, 37 << 12 | 11)
    scene.b(0xE5, 23 << 12 | 5)
    # Stage 0 swaps vertex B/R and routes RGB/alpha to separate registers.
    scene.b(0xF8, 6 | 12 << 4 | 28 << 9)
    scene.b(0xF9, 12)
    scene.b(0xC0, 1 << 19 | 1 << 22 | 0xFFFA)
    scene.b(0xC1, 1 << 19 | 3 << 22 | 0xFFD1)
    # Stage 1 adds konst K0.rgb and K0.a to the signed color/alpha registers.
    scene.b(0xF6, 4 | 12 << 14 | 28 << 19)
    scene.b(0xC2, 1 << 19 | 2 << 22 | 0xEFF4)
    scene.b(0xC3, 1 << 19 | 2 << 22 | 0xDF20)
    # The final stage reads stages 0 and 1, uses the fixed konst fraction, and writes non-prev.
    scene.b(0xF8, 6 | 1 << 4 | 1 << 9)
    scene.b(0xC4, 1 << 19 | 3 << 22 | 0x24EF)
    scene.b(0xC5, 1 << 19 | 1 << 22 | 0x6B70)
    scene.draw((15, 71, 199, 173))
    scene.copy((0, 0, 4, 4))


def _texgen(scene):
    image = np.array([[(30 + 50*x, 20 + 60*y, 19 + 13*(x+y), 255)
                       for x in range(4)] for y in range(4)], dtype=np.uint8)
    scene.bind_texture(image)
    scene.b(0, 1)
    scene.b(0x28, 64)
    scene.b(0xC0, 1 << 19 | 0xFFF8)
    scene.b(0xC1, 1 << 19 | 0xFFC0)
    scene.x(0x1018, 3 << 6)
    scene.fifo += cp(0x30, 3 << 6)
    scene.x(0x103F, 1)
    scene.x(12, *floats(.375, 0, 0, .5, 0, -.375, 0, .5, .25, 0, 0, 1))
    scene.draw((255, 255, 255, 255))
    scene.copy()
    scene.x(0x1012, 1)
    scene.x(0x1050, 3)
    scene.x(0x50C, *floats(1, 0, 0, .05, 0, 1, 0, 0, 0, 0, 2, 0))
    scene.draw((255, 255, 255, 255))
    scene.copy()
    scene.x(0x1040, 2 | 4)
    scene.x(0x1050, 3 | 256)
    scene.draw((255, 255, 255, 255))


def _fog(scene):
    scene.x(0x1024, *floats(.5, -.5))
    scene.b(0xF2, 0xB02070)
    scene.b(0xEE, floats(.5)[0] >> 12)
    scene.b(0xF1, floats(.125)[0] >> 12 | 1 << 20 | 2 << 21)
    scene.draw((33, 201, 110, 255), (0, 0, 320, H), zpos=.25)
    scene.b(0xEE, floats(.1875)[0] >> 12)
    scene.b(0xEF, 0xC00000)
    scene.b(0xF0, 1)
    scene.b(0xF1, floats(.125)[0] >> 12 | 5 << 21)
    scene.draw((210, 130, 55, 190), (320, 0, 320, H), zpos=-.25)


def make_scene(name):
    scene = Scene()
    if name == "logic":
        scene.draw((0x53, 0xA1, 0x29, 255), list_addr=0x1000)
        scene.b(0x41, 6 << 12 | 26)
        scene.draw((0xAA, 0x5C, 0xD1, 255), list_addr=0x1000)
    elif name == "cull":
        scene.draw((60, 125, 220, 255))
        scene.b(0, 1 << 14)
        scene.draw((250, 15, 30, 255), reverse=True)
    elif name == "lighting":
        scene.x(0x100A, 0x102030FF, 0, 0xFFFFFFFF)
        scene.x(0x100E, 2 | 4 | (2 << 7))
        scene.x(0x603, 0x304050FF, *floats(0, 0, 0, 0, 0, 0, 0, 0, 2**20))
        scene.draw((255, 255, 255, 255))
    elif name == "uv":
        scene.draw((255, 0, 20, 255))
        scene.draw((23, 247, 41, 255), (320, 240, 160, 120))
        scene.copy((320, 240, 4, 4))
        scene.copy((320, 240, 4, 4), present=True)
        return scene
    elif name == "blend":
        scene.draw((40, 80, 120, 255))
        scene.b(0x41, 1 | 24 | (4 << 8) | (5 << 5))
        scene.draw((80, 120, 160, 128))
    elif name == "tev":
        scene.b(0, 1 << 10)
        scene.b(0xC0, scene.bp[0xC0] | (1 << 22))
        scene.b(0xC1, scene.bp[0xC1] | (1 << 22))
        scene.b(0xC2, 1 << 19 | 0xFF02)
        scene.b(0xC3, 1 << 19 | 0xFF90)
        scene.draw((45, 95, 145, 195))
        scene.copy((0, 0, 4, 4))
    elif name == "tev_multi":
        _tev_multi(scene)
    elif name == "texgen":
        _texgen(scene)
    elif name == "fog":
        _fog(scene)
    else:
        from gc_gpu_player_scenes import PLAYER_SCENES
        if name not in PLAYER_SCENES:
            raise ValueError(name)
        PLAYER_SCENES[name](scene)
    scene.copy(present=True)
    return scene
