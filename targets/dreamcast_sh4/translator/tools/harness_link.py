"""A judge mirror's harness and packet folders as NTFS hard links to the game's own files, not copies
(dp_judge.py --link-harness): a first mirror of a game writes no file content, and a repeat compares one stat per file.

Only harness/ADDR and packets/ADDR: the judge's path only reads them (core/check.run_check: meta.json,
oracle_summary.json, expected.txt read in Python; the runner opens vectors.txt "r", its output goes to the build
folder; traced 2026-11-29). state files and project.json stay copies: the judge rewrites them in the mirror.
A link that cannot be made (another volume, a file system without hard links) is a copy, said in one line.
Guard (a built-in check, not a test): Guard.take before linking records each source folder's tree_sig and the SHA-256
of a sample of its files; Guard.check after the run takes them again, and any change stops the run naming the files,
since a write through a link would change the game's own harness.

Nearest existing: shutil.copytree in dp_judge.mirror - it copies every byte (7.8 GB on PenPen's first mirror);
this keeps its folder walk and adds the link, the fallback and the guard.
"""
import hashlib
import os
import random
import shutil

SAMPLE = 64  # source files hashed before and after a run (plus every size and mtime)


def tree_sig(p):
    """(relative path, size, mtime) of every file under p, one os.stat each (a real stat: an NTFS directory entry of
    a hard link can show an old size and time). A mirror folder that differs from its source is stale."""
    p = str(p)
    out = []
    for root, _, files in os.walk(p):
        for n in files:
            f = os.path.join(root, n)
            st = os.stat(f)
            out.append((os.path.relpath(f, p).replace(os.sep, "/"), st.st_size, st.st_mtime_ns))
    return sorted(out)


class Linker:
    """copytree's copy_function: os.link, else shutil.copy2 from the first refusal on (said once)."""

    def __init__(self, log=print):
        self.ok, self.log, self.linked = True, log, 0

    def __call__(self, src, dst):
        if self.ok:
            try:
                os.link(src, dst)
                self.linked += 1
                return dst
            except OSError as e:
                self.ok = False
                self.log(f"dp_judge --link-harness: cannot hard-link here ({e.strerror or e}); copying instead")
        return shutil.copy2(src, dst)


def _sha(f):
    with open(f, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


class Guard:
    """The source folders a run linked from, unchanged after the run (size, mtime of every file, a hashed sample)."""

    def __init__(self):
        self.sigs, self.hashes = {}, {}

    def take(self, src, sig=None):
        self.sigs[str(src)] = tree_sig(src) if sig is None else sig

    def sample(self, rng=None):
        files = [os.path.join(s, r) for s, sig in self.sigs.items() for r, _, _ in sig]
        for f in (rng or random.Random()).sample(files, min(SAMPLE, len(files))):
            self.hashes[f] = _sha(f)

    def check(self):
        bad = [s for s, sig in self.sigs.items() if tree_sig(s) != sig]
        bad += [f for f, h in self.hashes.items() if _sha(f) != h]
        if bad:
            raise SystemExit(f"dp_judge --link-harness: a harness changed under the judge ({len(bad)}): "
                             f"{', '.join(bad[:8])}. A write went through a hard link into the game's own files.")
        return len(self.sigs), len(self.hashes)
