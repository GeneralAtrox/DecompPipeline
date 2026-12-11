"""Converts the Xbox 360 shader programs of a game image to HLSL, offline (DESIGN_PORT.md section 2: shaders are converted before
the game runs; nothing is read from microcode at play time, and the generated text is plain Direct3D 11 HLSL).

A shader in the image is a container (magic 0x102A1100 pixel, 0x102A1101 vertex; 0x40 set on those the game compiles at run time) of `size` bytes (header word 1) followed
at once by `X` bytes of microcode (header word 2): control-flow words first, two 48-bit words to every 3 dwords, then the
fetch and arithmetic instructions in 3-dword slots that the control flow executes by slot number. The container holds the
constant table (a D3DX CTAB: register names and ranges). What is converted is only what the containers in the image use:
`--list` prints every opcode, and an opcode the converter has no rule for is reported by name and stops the conversion of
that shader (nothing is guessed).

Layouts and opcode numbers: the bit fields of the Xenos instruction set as published in Xenia's ucode.h (BSD-3-Clause,
facts only; see data/NOTICE-xenia.txt). Each field was checked against the shaders here before use (the position transform
of 8201b9c0 comes out as the four-row matrix multiply with lanes permuted by the compiler, the pixel shader of 820184e0 as a
copy of the first interpolator to colour 0).

Nearest existing: targets/xbox360_ppc/port/tools/boundary.py - it reads the same image but looks for library functions; this
reads shader data.

"""
import os
import sys
import argparse
import json
import pathlib
import struct

import shader_cuse
import shader_extra
from shader_bytecode import Bytecode, coff_obj  # noqa: F401  (gen_xbox.py reads them here)
from shader_decode import CF, CUBE_ALU_FN, CUBE_DIR_FN, EXEC_END, EXEC_OPS, FETCH, MADE, PRED_SCA, PRED_VEC, SCA, pred_vec, SWZ, Unsupported, VEC, VEC_SRCS, alu_fields, bits, container_at, ctab, decode_cf, disasm, fetch_fields, find_containers, pack_blobs, split_cf, swz_str, walk_program  # noqa: F401

COMP = "xyzw"
VEC_EXPR = {
    0: "{a} + {b}", 1: "xm({a}, {b})", 2: "max({a}, {b})", 3: "min({a}, {b})", 4: "(float4)({a} == {b})",
    5: "(float4)({a} > {b})", 6: "(float4)({a} >= {b})", 7: "(float4)({a} != {b})", 8: "frac({a})", 9: "trunc({a})",
    10: "floor({a})", 11: "xb_mad({a}, {b}, {c})", 19: "(float4)max(max({a}.x, {a}.y), max({a}.z, {a}.w))",
    12: "float4(({a}.x == 0.0) ? {b}.x : {c}.x, ({a}.y == 0.0) ? {b}.y : {c}.y, ({a}.z == 0.0) ? {b}.z : {c}.z, ({a}.w == 0.0) ? {b}.w : {c}.w)",
    13: "float4(({a}.x >= 0.0) ? {b}.x : {c}.x, ({a}.y >= 0.0) ? {b}.y : {c}.y, ({a}.z >= 0.0) ? {b}.z : {c}.z, ({a}.w >= 0.0) ? {b}.w : {c}.w)",
    14: "float4(({a}.x > 0.0) ? {b}.x : {c}.x, ({a}.y > 0.0) ? {b}.y : {c}.y, ({a}.z > 0.0) ? {b}.z : {c}.z, ({a}.w > 0.0) ? {b}.w : {c}.w)",
    15: "(float4)xb_dot({a}, {b}, 0)", 16: "(float4)xb_dot(float4({a}.xyz, 0), float4({b}.xyz, 0), 0)",
    17: "(float4)xb_dot(float4({a}.xy, 0, 0), float4({b}.xy, 0, 0), {c}.x)", 18: "xb_cube({a})",
}
# scalar operations written so far: (operands used, expression); a and b are two components of the third source: a its last
# swizzle slot, b its first; ps the previous scalar result. The constant forms (42..47) read a from the third source, a
# constant, and b from a temporary whose number is in the swizzle's middle bits, the third source's select and the opcode's
# low bit: the UI's font shader 8203b9e0, MUL_CONST_0 with c1 (ColorFactor) and swizzle 0, is c1.w * r0.x, its colour's
# alpha by the texture's alpha that TFETCH put in r0.x.
SCA_EXPR = {
    0: (2, "{a} + {b}"), 1: (1, "{a} + ps"), 2: (2, "xs({a}, {b})"), 3: (1, "xs({a}, ps)"), 5: (2, "max({a}, {b})"),
    6: (2, "min({a}, {b})"), 11: (1, "frac({a})"), 12: (1, "trunc({a})"), 13: (1, "floor({a})"), 19: (1, "1.0 / {a}"),
    25: (2, "{a} - {b}"), 26: (1, "{a} - ps"), 40: (1, "sqrt({a})"), 42: (2, "xs({a}, {b})"), 43: (2, "xs({a}, {b})"),
    44: (2, "{a} + {b}"), 45: (2, "{a} + {b}"), 46: (2, "{a} - {b}"), 47: (2, "{a} - {b}"), 50: (0, None),
    7: (1, "({a} == 0.0) ? 1.0 : 0.0"), 8: (1, "({a} > 0.0) ? 1.0 : 0.0"), 9: (1, "({a} >= 0.0) ? 1.0 : 0.0"),
    10: (1, "({a} != 0.0) ? 1.0 : 0.0"), 14: (1, "exp2({a})"), 15: (1, "max(log2({a}), -3.402823466e+38)"), 16: (1, "log2({a})"),
    17: (1, "clamp(1.0 / {a}, -3.402823466e+38, 3.402823466e+38)"), 20: (1, "xb_rsqc({a})"),
    22: (1, "rsqrt({a})"), 48: (1, "xb_sin({a})"), 49: (1, "xb_cos({a})"),
    # MOVAs and MOVA_FLOORs load the address register a0 from a, rounded to nearest or floored and clamped to -256..255, and give that
    # value as the scalar result (Xenia ucode.h kMovas/kMovasFloor). The load happens after this instruction's sources are read, so a
    # relative constant in the same instruction still sees the old a0. Too Human's foliage vertex shaders fb836ea3 and f6e52b02 (leaf
    # clusters, wind matrices) read c[a0 + n]: refused, their draws were skipped, 80,000 in the user's run of 2026-11-12
    23: (1, "clamp(floor({a} + 0.5), -256.0, 255.0)"), 24: (1, "clamp(floor({a}), -256.0, 255.0)"),
}
MOVA_SCA = (23, 24)
# Kills (Xenia ucode.h kKillEq.. / kKillsEq..): the vector forms compare a and b lane by lane and kill the pixel when any lane holds, giving
# 1 or 0 in every lane; the scalar forms test a against 0 (or 1 for KILLONEs) and give 1 or 0. Before 2026-11-15 a vector kill with no lanes
# written was dropped and a scalar kill refused, so Too Human's leaves (pixel shader f9c3df8d, KILLGTv on c254.y > r0.y) drew as opaque
# cards and 4762 of its 11962 shader containers lost their cut-outs. The discard is applied when xb_gam.z is set: the runtime's
# XB_SHADER_KILL (on; =0 draws every pixel, the old picture, as an answer key; xb_gpu_draw.h kit constants)
KILL_VEC = {24: "==", 25: ">", 26: ">=", 27: "!="}
KILL_SCA = (35, 36, 37, 38, 39)
SCA_EXPR.update({35: (1, "({a} == 0.0) ? 1.0 : 0.0"), 36: (1, "({a} > 0.0) ? 1.0 : 0.0"), 37: (1, "({a} >= 0.0) ? 1.0 : 0.0"),
                 38: (1, "({a} != 0.0) ? 1.0 : 0.0"), 39: (1, "({a} == 1.0) ? 1.0 : 0.0")})
MAXA_VEC = 29   # MAXAv: max(a, b), and a0 from a.w rounded to nearest (Xenia ucode.h kMaxA); shader_decode names it MOVAv


def swz_comps(sw):
    return [(i + bits(sw, 2 * i, 2)) & 3 for i in range(4)]


def const_rel(a, i):
    """Whether source i, a constant, is addressed relative: the instruction's first constant source by its c0 bit, the second by its
    c1 bit (Xenia shader_translator.cc ParseAluInstruction). With the absolute-address bit the index is a0 + n; without it, the loop
    counter aL, which is 0 here because loops are refused."""
    k = sum(1 for j in range(i) if not a["sel"][j])
    return bool(a["c1_rel"] if k else a["c0_rel"]), bool(a["addr_abs"])


def operand(a, i, const, reads):
    """The source i of an arithmetic instruction: (register text without swizzle, swizzle components, negated). The
    (register, component) pairs it reads from temporaries are added to `reads`."""
    reg = a["reg"][i]
    sw = swz_comps(a["swz"][i])
    if a["sel"][i]:
        # Bit 6 makes the register relative to the loop index aL (COGBox ucode.cpp 231-233, as Xenia), which is 0 outside a loop
        # (COGBox hlsl.cpp 1447, 1302); this converter refuses loops, so it is the register itself. 818 of Too Human's run-time pixel
        # shaders read one, among them fcc03901, f248feda and fb7a378b, whose draws were skipped (4,000 in 150 s, MAGNUS, 2026-11-07)
        text = "r%d" % (reg & 0x3F)
        for c in sw:
            reads.add((reg & 0x3F, c))
        if reg & 0x80:
            text = "abs(%s)" % text
    else:
        rel, via_a0 = const_rel(a, i)
        text = const(reg, rel and via_a0)
        if a["abs_const"]:
            text = "abs(%s)" % text
    return text, sw, bool(a["neg"][i])


def sw_text(op, comps=None):
    text, sw, neg = op
    t = "%s.%s" % (text, "".join(COMP[c] for c in (comps or sw)))
    return "(-%s)" % t if neg else t


class Shader:
    def __init__(self, c):
        self.c = c
        self.kind = c["kind"]
        self.slots = []
        self.steps, self.nslots = walk_program(c["ucode"], self.slots)
        self.nlit = len(c["prefix"]) // 16
        self.lit = [struct.unpack(">4f", c["prefix"][16 * k:16 * k + 16]) for k in range(self.nlit)]
        self.literal_regs = shader_extra.literal_registers(c, self.lit)
        self.ctab = ctab(c["container"])
        self.loops = shader_extra.loop_constants(c["container"])   # the loop constants the compiler baked in

    def const(self, n, rel=False):
        if rel:   # c[a0 + n]: the cbuffer only; out of range reads 0 as the console's constant file does not wrap
            self.uses_a0 = True
            return "xb_crel(xb_a0 + %d)" % n
        if n in self.literal_regs:
            return shader_extra.float4(self.literal_regs[n])
        return "c[%d]" % n
    def convert(self):
        kind = self.kind
        body, regs = [], set()
        written = set()
        vfetch, samplers, outs, self.fetch_at = [], [], set(), []
        max_read_ps = -1
        self.uses_p0 = self.uses_end = self.uses_a0 = self.uses_mx = self.vs_fetch = False
        self.vertex_misc = 0
        alu_steps = (alu_fields(words) for step, words, _ in self.steps if step == "alu")
        memory_export = kind == "vs" and any(a["export"] and 32 <= a["vdest"] <= 37 for a in alu_steps)
        loops, mx_pending = [], False   # open loops (shader_extra.loop_lines); memory-export writes not yet flushed
        self.tex_kind = {}   # fetch constant: "2d" or "cube", as the fetches sample it
        blk = [None, None, False]   # the exec whose instructions are being written, the registers written before its guard opened, a conditional end seen
        jumps = []   # forward COND_JMPs: (target control-flow index, the bool that says it was taken)

        def flow_guard(d):
            return (["!xb_end"] if blk[2] else []) + ["!" + v for target, v in jumps if d["idx"] < target]

        def flow_condition(d, predicated):
            self.uses_p0 |= predicated
            term = "p0" if predicated else "xb_bool(%du)" % d["bool_addr"]
            return term if d["cond"] else "!" + term

        def close_block():
            if blk[1] is not None:
                if blk[0]["op"] in EXEC_END:
                    body.append("    xb_end = true;")
                    self.uses_end = blk[2] = True
                body.append("    }")
                written.intersection_update(blk[1])   # a guarded write may not happen: an interpolator read after it still needs the input
            blk[0] = blk[1] = None

        def guarded(start, snap, pred, cond):
            """Wraps the lines from body[start] in the instruction's predicate test."""
            if pred:
                self.uses_p0 = True
                body.insert(start, "    if (%sp0) {" % ("" if cond else "!"))
                body.append("    }")
                written.intersection_update(snap)

        def note_read(reg, comps):
            nonlocal max_read_ps
            regs.add(reg)
            if kind == "ps" and any((reg, c) not in written for c in comps):
                max_read_ps = max(max_read_ps, reg)

        for si, (kind_s, x, d) in enumerate(self.steps):
            if kind_s == "cf" and d["op"] == 11:
                if d["back"] or d["target"] <= d["idx"]:
                    raise Unsupported("control flow COND_JMP backward")
                close_block()
                test = flow_guard(d)
                if not d["uncond"]:
                    test.append(flow_condition(d, bool(d["pred"])))
                jumps.append((d["target"], "xb_j%d" % len(jumps)))
                body.append("    bool %s = %s;" % (jumps[-1][1], " && ".join(test) or "true"))
                continue
            if kind_s == "cf" and d["op"] in (7, 8):   # LOOP_START, LOOP_END: a for loop on the container's loop constant
                close_block()
                if any(d["idx"] < t for t, _ in jumps):
                    raise Unsupported("a jump across a loop")
                body.extend(shader_extra.loop_lines(self, d, loops, written))
                continue
            if kind_s == "cf" and d["op"] not in EXEC_OPS:
                if x != "ALLOC":
                    raise Unsupported("control flow %s" % x)
                if mx_pending:   # an allocation ends a memory-export block: its eM writes go to memory now
                    close_block()
                    body.append(shader_extra.MX_FLUSH)
                    mx_pending = False
                continue
            if d is not blk[0]:
                close_block()
                guard = flow_guard(d)
                if d["op"] not in (1, 2):
                    guard.append(flow_condition(d, d["op"] in (5, 6)))
                blk[0] = d
                if guard:
                    body.append("    if (%s) {" % " && ".join(guard))
                    blk[1] = set(written)
            if kind_s == "cf":
                continue
            start, snap = len(body), set(written)
            if kind_s == "fetch":
                f = fetch_fields(x)
                if f["op"] == 0:
                    k = len(vfetch)
                    vfetch.append((f["dst"], f["dst_swz"]))
                    self.fetch_at.append(self.c["ucode_addr"] - self.c["addr"] - self.c["size"] + 12 * self.slots[si])
                    regs.add(f["dst"])
                    body.append("    // VFETCH #%d into r%d (swizzle %03x)" % (k, f["dst"], f["dst_swz"]))
                    for i in range(4):
                        sw = (f["dst_swz"] >> (3 * i)) & 7
                        if sw == 7:
                            continue
                        val = {0: "v.a%d.x" % k, 1: "v.a%d.y" % k, 2: "v.a%d.z" % k, 3: "v.a%d.w" % k, 4: "0.0", 5: "1.0"}.get(sw)
                        if self.c["addr"] >= MADE and self.c["container"][:3] != b"\x10\x2a\x0e":   # later XDK: the draw applies the patched selects
                            val = "v.a%d.%s" % (k, COMP[i])
                        elif sw < 4 and f["exp_adjust"]:
                            val += " * %r" % (2.0 ** f["exp_adjust"])
                        if val is None:
                            raise Unsupported("vertex fetch destination swizzle %d" % sw)
                        body.append("    r%d.%s = %s;" % (f["dst"], COMP[i], val))
                        written.add((f["dst"], i))
                elif (f["op"] == 1 and kind == "vs" and (memory_export or f["const"] < 16)
                      and self.c["container"][:3] != b"\x10\x2a\x0e"):
                    expr, cs = shader_extra.vs_fetch(self, f, COMP)
                    note_read(f["src"], cs)
                    regs.add(f["dst"])
                    if f["const"] not in samplers:
                        samplers.append(f["const"])
                    if not memory_export:
                        expr = "xb_tg(%s, %du)" % (expr, f["const"])
                    body.append("    { float4 t = %s; %s }" % (expr, shader_extra.dst_parts(f, written, COMP)))
                elif f["op"] == 1:
                    if kind == "vs" and (f["const"] != 16 or f["dim"] != 1 or f["denorm"] or bits(x[1], 28, 2)):
                        raise Unsupported("vertex texture fetch")
                    cx, cy, cz = f["src_swz"] & 3, (f["src_swz"] >> 2) & 3, (f["src_swz"] >> 4) & 3      # two bits per coordinate, absolute
                    cube, vol = f["dim"] == 3, f["dim"] == 2   # dimension 2: a 3D texture (runtime xb_d3d_tex3d.h), sampled with x, y and z
                    if cube and (f["off"][0] or f["off"][1]):
                        raise Unsupported("cube fetch with a texel offset")
                    if cube and f["denorm"]:
                        raise Unsupported("cube fetch with unnormalised coordinates")
                    tk = "cube" if cube else "3d" if vol else "2d"
                    if self.tex_kind.setdefault(f["const"], tk) != tk:
                        raise Unsupported("one fetch constant sampled as 2D and as a cube")
                    note_read(f["src"], (cx, cy, cz) if cube or vol else (cx, cy))
                    if f["const"] not in samplers:
                        samplers.append(f["const"])
                    regs.add(f["dst"])
                    parts = []
                    for i in range(4):
                        sw = (f["dst_swz"] >> (3 * i)) & 7
                        if sw == 7:
                            continue
                        val = {0: "t.x", 1: "t.y", 2: "t.z", 3: "t.w", 4: "0.0", 5: "1.0"}.get(sw)
                        if val is None:
                            raise Unsupported("texture fetch destination swizzle %d" % sw)
                        parts.append("r%d.%s = %s;" % (f["dst"], COMP[i], val))
                    coord = "r%d.%s%s" % (f["src"], COMP[cx], COMP[cy])
                    # A 2D fetch's texel offset, in signed halves of a texel.
                    if vol:
                        coord = "r%d.%s%s%s" % (f["src"], COMP[cx], COMP[cy], COMP[cz])
                        if any(f["off"]) and os.environ.get("XB_CONV_TEXOFF", "1") != "0":
                            coord = "(%s + float3(%r, %r, %r) / xb_tsz3(tex%d))" % (coord, f["off"][0] * 0.5, f["off"][1] * 0.5, f["off"][2] * 0.5, f["const"])
                    elif not cube and (f["off"][0] or f["off"][1]) and os.environ.get("XB_CONV_TEXOFF", "1") != "0":
                        coord = "(%s + float2(%r, %r) / xb_tsz(tex%d))" % (coord, f["off"][0] * 0.5, f["off"][1] * 0.5, f["const"])
                    if cube:
                        coord = "xb_cube_dir(float3(r%d.%s, r%d.%s, r%d.%s%s))" % (f["src"], COMP[cx], f["src"], COMP[cy], f["src"], COMP[cz],
                                                                                 " + %.1f" % (f["off"][2] * 0.5) if f["off"][2] else "")
                    # Explicit LOD uses the register plus the fetch's signed bias.
                    if kind == "vs":   # no computed or register LOD: sample level zero
                        smp = "SampleLevel(smp16, %s, 0.0)" % coord
                    elif f["const"] == 16:
                        if tk != "2d" or f["denorm"]:
                            raise Unsupported("texture 16 requires a normalised 2D fetch")
                        smp = "xb_sample16(%s)" % coord
                    else:
                        lod = "xb_lod" if self._setlod and f["register_lod"] else ""
                        if f["lod_bias"]:
                            lod = (lod + " + " if lod else "") + repr(f["lod_bias"])
                        if not f["computed_lod"]:
                            smp = "SampleLevel(smp%d, %s, %s)" % (f["const"], coord, lod or "0.0")
                        elif lod:
                            smp = "SampleBias(smp%d, %s, %s)" % (f["const"], coord, lod)
                        else:
                            smp = "Sample(smp%d, %s)" % (f["const"], coord)
                    sample = smp if smp.startswith("xb_sample16(") else "tex%d.%s" % (f["const"], smp)
                    body.append("    { float4 t = xb_tg(%s, %du); %s }" % (sample, f["const"], " ".join(parts)))
                    for i in range(4):
                        if (f["dst_swz"] >> (3 * i)) & 7 != 7:
                            written.add((f["dst"], i))
                elif f["op"] == 17 and self.c["kind"] == "ps" and f["dim"] != 3 and f["const"] < 16 and os.environ.get("XB_CONV_COMPLOD", "1") != "0":
                    # getCompTexLOD (fetch 17): the level of detail a fetch at these coordinates would take, into x (Xenia's translator gives the
                    # unclamped LOD the same way). Too Human's f8b7f8b3 uses it; refused before, so its draws were skipped. XB_CONV_COMPLOD=0 refuses it again
                    cx, cy = f["src_swz"] & 3, (f["src_swz"] >> 2) & 3
                    if self.tex_kind.setdefault(f["const"], "2d") != "2d":
                        raise Unsupported("one fetch constant sampled as 2D and as a cube")
                    note_read(f["src"], (cx, cy))
                    if f["const"] not in samplers:
                        samplers.append(f["const"])
                    regs.add(f["dst"])
                    parts = []
                    for i in range(4):
                        sw = (f["dst_swz"] >> (3 * i)) & 7
                        if sw == 7:
                            continue
                        parts.append("r%d.%s = %s;" % (f["dst"], COMP[i], {0: "t.x", 1: "t.y", 2: "t.z", 3: "t.w", 4: "0.0", 5: "1.0"}.get(sw, "0.0")))
                        written.add((f["dst"], i))
                    body.append("    { float4 t = float4(tex%d.CalculateLevelOfDetailUnclamped(smp%d, r%d.%s%s), 0.0, 0.0, 0.0); %s }" % (
                        f["const"], f["const"], f["src"], COMP[cx], COMP[cy], " ".join(parts)))
                elif f["op"] == 19 and self.c["kind"] == "ps" and f["dim"] != 3 and os.environ.get("XB_CONV_WEIGHTS", "1") != "0":
                    # getTextureWeights (fetch 19): the bilinear weights a linear fetch at these coordinates takes, x and y the fractions of the
                    # coordinates in texels less a half (with the fetch's offset), z the fraction of the level, w 0; a point filter in the
                    # instruction (mag and min 0) gives 0 (Xenia: GetTextureWeights). XB_CONV_WEIGHTS=0 refuses it again
                    cx, cy = f["src_swz"] & 3, (f["src_swz"] >> 2) & 3
                    if self.tex_kind.setdefault(f["const"], "2d") != "2d":
                        raise Unsupported("one fetch constant sampled as 2D and as a cube")
                    note_read(f["src"], (cx, cy))
                    if f["const"] not in samplers:
                        samplers.append(f["const"])
                    regs.add(f["dst"])
                    uv = "r%d.%s%s" % (f["src"], COMP[cx], COMP[cy])
                    px = "%s - 0.5" % uv if f["denorm"] else "%s * xb_tsz(tex%d) - 0.5" % (uv, f["const"])
                    px += " + float2(%r, %r)" % (f["off"][0] * 0.5, f["off"][1] * 0.5) if f["off"][0] or f["off"][1] else ""
                    lod = "xb_lod" if getattr(self, "_setlod", False) and bits(x[1], 29, 1) else                         "tex%d.CalculateLevelOfDetailUnclamped(smp%d, %s)" % (f["const"], f["const"], uv)
                    point = bits(x[1], 12, 2) == 0 and bits(x[1], 14, 2) == 0
                    parts = []
                    for i in range(4):
                        sw = (f["dst_swz"] >> (3 * i)) & 7
                        if sw == 7:
                            continue
                        parts.append("r%d.%s = %s;" % (f["dst"], COMP[i], {0: "t.x", 1: "t.y", 2: "t.z", 3: "t.w", 4: "0.0", 5: "1.0"}.get(sw, "0.0")))
                        written.add((f["dst"], i))
                    body.append("    { float4 t = %s; %s }" % ("float4(0, 0, 0, 0)" if point else "float4(frac(%s), frac(%s), 0.0)" % (px, lod), " ".join(parts)))
                elif f["op"] == 24 and self.c["kind"] == "ps" and os.environ.get("XB_CONV_SETLOD", "1") != "0":
                    # setTextureLOD (fetch 24): the source's x into the level-of-detail register that later fetches with use_register_lod read
                    # (Xenia: SetTextureLod). Too Human's f8b7f8b3 uses it; refused before, so its draws were skipped. XB_CONV_SETLOD=0 refuses it again
                    cx = f["src_swz"] & 3
                    note_read(f["src"], (cx,))
                    self._setlod = True
                    body.append("    xb_lod = r%d.%s;" % (f["src"], COMP[cx]))
                else:
                    raise Unsupported("fetch %s" % FETCH.get(f["op"], f["op"]))
                guarded(start, snap, f["predicated"], f["pred_cond"])
                continue
            a = alu_fields(x)
            vpred = a["vop"] in PRED_VEC
            if a["vdest_rel"] or (a["sdest_rel"] and not a["export"]):
                raise Unsupported("relative destination")
            if a["vmask"] and a["vop"] not in VEC_EXPR and a["vop"] not in KILL_VEC and not vpred and a["vop"] != MAXA_VEC:
                raise Unsupported(VEC.get(a["vop"], "vector op %d" % a["vop"]))
            if a["sop"] not in SCA_EXPR and a["sop"] not in PRED_SCA:
                raise Unsupported(SCA.get(a["sop"], "scalar op %d" % a["sop"]))
            reads = set()
            ops = [operand(a, i, self.const, reads) for i in range(3)]
            const_form = 42 <= a["sop"] <= 47
            if const_form:
                reg2 = (a["swz"][2] & 0x3C) | (a["sel"][2] << 1) | (a["sop"] & 1)
                reads.add((reg2, swz_comps(a["swz"][2])[0]))
            for reg in {r for r, _ in reads}:
                note_read(reg, [c for r, c in reads if r == reg])
            lines, tail = [], []
            if vpred:
                st, expr = pred_vec(a["vop"], sw_text(ops[0]), sw_text(ops[1]))
                if a["vclamp"]:
                    expr = "saturate(%s)" % expr
                lines += [st, "float4 vr = %s;" % expr]
                tail.append("p0 = pv;")
            elif a["vop"] == MAXA_VEC:   # a0 loads even with no lanes written
                self.uses_a0 = True
                lines.append("int na = (int)clamp(floor(%s + 0.5), -256.0, 255.0);" % sw_text(ops[0], [swz_comps(a["swz"][0])[3]]))
                tail.append("xb_a0 = na;")
                if a["vmask"]:
                    e = "max(%s, %s)" % (sw_text(ops[0]), sw_text(ops[1]))
                    lines.append("float4 vr = %s;" % ("saturate(%s)" % e if a["vclamp"] else e))
            elif a["vop"] in KILL_VEC:
                op = KILL_VEC[a["vop"]]
                lines.append("float4 vr = any(%s %s %s) ? (float4)1.0 : (float4)0.0;" % (sw_text(ops[0]), op, sw_text(ops[1])))
                if kind == "ps":
                    lines.append("if (xb_gam.z != 0u && vr.x != 0.0) discard;")
            elif a["vmask"]:
                src = sw_text(ops[0])
                if a["vop"] == 18:
                    # Keep CUBE's operands live across its branches even when fxc coalesces a repeated source swizzle.
                    lines.append("precise float4 xb_cube_src = %s;" % src)
                    src = "xb_cube_src"
                expr = VEC_EXPR[a["vop"]].format(a=src, b=sw_text(ops[1]), c=sw_text(ops[2]), mask=a["vmask"])
                if a["vclamp"]:
                    expr = "saturate(%s)" % expr
                lines.append("float4 vr = %s;" % expr)
            if a["sop"] in PRED_SCA:
                sw = swz_comps(a["swz"][2])
                lines.append(PRED_SCA[a["sop"]].format(a=sw_text(ops[2], [sw[3]])))
                if a["sclamp"]:
                    lines.append("s = saturate(s);")
                tail.append("p0 = pn;")
            elif a["sop"] != 50:
                n, expr = SCA_EXPR[a["sop"]]
                sw = swz_comps(a["swz"][2])
                # As Xenia's shader_translator.cc (ParseAluInstruction; see data/NOTICE-xenia.txt): b is the swizzle's first slot, or its third
                # when the vector op takes three sources (MULADD, the CNDs, DOT2ADD). In the constant forms a is always the constant numbered by
                # the third source (its select bit is part of the temporary's number), b the temporary from its first slot, and the absolute bit
                # for constants and the third source's negation apply to both
                first, second = ops[2], ops[2]
                if const_form:
                    if const_rel(a, 2)[0]:
                        raise Unsupported("relative constant addressing in a scalar constant form")
                    wrap = (lambda s: "abs(%s)" % s) if a["abs_const"] else (lambda s: s)
                    first, second = (wrap(self.const(a["reg"][2])), sw, ops[2][2]), (wrap("r%d" % reg2), sw, ops[2][2])
                bslot = 0 if const_form or a["vop"] not in (11, 12, 13, 14, 17) else 2
                e = expr.format(a=sw_text(first, [sw[3]]), b=sw_text(second, [sw[bslot]]))
                if a["sclamp"]:
                    e = "saturate(%s)" % e
                lines.append("float s = %s;" % e)
                if a["sop"] in KILL_SCA and kind == "ps":
                    lines.append("if (xb_gam.z != 0u && s != 0.0) discard;")
                if a["sop"] in MOVA_SCA:
                    self.uses_a0 = True
                    tail.append("xb_a0 = (int)s;")

            def target(idx):
                if a["export"]:
                    if kind == "vs":
                        if idx == 62:
                            outs.add("pos")
                            return "o.pos"
                        if idx == 63:
                            mask = a["vmask"] | (a["smask"] if a["sop"] != 50 else 0)
                            if mask & ~5:
                                raise Unsupported("vertex edge-flag export")
                            self.vertex_misc |= mask
                            return "xb_misc"
                        if 32 <= idx <= 37:   # memory export: the address eA, then the data eM0..eM4 (shader_extra.MX_FN)
                            self.uses_mx = True
                            return "xb_eA" if idx == 32 else "xb_eM%d" % (idx - 33)
                        if 0 <= idx <= 15:
                            outs.add(idx)
                            return "o.i%d" % idx
                    elif 0 <= idx <= 3:
                        outs.add(idx)
                        return "oC%d" % idx
                    elif idx == 61:   # the depth export, its x (Xenia: pixel export 61); Too Human's depth copy fc88cedc
                        outs.add("depth")
                        return "oDep"
                    raise Unsupported("export register %d" % idx)
                regs.add(idx)
                return "r%d" % idx

            # An export writes one register, the vector's: its lanes in the vector mask alone take the vector result, in the
            # scalar mask alone the scalar result (the scalar destination is not used; the compiler leaves it 0), and in both a
            # constant, 1 with the scalar destination's relative bit, else 0 (Too Human's full-screen vertex shader fc5f5950:
            # position y from the vector, x from the scalar, w both and 1). Every pack shader that sets both masks on a lane sets that bit.
            both = a["vmask"] & a["smask"] if a["export"] and a["sop"] != 50 else 0
            vmask, smask = a["vmask"] & ~both, a["smask"] & ~both
            if vmask:
                lanes = "".join(COMP[i] for i in range(4) if vmask >> i & 1)
                lines.append("%s.%s = vr.%s;" % (target(a["vdest"]), lanes, lanes))
                if not a["export"]:
                    written.update((a["vdest"], i) for i in range(4) if vmask >> i & 1)
            if a["sop"] != 50:
                if smask:
                    lanes = "".join(COMP[i] for i in range(4) if smask >> i & 1)
                    lines.append("%s.%s = float4(s, s, s, s).%s;" % (target(a["vdest"] if a["export"] else a["sdest"]), lanes, lanes))
                    if not a["export"]:
                        written.update((a["sdest"], i) for i in range(4) if smask >> i & 1)
                if both:
                    lanes = "".join(COMP[i] for i in range(4) if both >> i & 1)
                    k = "1.0" if a["sdest_rel"] else "0.0"
                    lines.append("%s.%s = float4(%s, %s, %s, %s).%s;" % (target(a["vdest"]), lanes, k, k, k, k, lanes))
                lines.append("ps = s;")
            if a["export"] and kind == "vs" and 33 <= a["vdest"] <= 37 and (vmask or smask or both):
                lines.append("xb_mxw |= %du;" % (1 << (a["vdest"] - 33)))
                mx_pending = True
            if tail:
                self.uses_p0 = True
            body.append("    { %s }" % " ".join(lines + tail))
            guarded(start, snap, a["predicated"], a["pred_cond"])
        close_block()
        if loops:
            raise Unsupported("a loop start with no end")
        if mx_pending:
            body.append(shader_extra.MX_FLUSH)
        if self.vs_fetch and not self.uses_mx and 16 in samplers:
            raise Unsupported("mixed vertex fetches with the fixed vertex texture stage")
        if kind == "ps" and any(slot > 16 for slot in samplers):
            raise Unsupported("pixel texture fetch outside the bound slots")
        self.vfetch, self.samplers, self.outs = vfetch, samplers, outs
        # Only r0..r15 arrive from the vertex stage. Higher registers start at zero.
        self.n_interp_in = min(max_read_ps + 1, 16) if kind == "ps" else 0
        return body, sorted(regs)

    def hlsl(self):
        self._setlod = False
        body, regs = self.convert()
        c = self.c
        out = ["// generated by shader_convert.py from the %s shader container at %08x; do not edit" % (
            "pixel" if self.kind == "ps" else "vertex", c["addr"])]
        for name, rset, idx, cnt in self.ctab:
            out.append("//   constant %s: register set %d, c%d, %d register(s)" % (name, rset, idx, cnt))
        out.append("cbuffer Constants : register(b%d) { float4 c[256]; };" % (0 if self.kind == "vs" else 1))
        text = NL.join(body)
        extra = "xb_sample16(" in text
        bools = "xb_bool(" in text
        texture = "xb_tg(" in text
        kit = (" uint4 xb_b[2];" if bools or extra or texture else "") + (" uint4 xb_sampler16;" if extra or texture else "") + (" uint4 xb_bias;" if texture else "")
        out.append("cbuffer Kit : register(b2) { float4 xb_vte; float4 xb_at; uint4 xb_gam;%s };   // runtime/xb_gpu.c: viewport off, alpha test, colour exponent bias, gamma textures (.x .y), kills on (.z)" % kit)
        if bools:
            out.append("bool xb_bool(uint n) { return (xb_b[n >> 7][(n >> 5) & 3u] & (1u << (n & 31u))) != 0u; }")
        # The console's multiplies (MUL, MULADD, the dot products, the scalar MULs) follow Direct3D 9: 0 times anything is 0. Too Human's
        # post passes draw quads with corners at +-infinity through a matrix with zeros: on the host that was NaN, nothing drew, and every
        # frame after the scene was black (MAGNUS, 2026-11-06)
        out.append("float4 xm(float4 a, float4 b) { return (a == 0 || b == 0) ? 0 : a * b; }")
        out.append("float xs(float a, float b) { return (a == 0 || b == 0) ? 0 : a * b; }")
        out.extend(shader_extra.alu_helpers(text))
        if "xb_sin(" in text:
            # sin(x) rounds to x here. WARP's sincos flushes some tiny normal inputs to zero.
            out.append("float xb_sin(float a) { return abs(a) < 0.000244140625 ? a : sin(a); }")
        if "xb_rsqc(" in text:
            # FXC elides a float clamp around rsqrt. Signed zeros and denormals select signed FLT_MAX. Other inputs use rsqrt.
            out.append("float xb_rsqc(float a) { uint bits = asuint(a); "
                       "return (bits & 0x7fffffffu) < 0x00800000u ? "
                       "asfloat((bits & 0x80000000u) | 0x7f7fffffu) : rsqrt(a); }")
        if self.kind == "ps":
            # What render target 0's format holds of the colour, after the exponent bias (xb_at.w, runtime/xb_gpu.c target_clamp_mode): the
            # fixed-point formats 0..1, the 7e3 float 0..31.875 with a two-bit alpha, the 16-bit fixed -32..32; 0 keeps it (a float target)
            out.append("float4 xb_rt(float4 v) { return xb_at.w == 1 ? saturate(v) : xb_at.w == 2 ? float4(clamp(v.rgb, 0, 31.875), round(saturate(v.a) * 3) / 3) : "
                       "xb_at.w == 3 ? clamp(v, -32, 32) : v; }")
        if texture:
            mask = GAMMA_PS_MASK if self.kind == "ps" or self.vs_fetch else "xb_gam.w & 15u"
            out.append(GAMMA_FN % ("s == 16u ? xb_gam.w & 15u : " + mask if extra else mask))
        if "xb_crel(" in text:
            out.append(shader_extra.relative_const(self.literal_regs))
        if "xb_tsz(" in text:
            out.append("float2 xb_tsz(Texture2D t) { uint w, h; t.GetDimensions(w, h); return float2(w, h); }")
        if "xb_tsz3(" in text and self.kind == "ps":   # a vertex shader gets it from shader_extra.vs_decls (twice was a redefinition)
            out.append("float3 xb_tsz3(Texture3D t) { uint w, h, d; t.GetDimensions(w, h, d); return float3(w, h, d); }")
        if "xb_cube(" in text:
            out.append(CUBE_ALU_FN)
        if "xb_cube_dir(" in text:
            out.append(CUBE_DIR_FN)
        mrt = max([i for i in (1, 2, 3) if i in self.outs], default=0) if self.kind == "ps" else 0   # colour outputs past 0: targets 1..3
        if self.kind == "vs":
            if self.samplers and not self.vs_fetch:
                out.extend(("Texture2D tex16 : register(t0);", "SamplerState smp16 : register(s0);"))
            out += shader_extra.vs_decls(self, text)
            out.append("struct VSIn {")
            for k in range(len(self.vfetch)):
                out.append("    float4 a%d : ATTR%d;" % (k, k))
            out.append("};")
            out.append("struct VSOut {")
            out.append("    float4 pos : SV_Position;")
            for i in sorted(i for i in self.outs if i != "pos"):
                out.append("    float4 i%d : TEXCOORD%d;" % (i, i))
            out += shader_extra.vertex_misc_fields(self.vertex_misc)
            out.append("};")
            domain = shader_extra.patch_domain(self)
            out.extend(shader_extra.vertex_entry(self.uses_mx, bool(domain)))
            out.append("{")
            out.append("    VSOut o = (VSOut)0;")
            if self.vertex_misc:
                out.append("    float4 xb_misc = float4(1, 0, 0, 0);")
            if self.uses_mx:
                out.append("    float4 xb_eA = 0, xb_eM0 = 0, xb_eM1 = 0, xb_eM2 = 0, xb_eM3 = 0, xb_eM4 = 0; uint xb_mxw = 0u;")
        else:
            for s in self.samplers:
                out.append("%s tex%d : register(t%d);" % ({"cube": "TextureCube", "3d": "Texture3D"}.get(self.tex_kind.get(s), "Texture2D"), s, s))
                if s < 16:
                    out.append("SamplerState smp%d : register(s%d);" % (s, s))
            if extra:
                out.append(shader_extra.SAMPLE_TEXTURE_16)
            out.append("struct PSIn {")
            out.append("    float4 xb_pos : SV_Position;   // the vertex stage's first output: the host links the two by position")
            for i in range(self.n_interp_in):
                out.append("    float4 i%d : TEXCOORD%d;" % (i, i))
            out.append("};")
            if "depth" in self.outs or mrt:   # oC1..oC3 go to render targets 1..3 as they are (the exponent bias and clamp are target 0's)
                out.append("struct PSOut { float4 c : SV_Target0;%s%s };" % ("".join(" float4 c%d : SV_Target%d;" % (i, i) for i in range(1, mrt + 1)),
                                                                           " float d : SV_Depth;" if "depth" in self.outs else ""))
            out.append("%s main(PSIn p)%s" % (("PSOut", "") if "depth" in self.outs or mrt else ("float4", " : SV_Target0")))
            out.append("{")
            out.append("    float4 oC0 = 0, oC1 = 0, oC2 = 0, oC3 = 0, oDep = 0;")
        out.append("    float ps = 0;")
        if "xb_lod" in text:
            out.append("    float xb_lod = 0;")   # setTextureLOD's register
        if self.uses_p0:
            out.append("    bool p0 = false;")
        if self.uses_end:
            out.append("    bool xb_end = false;")
        if self.uses_a0:
            out.append("    int xb_a0 = 0;")
        for r in regs:
            out.append("    float4 r%d = %s;" % (r, "p.i%d" % r if self.kind == "ps" and r < self.n_interp_in else "0"))
        if self.kind == "vs" and 0 in regs:
            out.extend(shader_extra.vertex_register0(self.uses_mx, bool(domain)))
        if self.kind == "vs" and domain == "tri" and 1 in regs:
            out.extend(shader_extra.TRIANGLE_REGISTER1)
        out += body
        if self.kind == "vs":
            if self.vertex_misc & 1:
                out.append("    o.point_size = xb_misc.x;")
            if self.vertex_misc & 4:
                out.append("    o.cull = (asuint(xb_misc.z) & 0x7fffffffu) != 0 ? -1.0 : 0.0;")
            # Screen-space positions (viewport transform off) are clamped to the guard band, +-8192 pixels, as the console's rasteriser clips them.
            # Too Human's post passes (vertex shaders f5442086, faa61062, f17a7555) draw full-screen quads with corners at +-infinity: the host
            # dropped every such triangle, each pass drew nothing, and the title, menu and game showed black (MAGNUS, 2026-11-06)
            out.append("    if (xb_vte.z != 0) o.pos.xy = clamp(o.pos.xy, -8192.0 * abs(o.pos.w), 8192.0 * abs(o.pos.w));")
            out.append("    if (xb_vte.z != 0) { o.pos.x = (o.pos.x + 0.5) * xb_vte.x - o.pos.w; o.pos.y = o.pos.w - (o.pos.y + 0.5) * xb_vte.y; }")
            # xb_vte.w: the viewport's depth range is upside down (Too Human's 1..0), which the host cannot set; the console stores 1 - z/w there, so
            # z = w - z makes the host's 0..1 store the same (runtime/xb_gpu_draw.h zflip_vs_on; 0 leaves the position as before)
            out.append("    if (xb_vte.z == 0 && xb_vte.w != 0) o.pos.z = o.pos.w - o.pos.z;")
        else:
            out.append("    if (xb_at.y < 6.5) { float d = oC0.a * 255 - xb_at.x; int f = (int)xb_at.y; if (!((f == 1 && d < 0) || (f == 2 && d == 0) || (f == 3 && d <= 0) || (f == 4 && d > 0) || (f == 5 && d != 0) || (f == 6 && d >= 0))) discard; }")
        # The render target's own exponent bias (RB_COLOR_INFO bits 20..25) times the colour, after the alpha test, as COGBox's epilogue (hlsl.cpp
        # 1511-1512): xb_at.z is 2^bias, exactly 1 with XB_COGBOX_RT_BIAS=0 (runtime/xb_gpu_draw.h)
        if self.kind == "ps" and ("depth" in self.outs or mrt):
            out.append("    PSOut r; r.c = xb_rt(oC0 * xb_at.z);%s%s return r;" % ("".join(" r.c%d = oC%d;" % (i, i) for i in range(1, mrt + 1)),
                                                                           " r.d = saturate(oDep.x);" if "depth" in self.outs else ""))
        else:
            out.append("    return o;" if self.kind == "vs" else "    return xb_rt(oC0 * xb_at.z);")
        out.append("}")
        if self.kind == "vs":
            out.extend(shader_extra.domain_entry(self, domain))
        return "\n".join(out) + "\n"


# A texture whose fetch constant marks channels gamma (sign 3) is sampled as linear: the console's piecewise-linear curve, in 8-bit steps v of the
# stored value, gives 10-bit linear v below 64, then slopes 2, 4 and 8 from 64, 96 and 192 (the inverse of its linear-to-gamma curve, whose slopes
# halve at 64, 128 and 512 of 1024; REFERENCES.md, "Xenos gamma"). xb_gam holds 4 bits a slot, slots 0-7 in x and 8-15 in y, a bit per channel of
# the sampled value (after the slot's swizzle). Too Human marks its colour textures and its 256x1 glow lookup gamma (sign 3330); sampled raw, the
# menu's hexagon glow (fc52e146, 15 times two lookups) came out far too bright (2026-11-13)
GAMMA_PS_MASK = "((s < 8u ? xb_gam.x : xb_gam.y) >> ((s & 7u) * 4u)) & 15u"
GAMMA_FN = ("float4 xb_pwl(float4 g) { float4 v = saturate(g) * 255.0; return max(max(v, 2.0 * v - 64.0), max(4.0 * v - 256.0, 8.0 * v - 1024.0)) * 0.0009765625; }" + chr(10) +
            "float4 xb_tg(float4 t, uint s) { uint m = %s, n = (xb_bias[s >> 3] >> ((s & 7u) * 4u)) & 15u; [branch] if ((m | n) != 0u) { "
            "uint4 bits = uint4(1u, 2u, 4u, 8u); float4 v = 2.0 * t - 1.0; t = (n & bits) != 0u ? v : t; "
            "t = (m & bits) != 0u ? xb_pwl(t) : t; } return t; }")

NL = chr(10)       # line end of the generated text
BSN = chr(92) + "n"    # backslash and n: the escape written inside a C string literal


def c_literal(text):
    return NL.join('    "%s' % ln.replace("\\", "\\\\").replace('"', '\\"') + BSN + '"' for ln in text.splitlines())


def c_table(image, base, blobs=None, code=None, report=None):
    """gen/shaders.c: xb_shader_table (runtime/xb.h XbShader) for every container of the image, and with blobs (a folder of
    <key>.bin files, --packs) for every container the game makes at run time, by key. Rows by address; one text each. With `code` (a cache
    folder) each text is also compiled (Bytecode) and the result is (text of shaders.c, the bytecode blob for xb_shader_dxbc). With `report` (a path) every
    container's row is written there as shaders.json (shader_extra.report: ucode_hash, why, bytecode, memexport, outputs)."""
    out = ['/* generated by tools/shader_convert.py: the shaders of the image as HLSL; do not edit */', '#include "xb.h"', ""]
    found, names = [], {}
    cs = find_containers(pathlib.Path(image).read_bytes(), base)
    seen = set()
    for folder in ([blobs] if isinstance(blobs, (str, pathlib.Path)) else blobs or []):   # one folder or several (a run's shader_capture): a key once
        if folder and pathlib.Path(folder).is_dir():
            for p in sorted(pathlib.Path(folder).glob("*.bin")):
                key = int(p.stem, 16)
                if key not in seen and (c := container_at(p.read_bytes(), 0, key)):
                    seen.add(key)
                    cs.append(c)

    def text_name(text):
        if text not in names:
            names[text] = "sh_%d" % len(names)
            out.append("static const char %s[] =" % names[text] + NL + "%s;" % c_literal(text))
        return names[text]
    for c in sorted((c for c in cs if c), key=lambda c: c["addr"]):
        sh = Shader(c)
        try:
            text = sh.hlsl()
            if len(sh.vfetch) > 32:   # Too Human's made vertex shaders f47cd46e, f31e8144 and f61653a1 fetch 17 to 32: most of its menu's skipped draws (2026-11-06)
                raise Unsupported("more than 32 vertex fetches")   # the host's input layout and XbShader.fetch take 32, Direct3D 11's input slots
        except Unsupported as e:   # the reason goes in the row, for the run log's skipped draws
            found.append((c, None, None, str(e)))
            continue
        found.append((c, sh, text, None))
    bc = None
    if code is not None:
        bc = Bytecode(code)
        wants = []
        for c, sh, text, why in found:
            if text is not None:
                wants.append((text, "ps_5_0" if c["kind"] == "ps" else "vs_5_0"))
                if c["kind"] == "vs":
                    wants.append((shader_extra.gs_rect(sh), "gs_5_0"))
        bc.run(wants)
    rows = []
    for c, sh, text, why in found:
        if text is None:
            rows.append('    {0x%08xu, %d, 0, 0, 0, 0, {0}, "%s", 0, 0, 0, 0, 0ull, 0, 0, {0}, 0, 0, 0x%08xu, 0, 0},' % (
                c["addr"], c["kind"] == "ps", why.replace("\\", "").replace('"', "'"), shader_extra.ucode_hash(c)))
            continue
        gtext = shader_extra.gs_rect(sh) if c["kind"] == "vs" else None
        gs = text_name(gtext) if gtext else "0"
        made = c["addr"] >= MADE and c["kind"] == "vs"
        fetch = ", ".join("%du" % (o + 1) for o in sh.fetch_at) if made and sh.fetch_at else "0"
        co, cl = bc.place(text, "ps_5_0" if c["kind"] == "ps" else "vs_5_0") if bc else (0, 0)
        go, gl = bc.place(gtext, "gs_5_0") if bc and gtext else (0, 0)
        rows.append(shader_cuse.row(c, sh, text_name(text), gs, fetch, (co, cl, go, gl), text))   # cgrp: the constants it reads (XB_CONST_USE)
    if report:
        shader_extra.report(found, bc, shader_extra.gs_rect, report)
    out += ["", "const XbShader xb_shader_table[] = {"] + (rows or ["    {0, 0, 0, 0, 0, 0}"]) + ["};",
            "const unsigned xb_shader_count = %d;" % len(rows), ""]
    if bc:
        out.insert(1, "/* %d texts compiled to bytecode at build time (%d new, %d reused from the cache), %d failed and are compiled by the host; %d bytes */" % (
            len(bc.code), bc.compiled, len(bc.code) - bc.compiled, len(bc.failed), len(bc.blob)))
        return NL.join(out), bytes(bc.blob)
    return NL.join(out)


def convert_all(image, base, outdir):
    data = pathlib.Path(image).read_bytes()
    outdir = pathlib.Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    report, unsupported = [], {}
    for c in find_containers(data, base):
        sh = Shader(c)
        entry = {"addr": "%08x" % c["addr"], "kind": c["kind"], "constants": [list(k) for k in sh.ctab],
                 "embedded_constants": sh.nlit, "slots": sh.nslots, "ucode_hash": "%08x" % shader_extra.ucode_hash(c)}
        try:
            text = sh.hlsl()
            name = "%s_%08x.hlsl" % (c["kind"], c["addr"])
            (outdir / name).write_text(text, encoding="utf-8", newline="\n")
            entry.update(file=name, vertex_inputs=[list(v) for v in sh.vfetch], samplers=sh.samplers,
                         outputs=sorted(i for i in sh.outs if i != "pos"), interpolators_in=sh.n_interp_in)
        except Unsupported as e:
            entry["unsupported"] = str(e)
            unsupported.setdefault(str(e), []).append("%08x" % c["addr"])
        report.append(entry)
    (outdir / "shaders.json").write_text(json.dumps(report, indent=1), encoding="utf-8", newline="\n")
    return report, unsupported


def survey(image, base):
    for c in find_containers(pathlib.Path(image).read_bytes(), base):
        try:
            steps, n = walk_program(c["ucode"])
        except Unsupported as e:
            print("%08x %s: %s" % (c["addr"], c["kind"], e))
            continue
        print("%08x %s size %x ucode %x (%d slots)  constants %s  embedded %d" % (
            c["addr"], c["kind"], c["size"], len(c["ucode"]), n,
            ", ".join("%s c%d+%d" % (k[0], k[2], k[3]) for k in ctab(c["container"])), len(c["prefix"]) // 16))
        for line in disasm(steps):
            print(line)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--image")
    ap.add_argument("--base", default="0x82000000")
    ap.add_argument("--list", action="store_true", help="print the disassembly of every container")
    ap.add_argument("--out", help="directory for the .hlsl files and shaders.json")
    ap.add_argument("--c-table", help="write the C table the port links (xb_shader_table) to this file")
    ap.add_argument("--packs", help="the game's data folder: write every shader container in its .gz packs to --blobs as <key>.bin")
    ap.add_argument("--blobs", help="the folder of <key>.bin containers (the workspace folder shaders, which gen_xbox.py reads)")
    ap.add_argument("--packs-raw", action="store_true", help="with --packs: every file under the folder, not only .gz packs (shader files read as they are)")
    ap.add_argument("--verify", action="store_true", help="convert and compile every container of --image and --blobs (;-separated folders), "
                    "write shaders.json to --out, print the counts; exit 1 on any refusal or compile failure")
    ap.add_argument("--cache", help="with --verify: the bytecode cache folder (default --out/shader_cache)")
    a = ap.parse_args()
    if a.packs:
        found, clash = pack_blobs(a.packs, a.packs_raw)
        pathlib.Path(a.blobs).mkdir(parents=True, exist_ok=True)
        for k, blob in found.items():
            pathlib.Path(a.blobs, "%08x.bin" % k).write_bytes(blob)
        print("%d shaders from the packs, %d keys two shaders share left out" % (len(found), len(clash)))
    if a.list:
        survey(a.image, int(a.base, 0))
    if a.c_table:
        pathlib.Path(a.c_table).write_text(c_table(a.image, int(a.base, 0)), encoding="utf-8", newline=NL)
    if a.verify:
        out = pathlib.Path(a.out or ".")
        out.mkdir(parents=True, exist_ok=True)
        blobs = [x for x in (a.blobs or "").split(";") if x.strip()]
        sys.exit(0 if shader_extra.verify(c_table, a.image, int(a.base, 0), blobs, a.cache or str(out / "shader_cache"), out / "shaders.json") else 1)
    if a.out:
        report, bad = convert_all(a.image, int(a.base, 0), a.out)
        print("%d shaders, %d converted" % (len(report), sum(1 for r in report if "file" in r)))
        for why, addrs in sorted(bad.items()):
            print("  cannot convert (%s): %s" % (why, " ".join(addrs)))


if __name__ == "__main__":
    main()
