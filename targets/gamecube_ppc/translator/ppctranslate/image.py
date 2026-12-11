"""A GameCube DOL executable as a big-endian address space: the 7 text and 11 data sections at their load
addresses (the DOL header layout: 18 file offsets at 0x00, 18 load addresses at 0x48, 18 sizes at 0x90)."""
from __future__ import annotations

import struct
from bisect import bisect_left
from functools import cached_property

from .decode import decode


class ImageError(Exception):
    pass


class Dol:
    def __init__(self, data: bytes):
        self.sections = []          # (addr, bytes, is_text)
        for k in range(18):
            off, addr, size = (struct.unpack_from(">I", data, base + 4 * k)[0] for base in (0, 0x48, 0x90))
            if size:
                self.sections.append((addr, data[off:off + size], k < 7))
        self.bss = struct.unpack_from(">II", data, 0xD8)
        self.entry = struct.unpack_from(">I", data, 0xE0)[0]
        self._cache = {}

    def find(self, a, n=1):
        for base, data, text in self.sections:
            if base <= a and a + n <= base + len(data):
                return base, data, text
        return None

    def has(self, a, n=1):
        return self.find(a, n) is not None

    def is_text(self, a):
        s = self.find(a, 4)
        return bool(s and s[2])

    def u32(self, a):
        s = self.find(a, 4)
        if s is None:
            raise ImageError(f"read outside the image at {a:08x}")
        base, data, _ = s
        return struct.unpack_from(">I", data, a - base)[0]

    @cached_property
    def code_pointers(self):
        """Aligned code addresses stored in the initialized data sections."""
        text = [(a, a + len(data)) for a, data, is_text in self.sections if is_text]
        pointers = set()
        for a, data, is_text in self.sections:
            if is_text:
                continue
            aligned = data[-a % 4:]
            pointers.update(w for (w,) in struct.iter_unpack(">I", aligned[:len(aligned) & ~3])
                            if w % 4 == 0 and any(lo <= w < hi for lo, hi in text))
        return sorted(pointers)

    def code_pointers_in(self, ranges):
        points = self.code_pointers
        return sorted({p for lo, hi in ranges for p in points[bisect_left(points, lo):bisect_left(points, hi)]})

    def insn(self, a):
        i = self._cache.get(a)
        if i is None:
            i = decode(self.u32(a), a)
            self._cache[a] = i
        return i
