"""The Xbox GPU oracle: builds xbp_gpu_replay.exe, reads and writes gpu_pack_v1 packs of D3D8 calls, replays them and
draws them with the clean-room NV2A reference (xbp_gpu_ref.py).

usage: py -3.12 xbp_gpu_oracle.py build [--exe PATH]
       py -3.12 xbp_gpu_oracle.py replay --pack DIR --out DIR [--max-draw N] [--exe PATH]
       py -3.12 xbp_gpu_oracle.py reference --pack DIR --out DIR [--max-draw N]

Nearest existing: targets/dreamcast_sh4/tools/dc_gpu_oracle.py - the Dreamcast's PowerVR packs and replay, not D3D8 calls.
"""

import argparse
import hashlib
import json
import os
import struct
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
PORT = ROOT / "port"
RUNTIME = ROOT / "targets/xbox_x86/port/runtime"
DEFAULT_EXE = ROOT / ".work/xbp_gpu/xbp_gpu_replay.exe"
MAGIC = b"XBGPU1\0\0"
sys.path.insert(0, str(PORT / "tools"))
import build_native  # noqa: E402

KIT = ("xbp_d3d.c", "xbp_d3d_push.c", "xbp_d3d_push_vtx.c", "xbp_d3d_res.c", "xbp_d3d_state.c", "xbp_d3d_draw.c", "xbp_d3d_vsh.c", "xbp_d3d_query.c",
       "xbp_d3d_block.c", "xbp_d3d_gpu.c", "xbp_d3d_tex.c",
       "xbp_d3d_shot.c", "xbp_d3d_fcap.c", "xbp_d3d_pack.c", "xbp_mem.c", "xbp_gpu_replay.c")
BASE = ("frame_capture.c", "present_device.c", "present.c", "present_aspect.c", "path_utf8.c", "port_log.c", "scene_host.c")
LIBS = ("d3d11.lib", "dxgi.lib", "dxguid.lib", "d3dcompiler.lib", "bcrypt.lib", "ole32.lib", "windowscodecs.lib", "shell32.lib",
        "user32.lib")


def build(exe=DEFAULT_EXE, source=None):
    """Compile the kit's D3D8 and the base into the replay (/W4 /WX). source: another copy of the runtime folder."""
    exe = Path(exe).resolve()
    run = Path(source).resolve() if source else RUNTIME
    obj = exe.parent / "obj_xbp"
    obj.mkdir(parents=True, exist_ok=True)
    (obj / "port_config.h").write_text('#define PORT_GAME_ID "replay"\n', encoding="ascii")
    paths = [obj, run, PORT / "runtime", PORT / "base", ROOT / "targets/xbox_x86/runtime"]
    flags = ["/nologo", "/W4", "/WX", "/std:c11", "/O2", "/fp:strict", "/MT", "/Gy", "/utf-8", "/DWIN32_LEAN_AND_MEAN",
             "/D_CRT_SECURE_NO_WARNINGS", "/DXBP_GPU_REPLAY", *("/I" + str(p) for p in paths)]
    sources = [run / n for n in KIT] + [Path(__file__).resolve().parent / "xbp_gpu_replay_host.c"] + [PORT / "base" / n for n in BASE]
    vc = build_native.vcvars64(64)
    ok, lines = build_native.cl_step(vc, "compile_xbp", flags + ["/MP8", "/c", "/Fo" + str(obj) + "\\"] + [str(s) for s in sources],
                                     exe.parent, 180)
    if not ok:
        raise RuntimeError("\n".join(lines))
    ok, lines = build_native.cl_step(vc, "link_xbp", ["/nologo", "/Fe" + str(exe)] + [str(obj / (s.stem + ".obj")) for s in sources],
                                     exe.parent, 90, ["/link", "/OPT:REF", "/WX", *LIBS])
    if not ok:
        raise RuntimeError("\n".join(lines))
    return exe


def replay(exe, pack, out, max_draw=None, timeout=60):
    """Run the replay on WARP; returns (returncode, stderr)."""
    cmd = [str(Path(exe).resolve()), "--pack", str(pack), "--out", str(out), "--warp"]
    if max_draw is not None:
        cmd += ["--max-draw", str(max_draw)]
    env = {**os.environ, "SDL_AUDIODRIVER": "dummy", "SDL_AUDIO_DRIVER": "dummy"}
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, creationflags=0x08000000, env=env)
    if p.returncode == 0:
        _meta(Path(out), "self_replay_roundtrip", "xbp_d3d11_warp", max_draw)
    return p.returncode, p.stderr


def write_pack(pack, calls, blobs, frame=1, size=(640, 480), game="synthetic", scene="scene"):
    """A pack with no state snapshot: calls are (name, args[, ecx, edx]); blobs {physical address: bytes}."""
    pack = Path(pack)
    (pack / "mem").mkdir(parents=True, exist_ok=True)
    out = bytearray(MAGIC + struct.pack("<10I", 1, frame, size[0], size[1], 0, 0xFFFFFFFF, len(calls), 0, 0, 0))
    for call in calls:
        name, args = call[0].encode(), list(call[1]) + [0] * (8 - len(call[1]))
        ecx, edx = (call[2], call[3]) if len(call) > 2 else (0, 0)
        out += struct.pack("<I", len(name)) + name + b"\0" * (-len(name) % 4)
        out += struct.pack("<10I", ecx & 0xFFFFFFFF, edx & 0xFFFFFFFF, *[a & 0xFFFFFFFF for a in args]) + struct.pack("<I", 0)
    (pack / "stream.bin").write_bytes(bytes(out))
    entries = []
    for addr, data in sorted(blobs.items()):
        name = f"mem/{addr:08x}.bin"
        (pack / name).write_bytes(data)
        entries.append({"name": name, "addr": f"0x{addr:08x}", "size": len(data), "sha256": hashlib.sha256(data).hexdigest()})
    manifest = {"format": "gpu_pack_v1", "console": "xbox", "game": game, "scene": scene, "frame": frame, "width": size[0],
                "height": size[1], "stream": "stream.bin", "blobs": entries}
    (pack / "manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")


def read_pack(pack):
    """(manifest, header dict, calls [(name, ecx, edx, args, patches)], memory bytearray of 64 MB with the blobs)."""
    pack = Path(pack)
    manifest = json.loads((pack / "manifest.json").read_text(encoding="utf-8"))
    data = (pack / manifest["stream"]).read_bytes()
    if data[:8] != MAGIC:
        raise ValueError("not an Xbox GPU pack stream")
    v = struct.unpack_from("<10I", data, 8)
    if v[0] != 1 or (v[5] != 0xFFFFFFFF and v[5] > 512):
        raise ValueError("unsupported Xbox GPU pack version or vertex shader count")
    head = dict(version=v[0], frame=v[1], width=v[2], height=v[3], xd_size=v[4], vsh_count=v[5], calls=v[6])
    at = 48 + v[4] + (0 if v[5] == 0xFFFFFFFF else 3072 + v[5] * 2440)
    if at > len(data):
        raise ValueError("truncated Xbox GPU pack snapshot")
    head["state"] = data[48:at]
    mem = bytearray(0x04000000)
    for b in manifest["blobs"]:
        blob = (pack / b["name"]).read_bytes()
        if hashlib.sha256(blob).hexdigest() != b["sha256"]:
            raise ValueError(f"blob {b['name']} differs from its sha256")
        a = int(b["addr"], 16)
        mem[a:a + len(blob)] = blob
    calls = []
    for _ in range(v[6]):
        (n,) = struct.unpack_from("<I", data, at)
        name = data[at + 4:at + 4 + n].decode()
        at += 4 + n + (-n % 4)
        regs = struct.unpack_from("<11I", data, at)
        at += 44
        patches = []
        for _ in range(regs[10]):
            a, ln = struct.unpack_from("<2I", data, at)
            patches.append((a, data[at + 8:at + 8 + ln]))
            at += 8 + ln + (-ln % 4)
        calls.append((name, regs[0], regs[1], list(regs[2:10]), patches))
    return manifest, head, calls, mem


def missing_pixel_constants(manifest, head, calls):
    """Locate the first constant read missing reliable call-time bytes."""
    legacy = 0 < head["xd_size"] < 1912
    spans = [(int(blob["addr"], 16), int(blob["size"])) for blob in manifest["blobs"]]
    for index, (name, _, _, args, patches) in enumerate(calls):
        spans.extend((addr, len(data)) for addr, data in patches)
        if name == "D3DDevice_SetPixelShaderConstant" and args[0] < 8 and 0 < args[2] <= 8 - args[0]:
            # Other reads can incidentally cover the same address, but older writers
            # never recorded updates made between those reads and this call.
            if legacy:
                return index
            start, size = args[1] & 0x03FFFFFF, args[2] * 16
            known = set()
            for addr, length in spans:
                known.update(range(max(start, addr), min(start + size, addr + length)))
            if len(known) != size:
                return index
    return None


def _meta(out, kind, renderer, max_draw):
    metadata = dict(console="xbox", verification_kind=kind, renderer=renderer, max_draw=max_draw)
    (out / "oracle_meta.json").write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")


def reference(pack, out, max_draw=None):
    import xbp_gpu_ref

    out = Path(out)
    rows = []
    img = xbp_gpu_ref.render_pack(pack, max_draw=max_draw, records=rows)
    out.mkdir(parents=True, exist_ok=True)
    xbp_gpu_ref.write_png(out / "final.png", img)
    xbp_gpu_ref.write_png(out / "pass_000.png", img)
    (out / "frame.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    _meta(out, "independent_oracle", "nv2a_numpy", max_draw)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("command", choices=("build", "replay", "reference"))
    ap.add_argument("--exe", default=str(DEFAULT_EXE))
    ap.add_argument("--pack")
    ap.add_argument("--out")
    ap.add_argument("--max-draw", type=int)
    a = ap.parse_args(argv)
    if a.command == "build":
        print(build(a.exe))
        return 0
    if not a.pack or not a.out:
        ap.error("--pack and --out are needed")
    if a.command == "replay":
        rc, err = replay(a.exe, a.pack, a.out, a.max_draw)
        print(err.strip() or f"replayed into {a.out}")
        return rc
    reference(a.pack, a.out, a.max_draw)
    print(f"reference drawn into {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
