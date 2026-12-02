"""gen_port.py's per-function text passes (tx_sqfast, move_tables) kept between runs, so a run reads and rewrites only the
judged files whose bytes changed.

Each pass reads every translated function's included C (6,607 files on Power Stone 2) and rewrites it, every run: about
5 s of a 9 to 14 s no-change gen_port.py run there. A PassKeep row per function holds what the pass made of that file
last time: whether it wrote a copy (and the copy's SHA-256, size and modified time after the write) and the pass's other
answer (move_tables' table ends). The row is used when its key holds: the function, the included file's path, size and
modified time (an earlier pass's copy keeps its time when its text is unchanged: write_if_changed), under a base key of
the pass's name, its game.json settings and every kit module loaded (bytes), as gen_inputs.GlueKeep does. A copy whose
size or time is not the recorded one is made again. Built-in check: one kept row in SAMPLE (a different set each run)
is made again and must equal the row, else OUT/pass_keep.json is deleted and the run stops. DP_PASS_KEEP=0 runs every
pass in full, as before.

MetaCache (below) does the same for each harness meta.json: 6,990 opens and parses (about 2.5 s of a 7 s PS2 rerun) become
one stat each plus one read of OUT/meta_cache.json. DP_META_CACHE=0 reads every meta.json, as before.

Nearest existing: gen_inputs.GlueKeep - the same keep for the translator glue rows (tx_port.inbound); its rows hold
glue text, not a pass's copy, and gen_inputs.py is at 349 of 400 lines. sha_stat.Cache keeps one file's hash by size and
time, not a pass's result.
"""
import hashlib
import json
import os
import pathlib
import sys
import time

from gen_inputs import GEN
from sha_stat import DirStat

FILE, SAMPLE = "pass_keep.json", 20


def on():
    return os.environ.get("DP_PASS_KEEP", "1") == "1"


def code_key():
    """SHA-256 of every kit module loaded by now (path and bytes)."""
    h = hashlib.sha256()
    root = str(GEN.parent.parent.parent)
    for f in sorted({m.__file__ for m in list(sys.modules.values())
                     if isinstance(getattr(m, "__file__", None), str) and m.__file__.startswith(root)}):
        h.update(f.encode() + pathlib.Path(f).read_bytes())
    return h.hexdigest()


class PassKeep:
    """One pass's rows in OUT/pass_keep.json ({pass: {"base", "rows"}}); save() writes every pass's rows at once."""
    _all = {}

    def __init__(self, out, name, settings):
        self.file, self.name = pathlib.Path(out) / FILE, name
        self.base = hashlib.sha256(json.dumps([name, settings, code_key()], sort_keys=True, default=str).encode()).hexdigest()
        try:
            data = json.loads(self.file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        old = data.get(name) or {}
        self.old = old.get("rows", {}) if old.get("base") == self.base else {}
        self.rows, self.salt, self.kept, self.made, self.checked = {}, os.urandom(4).hex(), 0, 0, 0
        PassKeep._all[(str(self.file), name)] = self

    def run(self, addr, src, copy, make, write_if_changed):
        """(wrote a copy, extra) for addr: make() -> (copy text or None, extra JSON) unless the kept row holds."""
        key = hashlib.sha256(json.dumps([addr, str(src), DirStat.state(src)]).encode()).hexdigest()
        row = self.old.get(addr)
        hit = row and row[0] == key and (row[1] is None or row[1][1] == DirStat.state(copy))
        sample = hit and int(hashlib.sha256((self.salt + addr).encode()).hexdigest()[:8], 16) % SAMPLE == 0
        if hit and not sample:
            self.rows[addr], self.kept = row, self.kept + 1
            return row[1] is not None, row[2]
        text, extra = make()
        extra = json.loads(json.dumps(extra))  # as the keep file gives it back (tuples as lists)
        sha = text is not None and hashlib.sha256(text.encode()).hexdigest()
        if sample:
            self.checked += 1
            if [sha or None, extra] != [row[1] and row[1][0], row[2]]:
                self.file.unlink(missing_ok=True)
                raise SystemExit(f"gen_gate: kept {self.name} row of {addr} differs from a fresh run; {FILE} is "
                                 "deleted. An input its key does not see: report it")
        if text is not None:
            copy.parent.mkdir(parents=True, exist_ok=True)
            write_if_changed(copy, text)
        self.rows[addr] = [key, [sha, DirStat.state(copy)] if text is not None else None, extra]
        self.made += not sample
        return text is not None, extra

    def report(self):
        return f"{self.name} kept {self.kept}, made {self.made}, made again to check {self.checked} (DP_PASS_KEEP)"

    @classmethod
    def save(cls, out):
        mine = [k for k in cls._all.values() if k.file == pathlib.Path(out) / FILE]
        if not mine:
            return None
        text = json.dumps({k.name: {"base": k.base, "rows": dict(sorted(k.rows.items()))} for k in mine},
                          separators=(",", ":"), sort_keys=True)
        f = mine[0].file
        if not f.exists() or f.read_text(encoding="utf-8") != text:
            f.write_text(text, encoding="utf-8")
        return "; ".join(k.report() for k in mine)


def keep(out, name, settings):
    """A PassKeep for this pass, or None with DP_PASS_KEEP=0."""
    return PassKeep(out, name, settings) if on() else None


class MetaCache:
    """Parsed harness meta.json between runs, in OUT/meta_cache.json ({path: [size, mtime_ns, parsed, time read]}), the
    sha_stat.Cache rule: a row answers when the file's size and modified time are the recorded ones and it was read at
    least 2 s after it was last written; any other file is read and parsed in full and the new answer kept. A cache file
    that cannot be read or written is ignored. DP_META_CACHE=0 reads every file."""
    FILE, RACY_NS = "meta_cache.json", 2_000_000_000

    def __init__(self, out):
        self.file, self.rows, self.old, self.hit, self.read = pathlib.Path(out) / self.FILE, {}, {}, 0, 0
        self.absent = set()  # paths looked for and not there (gen_whole's key)
        self.pre, self.pool = {}, None  # prefetched os.stat answers (prefetch)
        try:
            self.old = json.loads(self.file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass

    @staticmethod
    def on():
        return os.environ.get("DP_META_CACHE", "1") == "1"

    def prefetch(self):
        """Stat every file the last run read from a small thread pool (os.stat lets go of the GIL), while the imports and the
        registry load run. get() takes an answer that is there and stats for itself when it is not, so nothing waits and a file
        the last run did not read costs what it did. DP_STAT_THREADS=0 = off, a number = threads (default 4)."""
        n = int(os.environ.get("DP_STAT_THREADS", "4"))
        if n < 1 or not self.old:
            return
        from concurrent.futures import ThreadPoolExecutor
        keys, pre = list(self.old), self.pre

        def run(part):
            for k in part:
                try:
                    pre[k] = os.stat(k)
                except OSError:
                    pass
        self.pool = ThreadPoolExecutor(n)
        for i in range(n):
            self.pool.submit(run, keys[i::n])
        self.pool.shutdown(wait=False)

    def get(self, path, read):
        """The parsed file at path: the kept row when its size and time hold, else read(path)."""
        key = os.fspath(path)
        if not os.path.isabs(key):
            key = os.path.abspath(key)
        st = self.pre.pop(key, None)
        try:
            st = st or os.stat(key)
        except OSError:
            self.absent.add(key)
            return read(path)
        row = self.old.get(key)
        if row and row[0] == st.st_size and row[1] == st.st_mtime_ns and row[3] - st.st_mtime_ns > self.RACY_NS:
            self.rows[key], self.hit = row, self.hit + 1
            return row[2]
        val = read(path)
        self.rows[key], self.read = [st.st_size, st.st_mtime_ns, val, time.time_ns()], self.read + 1
        return val

    def trusted(self, key):
        row = self.rows.get(key)
        return bool(row) and row[3] - row[1] > self.RACY_NS

    @staticmethod
    def fp(key):
        """[size, mtime_ns] of the file now, or None: what a kept row of gen_whole compares."""
        try:
            st = os.stat(key)
        except OSError:
            return None
        return [st.st_size, st.st_mtime_ns]

    def fingerprints(self):
        """Every file read so far: its size and time (its parsed content when read within 2 s of its write), then the absent ones."""
        return [[k, r[0], r[1]] if self.trusted(k) else [k, r[2]] for k, r in sorted(self.rows.items())] + sorted(self.absent)

    def sig(self, path, meta):
        """What stands for meta (just parsed from path) in a key: [size, mtime_ns] of a file this cache trusts, else the
        parsed content itself (a file read within 2 s of its write, or one the cache never saw)."""
        key = os.fspath(path)
        key = key if os.path.isabs(key) else os.path.abspath(key)
        return [self.rows[key][0], self.rows[key][1]] if self.trusted(key) else meta

    def save(self):
        text = json.dumps(dict(sorted(self.rows.items())), separators=(",", ":"))
        try:
            if not self.file.exists() or self.file.read_text(encoding="utf-8") != text:
                self.file.write_text(text, encoding="utf-8")
        except OSError:
            pass
        return f"meta.json kept {self.hit}, read {self.read} (DP_META_CACHE)"
