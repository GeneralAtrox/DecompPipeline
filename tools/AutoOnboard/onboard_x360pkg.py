"""Xbox Live Arcade packages (STFS: magic LIVE / PIRS / CON) for onboard_x360.py's disc and extract stages. The package
has no file extension, so it is found by its magic bytes, and a game still packed in a .7z is unpacked first (7-Zip) into
<project>/.work/onboard/pkg. The reader is targets/xbox360_ppc/tools/stfs.py; this only finds the file and carries its
file list and extraction to the stages the way xiso.Disc does for a disc.

Nearest existing: tools/AutoOnboard/onboard_x360.py - the stages themselves, which use this for an Arcade title; it is
kept apart so each file stays under the 400-line cap.
"""
import os
import pathlib
import shutil
import subprocess

import onboard_stages as S

MAGICS = (b"LIVE", b"PIRS", b"CON ")
PACKED = (".7z",)
INNER = (".iso", ".xex")  # a disc game's .7z holds its image (every retail disc archive here: one .iso beside a text file)
SEVENZIP = ("7z", "7zz", "7za", "7zr")  # Ubuntu's 7zip package: 7zz (and 7z by alternatives); p7zip: 7z, 7za
UNPACK_S = 1800


def sniff(path):
    """The STFS magic of a file ('LIVE', 'PIRS', 'CON') or None."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(4)
    except OSError:
        return None
    return head.decode("ascii").strip() if head in MAGICS else None


def sevenzip(ctx):
    """7-Zip: config.local.json "sevenzip" (machine_setup writes it on a server), else 7z / 7zz / 7za / 7zr on PATH, else Program Files."""
    named = S.config_local(ctx.tool).get("sevenzip")
    if named and pathlib.Path(named).is_file():
        return str(named)
    found = next((w for w in map(shutil.which, SEVENZIP) if w), None)
    return found or next((str(p) for p in (pathlib.Path(os.environ.get("ProgramFiles", "")) / "7-Zip" / "7z.exe",) if p.is_file()), None)


def inside(out):
    """([STFS packages], [disc images or XEXes]) among the files under out."""
    files = [p for p in out.rglob("*") if p.is_file()] if out.is_dir() else []
    return [p for p in files if sniff(p)], [p for p in files if p.suffix.lower() in INNER]


def unpack(ctx, archive):
    """(file, kind) of the game inside a .7z: an STFS package ('package') or a disc image / XEX ('disc'), unpacked once into
    .work/onboard/pkg (a finished earlier unpack is kept)."""
    out = ctx.project / S.STATE_DIR / "pkg"
    pkgs, discs = inside(out)
    if not (pkgs or discs):
        exe = sevenzip(ctx)
        if not exe:
            raise S.StageError(f"{archive.name} is a .7z and 7-Zip is not on this machine", ["7z (7zz, 7za) or 7z.exe"], "install 7-Zip")
        if out.exists():
            shutil.rmtree(out)  # an earlier unpack that stopped part way holds only this archive's files
        out.mkdir(parents=True)
        try:
            r = subprocess.run([exe, "x", "-y", f"-o{out}", str(archive)], capture_output=True, timeout=UNPACK_S)
        except subprocess.TimeoutExpired as e:
            raise S.StageError(f"unpacking {archive.name} took over {UNPACK_S} s", ["the unpacked package"], "run again") from e
        if r.returncode:
            raise S.StageError(f"7-Zip exited {r.returncode} on {archive.name}", ["a good .7z"], "a fresh copy of the archive")
        pkgs, discs = inside(out)
    if len(pkgs) + len(discs) != 1:
        raise S.StageError(f"{archive.name} holds {len(pkgs)} STFS packages and {len(discs)} disc images", ["exactly one Xbox Live Arcade "
                           "package or one disc image"], "the archive of one game")
    return (pkgs[0], "package") if pkgs else (discs[0], "disc")


def find_input(ctx, suffixes):
    """(image, kind): the disc .iso / bare .xex (kind 'disc'), or an STFS package (kind 'package') given by --disc, found
    by magic in the project root, or inside a .7z there."""
    if ctx.disc:
        p = pathlib.Path(ctx.disc).resolve()
        if p.suffix.lower() in PACKED:
            return unpack(ctx, p)
        return (p, "package") if p.is_file() and sniff(p) else (S.find_image(ctx, suffixes), "disc")
    root = [p for p in sorted(ctx.project.iterdir()) if p.is_file()]
    have = [p for p in root if p.suffix.lower() in suffixes]
    if have:
        return S.find_image(ctx, suffixes), "disc"
    pk = [(p, "package") for p in root if p.suffix.lower() not in PACKED and sniff(p)] + [unpack(ctx, p) for p in root if p.suffix.lower() in PACKED]
    if len(pk) > 1:
        raise S.StageError(f"{len(pk)} game inputs in {ctx.project}", ["one disc image or package"], "pass --disc PATH")
    return pk[0] if pk else (S.find_image(ctx, suffixes), "disc")


class Package:
    """What the stages use of xiso.Disc: entries() as (path, offset, size, is_dir) and extract(path, out)."""

    def __init__(self, ctx, path):
        S.import_tools(ctx, "xbox360_ppc")
        import stfs
        self.err = stfs.PackageError
        self.pkg = stfs.Package(path)
        self.magic = self.pkg.magic.decode("ascii").strip()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.pkg.fh.close()

    def entries(self):
        return [(e["path"], 0, e["size"], e["dir"]) for e in self.pkg.files]

    def extract(self, path, out):
        out = pathlib.Path(out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(self.pkg.read(self.pkg.find(path)))

    def executables(self):
        return [p for p, _o, _s, d in self.entries() if not d and p.lower().endswith((".xex", ".exe"))]


def stfs_error(ctx):
    """stfs.PackageError, for an except clause."""
    S.import_tools(ctx, "xbox360_ppc")
    import stfs
    return stfs.PackageError
