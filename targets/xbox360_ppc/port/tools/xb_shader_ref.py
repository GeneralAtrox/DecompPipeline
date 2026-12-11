"""Reference evaluator for Xenos shader microcode: runs a program's ALU, control-flow and export instructions on float32 inputs in
Python, so the HLSL that shader_convert.py writes can be executed beside it and compared (xb_shader_oracle.py).

Written from the instruction-set facts already used by shader_decode.py (Xenia's ucode.h field layout, BSD-3-Clause, facts only; see
data/NOTICE-xenia.txt); it shares only the bit-field decoders, not the converter's HLSL rules. Covered: every vector and scalar opcode
the converter writes, predicates, kills, a0-relative constants, bool and predicate conditioned execs, forward jumps, vertex fetches,
2D/3D/cube pixel texture fetches and fixed-slot vertex texture fetches of a constant texel (TEXEL), pixel and vertex exports, and
vertex memory export (eA, eM0..eM4; mx_put: the stream constant's address, index, format, number format and byte order).
Refused (Refuse): loops, pixel memory export and other fetch kinds.

Nearest existing: targets/xbox360_ppc/port/tools/shader_convert.py - it turns microcode into HLSL text and never runs it; this runs the
microcode itself, the answer key the converted text is judged against.
"""
import numpy as np

from shader_decode import EXEC_END, MADE, alu_fields, bits, fetch_fields

F = np.float32
FMAX = F(3.402823466e+38)
TEXEL = np.array((0.25, 0.5, 0.75, 1.0), F)   # the texel every fake texture returns, in the harness too
CMP = {"==": np.equal, "!=": np.not_equal, ">": np.greater, ">=": np.greater_equal}
KILL_V = {24: "==", 25: ">", 26: ">=", 27: "!="}
PRED_V = {20: "==", 21: "!=", 22: ">", 23: ">="}


class Refuse(Exception):
    pass


def comps(sw):
    return [(i + bits(sw, 2 * i, 2)) & 3 for i in range(4)]


def clamp(v, lo, hi):   # Direct3D's min/max ignore a NaN operand (maxNum), and so does the console's clamp here
    return np.fmin(np.fmax(v, F(lo)), F(hi)).astype(F)


def ftz(v):   # denormals read as zero, as Direct3D 11 and the console's ALU do
    return np.where(np.abs(v) < F(1.17549435e-38), np.copysign(F(0), v), v).astype(F)


def rsqc(a):
    # Xbox 360 XDK, microcode_alu_scalar_rsqc.htm: replace signed infinities and preserve NaN.
    value = F(1) / np.sqrt(ftz(a))
    return np.copysign(FMAX, value) if np.isinf(value) else value


def xm(a, b):   # the console's multiply: 0 times anything (inf, NaN) is 0
    return np.where((a == 0) | (b == 0), F(0), a * b).astype(F)


def cube(s):
    x, y, z = s[2], s[3], s[0]
    if abs(z) >= abs(x) and abs(z) >= abs(y):
        n = F(-1) if z < 0 else F(1)
        return np.array((-y, x * n, 2 * z, 4.5 - 0.5 * n), F)
    if abs(y) >= abs(x):
        n = F(-1) if y < 0 else F(1)
        return np.array((z * n, x, 2 * y, 2.5 - 0.5 * n), F)
    n = F(-1) if x < 0 else F(1)
    return np.array((-y, -z * n, 2 * x, 0.5 - 0.5 * n), F)


def vector(op, a, b, c):
    if op in (0, 1, 2, 3):
        return (a + b, xm(a, b), np.fmax(a, b), np.fmin(a, b))[op].astype(F)
    if op in (4, 5, 6, 7):
        return CMP[("==", ">", ">=", "!=")[op - 4]](a, b).astype(F)
    if op in (8, 9, 10):
        return (a - np.floor(a), np.trunc(a), np.floor(a))[op - 8].astype(F)
    if op == 11:
        return (xm(a, b) + c).astype(F)
    if op in (12, 13, 14):
        t = (a == 0, a >= 0, a > 0)[op - 12]
        return np.where(t, b, c).astype(F)
    if op in (15, 16, 17):
        p = xm(a, b)
        p = p if op == 15 else np.array((p[0], p[1], p[2], 0), F) if op == 16 else np.array((p[0], p[1], 0, 0), F)
        d = F(F(F(p[0] + p[1]) + p[2]) + p[3])
        return np.full(4, F(d + c[0]) if op == 17 else d, F)
    if op == 18:
        return cube(a)
    if op == 19:
        return np.full(4, np.fmax(np.fmax(a[0], a[1]), np.fmax(a[2], a[3])), F)
    raise Refuse("vector op %d" % op)


def scalar(op, a, b, ps):
    """(result, predicate or None, kill) of scalar op on a, b and the previous scalar result ps."""
    one, zero = F(1), F(0)
    with np.errstate(all="ignore"):
        simple = {0: lambda: a + b, 1: lambda: a + ps, 2: lambda: zero if a == 0 or b == 0 else a * b,
                  3: lambda: zero if a == 0 or ps == 0 else a * ps, 5: lambda: np.fmax(a, b), 6: lambda: np.fmin(a, b),
                  7: lambda: one if a == 0 else zero, 8: lambda: one if a > 0 else zero, 9: lambda: one if a >= 0 else zero,
                  10: lambda: one if a != 0 else zero, 11: lambda: a - np.floor(a), 12: lambda: np.trunc(a), 13: lambda: np.floor(a),
                  14: lambda: np.exp2(a), 15: lambda: np.fmax(np.log2(a), -FMAX), 16: lambda: np.log2(a),
                  17: lambda: clamp(one / a, -FMAX, FMAX), 19: lambda: one / a, 20: lambda: rsqc(a),
                  22: lambda: one / np.sqrt(a), 23: lambda: clamp(np.floor(a + F(0.5)), -256, 255), 24: lambda: clamp(np.floor(a), -256, 255),
                  25: lambda: a - b, 26: lambda: a - ps, 40: lambda: np.sqrt(a), 48: lambda: np.sin(a), 49: lambda: np.cos(a),
                  42: lambda: zero if a == 0 or b == 0 else a * b, 43: lambda: zero if a == 0 or b == 0 else a * b,
                  44: lambda: a + b, 45: lambda: a + b, 46: lambda: a - b, 47: lambda: a - b}
        if op in simple:
            return F(ftz(simple[op]())), None, False
        if 35 <= op <= 39:
            hit = (a == 0, a > 0, a >= 0, a != 0, a == 1)[op - 35]
            return (one if hit else zero), None, True
        if 27 <= op <= 30:
            pn = bool((a == 0, a != 0, a > 0, a >= 0)[op - 27])
            return (zero if pn else one), pn, False
        if op == 31:
            return (zero if a == 1 else one if a == 0 else a), bool(a == 1), False
        if op == 32:
            s = F(a - 1)
            return (zero if s <= 0 else s), bool(s <= 0), False
        if op == 33:
            return FMAX, False, False
        if op == 34:
            return (zero if a == 0 else a), bool(a == 0), False
    raise Refuse("scalar op %d" % op)


# Memory export (vertex eA/eM0..eM4). The stream constant in eA, as its bits: x the address in dwords (bits 0..29), y 2^23 plus the element
# index (bits 0..22), z the byte order (bits 0..2), ColorFormat (bits 8..13) and number format (bits 16..18). Formats: dwords per element and
# channel bit widths, "h" halves, "f" floats; any other format writes nothing.
MX_FORMATS = {6: (1, (8, 8, 8, 8)), 7: (1, (10, 10, 10, 2)), 25: (1, (16, 16)), 26: (2, (16, 16, 16, 16)),
              31: (1, "h"), 32: (2, "h"), 36: (1, "f"), 37: (2, "f"), 38: (4, "f")}


def mx_int(v, nf, b):
    """One channel to a b-bit field: 0 unsigned fraction, 1 signed fraction, 2 unsigned and 3 signed integer (Direct3D conversions:
    NaN reads 0, out of range saturates, integers truncate)."""
    m = (1 << b) - 1
    with np.errstate(all="ignore"):
        if nf == 1:
            return int(np.rint(F(np.fmin(np.fmax(v, F(-1)), F(1)) * F(m >> 1)))) & m
        if nf in (2, 3):
            if np.isnan(v):
                return 0
            lo, hi = (0, 2**32 - 1) if nf == 2 else (-2**31, 2**31 - 1)
            return (lo if v <= lo else hi if v >= hi else int(np.trunc(v))) & m
        return int(np.rint(F(np.fmin(np.fmax(v, F(0)), F(1)) * F(m)))) & m


def mx_swap(w, e):
    if e == 1:
        return ((w & 0x00FF00FF) << 8) | ((w >> 8) & 0x00FF00FF)
    if e == 2 or e >= 4:
        return int.from_bytes(w.to_bytes(4, "little"), "big")
    return ((w << 16) | (w >> 16)) & 0xFFFFFFFF if e == 3 else w


def mx_put(ea, v, k):
    """The (address, dword) writes of eM<k> = v with eA = ea, in element order."""
    s = np.asarray(ea, F).view(np.uint32)
    e, f, nf = int(s[2]) & 7, (int(s[2]) >> 8) & 63, (int(s[2]) >> 16) & 7
    if f not in MX_FORMATS:
        return []
    n, layout = MX_FORMATS[f]
    if layout == "f":
        words = [int(x) for x in np.asarray(v, F).view(np.uint32)[:n]]
    elif layout == "h":
        with np.errstate(all="ignore"):   # Direct3D's f32tof16: a finite value past the half range saturates to +-65504, infinity stays
            fv = np.asarray(v, F)
            h = [int(x) for x in np.where(np.isfinite(fv), np.clip(fv, -65504, 65504), fv).astype(np.float16).view(np.uint16)]
        words = [h[2 * j] | h[2 * j + 1] << 16 for j in range(n)]
    else:
        fields, words, at = [mx_int(v[i], nf, b) for i, b in enumerate(layout)], [0] * n, 0
        for x, b in zip(fields, layout):
            words[at // 32] |= x << (at % 32)
            at += b
    base = ((int(s[0]) & 0x3FFFFFFF) << 2) + 4 * n * ((int(s[1]) & 0x7FFFFF) + k)
    order = [j ^ 1 if e == 4 and n >= 2 else j ^ 3 if e == 5 and n == 4 else j for j in range(n)]
    return [((base + 4 * order[j]) & 0x1FFFFFFC, mx_swap(words[j], e)) for j in range(n)]


def run(sh, inp, const, bools, textures=None, vid=0):
    """One invocation. sh: shader_convert.Shader after hlsl(); inp: 16 float4 (interpolators, or vertex fetches in fetch order);
    const: 256 float4; bools: 8 words. textures maps bindings to sample(fetch, coords, register_lod). vid: a memory-export vertex
    shader's vertex index (its r0.x). Returns ({output: float4}, killed); a memory-export shader's outputs add "mx", its (address, dword) writes."""
    ps_kind, lit = sh.kind == "ps", sh.literal_regs
    r = np.zeros((64, 4), F)
    if ps_kind:
        r[:16] = inp
    o = {k: np.zeros(4, F) for k in ("pos", "oC0", "oC1", "oC2", "oC3", "oDep", "misc", "eA") + tuple("i%d" % i for i in range(16))
         + tuple("eM%d" % i for i in range(5))}
    mx = not ps_kind and sh.uses_mx
    if mx:
        r[0, 0] = F(vid & 0xFFFFFF)
    mxw, records = [0], []

    def flush():
        for k in range(5):
            if mxw[0] >> k & 1:
                records.extend(mx_put(o["eA"], o["eM%d" % k], k))
        mxw[0] = 0
    st = {"p0": False, "a0": 0, "ps": F(0), "kill": False}
    blk, live, ended, jumps, nfetch, lod = None, False, False, [], 0, F(0)

    def cond(d, pred):
        term = st["p0"] if pred else bool(bools[d["bool_addr"] >> 5] >> (d["bool_addr"] & 31) & 1)
        return term if d["cond"] else not term

    def const_reg(n):
        return np.array(lit[n], F) if n in lit else const[n]

    for kind, x, d in sh.steps:
        if d is not None and d.get("op") in (7, 8):
            raise Refuse("loop")
        if kind == "cf" and d["op"] == 11:
            if not ended and not any(d["idx"] < t for t in jumps) and (d["uncond"] or cond(d, bool(d["pred"]))):
                jumps.append(d["target"])
            continue
        if d is not blk and (kind != "cf" or d["op"] in (1, 2, 3, 4, 5, 6, 13, 14)):
            ended |= live and blk["op"] in EXEC_END
            blk = d
            live = not ended and not any(d["idx"] < t for t in jumps) and (d["op"] in (1, 2) or cond(d, d["op"] in (5, 6)))
        if kind == "cf":
            if x == "ALLOC" and mx:   # an allocation ends a memory-export block: its eM writes go to memory now
                flush()
            continue
        if kind == "fetch":
            f = fetch_fields(x)
            k, nfetch = nfetch, nfetch + (f["op"] == 0)
            if not live or (f["predicated"] and st["p0"] != bool(f["pred_cond"])):
                continue
            if f["op"] == 0:
                if k >= 16:
                    raise Refuse("more than 16 vertex fetches")
                made = sh.c["addr"] >= MADE and sh.c["container"][:3] != b"\x10\x2a\x0e"
                src = inp[k]
                if not made and f["exp_adjust"]:
                    src = np.ldexp(src, f["exp_adjust"])
            elif f["op"] == 1 and (f["const"] <= 16 if ps_kind else f["const"] == 16):
                made, src = False, TEXEL
                if textures is not None:
                    if f["const"] not in textures:
                        raise Refuse("texture binding missing")
                    coords = [r[f["src"], bits(f["src_swz"], 2 * i, 2)] for i in range(3)]
                    src = textures[f["const"]](f, coords, lod)
            elif f["op"] == 24 and ps_kind:
                lod = r[f["src"], f["src_swz"] & 3]
                continue
            else:
                raise Refuse("fetch %d" % f["op"])
            for i in range(4):
                sw = (f["dst_swz"] >> (3 * i)) & 7
                if sw == 6:
                    raise Refuse("fetch swizzle 6")
                if sw != 7:
                    r[f["dst"], i] = src[i] if made else src[sw] if sw < 4 else F(sw == 5)
            continue
        if not live:
            continue
        a = alu_fields(x)
        if a["predicated"] and st["p0"] != bool(a["pred_cond"]):
            continue
        if a["export"] and (32 <= a["vdest"] <= 37) and not mx:
            raise Refuse("memory export")
        S = []
        for i in range(3):
            reg = a["reg"][i]
            if a["sel"][i]:
                v = np.abs(r[reg & 63]) if reg & 0x80 else r[reg & 63]
            else:
                rel = a["c1_rel"] if sum(1 for j in range(i) if not a["sel"][j]) else a["c0_rel"]
                n = st["a0"] + reg if rel and a["addr_abs"] else reg
                v = const_reg(n) if 0 <= n < 256 else np.zeros(4, F)
                v = np.abs(v) if a["abs_const"] else v
            v = v[comps(a["swz"][i])]
            S.append(ftz(-v if a["neg"][i] else v.copy()))
        vop, sop, tail, vr, s = a["vop"], a["sop"], {}, None, None
        with np.errstate(all="ignore"):
            if vop in PRED_V:
                f = CMP[PRED_V[vop]]
                tail["p0"] = bool(S[0][3] == 0 and f(S[1][3], 0))
                vr = np.full(4, F(0) if (S[0][0] == 0 and f(S[1][0], 0)) else F(S[0][0] + 1), F)
            elif vop in KILL_V:
                vr = np.full(4, F(np.any(CMP[KILL_V[vop]](S[0], S[1]))), F)
                st["kill"] |= ps_kind and vr[0] != 0
            elif vop == 29:
                tail["a0"] = int(clamp(np.floor(S[0][3] + F(0.5)), -256, 255))
                vr = np.fmax(S[0], S[1]).astype(F)
            elif a["vmask"]:
                vr = vector(vop, *S)
            if vr is not None and a["vclamp"] and vop not in KILL_V:
                vr = clamp(vr, 0, 1)
            if sop != 50:
                sw = comps(a["swz"][2])
                if 42 <= sop <= 47:
                    reg2 = (a["swz"][2] & 0x3C) | (a["sel"][2] << 1) | (sop & 1)
                    wrap = np.abs if a["abs_const"] else (lambda v: v)
                    sa, sb = wrap(const_reg(a["reg"][2]))[sw[3]], wrap(r[reg2])[sw[0]]
                    sa, sb = (-sa, -sb) if a["neg"][2] else (sa, sb)
                else:
                    sa, sb = S[2][3], S[2][0 if vop not in (11, 12, 13, 14, 17) else 2]
                s, pn, kill = scalar(sop, *ftz(np.array((sa, sb, st["ps"]), F)))
                s = F(clamp(np.array([s], F), 0, 1)[0]) if a["sclamp"] else s
                st["kill"] |= ps_kind and kill and s != 0
                if pn is not None:
                    tail["p0"] = pn
                if sop in (23, 24):
                    tail["a0"] = int(s)

        def dest(idx):
            if not a["export"]:
                return r[idx]
            name = ({62: "pos", 63: "misc", 32: "eA"}.get(idx) or ("i%d" % idx if idx < 16 else "eM%d" % (idx - 33) if mx and 33 <= idx <= 37
                    else None)) if not ps_kind else \
                ("oC%d" % idx if idx < 4 else "oDep" if idx == 61 else None)
            if name is None:
                raise Refuse("export register %d" % idx)
            return o[name]
        both = a["vmask"] & a["smask"] if a["export"] and sop != 50 else 0
        vm, sm = a["vmask"] & ~both, a["smask"] & ~both
        for i in range(4):
            if vm >> i & 1:
                dest(a["vdest"])[i] = vr[i]
        if s is not None:
            for i in range(4):
                if sm >> i & 1:
                    dest(a["vdest"] if a["export"] else a["sdest"])[i] = s
                if both >> i & 1:
                    dest(a["vdest"])[i] = F(1 if a["sdest_rel"] else 0)
            st["ps"] = s
        if a["export"] and mx and 33 <= a["vdest"] <= 37 and (vm or sm or both):
            mxw[0] |= 1 << (a["vdest"] - 33)
        st.update(tail)
    if ps_kind:
        out = {"c%d" % i: o["oC%d" % i] for i in range(4)}
        out["depth"] = np.array((clamp(o["oDep"][:1], 0, 1)[0], 0, 0, 0), F)
    else:
        out = {"pos": o["pos"], **{"i%d" % i: o["i%d" % i] for i in range(16)}}
        if mx:
            flush()
            out["mx"] = records
    return out, st["kill"]
