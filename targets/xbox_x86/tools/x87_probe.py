"""Measures what the Ghidra answer key's x87 model honours: the control word's precision field and its rounding
field. docs/XBOX_X86_TARGET.md decides the x87 answer key from this measurement.

usage: python x87_probe.py make WORKSPACE OUT     writes OUT/job.txt and OUT/mem.bin: a job for XbOracle.java
       python x87_probe.py read OUT               reads OUT/expected.txt and prints the measured table
The job runs one hand-assembled routine, poked over the first function of the image (the image itself is not
changed; nothing is executed outside the emulator), once per control word:
    fldcw [cw]; fld qword [a]; fadd qword [b]; fsub qword [a]; fstp qword [r1]      (1 + b) - 1, b = 2^-53 + 2^-60
    fld dword [one]; fdiv dword [three]; fstp tbyte [r2]                             1/3 at the precision in force
    fld qword [p]; fistp dword [r3]; fld qword [n]; fistp dword [r4]; ret            2.5 and -2.5 to integers
A processor gives, per precision field: r1 = 0 (24 bits), 2^-52 (53 bits), 2^-53 + 2^-60 (64 bits); r2's significand
is AAAAAB0000000000, AAAAAAAAAAAAA800 or AAAAAAAAAAAAAAAB; r3, r4 follow the rounding field (nearest-even 2, -2;
down 2, -3; up 3, -2; truncate 2, -2).
"""
import pathlib
import struct
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "translator"))
sys.path.insert(0, str(HERE.parent))
SCR = 0x02000000
CW, A, B, R1, ONE, THREE, R2, P, N, R3, R4 = (SCR + o for o in (0x100, 0x110, 0x118, 0x120, 0x130, 0x134, 0x140, 0x150,
                                                                0x158, 0x160, 0x168))
CODE = ((0xD9, 0x2D, CW), (0xDD, 0x05, A), (0xDC, 0x05, B), (0xDC, 0x25, A), (0xDD, 0x1D, R1), (0xD9, 0x05, ONE),
        (0xD8, 0x35, THREE), (0xDB, 0x3D, R2), (0xDD, 0x05, P), (0xDB, 0x1D, R3), (0xDD, 0x05, N), (0xDB, 0x1D, R4))
WORDS = (("24-bit, nearest", 0x007F), ("53-bit, nearest", 0x027F), ("64-bit, nearest", 0x037F),
         ("53-bit, down", 0x067F), ("53-bit, up", 0x0A7F), ("64-bit, truncate", 0x0F7F))
WANT = {0x007F: (0.0, "aaaaab0000000000", 2, -2), 0x027F: (2.0 ** -52, "aaaaaaaaaaaaa800", 2, -2),
        0x037F: (2.0 ** -53 + 2.0 ** -60, "aaaaaaaaaaaaaaab", 2, -2), 0x067F: (None, None, 2, -3),
        0x0A7F: (None, None, 3, -2), 0x0F7F: (None, None, 2, -2)}


def make(ws_dir, out_dir):
    from xbref import vectors
    from xbx86 import workspace
    ws = workspace.Workspace(ws_dir)
    out = pathlib.Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    at = ws.starts[0]
    code = b"".join(struct.pack("<BBI", *c) for c in CODE) + b"\xc3"
    lines = ["F %08x" % at] + ["I %x 0 0 0 0" % (at + 6 * i) for i in range(len(CODE) + 1)]
    data = (struct.pack("<d", 1.0), A), (struct.pack("<d", 2.0 ** -53 + 2.0 ** -60), B), (struct.pack("<f", 1.0), ONE), \
        (struct.pack("<f", 3.0), THREE), (struct.pack("<d", 2.5), P), (struct.pack("<d", -2.5), N)
    for i, (_, cw) in enumerate(WORDS):
        lines.append("P %x %s" % (at, code.hex()))
        lines.append("P %x %s" % (CW, struct.pack("<H", cw).hex()))
        lines += ["P %x %s" % (a, b.hex()) for b, a in data]
        lines.append("V " + " ".join("%x" % x for x in [i] + [0] * 32))
    (out / "job.txt").write_text("\n".join(lines) + "\n", encoding="ascii")
    (out / "mem.bin").write_bytes(vectors.mem_image())
    print("x87_probe: %d control words at %08x -> %s" % (len(WORDS), at, out / "job.txt"))


def read(out_dir):
    mem, idx, rows = {}, None, []

    def flush():
        if idx is not None:
            get = lambda a, n: bytes(mem.get(a + i, 0) for i in range(n))  # noqa: E731
            rows.append((idx, struct.unpack("<d", get(R1, 8))[0], get(R2, 8)[::-1].hex(),
                         struct.unpack("<i", get(R3, 4))[0], struct.unpack("<i", get(R4, 4))[0]))
    for ln in (pathlib.Path(out_dir) / "expected.txt").read_text(encoding="ascii").splitlines():
        t = ln.split()
        if t and t[0] == "V":
            flush()
            mem, idx = {}, int(t[1]) if t[2] == "OK" else None
            if idx is None:
                print("vector %s: %s" % (t[1], " ".join(t[2:])))
        elif t and t[0] == "W":
            for i, b in enumerate(bytes.fromhex(t[2])):
                mem[int(t[1], 16) + i] = b
    flush()
    for i, r1, r2, r3, r4 in rows:
        name, cw = WORDS[i]
        w = WANT[cw]
        marks = ["precision %s" % ("honoured" if (r1, r2) == w[:2] else "NOT honoured") if w[0] is not None else "",
                 "rounding %s" % ("honoured" if (r3, r4) == w[2:] else "NOT honoured")]
        print("%-17s cw %04x: (1+b)-1 = %r, 1/3 significand %s, 2.5 -> %d, -2.5 -> %d   %s" % (
            name, cw, r1, r2, r3, r4, "; ".join(m for m in marks if m)))
    if len({r[1:] for r in rows}) == 1 and len(rows) > 1:
        print("every control word gives the same results: this model ignores the control word (a line marked "
              "honoured above only happens to equal the fixed behaviour)")


if __name__ == "__main__":
    make(*sys.argv[2:4]) if sys.argv[1] == "make" else read(sys.argv[2])
