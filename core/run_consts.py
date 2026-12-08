"""Per-run constants of the judge, held for the life of the process (config "judge_run_consts", default off).

Every function's judge took again values that cannot change within a run unless the judge's own files or the workspace's
shared inputs change: the judge stamp (core/verdict_memo.judge_stamp, 30 ms: 374 file stats and a sort), the check of
the cached Visual Studio environment (core/toolcfg.cache_current, 7 ms: 3,049 SDK file stats, twice per function), the
xemu runner's key (core/junk_ram.xemu_runner, 10 ms), the junk image's name (junk_ram.image_file, a SHA-256 of the
binary, twice) and the sine table (core/paths.fsca_table, a SHA-256 of 1 MB, twice). With the switch on, each is taken
once per key (what it was computed from) and kept; off (the default), every call computes as before.

The built-in check: while on, the judge stamp is taken again every RECHECK_S seconds (from any held value's use) and
at the end of a run (end(), tools/translate_backlog.py). If it changed (a judge file, the runtime, target.json, the
config or the compiler changed during the run), JudgeChanged is raised there and by every later use, so no function is
judged on the held values after that, and the run stops with the message. Values are unchanged by the switch: a key or
stamp is the same with it on or off for the same inputs.

The config key moves the judge stamp (it hashes the whole config); DP_JUDGE_RUN_CONSTS=1 set by hand is the trial hook
and moves no stamp, as with DP_ORACLE_STEP_MEMO (core/ghidra_server.jvm_env).

Nearest existing: core/verdict_memo._digest - it keeps a judge file's sha256 while its size and mtime stay, but still
stats every file per call; this keeps whole values per process, with the periodic re-check that makes that safe.
"""
import os
import threading
import time

RECHECK_S = 60
_LOCK, _CHECK = threading.Lock(), threading.Lock()
_HELD = {}
_STATE = {"on": None, "stamp": None, "at": 0.0, "changed": None}


class JudgeChanged(RuntimeError):
    """The judge stamp moved during the run: the held values are no longer the run's."""


def on():
    """The switch, read once per process: config "judge_run_consts", or DP_JUDGE_RUN_CONSTS=1."""
    if _STATE["on"] is None:
        from . import paths
        _STATE["on"] = bool(paths.config().get("judge_run_consts")) or os.environ.get("DP_JUDGE_RUN_CONSTS") == "1"
    return _STATE["on"]


def _stop():
    if _STATE["changed"]:
        raise JudgeChanged(_STATE["changed"])


def recheck():
    """Take the judge stamp again; JudgeChanged if it is not the held one. One thread at a time; the others go on."""
    if _STATE["stamp"] is None or not _CHECK.acquire(blocking=False):
        return
    try:
        now = _compute()
        _STATE["at"] = time.monotonic()
        if now != _STATE["stamp"]:
            _STATE["changed"] = (f"the judge's files or config changed during this run (judge stamp {_STATE['stamp'][:12]}"
                                 f" then {now[:12]}): stopped, no verdict is taken on the old values; run it again")
    finally:
        _CHECK.release()
    _stop()


def _compute():
    from . import verdict_memo
    return verdict_memo.stamp_now()


def _take():
    with _LOCK:
        if _STATE["stamp"] is None:
            _STATE["stamp"], _STATE["at"] = _compute(), time.monotonic()
        return _STATE["stamp"]


def _tick():
    """Every use while on: the stamp held from the first, taken again once RECHECK_S seconds have passed."""
    _stop()
    if _STATE["stamp"] is None:
        _take()
    elif time.monotonic() - _STATE["at"] >= RECHECK_S:
        recheck()


def stamp():
    """verdict_memo.judge_stamp's value while on: held from the first use, taken again every RECHECK_S seconds."""
    _tick()
    return _take()


def held(name, key, make, valid=None):
    """make() while off; while on, its value for (name, key) once per process (again when valid(value) is false)."""
    if not on():
        return make()
    _tick()
    k = (name, key)
    with _LOCK:
        if k in _HELD and (valid is None or valid(_HELD[k])):
            return _HELD[k]
    v = make()
    with _LOCK:
        _HELD[k] = v
    return v


def end():
    """The end of a run: the judge stamp taken once more (while on). JudgeChanged if it moved since it was held."""
    if on():
        recheck()
        _stop()


def fresh(warm, *args):
    """warm(*args), then the held stamp and values dropped; warm's value. For a tool that writes its private state's
    toolchain caches before any verdict (tools/regress_project.setup): cache_current holds the stamp as it starts, so
    a cache it then rewrites (copied without its key, or from another machine) moved the stamp under the whole run and
    every function judged after the minute's re-check stopped with JudgeChanged (laptop2, 2026-12-06)."""
    v = warm(*args)
    with _LOCK:
        _STATE.update(stamp=None, at=0.0, changed=None)
        _HELD.clear()
    return v
