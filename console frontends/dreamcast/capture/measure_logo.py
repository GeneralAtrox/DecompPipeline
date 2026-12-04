"""Measure vector contours, letter transforms and dot motion from a Flycast 1.01d boot scanout."""

import argparse
import sqlite3
from pathlib import Path

import cv2
import numpy as np


def scanouts(db):
    if db.execute("SELECT count(*),sum(dropped) FROM runs").fetchone() != (1, 0):
        raise ValueError("Use one complete boot capture without dropped events")
    frames = db.execute("SELECT tick,fb_w,fb_h,bytes FROM pvr_present_events WHERE fb_w>0 ORDER BY id")
    times, red, letters, fade = [], [], [], []
    for tick, width, height, data in frames:
        ms = round(tick / 200000)
        if (width, height) != (640, 476):
            if times:
                return np.array(times), red, np.array(letters), np.array(fade), ms
            continue
        pixels = np.frombuffer(data, "<u2").reshape(height, width)
        # Red minus green isolates the orange dot even when it crosses the black letters.
        r = ((pixels >> 11) * 8).astype(np.int16)
        g = ((pixels >> 5 & 63) * 4).astype(np.int16)
        times.append(ms)
        red.append(np.maximum(0, r - g).astype(np.uint8))
        letters.append(r[230:355, 170:470].astype(np.uint8))
        fade.append(g[312:340, 175:180].mean())
    raise ValueError("The capture must include the video reset after the startup")


def contours(alpha, x, y):
    # Interpolate half coverage before simplifying; outlines include the counters of the letters.
    scale = 4
    smooth = cv2.resize(np.pad(alpha, 2), None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    outlines, _ = cv2.findContours((smooth > 0.43).astype("B"), cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    result = []
    for outline in outlines:
        if cv2.contourArea(outline) < 4:
            continue
        poly = cv2.approxPolyDP(outline, 1.6, True).reshape(-1, 2)
        if len(poly) >= 3:
            result.append((poly + 0.5) / scale + [x - 2, y - 2])
    return result


def track_dot(red, times, settled, reveal):
    # Fit the spot where the settled ribbon is absent so it remains visible to the tracker
    # as it paints. Estimate position below one pixel from the correlation maximum.
    yy, xx = np.mgrid[-15:16, -15:16]
    radius = np.hypot(xx, yy)
    before = red[np.searchsorted(times, 3000)].astype("f")
    ys, xs = np.nonzero(before > 50)
    x, y = np.average(xs, weights=before[ys, xs]), np.average(ys, weights=before[ys, xs])
    patch = before[round(y) - 15 : round(y) + 16, round(x) - 15 : round(x) + 16]
    dist = np.hypot(xx + round(x) - x, yy + round(y) - y)
    profile = np.array([np.median(patch[np.abs(dist - k) < 0.65]) for k in range(16)])
    profile = np.minimum.accumulate(profile) / profile[0]
    kernel = np.interp(radius, np.arange(16), profile).astype("f")
    pos, strength = [], []
    for ms, image in zip(times, red):
        if ms > reveal[1] + 40:
            break
        valid = np.ones_like(image) if ms < reveal[0] else (settled < 10).astype("B")
        ys, xs = np.nonzero((image * valid) > 8)
        if len(xs) < 3:
            pos.append((0.0, 0.0))
            strength.append(0.0)
            continue
        x0, x1 = max(0, xs.min() - 18), min(640, xs.max() + 19)
        y0, y1 = max(0, ys.min() - 18), min(476, ys.max() + 19)
        weight = np.pad(valid[y0:y1, x0:x1].astype("f"), 15)
        values = np.pad(image[y0:y1, x0:x1].astype("f"), 15)
        dot = cv2.matchTemplate(values * weight, kernel, cv2.TM_CCORR)
        energy = cv2.matchTemplate(weight, kernel * kernel, cv2.TM_CCORR)
        score = dot * dot / np.maximum(30, energy)
        _, _, _, (cx, cy) = cv2.minMaxLoc(score)

        def offset(line, k):
            if not 0 < k < len(line) - 1:
                return 0.0
            a, b, c = line[k - 1 : k + 2]
            return 0.5 * (c - a) / max(0.01, 2 * b - a - c)

        pos.append((x0 + cx + offset(score[cy], cx) + 0.5, y0 + cy + offset(score[:, cx], cy) + 0.5))
        strength.append(dot[cy, cx] / max(1, energy[cy, cx]))
    strength = np.array(strength)
    full = np.median(strength[(times[: len(strength)] > 2000) & (times[: len(strength)] < 5000)])
    active = np.flatnonzero(strength > 3)
    i, j = active[0], active[-1]
    # The spot reaches the measured end of the ribbon as it disappears.
    pos = np.array(pos)
    pos[i - 1] = 2 * pos[i] - pos[i + 1]
    # Endpoint of the outer cap in the settled reference, in pixel-centre coordinates.
    pos[j + 1] = [394.5, 212.5]
    return (times[i - 1 : j + 2], np.column_stack((pos, np.clip(strength / full, 0, 1)))[i - 1 : j + 2], profile)


def simplify(times, values, tolerances):
    """Drop keys when linear interpolation stays within each channel's error budget."""
    keep = {0, len(times) - 1}

    def split(a, b):
        if b <= a + 1:
            return
        f = (times[a + 1 : b] - times[a])[:, None] / (times[b] - times[a])
        error = np.max(abs(values[a + 1 : b] - (values[a] + f * (values[b] - values[a]))) / tolerances, axis=1)
        i = int(error.argmax())
        if error[i] > 1:
            k = a + 1 + i
            keep.add(k)
            split(a, k)
            split(k, b)

    split(0, len(times) - 1)
    return np.array(sorted(keep))


def letter_tracks(times, images):
    # Restrict observations to the columns between adjacent glyphs. Four vertical
    # profiles distinguish a counter or crossbar from a simple change in height.
    alpha = np.clip(1 - images.astype("f") / 192, 0, 1)
    ref = alpha[np.searchsorted(times, 8000)].copy()
    ref[:68] = 0
    _, labels, stats, _ = cv2.connectedComponentsWithStats((ref > 0.5).astype("B"))
    ids = sorted(range(1, len(stats)), key=lambda n: stats[n, 0])
    if len(ids) != 11:
        raise ValueError("Expected the settled Dreamcast wordmark and trademark in the original 1.01d boot")
    groups = []
    tracks = []
    for k, n in enumerate(ids):
        x, y, w, h, _ = stats[n]
        xmin = max(0, x - 1)
        xmax = min(ref.shape[1], x + w + 1)
        ymin = y - 1
        ymax = y + h + 1
        mask = labels[ymin:ymax, xmin:xmax] == n
        own = cv2.dilate(mask.astype("B"), np.ones((3, 3), "B")).astype(bool)
        groups.append(contours(ref[ymin:ymax, xmin:xmax] * own, 170 + xmin, 230 + ymin))
        left = max(x, stats[ids[k - 1], 0] + stats[ids[k - 1], 2] if k else x)
        right = min(x + w, stats[ids[k + 1], 0] if k + 1 < len(ids) else x + w)
        bands = np.array_split(np.arange(left, right), min(4, right - left))
        profiles = np.stack([alpha[:, :, idx].mean(axis=2) for idx in bands], axis=2)
        samples = profiles[np.searchsorted(times, 8000), y : y + h]
        # Test vertical scale and translation against the visible portion above the BIOS clip line.
        frame = np.arange(124)  # rows 230 through 353
        grid = np.arange(0, 125)
        heights = np.unique(np.r_[np.arange(max(2, int(0.65 * h)), 2 * h + 3), h])
        fits = []
        for height in heights:
            row = (frame[None, :] + 0.5 - grid[:, None]) * h / height - 0.5
            fits.append(
                np.stack([np.interp(row, np.arange(-1, h + 1), np.pad(ch, (1, 1))) for ch in samples.T], axis=2)
            )
        fits = np.asarray(fits, dtype="f").reshape(-1, len(frame) * len(bands))
        cur = profiles[:, :124].reshape(len(times), -1)
        frames = np.flatnonzero((times < 5600) & (cur.max(axis=1) > 0.2))
        first, last = frames[0], np.searchsorted(times, 5400)
        energy = np.sum(fits * fits, axis=1)
        cost = energy[:, None] - 2 * (fits @ cur[first : last + 1].T)
        best = cost.argmin(axis=0)
        tops = grid[best % len(grid)] + 230
        sizes = heights[best // len(grid)]
        # Settled data is exact by construction. Hidden height has no visible effect.
        near = (abs(tops - y - 230) <= 1) & (abs(sizes - h) <= 1)
        for i in range(len(near) - 1, -1, -1):
            if not near[i]:
                break
            tops[i] = y + 230
            sizes[i] = h
        moved = np.flatnonzero((tops != y + 230) | (sizes != h))
        end = min(len(tops) - 1, (moved[-1] + 1) if len(moved) else 0)
        values = np.column_stack((np.r_[354, tops[: end + 1]], np.r_[sizes[0], sizes[: end + 1]]))
        t = times[first - 1 : first + end + 1]
        keep = simplify(t, values, [0.4, 0.6])
        tracks.append((y + 230, h, np.column_stack((t[keep], values[keep]))))
    return groups, tracks


def generate(db):
    ms, red, letters, fade, end = scanouts(db)
    ref = red[np.searchsorted(ms, 8000)]
    # The first permanent ink is at the inner cap. The trail is complete when all its
    # settled pixels are present and the writing spot has disappeared.
    solid = np.array([(a > 130).sum() for a in red])
    start = np.flatnonzero((ms > 5900) & (solid > 50))[0]
    complete = np.flatnonzero((ms > ms[start]) & (solid >= 0.999 * solid[np.searchsorted(ms, 8000)]))[0]
    reveal = (ms[start], ms[complete])
    t, points, profile = track_dot(red, ms, ref, reveal)
    shapes, tracks = letter_tracks(ms, letters)
    swirl = contours(np.clip(ref[120:300, 220:410].astype("f") / 136, 0, 1), 220, 120)
    rest = fade[np.searchsorted(ms, 8000)]
    fades = np.clip((fade - rest) / (192 - rest), 0, 1)
    first = np.flatnonzero((ms > 9000) & (fades > 0.025))[0] - 1
    last = np.flatnonzero((ms > ms[first]) & (fades > 0.995))[0]
    out = [
        "// Generated by capture/measure_logo.py from the 1.01d BIOS scanout. Coordinates use eighths of a pixel."
    ]
    out.append(f"constexpr int paperMs={ms[0]}, writeMs={reveal[0]}, writtenMs={reveal[1]}, endMs={end};")

    def array(ctype, name, rows):
        vals = [("{" + ",".join(map(str, map(int, row))) + "}") for row in rows]
        qualifier = "const" if ctype == "Vertex" else "constexpr"
        out.append(f"{qualifier} {ctype} {name}[] = {{")
        out.extend("    " + ", ".join(vals[i : i + 6]) + "," for i in range(0, len(vals), 6))
        out.append("};")

    def shape(name, polys):
        array("Vertex", name, [np.rint(p * 8) for poly in polys for p in poly])
        out.append("constexpr int " + name + "Counts[] = {" + ", ".join(str(len(poly)) for poly in polys) + "};")

    shape("ribbon", swirl)
    for i, (group, (_, _, keys)) in enumerate(zip(shapes, tracks)):
        shape("letter" + str(i), group)
        array("Pose", "pose" + str(i), keys)
    out.append("const Letter letters[] = {")
    out.extend(
        f"    {{outline(letter{i},letter{i}Counts),pose{i},std::size(pose{i}),{y},{h}}},"
        for i, (y, h, _) in enumerate(tracks)
    )
    out.append("};")
    keep = simplify(t, points, [0.35, 0.35, 0.035])
    # Preserve both boundaries even if they happen to lie in a straight part of the dot path.
    keep = np.unique(np.r_[keep, np.searchsorted(t, reveal)])
    array(
        "Dot",
        "dotTrack",
        np.column_stack((t[keep], np.rint(points[keep, :2] * 8), np.rint(points[keep, 2] * 255))),
    )
    out.append("constexpr float spotProfile[] = {" + ", ".join(f"{x:.4f}f" for x in profile) + "};")
    t = ms[first : last + 1]
    vals = fades[first : last + 1, None]
    keep = simplify(t, vals, [0.009])
    array("Fade", "fadeTrack", np.column_stack((t[keep], np.rint(vals[keep] * 255))))
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    with sqlite3.connect(args.capture.resolve().as_uri() + "?mode=ro", uri=True) as db:
        args.output.write_bytes(generate(db).encode("ascii"))
