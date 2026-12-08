"""The original Xbox adapters of tools/AutoOnboard/autoonboard.py's stages (console key "xbox", target xbox_x86): the disc and
extract stages and the 7-Zip route here; census, symbols, translate and the console's stage list in onboard_xbox_code.py. Each
calls the target's own tools: translator/xbx86/xbe.py (the XBE's header), the kit's one XDVDFS reader
(targets/xbox360_ppc/tools/xiso.py: an original Xbox XISO has the same file system), tools/catalog_inputs.py (the workspace).
An XBE is parsed only: nothing here or in the tools it calls runs it.

The disc: --disc, else the one .iso or .xbe in the project root, else the one .7z there. It may be an XISO (its default.xbe is
taken out to .work/onboard/default.xbe and the linker maps on it to .work/onboard/maps), a loose default.xbe (any case: a disc
already unpacked; its data files are not copied), or a .7z holding either, unpacked once by 7-Zip (onboard_x360pkg.sevenzip:
config "sevenzip", 7z, 7zz, ...) into .work/onboard/pkg on the machine the stage runs on, after a free-space check.

Nearest existing: tools/AutoOnboard/onboard_x360.py - the same stages for the Xbox 360 (XEX, retail key, x360setup.py, Ghidra),
which read no XBE; targets/xbox_x86/tools/disc_xbe.py - the XBE out of an XISO and its facts, with no verdict, no .7z and no
loose XBE (and it puts the Xbox 360 tools first on the path, where same-named x86 tools must win).
"""
import collections
import hashlib
import json
import pathlib
import re
import shutil
import struct
import subprocess
import sys
import time

import onboard_stages as S
import onboard_x360pkg as PK

T = "targets/xbox_x86"
SUFFIXES = (".iso", ".xbe")
EXE = "default.xbe"  # the disc's executable, any case
UNPACK_S, ROOM, MAP_MAX = 1800, 2.2, 64 << 20  # 7-Zip's bound; free space wanted per archive byte when its listing gives none
DONE = "unpacked.ok"  # written after a whole unpack: a stopped one is never taken for the disc


def x86(ctx):
    """The target's tools and translator first on the path; the XDVDFS reader's folder last (it holds Xbox 360 tools with the
    same names as x86 ones: catalog_inputs, libmatch, libselect, xdkfp)."""
    S.import_tools(ctx, "xbox_x86")
    tr, x360 = str(ctx.tool / T / "translator"), str(ctx.tool / "targets" / "xbox360_ppc" / "tools")
    if tr not in sys.path:
        sys.path.insert(0, tr)
    if x360 not in sys.path:
        sys.path.append(x360)


def facts(ctx, path):
    """(xbe.parse's facts, the file's bytes); a file xbe.py cannot read is a StageError."""
    x86(ctx)
    from xbx86 import xbe
    try:
        data = pathlib.Path(path).read_bytes()
        return xbe.parse(data), data
    except (xbe.XbeError, struct.error, ValueError, IndexError, OSError) as e:
        raise S.StageError(f"{path}: not an XBE xbe.py reads ({e})", ["the game's default.xbe"], "a good dump of the disc") from e


def xdk_build(x):
    """The XDK build the game was made with: XAPILIB's in the library table, else the build most rows give (None: no table)."""
    rows = [(lib["name"], int(lib["ver"].split(".")[-1])) for lib in x["libs"]]
    if not rows:
        return None
    return dict(rows).get("XAPILIB") or collections.Counter(b for _, b in rows).most_common(1)[0][0]


def kind_of(path):
    return "xbe" if pathlib.Path(path).suffix.lower() == ".xbe" else "iso"


def inside(out):
    """The disc images (.iso) in a finished unpack, else its default.xbe files; [] when the unpack is not finished."""
    if not (out / DONE).is_file():
        return []
    files = [p for p in out.rglob("*") if p.is_file()]
    return [p for p in files if p.suffix.lower() == ".iso"] or [p for p in files if p.name.lower() == EXE]


def unpacked_size(exe, archive):
    """The archive's unpacked bytes from 7-Zip's listing (its last total line: size, packed size, file count), else None."""
    try:
        r = subprocess.run([exe, "l", str(archive)], capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=120)
    except (subprocess.TimeoutExpired, OSError):
        return None
    tot = re.findall(r"\s(\d+)\s+\d+\s+\d+ files", r.stdout)
    return int(tot[-1]) if r.returncode == 0 and tot else None


def unpack(ctx, archive):
    """(file, kind) of the game in a .7z: unpacked once into .work/onboard/pkg (a finished earlier unpack is kept)."""
    out = ctx.project / S.STATE_DIR / "pkg"
    got = inside(out)
    if not got:
        exe = PK.sevenzip(ctx)
        if not exe:
            raise S.StageError(f"{archive.name} is a .7z and 7-Zip is not on this machine", ["7z (7zz, 7za) or 7z.exe"],
                               'install 7-Zip, or set "sevenzip" in config.local.json')
        size = unpacked_size(exe, archive)
        need, free = int(size * 1.05) if size else int(archive.stat().st_size * ROOM), shutil.disk_usage(ctx.project).free
        if free < need:
            raise S.StageError(f"unpacking {archive.name} needs about {need / 2**30:.1f} GB; {free / 2**30:.1f} GB free under "
                               f"{ctx.project}", [f"{need / 2**30:.1f} GB free"], "free disk space, or a machine with more")
        shutil.rmtree(out, ignore_errors=True)  # a stopped earlier unpack holds only this archive's files
        out.mkdir(parents=True)
        try:
            r = subprocess.run([exe, "x", "-y", f"-o{out}", str(archive)], capture_output=True, timeout=UNPACK_S)
        except subprocess.TimeoutExpired as e:
            raise S.StageError(f"unpacking {archive.name} took over {UNPACK_S} s", ["the unpacked disc"], "run again") from e
        if r.returncode:
            raise S.StageError(f"7-Zip exited {r.returncode} on {archive.name}", ["a good .7z"], "a fresh copy of the archive")
        (out / DONE).write_text(archive.name + "\n", encoding="utf-8")
        got = inside(out)
    if len(got) != 1:
        raise S.StageError(f"{archive.name} holds {len(got)} disc images or {EXE} files: "
                           f"{', '.join(p.name for p in got[:6]) or 'none'}", [f"one XISO or one {EXE}"], "the archive of one game")
    return got[0], kind_of(got[0])


def find_input(ctx):
    """(image, kind 'iso' or 'xbe'): --disc, else the project root's one .iso or .xbe, else its one .7z."""
    if ctx.disc:
        p = pathlib.Path(ctx.disc).resolve()
        if p.is_file() and p.suffix.lower() in PK.PACKED:
            return unpack(ctx, p)
        image = S.find_image(ctx, SUFFIXES)
        return image, kind_of(image)
    root = [p for p in sorted(ctx.project.iterdir()) if p.is_file()]
    packed = [p for p in root if p.suffix.lower() in PK.PACKED]
    if packed and not any(p.suffix.lower() in SUFFIXES for p in root):
        if len(packed) > 1:
            raise S.StageError(f"{len(packed)} archives in {ctx.project}", ["one disc image or archive"], "pass --disc PATH")
        return unpack(ctx, packed[0])
    image = S.find_image(ctx, SUFFIXES)
    return image, kind_of(image)


def disc_files(ctx, image):
    """[(path, sector, size)] of every file on an XISO; a file xiso.py cannot read is a StageError."""
    x86(ctx)
    import xiso
    try:
        with xiso.Disc(image) as d:
            return [(p, s, n) for p, s, n, is_dir in d.entries() if not is_dir]
    except (xiso.DiscError, OSError, struct.error) as e:
        raise S.StageError(f"{image}: not a disc image xiso.py reads ({e})", ["an original Xbox disc image (XISO: XDVDFS) "
                           f"or its {EXE}"], "a full-disc .iso dump, a loose default.xbe, or either inside a .7z") from e


class Disc(S.Built):
    tools = (f"{T}/translator/xbx86/xbe.py", "targets/xbox360_ppc/tools/xiso.py")

    def calls(self, ctx):
        return ["find the .iso/.xbe in the project root (or one .7z there: 7-Zip into .work/onboard/pkg), or --disc",
                f"targets/xbox360_ppc/tools/xiso.py: every file of an XISO, {EXE} to .work/onboard/default.xbe, *.map to "
                ".work/onboard/maps", f"{T}/translator/xbx86/xbe.py: certificate (title ID, name), key, link time, library "
                "table (parsed, never run)"]

    def run(self, ctx):
        image, kind = find_input(ctx)
        x86(ctx)
        state, maps = ctx.project / S.STATE_DIR, []
        files, xpath = [(image.name, 0, image.stat().st_size)], image
        if kind == "iso":
            import xiso
            files, xpath, mdir = disc_files(ctx, image), state / "default.xbe", state / "maps"
            hit = [e for e in files if e[0].lower() == EXE]
            if not hit:
                raise S.StageError(f"{image.name}: no {EXE} at the disc's root (executables: "
                                   f"{', '.join(p for p, _s, _n in files if p.lower().endswith('.xbe'))[:200] or 'none'})",
                                   [f"the disc's {EXE}"], "a full dump of the game's disc")
            shutil.rmtree(mdir, ignore_errors=True)
            with xiso.Disc(image) as d:
                d._write(hit[0][1], hit[0][2], xpath)  # by sector: xiso.find walks the whole tree per file
                for p, s, n in files:
                    if p.lower().endswith(".map") and n <= MAP_MAX:
                        d._write(s, n, mdir / p.replace("/", "_"))
                        maps.append(p)
        x, _data = facts(ctx, xpath)
        build, total = xdk_build(x), sum(n for _p, _s, n in files)
        packed = (state / "pkg") in image.parents
        what = ("XISO" if kind == "iso" else "loose XBE") + (" from a .7z" if packed else "")
        linked = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(x["link_ts"]))
        return {"numbers": {"title ID": x["title_id"], "title": x["title"], "linked": linked, "key": x["key"],
                            "XDK build": build, "libraries": len(x["libs"]),
                            "library table": ", ".join(f"{b['name']} {b['ver'].split('.')[-1]}" for b in x["libs"]),
                            "input": what, "files": len(files), "GB": round(total / 2**30, 2), "maps on the disc": len(maps)},
                "paths": {"image": str(image), "xbe": str(xpath), **({"maps": str(state / "maps")} if maps else {})},
                "message": f"{x['title']} (title {x['title_id']}, {x['key']} key, linked {linked}, XDK {build}), {what}, "
                           f"{len(files)} file(s), {total / 2**30:.2f} GB, {len(x['libs'])} libraries, {len(maps)} map(s) on the disc",
                "next": []}


class Extract(S.Built):
    tools = (f"{T}/tools/catalog_inputs.py", f"{T}/translator/xbx86/kernel_exports.py", "targets/xbox360_ppc/tools/xiso.py")

    def calls(self, ctx):
        return [f"{T}/tools/catalog_inputs.write_image: <project>/decomp image.bin (the loaded image), image.json, project.json "
                "(the function list is the census stage's)", f"{T}/translator/xbx86/kernel_exports.py: the kernel imports by "
                "ordinal, named or not", "targets/xbox360_ppc/tools/xiso.py: every disc file into game-data/ when under 5 GB"]

    def run(self, ctx):
        dv = ctx.verdicts["disc"]
        image, xpath = pathlib.Path(dv["paths"]["image"]), pathlib.Path(dv["paths"]["xbe"])
        x86(ctx)
        import catalog_inputs
        from xbx86 import kernel_exports
        ws, reused, sha = S.ws_of(ctx), [], hashlib.sha256(xpath.read_bytes()).hexdigest()
        if (ws / "image.json").is_file() and (ws / "project.json").is_file():
            info = json.loads((ws / "image.json").read_text(encoding="utf-8"))
            if info.get("xbe_sha256") != sha:
                raise S.StageError(f"{ws} is a workspace of another XBE (sha256 {str(info.get('xbe_sha256'))[:12]}, the disc's "
                                   f"{sha[:12]})", [f"a workspace of this disc at {ws}"], f"move {ws} away, then run again")
            reused.append("workspace")
        elif ws.exists() and any(ws.iterdir()):
            raise S.StageError(f"{ws} holds files but no image.json and project.json: an earlier extract stopped part way",
                               [f"{ws} removed"], f"delete {ws} (it holds only that extract), then run again")
        else:
            _x, _img, info = catalog_inputs.write_image(xpath, ws)
        ords = info["thunk"]["ordinals"]
        kinds = collections.Counter(kernel_exports.EXPORTS.get(o, ("", "unknown"))[1] for o in ords)
        assert sum(kinds.values()) == len(ords), "a kernel import was not counted"
        note = self.game_data(ctx, image, dv, reused)
        data = ctx.project / "game-data"
        return {"numbers": {"image bytes": info["image_size"], "base": hex(info["base"]), "entry": hex(info["entry"]),
                            "sections": len(info["sections"]), "libraries": len(info["libs"]), "kernel imports": len(ords),
                            "kernel imports with a named stub": kinds["code"], "kernel data imports": kinds["data"],
                            "kernel ordinals not known": kinds["unknown"], "game-data": note},
                "paths": {"workspace": str(ws), "image": str(ws / "image.bin"), **({"game-data": str(data)} if data.exists() else {})},
                "message": ("reused " + ", ".join(reused) if reused else "extracted") + f"; image {info['image_size']} bytes from "
                           f"{info['base']:#x}, {len(info['sections'])} sections, {len(ords)} kernel imports ({kinds['code']} with "
                           f"a named stub, {kinds['data']} data, {kinds['unknown']} not known); game-data: {note}",
                "next": [] if data.exists() or dv["numbers"].get("input", "").startswith("loose") else [
                    f"The disc's files ({dv['numbers'].get('GB')} GB) are not extracted: over the 5 GB limit (CLAUDE.md)"]}

    @staticmethod
    def game_data(ctx, image, dv, reused):
        if kind_of(image) != "iso":
            return "none (a loose XBE: the files beside it are not copied)"
        n, total = dv["numbers"].get("files") or 0, (dv["numbers"].get("GB") or 0) * 2**30
        if total > S.ASSET_LIMIT:
            return f"not extracted ({total / 2**30:.1f} GB, over the 5 GB limit)"
        data = ctx.project / "game-data"
        have = sum(1 for q in data.rglob("*") if q.is_file()) if data.exists() else 0
        if data.exists() and have == n:
            reused.append("game-data")
            return f"{n} files"
        if data.exists():
            raise S.StageError(f"{data} holds {have} of the disc's {n} files: an earlier extract stopped part way",
                               [f"{data} removed"], f"delete {data} (disc data only), then run again")
        import xiso
        with xiso.Disc(image) as d:
            for p, s, size in disc_files(ctx, image):
                d._write(s, size, data / p)
        return f"{n} files"
