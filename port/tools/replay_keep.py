"""replay_compare.py's kept old side (--keep-sides DIR).

The old side of a compare is the live build, the same from one go-live to the next, so its result (frames, sound hash, exit,
exit line, faults) is kept in DIR/<key>.json and only the new side runs. The key covers everything the run reads that can
change: the exe's hash, the name, size and time of every other file in the exe's folder (DLLs, packs; not CMakeFiles), the
side's environment items and arguments, the DP_ and PORT_ variables it inherits, the recording's hash, the stop point, the
disc's folder (each file's name, size and time), the frame mode and the run's bound. A side is kept only from a run that
ended by itself with every frame and the sound written and its frame count checked; never one stopped by its watchdog,
stopped early, or one that could not write.

Built-in check: every 20th compare that finds a kept side, and every one with --verify-kept, runs the old side too; the
fresh result must equal the kept one, or the kept file is deleted and the compare exits 7.

Nearest existing: port/tools/replay_compare.py runs both sides every time and compares when both end; tools/jobreg.py keeps
a whole job's result by its command, which cannot see the exe's or the disc's contents.
"""
import hashlib
import json
import os
import pathlib

SKIP_DIRS = {"CMakeFiles", "vcpkg_installed"}
SAME = ("exit", "frames", "wav", "wav_bytes", "exit_line", "faults")  # what a fresh old side must match


def blake(path):
    return hashlib.blake2b(pathlib.Path(path).read_bytes(), digest_size=12).hexdigest()


def folder_facts(folder, skip=()):
    out = []
    for root, dirs, files in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for f in sorted(files):
            p = pathlib.Path(root) / f
            if p in skip:
                continue
            st = p.stat()
            out.append([p.relative_to(folder).as_posix(), st.st_size, st.st_mtime_ns])
    return out


def key(args, exe, env_items, extra, recording, stop):
    exe = pathlib.Path(exe).resolve()
    disc = pathlib.Path(args.disc).resolve()
    facts = dict(exe=blake(exe), beside=folder_facts(exe.parent, {exe}), env=list(env_items), args=list(extra),
                 inherited=sorted([k, v] for k, v in os.environ.items() if k.upper().startswith(("DP_", "PORT_"))),
                 recording=blake(recording), stop=stop, disc=str(disc),
                 disc_files=[[p.name, p.stat().st_size, p.stat().st_mtime_ns] for p in sorted(disc.parent.iterdir()) if p.is_file()],
                 mode=("frame-hashes" + ("-v2" if getattr(args, "hash_v", 1) == 2 else "")) if args.hashes else "png", run_seconds=args.run_seconds)
    return hashlib.sha256(json.dumps(facts, sort_keys=True).encode()).hexdigest()[:24]


class Keep:
    def __init__(self, folder, verify):
        self.dir, self.verify = pathlib.Path(folder), verify
        self.dir.mkdir(parents=True, exist_ok=True)

    def load(self, k):
        p = self.dir / f"{k}.json"
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def due(self):
        """True when this compare runs the kept side again (the built-in check)."""
        count = self.dir / "uses.count"
        try:
            n = int(count.read_text()) + 1
        except (OSError, ValueError):
            n = 1
        count.write_text(str(n))
        return self.verify or n % 20 == 0

    def save(self, k, side):
        p, tmp = self.dir / f"{k}.json", self.dir / f"{k}.json.tmp"
        tmp.write_text(json.dumps(side), encoding="utf-8")
        os.replace(tmp, p)

    def check(self, k, kept, fresh):
        """The names of the fields where a fresh old side differs from the kept one; the kept file goes when any does."""
        bad = [f for f in SAME if kept.get(f) != fresh.get(f)]
        if bad:
            (self.dir / f"{k}.json").unlink(missing_ok=True)
        return bad
