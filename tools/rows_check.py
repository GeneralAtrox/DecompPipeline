"""rows_check.py: the translate rows file (--rows TSV) is appended to whole, and checked at a run's end.

Several processes append to one rows file (translate_backlog's judge processes through their parent, tools/wave_game.py's
NEEDS_INPUTS lines, tools/tx_aside.py's STUCK lines, a second translate_backlog run). On Windows an append is a seek to the
end and then a write, so two processes appending at once overwrite each other's lines: 4 processes appending 20000 lines each
kept 67,791 of 80,000. append() holds core/filelock's cross-process lock for the write, so a line is never overwritten.

Built-in check, verify(): at the end of a run every function the run judged has a whole line in the rows file written since
the run began, and with --record every function it recorded is in the ledger. A miss stops the run, naming the ids.

Nearest existing: tools/judge_split.py's "merged rows wrong" check - it compares the children's JSON parts with the list asked,
never the rows file or the ledger, which is where rows were lost.
"""
import pathlib
import re
import sys

LINE = re.compile(r"^[0-9a-f]+\t[A-Z_]+(?: at cap)?\t[^\t]*\t[^\t]*\t", re.M)  # core/cap_mode: "PASS at cap" (Hydro Thunder, 2026-12-07: every such row read as damaged)


def append(path, text):
    """text (whole lines, newline ended) added to the rows file under the cross-process lock, in one write."""
    from core import filelock
    p = pathlib.Path(path)
    with filelock.locked(p):
        with open(p, "ab") as f:
            f.write(text.encode("utf-8"))


def size(path):
    p = pathlib.Path(path) if path else None
    return p.stat().st_size if p and p.is_file() else 0


def verify(a, paths, rows):
    """Stop the run (exit) naming the functions of this run's rows that the rows file or the ledger lacks."""
    if not a.rows:
        return
    data = pathlib.Path(a.rows).read_bytes()[getattr(a, "rows_from", 0):].decode("utf-8", "replace") if size(a.rows) else ""
    got = [ln.split("\t", 1)[0] for ln in data.splitlines() if LINE.match(ln + "\t")]
    miss = sorted({r["addr"] for r in rows} - set(got))
    bad = [ln[:80] for ln in data.splitlines() if ln and not LINE.match(ln + "\t")]
    lost = []
    if a.record:
        from core import filelock
        led = filelock.load_rows(paths.LEDGER, {"functions": {}})[0]["functions"]
        lost = sorted(r["addr"] for r in rows if r.get("recorded") and r["addr"] not in led)
    if miss or bad or lost or len(got) != len(rows):
        sys.exit(f"translate_backlog: ROWS FILE WRONG {a.rows}: {len(rows)} functions judged, {len(got)} whole lines written; "
                 f"{len(miss)} missing {miss[:20]}; {len(bad)} damaged lines {bad[:3]}; {len(lost)} recorded but not in "
                 f"the ledger {lost[:20]}")
