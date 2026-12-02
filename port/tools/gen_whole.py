"""gen_port.py's whole-game outputs (game.h, fn_values, wrap defines, port_config.h, port_files.cmake, stubs, dispatch tables,
tc_call glue, gen_report.txt) kept between runs: their inputs are the whole registry and every meta.json, so a run in which
none of those moved rebuilt about 1.9 s of text it then found unchanged (Power Stone 2, 6,607 translated functions).

One row in OUT/whole_keep.json holds the key of a run's outputs and what they were. The key is one SHA-256 of exactly
what the region reads from the keepers' side: the pipeline modules and the registry's content (gen_inputs.GlueKeep.base,
plus the registry's globals), game.json, the flags, the DP_* variables, the readable file list, the translated and
left-out functions, the functions whose glue keeps r0 (the one thing the glue builder reads of a translated text), and
every harness meta.json the run had read by then (gen_gate.MetaCache's size and time per file; a file read within two
seconds of its write by its parsed content). What the keepers do not see is learned on the run that builds: that run
records every file, folder, variable and meta.json the region touched (gen_inputs.Recorder, the build.py stamp's own
recorder) and the row keeps their sizes, times and listings. A hit needs all of those to be as recorded, every output
file to have the size and time it had when written (DirStat), and the chunk and fnv file names to be the same, and then
the region does not run: its report lines come from the row. A hit is built anyway one run in SAMPLE (a different set
each run): it must write nothing and report the same lines, else OUT/whole_keep.json is deleted and the run stops.
DP_WHOLE_KEEP=0 builds everything every run, as before.

The game's own C (game.json sources, the chosen sdk modules) is read by the region only for the names it defines at column 0
(gen_port.defined_names; launch.py's gen_key.py keys the launcher's gen the same way). With DP_WHOLE_NAMES=1 (the default) a
file read only that way counts in the row by those names, not by its size and time, so a fix inside a function body keeps
the region (one statement added in a game source, MAGNUS: gen_port.py 7.9 s to 2.0 s). A file the region also
reads any other way still counts by size and time. DP_WHOLE_NAMES=0: every file by size and time, as before.
The key's DP_* variables (less NOT_INPUTS) are taken by name: reading every variable put all of them (TEMP, the
shell's own) in build.py's gen stamp, which then missed whenever any of them differed.

Nearest existing: gen_gate.PassKeep and gen_inputs.GlueKeep - per-function rows; this one row is the whole region. The
build.py gen stamp skips a run of which nothing changed, and nothing less (one meta.json moves it past the whole run).
"""
import fnmatch
import hashlib
import json
import os
import pathlib
import random

import gen_inputs
from sha_stat import DirStat
from tx_port import KEPT

FILE, SAMPLE = "whole_keep.json", 20
BY_PATTERN = (("", ("stubs_*.c", "dispatch_*.c", "txcall_*.c")), ("fnv", ("*.c",)))
SKIP_TOP = {"tx", "tx_move", "tx_edit", "tx_sq"}  # written before the region, by the per-function keepers
SKIP_FILES = {FILE, "glue_keep.json", "pass_keep.json", "meta_cache.json", "src_keep.json", "rawdecl_keep.json", *gen_inputs.OWN}


NAMES = None  # gen_port.defined_names (set by gen_port.py)
# DP_* variables that are no input of the region: the stat threads, and core/oplog's run id (DP_RUN), which build.py sets
# anew every run: in the key it made every build.py run build the region and miss build.py's own gen stamp.
NOT_INPUTS = {"DP_STAT_THREADS", "DP_RUN"}


def on():
    return os.environ.get("DP_WHOLE_KEEP", "1") == "1"


def by_names():
    return os.environ.get("DP_WHOLE_NAMES", "1") == "1" and NAMES is not None


def names_of(p):
    """The names the file defines (gen_port.defined_names), or None when it can't be read."""
    try:
        return sorted(NAMES([p]))
    except (OSError, ValueError):
        return None


def sha(*parts):
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()


def named(out):
    """The names in OUT (and OUT/fnv) the region's chunk and fnv writers own."""
    got = []
    for sub, pats in BY_PATTERN:
        try:
            names = os.listdir(os.path.join(out, sub))
        except OSError:
            names = []
        got.append(sorted(n for n in names if any(fnmatch.fnmatch(n, p) for p in pats)))
    return got


class Whole:
    def __init__(self, out, harness, glue_keep, meta_cache, reg, cfg, args, files, txs, tx_why, tx_texts, tx):
        self.out, self.meta_cache, self.written = pathlib.Path(out), meta_cache, set()
        self.harness = os.path.abspath(harness)
        kept = sorted(x for x in txs if KEPT in tx_texts[x].split("\n", 1)[0])
        env = sorted((k, os.environ[k]) for k in list(os.environ) if k.startswith("DP_") and k not in NOT_INPUTS)
        self.key = sha(glue_keep.base, reg.globals, cfg, [args.engine, args.sq_fast, args.tx, args.tx_mode, str(tx)], env,
                       str(self.out), files, sorted(txs), tx_why, kept, meta_cache.fingerprints())
        self.pre = set(meta_cache.rows)
        self.file = self.out / FILE
        try:
            self.old = json.loads(self.file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.old = {}
        self.new, self.state = None, "built"

    def track(self, write_if_changed):
        """write_if_changed that notes each path and whether it really wrote."""
        def f(path, text):
            before = self.meta_cache.fp(path)
            write_if_changed(path, text)
            self.written.add(path)
            self.changed |= before != self.meta_cache.fp(path)
        self.changed = False
        return f

    def holds(self, row):
        """Whether everything the row recorded is as it was."""
        if row.get("key") != self.key or row["names"] != named(self.out):
            return False
        for k, v in row["env"].items():
            if os.environ.get(k) != v:
                return False
        if any(gen_inputs.state(p) != v for p, v in row["files"].items()):
            return False
        if any(gen_inputs.listing(d) != v for d, v in row["dirs"].items()):
            return False
        if any(names_of(p) != v for p, v in row.get("defs", {}).items()):
            return False
        if any(self.meta_cache.fp(p) != v for p, v in row["metas"].items()):
            return False
        return all(DirStat.state(p) == v for p, v in row["outputs"].items())

    def replay(self, row):
        """Tell an enclosing gen_inputs.Recorder (the build.py stamp) what the region would have read."""
        r = DirStat.recorder
        if r:
            for p in [*row["files"], *row.get("defs", {}), *row["outputs"], *row["metas"]]:
                r.path(p)
            for d in row["dirs"]:
                r.path(d, r.dirs)
            for k in row["env"]:
                os.environ.get(k)

    def run(self, region):
        """region() -> report lines: from the row on a hit, else made (and the row replaced)."""
        row = self.old if self.old.get("key") == self.key else None
        hit = bool(row) and self.holds(row)
        sample = hit and random.randrange(SAMPLE) == 0
        if hit and not sample:
            self.replay(row)
            self.new, self.state = row, "kept"
            return row["report"]
        outer, rec = DirStat.recorder, gen_inputs.Recorder()
        rec.by_names = by_names()
        rec.install()
        try:
            report = region()
        finally:
            rec.restore()
            DirStat.recorder = outer
        if sample:
            self.state = "made again to check"
            if self.changed or report != row["report"]:
                self.file.unlink(missing_ok=True)
                raise SystemExit(f"gen_whole: kept whole-game outputs differ from a fresh run ({'wrote files' if self.changed else 'report'}); "
                                 f"{FILE} is deleted. An input its key does not see: report it")
        if rec.other:  # a program whose reads this cannot see: nothing kept
            return report
        self.new = self.learn(rec, report)
        return report

    def learn(self, rec, report):
        out, harness = str(self.out), self.harness
        files, outs = {}, {os.path.abspath(p) for p in map(os.fspath, self.written)}
        for p in rec.paths:
            if p == out or p.startswith(out + os.sep):
                rel = pathlib.PurePath(p).relative_to(out).parts
                if rel and rel[0] not in SKIP_TOP and rel[-1] not in SKIP_FILES:
                    outs.add(p)
            elif not p.startswith(harness + os.sep):
                files[p] = gen_inputs.state(p)
        dirs = {d: gen_inputs.listing(d) for d in rec.dirs if d != out and not d.startswith(out + os.sep)}
        defs = {p: names_of(p) for p in sorted(rec.names - rec.paths) if p != out and not p.startswith(out + os.sep)}
        metas = {p: self.meta_cache.fp(p) if self.meta_cache.trusted(p) else "racy" for p in self.meta_cache.rows if p not in self.pre}
        metas.update({p: None for p in self.meta_cache.absent})
        return {"key": self.key, "env": dict(rec.env),
                "files": files, "defs": defs, "dirs": dirs, "metas": metas, "outputs": {p: DirStat.state(p) for p in sorted(outs)},
                "names": named(self.out), "report": report}

    def save(self):
        if self.new is not None:
            text = json.dumps(self.new, separators=(",", ":"), sort_keys=True)
            if not self.file.exists() or self.file.read_text(encoding="utf-8") != text:
                self.file.write_text(text, encoding="utf-8")
        return f"whole-game outputs {self.state} (DP_WHOLE_KEEP)"
