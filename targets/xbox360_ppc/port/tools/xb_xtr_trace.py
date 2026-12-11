"""Read v1 XeniaRedux frame traces and extract the state relevant to a pass diff.

Nearest existing: xb_xtr_diff.py - compares pass tables after trace extraction
"""

import math
import struct
from dataclasses import dataclass, field
from mmap import ACCESS_READ, mmap

# Trace framing is native little-endian. Command words and referenced shader
# and constant data retain the guest byte order. See trace_protocol.h.
BEGIN, END, INDIRECT, INDIRECT_END, PACKET, PACKET_END = range(6)
READ, WRITE, SNAPSHOT, EVENT, STATE, GAMMA = range(6, 12)
LENGTHS = (2, 0, 2, 0, 2, 0, 4, 4, 2, 1, 5, 3)
CONSTANT_BANKS = {1: 0x4800, 4: 0x2000}
ALL_BINS = (0xFFFFFFFF, 0xFFFFFFFFFFFFFFFF)
COLOR_WORDS = (0x2001, 0x2003, 0x2004, 0x2005)
DEPTH_SLOT = 4
ADDRESS_MASK = 0x1FFFFFFF


def words(data, endian):
    return struct.unpack(f"{endian}{len(data) // 4}I", data)


def expand(data, encoding, size):
    """Decode a raw Snappy block as written by Xenia, bounding its output."""
    if encoding == 0 and len(data) == size:
        return data
    if encoding != 1:
        raise ValueError("invalid trace data encoding or size")
    length = 0
    for i, byte in enumerate(data[:5]):
        length |= (byte & 127) << (7 * i)
        if byte < 128:
            break
    else:
        raise ValueError("invalid Snappy length")
    if length != size:
        raise ValueError("Snappy length disagrees with trace record")
    pos, output = i + 1, bytearray()
    while pos < len(data):
        tag = data[pos]
        pos += 1
        kind, code = tag & 3, tag >> 2
        if kind == 0:
            n = max(0, code - 59)
            count = (int.from_bytes(data[pos:pos + n], "little") if n else code) + 1
            pos += n
            if pos + count > len(data) or len(output) + count > size:
                raise ValueError("invalid Snappy literal")
            output.extend(data[pos:pos + count])
            pos += count
        else:
            n = (1, 2, 4)[kind - 1]
            offset = int.from_bytes(data[pos:pos + n], "little")
            count = (code & 7) + 4 if kind == 1 else code + 1
            if kind == 1:
                offset |= (code & 56) << 5
            pos += n
            if pos > len(data) or not 0 < offset <= len(output) or len(output) + count > size:
                raise ValueError("invalid Snappy copy")
            pattern = output[-offset:][:count]
            output.extend((pattern * ((count + len(pattern) - 1) // len(pattern)))[:count])
    if len(output) != size:
        raise ValueError("truncated Snappy block")
    return output


def records(trace):
    if len(trace) < 48 or struct.unpack_from("<I", trace)[0] != 1:
        raise ValueError("expected a version 1 Xenia trace header")
    pos = 48
    while pos < len(trace):
        start = pos
        if len(trace) - pos < 4:
            raise ValueError(f"truncated trace tag at {start:#x}")
        tag, = struct.unpack_from("<I", trace, pos)
        if tag >= len(LENGTHS):
            raise ValueError(f"unknown trace tag {tag} at {start:#x}")
        pos += 4 + LENGTHS[tag] * 4
        if pos > len(trace):
            raise ValueError(f"truncated record header at {start:#x}")
        args = words(trace[start + 4:pos], "<")
        size = 0
        if tag in (BEGIN, INDIRECT, PACKET):
            size = args[1] * 4
        elif tag in (READ, WRITE):
            size = args[2]
        elif tag in (SNAPSHOT, STATE, GAMMA):
            size = args[-1]
        if pos + size > len(trace):
            raise ValueError(f"truncated trace payload at {start:#x}")
        yield tag, args, pos, pos + size
        pos += size


def signed(value, bits):
    sign = 1 << (bits - 1)
    return ((value & (2 * sign - 1)) ^ sign) - sign


def fnv1a(data):
    value = 2166136261
    for byte in data:
        value = ((value ^ byte) * 16777619) & 0xFFFFFFFF
    return value


def texture_fields(sign_word, exponent):
    signs = None if sign_word is None else tuple(sign_word >> (2 + i * 2) & 3 for i in range(4))
    return {"sign": signs, "exp_adjust": exponent}


def fetches(get):
    result = {}
    for slot in range(32):
        i = 0x4800 + slot * 6
        a = get(i)
        if a & 3 != 2:
            continue
        b, c, d, f = (get(i + j) for j in (1, 2, 3, 5))
        dimension = f >> 9 & 3
        bits = (24, 13, 11, 13)[dimension]
        result[slot] = {
            "width": (c & ((1 << bits) - 1)) + 1,
            "height": 1 if dimension == 0 else ((c >> bits) & ((1 << bits) - 1)) + 1,
            "format": b & 63, "address": b & ADDRESS_MASK & ~0xFFF,
            **texture_fields(a, signed(d >> 13, 6)),
        }
    return result


def depth_states(word, ref, back_ref):
    def face(off, value):
        return {"ops": tuple(word >> (off + bit) & 7 for bit in (3, 9, 6, 0)),
                "ref": value & 255, "mask": value >> 8 & 255, "write": value >> 16 & 255}

    z = bool(word & 2)
    stencil = bool(word & 1)
    two = bool(word & 128)
    return ({"on": z, "func": word >> 4 & 7, "write": bool(word & 4)} if z else {"on": False},
            {"on": True, "two_sided": two, "front": face(8, ref),
             **({"back": face(20, back_ref)} if two else {})} if stencil else {"on": False})


def blend_state(factors):
    if factors == (1, 0, 0, 1, 0, 0):
        return {"on": False}
    return {"on": True, "factors": factors}


def blend_word(word):
    factors = tuple(word >> bit & mask for bit, mask in ((0, 31), (8, 31), (5, 7), (16, 31), (24, 31), (21, 7)))
    return blend_state(factors)


def scissor_rect(get, tiled):
    tl, br = get(0x2081), get(0x2082)
    offset = 0 if tl >> 31 else get(0x2080)
    x, y = signed(offset, 15), signed(offset >> 16, 15)
    screen = tuple(signed(get(i) >> shift, 15) for i in (0x200E, 0x200F) for shift in (0, 16))
    left = max(0, (tl & 0x3FFF) + x, screen[0])
    top = max(0, (tl >> 16 & 0x3FFF) + y, screen[1])
    right = max(left, min((br & 0x3FFF) + x, screen[2]))
    bottom = max(top, min((br >> 16 & 0x3FFF) + y, screen[3]))
    if tiled:
        return left - x, top - y, right - x, bottom - y
    return left, top, right, bottom


def viewport_edge(get, scale, offset):
    span, center = struct.unpack("<ff", struct.pack("<II", get(scale), get(offset)))
    edge = abs(span) + center
    return round(edge) if math.isfinite(edge) and 0 < edge < 8192 else 0


def attachment(get, slot):
    word = get(0x2002 if slot == DEPTH_SLOT else COLOR_WORDS[slot])
    return word & 0x7FF, word >> 16 & (1 if slot == DEPTH_SLOT else 15)


@dataclass
class Packet:
    tile: int | None
    words: tuple
    memory: list = field(default_factory=list)


class TraceState:
    def __init__(self, trace):
        self.trace = trace
        self.state = {0x200F: 0x20002000}
        self.mask = self.select = ALL_BINS[0]
        self.shaders = [None, None]
        self.events = []

    def write(self, start, values):
        self.state.update(enumerate(values, start))

    def read(self, packet, address, size):
        if not size:
            return b""
        for base, encoding, length, start, end in reversed(packet.memory):
            offset = (address & ADDRESS_MASK) - base
            if 0 <= offset <= length - size:
                return expand(self.trace[start:end], encoding, length)[offset:offset + size]
        raise ValueError(f"trace is missing the memory read for a load at {address:#x}")

    def start(self, data, parent):
        header, *args = words(data, ">")
        if header == 0 and not args:
            return None  # Zero padding is traced as a one-word no-op.
        kind = header >> 30
        op = header >> 8 & 127
        count = (1 + (header >> 16 & 0x3FFF), 2, 0, 1 + (header >> 16 & 0x3FFF))[kind]
        if kind == 3 and op == 0x3F and len(args) == 1:
            count = 1  # The writer omits the indirect count when tracing children.
        if len(args) != count:
            raise ValueError("packet word count disagrees with its header")
        tile = parent.tile if parent else None
        if kind == 3 and header & 1:
            if tile is None and self.select and self.select not in ALL_BINS:
                tile = (self.select & -self.select).bit_length() - 1
                if op in (0x22, 0x36, 0x37, 0x3F):
                    self.events.append({"kind": "bin", "tile": tile})
            if not self.select & self.mask or op == 0x64:
                return None
        return Packet(tile, (header, *args))

    def finish(self, packet):
        header, *args = packet.words
        kind = header >> 30
        if kind == 0:
            self.write(header & 0x7FFF, args[-1:] if header & 0x8000 else args)
        elif kind == 1:
            for idx, value in zip((header & 0x7FF, header >> 11 & 0x7FF), args):
                self.write(idx, (value,))
        elif kind == 3:
            self.command(header >> 8 & 127, args, packet)

    def command(self, op, args, packet):
        old_select = self.select
        if op in (0x50, 0x51):
            attr = "mask" if op == 0x50 else "select"
            setattr(self, attr, args[0] << 32 | args[1])
        elif 0x60 <= op <= 0x63:
            attr, shift = ("select" if op & 2 else "mask"), (32 if op & 1 else 0)
            setattr(self, attr, (getattr(self, attr) & ~(0xFFFFFFFF << shift)) | (args[0] << shift))
        elif op in (0x55, 0x56):
            self.write(args[0] & 0xFFFF, args[1:])
        elif op in (0x2D, 0x2F):
            target = args[int(op == 0x2F)]
            bank = CONSTANT_BANKS.get(target >> 16 & 255)
            if bank is not None:
                values = args[1:] if op == 0x2D else words(self.read(packet, args[0], (args[2] & 0xFFF) * 4), ">")
                self.write(bank + (target & 0x7FF), values)
        elif op in (0x27, 0x2B):
            stage, size = args[0] & 3, args[1] & 0xFFFF
            if op == 0x27:
                data = self.read(packet, args[0] & ~3, size * 4)
            else:
                data = struct.pack(f">{len(args) - 2}I", *args[2:])[:size * 4]
            if stage > 1 or args[1] >> 16 or len(data) != size * 4:
                raise ValueError("invalid shader load")
            self.shaders[stage] = fnv1a(data)
        elif op in (0x22, 0x36):
            self.draw(packet.tile, tuple(args[int(op == 0x22):]))
        elif op == 0x64:
            self.events.append({"kind": "swap"})
        if packet.tile is None and self.select != old_select and self.select in ALL_BINS:
            self.events.append({"kind": "bin", "tile": None})

    def draw(self, tile, args):
        def get(i):
            return self.state.get(i, 0)

        mode = get(0x2208) & 7
        pitch = get(0x2000) & 0x3FFF
        if mode == 6:
            control, base = get(0x2318), get(0x2319)
            slot = control & 7
            if slot <= DEPTH_SLOT:
                dst = None if control >> 20 & 3 == 3 else base & ADDRESS_MASK & ~0xFFF
                self.events.append({"kind": "resolve", "tile": tile, "source": (slot, attachment(get, slot), pitch),
                                    "dest": dst})
            return
        if mode not in (4, 5) or not args[0] >> 16:
            return
        mask = get(0x2104)
        slots = [0, DEPTH_SLOT] + [i for i in range(1, 4) if mask >> (4 * i) & 15]
        targets = {i: attachment(get, i) for i in slots if (0x2002 if i == DEPTH_SLOT else COLOR_WORDS[i]) in self.state}
        z, stencil = depth_states(get(0x2200), get(0x210D), get(0x210C))
        blend = blend_word(get(0x2201)) if mode == 4 and mask & 15 else {"on": False}
        written = {i for i in targets if i != DEPTH_SLOT and mode == 4 and mask >> (i * 4) & 15}
        if z.get("write") or stencil["on"]:
            written.add(DEPTH_SLOT)
        rect = scissor_rect(get, tile is not None)
        self.events.append({"kind": "draw", "tile": tile, "targets": targets, "pitch": pitch,
                            "viewport": (viewport_edge(get, 0x210F, 0x2110), viewport_edge(get, 0x2111, 0x2112)),
                            "textures": fetches(get), "args": args, "written": written, "alpha": {  # RB_COLORCONTROL, RB_ALPHA_REF
                                "on": bool(get(0x2202) & 8), "func": get(0x2202) & 7, "ref": struct.unpack("<f", struct.pack("<I", get(0x210E)))[0]},
                            "state": {"blend": blend, "z": z, "stencil": stencil, "cull": get(0x2205) & 7,
                                      "scissor": rect, "ucode_hash": dict(zip(("vs", "ps"), self.shaders))}})


def parse_xtr(trace):
    state, stack = TraceState(trace), []
    for tag, args, start, end in records(trace):
        try:
            if tag == PACKET:
                parent = stack[-1] if stack else None
                stack.append(state.start(trace[start:end], parent) if not stack or parent else None)
            elif tag == PACKET_END and stack:
                packet = stack.pop()
                if packet is not None:
                    state.finish(packet)
            elif tag == READ and stack and stack[-1] is not None:
                address, encoding, _, length = args
                stack[-1].memory.append((address & ADDRESS_MASK, encoding, length, start, end))
            elif tag == STATE:
                first, count, _, encoding, _ = args
                if first + count > 0x5003:
                    raise ValueError("state snapshot exceeds the supported range")
                state.write(first, words(expand(trace[start:end], encoding, 4 * count), "<"))
            elif tag == EVENT and args[0] == 0:
                # A swap can close the writer before its enclosing dispatch ends.
                if all(p is None or (p.words[0] >> 8 & 127) in (0x37, 0x3F) for p in stack):
                    return state.events
                break
        except (ValueError, IndexError) as exc:
            raise ValueError(f"invalid trace record at {start:#x} (tag {tag}): {exc}") from exc
    if stack:
        raise ValueError("trace ended inside a packet")
    return state.events


def read_xtr(path):
    with path.open("rb") as stream:
        if not stream.read(1):
            raise ValueError("empty Xenia trace")
        with mmap(stream.fileno(), 0, access=ACCESS_READ) as trace:
            return parse_xtr(trace)
