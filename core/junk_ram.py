"""The junk-RAM judge pass (config "junk_ram", Dreamcast only; off by default: absent or false, and then nothing here
runs and no check result, harness, facts file or oracle stamp gains a byte).

C that reads the wrong place in unset global or heap RAM can read 0 exactly where the original read 0 (the runner
leaves unset RAM zero), and pass. With the flag on, a check that passes today's comparison runs the C a second time
with every unset byte past the image filled with a fixed junk pattern, and compares it with the original machine
code run by xemu (targets/dreamcast_sh4/xemu, the same runtime, vectors and report) on the same junk: the "junk
oracle". Only the vectors where xemu's zero run equals expected.txt (there xemu is the oracle) and where the
original's junk run finishes without a fault (the oracle drops a faulting vector) are judged; the others are counted
and left to today's pass. A function needs both passes. The junk oracle depends on the harness, the binary and xemu,
never on the C: it is made once per harness and kept under the workspace's build/junk_ram/ (cache_dir: a mutant, a
rejudge or the next tools/translate_backlog report reuses it, though a report builds in a folder of its own).

config "strict_judge": {"junk_ram": "report"}: the junk pass's differences go to the check result's "strict_report"
("junk_ram (report only): ..."), and the verdict is today's. "enforce" (the default) fails the verdict.

How the junk gets in without a runtime change: the runner copies the game image (its first argument) to 0x8c010000
and leaves the rest of its RAM zero. Given the image padded with junk to the end of RAM, every byte past the image
starts as junk; the vector's M lines, the stack paint and the C's own writes go on top as before. So "unset" is
exactly the bytes the judge leaves at zero (tc_rt.c: g_pristine beyond the image, not poked by an M line, not in
g_written). Not covered: zero bytes inside the image file, RAM below 0x8c010000.

Nearest existing: tools/junk_ram.py (the report-only proof tool of the junk round, now a thin wrapper over this)
and tools/xemu_check.py (xemu against expected.txt, a stamp-time cross-check) - neither is part of the judge; this
module holds their shared parts (the junk image, the xemu runner's build and function config) once, for both.
"""
import functools
import hashlib
import os
import pathlib
import shutil
import threading
import time


SEED = 1                # the judge's junk pattern: byte k past 0x8c010000 is shake_256("junk_ram:1") byte k
IMAGE_LO = 0x10000      # tc_rt.c tcrt_init: the image goes to RAM offset 0x10000 (0x8c010000)
RAM_SIZE = 0x01000000   # TCRT_RAM_SIZE: the runner refuses a bigger image than RAM_SIZE - IMAGE_LO
TARGET = "dreamcast_sh4"
MODES = ("enforce", "report")
XEMU_SRCS = ["xe_main.c", "xe_int.c", "xe_mac.c", "xe_fpu.c", "xe_ghmem.c", "xe_sq.c"]
RUNTIME_SRCS = ["runner.c", "tc_rt.c", "tc_fpu.c", "tc_p4.c"]
XEMU_FLAGS = ("/nologo", "/O1", "/fp:strict", "/W4", "/WX", "/TC")
OUTPUT_CAP = 64 << 20   # the C's junk run: right C can write to the end of RAM where junk sends it, on several vectors the
                        # original faults on (V8 8c070cc0: 8 MB each). Over the cap it stays a failure of every vector
RERUNS = 4              # the C hung on a vector the junk oracle cannot judge: at most this many runs of the vectors after it
_LOCK, _KEY_LOCKS, _ORACLES, _BODIES = threading.Lock(), {}, {}, {}


def mode(cfg):
    """None while the flag is off, else "enforce" or "report" (config "strict_judge" "junk_ram"); ValueError on
    another target or a bad mode."""
    if not (cfg.get("junk_ram") is True or cfg.get("junk_ram") == 1):
        return None
    if cfg.get("target") != TARGET:
        raise ValueError(f'config "junk_ram": the junk-RAM pass is the Dreamcast\'s ({TARGET}: its RAM layout and '
                         f'xemu, its original\'s emulator) only, not {cfg.get("target")}')
    m = (cfg.get("strict_judge") or {}).get("junk_ram", "enforce")
    if m not in MODES:
        raise ValueError(f'config "strict_judge": junk_ram is "enforce" or "report", not {m!r}')
    return m


def junk_image(image, seed=SEED):
    """The image padded to the end of guest RAM with the junk pattern (per address, whatever the image's size)."""
    n = RAM_SIZE - IMAGE_LO
    if len(image) >= n:
        return bytes(image[:n])
    return bytes(image) + hashlib.shake_256(f"junk_ram:{seed}".encode()).digest(n)[len(image):]


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _key_lock(k):
    with _LOCK:
        return _KEY_LOCKS.setdefault(k, threading.Lock())


def _put(path, data):
    """Write path whole (a temporary file, then a rename): a reader never sees half of it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp{os.getpid()}_{threading.get_ident()}")
    tmp.write_bytes(data)
    try:
        os.replace(tmp, path)
    except OSError:  # another process put the same content there first (Windows refuses the rename)
        tmp.unlink(missing_ok=True)


def cache_dir():
    """The workspace's build/junk_ram: the junk image, xemu's runner and the junk oracles, each content-keyed and put
    whole (_put, a temporary folder then a rename), so a report's own build folder (tools/translate_backlog sets
    paths.BUILD) shares them instead of making all three again every run."""
    from . import paths
    return paths.ROOT / "build" / "junk_ram"


def image_file(cfg, seed=SEED):
    """_image_file, held per run while the binary's size and mtime stay (core/run_consts, "judge_run_consts")."""
    from . import paths, run_consts
    st = cfg["binary_path"].stat()
    return run_consts.held("junk_image", (str(cfg["binary_path"]), st.st_size, st.st_mtime_ns, seed, str(cache_dir())),
                           lambda: _image_file(cfg, seed), valid=lambda p: p.is_file())


def _image_file(cfg, seed=SEED):
    """build/junk_ram/image_KEY.bin: the junk image of the workspace's binary, made once per binary and seed."""
    from . import paths
    image = cfg["binary_path"].read_bytes()
    p = cache_dir() / f"image_{_sha(image + f' seed {seed}'.encode())[:16]}.bin"
    if not p.is_file():
        _put(p, junk_image(image, seed))
    return p


# xemu's side: tools/xemu_check.py uses these too (one copy).
def bodies(path):
    """entry -> [(lo, hi)]: the function bodies Ghidra has (state/function_bodies.txt, TcCatalog), the oracle's body:
    meta blocks can leave out a body's last instruction."""
    path = pathlib.Path(path) if path else None
    if path not in _BODIES:
        out = {}
        if path and path.exists():
            for ln in path.read_text(encoding="utf-8").splitlines():
                w = ln.split()
                if len(w) == 3:
                    out.setdefault(w[0], []).append((int(w[1], 16), int(w[2], 16)))
        _BODIES[path] = out
    return _BODIES[path]


def _sz_callees(arg):
    """meta "fpscr_sz" (TcFpscr.Sz, core/sz_entry.arg), "sz:MODES:CALLEE.XY_...", as [(callee, XY)]."""
    parts = (arg or "").split(":")
    return [tuple(c.split(".")) for c in parts[2].split("_")] if len(parts) > 2 and parts[2] else []


def config_text(meta, fpscr, body=()):
    """xemu's function config (XEMU_FN): the entry, the body spans, the result registers, FPSCR at entry."""
    lines = [f"entry {meta['addr']}"]
    spans = []
    ranges = [(int(lo, 16), int(hi, 16) + 1) for lo, hi in meta.get("blocks") or []] + list(body)
    for lo, hi in sorted(ranges):
        if spans and lo <= spans[-1][1]:
            spans[-1][1] = max(spans[-1][1], hi)
        else:
            spans.append([lo, hi])
    lines += [f"body {lo:08x} {hi:08x}" for lo, hi in spans]
    if meta.get("ret_reg"):
        lines.append(f"retx {meta['ret_reg']}")
    elif meta.get("ret") == "u64":
        lines.append("u64")
    lines.append(f"fpscr {fpscr:08x}")
    for c, xy in _sz_callees(meta.get("fpscr_sz")):  # TcFpscr.Sz: a callee that returns with another FPSCR.SZ
        lines.append(f"szx {c} {''.join(d if d in '01' else '9' for d in xy)}")
    return "\n".join(lines) + "\n"


def xemu_cmd(cl, bdir, exe, drv=None):
    """The command that builds runner.exe with xemu as tc_thunk (the unchanged runtime around it); drv: clang's (core/ccdriver)."""
    from . import paths
    xdir = paths.TARGET / "xemu"
    srcs = [*(str(paths.RUNTIME / s) for s in RUNTIME_SRCS), *(str(xdir / s) for s in XEMU_SRCS)]
    if drv is not None and drv.name != "msvc":
        return [cl, *drv.FLAGS, f"-I{paths.RUNTIME}", f"-I{xdir}", "-o", str(exe), *srcs, "-lm"]
    return [cl, *XEMU_FLAGS, f"/I{paths.RUNTIME}", f"/I{xdir}", f"/Fo{bdir}\\", f"/Fe{exe}", *srcs]


def _cl(cfg):
    from . import ccdriver
    drv = ccdriver.get(cfg)  # MSVC on Windows, clang on Linux
    env = drv.env(cfg)
    return env, drv.find(env, cfg), drv


def xemu_runner(cfg):
    """_xemu_runner, held per run while its runner is there (core/run_consts, "judge_run_consts")."""
    from . import paths, run_consts
    return run_consts.held("xemu_runner", (str(cache_dir()), str(paths.RUNTIME), str(paths.MSVC_ENV)),
                           lambda: _xemu_runner(cfg), valid=lambda r: r[0].is_file())


def _xemu_runner(cfg):
    """(build/junk_ram/xemu_KEY/runner.exe, KEY): built once per content (the compiler, its INCLUDE, the flags,
    every runtime and xemu file)."""
    from . import paths
    env, cl, drv = _cl(cfg)
    st = os.stat(cl)
    h = hashlib.sha256(repr((XEMU_FLAGS if drv.name == "msvc" else drv.FLAGS, cl, st.st_size, st.st_mtime_ns,
                             next((v for k, v in env.items() if k.upper() == "INCLUDE"), ""))).encode())
    for f in sorted([*(paths.RUNTIME / s for s in RUNTIME_SRCS), *paths.RUNTIME.glob("*.h"),
                     *(paths.TARGET / "xemu").glob("*")]):
        if f.is_file():
            h.update(f.name.encode() + b"\0" + f.read_bytes() + b"\0")
    key = h.hexdigest()[:16]
    d = cache_dir() / f"xemu_{key}"
    exe = d / "runner.exe"
    with _key_lock(str(d)):
        if not exe.is_file():
            tmp = d.with_name(f"{d.name}.tmp{os.getpid()}_{threading.get_ident()}")
            shutil.rmtree(tmp, ignore_errors=True)
            tmp.mkdir(parents=True)
            rc, log, reason = paths.run_bounded(xemu_cmd(cl, tmp, tmp / "runner.exe", drv), 300, cwd=tmp, env=env)
            if rc != 0 or reason:
                shutil.rmtree(tmp, ignore_errors=True)
                raise RuntimeError(f"xemu runner build failed: {reason or log[-500:]}")
            try:
                os.replace(tmp, d)
            except OSError:  # another process built it first
                pass
            shutil.rmtree(tmp, ignore_errors=True)
    return exe, key


def unfit(meta, image, vecs, zero, junk, expected, frame_lo, strict):
    """The vectors the junk oracle cannot judge: {vid: why} - the original's junk run did not finish or faulted
    ("fault"), or xemu is no oracle for the function ("xemu": every vector, when its zero run differs from
    expected.txt in any one: a model gap - the SR mask, store queues, mock_junk - shows in some vectors and can hide
    in the rest; Spawn 8c024dd4 differs in 90 of 96 by the SR mask, and in the other 6 with junk)."""
    from .compare import compare_vector
    out = {}
    for vid, vec in vecs.items():
        z, j = zero.get(vid), junk.get(vid)
        if vid not in expected or z is None or compare_vector(meta, image, vec, expected[vid], z, frame_lo, strict, []):
            return {v: "xemu" for v in vecs}
        if j is None or not j.get("done") or j.get("faults") or "crash" in j or j.get("coderead"):
            out[vid] = "fault"
    return out


class _Every:
    """Every word (compare's "float_nan"): the junk oracle has no float-store tracking (TcTrack's FN lines), and
    xemu's default NaN is not the runner's (0xffc00000 against 0xffffffff: V8 8c0638a0), so a word NaN on both sides
    matches in the junk pass."""

    def __contains__(self, _):
        return True


def oracle(cfg, addr, harness, meta, image, vecs, expected, frame_lo, strict):
    """The junk oracle of a harness: (xemu's junk run {vid: parsed}, unfit {vid: why}); made once per key (the
    harness's files, the binary, the junk seed, xemu, the fsca table, the code ranges, the function config)."""
    from . import paths
    from . import check
    from .compare import parse_results
    exe, xkey = xemu_runner(cfg)
    jimg = image_file(cfg)
    fpscr = int(str(cfg.get("fpscr_entry") or "0x00040001"), 16)
    raw = paths.read_json(harness / "meta.json")
    fn = config_text(raw, fpscr, bodies(paths.FUNCTION_BODIES).get(addr, ()))
    table = paths.fsca_table() if cfg.get("fsca_table") else paths.FSCA_TABLE
    h = hashlib.sha256(f"junk oracle 1 seed {SEED} xemu {xkey} image {jimg.name}\n{fn}".encode())
    for p in (harness / "vectors.txt", harness / "expected.txt", harness / "meta.json", paths.CODE_RANGES, table):
        h.update(f"{p.name} {_sha(p.read_bytes()) if p.is_file() else '-'}\n".encode())
    key = h.hexdigest()[:24]
    with _key_lock(key):
        if key in _ORACLES:
            return _ORACLES[key]
        d = cache_dir() / "oracle" / f"{addr}_{key}"
        if not (d / "junk.txt").is_file() or not (d / "zero.txt").is_file():
            tmp = d.with_name(f"{d.name}.tmp{os.getpid()}_{threading.get_ident()}")
            shutil.rmtree(tmp, ignore_errors=True)
            tmp.mkdir(parents=True)
            (tmp / "fn.txt").write_text(fn, encoding="utf-8")
            env = paths.runner_env(cfg, dict(os.environ, XEMU_FN=str(tmp / "fn.txt"), XEMU_MODEL=""))
            for tag, binary in (("zero", cfg["binary_path"]), ("junk", jimg)):
                out = tmp / f"{tag}.txt"
                cmd = [str(exe), str(binary), str(paths.CODE_RANGES), str(table), str(harness / "vectors.txt"),
                       "all", str(out)]
                rc, log, _ = check.run_runner(cmd, cfg["check_timeout_s"], out, check.output_cap(harness), env=env)
                if rc == paths.LIST_RESET_RC:  # the runner's reset check (tc_reset.h) failed: no oracle from it
                    shutil.rmtree(tmp, ignore_errors=True)
                    raise RuntimeError(f"xemu runner: {log.strip()[-300:]}")
                if not out.is_file():
                    out.write_text("", encoding="utf-8")
            try:
                os.replace(tmp, d)
            except OSError:
                d = tmp  # another process made the same one: use this copy, then let it go
        zero, junk = parse_results(d / "zero.txt"), parse_results(d / "junk.txt")
        if ".tmp" in d.name:
            shutil.rmtree(d, ignore_errors=True)
        res = (junk, unfit(meta, image, vecs, zero, junk, expected, frame_lo, strict))
        with _LOCK:
            if len(_ORACLES) > 64:
                _ORACLES.clear()
            _ORACLES[key] = res
        return res


@functools.lru_cache(maxsize=2)
def _padded(image):
    return junk_image(image)


def verdicts(meta, image, vecs, ids, ojunk, cjunk, unfit_, frame_lo, strict, hung=()):
    """The junk pass over ids: ({vid: diffs} of the judged vectors that differ, judged count, {why: count} not
    judged). The C's junk run runs every vector in one process, in vectors.txt order: from the first vector it has
    no result for on (a hang or a crash), nothing more is judged, and that vector fails only if it is fit. hung:
    unfit vectors the C hung on with the vectors after them run again (c_run), so they stop nothing.
    The memory a vector starts from is the junk image (the plain image would start every unset byte at 0): a byte
    neither run wrote ends as it began, so the original's write of the junk a byte already held (a store-queue send
    sends the block's own bytes back) is no difference from a C that writes nothing there."""
    from .compare import compare_vector
    image = _padded(bytes(image))
    order = list(vecs)
    stop = next((k for k, v in enumerate(order) if v not in hung and not (cjunk.get(v) or {}).get("done")), len(order))
    pos = {v: k for k, v in enumerate(order)}
    fails, judged, skipped = {}, 0, {"xemu": 0, "fault": 0, "after_stop": 0}
    for vid in ids:
        if pos[vid] > stop:
            skipped["after_stop"] += 1
        elif vid in unfit_:
            skipped[unfit_[vid]] += 1
        else:
            judged += 1
            o = dict(ojunk[vid], float_nan=_Every())
            d = compare_vector(meta, image, vecs[vid], o, cjunk.get(vid), frame_lo, strict, [])
            if d:
                fails[vid] = d
    return fails, judged, skipped


def vectors_after(text, vid):
    """vectors.txt with only the vectors after vid, its lines before the first V (run-wide flags) kept."""
    lines = text.splitlines(keepends=True)
    starts = [k for k, ln in enumerate(lines) if ln.startswith("V ")]
    after = next((k for k in starts if int(lines[k].split()[1]) > vid), len(lines))
    return "".join(lines[:starts[0]] + lines[after:])


def c_run(cfg, jcmd, jout, harness, order, unfit_, two=None, vectors=None):
    """The C's junk run: (results, hung, run error or None). A hang on a vector the oracle cannot judge (the original
    ran away there too, V8 8c070cc0) would leave every vector after it unjudged, so those run again. A hang on a fit
    vector ends it: that vector fails (verdicts). The last run allowed stays the stop: the vectors after it never ran,
    so they are left unjudged, not failed for having no result. two: the normal pass's runner start (core/onestart).
    vectors: the vectors file in jcmd (core/junk_fit's vectors_fit.txt), else the harness's."""
    from . import check, paths
    from .compare import parse_results
    vectors = vectors or harness / "vectors.txt"
    cjunk, hung, cmd, error = {}, set(), list(jcmd), None
    for n in range(RERUNS + 1):
        cap = max(OUTPUT_CAP, check.output_cap(harness))
        rc, log, reason = (two.second(cap) if two and not n else  # the first run in the normal pass's start
                           check.run_runner(cmd, cfg["check_timeout_s"], jout, cap, env=paths.runner_env(cfg)))
        cjunk.update({v: r for v, r in parse_results(jout).items() if r.get("done")})
        if reason or rc:
            error = reason or f"exit {rc}: {log.strip()[-200:]}"
        stop = next((v for v in order if v not in hung and v not in cjunk), None)
        if stop is None or stop not in unfit_ or stop == order[-1] or n == RERUNS:
            break
        hung.add(stop)
        rest = jout.with_name("vectors_rest.txt")
        rest.write_text(vectors_after(vectors.read_text(encoding="utf-8"), stop), encoding="utf-8")
        cmd = [str(rest) if c == str(vectors) else c for c in jcmd]
    return cjunk, hung, error


def judge(cfg, jmode, addr, meta, harness, cmd, out, vecs, exp, image, sets, frame_lo, strict, result, two=None):
    """The second pass of check.run_check (the module's doc), into result: "junk_ram" {mode, vectors judged,
    failing, failing ids, skipped}; enforce: the failures count in "failing" and "first_diffs"; report: they go to
    "strict_report"."""
    from . import check, junk_fit, paths, strict_judge
    t0 = time.monotonic()
    ojunk, unfit_ = oracle(cfg, addr, harness, meta, image, vecs, exp, frame_lo, strict)
    jout = out.with_name("actual_junk.txt")
    jcmd = [cmd[0], str(image_file(cfg)), *cmd[2:-1], str(jout)]
    jcmd, order, drop, vfile, two = junk_fit.plan(cfg, jcmd, jout, harness, list(vecs), unfit_, two)  # fit only
    cjunk, hung, error = c_run(cfg, jcmd, jout, harness, order, unfit_, two, vfile) if order else ({}, set(), None)
    jr = {"mode": jmode, "vectors": 0, "failing": 0, "failing_ids": [], "skipped": {},
          **({"not_run": len(drop)} if drop else {})}  # core/junk_fit: unfit vectors the C did not run
    if error:
        jr["run_error"] = error
        if error.startswith(f"exit {paths.LIST_RESET_RC}:"):  # the runner's reset check (tc_reset.h): no verdict
            result["run_error"] = f"runner (junk run) {error}"
    for s in sets:
        ids = [i for i, v in vecs.items() if v["set"] == s]
        fails, judged, skipped = verdicts(meta, image, vecs, ids, ojunk, cjunk, unfit_, frame_lo, strict, hung | drop)
        jr["vectors"] += judged
        for k, n in skipped.items():
            jr["skipped"][k] = jr["skipped"].get(k, 0) + n
        for vid, d in sorted(fails.items()):
            jr["failing"] += 1
            if len(jr["failing_ids"]) < 50:
                jr["failing_ids"].append(vid)
            if jmode == "report":
                strict_judge.note(result, s, vid, [f"junk_ram (report only): {x}" for x in d])
            elif s == "dev" and len(result["first_diffs"]) < 3:
                result["first_diffs"].append({"vector": vid, "inputs": check._describe_inputs(meta, vecs[vid]),
                                              "diffs": ["with unset RAM filled with junk (the original, run by "
                                                        "xemu on the same junk, does otherwise):", *d[:7]]})
    if jmode == "enforce":
        result["failing"] += jr["failing"]
    jr["seconds"] = round(time.monotonic() - t0, 2)
    result["junk_ram"] = jr
