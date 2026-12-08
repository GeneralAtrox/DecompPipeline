"""tx_aside.py: the translate pass's per-function lines that let a slice with no progress set its stuck functions aside.

A Raw C translate pass runs in bounded slices (tools/AutoOnboard/onboard_estimate.Translate, one slice a press, the
Game Monitor's gm_chain.py starting the next). A slice that ends at its bound having recorded nothing has functions
stuck in flight: their prepare (Ghidra) or their judge never ended. Those are set aside (state/wave_game_aside.tsv:
addr, where it was stuck, when, why), so the next slice takes the others first; wave_game's translate step gives each
one last try at the end of the pass (aside_last_try); one stuck again in that try gets a final line in
state/wave_game_translate.tsv, verdict STUCK, so it counts as recorded and GAPS.md lists it as not translated.
The pass therefore always ends by itself, and every slice stays bounded.

Files (all in WS/state):
- wave_game_started.tsv: prepare_list --started; first line "#rows OFFSET" (the size of wave_game_prepare.tsv when the
  prepare call began), then one address per prepare as it starts. Started with no prepare row after OFFSET = in flight.
- wave_game_follow.txt: what Feed handed the streamed judge (wave_game.Feed); fed with no translate row = not judged.
- wave_game_aside.tsv: the set-aside functions (this module only).

Nearest existing: tools/wave_game.py given_up() / short_rows() - they give up a function whose prepare failed or was
killed at its limit, from rows written when it ENDS; a function that never ends in a slice writes no row, so nothing
there can see it. wave_game.py is over the 400-line cap, so the new reading lives here and it calls in; so does
late_take, the late pass's list cut to what a slice's --deadline lets end (a prepare a slice kills is lost, as above).
"""
import pathlib
import time

STARTED, FOLLOW, ASIDE = "wave_game_started.tsv", "wave_game_follow.txt", "wave_game_aside.tsv"
PREPARE_ROWS, TRANSLATE_ROWS = "wave_game_prepare.tsv", "wave_game_translate.tsv"  # wave_game's names
JUDGE_IN_FLIGHT = 8  # the streamed judge's jobs when the log does not say: the first unjudged fed functions it holds


def _lines(p):
    try:
        return pathlib.Path(p).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []


def append_row(path, rw, kill_s):
    """prepare_list --rows: one tab-separated line, flushed at once: addr, state, kill limit ('' = the config's), detail."""
    detail = " ".join(str(rw["detail"]).split())[:300]
    with open(path, "a", encoding="utf-8", newline="\n") as f:
        f.write("\t".join([rw["addr"], rw["state"], str(kill_s or ""), detail]) + "\n")


def started_begin(path, rows_path):
    """prepare_list --started: the file anew, headed by the size of the rows file now."""
    p = pathlib.Path(rows_path)
    pathlib.Path(path).write_text(f"#rows {p.stat().st_size if p.is_file() else 0}\n", encoding="utf-8")


def started(path, addr):
    with open(path, "a", encoding="utf-8", newline="\n") as f:
        f.write(addr + "\n")


def aside(ws):
    """{addr: (where, reason)} of the set-aside functions."""
    out = {}
    for ln in _lines(pathlib.Path(ws) / "state" / ASIDE):
        p = ln.split("\t")
        if len(p) >= 4:
            out[p[0]] = (p[1], p[3])
    return out


def in_flight(ws, jobs=JUDGE_IN_FLIGHT):
    """[(addr, where)] in flight when the slice ended: prepares started with no row since, then the first `jobs`
    functions fed to the streamed judge with no translate row."""
    st = pathlib.Path(ws) / "state"
    out, seen = [], set()
    lines = _lines(st / STARTED)
    if lines and lines[0].startswith("#rows "):
        try:
            off = int(lines[0].split()[1])
        except ValueError:
            off = 0
        try:
            with open(st / PREPARE_ROWS, "rb") as f:
                f.seek(off)
                ended = {ln.split("\t", 1)[0] for ln in f.read().decode("utf-8", "replace").splitlines() if "\t" in ln}
        except OSError:
            ended = set()
        for a in lines[1:]:
            a = a.strip()
            if a and a not in ended and a not in seen:
                seen.add(a)
                out.append((a, "prepare"))
    judged = {ln.split("\t", 1)[0] for ln in _lines(st / TRANSLATE_ROWS) if "\t" in ln}
    fed = [a.strip() for a in _lines(st / FOLLOW) if a.strip() and a.strip() != "END"]
    stuck = [a for a in dict.fromkeys(fed) if a not in judged and a not in seen][:max(1, jobs)]
    return out + [(a, "judge") for a in stuck]


def set_aside(ws, bound_s, jobs=JUDGE_IN_FLIGHT):
    """After a slice that ended at its bound with nothing recorded: each function in flight is set aside, and one
    already set aside (stuck again in its last try) gets its final STUCK translate row. Returns (new, final) counts."""
    st = pathlib.Path(ws) / "state"
    old, new, final, at = aside(ws), [], [], time.strftime("%Y-%m-%d %H:%M:%S")
    for a, where in in_flight(ws, jobs):
        why = f"its {where} did not end within a {bound_s} s slice that recorded nothing"
        (final if a in old else new).append((a, where, why))
    if new:
        with open(st / ASIDE, "a", encoding="utf-8", newline="\n") as f:
            f.write("".join("\t".join([a, w, at, y]) + "\n" for a, w, y in new))
    if final:
        import rows_check  # under the cross-process lock, as translate_backlog's lines
        rows_check.append(st / TRANSLATE_ROWS, "".join(
            "\t".join([a, "STUCK", "", "current", f"set aside, then stuck again in its last try ({y})"]) + "\n"
            for a, _w, y in final))
    return len(new), len(final)


def jobs_from_log(ws):
    """The judge's jobs as wave_game.log last said them ("slots N, jobs M"), else JUDGE_IN_FLIGHT."""
    for ln in reversed(_lines(pathlib.Path(ws) / "state" / "wave_game.log")[-400:]):
        if ", jobs " in ln:
            try:
                return int(ln.split(", jobs ", 1)[1].split()[0])
            except (ValueError, IndexError):
                break
    return JUDGE_IN_FLIGHT


LATE_SLACK_S = 30  # a late prepare's start-up beyond its own kill limit (a slot's Ghidra call, the packet write)
STARTED_AT = time.time()  # this run's start: wave_game imports this module as it starts (its --deadline counts from here)


def late_take(run, slow, late):
    """The late pass's list (wave_game.translate_all): at most --late-max of slow, and with --deadline T (s from
    this run's start) no more than run's slots can prepare by then, each counted at its full limit `late` in whole
    rounds. A slice's bound kills a prepare with no row, so its try is lost and taken again; one killed at `late` by
    its own limit is final. So a bounded slice starts no late prepare it would have to kill. A list cut by T sets run.cut: the step is not done and
    the run ends after this pass; the next run takes the rest. PenPen, 2026-12-07: 135 late prepares at 300 s on 20
    slots, after 10 minutes of other work, ran past the press's 2,900 s wrapper every press, so no verdict was written."""
    cap = int(getattr(run.o, "late_max", 0) or 0)
    if cap and len(slow) > cap:
        run.log(f"translate: --late-max {cap}: the first {cap} of {len(slow)} are tried; a later run takes the rest")
        slow = slow[:cap]
    dl = int(getattr(run.o, "deadline", 0) or 0)
    end = STARTED_AT + dl if dl else 0
    if end and slow:
        fit = int(run.slots()) * max(0, int((end - time.time()) // (late + LATE_SLACK_S)))
        if fit < len(slow):
            run.log(f"translate: --deadline: {fit} of the {len(slow)} late prepare(s) at {late} s can end before it; "
                    "the step stops after them and the next run takes the rest")
            slow, run.cut = slow[:fit], True
    assert not getattr(run, "cut", None) or end, "a late pass is cut only by its --deadline"
    return slow
