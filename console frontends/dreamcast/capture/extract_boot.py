"""Export the 1.01d no-disc startup jingle from a Flycast AICA mixer capture."""
import argparse
import sqlite3
import struct
import wave
from pathlib import Path


def export(db, directory):
    if db.execute("SELECT count(*),sum(dropped) FROM runs").fetchone() != (1, 0):
        raise ValueError("Use one complete recording without dropped events")

    # The change in scanout height marks the handoff to the menu on the audio clock.
    active = False
    for tick, width, height in db.execute(
            "SELECT tick,fb_w,fb_h FROM pvr_present_events WHERE fb_w>0 ORDER BY id"):
        if active and height != 476:
            break
        if width == 640 and height == 476:
            active = True
    else:
        raise ValueError("Capture must include the video reset after the logo fades")

    samples = db.execute("SELECT tick,sample_ordinal,final_l,final_r FROM aica_events "
                         "WHERE type=8 AND tick<? ORDER BY id", (tick,))
    audio = bytearray()
    expected = None
    last_sound = 0
    for sample_tick, ordinal, left, right in samples:
        if expected is None:
            audio = bytearray(round(sample_tick * 44100 / 200000000) * 4)
        elif ordinal != expected:
            raise ValueError("Gap in mixer recording")
        audio.extend(struct.pack("<hh", left, right))
        if left or right:
            last_sound = len(audio)
        expected = ordinal + 1
    if not last_sound:
        raise ValueError("Capture contains no startup sound")

    directory.mkdir(parents=True, exist_ok=True)
    with wave.open(str(directory / "startup.wav"), "wb") as stream:
        stream.setparams((2, 2, 44100, 0, "NONE", ""))
        stream.writeframes(memoryview(audio)[:last_sound])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    with sqlite3.connect(args.capture.resolve().as_uri()+"?mode=ro", uri=True) as database:
        export(database, args.directory)
