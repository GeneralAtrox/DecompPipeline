"""Validate GPU packs and audit or diff normalized frame captures.

Nearest existing: xb_frame_audit.py - audits Xbox 360-specific logs and capture fields.
"""
import hashlib
import itertools
import json
import math
import re
from collections import defaultdict
from pathlib import Path, PurePosixPath

CONSOLES = ("saturn", "dreamcast", "gamecube", "xbox", "xbox360")
SLUG = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]*")
PNG = re.compile(r"pass_\d+\.png")
HEX = re.compile(r"[0-9a-fA-F]+")
SHA256 = re.compile(r"[0-9a-fA-F]{64}")
IDENTITY = {"n", "k", "pass_id"}
DRAW_KINDS = {"draw", "skip"}


def json_file(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def require(condition, field):
    if not condition:
        raise ValueError(field)


def integer(value, minimum=0):
    return type(value) is int and value >= minimum


def number(value):
    return type(value) is int or (type(value) is float and math.isfinite(value))


def text(value):
    return isinstance(value, str) and bool(value)


def matches(regex, value):
    return isinstance(value, str) and regex.fullmatch(value) is not None


def pack_file(root, name):
    require(text(name) and not re.search(r"[:\\\x00]", name), f"invalid pack path {name!r}")
    relative = PurePosixPath(name)
    require(not relative.is_absolute() and ".." not in relative.parts, f"invalid pack path {name!r}")
    path = (root / relative).resolve()
    require(path.is_relative_to(root) and path.is_file(), f"missing or external pack file {name!r}")
    return path


def load_pack(directory):
    """Validate the manifest and check the stream and every blob against the manifest."""
    root = Path(directory).resolve()
    m = json_file(root / "manifest.json")
    require(isinstance(m, dict), "manifest must be an object")
    require(m.get("format") == "gpu_pack_v1", "manifest.format must be gpu_pack_v1")
    require(m.get("console") in CONSOLES, "manifest.console is unknown")
    require(matches(SLUG, m.get("game")), "manifest.game must be a slug")
    require(text(m.get("scene")), "manifest.scene must be a scene tag")
    for key, minimum in (("frame", 0), ("width", 1), ("height", 1)):
        require(integer(m.get(key), minimum), f"manifest.{key} must be an integer >= {minimum}")
    stream = pack_file(root, m.get("stream"))
    require(isinstance(m.get("blobs"), list), "manifest.blobs must be a list")
    seen = {str(stream).casefold()}
    for i, blob in enumerate(m["blobs"]):
        label = f"manifest.blobs[{i}]"
        require(isinstance(blob, dict), f"{label} must be an object")
        name = blob.get("name")
        require(text(name) and name.startswith("mem/"), f"{label}.name must be under mem/")
        path = pack_file(root, name)
        require(path.is_relative_to(root / "mem") and str(path).casefold() not in seen, f"{label}.name is duplicate or outside mem/")
        seen.add(str(path).casefold())
        require(matches(re.compile(r"0x[0-9a-fA-F]+"), blob.get("addr")), f"{label}.addr must be hex")
        require(integer(blob.get("size")) and path.stat().st_size == blob["size"], f"{label}.size does not match {name}")
        with path.open("rb") as data:
            digest = hashlib.file_digest(data, "sha256").hexdigest()
        require(matches(SHA256, blob.get("sha256")) and digest == blob["sha256"].lower(),
                f"{label}.sha256 does not match {name}")
    return m


def fields(value, rules, path):
    require(isinstance(value, dict), f"{path} must be an object")
    for key, rule in rules.items():
        item = value.get(key)
        field = f"{path}.{key}"
        if isinstance(rule, dict):
            fields(item, rule, field)
        else:
            require(rule(item), f"{field} is missing or invalid")


def vector(length, element):
    return lambda val: isinstance(val, list) and len(val) == length and all(map(element, val))


def positive(value):
    return integer(value, 1)


def boolean(value):
    return type(value) is bool


BLEND = {key: text for key in ("src_rgb", "dst_rgb", "op_rgb", "src_a", "dst_a", "op_a", "logic_op")}
DRAW = {
    "prim": lambda x: text(x) or integer(x), "vtx_count": integer,
    "target": {"w": positive, "h": positive, "fmt": text},
    "viewport": vector(6, number), "scissor": vector(4, number),
    "blend": {**BLEND, "enable": boolean, "write_mask": lambda x: integer(x) and x <= 15},
    "depth": {"enable": boolean, "write": boolean, "func": text, "bias": number},
    "alpha_test": {"enable": boolean, "func": text, "ref": number},
    "cull": lambda x: x in ("none", "front", "back"),
    "prog_hash": lambda x: matches(HEX, x), "textures": lambda x: isinstance(x, list),
    "bbox_px": vector(4, number), "nan_inf": integer,
}
TEXTURE = {"slot": integer, "fmt": text, "w": positive, "h": positive, "mips": positive,
           "wrap": vector(2, text), "filter": text, "sha256": lambda x: matches(SHA256, x)}


def percentage(value):
    return number(value) and 0 <= value <= 100


RECORDS = {
    "clear": {}, "present": {}, "draw": DRAW,
    "skip": {"reason": text, "expected": boolean},
    "copy": {"kind": lambda x: x in ("color", "depth", "xfb", "present"),
             "dst_png": lambda x: matches(PNG, x),
             "stats": {"min": number, "max": number, "mean": number, "pct_zero": percentage,
                       "pct_over_1": percentage, "nan_inf": integer}},
}


def load_frame(path):
    """Load a nonempty normalized frame.jsonl with strictly increasing record numbers."""
    rows = []
    with Path(path).open(encoding="utf-8") as stream:
        for line_no, line in enumerate(stream, 1):
            label = f"{path}:{line_no}"
            try:
                row = json.loads(line)
            except ValueError as exc:
                raise ValueError(f"{label}: {exc}") from exc
            fields(row, {"n": integer, "pass_id": integer, "k": text}, label)
            kind = row["k"]
            require(kind in RECORDS, f"{label}.k is unknown: {kind!r}")
            require(not rows or row["n"] > rows[-1]["n"], f"{label}.n must increase")
            fields(row, RECORDS[kind], label)
            if kind == "draw":
                for i, texture in enumerate(row["textures"]):
                    fields(texture, TEXTURE, f"{label}.textures[{i}]")
                slots = {texture["slot"] for texture in row["textures"]}
                require(len(slots) == len(row["textures"]), f"{label}.textures has duplicate slots")
                x0, y0, x1, y1 = row["bbox_px"]
                require(x0 <= x1 and y0 <= y1, f"{label}.bbox_px is inverted")
            rows.append(row)
    require(rows, f"{path}: no records")
    return rows


def located(rows):
    """Pair each record with its one-based frame and pass draw indices, including skipped draws."""
    counts, last, draw = defaultdict(int), {}, 0
    for row in rows:
        pid = row["pass_id"]
        if row["k"] in DRAW_KINDS:
            draw += 1
            counts[pid] += 1
            last[pid] = draw
        yield row, {"pass_id": pid, "draw_index": last.get(pid), "pass_draw": counts[pid] or None,
                    "record": row["n"]}


def audit(rows):
    findings = []
    for row, at in located(rows):
        kind = row["k"]
        if kind == "skip" and not row["expected"]:
            findings.append(dict(at, field="expected", reason=row["reason"]))
        if kind == "draw" and row["nan_inf"]:
            findings.append(dict(at, field="nan_inf", reason="nonfinite draw data"))
        if kind != "copy":
            continue
        stats = row["stats"]
        if stats["nan_inf"]:
            findings.append(dict(at, field="stats.nan_inf", reason="nonfinite copy data"))
        if row["kind"] in ("depth", "color") and (stats["pct_zero"] == 100 or stats["min"] == stats["max"] == 0):
            findings.append(dict(at, field="stats.pct_zero", reason=f"all-zero {row['kind']} copy"))
        target = row.get("target")
        fmt = str(row.get("fmt") or (target.get("fmt", "") if isinstance(target, dict) else ""))
        if not re.search(r"float|sint|uint|snorm|sfloat|ufloat|\d+f\b", fmt, re.I):
            if stats["pct_over_1"] > 0 or stats["max"] > 1:
                key = "pct_over_1" if stats["pct_over_1"] else "max"
                findings.append(dict(at, field=f"stats.{key}", reason="unclamped UNORM copy"))
    return findings


def difference(a, b, field=""):
    """First exact leaf mismatch, including a missing object field or list member."""
    if isinstance(a, dict) and isinstance(b, dict):
        for key in sorted(a.keys() | b.keys()):
            path = f"{field}.{key}" if field else key
            if key not in a or key not in b:
                return path, a.get(key, "<missing>"), b.get(key, "<missing>")
            if hit := difference(a[key], b[key], path):
                return hit
    elif isinstance(a, list) and isinstance(b, list):
        for i, (left, right) in enumerate(itertools.zip_longest(a, b, fillvalue="<missing>")):
            if i >= min(len(a), len(b)):
                return f"{field}[{i}]", left, right
            if hit := difference(left, right, f"{field}[{i}]"):
                return hit
    elif (type(a) is bool) != (type(b) is bool):
        return field, a, b
    elif isinstance(a, (int, float)) and isinstance(b, (int, float)) and (field.startswith("bbox_px[") or field.startswith("stats.")):
        tol = max(1e-3, 1e-5 * max(abs(float(a)), abs(float(b))))
        if abs(float(a) - float(b)) > tol:
            return field, a, b
    elif a != b:
        return field, a, b
    return None


def diff(reference, candidate):
    """Compare pass/record order and state, omitting only the base's sequence numbers."""
    for left, right in itertools.zip_longest(located(reference), located(candidate)):
        at = (left or right)[1]
        if left is None or right is None:
            return dict(at, field="record", ref=left[0]["k"] if left else None, cand=right[0]["k"] if right else None)
        a, b = left[0], right[0]
        for key in ("pass_id", "k"):
            if a[key] != b[key]:
                return dict(at, field=key, ref=a[key], cand=b[key])
        hit = difference({k: v for k, v in a.items() if k not in IDENTITY},
                         {k: v for k, v in b.items() if k not in IDENTITY})
        if hit:
            return dict(at, field=hit[0], ref=hit[1], cand=hit[2])
    return None
