"""Export a no-disc 1.01d intro from a single Flycast framebuffer / AICA mixer capture."""
import argparse
import ctypes
import sqlite3
import struct
import wave
from pathlib import Path

import numpy as np


def compress(data):
    cabinet = ctypes.WinDLL("cabinet", use_last_error=True)
    handle = ctypes.c_void_p()
    if not cabinet.CreateCompressor(5, None, ctypes.byref(handle)):  # COMPRESS_ALGORITHM_LZMS
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        size = ctypes.c_size_t()
        cabinet.Compress(handle, data, len(data), None, 0, ctypes.byref(size))
        output = ctypes.create_string_buffer(size.value)
        if not cabinet.Compress(handle, data, len(data), output, len(output), ctypes.byref(size)):
            raise ctypes.WinError(ctypes.get_last_error())
        return struct.pack("<I", len(data)) + output.raw[:size.value]
    finally:
        cabinet.CloseCompressor(handle)


def export(db, directory):
    if db.execute("SELECT count(*),sum(dropped) FROM runs").fetchone() != (1, 0):
        raise ValueError("Use one complete recording without dropped events")
    tiles, rows, frames, times = {}, {}, [], []
    previous = None

    def add_frame(pixels, tick):
        nonlocal previous
        raw = pixels.tobytes()
        if raw == previous:
            return
        previous = raw
        blocks = pixels.reshape(119, 4, 80, 8).transpose(0, 2, 1, 3).copy()
        unique, indices = np.unique(blocks.reshape(-1, 32).view("V64"), return_inverse=True)
        local = [tiles.setdefault(tile.tobytes(), len(tiles)) for tile in unique]
        if len(tiles) > 65536:
            raise ValueError("Too many tiles")
        bands = np.array(local, "<u2")[indices.ravel()].reshape(119, 80)
        frames.append([rows.setdefault(band.tobytes(), len(rows)) for band in bands])
        times.append((tick + 199999)//200000)  # First integer millisecond at or after scanout.

    add_frame(np.zeros((476, 640), "<u2"), 0)
    active = False
    for tick, width, height, control, raw in db.execute(
            "SELECT tick,fb_w,fb_h,cfg_fb_r_ctrl,bytes FROM pvr_present_events "
            "WHERE fb_w>0 ORDER BY id"):
        if active and height != 476:
            break
        if width != 640:
            continue
        if height not in (238, 476) or control not in (4, 5):
            raise ValueError("Expected NTSC RGB565 scanout")
        active = height == 476
        pixels = np.frombuffer(raw, "<u2").reshape(height, width)
        add_frame(pixels if active else pixels.repeat(2, axis=0), tick)
    else:
        raise ValueError("Capture must include the video reset after the logo fades")
    if len(rows) > 65536 or not np.all(pixels == pixels[0, 0]):
        raise ValueError("Expected the completed fade")
    duration = (tick + 199999)//200000
    header = struct.pack("<4I", duration, len(frames), len(rows), len(tiles))
    data = header + np.array(times, "<u4").tobytes() + np.array(frames, "<u2").tobytes()
    (directory/"boot.bin").write_bytes(compress(data + b"".join(rows) + b"".join(tiles)))

    samples = db.execute("SELECT tick,sample_ordinal,final_l,final_r FROM aica_events "
                         "WHERE type=8 AND tick<? ORDER BY id", (tick,))
    first_tick, first_index, left, right = next(samples)
    audio = bytearray(round(first_tick * 44100 / 200000000) * 4)
    audio.extend(struct.pack("<hh", left, right))
    for expected, (_, index, left, right) in enumerate(samples, first_index+1):
        if index != expected:
            raise ValueError("Gap in mixer recording")
        audio.extend(struct.pack("<hh", left, right))
    # PlaySound can finish as soon as the last non-silent sample has played.
    pcm = np.frombuffer(audio, "<i2").reshape(-1, 2)
    last = np.flatnonzero(np.any(pcm != 0, axis=1))[-1] + 1
    with wave.open(str(directory/"startup.wav"), "wb") as stream:
        stream.setparams((2, 2, 44100, 0, "NONE", ""))
        stream.writeframes(pcm[:last].tobytes())
    print(f"{len(frames)} distinct frames, {duration} ms, {last} stereo samples")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    with sqlite3.connect(args.capture.resolve().as_uri()+"?mode=ro", uri=True) as database:
        export(database, args.directory)
