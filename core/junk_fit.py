"""The junk-RAM pass's fit-only C run (config "judge_junk_fit_only", default on; DP_JUNK_FIT_ONLY=0 turns it off and
the C runs every vector, as before). The user's decision (2026-12-01, docs/PERFORMANCE_CHECKLIST_SWEEP.md E-J1).

The junk oracle (core/junk_ram.oracle) marks "fault" the vectors where the original's junk run faulted or did not
finish; they are never judged. Run anyway, the C can run away where the original did and hang to check_timeout_s
before junk_ram.c_run's rerun goes on (Power Stone 2 8c038028: two such hangs a judge). With the switch on, the C's
junk run gets vectors_fit.txt: vectors.txt without them. Every V line resets guest RAM (runner.c tcrt_reset), so the
vectors left run as before. The normal pass's held runner start (core/onestart) loaded every vector, so it is ended
and the junk run starts a runner of its own.

What it changes (accepted): a C that hung on 5 or more fault vectors (junk_ram.RERUNS) had the vectors after the last
rerun's stop left unjudged; now they are judged, so a PASS can become a FAIL. A C that went over the output cap only on
fault vectors no longer fails for it. The judge stamp takes DP_JUNK_FIT_ONLY (core/verdict_memo.stamp_now).

The same for "xemu" (config "judge_junk_xemu_skip", default on; DP_JUNK_XEMU_SKIP=0 runs them, as before): when xemu
is no oracle for the function (junk_ram.unfit marks every vector "xemu"), no vector of the junk pass is judged, yet the
C ran them all and could hang to check_timeout_s on each of junk_ram.RERUNS + 1 runs (Power Stone 2 8c061046, nativised:
five 60 s hangs, 306 s of a 306 s judge, 0 vectors judged). With the switch on, the C's junk run is not started. No
verdict can change: verdicts() never reads the C's result of an unfit vector. The pass's "skipped" counts all of them
"xemu" (not "after_stop"), and a runner reset-check failure (junk_ram.judge, LIST_RESET_RC) is then seen only in the
normal pass. The judge stamp takes DP_JUNK_XEMU_SKIP.

Nearest existing: core/junk_ram.py - it holds the pass and vectors_after (c_run's reruns), but is at the 400-line cap.
"""
import os

ENV = "DP_JUNK_FIT_ONLY"
ENV_XEMU = "DP_JUNK_XEMU_SKIP"


def on(cfg):
    return os.environ.get(ENV, "1") != "0" and cfg.get("judge_junk_fit_only", True) is not False


def xemu_on(cfg):
    return os.environ.get(ENV_XEMU, "1") != "0" and cfg.get("judge_junk_xemu_skip", True) is not False


def vectors_without(text, drop):
    """vectors.txt without the vectors in drop, its lines before the first V (run-wide flags) kept."""
    out, keep = [], True
    for ln in text.splitlines(keepends=True):
        if ln.startswith("V "):
            keep = int(ln.split()[1]) not in drop
        if keep:
            out.append(ln)
    return "".join(out)


def plan(cfg, jcmd, jout, harness, order, unfit_, two):
    """(jcmd, order, drop, vectors file or None, two) for junk_ram.c_run: unchanged while off or nothing is dropped.
    An empty order: no vector is left to judge, so the C's junk run is not started (junk_ram.judge)."""
    why_drop = ({"fault"} if on(cfg) else set()) | ({"xemu"} if xemu_on(cfg) else set())
    drop = {v for v, why in unfit_.items() if why in why_drop}
    assert all(v in unfit_ for v in drop), "the junk pass dropped a vector its oracle can judge"
    if not drop:
        return jcmd, order, drop, None, two
    if two:
        two.close()  # its runner holds every vector: the junk run starts its own
    left = [v for v in order if v not in drop]
    if not left:
        return jcmd, left, drop, None, None
    vectors = harness / "vectors.txt"
    fit = jout.with_name("vectors_fit.txt")
    fit.write_text(vectors_without(vectors.read_text(encoding="utf-8"), drop), encoding="utf-8")
    return [str(fit) if c == str(vectors) else c for c in jcmd], left, drop, fit, None
