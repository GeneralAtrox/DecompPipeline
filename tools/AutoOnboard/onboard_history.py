"""The translate history of a game: one line per translate pass in .work/onboard/translate_history.tsv (when, route, workspace,
judged, pass, fail, seconds, note), written by the onboarding translate stage, tools/translate_backlog.py --history and the Game
Monitor, read by none of the stages. Moved out of onboard_gaps.py (which re-exports the names) to keep that file under 400 lines.

Nearest existing: tools/AutoOnboard/onboard_gaps.py - where these functions lived; a GAPS.md writer is not a history file.
"""
import pathlib

HISTORY = "translate_history.tsv"
HISTORY_COLS = ("when", "route", "workspace", "judged", "pass", "fail", "seconds", "note")


def append_history(path, route, ws, judged, passed, seconds, note=""):
    """One line per translate pass in a game's .work/onboard/translate_history.tsv (made, with its header): when, the route
    (onboard, record, judge, step 2, ticked), the workspace, functions judged, pass, fail (judged - pass), seconds, a note.
    Written by the onboarding translate stage, tools/translate_backlog.py --history and the Game Monitor (a remote run's --json)."""
    import time
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    new = not path.is_file()
    with open(path, "a", encoding="utf-8", newline="\n") as f:
        if new:
            f.write("\t".join(HISTORY_COLS) + "\n")
        f.write("\t".join(" ".join(str(x).split()) for x in (time.strftime("%Y-%m-%d %H:%M"), route, ws, judged, passed,
                                                             judged - passed, round(seconds, 1), note)) + "\n")


def translate_lines_since(tsv, offset):
    """(judged, passed) from the lines translate_backlog --rows appended to state/wave_game_translate.tsv after byte offset."""
    try:
        with open(tsv, "rb") as f:
            f.seek(offset)
            rows = [ln.split("\t") for ln in f.read().decode("utf-8", "replace").splitlines() if "\t" in ln]
    except OSError:
        return 0, 0
    return len(rows), sum(1 for r in rows if r[1] == "PASS")


def history_mark(ws):
    """(the translate rows file, its size now): where this pass's lines start, for history_since."""
    tsv = pathlib.Path(ws) / "state" / "wave_game_translate.tsv"
    return tsv, (tsv.stat().st_size if tsv.is_file() else 0)


def history_since(state_dir, route, ws, mark, seconds, note=""):
    """One history line for the pass that began at mark (history_mark): the rows it judged and passed."""
    append_history(pathlib.Path(state_dir) / HISTORY, route, ws, *translate_lines_since(*mark), seconds, note)
