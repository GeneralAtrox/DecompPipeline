"""Convert Dolphin FIFO recordings and run GameCube GpuPack comparisons.

Nearest existing: port/tools/gpu_oracle.py - compares normalized captures but has no GameCube FIFO importer.
"""
import argparse
import hashlib
import json
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "port" / "tools"))
import gpu_oracle  # noqa: E402
import gpu_schema  # noqa: E402
from gc_dff_export import DFF_FRAME, DFF_HEADER, DFF_UPDATE, export_dff  # noqa: E402
from gc_dolphin_ref import configured_dolphin, dolphin_ref  # noqa: E402
from gc_replay_build import build  # noqa: E402

SCENES = ("logic", "cull", "lighting", "uv", "blend", "tev", "tev_multi", "texgen", "fog",
          "efb_tile", "early_z", "dst_alpha", "strip_scissor")


def write_pack(root, fifo, blobs=(), *, game="gc", scene="xfb", frame=0, capture_offset=0):
    """Write big-endian GX commands and ordered (address, bytes, FIFO offset) updates."""
    root = Path(root)
    (root / "mem").mkdir(parents=True, exist_ok=True)
    (root / "stream.bin").write_bytes(fifo)
    records = []
    for i, (addr, data, offset) in enumerate(blobs):
        name = f"mem/{addr:08x}_{i:05d}.bin"
        (root / name).write_bytes(data)
        records.append(dict(name=name, addr=f"0x{addr:08x}", size=len(data),
                            sha256=hashlib.sha256(data).hexdigest(), fifo_offset=offset))
    manifest = dict(format="gpu_pack_v1", console="gamecube", game=game, scene=scene, frame=frame,
                    width=640, height=480, stream="stream.bin", blobs=records)
    if capture_offset:
        manifest["capture_offset"] = capture_offset
    (root / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return root


def cp(reg, value):
    return struct.pack(">BBI", 8, reg, value)


def bp(reg, value):
    return struct.pack(">BI", 0x61, (reg << 24) | (value & 0xFFFFFF))


def xf(reg, values):
    return struct.pack(f">BHH{len(values)}I", 0x10, len(values) - 1, reg, *values)


def _block(data, offset, size):
    if offset > len(data) or size > len(data) - offset:
        raise ValueError("DFF section is outside the file")
    return data[offset:offset + size]


def _registers(data, header, index, limit):
    address, count = header[index:index + 2]
    if count > limit:
        raise ValueError("DFF register block is too large")
    return struct.unpack(f"<{count}I", _block(data, address, count * 4))


def _initial_fifo(data, header):
    result = bytearray()
    for index, value in enumerate(_registers(data, header, 5, 256)):
        if value:
            result += cp(index, value)
    for address, index, limit in ((0, 7, 4096), (0x1000, 9, 88)):
        values = _registers(data, header, index, limit)
        if values:
            result += xf(address, values)
    regs = _registers(data, header, 3, 256)
    for index, value in enumerate(regs):
        if value and index not in (0x45, 0x47, 0x48, 0x52, 0x65, 0x66, 0xFE):
            result += bp(index, value)
    if len(regs) > 0xFE and regs[0xFE]:
        result += bp(0xFE, regs[0xFE])
    return result


def _dff_frame(data, list_at, index, stream, blobs):
    header = _block(data, list_at + index * DFF_FRAME.size, DFF_FRAME.size)
    fifo_at, fifo_len, _, _, updates_at, count = DFF_FRAME.unpack(header)
    start = len(stream)
    stream += _block(data, fifo_at, fifo_len)
    updates = _block(data, updates_at, count * DFF_UPDATE.size)
    last = 0
    for position, addr, offset, n, kind in DFF_UPDATE.iter_unpack(updates):
        if not last <= position <= fifo_len or kind not in (1, 2, 4, 8):
            raise ValueError("DFF memory update has an invalid position or type")
        if kind == 8:
            if addr + n > 0x100000:
                raise ValueError("DFF TMEM update is outside texture memory")
            addr += 0x10000004
        blobs.append((addr, _block(data, offset, n), start + position))
        last = position


def import_dff(source, out, *, frame=0, game=None, scene="dff"):
    """Convert a Dolphin GameCube DFF to a pack, retaining earlier frames as warmup.

    The header and table layouts follow Dolphin's FifoDataFile interchange format.
    Version 4 added TMEM and version 6 added the disc ID. DFF has no initial EFB pixels.
    """
    data = Path(source).read_bytes()
    header = DFF_HEADER.unpack(_block(data, 0, DFF_HEADER.size))
    magic, version, loader = header[:3]
    list_at, frames, flags, tmem_at, tmem_size, mem1, _, game_id = header[11:]
    if magic != 0x0D01F1F0 or not 2 <= version <= 6 or loader > 6 or flags & 1:
        raise ValueError("expected a GameCube DFF version 2 through 6")
    if version >= 5 and mem1 != 0x01800000:
        raise ValueError("DFF uses a non-retail MEM1 size")
    if not 0 <= frame < frames:
        raise ValueError(f"DFF frame index must be in [0, {frames})")
    game_id = game_id.split(b"\0", 1)[0].decode("ascii", errors="replace")
    game = game or (game_id if version >= 6 and gpu_schema.SLUG.fullmatch(game_id) else "gc")
    if not gpu_schema.SLUG.fullmatch(game):
        raise ValueError("game must be a slug")
    stream = _initial_fifo(data, header)
    blobs = []
    if version >= 4 and tmem_size:
        if tmem_size > 0x100000:
            raise ValueError("DFF texture memory size is invalid")
        blobs.append((0x10000000, _block(data, tmem_at, tmem_size), 0))
    for index in range(frame):
        _dff_frame(data, list_at, index, stream, blobs)
    capture_offset = len(stream)
    _dff_frame(data, list_at, frame, stream, blobs)
    return write_pack(out, stream, blobs, game=game, scene=scene, frame=frame, capture_offset=capture_offset)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    build_cmd = commands.add_parser("build")
    build_cmd.add_argument("--exe", required=True, type=Path)
    dff = commands.add_parser("import-dff")
    dff.add_argument("source", type=Path)
    dff.add_argument("out", type=Path)
    dff.add_argument("--frame", type=int, default=0)
    dff.add_argument("--game")
    dff.add_argument("--scene", default="dff")
    exporter = commands.add_parser("export-dff", help="write a Dolphin v6 FIFO log")
    exporter.add_argument("pack", type=Path)
    exporter.add_argument("out", type=Path)
    dolphin = commands.add_parser("dolphin-ref", help="dump the last XFB using headless Dolphin Software Renderer")
    dolphin.add_argument("source", type=Path, help="DFF file or GameCube pack directory")
    dolphin.add_argument("--out", required=True, type=Path)
    dolphin.add_argument("--dolphin", type=Path, help="Dolphin installation directory or executable")
    dolphin.add_argument("--timeout", type=float, default=60)
    synthetic = commands.add_parser("synthetic", help="write a test FIFO and its NumPy reference")
    synthetic.add_argument("scene", choices=SCENES)
    synthetic.add_argument("--pack", required=True, type=Path)
    synthetic.add_argument("--ref", required=True, type=Path)
    for action in ("replay", "bisect"):
        command = commands.add_parser(action)
        for flag in ("pack", "ref", "out", "replay-exe"):
            command.add_argument(f"--{flag}", type=Path, required=True)
        command.add_argument("--ref-prefixes", type=Path)
        command.add_argument("--repair-dir", type=Path)
    a = parser.parse_args(argv)
    if a.command == "build":
        print(build(a.exe))
    elif a.command == "import-dff":
        try:
            print(import_dff(a.source, a.out, frame=a.frame, game=a.game, scene=a.scene))
        except (OSError, ValueError) as exc:
            parser.error(str(exc))
    elif a.command == "export-dff":
        try:
            notes = set()
            print(export_dff(a.pack, a.out, notes=notes))
            for note in sorted(notes):
                print(note, file=sys.stderr)
        except (OSError, ValueError) as exc:
            parser.error(str(exc))
    elif a.command == "dolphin-ref":
        try:
            result = dolphin_ref(a.source, a.out, configured=configured_dolphin(ROOT, a.dolphin), timeout=a.timeout)
        except (OSError, ValueError) as exc:
            parser.error(str(exc))
        print(json.dumps(result, indent=2))
        return {"ok": 0, "unavailable": 3, "error": 1}[result["status"]]
    elif a.command == "synthetic":
        from gc_gpu_scenes import make_scene

        make_scene(a.scene).save(a.pack, a.ref, a.scene)
    else:
        args = [a.command, "--warp"]
        for arg in ("pack", "ref", "out", "replay_exe", "ref_prefixes", "repair_dir"):
            if value := getattr(a, arg):
                args += ["--" + arg.replace("_", "-"), str(value)]
        return gpu_oracle.main(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
