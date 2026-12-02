"""Automap's runs of the game (automap.py): one headless, fixed-clock run of a port build with scripted presses, and what it saw.

Only the port base's own options are used, so any port built on the base takes them: --headless, --fixed-clock 1, --input
(base/input_script.c), --stop-at (base/scene_dump.c), --dump-every / --dump-frames / --dump-dir (the console's frame capture; its log
line "gfx: frame F dumped (vblank V)" pairs frames with vertical blanks), --state-save VB:1 (base/save_state_slots.c, kits from
b61ced85) with --record on, --save-dir. Each run gets its own folder with a fresh copy of the saves, so the copy it was given is never
written. A run is a replay from boot: on the fixed clock the same presses give the same frames, so a route (presses at vertical
blanks) reproduces a moment exactly, and a Dreamcast save state is that recording (runtime/dc_state.c).

Each dumped frame becomes (frame, vblank, exact hash, small picture): the exact hash says whether a press changed anything at all
(the same presses give the same bytes); the small picture (80x60 grey, Pillow) says whether two moments show the same screen, with a
tolerance, so a blinking "Press START" or a moving cursor glint is still one waiting screen. The PNGs are deleted once read.

Nearest existing: port/tools/perf.py segment - starts a build headless with the game's own arguments, but for timing one recording,
with no presses or screenshots; lockstep.py / frames.py compare against an emulator, not run against themselves.
"""
import hashlib
import itertools
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

from PIL import Image, ImageChops

DUMPED = re.compile(r"gfx: frame (\d+) dumped \(vblank (\d+)\)")
W, H = 80, 60
STILL_VB = 90  # vertical blanks of one screen (within WAIT_TOL): the screen is waiting
WAIT_TOL = 0.05  # share of the picture that may change while a screen waits (blinking text, a glint)
SAME_TOL = 0.012  # two pictures are the same screen (a menu's cursor on another line is not)
_N = itertools.count(1)
_LOCK = threading.Lock()


class Game:
    """A built port: exe, its arguments (the game's own, e.g. --disc), the saves to start every run from, a scratch folder."""

    def __init__(self, exe, args, saves, tmp, timeout=900):
        self.exe, self.args, self.saves, self.tmp, self.timeout = str(exe), list(args), saves, Path(tmp), timeout
        self.tmp.mkdir(parents=True, exist_ok=True)
        self.runs = 0
        self.seconds = 0.0
        self.keep = False  # automap.py --keep-runs: every run's folder stays, to see what a run did

    def run(self, presses, stop, frames=None, every=4, keep=None, state_vb=None):
        """presses [(button, vblank)]; stop: the vertical blank it ends at; frames: the frame numbers to dump (else every `every`th).
        Returns {rc, series [(frame, vblank, hash, picture)], png {frame: path of a kept PNG} for `keep`, state, seconds}."""
        with _LOCK:
            r = self.tmp / ("r%05d" % next(_N))
            self.runs += 1
        shutil.rmtree(r, ignore_errors=True)
        (r / "dumps").mkdir(parents=True)
        if self.saves and Path(self.saves).is_dir():
            shutil.copytree(self.saves, r / "saves")
        else:
            (r / "saves").mkdir()
        argv = [self.exe] + self.args + ["--headless", "--fixed-clock", "1", "--record", "on", "--seconds", "100000",
                                         "--log", str(r / "run.log"), "--save-dir", str(r / "saves"), "--dump-dir", str(r / "dumps"),
                                         "--stop-at", str(stop)]
        if presses:
            argv += ["--input", ",".join("%s@%s" % (b, vb) for b, vb in presses)]
        argv += ["--dump-frames", ",".join(str(f) for f in frames)] if frames else ["--dump-every", str(every)]
        if state_vb:
            argv += ["--state-save", "%d:1" % state_vb]
        t0 = time.time()
        p = subprocess.Popen(argv, cwd=str(r), env=dict(os.environ, TEMP=str(r), TMP=str(r)), stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=0x08000000 | 0x00004000)
        try:
            rc = p.wait(self.timeout)
        except subprocess.TimeoutExpired:
            subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True, timeout=60)  # this run's tree, by its PID
            p.wait(60)
            rc = "timeout"
        out = {"rc": rc, "seconds": round(time.time() - t0, 1), "dir": r, "png": {}}
        self.seconds += out["seconds"]
        log = (r / "run.log").read_text(encoding="utf-8", errors="replace") if (r / "run.log").is_file() else ""
        out["log_tail"] = log.splitlines()[-3:]
        series = []
        for f, v in sorted({int(f): int(v) for f, v in DUMPED.findall(log)}.items()):
            png = r / "dumps" / ("frame_%06d.png" % f)
            if not png.is_file():
                continue
            data = png.read_bytes()
            series.append((f, v, hashlib.sha1(data).hexdigest()[:16], picture(png)))
            if keep is not None and f in keep:
                out["png"][f] = png
            elif not self.keep:
                png.unlink()
        out["series"] = series
        out["state"] = find_state(r) if state_vb else None
        return out

    def clean(self, res):
        if not self.keep:
            shutil.rmtree(res["dir"], ignore_errors=True)


def picture(png):
    with Image.open(png) as im:
        return im.convert("L").resize((W, H), Image.BILINEAR).tobytes()


def changed(a, b):
    """The share of two small pictures that differs (0..1)."""
    d = ImageChops.difference(Image.frombytes("L", (W, H), a), Image.frombytes("L", (W, H), b))
    return d.point(lambda v: 255 if v > 24 else 0).histogram()[255] / (W * H)


def same(a, b, tol=SAME_TOL):
    return changed(a, b) <= tol


def find_state(run_dir):
    """The state a --state-save wrote (no --data-directory: <cwd>\\states\\slot1.state), or None (a build without save states)."""
    p = Path(run_dir) / "states" / "slot1.state"
    return p if p.is_file() else None


def settle(series, after):
    """Where the screen waits after vertical blank `after`: (kind, point, pictures).
    still: the picture stays within WAIT_TOL of one picture for STILL_VB vertical blanks; the point is the end of that stretch, and
    pictures holds the distinct pictures seen in it (a blink's two). moving: it never does before the series ends."""
    pts = [p for p in series if p[1] > after]
    for i, p in enumerate(pts):
        j = i
        while j + 1 < len(pts) and changed(p[3], pts[j + 1][3]) <= WAIT_TOL:
            j += 1
            if pts[j][1] - p[1] >= STILL_VB:
                reps = []
                for q in pts[i:j + 1]:
                    if not any(same(q[3], r) for r in reps):
                        reps.append(q[3])
                return "still", pts[j], reps[:4]
    return "moving", None, []


def after(series, vb):
    """The exact picture hashes after vertical blank vb (what a press at vb could change)."""
    return [p[2] for p in series if p[1] > vb]


def point_at(series, vb):
    """The first sample at or after vertical blank vb, else the last one."""
    return next((p for p in series if p[1] >= vb), series[-1] if series else None)
