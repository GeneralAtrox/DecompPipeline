"""The judge's self-check: before a judge run judges anything, it judges one deliberately wrong function and stops the
run if that function PASSes (the user, 2026-11-25: "Shouldnt a fault be a assert instead of a test case, then its
always guarded, not tested for?").

How: the run's own first functions, on their own harnesses, through the run's own route (each target's dp_judge `one`:
translate, then core/check.run_check or the target's hook). The judge entry is wrapped for that one call so that it
judges a copy of the C with one extra statement at the top of the function: a 32-bit store of a fixed word into the
middle of the target's RAM, which no original makes. The judge compares stores, so that copy must FAIL in the run or
compare stage. A PASS means the judge has gone blind: the run stops (SystemExit) before any verdict is written.
A function that gives no conclusive answer (no C, lint or build stopped it, no vectors, a kept memo PASS) is skipped
for the next; after TRIES of them the run carries on and says the self-check was inconclusive.
Cost: one translate and one judge, a few seconds per run (printed).

Nearest existing: core/gate.py check 4 (a project's broken_control, judged by the watcher gate only, and only for
projects that list one) - this runs on every judge run, on any workspace, with no project setting.
"""
import json
import pathlib
import re
import time

from . import paths, target_hooks

TRIES = 5
WORD = 0x5E1FC4EC  # the wrong value: no original stores it at the chosen address


def ram_range(target_json):
    """(lo, hi) of the first "ram": [LO, HI] anywhere in target.json."""
    def walk(o):
        if isinstance(o, dict):
            r = o.get("ram")
            if isinstance(r, list) and len(r) == 2 and all(isinstance(x, str) for x in r):
                return int(r[0], 16), int(r[1], 16)
            for v in o.values():
                got = walk(v)
                if got:
                    return got
        return None
    got = walk(target_json)
    if not got:
        raise SystemExit("judge self-check: target.json names no \"ram\": [LO, HI]; it cannot place its wrong store")
    return got


def wrong_address(lo, hi):
    """A word-aligned address 5/8 of the way into RAM: away from the image's start and the stack at its top."""
    return (lo + (hi - lo) * 5 // 8) & ~0xfff | 0xac0


def break_c(src, addr, at):
    """src with `wr32(at, WORD);` as the first statement of the function named for addr, or None when no definition
    of it is found."""
    m = re.search(r"^[^\n;#]*\b\w*" + re.escape(addr) + r"\w*\s*\([^;{}]*\)\s*\{", src, re.M | re.I)
    if not m:
        return None
    line = f"\n    wr32(0x{at:08x}u, 0x{WORD:08x}u); /* judge self-check: a store no original makes */\n"
    return src[:m.end()] + line + src[m.end():]


def before_run(one, addrs, check, log=print):
    """Judge a broken copy of the first conclusive function of addrs through one(addr); stop on a PASS."""
    tj = json.loads((paths.TARGET / "target.json").read_text(encoding="utf-8"))
    at = wrong_address(*ram_range(tj))
    real_check, real_get = check.run_check, target_hooks.get
    seen = {}

    def judged(entry):
        def wrapped(cfg, a, work_file, *args, **kw):
            src = pathlib.Path(work_file).read_text(encoding="utf-8", errors="replace")
            bad = break_c(src, a, at)
            if bad is None:
                seen["why"] = "no definition named for the address"
                return {"addr": a, "verdict": "FAIL", "stage": "selfcheck", "failing": 0, "total": 0}
            bf = pathlib.Path(work_file).with_name(f"{a}.selfcheck.c")
            bf.write_text(bad, encoding="utf-8")
            check.run_check, target_hooks.get = real_check, real_get  # the real judge, once, unwrapped
            try:
                res = entry(cfg, a, bf, *args, **kw)
            finally:
                patch()
                bf.unlink(missing_ok=True)
            seen["res"] = res
            if res.get("verdict") == "PASS":
                raise SystemExit(f"judge self-check FAILED: {a} with a deliberately wrong store at 0x{at:08x} was "
                                 f"judged PASS ({res.get('total')} vectors). The judge is not seeing stores; no "
                                 "verdict of this run would mean anything. Stopping before judging.")
            return res
        return wrapped

    def patch():
        check.run_check = judged(real_check)
        target_hooks.get = lambda name: judged(real_get(name)) if name == "run_check" and real_get(name) else real_get(name)

    t0 = time.time()
    patch()
    try:
        for a in addrs[:TRIES]:
            seen.clear()
            one(a)
            res = seen.get("res")
            if res and res.get("stage") not in ("lint", "build", "selfcheck") and res.get("failing"):
                log(f"judge self-check: deliberately wrong {a} FAILs as it must ({res.get('stage')}, "
                    f"{res.get('failing')}/{res.get('total')} vectors), {time.time() - t0:.1f}s")
                return True
    finally:
        check.run_check, target_hooks.get = real_check, real_get
    log(f"judge self-check: inconclusive on the first {min(TRIES, len(addrs))} functions (no C, or lint, build or "
        f"no vectors stopped it), {time.time() - t0:.1f}s")
    return False
