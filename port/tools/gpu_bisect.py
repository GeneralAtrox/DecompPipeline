"""Localize a replay mismatch and save the images and draw state needed to reproduce it.

Nearest existing: frame_capture_view.py - reads capture records without partial replay or pixel attribution.
"""
import json
import subprocess
import tempfile
from pathlib import Path

import numpy as np
from dpimg import Image

import gpu_compare as pictures
import gpu_schema as schema


def run_replay(exe, pack, out, max_draw=None):
    cmd = [str(exe), "--pack", str(pack), "--out", str(out), "--warp"]
    if max_draw is not None:
        cmd += ["--max-draw", str(max_draw)]
    result = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180)
    if result.returncode:
        raise ValueError(f"replay exit {result.returncode}: {result.stderr.strip() or result.stdout.strip()}")
    summary = schema.json_file(out / "summary.json")
    if not isinstance(summary, dict) or summary.get("truncated"):
        raise ValueError(f"{out / 'summary.json'}: invalid or truncated replay summary")


def partial_search(prefixes, replay, image, low, high):
    """Return the first failed draw, assuming the matched prefixes have persistent divergence.

    Prefixes live in draw_M/ and contain final.png, optionally the pass image and frame.jsonl.
    An incomplete set of snapshots at the tested cutoffs falls back to spatial attribution.
    """
    with tempfile.TemporaryDirectory(prefix="gpu-bisect-") as temp:
        def failed(draw):
            expected = prefixes / f"draw_{draw}"
            if not (expected / "final.png").is_file():
                return None
            out = Path(temp) / f"draw_{draw}"
            out.mkdir()
            replay(out, draw)
            images = (expected / image, out / image)
            if not all(path.is_file() for path in images):
                images = (expected / "final.png", out / "final.png")
            if pictures.compare(*(pictures.load(p) for p in images))["failures"]:
                return True
            if (expected / "frame.jsonl").is_file():
                a, b = (schema.load_frame(p / "frame.jsonl") for p in (expected, out))
                return bool(schema.audit(b) or schema.diff(a, b))
            return False

        if not failed(high):
            return None
        while low < high:
            mid = (low + high) // 2
            mismatched = failed(mid)
            if mismatched is None:
                return None
            if mismatched:
                high = mid
            else:
                low = mid + 1
        return low


def _pair(reference, candidate, image):
    a, b = (pictures.load(p / image) if (p / image).is_file() else None for p in (reference, candidate))
    h = max((p.shape[0] for p in (a, b) if p is not None), default=1)
    w = max((p.shape[1] for p in (a, b) if p is not None), default=1)
    padded = []
    for data in (a, b):
        frame = np.zeros((h, w, 4), dtype=np.uint8)
        if data is not None:
            frame[:data.shape[0], :data.shape[1]] = data
        padded.append(frame)
    return padded, [name for name, data in (("ref", a), ("cand", b)) if data is None]


def _repair(root, manifest, issue, row, pair):
    folder = root / f"{manifest['game']}_f{manifest['frame']}_d{issue['draw_index']}"
    folder.mkdir(parents=True, exist_ok=True)
    (a, b), missing = pair
    crop = pictures.clip_box(row.get("bbox_px", (0, 0, a.shape[1], a.shape[0])), a.shape)
    left, top, right, bottom = crop
    if left == right or top == bottom:
        left, top, right, bottom = crop = (0, 0, a.shape[1], a.shape[0])
    a, b = (frame[top:bottom, left:right] for frame in (a, b))
    Image.fromarray(a).save(folder / "ref_crop.png")
    Image.fromarray(b).save(folder / "cand_crop.png")
    pictures.write_heatmap(folder / "diff_heatmap.png", pictures.errors(a, b))
    data = {"format": "gpu_repair_pack_v1", "console": manifest["console"], "game": manifest["game"],
            "scene": manifest["scene"], "frame": manifest["frame"], "mismatch": issue,
            "crop_px": crop, "images_missing": missing}
    for filename, value in (("manifest.json", data), ("draw.json", row)):
        (folder / filename).write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
    return folder


def localize(args, manifest, reference, candidate, ref_rows, cand_rows, state, images):
    """Pick the earliest failing pass, then use state, partial replay and spatial evidence."""
    order = list(dict.fromkeys(r["pass_id"] for r in (*ref_rows, *cand_rows, *images)))
    failures = [p for p in images if p["failures"]]
    pid = min([p["pass_id"] for p in failures] + ([state["pass_id"]] if state else []), key=order.index)
    condition = state if state and state["pass_id"] == pid else None
    visual = next((p for p in failures if p["pass_id"] == pid), None)
    if not visual:
        visual = next((p for p in images if p["pass_id"] == pid), None)
    image = visual["image"] if visual else "final.png"
    pair = _pair(reference, candidate, image)

    def draw_sites(rows, pass_id):
        return {at["draw_index"]: (row, at) for row, at in schema.located(rows)
                if row["pass_id"] == pass_id and row["k"] in schema.DRAW_KINDS}

    for draw_pass in reversed(order[:order.index(pid) + 1]):
        refs, cands = draw_sites(ref_rows, draw_pass), draw_sites(cand_rows, draw_pass)
        draws = refs or cands
        if draws:
            break
    issue = {"pass_id": pid, "image": image}
    if condition:
        issue.update(condition)
        issue["state_record"] = condition["record"]
        issue["state_draw_index"] = condition["draw_index"]
    if not draws:
        return issue, None
    scores = pictures.attribute(pictures.errors(*pair[0]), draws.values())
    prefixes = args.ref_prefixes or reference / "prefixes"
    exact_state = condition and condition["draw_index"] in draws and (
        condition["record"] == draws[condition["draw_index"]][0]["n"]
        or condition["field"] == "expected")
    draw = condition["draw_index"] if exact_state else None
    method = "state" if draw is not None else None
    if prefixes.is_dir() and min(draws) < (draw or max(draws)):
        limit = draw or max(draws)
        found = partial_search(prefixes, lambda out, cutoff: run_replay(args.replay_exe, args.pack, out, cutoff),
                               image, min(draws), limit)
        if found in draws and (draw is None or found < draw):
            draw, method = found, "prefix"
    if draw is None:
        if scores:
            draw, method = scores[0]["draw_index"], "bbox_overlap"
        else:
            prior = condition["draw_index"] if condition else None
            draw, method = prior if prior in draws else max(draws), "preceding_draw"
    row, at = draws[draw]
    if draw in cands and (not condition or condition["field"] not in {"record", "k", "pass_id"}):
        candidate_row = cands[draw][0]
        row = candidate_row if candidate_row["k"] == "draw" else row
    issue.update(at, pass_id=pid, draw_pass_id=at["pass_id"], attribution=method, bbox_scores=scores[:8])
    folder = _repair(args.repair_dir or candidate / "gpu_repair_pack", manifest, issue, row, pair)
    return issue, folder
