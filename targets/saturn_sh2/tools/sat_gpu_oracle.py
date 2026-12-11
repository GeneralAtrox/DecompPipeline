"""sat_gpu_oracle.py: the Saturn's GpuOracle adapter. Builds sat_gpu_replay.exe (port/saturn/tools/sat_gpu_replay.c: the
kit's own VDP1 and VDP2 renderers, CPU and GPU, and the base's frame capture, no game code), replays a gpu_pack_v1 with it
(--gpu: the GPU renderer a play run shows, sat_gpu_hlsl.c's ps_v1, ps_v2 and ps_comp on a WARP device), draws the same
pack with the integer reference (port/saturn/tools/sat_ref_vdp1.py, sat_ref_vdp2.py) and compares them exactly: VDP1's
framebuffer word for word (vdp1_fb.bin), pass_000.png and pass_001.png dot for dot, and the frame.jsonl draw records.
The verdict goes to <out>/oracle.json (gpu_oracle_result_v1) for the scorecard and port/tools/gpu_oracle.py to read.

  py -3.12 targets/saturn_sh2/tools/sat_gpu_oracle.py build [--out DIR] [--plant NAME]
  py -3.12 targets/saturn_sh2/tools/sat_gpu_oracle.py check --pack DIR [--exe EXE] [--out DIR] [--max-draw M] [--gpu [--vdp2 soft]]
  py -3.12 targets/saturn_sh2/tools/sat_gpu_oracle.py bisect --pack DIR [--exe EXE] [--out DIR] [--gpu]
  exit 0 match, 1 differs, 2 could not run, 3 unsupported: the reference does not model the pack's VDP2 picture, so
  pass_001 was not compared ("ok" false, "status" "unsupported"; never a match for the scorecard's Gate 2)

--plant NAME builds the exe from a copy of the kit's sources with one fault planted (PLANTS: the VDP1/VDP2 priority tie,
the Gouraud clamp, the user clip, the colour offset's sign, the window area, line scroll, the RBG0 matrix, ps_v2's word
read): the checks must catch each (tests/test_sat_gpu_oracle.py), as
they must the kit's own GPU plants (GPU_PLANTS: --vdp1-plant and --vdp2-plant, passed to the replay with --gpu).
bisect finds the first VDP1 drawing command after which the replay's framebuffer differs from the reference's, by
--max-draw halving (each replay takes milliseconds).

Nearest existing: port/tools/gpu_oracle.py (Card G1, the console-free runner and scorecard) - it runs a console's
adapter and does not know the Saturn's chips; port/saturn/sat_v2p.c's --vdp2 check - compares the GPU compose with the
kit's own CPU one inside a game run, not with an independent reference.
"""
import argparse
import json
import pathlib
import subprocess
import sys
import tempfile

import numpy as np

TOOL = pathlib.Path(__file__).resolve().parents[3]
KIT = TOOL / "port" / "saturn"
sys.path.insert(0, str(KIT / "tools"))
import sat_gpu_pack  # noqa: E402
import sat_ref_vdp1  # noqa: E402
import sat_ref_vdp2  # noqa: E402

KIT_C = ["sat_fcap.c", "sat_fcap_v2.c", "sat_fcap_pack.c", "sat_vdp1.c", "sat_vdp1_list.c", "sat_vdp2.c", "sat_vdp2_rot.c", "sat_vdp2_win.c",
         "sat_v1g.c", "sat_v1g_rec.c", "sat_v2g.c", "sat_v2p.c", "sat_gpu_hlsl.c", "none/sat_hooks_none.c"]
TOOL_C = ["sat_gpu_replay.c", "sat_gpu_stubs.c", "sat_gpu_warp.c"]
FLAGS = ["/nologo", "/O1", "/fp:strict", "/W4", "/WX", "/MT", "/GS-", "/D_CRT_SECURE_NO_WARNINGS", "/DNOMINMAX", "/DWIN32_LEAN_AND_MEAN"]  # build_saturn.py's (its CXX_FLAGS reach the C files too)
PLANTS = {  # name: (file, the kit's text, the fault)
    "priority": ("sat_vdp2.c", "if (t->best < 0 || p > t->pb)", "if (t->best < 0 || p >= t->pb)"),
    "gouraud_clamp": ("sat_vdp1.c", "r = r < 0 ? 0 : r > 31 ? 31 : r, gr = gr < 0 ? 0 : gr > 31 ? 31 : gr, b = b < 0 ? 0 : b > 31 ? 31 : b;",
                      "r &= 31, gr &= 31, b &= 31;"),
    "user_clip": ("sat_vdp1.c", "if (clipm & 2u) {", "if (0) {"),
    "offset_sign": ("sat_vdp2.c", "g_off[k / 3][k % 3] -= 0x100;", "g_off[k / 3][k % 3] = 0x100 - g_off[k / 3][k % 3];"),
    "window_area": ("sat_vdp2_win.c", "int w0 = e0 ? in0 ^ (int)(ctrl & 1u) : logic", "int w0 = e0 ? in0 : logic"),
    "line_scroll_add": ("sat_vdp2_win.c", "(vw(a + 2u) >> 8)) + p[n].scx;", "(vw(a + 2u) >> 8));"),
    "rbg0_matrix": ("sat_vdp2_rot.c", "l->xsp = (g_r.a * xs + g_r.b * ys + g_r.c * zs) >> 16;", "l->xsp = (g_r.a * xs + g_r.c * zs) >> 16;"),
    "vw2_two_bytes": ("sat_gpu_hlsl.c", "uint vw2(uint a) { a &= 0x7fffeu; uint d = v2ram.Load(a & ~3u), h = (a & 2u) != 0u ? d >> 16 : d & 0xffffu; return ((h & 0xffu) << 8) | (h >> 8); }",
                      "uint vw2(uint a) { return (vb2(a) << 8) | vb2(a + 1u); }"),  # the ps_v2 fault this oracle found (--gpu)
}
GPU_PLANTS = {  # the kit's own GPU faults (sat_v1g.c --vdp1-plant, sat_v2p.c --vdp2-plant): name: (replay arguments, the pass it shows in)
    "v1_extra_pixels": (["--vdp1-plant", "1"], "vdp1_fb"), "v1_blend": (["--vdp1-plant", "2"], "vdp1_fb"),
    "comp_dot": (["--vdp1-plant", "3"], "pass_001"), "v2_priority": (["--vdp2-plant", "1"], "pass_001"),
    "v2_ratio": (["--vdp2-plant", "2"], "pass_001"), "v2_window": (["--vdp2-plant", "3"], "pass_001"),
}


def vcvars():
    """(vcvars32.bat, its arguments) as build_saturn.py takes them, or None."""
    sys.path[:0] = [str(TOOL), str(TOOL / "port" / "tools")]  # core.toolcfg, game_config
    try:
        import game_config  # noqa: E402
        from core import toolcfg  # noqa: E402
        vc = game_config.vcvars32()
        return (vc, toolcfg.vcvars_args(game_config.toolchain())) if vc else None
    except Exception:  # noqa: BLE001 - no toolchain config on this machine: the caller says so
        return None


def build(out=None, plant=None):
    """sat_gpu_replay.exe in out (a temp folder by default), rebuilt when a source is newer; plant: a PLANTS fault."""
    out = pathlib.Path(out or pathlib.Path(tempfile.gettempdir()) / "sat_gpu_replay" / (plant or "clean"))
    out.mkdir(parents=True, exist_ok=True)
    exe = out / "sat_gpu_replay.exe"
    srcs = [KIT / n for n in KIT_C] + [KIT / "tools" / n for n in TOOL_C]
    if plant:
        f, old, new = PLANTS[plant]
        text = (KIT / f).read_text(encoding="utf-8")
        if text.count(old) != 1:
            raise RuntimeError(f"plant {plant}: {f} no longer holds {old!r} once (update PLANTS)")
        (out / "src").mkdir(exist_ok=True)
        (out / "src" / f).write_text(text.replace(old, new), encoding="utf-8")
        srcs = [out / "src" / f if s.name == f else s for s in srcs]
    deps = srcs + list(KIT.glob("*.h")) + list((KIT / "tools").glob("*.h")) + [TOOL / "port" / "base" / "frame_capture.c"]
    if exe.is_file() and exe.stat().st_mtime > max(p.stat().st_mtime for p in deps):
        return exe
    vc = vcvars()
    if not vc:
        raise RuntimeError("no 32-bit Visual Studio environment (VCVARS32 or config.local.json vcvars)")
    inc = [KIT / "tools", KIT, TOOL / "port" / "base", TOOL / "targets" / "saturn_sh2" / "runtime"]
    cl = ["cl"] + FLAGS + ["/I" + str(i) for i in inc] + [str(s) for s in srcs] + [str(TOOL / "port" / "base" / "frame_capture.c"),
                                                                                 "/Fo" + str(out) + "\\", "/Fe" + str(exe), "/link", "user32.lib", "kernel32.lib", "d3d11.lib"]
    bat = out / "build.bat"
    bat.write_text(f'@echo off\r\ncall "{vc[0]}" {" ".join(vc[1])} >nul\r\nif errorlevel 1 exit /b 1\r\n{subprocess.list2cmdline(cl)}\r\n', encoding="ascii")
    r = subprocess.run(["cmd", "/c", str(bat)], capture_output=True, text=True, timeout=600)
    if r.returncode or not exe.is_file():
        raise RuntimeError(f"sat_gpu_replay build failed:\n{r.stdout}{r.stderr}")
    return exe


def replay(exe, pack_dir, out_dir, max_draw=0, warp=False, repack=None, gpu_args=()):
    """Runs the exe on a pack (warp: the GPU renderer on WARP, gpu_args: its --vdp2 / plant arguments); its summary.json."""
    cmd = [str(exe), "--pack", str(pack_dir), "--out", str(out_dir)] + (["--max-draw", str(max_draw)] if max_draw else [])
    cmd += (["--gpu", *gpu_args] if warp else []) + (["--repack", str(repack)] if repack else [])
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    if r.returncode:
        raise RuntimeError(f"sat_gpu_replay exit {r.returncode}: {r.stderr.strip()}")
    return json.loads((pathlib.Path(out_dir) / "summary.json").read_text(encoding="utf-8"))


def reference(pack, cut=0):
    fb, drawn = sat_ref_vdp1.draw(pack, cut)
    frame, unsupported = sat_ref_vdp2.compose(pack, fb)
    return {"fb": fb, "drawn": drawn, "view": sat_ref_vdp2.v1_view(pack, fb), "frame": frame, "unsupported": unsupported}


def _png(path):
    w, h, rows = sat_gpu_pack.read_png(path)
    return np.frombuffer(b"".join(rows), dtype=np.uint8).reshape(h, w, 4)


def _diff(a, b):
    """{"diff": count, "first": [x, y] of the first differing dot} of two same-shape arrays (h, w[, c])."""
    if a.shape != b.shape:
        return {"diff": -1, "shape": [list(a.shape), list(b.shape)]}
    bad = (a != b) if a.ndim == 2 else (a != b).any(axis=-1)
    ys, xs = np.nonzero(bad)
    return {"diff": int(bad.sum()), "first": [int(xs[0]), int(ys[0])] if len(xs) else None}


def compare(cand, pack, cut=0, ref=None):
    """The replay's output folder against the reference for pack; the verdict, also written to cand/oracle.json."""
    cand = pathlib.Path(cand)
    ref = ref or reference(pack, cut)
    fb_bytes = (cand / "vdp1_fb.bin").read_bytes()
    fb_dtype = np.uint8 if pack.v1_reg[1] & 1 else ">u2"
    fb = np.frombuffer(fb_bytes, dtype=fb_dtype).reshape(256, -1)
    fb_ref = np.asarray(ref["fb"], dtype=">u2").view(fb_dtype).reshape(256, -1)
    recs = [json.loads(line) for line in (cand / "frame.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    draws = sum(1 for r in recs if r.get("k") == "draw" and r.get("pass_id") == 0)
    passes = {"vdp1_fb": _diff(fb, fb_ref),
              "pass_000": _diff(_png(cand / "pass_000.png"), ref["view"])}
    if ref["unsupported"]:
        passes["pass_001"] = {"skipped": "the reference does not model: " + ", ".join(ref["unsupported"])}
    else:
        f = ref["frame"].astype(np.int64)
        rgba = np.stack([(f >> 16) & 255, (f >> 8) & 255, f & 255, np.full_like(f, 255)], axis=-1).astype(np.uint8)
        passes["pass_001"] = _diff(_png(cand / "pass_001.png"), rgba)
    same = all(p.get("diff", 0) == 0 for p in passes.values()) and draws == ref["drawn"]
    status = "differs" if not same else "unsupported" if ref["unsupported"] else "match"
    res = {"format": "gpu_oracle_result_v1", "console": "saturn", "game": pack.game, "scene": pack.scene, "ok": status == "match",
           "status": status, "max_draw": cut,
           "passes": passes, "records": {"vdp1_draws": draws, "reference_draws": ref["drawn"], "total": len(recs)},
           "reference": "port/saturn/tools/sat_ref_vdp1.py + sat_ref_vdp2.py (integer)"}
    (cand / "oracle.json").write_text(json.dumps(res, indent=2) + "\n", encoding="utf-8")
    return res


def check(exe, pack_dir, out_dir, max_draw=0, gpu=False, gpu_args=()):
    summary = replay(exe, pack_dir, out_dir, max_draw, gpu, gpu_args=gpu_args)
    res = compare(out_dir, sat_gpu_pack.read_pack(pack_dir), max_draw)
    res["renderer"] = summary["renderer"]
    (pathlib.Path(out_dir) / "oracle.json").write_text(json.dumps(res, indent=2) + "\n", encoding="utf-8")
    return res


def bisect(exe, pack_dir, out_dir, gpu=False):
    """The first VDP1 drawing command (1-based) whose drawing makes the framebuffers differ; 0 when they never do."""
    pack, out = sat_gpu_pack.read_pack(pack_dir), pathlib.Path(out_dir)

    def bad(m):
        replay(exe, pack_dir, out / f"cut{m}", m, gpu)
        return compare(out / f"cut{m}", pack, m)["passes"]["vdp1_fb"]["diff"] != 0
    n = sat_ref_vdp1.draw(pack)[1] + 64  # commands the walk numbers: the drawn ones and any it skips
    if not bad(n):
        return 0
    lo, hi = 0, n  # good at lo (0 = none: a cut of 0 is the whole list, so lo starts as a known-good empty prefix)
    while hi - lo > 1:
        mid = (lo + hi) // 2
        lo, hi = (lo, mid) if bad(mid) else (mid, hi)
    return hi


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("what", choices=("build", "check", "bisect"))
    ap.add_argument("--pack")
    ap.add_argument("--exe")
    ap.add_argument("--out")
    ap.add_argument("--plant", choices=sorted(PLANTS))
    ap.add_argument("--max-draw", type=int, default=0)
    ap.add_argument("--gpu", action="store_true", help="the kit's GPU renderer on WARP (sat_v1g.c, sat_v2p.c, sat_v2g.c, sat_gpu_hlsl.c)")
    ap.add_argument("--vdp2", choices=("gpu", "soft"), help="with --gpu: the planes on the GPU (default) or the CPU")
    a = ap.parse_args(argv)
    try:
        if a.what == "build":
            print(build(a.out, a.plant))
            return 0
        if not a.pack:
            ap.error("--pack is needed")
        exe = pathlib.Path(a.exe) if a.exe else build()
        out = pathlib.Path(a.out or tempfile.mkdtemp(prefix="sat_gpu_oracle_"))
        if a.what == "bisect":
            first = bisect(exe, a.pack, out, a.gpu)
            print(f"first differing VDP1 draw: {first}" if first else "no VDP1 draw differs")
            return 1 if first else 0
        res = check(exe, a.pack, out, a.max_draw, a.gpu, ["--vdp2", a.vdp2] if a.vdp2 else [])
        print(json.dumps(res["passes"]), "OK" if res["ok"] else res["status"].upper(), out / "oracle.json")
        return 0 if res["ok"] else 3 if res["status"] == "unsupported" else 1
    except (RuntimeError, ValueError, OSError) as e:
        print(f"sat_gpu_oracle: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
