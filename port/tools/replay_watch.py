"""replay_compare.py --stop-early: watch both sides' frames.txt as they grow and stop both runs at the first differing frame.

The kit writes one frames.txt line per dumped frame and flushes it as written (gfx_capture.c dump_hash, since 9bc8d387), so
a line a reader sees is whole and the frames arrive in order. The watcher reads both files (or a kept old side's frames
against the new file) every half second, compares the frames both have, and on the first difference stops both children
by their own PIDs and their trees (replay_compare.kill_tree), never by image name. An exe that buffers frames.txt (built
before 9bc8d387) is only seen at its end: the compare then runs to the end as without the switch, with the same verdict.

Built-in check (first_check): after a stopped compare, the first difference the row reports must be the smallest frame
index where the two sides differ among the frames both wrote, read again from the files once both runs have ended.

Nearest existing: replay_keep.py keeps a whole old side between compares (its first version held a watcher like this one,
taken out in b67baf28 while the kit still buffered frames.txt); replay_compare.run_side only waits for its own child.
"""
import threading


class Watch:
    def __init__(self, read, old_file, new_file, kill, kept_frames=None):
        self.read, self.files, self.kill, self.kept = read, (old_file, new_file), kill, kept_frames
        self.stop, self.done = threading.Event(), threading.Event()
        self.first, self.children, self.lock, self.told = [], [], threading.Lock(), set()
        self.thread = threading.Thread(target=self.loop, daemon=True)

    def started(self, child):
        """A side's child, as run_side starts it: stopped at once if the watcher has already stopped the compare."""
        with self.lock:
            self.children.append(child)
            if self.stop.is_set():
                self.kill(child)

    def get(self, path):
        """A side's frames so far; a file that is there but cannot be read is said once (the compare then runs to the end)."""
        try:
            open(path, "rb").close()
        except FileNotFoundError:
            return {}
        except OSError as e:
            if path not in self.told:
                self.told.add(path)
                print(f"stop-early: cannot read {path} while the game writes it ({e.strerror}): this compare runs to the end",
                      flush=True)
            return {}
        return self.read(path)

    def loop(self):
        while not self.done.wait(0.5):
            a = self.kept if self.kept is not None else self.get(self.files[0])
            b = self.get(self.files[1])
            bad = sorted(n for n in a.keys() & b.keys() if a[n] != b[n])
            if bad:
                with self.lock:
                    self.first = bad[:3]
                    self.stop.set()
                    for c in self.children:
                        if c.poll() is None:
                            self.kill(c)
                return


def first_check(watch, fa, fb):
    """None, or why a stopped compare's first difference is not the smallest differing frame both sides wrote."""
    differ = sorted(n for n in fa.keys() & fb.keys() if fa[n] != fb[n])
    if not differ:
        return "stopped early but the finished files hold no differing frame"
    if not watch.first or differ[0] != watch.first[0]:
        return f"stopped at {watch.first[:1]} but the smallest differing frame both wrote is {differ[0]}"
    return None
