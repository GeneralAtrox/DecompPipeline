"""The game route's row files and threads (tools/wave_game.py): each function's latest prepare and translate rows
(state/wave_game_prepare.tsv, state/wave_game_translate.tsv), which functions are given up or recorded, Feed (the
streamed judge's feed) and Tx (one chunk's translate on a thread), and --only's address list.

Nearest existing: tools/wave_game.py - these are its own helpers, moved out whole (2026-12-11) so the route stays under
the 800-line cap; Run in wave_game.py drives them.
"""
import json
import pathlib
import threading

import prepare_halt

FEED_S = 1.0  # the feed's poll

PREPARE_ROWS, TRANSLATE_ROWS = "wave_game_prepare.tsv", "wave_game_translate.tsv"



def prepare_rows(ws):
    """{addr: (state, kill limit or None, detail)}: each function's latest line of state/wave_game_prepare.tsv."""
    out, f = {}, pathlib.Path(ws) / "state" / PREPARE_ROWS
    try:
        lines = f.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return out
    for ln in lines:
        p = ln.split("\t")
        if len(p) >= 4 and p[1] in ("prepared", "error", "timeout"):
            out[p[0]] = (p[1], int(p[2]) if p[2].isdigit() else None, p[3])
    return out


def translate_rows(ws):
    """{addr: (verdict, why)}: each function's latest line of state/wave_game_translate.tsv."""
    out = {}
    try:
        lines = (pathlib.Path(ws) / "state" / TRANSLATE_ROWS).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return out
    for ln in lines:
        p = ln.split("\t")
        if len(p) >= 2:
            out[p[0]] = (p[1], p[4] if len(p) > 4 else "")
    return out


def short_rows(ws, items):
    """Append NEEDS_INPUTS lines (addr, reason) to the translate rows, in translate_backlog's columns."""
    import rows_check  # one write under the cross-process lock: a second appending process cannot overwrite it
    rows_check.append(pathlib.Path(ws) / "state" / TRANSLATE_ROWS, "".join(
        "\t".join([a, "NEEDS_INPUTS", "", "current", " ".join(why.split())[:300]]) + "\n" for a, why in items))


def given_up(ws, fn_s):
    """{addr: (state, reason)} of the functions not prepared again at kill limit fn_s (0: the config's): a prepare
    that failed on its own, or was killed at a limit at least fn_s. fn_s None: every function whose latest prepare
    failed or was killed, at any limit (the summary and GAPS.md). A Ghidra server that failed to start (StartError)
    and the functions not tried after it are not the functions' own failure: never given up."""
    out = {}
    for a, (state, lim, detail) in prepare_rows(ws).items():
        if state == "error" and not detail.startswith(prepare_halt.NOT_OWN):  # a run-wide stop is not theirs
            out[a] = ("error", f"prepare failed: {detail[:200]}")
        elif state == "timeout" and (fn_s is None or lim is None or (fn_s and fn_s <= lim)):
            out[a] = ("timeout", f"prepare killed at its limit ({lim or 'config'} s): not tried again at that limit")
    return out


def recorded(ws, st, fn_s=None):
    """The functions the translator pass has finished with, per function: those in recorded chunks, those with a
    translate_backlog --rows line (judged, or refused by it), and those whose prepare was given up (given_up)."""
    out = set(st.get("translated") or [])
    try:
        out |= {ln.split("\t", 1)[0] for ln in (pathlib.Path(ws) / "state" / TRANSLATE_ROWS).read_text(
            encoding="utf-8", errors="replace").splitlines() if "\t" in ln}
    except OSError:
        pass
    return out | set(given_up(ws, fn_s))


class Feed:
    """Run.stream's judge: Run.follow on a thread, and a watcher appending each function of the pass to its file
    (state/wave_game_follow.txt) once its harness is final: its latest prepare row of this pass says prepared, and each
    callee its meta.json names that is still to prepare in this pass (wait) has a row before it (prepare_list prepares
    callees first and re-prepares a caller whose callee landed after it, "again", which writes a later row). end(): every
    function of the pass with a meta.json not fed yet (what translate_backlog --only judged of a chunk), then END."""

    def __init__(self, run, todo, wait):
        self.run, self.todo, self.wait = run, list(todo), set(wait)
        self.file = run.ws / "state" / "wave_game_follow.txt"
        self.file.write_text("", encoding="utf-8")
        rows, txr = run.ws / "state" / PREPARE_ROWS, run.ws / "state" / TRANSLATE_ROWS
        self.pos = rows.stat().st_size if rows.exists() else 0  # this pass's rows only
        self.tx_at = txr.stat().st_size if txr.exists() else 0
        self.fed, self.seen, self.ended = [], set(), False
        self.idx, self.state, self.n = {}, {}, 0
        self.lock, self.done = threading.Lock(), threading.Event()
        self.rc, self.exc = None, None

        def judge():
            try:
                self.rc = run.follow(self)
            except BaseException as e:  # noqa: BLE001  (a STOP's exit 3 among them: re-raised by end())
                self.exc = e
        self.judge = threading.Thread(target=judge, name="wave_game-judge")
        self.watch = threading.Thread(target=self.watcher, name="wave_game-feed", daemon=True)
        self.judge.start()
        self.watch.start()

    def put(self, addrs):
        with self.lock:
            new = [a for a in addrs if a not in self.seen]
            self.seen.update(new)
            self.fed.extend(new)
            if new:
                with open(self.file, "a", encoding="utf-8", newline="\n") as f:
                    f.write("".join(a + "\n" for a in new))

    def callees(self, a):
        try:
            meta = json.loads((self.run.ws / "harness" / a / "meta.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return [c["addr"] for c in meta.get("callees") or [] if isinstance(c, dict) and c.get("addr")]

    def scan(self):
        """This pass's new prepare rows, then every function now final, in the pass's order."""
        try:
            with open(self.run.ws / "state" / PREPARE_ROWS, "rb") as f:
                f.seek(self.pos)
                data = f.read()
        except OSError:
            return
        data = data[:data.rfind(b"\n") + 1]
        self.pos += len(data)
        for ln in data.decode("utf-8", "replace").splitlines():
            p = ln.split("\t")
            if len(p) >= 2 and p[0] in self.wait:
                self.n += 1
                self.idx[p[0]], self.state[p[0]] = self.n, p[1]
        self.put([a for a in self.todo if a not in self.seen and self.state.get(a) == "prepared"
                  and all(self.idx.get(c, 1 << 62) < self.idx[a] for c in self.callees(a) if c in self.wait and c != a)])

    def watcher(self):
        while not self.done.wait(FEED_S):
            self.scan()

    def restart(self):
        """After a guard kill: the file again, with the fed functions that have no verdict line yet (and END if sent)."""
        txr = self.run.ws / "state" / TRANSLATE_ROWS
        try:
            with open(txr, "rb") as f:
                f.seek(self.tx_at)
                got = {ln.split("\t", 1)[0] for ln in f.read().decode("utf-8", "replace").splitlines() if "\t" in ln}
        except OSError:
            got = set()
        with self.lock:
            rest = [a for a in self.fed if a not in got]
            self.file.write_text("".join(a + "\n" for a in rest) + ("END\n" if self.ended else ""), encoding="utf-8")

    def end(self):
        """The last scan, every function of the pass with a harness not fed yet, END; waits for the judge. Its rc."""
        self.done.set()
        self.watch.join()
        self.scan()
        self.put([a for a in self.todo if a not in self.seen and (self.run.ws / "harness" / a / "meta.json").is_file()])
        with self.lock:
            self.ended = True
            with open(self.file, "a", encoding="utf-8", newline="\n") as f:
                f.write("END\n")
        self.judge.join()
        if self.exc is not None:
            raise self.exc
        return self.rc


class Tx:
    """One chunk's translate on a thread of its own (Run.chunks' barrier path; streaming is Feed). result() joins it
    and re-raises what ended it (a STOP's exit 3 among them)."""

    def __init__(self, run, chunk, per, fn_s, failed, upto, of):
        self.chunk, self.per, self.failed, self.upto, self.of, self.recorded = chunk, per, failed, upto, of, False
        self.rc, self.exc = None, None

        def go():
            try:
                self.rc = run.translate_chunk(chunk, per, fn_s)
            except BaseException as e:  # noqa: BLE001  (SystemExit from a STOP included: re-raised by result())
                self.exc = e
        self.thread = threading.Thread(target=go, name="wave_game-translate")
        self.thread.start()

    def result(self):
        self.thread.join()
        if self.exc is not None:
            raise self.exc
        return self.rc


def only_list(arg):
    """--only's addresses: 'a,b' or @FILE (whitespace-separated, '#' comments), lower-case 8-digit hex."""
    text = pathlib.Path(arg[1:]).read_text(encoding="utf-8") if arg.startswith("@") else arg.replace(",", " ")
    return {w.lower().removeprefix("0x").zfill(8) for line in text.splitlines()
            for w in line.split("#")[0].split()}
