"""LZX expansion for XEX "normal" compression: the block chain, then the LZX frames inside it.

Nearest existing: xex.py `_expand` - it expands the "basic" (data, zero-fill) compression and refuses LZX; this is the
LZX step it calls, kept apart so xex.py stays small. Written from the published LZX format (Microsoft's CAB LZX /
LZX DELTA specification) and the XEX framing in REFERENCES.md; no third-party code.

Framing. After decryption the payload is a chain of blocks. The first block's size and SHA-1 sit in the file format
info header; a block's data starts with the next block's size and SHA-1 (4 + 20 bytes), then holds chunks, each a
16-bit big-endian compressed size followed by that many bytes. A block's SHA-1 covers all `size` bytes of its data.
A size of 0 ends the chain. Each chunk is one LZX frame (32768 output bytes, fewer for the last): its bit stream is
read 16 bits at a time (little-endian words, most significant bit first) and starts afresh, while the window, the
three repeat offsets and the Huffman lengths carry across frames.

usage: python lzx.py <default.xex> [retail_key_hex]    decodes and prints the check facts (timing, SHA-1s, size)
"""
import hashlib
import struct

FRAME = 32768
MAIN_BASE, LEN_SYMS, ALIGN_SYMS, PRE_SYMS = 256, 249, 8, 20


class LzxError(Exception):
    pass


def window_bits(size):
    bits = size.bit_length() - 1
    if size != 1 << bits or not 15 <= bits <= 25:
        raise LzxError(f"unusable LZX window size 0x{size:x}")
    return bits


def slot_tables(bits):
    """(extra bits, base position) per position slot for a window of 2**bits bytes."""
    slots = {15: 30, 16: 32, 17: 34, 18: 36, 19: 38, 20: 42, 21: 50, 22: 66, 23: 98, 24: 130, 25: 194}[bits]
    extra = [0 if s < 4 else min((s - 2) // 2, 17) for s in range(slots)]
    base, at = [], 0
    for e in extra:
        base.append(at)
        at += 1 << e
    return extra, base


def build(lengths):
    """Canonical Huffman decode table: (table, bits); entry = symbol << 5 | length, 0 where no code. None when no
    symbol has a code."""
    top = max(lengths, default=0)
    if top == 0:
        return None, 0
    table = [0] * (1 << top)
    code = 0
    for ln in range(1, top + 1):
        for sym, sl in enumerate(lengths):
            if sl == ln:
                lo = code << (top - ln)
                hi = lo + (1 << (top - ln))
                if hi > len(table):
                    raise LzxError("over-subscribed Huffman tree")
                table[lo:hi] = [(sym << 5) | ln] * (hi - lo)
                code += 1
        code <<= 1
    return table, top


class Decoder:
    """One LZX stream: feed() it frames in order; the output so far is `out` (before the E8 call translation)."""

    def __init__(self, window_size):
        self.bits = window_bits(window_size)
        self.extra, self.base = slot_tables(self.bits)
        self.main_len = [0] * (MAIN_BASE + 8 * len(self.extra))
        self.len_len = [0] * LEN_SYMS
        self.out = bytearray()
        self.r = [1, 1, 1]
        self.block_type = 0
        self.block_left = 0
        self.header_read = False
        self.e8_size = 0
        self.trees = None
        self.aligned = None

    # -- bit reading -------------------------------------------------------------------------------------------

    def _words(self, chunk):
        n = len(chunk)
        b = bytearray(chunk) + bytes(8 - n % 4 if n % 4 else 8)
        b[0::2], b[1::2] = bytes(b[1::2]), bytes(b[0::2])
        return struct.unpack(">%dI" % (len(b) // 4), bytes(b))

    def _tree(self, rd, lengths, lo, hi):
        """Reads the 20-symbol pretree, then the delta-coded lengths lengths[lo:hi]."""
        pre = [rd.get(4) for _ in range(PRE_SYMS)]
        table, tb = build(pre)
        i = lo
        while i < hi:
            sym = rd.sym(table, tb)
            if sym <= 16:
                lengths[i] = (lengths[i] - sym + 17) % 17
                i += 1
                continue
            if sym == 17:
                run, val = 4 + rd.get(4), 0
            elif sym == 18:
                run, val = 20 + rd.get(5), 0
            else:
                run = 4 + rd.get(1)
                d = rd.sym(table, tb)
                if d > 16:
                    raise LzxError("bad pretree run symbol")
                val = (lengths[i] - d + 17) % 17
            if i + run > hi:
                raise LzxError("pretree run past the end of the tree")
            for k in range(i, i + run):
                lengths[k] = val
            i += run

    def feed(self, chunk, want):
        """Decodes one frame of `want` output bytes from `chunk`."""
        out = self.out
        goal = len(out) + want
        rd = Reader(self._words(chunk), chunk)
        if self.block_type == 3 and self.block_left:
            return self._raw(chunk, 0, goal)
        if not self.header_read:
            self.header_read = True
            if rd.get(1):
                self.e8_size = (rd.get(16) << 16) | rd.get(16)
        while len(out) < goal:
            if self.block_left == 0:
                self._block_header(rd)
                if self.block_type == 3:
                    pos = rd.align_bytes()
                    for k in range(3):
                        self.r[k] = struct.unpack_from("<I", chunk, pos + 4 * k)[0]
                    return self._raw(chunk, pos + 12, goal)
            run = min(self.block_left, goal - len(out))
            self._symbols(rd, run, goal)
            self.block_left -= run

    def _raw(self, chunk, pos, goal):
        out = self.out
        take = min(self.block_left, goal - len(out), len(chunk) - pos)
        out += chunk[pos:pos + take]
        self.block_left -= take
        if len(out) < goal and self.block_left:
            raise LzxError("uncompressed block runs short of its frame")
        if self.block_left == 0 and len(out) < goal:
            raise LzxError("a block ends inside an uncompressed frame")

    def _block_header(self, rd):
        kind = rd.get(3)
        if kind not in (1, 2, 3):
            raise LzxError(f"bad LZX block type {kind}")
        hi, lo = rd.get(16), rd.get(8)
        self.block_type, self.block_left = kind, (hi << 8) | lo
        if kind == 3:
            return
        if kind == 2:
            lens = [rd.get(3) for _ in range(ALIGN_SYMS)]
            self.aligned = build(lens)
        self._tree(rd, self.main_len, 0, MAIN_BASE)
        self._tree(rd, self.main_len, MAIN_BASE, len(self.main_len))
        self._tree(rd, self.len_len, 0, LEN_SYMS)
        self.trees = (build(self.main_len), build(self.len_len))

    def _symbols(self, rd, run, goal):
        (mt, mb), (lt, lb) = self.trees
        at, ab = self.aligned if self.block_type == 2 else (None, 0)
        out, r0, r1, r2 = self.out, *self.r
        extra, base = self.extra, self.base
        end = len(out) + run
        buf, cnt, wi, words = rd.buf, rd.cnt, rd.wi, rd.words
        while len(out) < end:
            if cnt < 32:
                buf = (buf << 32) | words[wi]
                wi += 1
                cnt += 32
            e = mt[(buf >> (cnt - mb)) & ((1 << mb) - 1)] if mt else 0
            if not e:
                raise LzxError("invalid main tree code")
            cnt -= e & 31
            buf &= (1 << cnt) - 1
            sym = e >> 5
            if sym < MAIN_BASE:
                out.append(sym)
                continue
            sym -= MAIN_BASE
            length, slot = (sym & 7) + 2, sym >> 3
            if length == 9:
                e = lt[(buf >> (cnt - lb)) & ((1 << lb) - 1)] if lt else 0
                if not e:
                    raise LzxError("invalid length tree code")
                cnt -= e & 31
                buf &= (1 << cnt) - 1
                length += e >> 5
            if cnt < 32:
                buf = (buf << 32) | words[wi]
                wi += 1
                cnt += 32
            if slot == 0:
                off = r0
            elif slot == 1:
                off, r1 = r1, r0
                r0 = off
            elif slot == 2:
                off, r2 = r2, r0
                r0 = off
            else:
                nb = extra[slot]
                if at is not None and nb >= 3:
                    v = 0
                    if nb > 3:
                        cnt -= nb - 3
                        v = (buf >> cnt) << 3
                        buf &= (1 << cnt) - 1
                    e = at[(buf >> (cnt - ab)) & ((1 << ab) - 1)]
                    if not e:
                        raise LzxError("invalid aligned tree code")
                    cnt -= e & 31
                    buf &= (1 << cnt) - 1
                    v += e >> 5
                elif nb:
                    cnt -= nb
                    v = buf >> cnt
                    buf &= (1 << cnt) - 1
                else:
                    v = 0
                off = base[slot] - 2 + v
                r2, r1, r0 = r1, r0, off
            if off <= 0 or off > len(out):
                raise LzxError(f"match offset {off} outside the data decoded so far")
            if length > goal - len(out):
                raise LzxError("a match crosses the end of its frame")
            s = len(out) - off
            if length <= off:
                out += out[s:s + length]
            else:
                out += (out[s:] * (length // off + 1))[:length]
        rd.buf, rd.cnt, rd.wi = buf, cnt, wi
        self.r = [r0, r1, r2]
        if len(out) != end:
            raise LzxError("a match crosses the end of its block")

    def translated(self):
        """The output with the E8 (call) address translation undone, when the stream asked for it."""
        out = bytes(self.out)
        size = self.e8_size
        if not size:
            return out
        res = bytearray(out)
        for fr in range(min(32768, (len(out) + FRAME - 1) // FRAME)):
            a, b = fr * FRAME, min(len(out), (fr + 1) * FRAME)
            if b - a <= 10:
                continue
            i, stop = a, b - 10
            while True:
                i = out.find(0xE8, i, stop)
                if i < 0:
                    break
                v = struct.unpack_from("<i", out, i + 1)[0]
                cur = i - a + fr * FRAME
                if -cur <= v < size:
                    struct.pack_into("<i", res, i + 1, v - cur if v >= 0 else v + size)
                i += 5
        return bytes(res)


class Reader:
    """Bit reader state over one chunk: `words` are 32-bit big-endian units of the byte-swapped chunk."""

    def __init__(self, words, chunk):
        self.words, self.chunk, self.buf, self.cnt, self.wi = words, chunk, 0, 0, 0

    def get(self, n):
        if self.cnt < n:
            self.buf = (self.buf << 32) | self.words[self.wi]
            self.wi += 1
            self.cnt += 32
        self.cnt -= n
        v = self.buf >> self.cnt
        self.buf &= (1 << self.cnt) - 1
        return v

    def sym(self, table, bits):
        if self.cnt < 16:
            self.buf = (self.buf << 32) | self.words[self.wi]
            self.wi += 1
            self.cnt += 32
        e = table[(self.buf >> (self.cnt - bits)) & ((1 << bits) - 1)] if table else 0
        if not e:
            raise LzxError("invalid Huffman code")
        self.cnt -= e & 31
        self.buf &= (1 << self.cnt) - 1
        return e >> 5

    def align_bytes(self):
        """Skips to the next 16-bit boundary (a whole 16 bits when already on one); returns the byte position."""
        consumed = self.wi * 32 - self.cnt
        return (consumed + (16 - consumed % 16)) // 8


def expand(payload, first_size, first_sha1, window_size, image_size):
    """The decompressed image (image_size bytes) from the decrypted payload; every block's SHA-1 is checked."""
    dec = Decoder(window_size)
    pos, size, sha = 0, first_size, first_sha1
    while size:
        data = payload[pos:pos + size]
        if len(data) != size:
            raise LzxError("a block runs past the end of the file")
        if hashlib.sha1(data).digest() != sha:
            raise LzxError("a block's SHA-1 does not match (wrong key or a damaged file)")
        nxt, sha = struct.unpack_from(">I20s", data, 0)
        p = 24
        while p < size and len(dec.out) < image_size:
            n = struct.unpack_from(">H", data, p)[0]
            if n == 0:
                break
            chunk = data[p + 2:p + 2 + n]
            if len(chunk) != n:
                raise LzxError("a chunk runs past the end of its block")
            dec.feed(chunk, min(FRAME, image_size - len(dec.out)))
            p += 2 + n
        pos, size = pos + size, nxt
    if len(dec.out) != image_size:
        raise LzxError(f"decoded {len(dec.out)} bytes, the header says {image_size}")
    return dec.translated()
