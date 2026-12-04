"""Export one isolated 1.01d Dreamcast menu action per Flycast AICA mixer capture."""
import argparse
import sqlite3
import struct
import wave
from pathlib import Path


def export(capture, output):
    samples = bytearray()
    first = last = expected = None
    with sqlite3.connect(capture.resolve().as_uri() + "?mode=ro", uri=True) as db:
        if db.execute("SELECT count(*),sum(dropped) FROM runs").fetchone() != (1, 0):
            raise ValueError(f"Incomplete recording: {capture}")
        for ordinal, left, right in db.execute(
            "SELECT sample_ordinal,final_l,final_r FROM aica_events WHERE type=8 ORDER BY id"
        ):
            if expected is not None and ordinal != expected:
                raise ValueError(f"Missing mixer samples: {capture}")
            expected = ordinal + 1
            if left or right:
                if first is None:
                    first = len(samples)
                last = len(samples) + 4
            samples.extend(struct.pack("<hh", left, right))
    if first is None or not first or last == len(samples):
        raise ValueError(f"Capture needs silence on both sides of the cue: {capture}")
    with wave.open(str(output), "wb") as wav:
        wav.setparams((2, 2, 44100, 0, "NONE", ""))
        wav.writeframes(memoryview(samples)[first:last])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    for name in ("move", "open", "back", "empty"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    for name in ("move", "open", "back", "empty"):
        export(getattr(args, name), args.output / ("menu-" + name + ".wav"))
