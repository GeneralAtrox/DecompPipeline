"""The catalog inputs of an original Xbox title, without Ghidra: the loaded image and its facts (xbe.py) and the
function starts: from a linker map when there is one (mapfile.py), else from the census (census_starts.py: calls,
code pointers, tail jumps; each start records its source). The XBE is parsed, never run.

usage: python catalog_inputs.py <default.xbe> <out_dir> [--map <Default.map>] [--candidates] [--port-only]
Writes out_dir/image.bin (the loaded image from its base), image.json (base, sections, entry, kernel thunk slots,
libraries), project.json (when there is none), catalog_inputs.json (functions: addr, limit, names, lib, obj, static,
section, source; "candidates": code nothing refers to, by address) and the kit's catalogue files (kit_catalog.py:
state/catalog.json, code_ranges.txt, function_bodies.txt). --candidates also takes the census's candidates as
functions (source "candidate": code that decodes cleanly but that nothing refers to), for a translator coverage run;
without it they are only listed.
"""
import argparse
import collections
import hashlib
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "translator"))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from xbx86 import mapfile, xbe  # noqa: E402
import census_starts  # noqa: E402
import kit_catalog  # noqa: E402


def discovered(x, img, info, candidates):
    """The census's functions in the map's form (no names: sub_ADDR), and its statistics."""
    starts, stats, cand = census_starts.census(img, info)
    if candidates:
        starts.update(dict.fromkeys(cand, "candidate"))
    funcs = [dict(addr=a, names=["sub_%08x" % a], lib=None, obj="", static=False,
                  section=xbe.section_of(x, a)["name"], source=starts[a]) for a in sorted(starts)]
    return funcs, stats, sorted(set(cand) - set(starts))


def write_image(xbe_path, out_dir):
    """(XBE facts, loaded image, image.json facts): writes image.bin, image.json and, when there is none, project.json
    (the onboarding's extract stage calls this alone; the function list is the census's)."""
    out = pathlib.Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    d = pathlib.Path(xbe_path).read_bytes()
    x = xbe.parse(d)
    img = xbe.image(d, x)
    (out / "image.bin").write_bytes(img)
    info = dict(base=x["base"], image_size=x["image_size"], entry=x["entry"], key=x["key"], title=x["title"],
                title_id=x["title_id"], xbe_sha256=hashlib.sha256(d).hexdigest(), libs=x["libs"],
                thunk=dict(addr=x["thunk"], ordinals=x["kernel_ordinals"]),
                sections=[{k: s[k] for k in ("name", "va", "vsize", "rawsize", "flags")} for s in x["sections"]])
    (out / "image.json").write_text(json.dumps(info, indent=1), encoding="utf-8")
    if not (out / "project.json").exists():  # a kit project from the start: core/paths and the judge's compiler need one
        (out / "project.json").write_text(json.dumps(dict(
            name=x["title"], target="xbox_x86", ghidra_name="".join(ch if ch.isalnum() else "_" for ch in x["title"]),
            binary="image.bin", binary_sha256=hashlib.sha256(img).hexdigest(),
            game_ranges=[["%08x" % x["base"], "%08x" % (x["base"] + x["image_size"])]]),
            indent=1), encoding="utf-8")
    return x, img, info


def build(xbe_path, out_dir, map_path=None, candidates=False, *, port_only=False):
    out = pathlib.Path(out_dir)
    x, img, info = write_image(xbe_path, out)
    census, cand = None, []
    if map_path:
        funcs = mapfile.functions(mapfile.parse(pathlib.Path(map_path).read_text(encoding="latin1")), x)
        for f in funcs:
            f["source"] = "map"
    else:
        funcs, census, cand = discovered(x, img, info, candidates)
    starts = [f["addr"] for f in funcs]
    ends = {s["name"]: s["va"] + min(s["vsize"], s["rawsize"]) for s in x["sections"]}
    for i, f in enumerate(funcs):
        nxt = starts[i + 1] if i + 1 < len(funcs) else 1 << 32
        f["limit"] = "%08x" % min(nxt, ends[f["section"]])
        f["addr"] = "%08x" % f["addr"]
    stats = dict(functions=len(funcs), names=sum(len(f["names"]) for f in funcs),
                 library=sum(1 for f in funcs if f["lib"]), game=sum(1 for f in funcs if not f["lib"]),
                 by_lib=dict(collections.Counter(f["lib"] or "(game)" for f in funcs).most_common()),
                 by_section=dict(collections.Counter(f["section"] for f in funcs).most_common()),
                 source="map" if map_path else "census",
                 by_source=dict(collections.Counter(f["source"] for f in funcs).most_common()))
    if census:
        stats["census"] = census
    (out / "catalog_inputs.json").write_text(json.dumps(dict(
        functions=funcs, stats=stats, candidates=["%08x" % a for a in cand]), separators=(",", ":")), encoding="utf-8")
    if not port_only:
        stats["kit_catalog"] = kit_catalog.write(out)
    return info, stats


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("xbe")
    ap.add_argument("out_dir")
    ap.add_argument("--map")
    ap.add_argument("--candidates", action="store_true")
    ap.add_argument("--port-only", action="store_true", help="write the image and starts required by the port")
    a = ap.parse_args()
    try:
        info, stats = build(a.xbe, a.out_dir, a.map, a.candidates, port_only=a.port_only)
    except (xbe.XbeError, mapfile.MapError) as e:
        print(f"catalog_inputs: {e}")
        return 1
    print(json.dumps(dict(title=info["title"], base=hex(info["base"]), image_size=info["image_size"],
                          entry=hex(info["entry"]), key=info["key"], kernel_imports=len(info["thunk"]["ordinals"]),
                          libs=[f"{b['name']} {b['ver']}" for b in info["libs"]], **stats), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
