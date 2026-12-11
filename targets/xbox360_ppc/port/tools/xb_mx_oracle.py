"""Memory export (memexport) for the Xenos shader micro-oracle (xb_shader_oracle.py): a vertex shader that writes eA/eM0..eM4 is run
under a set of stream constants (every written ColorFormat, number format and byte order) in the reference (xb_shader_ref.mx_put) and on
WARP (the converted text's xb_mx log, shader_extra.MX_FN), and the two (address, dword) logs must agree, address by address, each dword
decoded by its format: fixed-point channels within 1 step, floats and halves within tol.

Nearest existing: xb_shader_oracle.py - it compares a shader's register outputs and skipped memory export; this adds the export log.
"""
import random

import numpy as np

import xb_shader_ref as ref
from shader_decode import alu_fields

F = np.float32
MX_N = 16             # invocations per stream constant
MX_BYTES = 8 + 8 * 2048
BASE = 0x40000000 | (0x0A000000 >> 2)   # x: the address in dwords, bit 30 set as the console's stream constants (a normal float)
FORMATS = [(f, nf, (i + nf) % 6) for i, f in enumerate(sorted(ref.MX_FORMATS))
           for nf in ((0, 1, 2, 3) if isinstance(ref.MX_FORMATS[f][1], tuple) else (0,))] + [(4, 0, 0)]   # 5_6_5: writes nothing


def stream(fmt, nf, e):
    return np.array((BASE, 0x4B000000, 0x4B000000 | nf << 16 | fmt << 8 | e, 0x4B000000), np.uint32).view(F)


def address_sources(sh):
    """{constant register: "stream" | "scale"} for the non-literal constants the eA write reads, or None when eA comes from none:
    MULADD's addend (and any other constant) takes the stream constant, its multiplicands a y-lane scale of 8 (elements apart)."""
    regs = {}
    for kind, words, _ in sh.steps:
        if kind != "alu":
            continue
        a = alu_fields(words)
        if not (a["export"] and a["vdest"] == 32):
            continue
        for i in range(3):
            if not a["sel"][i] and a["reg"][i] not in sh.literal_regs:
                regs[a["reg"][i]] = ("scale", a["swz"][i]) if a["vop"] == 11 and i < 2 else ("stream", 0)
    return regs or None


def variants(sh, const):
    regs = address_sources(sh)
    if regs is None:
        return None
    out = []
    for fmt, nf, e in FORMATS:
        c = np.array(const, F)
        for n, (role, swz) in regs.items():
            if role == "stream":
                c[n] = stream(fmt, nf, e)
            else:
                c[n] = 0
                c[n][ref.comps(swz)[1]] = 8
        out.append((c, (fmt, nf, e)))
    return out


def log_records(log):
    n = min(int(log[0]), (len(log) - 2) // 2)
    return [(int(log[2 + 2 * i]), int(log[3 + 2 * i])) for i in range(n)], int(log[0])


def decode(word, fmt, nf, e):
    w = ref.mx_swap(word, e)   # every byte order is its own inverse
    _, layout = ref.MX_FORMATS[fmt]
    if layout == "f":
        return [float(np.array(w, np.uint32).view(F))], True
    if layout == "h":
        return [float(np.array(w & 0xFFFF, np.uint16).view(np.float16)), float(np.array(w >> 16, np.uint16).view(np.float16))], True
    widths = layout if fmt != 26 else (16, 16)
    vals, at = [], 0
    for b in widths:
        x = (w >> at) & ((1 << b) - 1)
        vals.append(x - (1 << b) if nf in (1, 3) and x >> (b - 1) else x)
        at += b
    return vals, False


def compare(exp, got, fmt, tol):
    """(worst float error, the first disagreement as text or None)."""
    fmt, nf, e = fmt
    if len(exp) != len(got):
        return 0.0, "%d writes expected, %d logged" % (len(exp), len(got))
    worst = 0.0
    for (ea, ew), (ga, gw) in zip(sorted(exp), sorted(got)):
        if ea != ga:
            return worst, "address %08x expected, %08x logged" % (ea, ga)
        (ev, real), (gv, _) = decode(ew, fmt, nf, e), decode(gw, fmt, nf, e)
        for x, y in zip(ev, gv):
            if real:
                if np.isnan(x) or np.isnan(y) or np.isinf(x) or np.isinf(y):
                    bad = not (x == y or (np.isnan(x) and np.isnan(y)))
                else:
                    worst = max(worst, abs(x - y))
                    bad = abs(x - y) > tol * max(1.0, abs(x))
            else:
                bad = abs(x - y) > 1
            if bad:
                return worst, "%08x: expected %08x, logged %08x" % (ea, ew, gw)
    return worst, None


def program(oracle, rng):
    """A random vertex program in one exec block: r9 keeps the vertex index, a few ALU instructions on r0..r5 and c0..c15,
    eA = r9.x * c21 + c20, then eM0..eM<k-1> from r1.."""
    xxxx = 0 | 3 << 2 | 2 << 4 | 1 << 6
    k = rng.randint(1, 5)   # one exec block holds at most seven instructions
    body = [oracle.alu(2, 50, 9, 15, regs=(0, 0, 0))] + oracle.program(rng)[:5 - k]
    body.append(oracle.alu(11, 50, 32, 15, export=1, regs=(9, 21, 20), sel=(1, 0, 0), swz=(xxxx, 0, 0)))
    for k in range(k):
        body.append(oracle.alu(2, 50, 33 + k, 15, export=1, regs=(1 + k % 5, 1 + k % 5, 0)))
    return body


def synthetic(oracle, warp, count, seed=3, transform=None):
    rng = random.Random(seed)
    return [oracle.check(oracle.container(program(oracle, rng), 0x2000 + i, kind="vs"), warp, transform=transform) for i in range(count)]


# Planted converter faults in the export text: each must turn up as a mismatch
PLANTS = (("(k ^ 1u)", "k"), ("(float)(m >> 1)", "(float)m"), ("(v << 16) | (v >> 16)", "v"),
          ("f32tof16(v.z) | (f32tof16(v.w) << 16)", "f32tof16(v.w) | (f32tof16(v.z) << 16)"), ("+ k, at", "+ k * 2u, at"))


def plant(oracle, warp):
    base = sum(r["status"] != "ok" for r in synthetic(oracle, warp, 6))
    caught = [any(r["status"] == "mismatch" for r in synthetic(oracle, warp, 6, transform=lambda t, a=a, b=b: t.replace(a, b)))
              for a, b in PLANTS]
    return base, caught
