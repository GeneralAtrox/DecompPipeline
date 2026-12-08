"""A prepare pass that stops for a reason outside its functions: named plainly, never charged to the functions.

Dynamite Cop, 2026-12-03 (Main laptop, first Raw C of a fresh workspace): the first judged function wrote the
workspace's Visual Studio environment cache (state/msvc_env.json and its key, core/check.msvc_env), which is part of
the judge stamp (core/verdict_memo.stamp_now, the compiler identity). The prepare process had held the stamp from
before (config "judge_run_consts", core/run_consts), so its minute re-check raised JudgeChanged, and every later
prepare raised it too: 3 prepared, 5,738 rows "error JudgeChanged", all given up (tools/wave_game.given_up), the pass
recorded as done, the onboard translate verdict "ok", and the next press would have tried none of them again.

What this module holds, used by tools/prepare_list.py, tools/wave_game.py and the onboard translate stage:
- reason(e): the error's telling part for a row and the log: its first line, or, when that is only a header (a served
  Ghidra's exit, whose last lines follow it), the lines after it that carry the cause.
- heap_retry(prepare, log): a prepare out of Java heap tried once alone at a larger heap; HeapGaveUp, the function's own row.
- retry(prepare, log): heap_retry's, and a prepare whose Ghidra server failed to start tried once more on a fresh one.
- run_wide(e): the exceptions that are the run's, not the function's (core/ghidra_server.StartError, a server that
  never started; core/run_consts.JudgeChanged, the judge's inputs moved): the pass stops, the rest are "not tried".
- NOT_OWN: the row details that are never a function's own failure, so never given up.
- halted(rows_file, offset): the reason, from the rows a pass appended after offset.
- broke(prepared, reason): the plain sentence a stop is reported with (BROKE marks it in a log tail).
- warm(): loads the Visual Studio environment caches once before any run process holds the judge stamp.
- stage_problem(tail, summary): the onboard translate stage's error, or None.
- said(log): a child that ended non-zero, in its own words (tools/wave_game's judge child).

Nearest existing: the StartError halt inside tools/prepare_list.run - it knew one run-wide cause and still let the
pass be recorded as done; this names every run-wide cause in one place and stops the pass.
"""
import pathlib
import re

NOT_OWN = ("StartError", "not tried", "JudgeChanged")
BROKE = "the prepare step broke after"
MASS_SHARE = 0.5  # given up as "error" for more than this share of the scope: not the functions, the run


HEAD_CAP, CAUSE_CAP = 200, 300
FRAME = re.compile(r"^(at |\.\.\. \d+ more)")  # a Java stack frame, not a cause
CAUSE = re.compile(r"TcPrepare did not compile|TcPrepare's class did not load|Caused by:|Exception|Error|ERROR|"
                   r"\.java:\d+: error")
OWN = ("TcPrepare did not compile", "TcPrepare's class did not load")  # core/ghidra_serve/TcHold.java's own line


def reason(e):
    """str(e)'s first line (200 characters), as the rows always had it, unless it is only a header ending in ":"
    (core/ghidra_server: "Ghidra server (slot 1) exited:" then the server's last 25 lines). Then the header and the
    lines that carry the cause (300 characters): TcHold's own "TcPrepare did not compile: ..." line first, else the
    lines naming an error or exception, else the first line that is not a stack frame. 2026-12-03: every prepare said
    only "StartError: Ghidra server (slot 1) exited:" while the javac errors were never shown."""
    lines = [ln.strip() for ln in str(e).splitlines() if ln.strip()]
    if not lines:
        return ""
    if not lines[0].endswith(":") or len(lines) == 1:
        return lines[0][:HEAD_CAP]
    rest = [ln for ln in lines[1:] if not FRAME.match(ln)]
    own = [ln[min(i for i in (ln.find(o) for o in OWN) if i >= 0):] for ln in rest if any(o in ln for o in OWN)]
    telling = own[:1] or [ln for ln in rest if CAUSE.search(ln)][:2] or rest[:1]
    return f"{lines[0]} {' | '.join(telling)}"[:CAUSE_CAP] if telling else lines[0][:HEAD_CAP]


def run_wide(e):
    """What stops the whole pass when e is the run's fault (a plain phrase), else None."""
    from core.ghidra_server import StartError
    from core.run_consts import JudgeChanged
    if isinstance(e, StartError):
        return "the Ghidra server failed to start"
    if isinstance(e, JudgeChanged):
        return "the judge's inputs changed while it ran"
    return None


class HeapGaveUp(RuntimeError):
    """One function's prepare ran out of Java heap twice: its own row ("no harness"), never the run's stop."""


def heap_retry(prepare, log=print):
    """prepare(addr, heap_mb=0) -> (meta, summary), wrapped: a prepare that runs out of Java heap (core/ghidra_env.HeapError) is
    tried once more on a JVM of its own at ghidra_env.RETRY_HEAP_MB. The worker that ran out was closed already
    (core/ghidra_server._run); the larger -Xmx is in a served JVM's key, so the retry starts a fresh one, and its lease or token
    asks core/admit for that heap plus the overhead, the normal way (ghidra_broker.settings: worker_mb). It succeeds: the row
    says so (meta "_note", taken off by prepare_list). It runs out again, or cannot be larger (GHIDRA_HEADLESS_MAXMEM fixes it):
    HeapGaveUp, a row of its own with the plain reason, and the pass carries on with every other function. PenPen, 2026-12-05
    (Linux server, -Xmx512M): one OutOfMemoryError stopped the pass and 672 functions were never prepared."""
    import os
    from core import ghidra_env

    def run(addr):
        try:
            return prepare(addr)
        except ghidra_env.HeapError as e:
            mb = e.mb
        big = ghidra_env.RETRY_HEAP_MB
        if mb >= big or os.environ.get(ghidra_env.HEAP):
            raise HeapGaveUp("no harness: ran out of Java heap at -Xmx%dM, and no larger heap is allowed here" % mb) from None
        log("  %s: ran out of Java heap at -Xmx%dM; trying it once alone at -Xmx%dM" % (addr, mb, big))
        try:
            meta, summary = prepare(addr, big)
        except ghidra_env.HeapError as e:
            raise HeapGaveUp("no harness: ran out of Java heap at -Xmx%dM, and again alone at -Xmx%dM" % (mb, e.mb)) from None
        if isinstance(meta, dict):
            meta["_note"] = "prepared alone at -Xmx%dM after running out of Java heap at -Xmx%dM" % (big, mb)
        return meta, summary
    return run


def retry(prepare, log=print):
    """heap_retry(prepare, log), and a prepare whose Ghidra server failed to start (core/ghidra_server.StartError) tried once more:
    that JVM was closed already (core/ghidra_server._run), so the retry starts a fresh one. Failing to start again is the run's fault
    (run_wide) and stops the pass, as before. Crazy Taxi, Linux server 2026-12-06: one start among hundreds died on a temp folder race
    (core/ghidra_env.tmp_env) and stopped the pass, leaving 1,376 functions "not tried"."""
    from core.ghidra_server import StartError
    run = heap_retry(prepare, log)

    def again(addr):
        try:
            return run(addr)
        except StartError as e:
            log("  %s: %s; starting a fresh Ghidra for it once more" % (addr, reason(e)))
        return run(addr)
    return again


def halted(rows_file, offset=0):
    """The first run-wide reason among the rows appended to rows_file (wave_game_prepare.tsv) after byte offset, else
    None. Only this pass's rows: an older pass's "not tried" rows are not this one's stop."""
    try:
        with open(rows_file, "rb") as f:
            f.seek(offset)
            text = f.read().decode("utf-8", errors="replace")
    except OSError:
        return None
    for ln in text.splitlines():
        p = ln.split("\t")
        if len(p) >= 4 and p[1] == "error" and p[3].startswith(NOT_OWN):
            return p[3].removeprefix("not tried: ")[:300]
    return None


def size(path):
    try:
        return pathlib.Path(path).stat().st_size
    except OSError:
        return 0


def broke(prepared, reason):
    return (f"{BROKE} {prepared} function(s): {reason}. Nothing was given up: the next run prepares the rest")


def warm():
    """The workspace's Visual Studio environment caches (64-bit, then 32-bit) loaded and keyed now, in this one
    process, before the run's processes take the judge stamp: written later, by the first judge, they move it under
    every process that holds it. {"x64": ..., "x86": ...}: "current" or what failed (a machine without the 32-bit
    one still judges)."""
    from core import check, paths, readable_check
    cfg, out = paths.config(), {}
    for name, load in (("x64", check.msvc_env), ("x86", readable_check.msvc_env_x86)):
        try:
            load(cfg)
            out[name] = "current"
        except Exception as e:  # noqa: BLE001  (said in the log; the judge fails plainly on its own)
            out[name] = f"{type(e).__name__}: {str(e).splitlines()[0][:160] if str(e) else ''}"
    return out


def stage_problem(tail, summary):
    """The onboard translate stage's plain error: a wave log tail naming a broken prepare, or a summary
    (wave_game_summary.json) whose prepares were given up as errors for most of its scope. None when neither."""
    line = next((ln for ln in tail if BROKE in ln), None)
    if line:
        return "translate stopped: " + line[line.index(BROKE):].strip()
    scope = int((summary or {}).get("scope") or 0)
    err = int(((summary or {}).get("prepare_given_up") or {}).get("error") or 0)
    if scope and err > scope * MASS_SHARE:
        return (f"translate stopped: the prepare step failed for {err} of {scope} functions, which is the run's fault, "
                "not theirs (see state/wave_game_prepare.tsv for the reason)")
    return None


def said(log):
    """'; it said: LINE' for a child that ended non-zero: its own last error line (a "translate_backlog: ..." stop, an
    exception's last line), else its last line; '' without a log. Linux server, 2026-12-06: two passes ended "translate:
    rc 1" after judging every function they were fed, and only the child's own log, deleted with the server, said why."""
    try:
        lines = [ln.strip() for ln in pathlib.Path(log).read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
    except (OSError, TypeError):
        return ""
    errs = [ln for ln in lines if ln.startswith(("translate_backlog:", "SystemExit", "AssertionError")) or
            (ln.split(":", 1)[0].endswith(("Error", "Exception", "Changed")) and " " not in ln.split(":", 1)[0])]
    return f"; it said: {' '.join((errs or lines or [''])[-1].split())[:600]} ({log})" if lines else ""
