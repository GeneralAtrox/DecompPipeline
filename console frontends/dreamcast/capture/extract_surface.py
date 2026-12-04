"""Export main-menu surfaces from a 1.01d Flycast workbench pvr-draw capture."""
import argparse
import sqlite3
import struct
from pathlib import Path


def export(database, generation, clock_capture, timestamp):
    database.row_factory = sqlite3.Row
    draws = list(database.execute(
        "SELECT * FROM pvr_draw_events WHERE render_gen=? AND type=1 ORDER BY id",
        (generation,)))
    output = bytearray()

    def vertices(draw):
        for row in database.execute(
                "SELECT * FROM pvr_draw_vertices WHERE event_id=? ORDER BY idx", (draw["id"],)):
            x, y, q, u, v = struct.unpack("<5f", struct.pack("<5I", *(
                row[key + "_bits"] for key in ("x", "y", "z", "u", "v"))))
            b, g, r, a = row["base_color"].to_bytes(4, "little")
            yield x, y, q, u, v, (r, g, b, a)

    for i in range(4):
        cx, cy = (261, 485)[i % 2], (223, 388)[i // 2]
        for size in (18, 38):
            face, = (d for d in draws if d["count"] == size and not d["tex_w"]
                     and abs((d["min_x"]+d["max_x"])/2-cx) < 1
                     and abs((d["min_y"]+d["max_y"])/2-cy) < 1)
            for x, y, _, _, _, color in vertices(face):
                output.extend(struct.pack("<2f4B", x, y, *color))
        label, = (d for d in draws if d["tex_h"] == 32 and
                  abs((d["min_x"]+d["max_x"])/2-cx) < 5 and abs(d["min_y"]+15-cy) < 2)
        pixels, = database.execute("SELECT bytes FROM textures WHERE digest=?",
                                   (label["tex_digest"],)).fetchone()
        width = label["tex_w"]
        crop = (width-128)//2
        output.extend(struct.pack("<2f", label["min_x"]+crop, label["min_y"]))
        for y in range(32):
            row = struct.unpack_from("<128H", pixels, 2*(y*width+crop))
            for p in row:
                output.extend(((p & 15)*17, (p >> 12)*17))
    # The BIOS lays out the timestamp in fixed 11-by-16 cells inside its linear texture.
    clock = clock_capture.execute("SELECT bytes FROM textures WHERE width=256 AND height=32 "
                                  "ORDER BY address DESC LIMIT 1").fetchone()[0]
    alphabet = "0123456789/: "
    if len(timestamp) != 16 or set(timestamp) != set(alphabet):
        raise ValueError("The clock capture must contain all ten digits, slash, colon and space")
    atlas = bytearray(64*64)
    for index, char in enumerate(alphabet):
        source_x = 40 + timestamp.index(char)*11
        x, y = (index%4)*16, (index//4)*16
        for line in range(16):
            for col in range(11):
                pixel, = struct.unpack_from("<H", clock, 2*((16+line)*256+source_x+col))
                atlas[(y+line)*64+x+col] = (pixel >> 12)*17
    output.extend(atlas)
    return output


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("capture", type=Path)
    args.add_argument("generation", type=int)
    args.add_argument("output", type=Path)
    args.add_argument("clock_capture", type=Path)
    args.add_argument("timestamp", help="16 characters as displayed, e.g. 07/25/1989 06:34")
    options = args.parse_args()
    with sqlite3.connect(options.capture.resolve().as_uri()+"?mode=ro", uri=True) as db:
        with sqlite3.connect(options.clock_capture.resolve().as_uri()+"?mode=ro", uri=True) as clock:
            options.output.write_bytes(export(db, options.generation, clock, options.timestamp))
