"""NV2A vertex programs (VP1.1) for the clean-room GPU reference: the 128-bit instructions run on NumPy arrays of
vertices, an assembler for synthetic scenes, and D3D8 vertex declarations (stream, offset and type per input register).

Nearest existing: targets/xbox_x86/port/runtime/xbp_d3d_vsh.c - the kit's own interpreter, the code under test, which a
reference must not share.
"""

import struct

import numpy as np

MAC = {"nop": 0, "mov": 1, "mul": 2, "add": 3, "mad": 4, "dp3": 5, "dph": 6, "dp4": 7, "dst": 8, "min": 9, "max": 10,
       "slt": 11, "sge": 12, "arl": 13}
ILU = {"nop": 0, "mov": 1, "rcp": 2, "rcc": 3, "rsq": 4, "exp": 5, "log": 6, "lit": 7}
MUX = {"r": 1, "v": 2, "c": 3}
OUT = {"pos": 0, "d0": 3, "d1": 4, "fog": 5, "pts": 6, "b0": 7, "b1": 8, "t0": 9, "t1": 10, "t2": 11, "t3": 12}


def _swizzle(s):
    s = (s + s[-1] * 4)[:4]
    return sum("xyzw".index(ch) << (6 - 2 * k) for k, ch in enumerate(s))


def _mask(m):
    return sum(8 >> "xyzw".index(ch) for ch in m)


def assemble(prog):
    """prog: [(mac, ilu, dst, a, b, c)]: dst (kind 'o' | 'r' | 'c', index or OUT name, mask); a source (mux, index,
    swizzle, negate) or None. Returns the function's bytes: 0x2078 | n << 16, then four words an instruction."""
    out = [0x2078 | len(prog) << 16]
    for i, (mac, ilu, dst, *srcs) in enumerate(prog):
        w1, w2, w3 = MAC[mac] << 21 | ILU[ilu] << 25, 0, 0
        fields = []
        for s in srcs:
            mux, idx, sw, neg = s or ("r", 0, "xyzw", 0)
            if mux == "c":
                w1 |= (idx & 0xFF) << 13
            if mux == "v":
                w1 |= (idx & 0xF) << 9
            fields.append((MUX[mux], idx if mux == "r" else 0, _swizzle(sw), int(neg)))
        (am, ar, asw, an), (bm, br, bsw, bn), (cm, cr, csw, cn) = fields
        w1 |= asw | an << 8
        w2 |= am << 26 | ar << 28 | bn << 25 | bsw << 17 | br << 13 | bm << 11 | cn << 10 | csw << 2 | cr >> 2
        w3 |= (cr & 3) << 30 | cm << 28
        kind, idx, mask = dst
        if kind == "r":
            w3 |= (_mask(mask) << 16 if mac == "nop" else _mask(mask) << 24) | idx << 20
        else:
            idx = OUT.get(idx, idx)
            w3 |= _mask(mask) << 12 | (idx & 0xFF) << 3 | (kind == "o") << 11 | (mac == "nop") << 2
        w3 |= i == len(prog) - 1
        out += [0, w1, w2, w3]
    return struct.pack(f"<{len(out)}I", *out)


def _f(w, word, lo, n):
    return (w[word] >> lo) & ((1 << n) - 1)


def uses_viewport(code):
    return any(_f(w, 1, 13, 8) in (58, 59) and 3 in (_f(w, 2, 26, 2), _f(w, 2, 11, 2), _f(w, 3, 28, 2))
               for w in code)


def run(code, v, consts, viewport=False):
    """code: (n, 4) words; v: (N, 16, 4) inputs; consts: (192, 4). Returns the (N, 13, 4) outputs (oPos 0, oD0 3, oT0 9)."""
    n = v.shape[0]
    r = np.zeros((n, 16, 4), np.float32)
    out = np.zeros((n, 13, 4), np.float32)
    out[:, 3] = 1.0
    out[:, 10, 3] = 1.0
    a0 = np.zeros(n, np.int64)
    consts = np.asarray(consts, np.float32)
    for w in code:
        def src(neg, sw, reg, mux):
            if mux == 1:
                s = r[:, reg]
            elif mux == 2:
                s = v[:, _f(w, 1, 9, 4)]
            elif mux == 3:
                ci = _f(w, 1, 13, 8) + (a0 if _f(w, 3, 1, 1) else 0)
                s = np.where((np.asarray(ci) >= 0)[..., None] & (np.asarray(ci) < 192)[..., None],
                             consts[np.clip(ci, 0, 191)], 0).astype(np.float32) * np.ones((n, 1), np.float32)
                if viewport:
                    s = np.where((np.asarray(ci) == 58)[..., None], 1.0, s)
                    s = np.where((np.asarray(ci) == 59)[..., None], 0.0, s)
            else:
                s = np.zeros((n, 4), np.float32)
            s = s[:, [(sw >> (6 - 2 * k)) & 3 for k in range(4)]]
            return -s if neg else s
        a = src(_f(w, 1, 8, 1), _f(w, 1, 0, 8), _f(w, 2, 28, 4), _f(w, 2, 26, 2))
        b = src(_f(w, 2, 25, 1), _f(w, 2, 17, 8), _f(w, 2, 13, 4), _f(w, 2, 11, 2))
        c = src(_f(w, 2, 10, 1), _f(w, 2, 2, 8), _f(w, 2, 0, 2) << 2 | _f(w, 3, 30, 2), _f(w, 3, 28, 2))
        mo, io = _f(w, 1, 21, 4), _f(w, 1, 25, 3)
        # VP instructions can produce infinities and NaNs. The draw records them before rasterization.
        with np.errstate(over="ignore", invalid="ignore"):
            m, lres = _mac(mo, a, b, c), _ilu(io, c)
        if mo == 13:
            index = a[:, 0]
            a0 = np.floor(np.where(np.isfinite(index) & (np.abs(index) < 2**31), index, -2**31)).astype(np.int64)

        def put(dst, val, mask):
            for k in range(4):
                if mask & (8 >> k):
                    dst[:, k] = val[:, k]
        if mo and mo != 13 and _f(w, 3, 24, 4):
            put(r[:, _f(w, 3, 20, 4)], m, _f(w, 3, 24, 4))
        if io and _f(w, 3, 16, 4):
            put(r[:, 1 if mo else _f(w, 3, 20, 4)], lres, _f(w, 3, 16, 4))
        om, at = _f(w, 3, 12, 4), _f(w, 3, 3, 8)
        if om and _f(w, 3, 11, 1) and at < 13:
            put(out[:, at], lres if _f(w, 3, 2, 1) else m, om)
            if at == 0:
                r[:, 12] = out[:, 0]  # oPos and r12 are one register
        if _f(w, 3, 0, 1):
            break
    return out


def _mac(op, a, b, c):
    if op in (5, 6, 7):
        d = (a[:, :3] * b[:, :3]).sum(1) + (a[:, 3] * b[:, 3] if op == 7 else b[:, 3] if op == 6 else 0)
        return np.repeat(d[:, None], 4, 1)
    if op == 8:
        return np.stack([np.ones(len(a), np.float32), a[:, 1] * b[:, 1], a[:, 2], b[:, 3]], 1)
    table = {1: lambda: a, 2: lambda: a * b, 3: lambda: a + c, 4: lambda: a * b + c, 9: lambda: np.minimum(a, b),
             10: lambda: np.maximum(a, b), 11: lambda: (a < b).astype(np.float32), 12: lambda: (a >= b).astype(np.float32)}
    return table.get(op, lambda: np.zeros_like(a))()


def _ilu(op, c):
    x = c[:, 0]
    with np.errstate(divide="ignore", invalid="ignore"):
        if op == 1:
            return c.copy()
        if op in (2, 3):
            x = 1.0 / x
            if op == 3:
                x = np.where(x > 0, np.clip(x, 5.42101e-20, 1.884467e19), np.clip(x, -1.884467e19, -5.42101e-20))
        elif op == 4:
            x = 1.0 / np.sqrt(np.abs(x))
        elif op == 5:
            e = np.floor(x)
            return np.stack([2.0 ** e, x - e, 2.0 ** x, np.ones_like(x)], 1).astype(np.float32)
        elif op == 0 or op > 7:
            return np.zeros_like(c)
        else:
            return _log_lit(op, c)
    return np.repeat(x[:, None], 4, 1).astype(np.float32)


def _log_lit(op, c):
    x = np.abs(c[:, 0])
    if op == 6:
        e = np.where(x > 0, np.floor(np.log2(np.where(x > 0, x, 1))), -np.inf)
        return np.stack([e, np.where(x > 0, x / 2.0 ** np.where(x > 0, e, 0), 0), np.where(x > 0, np.log2(np.where(x > 0, x, 1)), -np.inf),
                         np.ones_like(x)], 1).astype(np.float32)
    e = np.clip(c[:, 3], -128, 128)
    return np.stack([np.ones_like(x), np.maximum(c[:, 0], 0), np.where(c[:, 0] > 0, np.maximum(c[:, 1], 0) ** e, 0),
                     np.ones_like(x)], 1).astype(np.float32)


def type_size(t):
    n, f = t >> 4, t & 0xF
    return 12 if t == 0x72 else 4 * n if f == 2 else 4 if f in (0, 6) else 2 * n if f in (1, 5) else n


def parse_decl(rd32, addr):
    """{register: (stream, offset, type)} from D3D8 declaration tokens: STREAM (1 << 29 | s), data (2 << 29 | type << 16
    | register, or a skip of n dwords with bit 28), END (0xFFFFFFFF)."""
    inputs, stream, off = {}, 0, {}
    for k in range(1024):
        t = rd32(addr + 4 * k)
        if t == 0xFFFFFFFF:
            break
        if t >> 29 == 1:
            stream = t & 0xF
        elif t >> 29 == 2 and t & 0x10000000:
            off[stream] = off.get(stream, 0) + 4 * ((t >> 16) & 0xF)
        elif t >> 29 == 2:
            typ = (t >> 16) & 0xFF
            inputs[t & 0x1F] = (stream, off.get(stream, 0), typ)
            off[stream] = off.get(stream, 0) + type_size(typ)
    return inputs


def fetch(typ, raw):
    """One input as float4 (missing components 0, 0, 0, 1) from its bytes."""
    n, f, o = typ >> 4, typ & 0xF, [0.0, 0.0, 0.0, 1.0]
    if typ == 0x72:
        o[0], o[1], o[3] = struct.unpack_from("<3f", raw)
    elif f == 2:
        o[:min(n, 4)] = struct.unpack_from(f"<{min(n, 4)}f", raw)
    elif f == 0:
        o = [raw[2] / 255.0, raw[1] / 255.0, raw[0] / 255.0, raw[3] / 255.0]
    elif f in (1, 5):
        vals = struct.unpack_from(f"<{min(n, 4)}h", raw)
        o[:len(vals)] = [x / 32767.0 if f == 1 else float(x) for x in vals]
    elif f == 4:
        o[:min(n, 4)] = [x / 255.0 for x in raw[:min(n, 4)]]
    elif f == 6:
        packed, = struct.unpack_from("<I", raw)
        for i, (shift, bits) in enumerate(((0, 11), (11, 11), (22, 10))):
            sign = 1 << (bits - 1)
            word = packed >> shift & (2 * sign - 1)
            o[i] = ((word ^ sign) - sign) / (sign - 1)
    return o
