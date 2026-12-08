"""A half-built compiled script bundle is removed before Ghidra starts, so Ghidra builds it again.

Ghidra compiles each script folder into one OSGi bundle in its user settings folder:
<settings>/osgi/compiled-bundles/<hash>, the hash being Java's String.hashCode of the script folder's absolute path, in
hex (GhidraSourceBundle). A build that was cut short (its JVM killed at a bound, or ended by an exception while it
activated the bundle) leaves that folder without META-INF, and Ghidra then reuses it as it is: every later run on the
same script folder fails with "Failed to get OSGi bundle containing script", whatever the scripts say. laptop2,
2026-12-05: three such folders in the cache; one made every prepare of a workspace fail until its script folder
changed.

guard(cfg, folders), called by first_build before each Ghidra start: for each of OUR
script folders, the one bundle folder its own path hashes to, in the settings folder of the Ghidra in use, is deleted
when it has files or is empty, has no META-INF, and nothing in it changed in the last QUIET_S seconds (a build going
on now, by another process on the same scripts, is left alone). One line on stderr says so. Never by pattern: another
script folder's bundle is never looked at. A failure here never stops a run: Ghidra then says what it always said.

first_build(cfg, folders), before each Ghidra start (core/ghidra._headless, core/ghidra_server.run): while one of the
folders' bundles is not built yet, Ghidra starts on them go one at a time on this machine, threads and processes
alike (one lock file beside the compiled bundles). Two JVMs that both find a bundle unbuilt both compile it into the
same folder, each wiping it first: laptop2, 2026-12-05, prepare_list with 3 and 4 slots and no --serve on a fresh
workspace, the master's own Ghidra (slot 0) and the first slot server started together; one ended "Failed to get
OSGi bundle containing script", the other in BundleHost.activateAll. The server-only gate (ghidra_server._warm_gate)
saw neither the master's Ghidra nor another process. The turn is given back as soon as every one of those bundles
has its manifest (Ghidra writes it last), or when its Ghidra ends; a start that could not have a turn in WAIT_S
seconds says so and goes on. Callers take it holding their machine-wide token or lease, never the other way round.

Nearest existing: core/ghidra_server._warm_gate - it stops this process's servers building one bundle at once; it
cannot repair a bundle a killed build left behind.
"""
import contextlib
import os
import pathlib
import shutil
import sys
import threading
import time

from . import filelock

QUIET_S = 120
WAIT_S, SETTLE_S = 600, 1.0
_TURN = threading.Lock()  # this process's threads, one first build at a time


def java_hash(text):
    """Java's String.hashCode of text, as Integer.toHexString prints it."""
    h = 0
    raw = text.encode("utf-16-be")
    for i in range(0, len(raw), 2):
        h = (31 * h + (raw[i] << 8 | raw[i + 1])) & 0xFFFFFFFF
    return f"{h:x}"


def settings_dir(ghidra_home):
    """The user settings folder of the Ghidra at ghidra_home (Ghidra/application.properties: its version and
    release name), or None when it cannot be told."""
    props = {}
    try:
        text = (pathlib.Path(ghidra_home) / "Ghidra" / "application.properties").read_text(encoding="utf-8")
    except OSError:
        return None
    for ln in text.splitlines():
        k, sep, v = ln.partition("=")
        if sep:
            props[k.strip()] = v.strip()
    version, release = props.get("application.version"), props.get("application.release.name")
    if not version or not release:
        return None
    if os.name == "nt":
        base = os.environ.get("APPDATA")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return pathlib.Path(base) / "ghidra" / f"ghidra_{version}_{release}" if base else None


def bundle_dir(ghidra_home, folder):
    """Where Ghidra keeps folder's compiled bundle, or None."""
    top = settings_dir(ghidra_home)
    return top / "osgi" / "compiled-bundles" / java_hash(str(pathlib.Path(folder).absolute())) if top else None


def guard(cfg, folders, now=None):
    """Delete each of folders' compiled bundle that a cut-short build left (module docstring). Returns those removed."""
    out = []
    try:
        home = (cfg or {}).get("ghidra_home")
        for folder in folders if home else ():
            b = bundle_dir(home, folder)
            if b is None or not b.is_dir() or (b / "META-INF").exists():
                continue
            newest = max([p.stat().st_mtime for p in b.rglob("*")] + [b.stat().st_mtime])
            if (time.time() if now is None else now) - newest < QUIET_S:
                continue
            shutil.rmtree(b)
            out.append(b)
            print(f"ghidra_bundle: removed the half-built script bundle {b} (no META-INF; the bundle of {folder}): "
                  "Ghidra builds it again", file=sys.stderr, flush=True)
    except OSError as e:
        print(f"ghidra_bundle: could not check the compiled script bundles ({e}); going on", file=sys.stderr, flush=True)
    return out


def _built(b):
    return (b / "META-INF" / "MANIFEST.MF").is_file()


class Turn:
    """What first_build returns. done(): the turn is given back; from any thread, any number of times."""

    def __init__(self, fd=None, dirs=()):
        self.fd, self.dirs, self.end, self.lock = fd, dirs, threading.Event(), threading.Lock()
        if fd is not None:
            threading.Thread(target=self._watch, daemon=True, name="ghidra-bundle-turn").start()

    def _watch(self):
        while not self.end.wait(0.5):
            if all(_built(b) for b in self.dirs):
                self.end.wait(SETTLE_S)
                break
        self.done()

    def done(self):
        with self.lock:
            fd, self.fd = self.fd, None
        self.end.set()
        if fd is not None:
            with contextlib.suppress(OSError):
                filelock._unlock(fd)
            os.close(fd)
            _TURN.release()


def first_build(cfg, folders):
    """A Turn for one Ghidra start on folders (module docstring): held when a bundle of theirs is still to build."""
    guard(cfg, folders)
    home, t0, fd, mine = (cfg or {}).get("ghidra_home"), time.monotonic(), None, False
    try:
        dirs = [bundle_dir(home, f) for f in folders if home and any(pathlib.Path(f).glob("*.java"))]
        dirs = [b for b in dirs if b is not None]
        if all(_built(b) for b in dirs):
            return Turn()
        lock = dirs[0].parents[1] / "dp-first-build.lock"
        lock.parent.mkdir(parents=True, exist_ok=True)
        mine = _TURN.acquire(timeout=WAIT_S)
        fd = os.open(lock, os.O_RDWR | os.O_CREAT, 0o666) if mine else None
        while mine and not filelock._try_lock(fd) and time.monotonic() - t0 < WAIT_S:
            time.sleep(0.2)
        waited = time.monotonic() - t0
        if mine and waited < WAIT_S:
            if waited >= 5:
                print(f"ghidra_bundle: waited {waited:.0f} s for another Ghidra's first build of the script bundles",
                      file=sys.stderr, flush=True)
            turn, fd, mine = Turn(fd, dirs), None, False
            return turn
        print(f"ghidra_bundle: no turn to build the script bundles of {folders[0]} in {waited:.0f} s (another Ghidra "
              f"start holds {lock}); going on without it", file=sys.stderr, flush=True)
    except OSError as e:
        print(f"ghidra_bundle: could not take a turn to build the script bundles ({e}); going on", file=sys.stderr,
              flush=True)
    finally:
        if fd is not None:
            os.close(fd)
        if mine:
            _TURN.release()
    return Turn()


# --- the slot servers' start gate (moved from core/ghidra_server, which is at its size cap) ---
_warm, _warm_locks, _warm_lock = set(), {}, threading.Lock()  # scripts folders (with their files' stats) a server of this process started on


def warm_gate(s, key):
    """ghidra_serve "warm_first" (config.json: on; off when the key is absent): until one server on these scripts
    (folder, files as ghidra_server.key_of has them) is ready, servers start one at a time, so N JVMs never compile the same new OSGi bundle into Ghidra's shared
    compiled-bundles folder at once. Measured 2026-11-29 on laptop2 at 8 slots: 3 of 5 runs stopped at start with
    ClassFormatError ("Truncated class file", "Incompatible magic value 0 in class file TcOut"), each JVM writing and
    reading the same class files; with it on, 9 of 9 such runs started, harnesses 58 of 58 equal, wall unchanged.
    Returns [lock, wkey] held by this caller, or None (off, or already started)."""
    wkey = key[1:3]
    if not s.get("warm_first") or wkey in _warm:
        return None
    with _warm_lock:
        lk = _warm_locks.setdefault(wkey, threading.Lock())
    lk.acquire()
    if wkey in _warm:  # another server became ready while this one waited
        lk.release()
        return None
    return [lk, wkey]


def open_gate(gate, ready, turn=None):
    if turn:  # core/ghidra_bundle.first_build's turn: the bundles are built, or this start is over
        turn.done()
    if gate:
        lk, wkey = gate.pop(0), gate.pop(0)
        if ready:
            _warm.add(wkey)
        lk.release()
