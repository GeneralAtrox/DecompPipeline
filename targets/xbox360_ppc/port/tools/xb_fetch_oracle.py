"""Packed Xenos fetch fixtures using the kit's native decoders and converted HLSL.

The field encodings and signed repeating fraction mode follow the Xenos facts in Xenia's gpu/ucode.h and gpu/xenos.h
(see data/NOTICE-xenia.txt). Texture fixtures use point filtering and explicitly supplied mip levels.

Nearest existing: xb_shader_oracle.py checks shader arithmetic with preconverted vertices and a constant fake texel.
"""
import ctypes as ct
import itertools
import pathlib
import shutil
import struct
import subprocess
import sys
import tempfile

import numpy as np

import shader_convert as sc
import xb_shader_ref as ref
from xb_shader_warp import harness, release

RUNTIME = pathlib.Path(__file__).resolve().parents[1] / "runtime"
IDENTITY = (0, 1, 2, 3)
FORMATS = {6: (8, 8, 8, 8), 7: (10, 10, 10, 2), 25: (16, 16), 31: (16, 16),
           32: (16, 16, 16, 16), 57: (32, 32, 32)}
ENDIAN = ((0, 1, 2, 3), (1, 0, 3, 2), (3, 2, 1, 0), (2, 3, 0, 1))


def source(file, first, last):
    """Take a contiguous decoder block from its enclosing runtime translation unit."""
    s = (RUNTIME / file).read_text(encoding="utf-8")
    start = s.index(first)
    return s[start:s.index(last, start)]


def build_native(where):
    """Build the production primitives with only guest memory and shader binding replaced."""
    text = r"""
#include <windows.h>
#include <math.h>
#include <stdint.h>
#include <string.h>
#include "xb_xenos_gamma.h"
typedef uint32_t u32;
static const unsigned char *tc_base;
static u32 rd32(u32 at) { u32 raw; memcpy(&raw, tc_base + at, 4); return _byteswap_ulong(raw); }
#define XB_D3D_HEADERS_2417
"""
    text += source("xb_d3d_th.h", "static float half_value", "/* 0 for a draw to skip")
    text += source("xb_d3d_vconv.h", "typedef struct { u32 src, base", "/* XB_VTX_CONV")
    text += source("xb_d3d_v2417.h", "typedef struct { u32 src, fmt", "/* The lowest and highest")
    text += source("xb_d3d_tex.h", "static u32 rgb565", "/* The 16 texels")
    text += source("xb_d3d_texel.h", "typedef struct { u32 sh[4]", "static u64 texture_view_key")
    text += r"""
__declspec(dllexport) int vertex(const unsigned char *data, u32 w1, int mode, unsigned count, float *out)
{
    unsigned i, fmt = (w1 >> 16) & 63, t = (w1 >> 12) & 3;
    VxPlan plan = {0};
    V7Plan old_plan = {0};
    InitOnceExecuteOnce(&s_vx_once, vx_tables, NULL, NULL);
    plan.fmt = old_plan.fmt = fmt;
    plan.t = old_plan.t = t;
    plan.nc = fmt == 57 ? 3 : fmt == 25 || fmt == 31 ? 2 : 4;
    tc_base = data;
    for (i = 0; i < count; ++i) {
        if (mode == 1) vx_decode(&plan, i * 16, out + i * 4);
        else if (mode == 2) v7_decode(&old_plan, i * 16, out + i * 4);
        else if (mode == 3) {
            if (!fetch_adjusted(i * 16, w1, out + i * 4)) return 0;
        } else if (!fetch_components(i * 16, w1, out + i * 4)) return 0;
    }
    return 1;
}
__declspec(dllexport) u32 texture(const unsigned char *data, u32 fmt, u32 endian, u32 swz, u32 f0,
                                  unsigned count, void *out)
{
    XbSwz plan;
    unsigned i, bpb = fmt == 2 ? 1 : fmt == 4 ? 2 : 4, signed_lanes = xenos_sign_mask(f0, swz, 1);
    tc_base = data;
    swz_init(&plan, swz);
    for (i = 0; i < count; ++i) {
        if (signed_lanes) texel_signed((float *)out + i * 4, fmt, bpb, i * bpb, endian, swz, signed_lanes);
        else ((u32 *)out)[i] = swz_apply(&plan, texel_c(fmt, bpb, i * bpb, endian));
    }
    return xenos_gamma_mask(f0, swz) | (xenos_sign_mask(f0, swz, 2) << 4);
}
"""
    src = where / "fetch.c"
    src.write_text(text, encoding="utf-8")
    args = ["cl", "/nologo", "/LD", "/W4", "/WX", "/O2", "/I" + str(RUNTIME), src.name]
    if shutil.which("cl"):
        cmd = args
    else:
        root = RUNTIME.parents[3]
        sys.path.insert(0, str(root))
        from core import toolcfg

        cfg = toolcfg.load(root)
        vcvars = toolcfg.need(cfg, "vcvars")
        script = where / "build.bat"
        script.write_text('@echo off\ncall "%s" %s >nul\nif errorlevel 1 exit /b 1\n%s\n' %
                          (vcvars, " ".join(toolcfg.vcvars_args(cfg)), subprocess.list2cmdline(args)), encoding="ascii")
        cmd = ["cmd", "/d", "/c", str(script)]
    ran = subprocess.run(cmd, cwd=where, capture_output=True, text=True, timeout=60,
                         creationflags=subprocess.CREATE_NO_WINDOW)
    if ran.returncode:
        raise RuntimeError(ran.stdout + ran.stderr)
    lib = ct.CDLL(str(where / "fetch.dll"))
    lib.vertex.argtypes = (ct.c_char_p, ct.c_uint, ct.c_int, ct.c_uint, ct.c_void_p)
    lib.texture.argtypes = (ct.c_char_p, ct.c_uint, ct.c_uint, ct.c_uint, ct.c_uint, ct.c_uint, ct.c_void_p)
    return lib


def swizzled(select):
    return sum(s << (3 * i) for i, s in enumerate(select))


def vdata(fmt, n):
    """Words in guest memory order, with extrema and independently seeded component patterns."""
    bits = FORMATS[fmt]
    rng = np.random.default_rng(fmt)
    if fmt in (31, 32, 57):
        special = (0, -0.0, 1, -1, 0.5, -0.5, 2**-20, -2**-20, 1024, -1024)
        vals = rng.uniform(-512, 512, (n, len(bits))).astype("<f4" if fmt == 57 else "<f2")
        vals[:len(special)] = np.column_stack([np.roll(special, i) for i in range(len(bits))])
        raw = vals.view("<u4" if fmt == 57 else "<u2")
    else:
        raw = np.column_stack([rng.integers(0, 1 << w, n) for w in bits])
        for i, w in enumerate(bits):
            half = 1 << (w - 1)
            raw[:6, i] = np.roll([0, 1, half - 1, half, half + 1, 2 * half - 1], i)
    packed = bytearray()
    for row in raw.tolist():
        if fmt == 57:
            packed.extend(struct.pack(">4I", *row, 0))
        elif sum(bits) > 32:
            packed.extend(struct.pack(">4I", row[0] | row[1] << 16, row[2] | row[3] << 16, 0, 0))
        else:
            packed.extend(struct.pack(">4I", sum(v << sum(bits[:i]) for i, v in enumerate(row)), 0, 0, 0))
    return bytes(packed), raw


def vertex_answer(fmt, raw, signed, integer, exponent):
    out = np.tile(np.array((0, 0, 0, 1), np.float32), (len(raw), 1))
    for i, w in enumerate(FORMATS[fmt]):
        v = raw[:, i]
        if fmt == 57:
            v = v.view("<f4")
        elif fmt in (31, 32):
            v = v.view("<f2")
        else:
            v = v.astype(np.int64)
            if signed:
                v = np.where(v < 2**(w - 1), v, v - 2**w)
            if not integer:
                v = np.maximum(-1, v / (2**(w - int(signed)) - 1))
        out[:, i] = np.ldexp(v.astype(np.float32), exponent)
    return out


def vertex_cases(native, warp, oracle):
    const = np.zeros((256, 4), np.float32)
    n = oracle.N
    for fmt in FORMATS:
        data, raw = vdata(fmt, n)
        flags = list(itertools.product((0, 1), repeat=2)) if fmt in (6, 7, 25) else [(0, 0)]
        modes = ("base", "2417") if fmt == 7 else ("base", "planned", "2417")
        for (signed, integer), exponent in itertools.product(flags, (0, -3, 2)):
            dst = (2, 5, 0, 3) if exponent == 2 else IDENTITY
            # Select explicit constants for lanes absent from the packed format.
            dst = tuple(s if s < len(FORMATS[fmt]) or s >= 4 else 5 if s == 3 else 4 for s in dst)
            w1 = swizzled(dst) | signed << 12 | integer << 13 | fmt << 16 | (exponent & 63) << 24
            fetch = (1 << 19, w1, 4)
            if sc.fetch_fields(fetch)["exp_adjust"] != exponent:
                raise AssertionError("decoded vertex exponent differs from the fixture")
            export = oracle.alu(0, 50, 62, 15, export=1, regs=(0, 63, 0))
            sh = sc.Shader(oracle.container([fetch, export], 0x1000, fetch_slots=(0,), kind="vs"))
            code, msg = warp.compile(harness(sh, sh.hlsl()))
            if code is None:
                raise RuntimeError(msg)
            expected = vertex_answer(fmt, raw, signed, integer, exponent)
            expected = np.column_stack([expected[:, s] if s < 4 else np.full(n, s == 5, np.float32) for s in dst])
            for mode in modes:
                decoded = np.empty((n, 4), np.float32)
                patched = mode == "base" and exponent != 0
                index = {"base": 3 if patched else 0, "planned": 1, "2417": 2}[mode]
                if not native.vertex(data, w1, index, n, decoded.ctypes.data):
                    raise RuntimeError("native vertex decoder refused format %d" % fmt)
                feed = np.zeros((n, 16, 4), np.float32)
                if patched:
                    feed[:, 0] = np.column_stack([decoded[:, s] if s < 4 else np.full(n, s == 5, np.float32) for s in dst])
                    sh = sc.Shader(oracle.container([fetch, export], sc.MADE, fetch_slots=(0,), kind="vs"))
                    patched_code, msg = warp.compile(harness(sh, sh.hlsl()))
                    if patched_code is None:
                        raise RuntimeError(msg)
                else:
                    feed[:, 0] = decoded
                got = warp.run(patched_code if patched else code, const, oracle.KIT, feed)[:, 0]
                yield "fmt=%d signed=%d integer=%d exp=%d %s" % (fmt, signed, integer, exponent, mode), expected, got


def decode_texel(raw, fmt, endian, selectors, signs):
    storage = bytes(raw[i] for i in ENDIAN[endian])
    out = []
    bpb = {2: 1, 4: 2, 6: 4}[fmt]
    for at in range(0, 4, bpb):
        sample = storage[at:at + bpb]
        widths = (8, 8, 8, 8)
        if fmt == 2:
            v = sample * 4
        elif fmt == 4:
            word = int.from_bytes(sample, "little")
            v, widths = (word >> 11, (word >> 5) & 63, word & 31, 1), (5, 6, 5, 1)
        else:
            v = sample
        channels = []
        for i, (c, w) in enumerate(zip(v, widths)):
            u = c / ((1 << w) - 1)
            if signs[i] == 1:
                c = c if c < 1 << (w - 1) else c - (1 << w)
                u = max(-1.0, c / ((1 << (w - 1)) - 1))
            elif signs[i] == 2:
                u = 2 * u - 1
            elif signs[i] == 3:
                q = u * 255
                u = (q if q < 64 else 2*q - 64 if q < 96 else 4*q - 256 if q < 192 else 8*q - 1024) / 1024
            channels.append(u)
        out.append([channels[s] if s < 4 else float(s == 5) for s in selectors])
    return out


def tex_levels(native, fmt, endian, selectors, signs):
    rng = np.random.default_rng(121)
    f0 = sum(sign << (2 + 2 * i) for i, sign in enumerate(signs))
    bpb = {2: 1, 4: 2, 6: 4}[fmt]
    expected, actual = [], []
    for size in (4, 2, 1):
        n = size * size
        raw = rng.integers(0, 256, (max(1, n * bpb // 4), 4), dtype=np.uint8)
        if size == 4 and fmt == 6:
            raw[:4] = [[0, 63, 192, 255], [64, 95, 128, 127], [96, 191, 0, 129], [192, 255, 32, 128]]
        signed = any(s < 4 and signs[s] == 1 for s in selectors)
        decoded = np.empty((size, size, 4), np.float32 if signed else np.uint8)
        mask = native.texture(raw.tobytes(), fmt, endian, swizzled(selectors), f0, n, decoded.ctypes.data)
        actual.append(decoded)
        decoded_ref = [v for word in raw for v in decode_texel(list(map(int, word)), fmt, endian, selectors, signs)]
        expected.append(np.array(decoded_ref[:n], dtype=np.float32).reshape(size, size, 4))
    return expected, actual, mask


def texture_cases(native, warp, oracle):
    n = oracle.N
    feed = np.zeros((n, 16, 4), np.float32)
    t = np.arange(n)
    feed[:, 0, 0] = ((t % 4) + 0.5) / 4
    feed[:, 0, 1] = (((t // 4) % 4) + 0.5) / 4
    feed[:, 1, 0] = t // 16 - 1
    feed[:, 2] = (0.35, -0.5, 0.8, 0.9)
    const = np.zeros((256, 4), np.float32)
    levels = [(0, 0, 0), (0, 1, 0), (1, 0, 0), (1, 1, 0), (1, 0, -16), (0, 1, 16)]
    fixtures = [(f, e, IDENTITY, (0, 0, 0, 0)) for f, e in itertools.product((2, 4, 6), range(4))]
    fixtures += [(6, 2, (2, 3, 0, 5), (3, 0, 3, 0)), (6, 1, (3, 2, 4, 0), (2, 0, 1, 3))]
    for computed, register, bias in levels:
        dst = (3, 4, 7, 0) if register else IDENTITY
        fetch = (1 | 2 << 12 | 1 << 28, swizzled(dst) | computed << 28 | register << 29, 1 << 14 | (bias & 127) << 2)
        set_lod = (24 | 1 << 5, 0, 0)
        export = oracle.alu(0, 50, 0, 15, export=1, regs=(2, 63, 0))
        sh = sc.Shader(oracle.container([set_lod, fetch, export], 0x1000, fetch_slots=(0, 1)))
        code, msg = warp.compile(harness(sh, sh.hlsl(), sampled=True))
        if code is None:
            raise RuntimeError(msg)
        for fmt, endian, selectors, signs in fixtures:
            expected, actual, masks = tex_levels(native, fmt, endian, selectors, signs)

            def sample(f, coords, lod_reg):
                if (f["computed_lod"], f["register_lod"], f["lod_bias"]) != (computed, register, bias / 16):
                    raise AssertionError("decoded texture LOD fields differ from the fixture")
                lod = computed + (lod_reg if register else 0) + bias / 16
                level = expected[int(np.clip(np.floor(lod + 0.5), 0, len(expected) - 1))]
                u, v = np.clip(np.floor(np.asarray(coords[:2]) * len(level)), 0, len(level) - 1).astype(int)
                return level[v, u]

            want = np.array([ref.run(sh, v, const, [0] * 8, {0: sample})[0]["c0"] for v in feed])
            kit = bytearray(oracle.KIT)
            struct.pack_into("<I", kit, 32, masks & 15)
            struct.pack_into("<I", kit, 96, masks >> 4)
            texture = warp.texture(actual, fmt=2 if actual[0].dtype == np.float32 else 28)
            try:
                got = warp.run(code, const, bytes(kit), feed, texture=texture)[:, 0]
            finally:
                release(*texture)
            yield "fmt=%d endian=%d signs=%s computed=%d register=%d bias=%d" % (
                fmt, endian, "".join(map(str, signs)), computed, register, bias), want, got


def run(warp, oracle):
    # The DLL lives outside the worktree. Unload it before Windows removes the build directory.
    with tempfile.TemporaryDirectory(prefix="xb-fetch-") as tmp:
        native = build_native(pathlib.Path(tmp))
        try:
            success = True
            for label, cases, tol in (("VFETCH", vertex_cases(native, warp, oracle), 1e-6),
                                      ("TFETCH", texture_cases(native, warp, oracle), 1 / 255 + 1e-6)):
                total = passed = 0
                failures = []
                for case, want, got in cases:
                    ok = np.all(np.isclose(want, got, rtol=1e-6, atol=tol, equal_nan=True), axis=1)
                    total += len(ok)
                    passed += int(ok.sum())
                    if not np.all(ok):
                        i = np.flatnonzero(~ok)[0]
                        failures.append((case, len(ok) - int(ok.sum()), i, want[i], got[i]))
                print("%s: %d/%d invocations passed, %d failing cases" % (label, passed, total, len(failures)))
                for case, count, i, want, got in failures[:8]:
                    print("  %s: %d failed; invocation %d: expected %s, got %s" % (case, count, i, want, got))
                if len(failures) > 8:
                    print("  ... %d additional failing cases" % (len(failures) - 8))
                success &= passed == total
            return success
        finally:
            import _ctypes
            _ctypes.FreeLibrary(native._handle)
