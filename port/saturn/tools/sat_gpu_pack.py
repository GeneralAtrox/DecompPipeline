"""sat_gpu_pack.py: the Saturn's gpu_pack_v1 (sat_fcap_pack.c writes one from a game, sat_gpu_replay.exe draws it) read
and written in Python, a stored-block PNG reader for the replay's pictures, and a small VDP assembler (VDP1 commands,
textures, colour tables, VDP2 registers and maps) the tests and the oracle build synthetic packs with.

The layout (sat_fcap_pack.c's head): manifest.json; stream.bin = b"SATGPU1\\0", six LE u32 (version 1, width, height,
fb mode 0 fill / 1 mem/vdp1_fb.bin, fill word, 0), VDP1's 0x20 register bytes, VDP2's 0x200; mem/vdp1_vram.bin (512 KB),
mem/vdp2_vram.bin (512 KB), mem/cram.bin (4 KB), mem/vdp1_fb.bin (256 KB, only for fb mode 1).

Nearest existing: port/tools/dpimg.py - the Dreamcast's picture format, not a video-state snapshot; port/saturn/sat_fcap_pack.c
- the C writer this reads (the same format, both ways, checked by tests/test_sat_gpu_oracle.py).
"""
import json
import pathlib
import struct
import zlib

MAGIC = b"SATGPU1\0"
STREAM_BYTES = 32 + 0x20 + 0x200


class Pack:
    """The video chips' state: big-endian memories and registers as the chips hold them."""

    def __init__(self):
        self.v1_vram = bytearray(0x80000)
        self.v2_vram = bytearray(0x80000)
        self.cram = bytearray(0x1000)
        self.v1_reg = bytearray(0x20)
        self.v2_reg = bytearray(0x200)
        self.fb = None  # the framebuffer the list draws into (256 KB), None: every word self.fill
        self.fill = 0
        self.game, self.scene, self.frame = "synthetic", "test", 0

    def r2(self, off):
        return self.v2_reg[off] << 8 | self.v2_reg[off + 1]

    def set2(self, off, value):
        self.v2_reg[off:off + 2] = struct.pack(">H", value & 0xFFFF)

    def size(self):
        tvmd = self.r2(0)
        hres, vres = tvmd & 7, (tvmd >> 4) & 3
        w = (640 if hres & 2 else 320) + ((64 if hres & 2 else 32) if hres & 1 else 0)
        return w, (224, 240, 256)[min(vres, 2)]

    def vdp2_line(self, field_line):
        """Map a captured field row to its VDP2 source line."""
        if self.r2(0) & 0xC0 == 0xC0:
            return 2 * field_line + ((self.v1_reg[3] >> 2) & 1)
        return field_line

    def fb_words(self):
        """The framebuffer before the list, as a list of 0x20000 words."""
        if self.fb is None:
            return [self.fill & 0xFFFF] * 0x20000
        return list(struct.unpack(">131072H", bytes(self.fb)))


def w16(buf, addr, value):
    buf[addr:addr + 2] = struct.pack(">H", value & 0xFFFF)


def w32(buf, addr, value):
    buf[addr:addr + 4] = struct.pack(">I", value & 0xFFFFFFFF)


def read_pack(folder):
    d = pathlib.Path(folder)
    man = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
    if man.get("format") != "gpu_pack_v1" or man.get("console") != "saturn":
        raise ValueError(f"{d} is not a Saturn gpu_pack_v1")
    st = (d / man.get("stream", "stream.bin")).read_bytes()
    if len(st) != STREAM_BYTES or st[:8] != MAGIC or struct.unpack_from("<I", st, 8)[0] != 1:
        raise ValueError(f"{d}: stream.bin is not a version 1 Saturn stream")
    p = Pack()
    _, _, _, mode, fill, _ = struct.unpack_from("<6I", st, 8)
    p.v1_reg[:] = st[32:64]
    p.v2_reg[:] = st[64:]
    p.v1_vram[:] = (d / "mem" / "vdp1_vram.bin").read_bytes()
    p.v2_vram[:] = (d / "mem" / "vdp2_vram.bin").read_bytes()
    p.cram[:] = (d / "mem" / "cram.bin").read_bytes()
    p.fill = fill & 0xFFFF
    p.fb = bytearray((d / "mem" / "vdp1_fb.bin").read_bytes()) if mode else None
    p.game, p.scene, p.frame = man.get("game", ""), man.get("scene", ""), int(man.get("frame", 0))
    return p


def write_pack(p, folder):
    d = pathlib.Path(folder)
    (d / "mem").mkdir(parents=True, exist_ok=True)
    fb = p.fb
    if fb is not None and bytes(fb) == bytes(fb[:2]) * 0x20000:  # one word throughout: the fill, as the C writer does
        p.fill, fb = fb[0] << 8 | fb[1], None
    w, h = p.size()
    st = MAGIC + struct.pack("<6I", 1, w, h, 1 if fb is not None else 0, p.fill if fb is None else fb[0] << 8 | fb[1], 0)
    (d / "stream.bin").write_bytes(st + bytes(p.v1_reg) + bytes(p.v2_reg))
    blobs = [("mem/vdp1_vram.bin", p.v1_vram, "vdp1_vram"), ("mem/vdp2_vram.bin", p.v2_vram, "vdp2_vram"), ("mem/cram.bin", p.cram, "vdp2_cram")]
    if fb is not None:
        blobs.append(("mem/vdp1_fb.bin", fb, "vdp1_fb_before"))
    for name, data, _ in blobs:
        (d / name).write_bytes(bytes(data))
    man = {"format": "gpu_pack_v1", "console": "saturn", "game": p.game, "scene": p.scene, "frame": p.frame, "width": w, "height": h,
           "stream": "stream.bin", "stream_bytes": STREAM_BYTES, "blobs": [{"name": n, "bytes": len(b), "role": r} for n, b, r in blobs]}
    (d / "manifest.json").write_text(json.dumps(man, indent=2) + "\n", encoding="utf-8")
    return d


def read_png(path):
    """(w, h, rows of RGBA bytes) of a PNG whose rows all use filter 0 (frame_capture.c's writer)."""
    data = pathlib.Path(path).read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError(f"{path} is not a PNG")
    at, idat, w, h = 8, b"", 0, 0
    while at < len(data):
        n, kind = struct.unpack_from(">I4s", data, at)
        body = data[at + 8:at + 8 + n]
        if kind == b"IHDR":
            w, h = struct.unpack_from(">II", body)
            if body[8:10] != b"\x08\x06":
                raise ValueError(f"{path}: not 8-bit RGBA")
        elif kind == b"IDAT":
            idat += body
        at += 12 + n
    raw, row = zlib.decompress(idat), w * 4 + 1
    if any(raw[y * row] for y in range(h)):
        raise ValueError(f"{path}: a row with a filter other than 0")
    return w, h, [raw[y * row + 1:(y + 1) * row] for y in range(h)]


class V1List:
    """VDP1 commands from address 0, 0x20 bytes each (end: the last command's end bit)."""

    def __init__(self, pack):
        self.p, self.at = pack, 0

    def cmd(self, ctrl, pmod=0, colr=0, srca=0, size=0, xy=(), grda=0, link=0, addr=None):
        a = self.at if addr is None else addr
        vals = [ctrl, link // 8, pmod, colr, srca // 8, size] + [v & 0x1FFF for pt in xy for v in pt]
        vals += [0] * (14 - len(vals)) + [grda // 8, 0]
        for i, v in enumerate(vals):
            w16(self.p.v1_vram, a + 2 * i, v)
        if addr is None:
            self.at += 0x20
        return a

    def end(self):
        w16(self.p.v1_vram, self.at, 0x8000)
