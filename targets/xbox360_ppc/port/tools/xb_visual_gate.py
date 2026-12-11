"""Compare Xbox 360 captures with aligned reference PNGs, individually or by filename in two directories.

Nearest existing: port/tools/frames.py - compares single frames without sky-seam or stale-frame checks.

Pass two PNGs, or pass two directories containing the same PNG names in capture order.
--sky-region selects the sky rectangle as left, top, right, bottom fractions of the frame.
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np

KIT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(KIT / "port" / "tools"))
import frames  # noqa: E402

DEFAULT_SKY = (0.0, 0.0, 1.0, 0.35)
MIN_NON_BLACK = 0.01
MAX_NON_BLACK_LOSS = 0.08
MAX_HISTOGRAM_DISTANCE = 0.04
MIN_SSIM = 0.94
MAX_REGION_DIFF = 0.25
MAX_SKY_SEAM = 7.0


def non_black(rgb):
    return float((rgb @ [0.299, 0.587, 0.114] > 8).mean())


def histogram_distance(reference, capture):
    """Largest normalized earth mover distance among the three channel histograms."""
    a, b = reference.reshape(-1, 3), capture.reshape(-1, 3)
    distances = []
    for channel in range(3):
        counts = np.bincount(a[:, channel], minlength=256) - np.bincount(b[:, channel], minlength=256)
        distances.append(float(np.abs(counts.cumsum()).sum() / (255 * len(a))))
    return max(distances)


def worst_region(changed):
    """Largest fraction of changed pixels in any cell of a 4-by-4 image grid."""
    return max(float(region.mean()) for row in np.array_split(changed, 4) for region in np.array_split(row, 4, axis=1))


def sky_seam(delta, sky_region):
    """Largest coherent horizontal or vertical RGB step in the capture minus the reference."""
    h, w = delta.shape[:2]
    left, top, right, bottom = sky_region
    sky = delta[int(top * h):int(np.ceil(bottom * h)), int(left * w):int(np.ceil(right * w))]
    # A step across a sky band affects most of the scanline. Median gradients
    # suppress isolated edges, while the reference subtracts its own horizon.
    steps = (np.median(np.diff(sky, axis=axis), axis=1 - axis) for axis in (0, 1) if sky.shape[axis] >= 2)
    return max((float(np.abs(step).max()) for step in steps), default=0.0)


def compare(reference, capture, sky_region=DEFAULT_SKY):
    """Return picture metrics and the failed checks for one pair of RGB arrays."""
    if reference.shape != capture.shape:
        return {"failures": ["frame size"]}
    if min(reference.shape[:2]) < frames.BLOCK:
        return {"failures": ["frame too small"]}
    delta = capture.astype(np.int16) - reference.astype(np.int16)
    coverage = non_black(capture)
    loss = non_black(reference) - coverage
    changed = np.abs(delta).max(axis=2) > frames.CHANGED_LEVEL
    histogram = histogram_distance(reference, capture)
    similarity = frames.ssim(reference, capture)
    region = worst_region(changed)
    seam = sky_seam(delta, sky_region)
    checks = {
        "non-black luma": coverage >= MIN_NON_BLACK and loss <= MAX_NON_BLACK_LOSS,
        "colour histogram": histogram <= MAX_HISTOGRAM_DISTANCE,
        "SSIM": similarity >= MIN_SSIM,
        "region difference": region <= MAX_REGION_DIFF,
        "sky seam": seam <= MAX_SKY_SEAM,
    }
    return {"non_black": coverage, "non_black_loss": loss, "histogram_distance": histogram, "ssim": similarity,
            "worst_region_difference": region, "sky_seam_step": seam,
            "failures": [name for name, passed in checks.items() if not passed]}


def compare_sequence(pairs, sky_region=DEFAULT_SKY):
    """Check the PNG pairs in temporal order, including motion between adjacent references."""
    previous_reference = previous_capture = None
    for reference_path, capture_path in pairs:
        reference, capture = frames.load(reference_path), frames.load(capture_path)
        result = compare(reference, capture, sky_region)
        if (previous_reference is not None and reference.shape == previous_reference.shape
                and np.array_equal(capture, previous_capture)
                and np.any(np.abs(reference - previous_reference) > frames.CHANGED_LEVEL)):
            result["failures"].append("stale duplicate frame")
        yield {"reference": str(reference_path), "capture": str(capture_path), **result}
        previous_reference, previous_capture = reference, capture


def png_pairs(reference, capture):
    if reference.is_dir() and capture.is_dir():
        names = {p.name for p in reference.iterdir() if p.is_file() and p.suffix.lower() == ".png"}
        actual = {p.name for p in capture.iterdir() if p.is_file() and p.suffix.lower() == ".png"}
        if not names or names != actual:
            raise ValueError(f"Expected matching PNG names. Missing {sorted(names - actual)}, extra {sorted(actual - names)}")
        return [(reference / name, capture / name) for name in sorted(names)]
    if all(p.is_file() and p.suffix.lower() == ".png" for p in (reference, capture)):
        return [(reference, capture)]
    raise ValueError("Expected two PNG files or two directories of PNGs")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path)
    parser.add_argument("capture", type=Path)
    parser.add_argument("--sky-region", nargs=4, type=float, default=DEFAULT_SKY,
                        metavar=("LEFT", "TOP", "RIGHT", "BOTTOM"))
    args = parser.parse_args(argv)
    left, top, right, bottom = args.sky_region
    if not (0 <= left < right <= 1 and 0 <= top < bottom <= 1):
        parser.error("--sky-region must be a nonempty rectangle within the frame")
    try:
        results = list(compare_sequence(png_pairs(args.reference, args.capture), args.sky_region))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    passed = all(not frame["failures"] for frame in results)
    print(json.dumps({"result": "PASS" if passed else "FAIL", "frames": results}, indent=2))
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
