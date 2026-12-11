"""Compare pass images, measure visual drift and attribute the error to draw bounds.

Nearest existing: xb_visual_gate.py - RGB-only visual checks with an Xbox 360 sky region.
"""
from math import ceil, floor
from pathlib import Path

import numpy as np

import frames
from dpimg import Image
from gpu_schema import PNG

LIMITS = {"ssim": 0.99, "histogram_emd": 0.02, "max_tile_error": 0.03,
          "alpha_coverage_loss": 0.01, "alpha_coverage_gain": 0.01,
          "luma_coverage_loss": 0.01, "uv_border_step": 6.0, "uv_seam_step": 6.0,
          "max_interior_cluster_px": 12}
LUMA = np.array([0.299, 0.587, 0.114])


def load(path):
    return np.asarray(Image.open(path), dtype=np.uint8)


def histogram_emd(a, b):
    """Worst normalized earth mover distance among the RGB histograms."""
    a, b = a.reshape(-1, 4), b.reshape(-1, 4)
    distances = []
    for channel in range(3):
        delta = np.bincount(a[:, channel], minlength=256) - np.bincount(b[:, channel], minlength=256)
        distances.append(float(np.abs(delta.cumsum()).sum() / (255 * len(a))))
    return max(distances)


def tile_error(error):
    """Worst mean maximum-channel error in a cell of a 16-by-16 grid."""
    h, w = error.shape
    return max(float(cell.mean()) for row in np.array_split(error, min(h, 16))
               for cell in np.array_split(row, min(w, 16), axis=1)) / 255


def coverage(a, b):
    """Fraction of the image that loses luma or gains/loses alpha coverage."""
    a_alpha, b_alpha = a[..., 3] > 8, b[..., 3] > 8
    a_luma, b_luma = a[..., :3] @ LUMA > 8, b[..., :3] @ LUMA > 8
    return (float((a_alpha & ~b_alpha).mean()), float((~a_alpha & b_alpha).mean()),
            float((a_luma & ~b_luma).mean()))


def uv_steps(delta):
    """Measure sustained error at the image border and at axis-aligned seams."""
    border, seams = [], []
    for edges in (delta, delta.swapaxes(0, 1)):
        if len(edges) > 1:
            gradients = np.diff(edges, axis=0)
            step = np.median(gradients, axis=1)
            seams.append(float(np.abs(step).max()))
            border.extend(float(np.abs(edge).mean(axis=0).max()) for edge in (gradients[0], gradients[-1]))
    return max(border, default=0.0), max(seams, default=0.0)


def interior_cluster(reference, error):
    """Largest 4-connected pixel error outside the dilated reference edges."""
    if not (error > 12).any():
        return 0
    rgba = reference.astype(np.int16)
    edges = np.zeros(error.shape, dtype=bool)
    for pixels, mask in ((rgba, edges), (rgba.swapaxes(0, 1), edges.T)):
        step = (np.abs(np.diff(pixels, axis=0)) > 24).any(axis=2)
        mask[:-1] |= step
        mask[1:] |= step
    padded = np.pad(edges, 1)
    h, w = error.shape
    interior = error > 12
    for y in range(3):
        for x in range(3):
            interior &= ~padded[y:y + h, x:x + w]

    # A false border prevents a flat-index neighbor from wrapping to another row.
    bad = set(np.flatnonzero(np.pad(interior, 1)).tolist())
    stride = w + 2
    largest = 0
    while bad:
        stack = [bad.pop()]
        size = 0
        while stack:
            pixel = stack.pop()
            size += 1
            for neighbor in (pixel - stride, pixel + stride, pixel - 1, pixel + 1):
                if neighbor in bad:
                    bad.remove(neighbor)
                    stack.append(neighbor)
        largest = max(largest, size)
    return largest


def compare(a, b, *, exact=False):
    if a.shape != b.shape:
        return {"failures": ["dimensions"], "ref_size": list(a.shape), "cand_size": list(b.shape)}
    if np.array_equal(a, b):
        return dict.fromkeys(LIMITS, 0.0) | {"ssim": 1.0, "failures": [], "max_delta": 0, "max_interior_cluster_px": 0}
    delta = b.astype(np.int16) - a
    error = np.abs(delta).max(axis=2)
    loss_alpha, gain_alpha, loss_luma = coverage(a, b)
    border, seam = uv_steps(delta)
    # Include the last rows and columns in the repository's fixed 8-by-8 SSIM windows.
    pad = [(0, -n % frames.BLOCK) for n in a.shape[:2]] + [(0, 0)]
    similarity = frames.ssim(np.pad(a, pad, mode="edge"), np.pad(b, pad, mode="edge"))
    scores = {"ssim": similarity, "histogram_emd": histogram_emd(a, b),
              "max_tile_error": tile_error(error), "alpha_coverage_loss": loss_alpha,
              "alpha_coverage_gain": gain_alpha, "luma_coverage_loss": loss_luma,
              "uv_border_step": border, "uv_seam_step": seam, "max_delta": int(error.max()),
              "max_interior_cluster_px": interior_cluster(a, error)}
    scores["failures"] = [key for key, limit in LIMITS.items()
                          if key not in {"ssim", "max_interior_cluster_px"} and scores[key] > limit]
    if similarity < LIMITS["ssim"]:
        scores["failures"].insert(0, "ssim")
    if scores["max_interior_cluster_px"] >= LIMITS["max_interior_cluster_px"]:
        scores["failures"].append("interior_cluster")
    if exact:
        scores["failures"].insert(0, "pixels")
    return scores


def pass_images(directory, rows):
    """Map required images to passes in capture order, including any unlisted pass dump."""
    directory = Path(directory)
    names = {r["dst_png"]: r["pass_id"] for r in rows if r["k"] == "copy"}
    for path in sorted(directory.glob("pass_*.png"), key=lambda p: p.name):
        if PNG.fullmatch(path.name):
            names.setdefault(path.name, int(path.stem.partition("_")[2]))
    names["final.png"] = next((r["pass_id"] for r in reversed(rows) if r["k"] == "present"), rows[-1]["pass_id"])
    return names


def compare_sequence(reference, candidate, ref_rows, cand_rows):
    ref, cand = pass_images(reference, ref_rows), pass_images(candidate, cand_rows)
    names = list(dict.fromkeys((*ref, *cand)))
    names.remove("final.png")
    common = ref.keys() & cand.keys()
    order = dict(zip((name for name in ref if name in common), (name for name in cand if name in common)))
    for name in [*names, "final.png"]:
        a, b = Path(reference) / name, Path(candidate) / name
        missing = [side for side, path in (("ref", a), ("cand", b)) if not path.is_file()]
        if missing:
            metrics = {"failures": ["missing image"], "missing": missing}
        else:
            metrics = compare(load(a), load(b))
        if name in ref and name in cand and ref[name] != cand[name]:
            metrics["failures"].append("image pass_id")
        if order.get(name, name) != name:
            metrics["failures"].append("image order")
        yield {"image": name, "pass_id": ref.get(name, cand.get(name)), **metrics}


def errors(a, b):
    return np.abs(a.astype(np.int16) - b).max(axis=2)


def clip_box(box, shape):
    h, w = shape[:2]
    left, top, right, bottom = box
    return (max(0, min(w, floor(left))), max(0, min(h, floor(top))),
            max(0, min(w, ceil(right))), max(0, min(h, ceil(bottom))))


def attribute(error, draws):
    """Rank draws by IoU with changed pixels, then covered error and draw order."""
    changed = error > frames.CHANGED_LEVEL
    if not changed.any():
        changed = error > 0
    count = int(changed.sum())
    scores = []
    for row, at in draws:
        if row["k"] != "draw":
            continue
        left, top, right, bottom = clip_box(row["bbox_px"], error.shape)
        overlap = int(changed[top:bottom, left:right].sum())
        area = (right - left) * (bottom - top)
        if overlap:
            scores.append(dict(at, bbox_px=[left, top, right, bottom],
                               iou=overlap / (area + count - overlap), covered=overlap / count))
    return sorted(scores, key=lambda x: (-x["iou"], -x["covered"], x["draw_index"]))


def write_heatmap(path, error):
    """Write per-pixel max RGBA error as a black-to-yellow heatmap."""
    amplified = np.clip(error.astype(np.int16) * 4, 0, 255).astype(np.uint8)
    rgb = np.stack((amplified, amplified // 2, np.zeros_like(amplified)), axis=-1)
    Image.fromarray(rgb).save(path)
