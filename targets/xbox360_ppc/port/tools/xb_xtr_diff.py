"""Compare one XeniaRedux .xtr frame with an untiled port frame.jsonl.

Nearest existing: th_dl.py - compares CPU call logs only, not GPU
register/draw state

Passes are consecutive draws to the same attachments, separated by resolves.
The trace supplies target pitch and observed viewport and clipping extents.
Missing capture fields are reported as unavailable. Exit 0 for agreement on
observed fields, 1 for differences, or 2 for an input error.
"""

import argparse
import json
from itertools import zip_longest
from pathlib import Path

from xb_xtr_trace import DEPTH_SLOT, blend_state, depth_states, read_xtr, texture_fields

# Indexed by the guest fetch format, using the port capture's texture names.
FORMATS = (
    "1_REVERSE 1 8 1_5_5_5 5_6_5 6_5_5_5 8_8_8_8 2_10_10_10 8_A 8_B 8_8 Cr_Y1_Cb_Y0 Y1_Cr_Y0_Cb "
    "13 8_8_8_8_A 4_4_4_4 10_11_11 11_11_10 DXT1 DXT2_3 DXT4_5 21 24_8 24_8_FLOAT 16 16_16 "
    "16_16_16_16 16_EXPAND 16_16_EXPAND 16_16_16_16_EXPAND 16_FLOAT 16_16_FLOAT 16_16_16_16_FLOAT 32 "
    "32_32 32_32_32_32 32_FLOAT 32_32_FLOAT 32_32_32_32_FLOAT 32_AS_8 32_AS_8_8 16_MPEG 16_16_MPEG "
    "8_INTERLACED 32_AS_8_INTERLACED 32_AS_8_8_INTERLACED 16_INTERLACED 16_MPEG_INTERLACED 16_16_MPEG_INTERLACED "
    "DXN 8_8_8_8_AS_16_16_16_16 DXT1_AS_16_16_16_16 DXT2_3_AS_16_16_16_16 DXT4_5_AS_16_16_16_16 "
    "2_10_10_10_AS_16_16_16_16 10_11_11_AS_16_16_16_16 11_11_10_AS_16_16_16_16 32_32_32_FLOAT DXT3A DXT5A CTX1 "
    "DXT3A_AS_1_1_1_1 8_8_8_8_GAMMA 2_10_10_10_FLOAT"
).split()
FORMAT_IDS = {name: i for i, name in enumerate(FORMATS)}
ATTACHMENTS = ("rt0", "rt1", "rt2", "rt3", "depth")


def number(value):
    return int(value, 16) if isinstance(value, str) else value


def nullable_fmt(value):
    return None if value in (None, -1, "?") else value


def texture_format(value):
    value = nullable_fmt(value)
    if isinstance(value, str):
        # The port appends a storage suffix to these two format names.
        for name in FORMATS[62:]:
            if value.startswith(name + "_"):
                return FORMAT_IDS[name]
    return FORMAT_IDS.get(value, value)


def signature(draw):
    # Tile clipping and attachment addresses can legitimately change. Compare
    # submitted geometry and the available draw state and texture descriptors.
    state = draw["state"]
    pipeline = tuple(state[key] for key in ("blend", "z", "stencil", "cull"))
    textures = {i: {k: v for k, v in t.items() if k != "address"} for i, t in draw["textures"].items()}
    formats = {slot: target[1] for slot, target in draw["targets"].items()}
    return draw["args"], pipeline, textures, draw["written"], formats


def collapse_tiles(events):
    kept, groups, bins = [], [], {}

    def finish():
        if not bins:
            return
        first = bins.get(0, [])
        checks = []
        for bit, draws in bins.items():
            if bit == 0:
                continue
            mismatch = next((i for i, (a, b) in enumerate(zip(first, draws))
                             if signature(a) != signature(b) or any(
                                 x != y for x, y in zip(a["state"]["ucode_hash"].values(),
                                                        b["state"]["ucode_hash"].values())
                                 if x is not None and y is not None)), None)
            if mismatch is None and len(first) != len(draws):
                mismatch = min(len(first), len(draws))
            if mismatch is None:
                for a, b in zip(first, draws):
                    x, y = a["state"]["scissor"], b["state"]["scissor"]
                    a["state"]["scissor"] = tuple(op(i, j) for op, i, j in zip((min, min, max, max), x, y))
            checks.append({"bit": bit, "draws": len(draws), "first_difference": mismatch})
        if first or checks:
            groups.append({"tile_zero_draws": len(first), "has_tile_zero": 0 in bins, "later_bins": checks})
        bins.clear()

    for event in events:
        kind, bit = event["kind"], event.get("tile")
        if bit == 0 and any(b != 0 for b in bins):
            finish()
        if kind == "swap" or kind == "bin" and bit is None:
            finish()
        if bit is not None:
            draws = bins.setdefault(bit, [])
            if kind == "draw":
                event = {**event, "state": event["state"].copy()}
                draws.append(event)
        if kind != "bin" and bit in (None, 0):
            kept.append(event)
    finish()
    return kept, groups


def surface(width=None, height=None, format_id=None):
    return {"width": width or None, "height": height or None, "format": nullable_fmt(format_id)}


class PassTable:
    def __init__(self):
        self.passes = []
        self.targets = None
        self.writers = {}

    def draw(self, bindings, draw, written):
        identities = {slot: key for slot, (key, _) in bindings.items()}
        if self.targets != identities:
            self.targets = identities
            self.passes.append({"targets": {}, "draws": []})
        index = len(self.passes) - 1
        current = self.passes[index]
        for slot, (key, surf) in bindings.items():
            if key is not None and slot in written:
                self.writers[key] = index
            prior = current["targets"].get(slot)
            if surf and surf["bound"] and prior and prior["bound"]:
                for dim in ("width", "height"):
                    surf[dim] = max(surf[dim] or 0, prior[dim] or 0) or None
            current["targets"][slot] = surf
        current["draws"].append(draw)

    def resolve(self, source):
        self.targets = None
        return self.writers.get(source)


def xtr_passes(events):
    table, resolved = PassTable(), {}
    for event in events:
        if event["kind"] == "resolve":
            if event["dest"] is not None:
                resolved[event["dest"]] = table.resolve(event["source"])
        elif event["kind"] == "draw":
            state = event["state"].copy()
            rect = state["scissor"]
            tile = event["tile"] is not None
            vw, vh = event["viewport"]
            sw, sh = (v if 0 < v < 8192 else 0 for v in rect[2:])
            pitch = event["pitch"]
            width = max(pitch, vw, sw) if tile else pitch or vw or sw
            bindings = {name: (None, {"bound": False}) for name in ATTACHMENTS}
            for slot, key in event["targets"].items():
                bindings[ATTACHMENTS[slot]] = ((slot, key, pitch), {"bound": True, **surface(width, max(vh, sh), key[1])})
            state["scissor"] = {"rect": rect, "viewport_edge": (vw, vh)}
            state["textures"] = {
                str(slot): {**{k: v for k, v in t.items() if k != "address"},
                            "producer_pass_idx": resolved.get(t["address"], -1)}
                for slot, t in event["textures"].items()
            }
            table.draw(bindings, state, {ATTACHMENTS[i] for i in event["written"]})
    for entry in table.passes:
        bound = next((v for v in entry["targets"].values() if v["bound"]), {})
        for draw in entry["draws"]:
            left, top, right, bottom = draw["scissor"]["rect"]
            vw, vh = draw["scissor"]["viewport_edge"]
            w, h = vw or bound.get("width"), vh or bound.get("height")
            full = left == top == 0 and w and h and right >= w and bottom >= h
            draw["scissor"] = {"on": False} if full else {"on": True, "rect": (left, top, right, bottom)}
    return table.passes


def port_draw(row, resolved):
    blend, z, st = (row.get(k, {}) for k in ("blend", "z", "stencil"))
    if "on" in blend:
        factors = [number(blend.get(f"rs{i}")) for i in (72, 76, 80, 84, 88, 92)]
        if not number(blend.get("rs64")):
            factors[3:] = factors[:3]
        blend = blend_state(tuple(factors)) if blend["on"] else {"on": False}
    word = number(row.get("depth_word"))
    if word not in (None, 0xFFFFFFFF):
        z, _ = depth_states(word, 0, 0)
    elif "on" in z:
        z = {k: number(v) for k, v in z.items()} if z["on"] else {"on": False}
    stencil = {"on": bool(st["on"])} if "on" in st else None
    if st.get("on"):
        front = {k: number(st.get(k)) for k in ("ref", "mask", "write")}
        front = {k: v & 255 if v is not None else None for k, v in front.items()}
        front["ops"] = tuple(number(op) & 7 for op in st["ops"]) if "ops" in st else None
        stencil.update(two_sided=bool(st.get("two_sided")), front=front)
        if stencil["two_sided"]:
            stencil["back"] = {"ops": tuple(number(op) & 7 for op in st["ccw"]) if "ccw" in st else None}
    scissor = row.get("scissor", {})
    clip = {"on": bool(scissor["host_on"])} if "host_on" in scissor else None
    if clip and clip["on"]:
        clip["rect"] = tuple(scissor["host_rect"]) if "host_rect" in scissor else None
    hashes = row.get("ucode_hash") or {}
    hashes = {stage: number(hashes.get(stage, row.get(f"{stage}_ucode_hash")) if isinstance(hashes, dict)
                            else row.get(f"{stage}_ucode_hash")) for stage in ("vs", "ps")}
    textures = {}
    for tex in row.get("textures", []):
        key = tex.get("id")
        producer = resolved.get(key, None if tex.get("source") == "resolve" else -1)
        if tex.get("source") == "resolve" and key == 256:
            producer = None  # This ID is reused when the frame capture's table fills.
        textures[str(tex["slot"])] = {
            **surface(tex.get("w"), tex.get("h"), texture_format(tex.get("guest_fmt"))),
            **texture_fields(number(tex.get("fetch_w0")), number(tex.get("exp_adjust"))),
            "producer_pass_idx": producer,
        }
    return {"blend": blend or None, "z": z or None, "stencil": stencil, "scissor": clip,
            "cull": number(row.get("cull")), "ucode_hash": hashes,
            "textures": textures if "textures" in row else None}


def port_passes(rows):
    table, resolved = PassTable(), {}
    for row in rows:
        if row.get("k") == "resolve" and row.get("done"):
            src, dst = row["src"].get("id"), row["dst"].get("id")
            producer = table.resolve(src)
            if dst not in (None, 0, 256):
                resolved[dst] = producer
        elif row.get("k") == "draw" and row.get("drawn", True):
            bindings = {}
            for name in ATTACHMENTS:
                raw = row.get(name)
                desc = raw if isinstance(raw, dict) else {"id": raw}
                key = desc.get("id")
                if key:
                    size = (desc.get("w"), desc.get("h"))
                    identity = (key, size) if key == 256 else key
                    bindings[name] = (identity, {"bound": True, **surface(*size, desc.get("guest_fmt"))})
                else:
                    bindings[name] = (None, {"bound": False} if key == 0 else None)
            draw = port_draw(row, resolved)
            written = set(bindings)
            if number(row.get("write_mask")) == 0:
                written.discard("rt0")
            if not ((draw["z"] or {}).get("write") or (draw["stencil"] or {}).get("on")):
                written.discard("depth")
            table.draw(bindings, draw, written)
    return table.passes


def compare(xtr, port, tiles=()):
    differences, unavailable = [], set()

    def change(index, draw, field, a, b):
        differences.append({"pass": index, "draw": draw, "field": field, "xtr": a, "port": b})

    def fields(index, draw, path, a, b):
        if a is None or b is None:
            unavailable.add(path)
        elif isinstance(a, dict) and isinstance(b, dict):
            for key in sorted(a.keys() | b.keys()):
                name = f"{path}.{key}" if path else key
                if path == "textures" and (key not in a or key not in b):
                    change(index, draw, name, a.get(key), b.get(key))
                else:
                    fields(index, draw, name, a.get(key), b.get(key))
        elif a != b:
            change(index, draw, path, a, b)

    if len(xtr) != len(port):
        change(None, None, "pass_count", len(xtr), len(port))
    for i, (a, b) in enumerate(zip_longest(xtr, port)):
        if a is None or b is None:
            change(i, None, "pass_present", a is not None, b is not None)
            continue
        fields(i, None, "targets", a["targets"], b["targets"])
        if len(a["draws"]) != len(b["draws"]):
            change(i, None, "draw_count", len(a["draws"]), len(b["draws"]))
        for j, (left, right) in enumerate(zip(a["draws"], b["draws"])):
            fields(i, j, "", left, right)
    tile_ok = all(group["has_tile_zero"] and all(b["first_difference"] is None for b in group["later_bins"])
                  for group in tiles)
    return {"match": not differences and tile_ok, "tiles": tiles, "xtr_passes": xtr, "port_passes": port,
            "differences": differences, "unavailable_fields": sorted(unavailable)}


def summarize(report):
    xtr, port = report["xtr_passes"], report["port_passes"]
    lines = [f"Passes  XTR {len(xtr)}  Port {len(port)}", "Pass  XTR draws  Port draws  Differences"]
    per_pass = {}
    for d in report["differences"]:
        if d["pass"] is not None:
            field = ".".join(d["field"].split(".")[:2]) if d["field"].startswith("targets.") else d["field"].split(".")[0]
            per_pass.setdefault(d["pass"], set()).add(field)
    for i, (a, b) in enumerate(zip_longest(xtr, port)):
        counts = ["-" if v is None else str(len(v["draws"])) for v in (a, b)]
        lines.append(f"{i:>4}  {counts[0]:>9}  {counts[1]:>10}  {', '.join(sorted(per_pass.get(i, ()))) or '-'}")
    for i, group in enumerate(report["tiles"]):
        bins = [f"bit 0: {group['tile_zero_draws']} draws" if group["has_tile_zero"] else "bit 0 missing"]
        for b in group["later_bins"]:
            verdict = "match" if b["first_difference"] is None else f"differs at draw {b['first_difference']}"
            bins.append(f"bit {b['bit']}: {b['draws']} draws ({verdict})")
        lines.append(f"Tile group {i}  " + ", ".join(bins))
    if report["unavailable_fields"]:
        categories = sorted({k.split(".")[0] for k in report["unavailable_fields"]})
        lines.append("Unavailable fields in " + ", ".join(categories) + ".")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("trace", type=Path, help="XeniaRedux .xtr frame")
    parser.add_argument("frame", type=Path, help="port frame.jsonl capture")
    parser.add_argument("--json", action="store_true", help="print the structured report")
    args = parser.parse_args(argv)
    try:
        events, tiles = collapse_tiles(read_xtr(args.trace))
        with args.frame.open(encoding="utf-8") as stream:
            port = port_passes(json.loads(line) for line in stream if line.strip())
        report = compare(xtr_passes(events), port, tiles)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2) if args.json else summarize(report))
    return 0 if report["match"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
