"""Read the rendered and runtime evidence from the Full Auto Gauntlet gate.

Nearest existing: port/tools/frame_capture_view.py displays draw records. This
module checks the race's view transform, menu labels, HUD speed and input logs.
"""
import json
import math
import re
import sys
from pathlib import Path

KIT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(KIT / "port" / "tools"))
from dpimg import Image, compare  # noqa: E402

STOP_AT = 6680
CAPTURES = (6079, 6104, 6129)
MILESTONES = {
    "title": 2955, "storage": 3010, "main menu": 3255,
    "arcade races": 3855, "Gauntlet selection": 4255, "Gauntlet briefing": 5555,
    "live race": 6005,
}

# The bounds at 640x360 cover the named text, leaving most animated backgrounds out.
# Each fingerprint records horizontal grey-level gradients in an 8x16 grid.
LABELS = {
    "title": ((70, 152, 548, 226), 0x6f445a440e540a540a949ad5ba55ba35, 16),
    "storage": ((164, 76, 228, 94), 0x04410b06db16db54db529b5295560404, 16),
    "main menu": ((92, 73, 280, 116), 0x288b0afb0a538a536a718c159590d003, 22),
    "arcade races": ((78, 51, 172, 67), 0x80000448c642ca55ca75a868946ffffe, 16),
    "Gauntlet selection": ((154, 118, 213, 135), 0x29fead9aae2a2a6aaf6aa55084438869, 26),
    "Gauntlet briefing": ((68, 72, 169, 85), 0x000068816ccd145f345b145f0ca328a3, 16),
    "live race": ((38, 32, 75, 41), 0x7331d357d3463563d547d556d553ddb1, 16),
}
# White glyph masks from the M4 idle/driving HUD captures. An unknown or
# ambiguous glyph fails the checkpoint instead of assuming a speed.
SPEED_DIGITS = {
    2: 0x000d8411040100c3e1004010000000,
    3: 0x000984010002038010044110c00000,
    5: 0x001004010066004010044118c00000,
    6: 0x0006c21880000c4208022088600000,
    7: 0x000060100402008040100806000000,
}


def label_error(path, milestone):
    box, expected, _ = LABELS[milestone]
    pixels = Image.open(path).resize((640, 360)).crop(box).convert("L").resize((17, 8)).tobytes()
    bits = 0
    for y in range(8):
        for x in range(16):
            i = y * 17 + x
            bits = (bits << 1) | (pixels[i] > pixels[i + 1])
    return (bits ^ expected).bit_count()


def speed_mph(path):
    screen = Image.open(path).resize((640, 360)).convert("RGB")
    speed = 0
    for x in (548, 558):
        pixels = screen.crop((x, 319, x + 10, 331)).tobytes()
        mask = 0
        for i in range(0, len(pixels), 3):
            mask = (mask << 1) | (min(pixels[i:i + 3]) >= 150)
        scores = sorted(((mask ^ template).bit_count(), digit) for digit, template in SPEED_DIGITS.items())
        error, digit = scores[0]
        if error > 12 or scores[1][0] - error < 4:
            return None
        speed = 10 * speed + digit
    return speed


def heading(run, frame):
    """The chase view's transform, from the main pass's full-width world draw."""
    path = run / "capture" / f"fcap_{frame:05}" / "frame.jsonl"
    with path.open(encoding="utf-8") as rows:
        for line in rows:
            row = json.loads(line)
            if row.get("vs") == "f6c125a3" and row["drawn"] and row["viewport"][2] == 1280:
                view = row["vs_c0_3"]
                if len(view) == 16 and all(math.isfinite(x) for x in view) and (view[11] or view[7]):
                    return math.degrees(math.atan2(view[11], view[7]))
    raise ValueError(f"No valid Gauntlet chase view in {path}")


def turn(start, end):
    return (end - start + 180) % 360 - 180


def assess(out, logs, verdict):
    checks = verdict["checks"]
    runs = verdict["replays"]
    verdict["numbers"].update(runs["drive"])
    for key in ("STOPs", "unconverted shader skips"):
        verdict["numbers"][key] = sum(run[key] for run in runs.values())
    for mode, run in runs.items():
        checks[f"{mode} clean exit"] = {"ok": run["exit code"] == 0 and run["vertical blanks"] == STOP_AT
                                       and run["ended by"] == "--stop-at reached" and run["STOPs"] == 0
                                       and run["unconverted shader skips"] == 0
                                       and "real keyboard and gamepads not read (--headless)" in logs[mode]}
    verdict["paths"]["log"] = str(out / "drive" / "run.log")
    checks["Start reaches storage"] = {
        "ok": all("padlog: 401 wButtons 0010 (vertical blank 3000)" in log for log in logs.values())}
    checks["fresh profile saved"] = {
        "ok": all((out / mode / "save" / "pprofilescript1.txt" / "pprofilescript1.txt").is_file()
                  and re.search(r'content "[^"\n]*pprofilescript1\.txt" as z, flags 2: error 0', log)
                  for mode, log in logs.items())}
    for name, frame in MILESTONES.items():
        errors = {mode: label_error(out / mode / "screens" / f"frame_{frame:05}.bmp", name) for mode in runs}
        tolerance = LABELS[name][2]
        checks[name] = {"ok": max(errors.values()) <= tolerance, "vblank": frame,
                        "fingerprint error": errors, "tolerance": tolerance}

    idle, drive = (out / mode / "shots" for mode in ("idle", "drive"))
    a, b = (speed_mph(d / "shot_06080.bmp") for d in (idle, drive))
    delta = b - a if a is not None and b is not None else None
    checks["throttle"] = {"ok": delta is not None and delta >= 5 and
                          re.search(r"-> XInput left=\(0,0\).*triggers=\(0,255\) \(vertical blank 5975\)",
                                    logs["drive"]) is not None,
                          "vblank": 6080, "idle mph": a, "drive mph": b, "delta mph": delta}
    neutral, left, right = (heading(out / "drive", frame) for frame in CAPTURES)
    left_delta, right_delta = turn(neutral, left), turn(left, right)
    drift = turn(*(heading(out / "idle", frame) for frame in CAPTURES[:2]))
    i, d = (Image.open(folder / "shot_06105.bmp").convert("RGB") for folder in (idle, drive))
    pixels = 100 * compare(i, d, tolerance=8)["differing"] / (i.width * i.height)
    pad = logs["drive"]
    checks["steering"] = {"ok": left_delta >= 1 and right_delta <= -1 and abs(drift) <= 0.5 and pixels >= 10
                          and "-> XInput left=(-32768,0)" in pad and "-> XInput left=(32767,0)" in pad,
                          "left degrees": round(left_delta, 3), "right degrees": round(right_delta, 3),
                          "idle degrees": round(drift, 3), "pixels changed percent": round(pixels, 2)}
    failures = [name for name, result in checks.items() if not result["ok"]]
    if failures:
        verdict["message"] = "Gauntlet checks failed: " + ", ".join(failures)
        return
    verdict.update(status="ok", result="PASS",
                   message=f"Reached controllable Gauntlet gameplay. {a} to {b} mph with throttle, "
                           f"{left_delta:.2f}° left and {abs(right_delta):.2f}° right, "
                           f"{pixels:.2f}% pixel change, zero STOPs or unconverted shader skips.")
