"""Tier-1 Xenos shader micro-oracle: runs each shader's microcode in the reference evaluator (xb_shader_ref.py) and the HLSL that
shader_convert.py writes for it on headless Direct3D 11 WARP (xb_shader_warp.py), on the same random inputs, constants and bools,
and compares every output lane. A shader whose max_abs_err passes tol (relative: tol * max(1, |expected|)) or whose kill or
finiteness differs gets a gpu_repair_pack folder. A memory-export vertex shader is run under every export format, number format and
byte order (xb_mx_oracle.py) and its (address, dword) log compared too. A failure gets a gpu_repair_pack folder: manifest.json, the container and microcode, the HLSL, the disassembly, and
the first failing invocation's inputs, expected and got.

  py -3.12 -W error xb_shader_oracle.py --game fullauto --image IMAGE.bin [--blobs DIR]... [--raw DIR] [--packs DIR] [--limit 60] [--out DIR]
  py -3.12 -W error xb_shader_oracle.py --synthetic 200 [--out DIR]     random ALU programs, every converted opcode
  py -3.12 -W error xb_shader_oracle.py --rsqc-boundary                 exact RECIPSQ_CLAMP edge cases, with and without saturate
  py -3.12 -W error xb_shader_oracle.py --fetch                       native packed VFETCH and sampled TFETCH
  py -3.12 -W error xb_shader_oracle.py --plant                           planted converter faults must all be caught
  py -3.12 -W error xb_shader_oracle.py --memexport 24                    random memory-export vertex programs
No window, no game run. Exit 1 on any mismatch (or a planted fault missed).

Nearest existing: targets/xbox360_ppc/port/tools/shader_extra.py (verify) - it proves every converted text compiles; nothing
proved the compiled text computes what the microcode does. Xenia's own shader tools need the emulator build and its GPL-free
status is not ours to judge, so the reference here is clean-room.
"""
import argparse
import json
import pathlib
import random
import struct
import sys

import numpy as np

import shader_convert as sc
import shader_extra
import xb_mx_oracle as mxo
import xb_shader_ref as ref
from xb_shader_warp import Warp, harness

N = 64
KIT = struct.pack("<8f20I", 0, 0, 0, 0, 0, 7, 1, 0, 0, 0, 1, 0, *([0] * 16))   # xb_at.y 7: no alpha test; xb_gam.z 1: kills on
SPECIAL = np.array((0.0, -0.0, 1.0, -1.0, 0.5, -0.5, 2.0, 4096.0, -4096.0,
                    2.0**-149, -2.0**-149, 2.0**-126, -2.0**-126), np.float32)


def inputs(seed):
    rng = np.random.default_rng(seed)

    def draw(shape):
        v = rng.uniform(-2, 2, shape).astype(np.float32)
        pick = rng.random(shape) < 0.2
        v[pick] = SPECIAL[rng.integers(0, len(SPECIAL), int(pick.sum()))]
        v.flat[:len(SPECIAL)] = SPECIAL
        return v
    return draw((N, 16, 4)), draw((256, 4)), [int(x) for x in rng.integers(0, 1 << 32, 8, dtype=np.uint64)]


def compare(exp, got, tol):
    """(max_abs_err over finite lanes, first bad lane or None)."""
    worst, bad = 0.0, None
    for i in range(4):
        e, g = float(exp[i]), float(got[i])
        if np.isnan(e) or np.isnan(g) or np.isinf(e) or np.isinf(g):
            if not (e == g or (np.isnan(e) and np.isnan(g))):
                bad = bad if bad is not None else i
            continue
        err = abs(e - g)
        worst = max(worst, err)
        if err > tol * max(1.0, abs(e)) and bad is None:
            bad = i
    return worst, bad


def check(c, warp, tol=1e-3, out=None, game="synthetic", transform=None):
    """One container: {"status": ok|mismatch|refused|unsupported|harness, ...}."""
    sh = sc.Shader(c)
    row = {"addr": "%08x" % c["addr"], "kind": c["kind"], "ucode_hash": "%08x" % shader_extra.ucode_hash(c)}
    try:
        text = sh.hlsl()
    except (sc.Unsupported, KeyError, IndexError) as e:
        return dict(row, status="refused", why=str(e))
    mx = sh.uses_mx and sh.kind == "vs"
    if (sh.uses_mx and not mx) or "CalculateLevelOfDetail" in text:
        return dict(row, status="unsupported", why="pixel memory export or level-of-detail fetch")
    seed = shader_extra.ucode_hash(c)
    inp, const, bools = inputs(seed)
    runs = mxo.variants(sh, const) if mx else [(const, None)]
    if runs is None:
        return dict(row, status="unsupported", why="memory export address from no constant")
    src = harness(sh, transform(text) if transform else text)
    kit = bytearray(KIT)
    struct.pack_into("<8I", kit, 48, *bools)
    code, msg = warp.compile(src)
    if code is None:
        return dict(row, status="harness", why=msg.strip().splitlines()[0] if msg else "compile failed")
    names = ["c0", "c1", "c2", "c3", "depth"] if sh.kind == "ps" else ["pos"] + ["i%d" % i for i in range(16)]
    used = names[:1] + [n for n in names[1:] if (n[1:].isdigit() and (int(n[1:]) in sh.outs)) or (n == "depth" and "depth" in sh.outs)]
    worst, writes, n = 0.0, 0, mxo.MX_N if mx else N
    for cst, fmt in runs:
        try:
            exp = [ref.run(sh, inp[t], cst, bools, vid=t) for t in range(n)]
        except ref.Refuse as e:
            return dict(row, status="unsupported", why=str(e))
        got = warp.run(code, cst, bytes(kit), inp[:n], mx_bytes=mxo.MX_BYTES if mx else 0)
        if mx:
            got, log = got
            logged, count = mxo.log_records(log)
            want = [w for t in range(n) for w in exp[t][0]["mx"]]
            e, why = mxo.compare(want, logged, fmt, tol)
            worst, writes = max(worst, e), writes + len(want)
            if why or count != len(logged):
                return fail(row, c, sh, text, out, game, 0, "mx format %d number %d order %d" % fmt, why or "log overflow", count,
                            inp[0], worst, tol)
        for t in range(n):
            want, killed = exp[t]
            if bool(got[t, -1, 0]) != bool(killed):
                return fail(row, c, sh, text, out, game, t, "kill", float(killed), float(got[t, -1, 0]), inp[t], worst, tol)
            if killed:
                continue
            for name in used:
                e, b = compare(want[name], got[t, names.index(name)], tol)
                worst = max(worst, e)
                if b is not None:
                    return fail(row, c, sh, text, out, game, t, "%s.%s" % (name, "xyzw"[b]), want[name].tolist(),
                                got[t, names.index(name)].tolist(), inp[t], worst, tol)
    return dict(row, status="ok", max_abs_err=worst, **({"mx_writes": writes, "mx_runs": len(runs)} if mx else {}))


def fail(row, c, sh, text, out, game, t, lane, exp, got, inp, worst, tol):
    row = dict(row, status="mismatch", invocation=t, lane=lane, expected=exp, got=got, max_abs_err=worst, tol=tol)
    if out:
        d = pathlib.Path(out) / ("%s_%s_%s" % (game, c["kind"], row["ucode_hash"]))
        d.mkdir(parents=True, exist_ok=True)
        (d / "shader.bin").write_bytes(c["container"] + c["prefix"] + c["ucode"])
        (d / "shader.hlsl").write_text(text, encoding="utf-8", newline="\n")
        (d / "disasm.txt").write_text("\n".join(sc.disasm(sh.steps)) + "\n", encoding="utf-8", newline="\n")
        man = dict(row, format="gpu_repair_pack_v1", console="xbox360", game=game, inputs=np.asarray(inp).tolist(),
                   files=["shader.bin", "shader.hlsl", "disasm.txt"], reproduce="xb_shader_oracle.py --game <game> --blobs <this folder> (shader.bin renamed <key>.bin)")
        (d / "manifest.json").write_text(json.dumps(man, indent=1), encoding="utf-8", newline="\n")
        row["pack"] = str(d)
    return row


# ---- synthetic programs: encoders for the microcode fields shader_decode.alu_fields reads ----

def cf_exec(addr, count, fetch_slots=()):
    sequence = sum(1 << (2 * slot) for slot in fetch_slots)
    return addr | count << 12 | sequence << 16 | 2 << 44   # EXEC_END


def alu(vop, sop, vdest, vmask, sdest=0, smask=0, export=0, regs=(0, 0, 0), sel=(1, 1, 1), swz=(0, 0, 0), neg=(0, 0, 0),
        clamp=(0, 0), pred=None, sdest_rel=0):
    w0 = vdest | sdest << 8 | sdest_rel << 14 | export << 15 | vmask << 16 | smask << 20 | clamp[0] << 24 | clamp[1] << 25 | sop << 26
    w1 = swz[0] << 16 | swz[1] << 8 | swz[2] | neg[0] << 26 | neg[1] << 25 | neg[2] << 24
    if pred is not None:
        w1 |= 1 << 28 | pred << 27
    w2 = regs[0] << 16 | regs[1] << 8 | regs[2] | vop << 24 | sel[0] << 31 | sel[1] << 30 | sel[2] << 29
    return w0, w1, w2


def container(instrs, addr, fetch_slots=(), kind="ps"):
    a, b = cf_exec(1, len(instrs), fetch_slots), 0
    words = [a & 0xFFFFFFFF, (a >> 32) & 0xFFFF | (b & 0xFFFF) << 16, b >> 16] + [w for i in instrs for w in i]
    ucode = struct.pack(">%dI" % len(words), *words)
    head = struct.pack(">IIIIIIII", 0x102A1100 | int(kind == "vs"), 0x30, len(ucode), 0, 0x18, 0, 0, 0) + bytes(0x10)
    return sc.container_at(head + ucode, 0, addr)


def program(rng, force_vop=None, force_sop=None):
    """A random pixel program: a few ALU instructions on r0..r5 and c0..c15, then r0..r3 exported to oC0."""
    vops = sorted(sc.VEC_EXPR) + [20, 21, 22, 23, 29]
    sops = sorted(k for k in sc.SCA_EXPR if k not in sc.KILL_SCA) + sorted(sc.PRED_SCA)
    out = []
    for i in range(rng.randint(2, 7)):
        sel = tuple(rng.random() < 0.7 for _ in range(3))
        regs = tuple(rng.randrange(6) | (0x80 if rng.random() < 0.1 else 0) if s else rng.randrange(16) for s in sel)
        out.append(alu(rng.choice(vops), rng.choice(sops), rng.randrange(6), rng.randrange(16), rng.randrange(6), rng.randrange(16), 0,
                       regs, sel, tuple(rng.randrange(256) for _ in range(3)), tuple(rng.random() < 0.2 for _ in range(3)),
                       (rng.random() < 0.2, rng.random() < 0.2), rng.randrange(2) if rng.random() < 0.15 else None))
    k = rng.randrange(4)
    if force_vop is not None or force_sop is not None:   # the forced op last, all its lanes into the exported register
        out.append(alu(force_vop or 0, 50 if force_sop is None else force_sop, k, 15 if force_vop is not None else 0, k,
                       15 if force_sop is not None else 0, 0, tuple(rng.randrange(6) for _ in range(3)), (1, 1, 1),
                       tuple(rng.randrange(256) for _ in range(3))))
        out.append(alu(0, 50, 0, 15, export=1, regs=(k, 63, 0)))
        return out
    out.append(alu(0, rng.choice(sops), 0, 15 & ~(1 << k), 0, 1 << k | (1 << rng.randrange(4)), 1, (k, k, rng.randrange(6)),
                   (1, 1, 1), (0, 0, rng.randrange(256)), sdest_rel=rng.randrange(2)))
    return out


def synthetic(warp, count, out=None, seed=1, **force):
    rng = random.Random(seed)
    return [check(container(program(rng, **force), 0x1000 + i), warp, out=out) for i in range(count)]


def rsqc_shader():
    return sc.Shader(container([alu(0, 20, 0, 0, smask=1, export=1),
                                alu(0, 20, 0, 0, smask=2, export=1, clamp=(0, 1))], 0x1000))


def rsqc_boundary(warp):
    """Compare exact float32 values and NaN class in oC0.x (raw) and oC0.y (scalar instruction saturate)."""
    fmax = np.finfo(np.float32).max
    cases = [(0x00000000, fmax), (0x80000000, -fmax), (0xbf800000, np.nan),
             (0x00000001, fmax), (0x80000001, -fmax), (0x007fffff, fmax), (0x807fffff, -fmax),
             (0x00800000, 2.0 ** 63), (0x3e800000, 2.0), (0x3f800000, 1.0), (0x40800000, 0.5),
             (0x7f800000, 0.0), (0xff800000, np.nan), (0x7fc00000, np.nan), (0xffc00000, np.nan)]
    inp = np.zeros((len(cases), 16, 4), np.float32)
    inp.view(np.uint32)[:, 0, 3] = [bits for bits, _ in cases]
    const = np.zeros((256, 4), np.float32)
    sh = rsqc_shader()
    code, msg = warp.compile(harness(sh, sh.hlsl()))
    if code is None:
        raise RuntimeError(msg or "RECIPSQ_CLAMP boundary shader compile failed")
    got = warp.run(code, const, KIT, inp)[:, 0, :2]
    exp = np.array([ref.run(sh, v, const, [0] * 8)[0]["c0"][:2] for v in inp])
    want = np.array([(v, min(1.0, max(0.0, v))) for _, v in cases], np.float32)
    want_bits = want.view(np.uint32)
    mismatches = {}
    for source, actual in (("WARP", got), ("reference", exp)):
        actual_bits = actual.view(np.uint32)
        bad = (actual_bits != want_bits) & ~(np.isnan(actual) & np.isnan(want))
        mismatches[source] = [(cases[i][0], lane, want_bits[i, lane], actual_bits[i, lane]) for i, lane in zip(*np.nonzero(bad))]
    return mismatches, len(cases)


PLANTS = (("VEC_EXPR", 2, "min({a}, {b})", {"force_vop": 2}), ("SCA_EXPR", 0, (2, "{a} - {b}"), {"force_sop": 0}),
          ("VEC_EXPR", 11, "xm({a}, {b})", {"force_vop": 11}), ("SCA_EXPR", 19, (1, "rsqrt({a})"), {"force_sop": 19}))


def plant(warp):
    """Clean first, then each planted fault must turn up as a mismatch."""
    boundary, _ = rsqc_boundary(warp)
    baseline_failures = sum(map(len, boundary.values()))
    caught = []
    for table, key, bad, force in PLANTS:
        baseline_failures += sum(r["status"] != "ok" for r in synthetic(warp, 12, seed=7, **force))
        t = getattr(sc, table)
        keep, t[key] = t[key], bad
        try:
            caught.append(any(r["status"] == "mismatch" for r in synthetic(warp, 12, seed=7, **force)))
        finally:
            t[key] = keep
    keep = sc.SCA_EXPR[20]
    sc.SCA_EXPR[20] = (1, "clamp(rsqrt({a}), -3.402823466e+38, 3.402823466e+38)")
    try:
        planted, _ = rsqc_boundary(warp)
        caught.append(bool(planted["WARP"]) and not planted["reference"])
    finally:
        sc.SCA_EXPR[20] = keep
    rng = random.Random(1)
    for i in range(19):
        cube = container(program(rng), 0x1000 + i)
    baseline_failures += check(cube, warp)["status"] != "ok"
    caught.append(check(cube, warp, transform=lambda text: text.replace("precise float4 xb_cube_src",
                                                                           "float4 xb_cube_src"))["status"] == "mismatch")
    mx_base, mx_caught = mxo.plant(sys.modules[__name__], warp)
    baseline_failures += mx_base
    caught += mx_caught
    print("baseline failures %d (want 0); planted faults caught %d of %d" %
          (baseline_failures, sum(caught), len(caught)))
    return not baseline_failures and all(caught)


def corpus(a, dedup=True):
    cs = sc.find_containers(pathlib.Path(a.image).read_bytes(), int(a.base, 0)) if a.image else []
    for folder in a.blobs or []:
        for p in sorted(pathlib.Path(folder).glob("*.bin")):
            c = sc.container_at(p.read_bytes(), 0, int(p.stem, 16))
            cs += [c] if c else []
    for folder, raw in ((a.packs, False), (a.raw, True)):   # a game's .gz packs, or every file of a folder as it is
        cs += [sc.container_at(b, 0, k) for k, b in sorted(sc.pack_blobs(folder, raw)[0].items())] if folder else []
    seen, out = set(), []
    for c in cs:
        if not c:
            continue
        h = shader_extra.ucode_hash(c)
        if not dedup or h not in seen:
            seen.add(h)
            out.append(c)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--game", default="synthetic")
    ap.add_argument("--image")
    ap.add_argument("--base", default="0x82000000")
    ap.add_argument("--blobs", action="append", help="a folder of <key>.bin containers (repeatable)")
    ap.add_argument("--raw", help="a folder whose every file is scanned for containers (Full Auto's piLaunch)")
    ap.add_argument("--packs", help="a game data folder whose .gz packs are scanned for containers (Too Human)")
    ap.add_argument("--limit", type=int, default=60, help="shaders checked, spread over the corpus")
    ap.add_argument("--synthetic", type=int, default=0)
    ap.add_argument("--rsqc-boundary", action="store_true")
    ap.add_argument("--rsqc-only", action="store_true", help="check only game shaders using RECIPSQ_CLAMP")
    ap.add_argument("--plant", action="store_true")
    ap.add_argument("--fetch", action="store_true")
    ap.add_argument("--memexport", type=int, default=0, help="random memory-export vertex programs")
    ap.add_argument("--tol", type=float, default=1e-3)
    ap.add_argument("--out", help="folder for gpu_repair_pack folders and report.json")
    a = ap.parse_args(argv)
    warp = Warp()
    if a.fetch:
        import xb_fetch_oracle
        return 0 if xb_fetch_oracle.run(warp, sys.modules[__name__]) else 1
    if a.rsqc_boundary:
        mismatches, count = rsqc_boundary(warp)
        for source, bad in mismatches.items():
            print("%s RECIPSQ_CLAMP: %d/%d exact lane matches" % (source, 2 * count - len(bad), 2 * count))
            for bits, lane, want, got in bad:
                print("  input %08x lane %s: expected %08x, got %08x" % (bits, "xy"[lane], want, got))
        return 1 if any(mismatches.values()) else 0
    if a.plant:
        return 0 if plant(warp) else 1
    if a.memexport:
        rows = mxo.synthetic(sys.modules[__name__], warp, a.memexport)
    elif a.synthetic:
        rows = synthetic(warp, a.synthetic, a.out)
    else:
        cs = corpus(a)
        if a.rsqc_only:
            cs = [c for c in cs if any(sc.alu_fields(words)["sop"] == 20
                                       for step, words, _ in sc.Shader(c).steps if step == "alu")]
            if not cs:
                ap.error("no shaders with RECIPSQ_CLAMP found")
        step = max(1, len(cs) // a.limit) if a.limit else 1
        rows = [check(c, warp, a.tol, a.out, a.game) for c in cs[::step][:a.limit or None]]
    if not rows:
        ap.error("no shader containers found")
    tally = {}
    for r in rows:
        tally[r["status"]] = tally.get(r["status"], 0) + 1
    ok = [r for r in rows if r["status"] == "ok"]
    if any("mx_writes" in r for r in rows):
        print("memory export: %d shaders, %d of them ok, %d writes compared" % (sum("mx_writes" in r or "mx" in str(r.get("lane")) for r in rows),
              sum("mx_writes" in r for r in ok), sum(r.get("mx_writes", 0) for r in rows)))
    print("%s: %d shaders  %s  max_abs_err(ok) %.3g" % (a.game, len(rows), "  ".join("%s %d" % kv for kv in sorted(tally.items())),
                                                        max((r["max_abs_err"] for r in ok), default=0.0)))
    for r in [r for r in rows if r["status"] in ("mismatch", "harness")][:12]:
        print("  %s %s %s %s" % (r["status"], r["kind"], r["ucode_hash"], r.get("lane") or r.get("why")))
    if a.out:
        pathlib.Path(a.out).mkdir(parents=True, exist_ok=True)
        pathlib.Path(a.out, "report_%s.json" % a.game).write_text(json.dumps(rows, indent=1), encoding="utf-8", newline="\n")
    return int(bool(tally.get("mismatch") or tally.get("harness")))


if __name__ == "__main__":
    sys.exit(main())
