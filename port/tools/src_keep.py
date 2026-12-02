"""What gen_port.py's region reads of each readable C file, kept between runs (DP_GEN_SRC_KEEP, on by default; 0 reads
every file as before).

The region read every readable file three times over: fn_values.write tokenises it for function names used as values,
gen_wrap.wrap_defines takes its words for the wrapped names, and gen_wrap.no_pch its first line. On a one-function body
change in readable C that was about 2,700 files read and tokenised three times for one file that moved (one Dreamcast
game, main laptop: gen 4.4 to 3.7 s with this keep). A row in OUT/src_keep.json holds, per file, its size and time and the three answers: whether it
uses a function name as a value (fn_values.value_spans with this run's names), which wrapped names it names as words,
and its first line. A row answers while the file keeps its size and time and was recorded at least 2 s after its last
write (the sha_stat rule); the key is the names, the wrapped names, the source folder and the text of the modules that
make the answers. A file that does use a name as a value is read and rewritten as before (its fnv/ copy is what
wrap_defines and no_pch then read). Each run makes about 1 in SAMPLE kept rows again from the file: a difference
deletes the keep and stops the run. A file the keep answers is still os.stat'ed, so both recorders (gen_whole's row and
build.py's gen stamp) list it as an input, as a read would have.

RawKeep, in the same file, does the same for raw_declarations (DP_GEN_RAWDECL_KEEP, on by default; 0 reads every
matched raw C file as before). That read every matched file (2,720 on one Dreamcast game, 1.2 s profiled) for the
8-digit hex words readable_check.data_functions then keeps when they are catalog functions. A row in
OUT/rawdecl_keep.json holds a file's size, time and those words; the key is the catalog's function addresses, the
address mirrors and the text of the modules that make the answer. Same 2 s rule, same 1-in-20 re-read (a difference
deletes the keep and stops the run), and a kept file is still os.stat'ed for the gen stamp.

Nearest existing: gen_inputs.GlueKeep and gen_gate.PassKeep - per-function rows of translated C, keyed on judged
results; this one keys readable source files by size and time, and its answers feed fn_values and gen_wrap.
"""
import hashlib
import json
import os
import pathlib
import random
import re
import time

FILE, RAW_FILE, SAMPLE, RACY_NS = "src_keep.json", "rawdecl_keep.json", 20, 2_000_000_000
IDENT = re.compile(r"[A-Za-z_]\w*")  # gen_wrap.IDENT


def on():
    return os.environ.get("DP_GEN_SRC_KEEP", "1") == "1"


def raw_on():
    return os.environ.get("DP_GEN_RAWDECL_KEEP", "1") == "1"


class RawKeep:
    def __init__(self, out):
        self.file, self.rows, self.key, self.dir = pathlib.Path(out) / RAW_FILE, {}, None, None
        self.kept = self.made = self.checked = 0
        try:
            self.old = json.loads(self.file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.old = {}

    def words(self, addr, f, starts, mirrors):
        """The catalog functions' addresses written in matched raw C file f: raw_consts.words(text, mirrors) & starts."""
        if self.key is None:
            here = pathlib.Path(__file__).resolve().parents[2] / "core"
            mods = [(here / m).read_bytes().hex() for m in ("raw_consts.py", "retire.py")]
            mods.append(pathlib.Path(__file__).read_bytes().hex())
            self.key = hashlib.sha256(json.dumps([sorted(starts), sorted(mirrors.items()), mods]).encode()).hexdigest()
            if self.old.get("key") != self.key:
                self.old = {}
        st = os.stat(f)
        old = self.old.get("rows", {}).get(addr)
        fresh = old and old[0] == st.st_size and old[1] == st.st_mtime_ns and old[3] - old[1] > RACY_NS
        if fresh and random.randrange(SAMPLE) != 0:
            self.rows[addr], self.kept = old, self.kept + 1
            return set(old[2])
        found = self.read(f, starts, mirrors)
        if fresh:
            self.checked += 1
            if found != set(old[2]):
                self.file.unlink(missing_ok=True)
                raise SystemExit(f"src_keep: kept words for {addr}.c differ from the file; {RAW_FILE} is deleted. "
                                 "An input its key does not see: report it")
            self.rows[addr], self.kept = old, self.kept + 1
            return found
        new = [st.st_size, st.st_mtime_ns, sorted(found), time.time_ns()]
        self.rows[addr], self.made = old if old and old[:3] == new[:3] else new, self.made + 1
        return found

    @staticmethod
    def read(f, starts, mirrors):
        from core import raw_consts
        return raw_consts.words(f.read_text(encoding="utf-8", errors="replace"), mirrors) & starts

    def save(self):
        text = json.dumps({"key": self.key, "rows": self.rows}, separators=(",", ":"), sort_keys=True)
        try:
            if not self.file.exists() or self.file.read_text(encoding="utf-8") != text:
                self.file.write_text(text, encoding="utf-8")
        except OSError:
            pass
        return f"raw C words kept {self.kept}, read {self.made}, read again to check {self.checked} (DP_GEN_RAWDECL_KEEP)"


class SrcKeep:
    def __init__(self, out, src, wrapnames):
        self.file, self.src, self.wrapnames = pathlib.Path(out) / FILE, pathlib.Path(src), frozenset(wrapnames)
        self.rows, self.texts, self.tokens, self.key = {}, {}, None, None
        self.kept = self.made = self.checked = 0
        try:
            self.old = json.loads(self.file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.old = {}

    def bind(self, tokens, value_spans):
        """fn_values.write's {token: function} and its value_spans: the key is complete from here."""
        self.tokens, self.spans = tokens, value_spans
        here = pathlib.Path(__file__).resolve().parent
        mods = [(here / m).read_bytes().hex() for m in ("fn_values.py", "gen_wrap.py", "src_keep.py")]
        self.key = hashlib.sha256(json.dumps([sorted(tokens.items()), sorted(self.wrapnames), str(self.src), mods]
                                             ).encode()).hexdigest()
        if self.old.get("key") != self.key:
            self.old = {}

    def text(self, x):
        """The file's text as Path.read_text(encoding="utf-8") gives it (a file that is not UTF-8 raises, as there)."""
        if x not in self.texts:
            self.texts[x] = (self.src / f"{x}.c").read_text(encoding="utf-8")
        return self.texts[x]

    def answer(self, x):
        t = self.text(x)
        return [bool(self.spans(t, self.tokens)), sorted(set(IDENT.findall(t)) & self.wrapnames),
                t.split("\n", 1)[0].strip()]

    def row(self, x):
        """[uses a name as a value, wrapped names it names, first line] of readable file x."""
        if x in self.rows:
            return self.rows[x][2:5]
        st = os.stat(self.src / f"{x}.c")
        old = self.old.get("rows", {}).get(x)
        if old and old[0] == st.st_size and old[1] == st.st_mtime_ns and old[5] - old[1] > RACY_NS:
            if random.randrange(SAMPLE) == 0:
                self.checked += 1
                if self.answer(x) != old[2:5]:
                    self.file.unlink(missing_ok=True)
                    raise SystemExit(f"src_keep: kept answers for {x}.c differ from the file; {FILE} is deleted. "
                                     "An input its key does not see: report it")
            self.rows[x], self.kept = old, self.kept + 1
        else:  # a row recorded within 2 s of the write stays as it was when the answers agree: no keep file rewrite
            new = [st.st_size, st.st_mtime_ns, *self.answer(x), time.time_ns()]
            self.rows[x], self.made = old if old and old[:5] == new[:5] else new, self.made + 1
        return self.rows[x][2:5]

    def save(self):
        text = json.dumps({"key": self.key, "rows": self.rows}, separators=(",", ":"), sort_keys=True)
        try:
            if not self.file.exists() or self.file.read_text(encoding="utf-8") != text:
                self.file.write_text(text, encoding="utf-8")
        except OSError:
            pass
        return f"readable source answers kept {self.kept}, read {self.made}, read again to check {self.checked} (DP_GEN_SRC_KEEP)"
