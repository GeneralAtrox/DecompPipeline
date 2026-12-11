"""gen_port.py's inputs: each harness meta.json parsed once a run, and the stamp of everything one run read, so build.py
can skip a run whose inputs are all unchanged.

    py -3.12 port/tools/gen_inputs.py record -- GEN_PORT_ARGS...

runs gen_port.py in this process with every file it opened or tested, every folder it listed, every environment variable
it read before setting it, every git command it ran (game_config.commit: the version in port_entry.c) and every module it
imported recorded, then writes OUT/gen_inputs.json (OUT: its --out) with each file's size and modified time, each folder's
names, each variable's value and each command's output, plus the arguments. A run that starts any other program, or fails,
leaves no stamp. build.py --gen-stamp skips gen_port.py when unchanged() holds; every 20th skip, every --run and every run
with DP_GEN_STAMP_CHECK=1 runs it anyway and confirm() stops the build if it wrote any file (the stamp is then deleted).

Nearest existing: docs/launcher_backup/launch.py gen_stamp - stamps commits (game, rows, kit) and flags, which is right for
the launcher's clean mirror and wrong for an agent's working tree, where files change without a commit; core/paths.read_json
reads and parses a file on every call (gen_port.py and tx_port.py read each harness meta.json up to five times a run).
"""
import builtins
import hashlib
import io
import json
import os
import pathlib
import re
import runpy
import stat
import subprocess
import sys

from sha_stat import DirStat

STAMP, COUNT, EVERY = "gen_inputs.json", "gen_inputs.count", 20
GEN = pathlib.Path(__file__).resolve().parent / "gen_port.py"
OWN = (STAMP, COUNT, STAMP + ".tmp")
CACHES = ("meta_cache.json",)  # gen_gate.MetaCache: rows of the meta.json files this run read, rewritten when that set
#   changes with nothing built changing (a stamp check after a re-prepare stopped a good build, 2026-12-08)
# A file named by its content whose time every use refreshes (core/paths._fsca_table: state/fsca/<16 hex>.bin, kept fresh
# for prune_unused): its time says nothing of its content, and any judge or prepare in the workspace moved it, so the stamp
# missed on every boot that judged first. It counts by its name and size. DP_STAMP_CONTENT_NAMED=0: by time too, as before.
CONTENT_NAMED = re.compile(r"[\\/]state[\\/]fsca[\\/][0-9a-f]{16}\.bin$")


def memo_json(read):
    """read (core/paths.read_json), with each meta.json parsed once and the same dict handed to every caller (all of them
    only read it); any other file, or a call with a default, is read as before."""
    seen = {}

    def f(path, default=None):
        key = str(path)
        if key in seen and default is None:
            return seen[key]
        if default is not None or not key.endswith("meta.json") or pathlib.PurePath(path).name != "meta.json":
            return read(path, default)
        if key not in seen:
            c = f.cache  # gen_gate.MetaCache once gen_port.py knows its --out (DP_META_CACHE)
            seen[key] = c.get(path, read) if c else read(path)
        return seen[key]
    f.cache = None
    return f


def state(p):
    try:
        st = os.stat(p)
    except OSError:
        return None
    if stat.S_ISDIR(st.st_mode):
        return "d"
    if CONTENT_NAMED.search(os.fspath(p)) and os.environ.get("DP_STAMP_CONTENT_NAMED", "1") == "1":
        return [st.st_size, "named by content"]
    return [st.st_size, st.st_mtime_ns]


def listing(d):
    try:
        return sorted(n for n in os.listdir(d) if n not in OWN)
    except OSError:
        return None


class Recorder:
    def __init__(self):
        self.paths, self.dirs, self.env, self.own_env, self.git, self.other = set(), set(), {}, set(), [], []
        self.saved, self.in_run = [], 0
        self.names, self.quiet, self.by_names = set(), 0, False  # files read only for their defined names (gen_whole)

    def path(self, p, into=None):
        if isinstance(p, int):
            return
        try:
            into = self.names if into is None and self.quiet else into
            (self.paths if into is None else into).add(os.path.abspath(os.fsdecode(os.fspath(p))))
        except (TypeError, ValueError):
            pass

    def patch(self, obj, name, wrap):
        old = getattr(obj, name)
        self.saved.append((obj, name, old))
        setattr(obj, name, wrap(old))

    def install(self):
        def opened(old):
            def f(p, *a, **k):
                self.path(p)
                return old(p, *a, **k)
            return f

        def listed(old):
            def f(p=".", *a, **k):
                self.path(p, self.dirs)
                return old(p, *a, **k)
            return f

        for obj, name in ((builtins, "open"), (io, "open"), (os, "open"), (os, "stat"), (os, "lstat"), (os.path, "isfile"),
                          (os.path, "isdir"), (os.path, "exists"), (os.path, "lexists"), (os.path, "islink")):
            self.patch(obj, name, opened)
        self.patch(os, "scandir", listed)
        self.patch(os, "listdir", listed)
        self.patch(os._Environ, "__getitem__", self.env_get)
        self.patch(os._Environ, "__setitem__", self.env_set)
        self.patch(os._Environ, "__delitem__", self.env_set)
        self.patch(subprocess, "run", self.run)
        self.patch(subprocess, "Popen", self.popen)
        DirStat.recorder = self

    def env_get(self, old):
        def f(env, key):
            try:
                v = old(env, key)
            except KeyError:
                v = None
                raise
            finally:
                if env is os.environ and key.upper() not in self.own_env:
                    self.env.setdefault(key.upper(), v)
            return v
        return f

    def env_set(self, old):
        def f(env, key, *a):
            if env is os.environ:
                self.own_env.add(key.upper())
            return old(env, key, *a)
        return f

    def run(self, old):
        def f(args, *a, **k):
            self.in_run += 1
            try:
                r = old(args, *a, **k)
            except BaseException:
                self.other.append(f"{args!r} raised")
                raise
            finally:
                self.in_run -= 1
            cmd = [str(x) for x in args] if isinstance(args, (list, tuple)) else None
            if cmd and pathlib.Path(cmd[0]).stem.lower() == "git" and k.get("capture_output") and k.get("text"):
                self.git.append({"cmd": cmd, "cwd": str(k.get("cwd") or os.getcwd()), "out": [r.returncode, r.stdout]})
            else:
                self.other.append(repr(args)[:200])
            return r
        return f

    def popen(self, old):
        def f(*a, **k):
            if not self.in_run:
                self.other.append(repr(a[:1])[:200])
            return old(*a, **k)
        return f

    def restore(self):
        DirStat.recorder = None
        for obj, name, old in reversed(self.saved):
            setattr(obj, name, old)
        self.saved = []

    def write(self, out, args):
        for m in list(sys.modules.values()):
            f = getattr(m, "__file__", None)
            if isinstance(f, str):
                self.path(f)
        if self.other:  # a program whose reads this cannot see: no stamp, so every build runs gen_port.py
            print(f"gen_inputs: no stamp: gen_port.py started {self.other[0]}", file=sys.stderr)
            return
        own = {os.path.abspath(out / n) for n in OWN}
        data = {"version": 1, "args": args, "cwd": os.getcwd(), "python": sys.version, "env": self.env, "git": self.git,
                "dirs": {d: listing(d) for d in sorted(self.dirs)},
                "files": {p: state(p) for p in sorted(self.paths - own)}}
        tmp = out / (STAMP + ".tmp")
        tmp.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
        os.replace(tmp, out / STAMP)


def unchanged(out, args):
    """(True, what was compared) when OUT/gen_inputs.json exists and nothing it lists has changed, else (False, the first
    difference)."""
    try:
        data = json.loads((pathlib.Path(out) / STAMP).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False, "no stamp"
    if [data.get("args"), data.get("cwd"), data.get("python")] != [args, os.getcwd(), sys.version]:
        return False, "arguments, folder or Python changed"
    for k, v in data["env"].items():
        if os.environ.get(k) != v:
            return False, f"environment {k}"
    for p, v in data["files"].items():
        if state(p) != v:
            return False, p
    for d, names in data["dirs"].items():
        if listing(d) != names:
            return False, d
    for g in data["git"]:
        try:
            r = subprocess.run(g["cmd"], cwd=g["cwd"], capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            return False, "git"
        if [r.returncode, r.stdout] != g["out"]:
            return False, " ".join(g["cmd"][:4])
    return True, f"{len(data['files'])} files and {len(data['dirs'])} folders unchanged"


def due(out, run_flag):
    """Whether this skip is checked by running gen_port.py anyway: every EVERY-th, every --run, DP_GEN_STAMP_CHECK=1."""
    f = pathlib.Path(out) / COUNT
    try:
        n = int(f.read_text(encoding="utf-8")) + 1
    except (OSError, ValueError):
        n = 1
    f.write_text(str(n % EVERY), encoding="utf-8")
    return run_flag or os.environ.get("DP_GEN_STAMP_CHECK") == "1" or n % EVERY == 0


def outputs(out):
    out = pathlib.Path(out)
    return {p.relative_to(out).as_posix(): (p.stat().st_size, p.stat().st_mtime_ns)
            for p in out.rglob("*") if p.is_file() and p.name not in OWN + CACHES}


def confirm(out, before):
    """The built-in check of a skip: gen_port.py, run anyway, must not have written a file. If it did, the stamp was wrong:
    it is deleted and the build stops, naming the file."""
    after = outputs(out)
    changed = sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))
    if changed:
        (pathlib.Path(out) / STAMP).unlink(missing_ok=True)
        raise SystemExit(f"gen_inputs: gen_port.py wrote {len(changed)} file(s) its stamp called unchanged, first "
                         f"{changed[0]}; the stamp is deleted. An input the stamp does not see: report it")


def glue(keep, tx_port, reg, readable_abi, paths, ok, platform):
    """gen_port.py's translator glue: ({addr: text}, {addr: why}, {addr that writes the store queues}), kept (GlueKeep)
    or, with keep None (DP_GLUE_KEEP=0), all built as before."""
    if keep:
        return keep.inbound(tx_port, reg, readable_abi, paths, ok, platform)
    texts, why = tx_port.inbound(reg, readable_abi, paths, ok, platform)
    return texts, why, {a for a in texts if tx_port.store_queues(ok[a].read_text(encoding="utf-8"))}


class GlueKeep:
    """The translator glue (tx_port.inbound_c, half of a one-function gen_port.py run) kept per function in
    OUT/glue_keep.json, so a run after one judged file changed builds that function's glue alone. A row is used when
    its key holds: the judged file's size and modified time (tx_port.judged has checked its sha256 against the judge's
    row), its harness meta.json, its path and the overlay prefix, under a base key of every pipeline module this run
    loaded (bytes) and the whole registry (functions and typedefs). Built-in check: one kept row in SAMPLE (a different
    set each run) is built again and must equal the row, and its tx_ADDR.c is read back and must hold the text written
    last, else the keep file is deleted and the run stops. DP_GLUE_KEEP=0 builds every glue, as before."""
    FILE, SAMPLE = "glue_keep.json", 20

    def __init__(self, out, reg):
        self.file, self.reg = pathlib.Path(out) / self.FILE, reg
        self.base, self.old, self.rows, self.kept, self.built, self.checked, self.sampled = "", {}, {}, 0, 0, 0, set()

    def load(self):
        """The base key (every pipeline module loaded by now, so after tx_port's own imports) and the last run's rows."""
        h = hashlib.sha256()
        root = str(GEN.parent.parent.parent)
        for f in sorted({m.__file__ for m in list(sys.modules.values())
                         if isinstance(getattr(m, "__file__", None), str) and m.__file__.startswith(root)}):
            h.update(f.encode() + pathlib.Path(f).read_bytes())
        h.update(json.dumps([self.reg.functions, sorted(self.reg.typedefs.items())], sort_keys=True, default=str).encode())
        self.base = h.hexdigest()
        try:
            data = json.loads(self.file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        self.old = data.get("rows", {}) if data.get("base") == self.base else {}

    @staticmethod
    def on():
        return os.environ.get("DP_GLUE_KEEP", "1") == "1"

    def inbound(self, tx_port, reg, readable_abi, paths, ok, platform, prefix=""):
        """tx_port.inbound's ({addr: text}, {addr: why}), plus {addr: writes the store queues}; misses built by it."""
        self.load()
        keys, miss, sample = {}, {}, {}
        salt = os.urandom(4).hex()
        for a, src in sorted(ok.items()):
            if a in platform:
                continue
            mp = paths.HARNESS / a / "meta.json"
            meta = paths.read_json(mp)
            cache = getattr(paths.read_json, "cache", None)
            if cache is not None:  # DP_META_CACHE: the file's size and time stand for its content, no re-serialising
                meta = cache.sig(mp, meta)
            unproven = None if prefix else tx_port.tx_unproven.CHOSEN.get(a)  # its glue's first-call line
            keys[a] = hashlib.sha256(json.dumps([a, prefix, src.as_posix(), DirStat.state(src), meta, unproven],
                                                sort_keys=True, default=str).encode()).hexdigest()
            row = self.old.get(a)
            if row and row[0] == keys[a]:
                self.rows[a] = row
                if int(hashlib.sha256((salt + a).encode()).hexdigest()[:8], 16) % self.SAMPLE == 0:
                    sample[a] = src
            else:
                miss[a] = src
        for part in (miss, sample):
            texts, why = tx_port.inbound(reg, readable_abi, paths, part, platform, prefix)
            for a, src in part.items():
                t = texts.get(a)
                row = [keys[a], t, why.get(a), bool(t) and tx_port.store_queues(src.read_text(encoding="utf-8"))]
                if part is sample and row[1:] != self.rows[a][1:4]:
                    self.fail(a, "a fresh build")
                if part is miss:
                    self.rows[a] = row
        self.sampled, self.rows = set(sample), dict(sorted(self.rows.items()))  # tx_port.inbound's order
        self.kept, self.built, self.checked = len(self.rows) - len(miss), len(miss), len(sample)
        texts = {a: r[1] for a, r in self.rows.items() if r[1] is not None}
        return texts, {a: r[2] for a, r in self.rows.items() if r[2] is not None}, {a for a, r in self.rows.items() if r[3]}

    def writer(self, write_if_changed):
        """write_if_changed for tx/tx_ADDR.c: a file whose size and time are those recorded after the last write of
        the same text (SHA-256) is not read back; any other is compared and written as before. A sampled row's file
        is always read back and must hold its text."""
        def f(path, text):
            a, sha = path.stem[3:], hashlib.sha256(text.encode()).hexdigest()
            row = self.rows.get(a)
            if row and len(row) > 4 and row[4] == [sha, DirStat.state(path)]:
                if a in self.sampled and path.read_text(encoding="utf-8") != text:
                    self.fail(a, f"{path.name} on disk")
                return
            write_if_changed(path, text)
            if row:
                del row[4:]
                row.append([sha, DirStat.state(path)])
        return f

    def fail(self, a, what):
        self.file.unlink(missing_ok=True)
        raise SystemExit(f"gen_inputs: kept translator glue of {a} differs from {what}; {self.FILE} is deleted. "
                         "An input its key does not see: report it")

    def save(self):
        text = json.dumps({"base": self.base, "rows": self.rows}, separators=(",", ":"), sort_keys=True)
        if not self.file.exists() or self.file.read_text(encoding="utf-8") != text:
            self.file.write_text(text, encoding="utf-8")
        return f"translator glue kept {self.kept}, built {self.built}, rebuilt to check {self.checked} (DP_GLUE_KEEP)"


def main(argv):
    if argv[:2] != ["record", "--"] or "--out" not in argv:
        raise SystemExit("usage: gen_inputs.py record -- GEN_PORT_ARGS... (with --out DIR)")
    args = argv[2:]
    out = pathlib.Path(args[args.index("--out") + 1])
    (out / STAMP).unlink(missing_ok=True)  # a run that fails leaves none
    rec = Recorder()
    rec.install()
    sys.argv = [str(GEN)] + args
    try:
        runpy.run_path(str(GEN), run_name="__main__")
    finally:
        rec.restore()
    rec.write(out, args)


if __name__ == "__main__":
    main(sys.argv[1:])
