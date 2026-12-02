"""A file's sha256 without opening it when its size and modified time are what they were when it was last hashed.

tx_port.judged compared every hot function's judged C with the sha256 in its results row: an open, a read and a hash per
file, about 0.2 s on a rerun that changed nothing (705 files). Now a sidecar in the results folder
(`judged_stat.json`: file name -> size, mtime_ns, sha256, time hashed) answers when size and mtime match and the file was
hashed at least 2 s after it was last written (a write the clock could not tell apart from the hashing is not trusted).
A different size or mtime hashes the file and keeps the new answer: an edited file is always seen, and a file touched
without change costs one hash. DP_STAT_HASH=0 hashes every file as before. A sidecar that cannot be read or written is
ignored.

DirStat (below) answers the size and modified time of the keep files (gen_inputs.GlueKeep, gen_gate.PassKeep) from one
os.scandir pass per folder per run instead of one os.stat per file (on Windows DirEntry.stat() comes from the listing, no
system call): about 43,000 stats, ~2 s of a 7 s Power Stone 2 rerun. DP_DIR_SCAN=0 stats every file, as before.

Nearest existing: tx_port.judged hashed each file itself; this is the lookup it now calls (no other module caches a
file's hash by size and time for the port kit).
"""
import hashlib
import json
import os
import pathlib
import stat
import time

RACY_NS = 2_000_000_000


class Cache:
    def __init__(self, folder):
        self.file = pathlib.Path(folder) / "judged_stat.json"
        self.on = os.environ.get("DP_STAT_HASH") != "0"
        self.rows, self.dirty = {}, False
        if self.on:
            try:
                self.rows = json.loads(self.file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                self.rows = {}

    def sha(self, p):
        """The sha256 hex of file p (None when it is missing)."""
        try:
            s = os.stat(p)
        except OSError:
            return None
        key = str(p)
        row = self.rows.get(key)
        if self.on and row and row[0] == s.st_size and row[1] == s.st_mtime_ns and row[3] - s.st_mtime_ns > RACY_NS:
            return row[2]
        digest = hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest()
        if self.on:
            self.rows[key] = [s.st_size, s.st_mtime_ns, digest, time.time_ns()]
            self.dirty = True
        return digest

    def save(self):
        if self.on and self.dirty:
            try:
                tmp = self.file.with_name(f"{self.file.name}.{os.getpid()}.tmp")
                tmp.write_text(json.dumps(self.rows), encoding="utf-8")
                os.replace(tmp, self.file)
            except OSError:
                pass


class DirStat:
    """(size, mtime_ns) of a file, or "d" for a folder, None if missing: the gen_inputs.state answer, taken from one scandir
    per folder per run. A name the listing lacks, or one written since (forget), is stat'ed for real; the racy-mtime rule
    stays with the keepers that compare these values (they compare exactly what os.stat would have given)."""
    scan, dirs, recorder, stats, scans, calls, secs = os.scandir, {}, None, 0, 0, 0, 0.0  # scan: os.scandir before gen_inputs patches it

    @staticmethod
    def on():
        return os.environ.get("DP_DIR_SCAN", "1") == "1"

    @classmethod
    def state(cls, p):
        t0 = time.perf_counter()
        try:
            return cls.look(p)
        finally:
            cls.secs += time.perf_counter() - t0
            cls.calls += 1

    @classmethod
    def report(cls):
        return (f"keep-file stats {cls.calls} in {cls.secs:.2f} s: {cls.scans} folder scans, {cls.stats} stats "
                f"(DP_DIR_SCAN{'' if cls.on() else '=0'})")

    @classmethod
    def look(cls, p):
        d = cls.dirs
        if cls.recorder:  # gen_inputs.Recorder: os.stat would have listed p as an input of the run
            cls.recorder.path(p)
        key = os.path.abspath(os.fspath(p))
        folder, name = os.path.split(key)
        name = os.path.normcase(name)
        if not cls.on():
            return cls.shape(os.stat, key)
        if folder not in d:
            cls.scans += 1
            try:
                with cls.scan(folder) as it:
                    d[folder] = {os.path.normcase(e.name): e for e in it}
            except OSError:
                d[folder] = {}
        e = d[folder].get(name)
        if e is None or e is False:
            cls.stats += 1
            return cls.shape(os.stat, key)
        try:
            return cls.shape(lambda _: e.stat(), key)
        except OSError:
            return None

    @staticmethod
    def shape(get, key):
        try:
            st = get(key)
        except OSError:
            return None
        return "d" if stat.S_ISDIR(st.st_mode) else [st.st_size, st.st_mtime_ns]

    @classmethod
    def forget(cls, p):
        """p was written: its listing entry may be older than the file."""
        folder, name = os.path.split(os.path.abspath(os.fspath(p)))
        if folder in cls.dirs:
            cls.dirs[folder][os.path.normcase(name)] = False
