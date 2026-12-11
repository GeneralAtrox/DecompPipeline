"""Adapt a cooked Dreamcast high-density ISO track to the port's raw GDI reader.

Nearest existing: gdrom.py - it reads cooked tracks in a GDI for extraction, while the headless port expects raw
Mode 1 data in a GDI. A cooked ISO supplies only one data track and has no CD audio track information.
"""
import hashlib
import os
from pathlib import Path
import tempfile

DATA, RAW, HD_LBA = 2048, 2352, 45000
CACHE = "dc_iso"
HEADER = b"\x00" + b"\xff" * 10 + b"\x00\x00\x00\x00\x01"


def raw_image(iso, state):
    """Return a GDI backed by a cached raw copy of one absolute-LBA Dreamcast ISO track."""
    with iso.open("rb") as src:
        stat = os.fstat(src.fileno())
        if not src.read(16).startswith(b"SEGA SEGAKATANA") or stat.st_size % DATA:
            raise ValueError(f"{iso}: expected a cooked Dreamcast high-density ISO track (2048-byte sectors)")
        src.seek(16 * DATA)
        pvd = src.read(DATA)
        root = int.from_bytes(pvd[158:162], "little")
        if pvd[1:6] != b"CD001" or not HD_LBA <= root < HD_LBA + stat.st_size // DATA:
            raise ValueError(f"{iso}: expected a Dreamcast ISO with absolute directory LBAs; use the complete GDI/CUE")
        key = hashlib.sha256(f"{iso}:{stat.st_size}:{stat.st_mtime_ns}".encode()).hexdigest()[:20]
        folder = state / CACHE / key
        folder.mkdir(parents=True, exist_ok=True)
        sheet, track = folder / "disc.gdi", folder / "track03.bin"
        if not sheet.is_file() or not track.is_file() or track.stat().st_size != stat.st_size // DATA * RAW:
            src.seek(0)
            with tempfile.TemporaryDirectory(dir=folder) as tmp:
                tmp = Path(tmp)
                with (tmp / track.name).open("wb") as dst:
                    # The readers use the sync and mode fields and the payload. They do not read the ECC/EDC tail.
                    sector = bytearray(HEADER + bytes(RAW - len(HEADER)))
                    for data in iter(lambda: src.read(DATA), b""):
                        if len(data) != DATA:
                            raise ValueError(f"{iso}: the ISO changed while it was being read")
                        sector[len(HEADER):len(HEADER) + DATA] = data
                        dst.write(sector)
                if os.fstat(src.fileno()).st_mtime_ns != stat.st_mtime_ns:
                    raise ValueError(f"{iso}: the ISO changed while it was being read")
                (tmp / sheet.name).write_text(f"1\n3 {HD_LBA} 4 {RAW} {track.name} 0\n", encoding="ascii")
                (tmp / track.name).replace(track)
                (tmp / sheet.name).replace(sheet)
    return sheet
