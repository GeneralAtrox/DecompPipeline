"""The library part of the symbols stage of the Xbox 360 and the original Xbox (onboard_symbols.Symbols.run calls run()
here): names the XDK library functions statically linked into the game from the XDK's own .lib files, with no hand step.
CONSOLE holds what differs per console (target, matcher, config key, shared kits folder, bucket variable); the rest is one.

When it runs. The XEX's static-library table (in its header: no key needed) says which XDK build the game was made
with (XAPILIB's stamp). The kits folder is config.local.json "xdk_kits" (a folder of unpacked XDK builds,
<build>/lib/xbox/*.lib), else a folder Xbox360/XDK-tools beside or above this checkout. With that build's kit held,
targets/xbox360_ppc/tools/libmatch.py runs on the workspace's own image (image.bin, image.json) and census. With no
kits folder, or no kit of that build, the part is skipped with one line in the stage's message and nothing is named.
A kit that is not held is fetched first when the run names a bucket copy (DP_XDK_KITS_FROM, set by the Game Monitor's queue for a
server with a disc bucket: s3://<bucket>/xbox360/xdk-kits): only that one build's lib/xbox, by the machine's own AWS role.

What it writes.
  <workspace>/state/library_functions.json (tools/libclass.py): every unique and by-calls match with its name,
      library, object, length and confidence; the ambiguous places with their candidates, never named
  <project>/.work/onboard/symbols/names.json: the same names in pdb_names' columns (tier "xdk-unique", "xdk-calls" or "xdk-order",
      "lib" the library file, "module" the object, "confidence" libmatch's words). An address a symbol set (PDB, MAP)
      already names keeps that name: it is only counted. The file is git-ignored, as the fingerprints are
      (.work/xdk_fp): both are derived from Microsoft's libraries
  <project>/.work/onboard/symbols/xdk/: libmatch's own xdk_functions.tsv, xdk_referenced.tsv, xdk_report.json
Nothing is cut from the translate scope: which libraries host code replaces is a later decision (libclass).

The original Xbox ("xbox"): the XBE's library table names each library's build; targets/xbox_x86/tools/libmatch.py takes the
nearest held kit (config "xbox_xdk_kits", <build>/lib/*.lib or lib/xbox, else Xbox/XDK-tools beside or above this checkout;
DP_XBOX_XDK_KITS_FROM for a bucket copy) and marks a neighbour kit in every confidence ("unique (neighbour kit 4627 for
4831)"); the tier is the confidence's first words. With the census's map bound it gets --map too, so its own check against
the map is in the numbers. The map's library functions (catalog_inputs.json "source" map with a lib) also go into
state/library_functions.json, a map name winning over a match, so the game/library split works for map games.

Nearest existing: tools/AutoOnboard/onboard_symbols.py - names from another linked build's PDB or MAP, accepted by
callee agreement; it reads no .lib, and a game with no development build gets nothing from it.
"""
import collections
import json
import os
import pathlib
import shutil
import subprocess

import onboard_stages as S

T = "targets/xbox360_ppc"
TOOLS = (f"{T}/tools/libmatch.py", f"{T}/tools/libselect.py", f"{T}/tools/xdkfp.py", f"{T}/tools/xdklib.py",
         "tools/libclass.py")
KEY, SHARED, MATCH_S = "xdk_kits", ("Xbox360", "XDK-tools"), 600
FROM_ENV, FETCH_S = "DP_XDK_KITS_FROM", 900  # <FROM>/<build>/lib/xbox/*.lib
TIERS = {"unique": "xdk-unique", "resolved-by-calls": "xdk-calls", "resolved-by-order": "xdk-order"}
PLAN = (f"{T}/tools/libmatch.py --xex default.xex --xdk <config.local.json \"{KEY}\"> --ws <project>/decomp --out "
        ".work/onboard/symbols/xdk when the kit of the XEX's library table is held (else one line, nothing named); "
        "names into state/library_functions.json and names.json, a symbol set's name kept")
X86 = "targets/xbox_x86"
CONSOLE = {  # exe: (the disc verdict's path, the matcher's flag); sub: a kit's library folder; near: neighbour kits allowed
    "xbox360": {"target": T, "tools": TOOLS, "exe": ("xex", "--xex"), "key": KEY, "shared": SHARED, "env": FROM_ENV,
                "sub": ("lib", "xbox"), "plan": PLAN, "near": False, "by": "a symbol set"},
    "xbox": {"target": X86, "tools": tuple(f"{X86}/tools/{n}.py" for n in ("libmatch", "libselect", "xdkfp", "coff", "libcheck"))
             + ("tools/libclass.py",), "exe": ("xbe", "--xbe"), "key": "xbox_xdk_kits", "shared": ("Xbox", "XDK-tools"),
             "env": "DP_XBOX_XDK_KITS_FROM", "sub": ("lib",), "near": True, "by": "the game's map",
             "plan": f"{X86}/tools/libmatch.py --xbe XBE --xdk <config.local.json \"xbox_xdk_kits\"> --ws <project>/decomp --out "
                     ".work/onboard/symbols/xdk [--map the census's map] (the nearest held kit of each library table row, a "
                     "neighbour kit named in each confidence; else one line, nothing named); names into "
                     "state/library_functions.json and names.json, the map's name kept"},
}


def plan(ctx):
    return CONSOLE[ctx.console]["plan"]


def kits_folder(ctx):
    """(folder, how it was found) or (None, the line saying what would supply it)."""
    c = CONSOLE[ctx.console]
    named = S.config_local(ctx.tool).get(c["key"])
    if named:
        p = pathlib.Path(named)
        return (p, f'config.local.json "{c["key"]}"') if p.is_dir() else (None, f'"{c["key"]}" names {p}, which is not there')
    for up in pathlib.Path(ctx.tool).resolve().parents:
        if up.joinpath(*c["shared"]).is_dir():
            return up.joinpath(*c["shared"]), "the shared kits folder above this checkout"
    return None, (f'no kits folder: set "{c["key"]}" in {ctx.tool / "config.local.json"} to the folder of unpacked XDK '
                  f"builds (<build>/{'/'.join(c['sub'])})")


def aws():
    return shutil.which("aws") or next((p for p in ("/snap/bin/aws", "/usr/local/bin/aws") if os.path.isfile(p)), None)


def bucket_builds(c):
    """The kit builds a bucket copy holds (its <FROM>/<build>/ folders), [] when it cannot be listed."""
    src, exe = os.environ.get(c["env"]), aws()
    if not (src and exe):
        return []
    try:
        r = subprocess.run([exe, "s3", "ls", src.rstrip("/") + "/"], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=120)
    except subprocess.TimeoutExpired:
        return []
    return sorted(int(w[:-1]) for ln in r.stdout.splitlines() for w in ln.split()[1:2] if w[:-1].isdigit() and w.endswith("/"))


def fetch_kit(root, build, c=CONSOLE["xbox360"]):
    """None when this run names no bucket copy; '' when <root>/<build>/<sub> was fetched; else why not, in a few words."""
    src = os.environ.get(c["env"])
    if not src:
        return None
    exe = aws()
    if not exe:
        return "the AWS command line is not on this machine"
    sub = "/".join(c["sub"])
    dest = pathlib.Path(root) / str(build) / pathlib.Path(sub)
    try:
        r = subprocess.run([exe, "s3", "sync", f"{src.rstrip('/')}/{build}/{sub}/", str(dest), "--only-show-errors"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=FETCH_S)
    except subprocess.TimeoutExpired:
        return f"the download took over {FETCH_S} s"
    if r.returncode == 0 and dest.is_dir() and any(dest.iterdir()):
        return ""
    shutil.rmtree(pathlib.Path(root) / str(build), ignore_errors=True)  # nothing or part of it: never a half kit
    return "that build is not in the bucket" if r.returncode == 0 else f"aws exited {r.returncode}"


def held(ctx, xex_path):
    """(kits folder, the game's XDK build, None) when that build's kit is held (the original Xbox: any kit, the nearest is
    taken); else (None, build or None, why not)."""
    root, how = kits_folder(ctx)
    if root is None:
        return None, None, how
    c = CONSOLE[ctx.console]
    S.need_tools(ctx, c["tools"])
    S.import_tools(ctx, c["target"].split("/")[-1])
    import libmatch
    import libselect
    import xdkfp
    assert pathlib.Path(libmatch.__file__).resolve().parent == (ctx.tool / c["target"] / "tools").resolve(), \
        f"libmatch came from {libmatch.__file__}, not {c['target']}: another console's tools are first on the path"
    if c["near"]:
        return held_near(root, xex_path, c, libselect, xdkfp)
    import xex
    main = libselect.main_build(libmatch.library_table(xex.Xex(pathlib.Path(xex_path).read_bytes())))
    if main is None:
        return None, None, "the XEX has no static-library table"
    got = fetch_kit(root, main) if xdkfp.build_folder(root, main) is None else ""
    if xdkfp.build_folder(root, main) is None:
        have = sorted(d.name for d in root.iterdir() if xdkfp.ci(d / "lib" / "xbox").is_dir())
        return None, main, (f"no kit of XDK build {main} (the XEX's library table) in {root}; held: {', '.join(have) or 'none'}"
                            + (f"; not fetched from the bucket: {got}" if got else ""))
    return root, main, None


def held_near(root, xbe_path, c, libselect, xdkfp):
    """held() for a console whose matcher takes the nearest held kit (libselect.Kits.nearest's order); a missing exact build
    is fetched from the bucket copy first, and with no kit at all the bucket's nearest build."""
    from xbx86 import xbe
    rows = libselect.rows(xbe.parse(pathlib.Path(xbe_path).read_bytes())["libs"])
    if not rows:
        return None, None, "the XBE has no library table"
    main = dict(rows).get("XAPILIB") or collections.Counter(b for _, b in rows).most_common(1)[0][0]
    got = fetch_kit(root, main, c) if main not in xdkfp.held(root) else ""
    if not xdkfp.held(root) and got is not None:
        near = sorted(bucket_builds(c), key=lambda b: (b != main, abs(b - main), b))[:1]
        got = fetch_kit(root, near[0], c) if near else "the bucket holds no kit build"
    if not xdkfp.held(root):
        return None, main, f"no XDK kit in {root} (the XBE's library table names build {main})" + (
            f"; not fetched from the bucket: {got}" if got else "")
    return root, main, None


def match(ctx, ws, out):
    """{"skip": line}, or libmatch's rows and report for the workspace: {"rows", "report", "kit", "out"}."""
    c = CONSOLE[ctx.console]
    exe = ctx.verdicts["disc"]["paths"][c["exe"][0]]
    root, main, why = held(ctx, exe)
    if why:
        return {"skip": f"XDK libraries not matched: {why}"}
    out.mkdir(parents=True, exist_ok=True)
    tsv = out / "xdk_functions.tsv"
    tsv.unlink(missing_ok=True)  # never an earlier run's answer
    mp = c["near"] and (ctx.verdicts.get("census", {}).get("paths") or {}).get("map")  # its own check against the map
    rc, tail = S.run_tool(ctx, "symbols", [f"{c['target']}/tools/libmatch.py", c["exe"][1], exe,
                                           "--xdk", root, "--out", out, "--ws", ws] + (["--map", mp] if mp else []), MATCH_S)
    if rc or not tsv.is_file():
        raise S.StageError(f"libmatch.py exited {rc}: {' | '.join(tail[-3:])}", ["the XDK library names"],
                           f"read {S.log_path(ctx, 'symbols')}")
    rows = [ln.split("\t") for ln in tsv.read_text(encoding="utf-8").splitlines()[1:]]
    assert all(len(r) == 6 for r in rows), f"{tsv}: a row without libmatch's six columns"
    report = json.loads((out / "xdk_report.json").read_text(encoding="utf-8"))
    return {"rows": rows, "report": report, "kit": "; ".join(report.get("kits") or []) if c["near"] else main, "out": out}


def record(ctx, ws, got):
    """Writes state/library_functions.json from libmatch's rows; returns (named, ambiguous, named in the census)."""
    c = CONSOLE[ctx.console]
    S.import_tools(ctx, c["target"].split("/")[-1])
    import libclass
    funcs, amb = {}, {}
    for a, name, lib, obj, length, conf in got["rows"]:
        table, _, fname = lib.partition(":")
        if conf.startswith("ambiguous"):
            amb[a] = {"candidates": name.split("|"), "library": fname, "record": table, "length": int(length)}
        else:
            assert conf.split(" (")[0] in TIERS, f"libmatch confidence {conf!r} is not one this stage knows"
            funcs[a] = {"name": name, "library": fname, "record": table, "object": obj, "length": int(length),
                        "confidence": conf}
    cat = json.loads((ws / "catalog_inputs.json").read_text(encoding="utf-8"))
    census = {f["addr"] for f in cat["functions"]}
    assert not census or all(len(a) == 8 and a == a.lower() for a in list(census)[:50]), "census addresses are not 8 hex digits"
    libclass.write(ws, {"source": f"XDK libraries ({c['target']}/tools/libmatch.py)", "kit": got["kit"],
                        "image_sha1": got["report"].get("image_sha1"), "functions": funcs, "ambiguous": amb})
    return funcs, amb, sum(1 for a in funcs if a in census)


def map_libraries(ctx, ws, funcs):
    """The census map's library functions (catalog_inputs.json: source "map" with a lib) added to state/library_functions.json,
    the map's name winning where the matcher named the same place. Returns the numbers; {} when the census used no map."""
    import libclass
    ci = json.loads((ws / "catalog_inputs.json").read_text(encoding="utf-8"))
    mp = {f["addr"]: f for f in ci["functions"] if f.get("source") == "map" and f.get("lib")}
    if not mp:
        return {}
    rec = libclass.load(ws) or {"source": "the census's linker map", "functions": {}, "ambiguous": {}}
    fs, both, same = dict(rec["functions"]), 0, 0
    for a, f in mp.items():
        if a in fs:
            both += 1
            same += fs[a]["name"] in f["names"]
        fs[a] = {"name": f["names"][0], "library": f["lib"], "record": "", "object": f.get("obj") or "", "length": 0,
                 "confidence": "map" + (f" (matcher: {fs[a]['name']})" if a in fs and fs[a]["name"] not in f["names"] else "")}
    assert set(funcs) <= set(fs), "a matcher name was lost when the map's were added"
    libclass.write(ws, dict(rec, functions=fs, map=str(ctx.verdicts.get("census", {}).get("numbers", {}).get("map"))))
    return {"library functions (map and XDK)": len(fs), "map library functions": len(mp),
            "places the map and XDK both name": both, "of those, the same name": same}


def merge(names_f, funcs, kit):
    """Adds the library names to names.json; an address a symbol set names keeps its name. Returns (added, kept)."""
    try:
        names = json.loads(names_f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        names = {}
    names = {a: v for a, v in names.items() if not str(v.get("tier", "")).startswith("xdk-")}  # a re-run: ours go again
    added = kept = 0
    for a, f in funcs.items():
        if a in names:
            kept += 1
            continue
        names[a] = {"name": f["name"], "tier": TIERS[f["confidence"].split(" (")[0]], "dev": "", "module": f["object"],
                    "lib": f["library"], "proto": "", "set": f"XDK {kit}", "confidence": f["confidence"]}
        added += 1
    names_f.parent.mkdir(parents=True, exist_ok=True)
    names_f.write_text(json.dumps(names, indent=0), encoding="utf-8")
    return added, kept


def run(sym, ctx):
    """The symbols stage for a console with XDK libraries: the library part, then the symbol sets (sym.run_sets), then
    the merge. A stop in the symbol sets still leaves the library names in names.json."""
    c, ws, out = CONSOLE[ctx.console], S.ws_of(ctx), ctx.project / S.STATE_DIR / "symbols"
    got = match(ctx, ws, out / "xdk")
    if "skip" not in got:
        funcs, amb, in_census = record(ctx, ws, got)
    try:
        v = sym.run_sets(ctx)
    except S.StageError:
        if "skip" not in got:
            merge(out / "names.json", funcs, got["kit"])
        raise
    if c["near"]:
        v["numbers"].update(map_libraries(ctx, ws, {} if "skip" in got else funcs))
    if "skip" in got:
        v["numbers"]["XDK libraries"] = "not matched"
        v["message"] += "; " + got["skip"]
        return v
    added, kept = merge(out / "names.json", funcs, got["kit"])
    conf, tot = collections.Counter(f["confidence"].split(" (")[0] for f in funcs.values()), got["report"]["total"]
    assert len(funcs) == tot["named"], f"library_functions.json holds {len(funcs)} names, libmatch reported {tot['named']}"
    v["numbers"].update({"XDK kit": got["kit"], "XDK named": len(funcs), "XDK unique": conf["unique"],
                         "XDK by calls": conf["resolved-by-calls"], "XDK by order": conf["resolved-by-order"], "XDK ambiguous (not named)": len(amb),
                         "XDK named in the census": in_census, "XDK names added": added,
                         f"XDK names {c['by']} already gave": kept, "XDK code %": round(100 * tot["matched_share"], 2)})
    if c["near"]:
        mc = got["report"].get("map_check") or {}
        v["numbers"].update({"XDK kit match": "neighbour" if "neighbour" in str(got["kit"]) else "exact",
                             "XDK names from a neighbour kit": tot.get("neighbour_kit_named", 0),
                             **({"XDK vs map: agree": mc.get("agree_stripped"), "XDK vs map: disagree": mc.get("disagree"),
                                 "XDK vs map: absent from the map": mc.get("absent")} if mc else {})})
    v["paths"].update({"library functions": str(ws / "state" / "library_functions.json"), "xdk": str(got["out"])})
    v["message"] += (f"; XDK kit {got['kit']}: {len(funcs)} library functions named ({conf['unique']} unique, "
                     f"{conf['resolved-by-calls']} by calls, {conf['resolved-by-order']} by order; {100 * tot['matched_share']:.1f}% of the code), {len(amb)} "
                     f"ambiguous places recorded without a name; {added} names added, {kept} already named by {c['by']}")
    v["next"] = list(v["next"]) + ["Library functions are marked in state/library_functions.json and still translated "
                                   "and judged; config \"library_last\" translates game code first"]
    return v
