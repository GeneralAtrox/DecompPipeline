"""Synthetic Xbox GPU packs for the oracle's checks: a textured quad (swizzled A8R8G8B8 and R5G6B5, linear A8R8G8B8), a
VP1.1 program transforming a vertex buffer, alpha blending and a depth test. Every edge falls on whole pixels and every
texture maps one texel to one pixel, so the replay and the reference meet within rounding.

Nearest existing: tests/test_dc_gpu_oracle.py's scenes - Dreamcast TA lists, not D3D8 calls.
"""

import struct

import numpy as np

import xbp_gpu_raster
import xbp_gpu_vp

PP, OUT_PTR, TEX, TEX_DATA, VB, VB_DATA, DECL, FUNC, CONSTS, HANDLE = (0x100000, 0x100010, 0x110000, 0x200000, 0x120000,
                                                                       0x300000, 0x130000, 0x140000, 0x150000, 0x160000)


def f32(x):
    return struct.unpack("<I", struct.pack("<f", x))[0]


def rs(method, value):
    return ("D3DDevice_SetRenderState_Simple", [], method, value)


def tss(stage, state, value):
    return ("D3DDevice_SetTextureStageStateNotInline", [stage, state, value])


def start(clear=0xFF203040, zenable=0):
    calls = [("Direct3D_CreateDevice", [0, 1, 0, 0, PP, OUT_PTR]), ("D3DDevice_SetRenderState_CullMode", [0]),
             ("D3DDevice_SetRenderState_ZEnable", [zenable]), ("D3DDevice_Clear", [0, 0, 0xF3, clear, f32(1.0), 0])]
    return calls, {PP: struct.pack("<2I", 640, 480)}


def diffuse_stage():
    return [tss(0, 12, 2), tss(0, 14, 0), tss(0, 16, 2), tss(0, 18, 0)]


def quad(x0, y0, x1, y1, color=0xFFFFFFFF, z=0.5, uv=(0.0, 0.0, 1.0, 1.0)):
    """Four XYZRHW | DIFFUSE | TEX1 vertices (28 bytes each) of a screen rectangle"""
    u0, v0, u1, v1 = uv
    pts = ((x0, y0, u0, v0), (x1, y0, u1, v0), (x1, y1, u1, v1), (x0, y1, u0, v1))
    return b"".join(struct.pack("<4fI2f", x, y, z * 16777215.0, 1.0, color, u, v) for x, y, u, v in pts)


def draw_quad(calls, blobs, at, data, fvf=0x144):
    blobs[at] = data
    calls += [("D3DDevice_SetVertexShader", [fvf]), ("D3DDevice_DrawVerticesUP", [8, 4, at, len(data) // 4])]


def pattern(w, h):
    y, x = np.mgrid[0:h, 0:w]
    return np.stack([(x * 255 // max(w - 1, 1)), (y * 255 // max(h - 1, 1)), ((x ^ y) * 37) & 255, 255 - x - y], -1).astype(np.uint32)


def texture_scene(kind):
    """kind: 'swizzled' (A8R8G8B8 64x64), 'r565' (R5G6B5 32x32, swizzled) or 'linear' (LIN_A8R8G8B8 64x32, pitch 256)"""
    calls, blobs = start()
    w, h = {"swizzled": (64, 64), "r565": (32, 32), "linear": (64, 32), "mirror": (32, 16)}[kind]
    img = pattern(w, h)
    if kind == "r565":
        v = (img[..., 0] >> 3) << 11 | (img[..., 1] >> 2) << 5 | img[..., 2] >> 3
        data, code, bpp = v.astype("<u2"), 0x05, 2
    else:
        data, code, bpp = (img[..., 3] << 24 | img[..., 0] << 16 | img[..., 1] << 8 | img[..., 2]).astype("<u4"), 0x06, 4
    if kind == "linear":
        code, size = 0x12, (w - 1) | (h - 1) << 12 | (w * bpp // 64 - 1) << 24
        raw = data.tobytes()
    else:
        size = 0
        flat = np.zeros(w * h, data.dtype)
        flat[xbp_gpu_raster.swizzle_index(w, h).reshape(-1)] = data.reshape(-1)
        raw = flat.tobytes()
    fmt = 1 | 2 << 4 | code << 8 | 1 << 16 | (w.bit_length() - 1) << 20 | (h.bit_length() - 1) << 24
    blobs[TEX] = struct.pack("<6I", 0x00040001, TEX_DATA, 0, fmt, size, 0)
    blobs[TEX_DATA] = raw
    calls += [tss(0, 12, 2), tss(0, 14, 2), tss(0, 16, 2), tss(0, 18, 2), tss(0, 0, 3), tss(0, 1, 3),
              ("D3DDevice_SetTexture", [0, TEX])]
    if kind == "mirror":
        calls += [tss(0, 0, 2)]
        draw_quad(calls, blobs, VB_DATA, quad(96, 64, 96 + w * 2, 64 + h * 2, uv=(-1, -1, 1, 1)))
    else:
        draw_quad(calls, blobs, VB_DATA, quad(96, 64, 96 + w, 64 + h))
    return calls, blobs


def vp11_scene(viewport=None):
    """A vertex buffer through a VP1.1 program: oPos = v0 x c[0..3], oD0 = v3 x c[4], oT0 = v9 (API registers, slots 96+)"""
    calls, blobs = start()
    prog = [("dp4", "nop", ("o", "pos", "x"), ("v", 0, "xyzw", 0), ("c", 96, "xyzw", 0), None),
            ("dp4", "nop", ("o", "pos", "y"), ("v", 0, "xyzw", 0), ("c", 97, "xyzw", 0), None),
            ("dp4", "nop", ("o", "pos", "z"), ("v", 0, "xyzw", 0), ("c", 98, "xyzw", 0), None),
            ("dp4", "nop", ("o", "pos", "w"), ("v", 0, "xyzw", 0), ("c", 99, "xyzw", 0), None),
            ("mul", "nop", ("o", "d0", "xyzw"), ("v", 3, "xyzw", 0), ("c", 100, "xyzw", 0), None),
            ("mov", "nop", ("o", "t0", "xy"), ("v", 9, "xyzw", 0), None, None)]
    blobs[FUNC] = xbp_gpu_vp.assemble(prog)
    blobs[DECL] = struct.pack("<5I", 0x20000000, 0x40320000, 0x40400003, 0x40220009, 0xFFFFFFFF)
    rows = [(200, 0, 0, 300), (0, 200, 0, 140), (0, 0, 0, 0.5 * 16777215.0), (0, 0, 0, 1), (1.0, 0.5, 0.25, 1.0)]
    blobs[CONSTS] = struct.pack("<20f", *[x for r in rows for x in r])
    colors = (0xFFFF0000, 0xFF00FF00, 0xFF0000FF, 0xFFFFFFFF)
    blobs[VB_DATA] = b"".join(struct.pack("<3fI2f", x, y, 0.0, c, x, y) for (x, y), c in zip(((0, 0), (1, 0), (1, 1), (0, 1)), colors))
    blobs[VB] = struct.pack("<3I", 0x00000001, VB_DATA, 0)
    calls += diffuse_stage() + [("D3DDevice_CreateVertexShader", [DECL, FUNC, HANDLE, 0]),
                                ("D3DDevice_SetVertexShaderConstant", [0, CONSTS, 5]), ("D3DDevice_SetVertexShader", [0x00010001]),
                                ("D3DDevice_SetStreamSource", [0, VB, 24])]
    if viewport:
        blobs[0x170000] = struct.pack("<4I2f", *viewport, 0.0, 1.0)
        calls.append(("D3DDevice_SetViewport", [0x170000]))
    calls.append(("D3DDevice_DrawVertices", [8, 0, 4]))
    return calls, blobs


def small_dxt_scene():
    """Draw three two-by-two textures, exposing DXT1/3/5 alpha over the clear color."""
    calls, blobs = start()
    calls += [rs(0x304, 1), rs(0x344, 0x302), rs(0x348, 0x303),
              tss(0, 12, 2), tss(0, 14, 2), tss(0, 16, 2), tss(0, 18, 2), tss(0, 0, 3), tss(0, 1, 3)]
    colors = struct.pack("<HHI", 0x001F, 0xF800, 0x00000E04)
    blocks = ((0x0C, colors), (0x0E, b"\x8f\x00\x40\x00" + bytes(4) + colors),
              (0x0F, bytes((50, 200)) + (0x7E008).to_bytes(6, "little") + colors))
    for i, (code, data) in enumerate(blocks):
        res, tex_data, x = TEX + i * 32, TEX_DATA + i * 32, 96 + i * 8
        fmt = 1 | 2 << 4 | code << 8 | 1 << 16 | 1 << 20 | 1 << 24
        blobs[res] = struct.pack("<6I", 0x00040001, tex_data, 0, fmt, 0, 0)
        blobs[tex_data] = data
        calls.append(("D3DDevice_SetTexture", [0, res]))
        draw_quad(calls, blobs, VB_DATA + i * 128, quad(x, 64, x + 2, 66))
    return calls, blobs


def blend_scene():
    calls, blobs = start(0xFF102030)
    calls += diffuse_stage()
    draw_quad(calls, blobs, VB_DATA, quad(100, 100, 300, 300, 0xFF80C040), fvf=0x44)
    calls += [rs(0x304, 1), rs(0x344, 0x302), rs(0x348, 0x303), rs(0x350, 0x8006)]
    draw_quad(calls, blobs, VB_DATA + 0x1000, quad(200, 200, 400, 400, 0x40FF0000), fvf=0x44)
    return calls, blobs


def depth_scene():
    calls, blobs = start(0xFF000000, zenable=1)
    calls += diffuse_stage() + [rs(0x354, 0x203), rs(0x35C, 1)]
    draw_quad(calls, blobs, VB_DATA, quad(100, 100, 300, 300, 0xFFFF0000, z=0.25), fvf=0x44)
    draw_quad(calls, blobs, VB_DATA + 0x1000, quad(200, 200, 400, 400, 0xFF00FF00, z=0.75), fvf=0x44)
    draw_quad(calls, blobs, VB_DATA + 0x2000, quad(50, 250, 450, 280, 0xFF0000FF, z=0.5), fvf=0x44)
    return calls, blobs


def font_quad_scene():
    """Paletted glyph atlas, two NV2A combiners and the ClubWired premultiplied blend state."""
    calls, blobs = start(0xFF19344D)
    size = 32
    pal, pal_data, ps = 0x180000, 0x190000, 0x1A0000
    fmt = 1 | 2 << 4 | 0x0B << 8 | 1 << 16 | 5 << 20 | 5 << 24
    blobs[TEX] = struct.pack("<6I", 0x00040001, TEX_DATA, 0, fmt, 0, 0)
    # Three coverage levels. The transparent area deliberately has white RGB.
    atlas = np.zeros((size, size), dtype=np.uint8)
    atlas[6:26, 6:26] = 1
    atlas[9:23, 9:23] = 2
    indices = xbp_gpu_raster.swizzle_index(size, size)
    swizzled = np.zeros(size * size, dtype=np.uint8)
    swizzled[indices] = atlas
    blobs[TEX_DATA] = swizzled.tobytes()
    blobs[pal] = struct.pack("<3I", 0x00030001, pal_data, 0)
    blobs[pal_data] = struct.pack("<256I", 0x00FFFFFF, 0x70FFFFFF, 0xFFFFFFFF, *([0] * 253))

    # PSAlphaInputs, PSRGBInputs and destination words encode the two multiplications.
    definition = [0] * 60
    definition[0:2] = [0xD4D81010, 0xDCD91010]
    definition[26:28] = [0xC0, 0xC0]
    definition[34:36] = [0xC4C80000, 0xCCDC0000]
    definition[45:47] = [0xC0, 0xC0]
    definition[53:55] = [2, 0x81]
    blobs[ps] = struct.pack("<63I", 1, 1, ps + 12, *definition)
    calls += [("D3DDevice_SetTexture", [0, TEX]), ("D3DDevice_SetPalette", [0, pal]),
              ("D3DDevice_SetPixelShader", [ps]), rs(0x300, 1), rs(0x33C, 0x206), rs(0x340, 0),
              rs(0x304, 1), rs(0x344, 1), rs(0x348, 0x303)]
    draw_quad(calls, blobs, VB_DATA, quad(96, 64, 96 + size, 64 + size, color=0xC030E0A0))
    calls.append(("D3DDevice_SetPixelShader", [0]))
    draw_quad(calls, blobs, VB_DATA + 0x1000, quad(160, 64, 160 + size, 64 + size, color=0xFF30E0A0))
    return calls, blobs


def blend_constant_scene():
    calls, blobs = start(clear=0xFF204060)
    calls += diffuse_stage() + [rs(0x304, 1), rs(0x34C, 0x404080C0)]
    for i, (src, dst) in enumerate(((0x8001, 0x8002), (0x8003, 0x8004), (0x8001, 0x8004), (0x8004, 0x8002))):
        x = 96 + 64 * i
        calls += [rs(0x344, src), rs(0x348, dst)]
        draw_quad(calls, blobs, VB_DATA + i * 128, quad(x, 64, x + 64, 128, 0x80406080), fvf=0x44)
    calls += [rs(0x34C, 0xC0C08040)]
    draw_quad(calls, blobs, VB_DATA + 512, quad(352, 64, 416, 128, 0x80406080), fvf=0x44)
    # Expose the preceding blends' stored alpha in a second row's RGB.
    calls += [rs(0x344, 0x304), rs(0x348, 0)]
    draw_quad(calls, blobs, VB_DATA + 640, quad(96, 96, 416, 128), fvf=0x44)
    return calls, blobs


SCENES = {"font_quad": font_quad_scene, "tex_swizzled": lambda: texture_scene("swizzled"), "tex_r565": lambda: texture_scene("r565"),
          "tex_mirror_u_clamp_v": lambda: texture_scene("mirror"),
          "tex_small_dxt": small_dxt_scene,
          "tex_linear": lambda: texture_scene("linear"), "vp11": vp11_scene, "blend": blend_scene,
          "blend_constant": blend_constant_scene, "depth": depth_scene}
