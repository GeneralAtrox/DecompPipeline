"""Sega's PRS compression (an LZ77 with a bit-flag stream), as Dreamcast games store code and data on the disc: a file
the game decompresses into RAM before it runs or reads it. The kit reads such files the way the game does, so an
overlay kept compressed on the disc can be surveyed, placed and catalogued as the bytes the game puts in RAM.

  python prs.py FILE [OUT]     decompress FILE (prints the sizes; writes OUT if given)

The stream interleaves control bits (read one byte at a time, lowest bit first) with data bytes:
  1                 copy one literal byte
  0 0 b b           a short match: 2 + bb bytes (the first bit is the high one) from 1..256 bytes back (one byte,
                    the offset's low 8 bits, the rest set)
  0 1               a long match: a 16-bit little-endian word w; w == 0 ends the stream; the offset is w >> 3 with the
                    high bits set (1..8192 back); w & 7 nonzero copies (w & 7) + 2 bytes, else the next byte + 1 does
A match may overlap what it writes (a run). decompress() refuses a stream that runs past its input, reaches back before
the start of its output, ends without its end mark or grows past limit: data that only looks like PRS is not PRS.
"""
import pathlib
import sys

LIMIT = 16 << 20  # main RAM: nothing the game decompresses is larger


class PrsError(ValueError):
    pass


def decompress(src, limit=LIMIT, head=False):
    """The bytes PRS stream src holds; PrsError if it is not one (see the module's notes). head: the first limit bytes
    only (a cheap look at what a file holds before the whole of it is decompressed)."""
    src, out = bytes(src), bytearray()
    n_src, i, bits, left = len(src), 0, 0, 0

    def take():
        nonlocal i
        if i >= n_src:
            raise PrsError(f"runs past its {n_src} bytes")
        i += 1
        return src[i - 1]

    def bit():
        nonlocal bits, left
        if not left:
            bits, left = take(), 8
        b, bits, left = bits & 1, bits >> 1, left - 1
        return b

    while True:
        if bit():
            out.append(take())
        else:
            if bit():
                w = take() | take() << 8
                if w == 0:
                    return bytes(out)
                back, n = 0x2000 - (w >> 3), w & 7
                n = n + 2 if n else take() + 1
            else:
                n = (bit() << 1 | bit()) + 2
                back = 0x100 - take()
            start = len(out) - back
            if start < 0:
                raise PrsError(f"a match reaches {back} bytes back at output byte {len(out)}")
            if back >= n:
                out += out[start:start + n]
            else:
                for k in range(n):
                    out.append(out[start + k])
        if len(out) >= limit and head:
            return bytes(out[:limit])
        if len(out) > limit:
            raise PrsError(f"grows past {limit} bytes")


def try_decompress(src, limit=LIMIT):
    """decompress(src), or None if src is not a whole PRS stream."""
    try:
        return decompress(src, limit)
    except PrsError:
        return None


def head(src, n=0x1000):
    """The first n bytes src decompresses to (fewer if it holds fewer), or None if it is no PRS stream that far."""
    try:
        return decompress(src, n, head=True)
    except PrsError:
        return None


def main(argv):
    if len(argv) not in (2, 3):
        print(__doc__)
        return 2
    data = decompress(pathlib.Path(argv[1]).read_bytes())
    print(f"{argv[1]}: {pathlib.Path(argv[1]).stat().st_size} bytes -> {len(data)}")
    if len(argv) == 3:
        pathlib.Path(argv[2]).write_bytes(data)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
