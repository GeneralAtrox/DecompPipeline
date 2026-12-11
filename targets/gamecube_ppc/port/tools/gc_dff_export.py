
"""Write Dolphin v6 FIFO logs from GameCube GpuPacks.

Nearest existing: gc_gpu_oracle.py - reads Dolphin FIFO logs into ordered GpuPacks.
"""
import struct
from pathlib import Path

import gpu_schema

DFF_HEADER = struct.Struct("<III" + "QI" * 5 + "IQIII8s24x")
DFF_FRAME = struct.Struct("<QIIIQI32x")
DFF_UPDATE = struct.Struct("<IIQIB3x")
MEM1 = 0x1800000
TMEM = 0x100000
MEM2 = 0x4000000

_SIMPLE = {0: 1, 0x08: 6, 0x20: 5, 0x28: 5, 0x30: 5, 0x38: 5, 0x40: 9, 0x44: 1, 0x48: 1, 0x61: 5}
_TEX_VAT = ((0, 21, 22), (1, 0, 1), (1, 9, 10), (1, 18, 19), (1, 27, 28),
            (2, 5, 6), (2, 14, 15), (2, 23, 24))
_COMP = (1, 1, 2, 2, 4, 4, 4, 4)
_COLOR = (2, 3, 4, 2, 3, 4, 4, 4)


def _attribute(mode, size):
    return (0, size, 1, 2)[mode & 3]


def _vertex_size(cp, vat):
    lo, hi = cp[0x50], cp[0x60]
    vats = [cp[base + vat] for base in (0x70, 0x80, 0x90)]
    a = vats[0]
    size = (lo & 0x1FF).bit_count()
    size += _attribute(lo >> 9, (2 + (a & 1)) * _COMP[a >> 1 & 7])
    normal = _attribute(lo >> 11, (3 + 6 * (a >> 9 & 1)) * _COMP[a >> 10 & 7])
    if lo >> 11 & 3 >= 2 and a >> 9 & 1 and a >> 31:
        normal *= 3
    size += normal
    size += _attribute(lo >> 13, _COLOR[a >> 14 & 7])
    size += _attribute(lo >> 15, _COLOR[a >> 18 & 7])
    for t, (word, count, fmt) in enumerate(_TEX_VAT):
        direct = (1 + (vats[word] >> count & 1)) * _COMP[vats[word] >> fmt & 7]
        size += _attribute(hi >> (t * 2), direct)
    return size


def _mem1(addr, size):
    address = addr & 0x3FFFFFFF
    if address + size > MEM1 and addr < 0x04000000:
        address = addr & 0x01FFFFFF
    if address + size > MEM1:
        raise ValueError(f"GX memory span {addr:#x}+{size:#x} is outside MEM1")
    return address


def _fifo_commands(data, cp, mem, *, before=None, depth=0):
    """Inline CALL_DL and split large pack XF writes at the hardware packet limit."""
    if depth > 2:
        raise ValueError("GX display list nesting exceeds replay limit")
    pos = 0
    while pos < len(data):
        if before is not None:
            before(pos)
        op = data[pos]
        size = _SIMPLE.get(op)
        if op == 0x10 and pos + 5 <= len(data):
            count, address = struct.unpack_from(">HH", data, pos + 1)
            size = 5 + 4 * (count + 1)
        elif 0x80 <= op < 0xC0 and pos + 3 <= len(data):
            n, = struct.unpack_from(">H", data, pos + 1)
            size = 3 + n * _vertex_size(cp, op & 7)
        if size is None or pos + size > len(data):
            raise ValueError(f"invalid GX FIFO command {op:#04x} at offset {pos}")
        cmd = data[pos:pos + size]
        if op == 0x08:
            cp[cmd[1]], = struct.unpack_from(">I", cmd, 2)
        if op == 0x40:
            addr, length = struct.unpack_from(">II", cmd, 1)
            start = _mem1(addr, length)
            yield from _fifo_commands(mem[start:start + length], cp, mem, depth=depth + 1)
        elif op == 0x10 and count >= 16:
            for first in range(0, count + 1, 16):
                length = min(16, count + 1 - first)
                yield struct.pack(">BHH", op, length - 1, address + first) + cmd[5 + first*4:5 + (first+length)*4]
        else:
            yield cmd
        pos += size
    if before is not None:
        before(pos)


def _blobs(root, manifest, fifo_len, notes):
    tmem = bytearray(TMEM)
    rows = []
    last = 0
    for blob in manifest["blobs"]:
        at = blob.get("fifo_offset", 0)
        if type(at) is not int or not last <= at <= fifo_len:
            raise ValueError("pack memory updates must be ordered inside the FIFO")
        last = at
        addr = int(blob["addr"], 16)
        data = (root / blob["name"]).read_bytes()
        if addr in (0x10000001, 0x10000002, 0x10000003):
            notes.add("DFF omits native EFB color, depth and cached-copy snapshots")
        elif 0x10000000 <= addr < 0x10100004:
            start = max(0, addr - 0x10000004)
            if start + len(data) > TMEM:
                raise ValueError("pack texture memory span is outside TMEM")
            if at:
                notes.add("DFF omits timed TMEM patches, which Dolphin FIFO playback cannot apply")
            else:
                tmem[start:start + len(data)] = data
        else:
            rows.append((at, _mem1(addr, len(data)), data))
    return tmem, rows


def _frames(stream, split, updates):
    ram = bytearray(MEM1)
    cp = [0] * 256
    updates = iter(updates)
    pending = next(updates, None)
    for start, end in ([(0, split), (split, len(stream))] if split else [(0, len(stream))]):
        fifo, rows = bytearray(), []

        def before(pos):
            nonlocal pending
            absolute = pos + start
            while pending is not None and pending[0] <= absolute:
                at, addr, blob = pending
                if at != absolute:
                    raise ValueError(f"memory update at {at} is inside a GX command")
                if absolute == split == end and end != len(stream):
                    return
                ram[addr:addr + len(blob)] = blob
                rows.append((len(fifo), addr, blob))
                pending = next(updates, None)

        for cmd in _fifo_commands(stream[start:end], cp, ram, before=before):
            fifo.extend(cmd)
        # Dolphin applies updates strictly before end-of-frame.
        if not fifo or (rows and rows[-1][0] == len(fifo)):
            fifo.append(0)
        yield fifo, rows


def _fifo_ring(updates):
    size = 0x10000
    used = set()
    for _, addr, data in updates:
        used.update(range(addr // size, (addr + len(data) + size - 1) // size))
    slot = next((i for i in reversed(range(MEM1 // size)) if i not in used), None)
    if slot is None:
        raise ValueError("pack occupies every 64 KiB FIFO ring candidate in MEM1")
    return slot * size, (slot + 1) * size - 32


def export_dff(pack, out, *, notes=None):
    """Export GX commands, MEM1 writes, and initial TMEM to Dolphin's v6 format."""
    pack, out = Path(pack).resolve(), Path(out).resolve()
    manifest = gpu_schema.load_pack(pack)
    if manifest["console"] != "gamecube":
        raise ValueError("expected a GameCube gpu_pack_v1")
    if out.is_relative_to(pack):
        raise ValueError("DFF output must be outside its input pack")
    stream = (pack / manifest["stream"]).read_bytes()
    split = manifest.get("capture_offset", 0)
    if type(split) is not int or not 0 <= split <= len(stream):
        raise ValueError("invalid pack capture_offset")
    tmem, updates = _blobs(pack, manifest, len(stream), notes if notes is not None else set())
    frames = list(_frames(stream, split, updates))
    fifo_start, fifo_end = _fifo_ring(updates)
    raw = bytearray(DFF_HEADER.size + DFF_FRAME.size * len(frames))
    blocks = []
    for count in (256, 256, 4096, 88):
        blocks.extend((len(raw), count))
        raw += bytes(4 * count)
    tmem_offset = len(raw)
    raw += tmem
    game_id = manifest["game"].encode("ascii")[:8]
    DFF_HEADER.pack_into(raw, 0, 0x0D01F1F0, 6, 6, *blocks, DFF_HEADER.size, len(frames),
                         0, tmem_offset, TMEM, MEM1, MEM2, game_id)
    for i, (fifo, rows) in enumerate(frames):
        fifo_at = len(raw)
        raw += fifo
        table = len(raw)
        raw += bytes(DFF_UPDATE.size * len(rows))
        for j, (at, addr, data) in enumerate(rows):
            DFF_UPDATE.pack_into(raw, table + j * DFF_UPDATE.size, at, addr, len(raw), len(data), 4)
            raw += data
        DFF_FRAME.pack_into(raw, DFF_HEADER.size + i * DFF_FRAME.size, fifo_at, len(fifo),
                            fifo_start, fifo_end, table, len(rows))
    out.write_bytes(raw)
    return out

