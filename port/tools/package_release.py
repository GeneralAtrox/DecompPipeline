r"""The release ZIP of a kit port: port.exe, the DLLs beside it and its texture packs, laid out as Phangrade extracts and
runs them (port.exe at the top, packs in packs/<folder>, where pvr/pvr_pack.c looks).

    python package_release.py --exe port/build/x86/port.exe --out MyGame-port-win32-v0.1.0.zip
        [--game-pack port/packs/pad_icons] [--pack "Sharp text=C:/art/sharp_font/pack"]...

--game-pack: the pack game.json's texture_pack names, under its own folder name. --pack NAME=DIR: an optional pack the
player can choose (Display > Texture pack), which must carry a NOTICE.txt crediting the owners of what it holds. A
pack takes only index.txt, the images the index names and NOTICE.txt, so nothing else in its folder can ship by
mistake. A game's fonts in fonts\ beside the exe (with their OFL licences) go in as they are. No disc data, code image
(a Saturn port's image.bin) or save goes in: the player's own disc is set up by --setup-only. Publishing is Phangrade's
scripts/publish-release.ps1, which signs this ZIP; run its check-port.ps1 on the build first.

It also writes SHA256SUMS beside the ZIP and the game's .work/release/record.json {tag, files, prerelease}, which the Game
Monitor reads to build the publish-release.ps1 command (step 8). The tag is --tag, else the vX.Y.Z... in the ZIP's name;
a tag with a dash (v0.1.3-preview) is a prerelease unless --no-prerelease. The game folder is --game-dir, else three
folders above the exe (<game>/port/build/x86/port.exe).

Nearest existing: Phangrade's scripts/publish-release.ps1 - it signs and uploads a ZIP it is given and makes none, and
no kit tool makes one.
"""
import argparse
import hashlib
import json
import pathlib
import re
import sys
import zipfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import texture_pack as tp  # noqa: E402

RESERVED = {"on", "off"}  # what --texture-pack takes as words
FONTS = {".ttf", ".otf"}  # fonts\ beside the exe, which a game's own code loads (AutoOnboard place_fonts)


def pack_files(name, folder, notice):
    """(archive name, source file) for a pack; raises ValueError if it is not fit to ship. A NOT_FOR_RELEASE.txt in the
    folder stops it: the pack holds art whose owner hasn't been settled, for the player's own copy only."""
    if (pathlib.Path(folder) / "NOT_FOR_RELEASE.txt").is_file():
        raise ValueError(f"pack {name}: {folder} is marked NOT_FOR_RELEASE.txt: " + (pathlib.Path(folder) / "NOT_FOR_RELEASE.txt").read_text(encoding="utf-8").strip())
    folder = pathlib.Path(folder)
    if name in RESERVED or not name or any(c in name for c in "/\\:#=&"):
        raise ValueError(f"pack name {name!r}: --texture-pack would not read it as a folder of packs/")
    images = sorted(set(tp.read_index(folder).values()))  # raises on an unknown variant word
    wanted = ["index.txt"] + images + (["NOTICE.txt"] if notice else [])
    missing = [f for f in wanted if not (folder / f).is_file()]
    if missing:
        raise ValueError(f"pack {name}: {folder} has no {', '.join(missing)}")
    wanted += [f + ".mips" for f in images if (folder / (f + ".mips")).is_file()]  # stored mip chains (port.exe --pack-mips)
    return [(f"packs/{name}/{f}", folder / f) for f in wanted]


def package(exe, out, game_pack=None, packs=()):
    """Writes the ZIP; returns the names in it."""
    exe = pathlib.Path(exe)
    if not exe.is_file():
        raise ValueError(f"no {exe}")
    files = [(exe.name, exe)] + [(p.name, p) for p in sorted(exe.parent.glob("*.dll"))]
    files += [(f"fonts/{p.name}", p) for p in sorted(exe.parent.glob("fonts/*")) if p.suffix.lower() in FONTS
              or p.name.upper().startswith("OFL")]  # a game's own fonts and their licences (Dragon Force's clearer text)
    named = set()
    if game_pack:
        game_pack = pathlib.Path(game_pack)
        named.add(game_pack.name)
        files += pack_files(game_pack.name, game_pack, notice=False)
    for name, folder in packs:
        if name in named:
            raise ValueError(f"pack name {name} used twice")
        named.add(name)
        files += pack_files(name, folder, notice=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for arc, src in files:
            z.write(src, arc)
    return [arc for arc, _ in files]


def write_record(out, game_dir, tag=None, prerelease=None):
    """SHA256SUMS beside the ZIP and <game_dir>/.work/release/record.json; returns the record."""
    out = pathlib.Path(out).resolve()
    game_dir = pathlib.Path(game_dir).resolve()
    if not tag:
        m = re.search(r"-(v\d[\w.\-+]*)\.zip$", out.name)
        if not m:
            raise ValueError(f"no version in {out.name}: name it ...-port-win32-vX.Y.Z.zip or pass --tag")
        tag = m.group(1)
    sums = out.with_name("SHA256SUMS")
    sums.write_text(f"{hashlib.sha256(out.read_bytes()).hexdigest()}  {out.name}\n", encoding="utf-8", newline="\n")
    rel = lambda p: str(p.relative_to(game_dir)) if p.is_relative_to(game_dir) else str(p)
    rec = {"tag": tag, "files": [rel(out), rel(sums)], "prerelease": ("-" in tag) if prerelease is None else prerelease}
    d = game_dir / ".work" / "release"
    d.mkdir(parents=True, exist_ok=True)
    (d / "record.json").write_text(json.dumps(rec, indent=2) + "\n", encoding="utf-8")
    return rec


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--exe", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--game-pack")
    ap.add_argument("--pack", action="append", default=[], metavar="NAME=DIR")
    ap.add_argument("--tag", help="release version tag; default: the vX.Y.Z in the ZIP's name")
    ap.add_argument("--no-prerelease", action="store_true", help="a dashed tag is a prerelease unless this is given")
    ap.add_argument("--game-dir", help="the game folder; default: three above the exe")
    a = ap.parse_args(argv)
    try:
        if any("=" not in p for p in a.pack):
            raise ValueError("--pack takes NAME=DIR")
        names = package(a.exe, a.out, a.game_pack, [tuple(p.split("=", 1)) for p in a.pack])
        gd = a.game_dir or pathlib.Path(a.exe).resolve().parents[3]
        rec = write_record(a.out, gd, a.tag, False if a.no_prerelease else None)
        print(f"release record: {pathlib.Path(gd) / '.work' / 'release' / 'record.json'} ({rec['tag']}, prerelease={rec['prerelease']})")
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(f"{a.out}: {len(names)} files")
    return 0


if __name__ == "__main__":
    sys.exit(main())
