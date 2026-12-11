"""The Xenon xemu (targets/xbox360_ppc/xemu): runs a function's original machine code on its stamped vectors with an
independent PowerPC interpreter linked into the unchanged judge runtime, and compares the results with the oracle's
expected.txt. tools/xemu_check.py hands an Xbox 360 workspace here (hooks.xemu_check).

Two comparisons per vector:
  - byte-exact: the runner's RET, W, CALL and VR lines (and any FAULT, CODEREAD or CRASH it adds) equal expected.txt's
    lines of those kinds, text for text: both emulators' r3 and f1 in all 64 bits, every written byte, every call's 30
    fields. The oracle's own annotations (COV, CA, FN) are not results and are left out, and so is a bare "VR" (the
    oracle's line for a function with vector seeds whose registers all end as they began; the runner prints none);
  - the judge's: x360_compare.compare_vector, as any judged C is compared.
A function that runs an instruction xemu does not model ("xemu: FALLBACK ..." on stderr) is FALLBACK: Ghidra's
TcPrepare stays its oracle. The report gives native coverage (functions xemu runs to the end), byte-exact parity of
those, the fallback reasons by family, and xemu's time beside the Ghidra prepare's (state/prepare_timing.jsonl).
--model ghnan,callread: an older oracle's rules (xemu/xe_model.c), for harnesses stamped before them.

Nearest existing: tools/xemu_check.py - the SH-4 xemu's driver (Dreamcast image base, fsca table, junk_ram build,
core/compare); its command line and records format are kept, its SH-4 parts do not apply.
"""
import array
import collections
import json
import os
import pathlib
import random
import re
import struct
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent
XEMU_DIR = HERE / "xemu"
XEMU_SRCS = ("xe_main.c", "xe_int.c", "xe_x31.c", "xe_mem.c", "xe_fpu.c", "xe_vmx.c", "xe_model.c")
RUNTIME_SRCS = ("runner.c", "tc_rt.c", "tc_ppc.c", "tc_exit.c")
KEEP_ORDER = ["r0", *(f"r{i}" for i in range(4, 13)), "f0", *(f"f{i}" for i in range(2, 14)), "ctr"]  # TcPrepare
RESULT_KINDS = ("RET", "W", "CALL", "VR", "FAULT", "CODEREAD", "CRASH")
for p in (HERE, HERE / "tools"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))


def build(cfg, out):
    """runner.exe with xemu as tc_thunk, at the judge's flags and its "fma" define. Exits 2 on a failed build."""
    from core import ccdriver, paths
    import x360_check
    bdir = out.resolve() / "build"
    bdir.mkdir(parents=True, exist_ok=True)
    drv = ccdriver.get(cfg)
    env = drv.env(cfg)
    cc = drv.find(env, cfg)
    exe = bdir / "runner.exe"
    srcs = [*(str(paths.RUNTIME / s) for s in RUNTIME_SRCS), *(str(XEMU_DIR / s) for s in XEMU_SRCS)]
    fma = x360_check.fma_define(cfg, drv)
    if drv.name == "msvc":
        cmd = [cc, *drv.FLAGS, fma, "/TC", f"/I{paths.RUNTIME}", f"/I{XEMU_DIR}", f"/Fo{bdir}\\", f"/Fe{exe}", *srcs]
    else:
        cmd = [cc, *drv.FLAGS, fma, f"-I{paths.RUNTIME}", f"-I{XEMU_DIR}", "-o", str(exe), *srcs, *drv.LIBM]
    rc, log, reason = paths.run_bounded(cmd, 300, cwd=bdir, env=env)
    if rc != 0 or reason:
        print(log[-4000:])
        sys.exit(2)
    return exe, env


class Image:
    """What tools/census.helper_runs reads: the image's big-endian words, its base and its code ranges."""

    def __init__(self, data, code):
        n = len(data) // 4
        self.words = array.array("I", struct.unpack(f">{n}I", data[:4 * n]))
        self.base, self.code = 0x82000000, code


def code_ranges(path):
    out = []
    for ln in pathlib.Path(path).read_text(encoding="utf-8").split("\n"):
        t = ln.split()
        if len(t) >= 2:
            out.append((int(t[0], 16), int(t[1], 16)))
    return out


def helper_ranges(image, code):
    """The save/restore helper families' spans (TcOracle runs them inline): census.helper_runs, as the catalog."""
    import census
    _, ranges, _ = census.helper_runs(Image(image, code))
    return [(lo, hi) for _, lo, hi in ranges]


def bodies(path):
    """state/function_bodies.txt: {entry: [(lo, hi), ...]} (half-open)."""
    out = collections.defaultdict(list)
    p = pathlib.Path(path)
    for ln in (p.read_text(encoding="utf-8").split("\n") if p.exists() else []):
        t = ln.split()
        for k in range(1, len(t) - 1, 2):
            out[t[0].lower()].append((int(t[k], 16), int(t[k + 1], 16)))
    return out


def config_text(meta, body, helpers, image_path, code_path):
    """xemu's config (xe_main.c): entry, body, the helper spans, each listed callee's zeroed registers, r13."""
    lines = [f"entry {meta['addr']}", f"image {image_path}", f"code {code_path}"]
    if not body:  # no catalog body: the blocks' union (inclusive ends in meta.json)
        body = [(int(lo, 16), int(hi, 16) + 1) for lo, hi in meta.get("blocks") or []]
    lines += [f"body {lo:08x} {hi:08x}" for lo, hi in body]
    lines += [f"helper {lo:08x} {hi:08x}" for lo, hi in helpers]
    for c in meta.get("callees") or []:
        keeps = set(c.get("keeps") or [])
        mask = sum(1 << i for i, r in enumerate(KEEP_ORDER) if r not in keeps)
        lines.append(f"zero {c['addr']} {mask:x}")
    for r, v in (meta.get("fixed_regs") or {}).items():
        lines.append(f"fixed {int(r[1:])} {int(str(v), 16):x}")
    return "\n".join(lines) + "\n"


def result_lines(path):
    """{vector id: [result lines]} of an expected.txt or a runner output: the RESULT_KINDS lines, in order."""
    out, cur = {}, None
    if not pathlib.Path(path).exists():
        return out
    with open(path, encoding="utf-8", errors="replace") as fh:
        for ln in fh:
            ln = ln.rstrip("\r\n")
            k = ln.split(" ", 1)[0]
            if k == "V":
                cur = int(ln.split()[1])
                out[cur] = []
            elif k == "E":
                cur = None
            elif cur is not None and k in RESULT_KINDS and ln != "VR":  # a bare VR (TcVSeed, none changed): no VR line
                out[cur].append(ln)
    return out


def ghidra_times(path):
    """{addr: (TcPrepare script seconds, whole Ghidra run seconds)} of the last successful prepare
    (state/prepare_timing.jsonl, core/ghidra: marks script_start..saved, phases total)."""
    out = {}
    p = pathlib.Path(path)
    for ln in (p.read_text(encoding="utf-8").split("\n") if p.exists() else []):
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        m = r.get("marks") or {}
        if r.get("ok") and "script_start" in m and "saved" in m:
            out[r["addr"]] = (m["saved"] - m["script_start"], (r.get("phases") or {}).get("total", m.get("done", 0)))
    return out


def family(why, word):
    """A fallback's instruction family, for the report."""
    op, xo = word >> 26, (word >> 1) & 0x3FF
    if "vector" in why or op in (4, 5, 6) or (op == 31 and xo in (6, 38, 70, 71, 103, 135, 167, 199, 231, 359, 487,
                                                                  519, 551, 647, 679, 775, 807)):
        return "vmx"
    if op == 63 and xo in (38, 64, 70, 134, 583, 711):
        return "fpscr"
    if "record form" in why or "overflow" in why:
        return "record/overflow form"
    if word == 0:
        return why.split(" (")[0]
    return f"op {op}" + (f" xo {xo}" if op in (19, 31, 59, 63) else "") + f": {why.split(' (')[0]}"


def check_one(addr, harness, exe, env, cfg, image, helpers, body, out, timeout, strict, model=""):
    from core import paths
    import x360_compare as cmp
    meta = paths.read_json(harness / "meta.json")
    rec = {"addr": addr, "ret": meta.get("ret")}
    head = (harness / "vectors.txt").read_text(encoding="utf-8", errors="replace").split("\nV ", 1)[0]
    if re.search(r"^J ", head, re.M):
        rec.update(status="skipped", why="strict judge flags (vectors.txt J): xemu does not model them")
        return rec
    fn = out / "fn" / f"{addr}.txt"
    fn.parent.mkdir(parents=True, exist_ok=True)
    fn.write_text(config_text(meta, body, helpers, cfg["binary_path"], paths.CODE_RANGES), encoding="utf-8")
    act_path = out / "fn" / f"{addr}.actual.txt"
    t = time.monotonic()
    rc, log, reason = paths.run_bounded([str(exe), str(cfg["binary_path"]), str(paths.CODE_RANGES),
                                         str(harness / "vectors.txt"), "all", str(act_path)], timeout,
                                        env=dict(env, XEMU_FN=str(fn), XEMU_MODEL=model))
    rec["seconds"] = round(time.monotonic() - t, 4)
    fb = re.search(r"xemu: FALLBACK (.*?) at ([0-9a-f]{8}) \(word ([0-9a-f]{8})\)", log or "")
    if fb:
        word = int(fb.group(3), 16)
        rec.update(status="fallback", why=fb.group(1), at=fb.group(2), word=fb.group(3), family=family(fb.group(1), word))
    elif reason or rc:
        rec.update(status="fallback", why=reason or f"runner exit {rc}", family="runner error")
    else:
        exp, act = result_lines(harness / "expected.txt"), result_lines(act_path)
        vecs, pexp, pact = cmp.parse_vectors(harness / "vectors.txt"), None, None
        strict_bad, judge_bad = [], []
        for i in sorted(exp):
            if exp[i] != act.get(i):
                strict_bad.append(i)
        if strict_bad:  # the judge's view of the same vectors
            pexp, pact = cmp.parse_results(harness / "expected.txt"), cmp.parse_results(act_path)
            for i in strict_bad:
                if cmp.compare_vector(meta, image, vecs[i], pexp[i], pact.get(i), strict, []):
                    judge_bad.append(i)
            i = strict_bad[0]
            rec["first"] = {"vector": i, "expected": exp[i][:6], "xemu": (act.get(i) or [])[:6]}
        rec.update(status="native", vectors=len(exp), strict_diff=len(strict_bad), judge_diff=len(judge_bad),
                   byte_exact=not strict_bad)
    act_path.unlink(missing_ok=True)
    fn.unlink(missing_ok=True)
    return rec


def pick(a, root):
    have = sorted(d.name for d in root.iterdir()
                  if (d / "vectors.txt").exists() and (d / "expected.txt").exists() and (d / "meta.json").exists()
                  and "\nV " in "\n" + (d / "expected.txt").read_text(encoding="utf-8", errors="replace")[:4096])
    if a.addrs:
        from common import expand_addrs
        want = set(expand_addrs(a.addrs))
        return [x for x in have if x in want]
    rng = random.Random(a.seed)
    out = sorted(rng.sample(have, round(len(have) * a.sample))) if a.sample else have
    return sorted(rng.sample(out, a.max)) if a.max and len(out) > a.max else out


def summarize(recs, gh, seconds):
    nat = [r for r in recs if r["status"] == "native"]
    fb = [r for r in recs if r["status"] == "fallback"]
    exact = [r for r in nat if r["byte_exact"]]
    fam = collections.Counter(r["family"] for r in fb)
    xs = sum(r["seconds"] for r in nat)
    gs = [gh[r["addr"]] for r in nat if r["addr"] in gh]
    return {"functions": len(recs), "native": len(nat), "fallback": len(fb),
            "skipped": sum(r["status"] == "skipped" for r in recs),
            "native_coverage_pct": round(100 * len(nat) / max(1, len(recs) - sum(r["status"] == "skipped" for r in recs)), 1),
            "byte_exact": len(exact), "vectors": sum(r["vectors"] for r in nat),
            "vectors_strict_diff": sum(r["strict_diff"] for r in nat),
            "vectors_judge_diff": sum(r["judge_diff"] for r in nat),
            "disagree": [r["addr"] for r in nat if not r["byte_exact"]],
            "fallback_families": dict(fam.most_common()),
            "xemu_seconds_native": round(xs, 3), "xemu_ms_per_native_function": round(1000 * xs / max(1, len(nat)), 1),
            "ghidra_timed": len(gs), "ghidra_script_s_per_function": round(sum(g[0] for g in gs) / max(1, len(gs)), 2),
            "ghidra_total_s_per_function": round(sum(g[1] for g in gs) / max(1, len(gs)), 2),
            "wall_seconds": round(seconds, 1)}


def main(a):
    """tools/xemu_check.py's arguments, after use_project. Exit 0 when every native function is byte-exact."""
    from core import paths, strict_judge
    cfg = paths.config()
    out = pathlib.Path(a.out) if a.out else paths.STATE / "xemu"
    root = pathlib.Path(a.harness_root) if a.harness_root else paths.HARNESS
    out.mkdir(parents=True, exist_ok=True)
    image = pathlib.Path(cfg["binary_path"]).read_bytes()
    fns = pick(a, root)
    if not fns:
        sys.exit("no function to check")
    exe, env = build(cfg, out)
    helpers = helper_ranges(image, code_ranges(paths.CODE_RANGES))
    body, gh, strict = bodies(paths.FUNCTION_BODIES), ghidra_times(paths.STATE / "prepare_timing.jsonl"), strict_judge.modes(cfg)
    print(f"xemu (Xenon): {len(fns)} functions from {root}; {len(helpers)} helper spans", flush=True)
    recs, t0 = [], time.monotonic()
    log = out / "records.jsonl"
    log.unlink(missing_ok=True)
    for k, addr in enumerate(fns, 1):
        rec = check_one(addr, root / addr, exe, env, cfg, image, helpers, body.get(addr, []), out, a.timeout, strict,
                        getattr(a, "model", ""))
        recs.append(rec)
        with open(log, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec) + "\n")
        if rec["status"] == "native" and not rec["byte_exact"]:
            print(f"[{k}/{len(fns)}] {addr} DISAGREE {rec['strict_diff']}/{rec['vectors']} "
                  f"(judge {rec['judge_diff']}) {rec['first']}", flush=True)
    s = summarize(recs, gh, time.monotonic() - t0)
    paths.write_json(out / "summary.json", dict(s, project=str(paths.ROOT), harness_root=str(root),
                                                model=getattr(a, "model", "")))
    print(json.dumps(s, indent=1), flush=True)
    return 0 if not s["disagree"] else 1
