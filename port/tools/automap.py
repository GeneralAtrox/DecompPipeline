"""Automap: one unattended, headless run that maps a port's front end. From boot it finds each screen and menu, presses every
choice there, keeps a save state and the route (presses at vertical blanks) that reached each screen, and one screenshot per
unique moment, until the player is in control. Nothing opens a window and nothing reads real input.

  py -3.12 port/tools/automap.py --pkg build.zip --work DIR --out DIR [--jobs 6 --budget 2400 ...] -- --disc GAME.cue [game args]
  py -3.12 port/tools/automap.py --exe port.exe --saves DIR --out DIR ... -- --disc GAME.cue

How it decides (automap_run.py runs the game and compares pictures): a screen is "waiting" when its picture holds (within a small
tolerance, so blinking text still counts) for 90 vertical blanks. There it presses each button in turn, and no button, each a replay
from boot with the same presses before: a press whose frames are byte for byte those of no press did nothing; a press that shows a
screen already found is a link to it, not explored again. A screen that keeps changing is a logo, a movie, a demo or a loading
screen: it tries every button to skip it, and waits on. A screen that keeps changing where two directions each move over a quarter of
the picture, differently, is where the player is in control: it is kept, and not explored past. The game's saves are copied in for
every run (each run writes its own copy), and the copy it was given is checked unchanged at the end. The map grows each run: a later
run on the same build continues where it stopped.

Out: map.json (every screen: route, kind, its choices), shots/nNNN.png, states/nNNN.state (the port's save state there; kits before
b61ced85 have none, so states/nNNN.route.txt holds the presses that replay it from boot, as a Dreamcast state does), routes.txt (each
screen's --input and --stop-at), and summary.txt (the lines printed at the end). Needs Pillow.

Nearest existing: tools/AutoOnboard boot stage and tools/launcher_check.ps1 - they boot a build headless for seconds and read its
log; they press nothing. Games' own key-route scripts (a keys script in a game's .work) press a fixed route for one game.
"""
import argparse
import hashlib
import json
import math
import os
import shutil
import sys
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import automap_run as ar  # noqa: E402

BUTTONS = ["START", "A", "B", "X", "Y", "UP", "DOWN", "LEFT", "RIGHT"]
DIRS = {"UP", "DOWN", "LEFT", "RIGHT"}
STICK_TOL = 0.1  # share of the picture a held stick must change for the player to be steering
SKIP = 120  # vertical blanks into a moving screen before trying to skip it
NOTHING = "-"  # the probe with no press
SAMPLES = 240  # frames dumped per probe (--dump-frames takes 256)


def tree_hash(d):
    h = hashlib.sha256()
    for p in sorted(Path(d).rglob("*")) if d and Path(d).is_dir() else []:
        if p.is_file():
            h.update(str(p.relative_to(d)).encode() + b"\0" + p.read_bytes())
    return h.hexdigest()[:16]


def unpack(pkg, work):
    """The package (exe, dlls, shaders, saves/, automap.json) into work\\build, once per package; returns (exe, saves dir)."""
    stamp = hashlib.sha256(Path(pkg).read_bytes()).hexdigest()[:16]
    b = Path(work) / "build"
    if not ((b / "stamp.txt").is_file() and (b / "stamp.txt").read_text().strip() == stamp):
        shutil.rmtree(b, ignore_errors=True)
        with zipfile.ZipFile(pkg) as z:
            z.extractall(b)
        (b / "stamp.txt").write_text(stamp)
    man = json.loads((b / "automap.json").read_text(encoding="utf-8")) if (b / "automap.json").is_file() else {}
    return b / man.get("exe", "port.exe"), b / "saves"


class Map:
    def __init__(self, out, a):
        self.out, self.a = Path(out), a
        self.file = self.out / "map.json"
        self.d = json.loads(self.file.read_text(encoding="utf-8")) if self.file.is_file() else {"nodes": [], "runs": 0, "seconds": 0, "rounds": 0}
        self.d["rounds"] = self.d.get("rounds", 0) + 1
        self.seen = [(bytes.fromhex(p), n["id"]) for n in self.d["nodes"] if n["status"] not in ("same", "broken") for p in n.get("pics", [])]
        for sub in ("shots", "states"):
            (self.out / sub).mkdir(parents=True, exist_ok=True)

    @property
    def nodes(self):
        return self.d["nodes"]

    def add(self, parent, via, route, arrive, kind, point, pics, fpv, waits=0):
        n = {"id": len(self.nodes), "parent": parent, "via": via, "depth": (self.nodes[parent]["depth"] + 1) if parent is not None else 0,
             "route": route, "arrive": arrive, "kind": kind, "point": list(point[:3]) if point else None, "fpv": fpv, "waits": waits,
             "status": "open", "choices": {}, "shot": "", "state": "", "pics": [p.hex() for p in pics]}
        hit = next((i for p in pics for q, i in self.seen if ar.same(p, q)), None)
        if hit is not None:
            n.update(status="same", same_as=hit, pics=[])
        elif not point:
            n["status"] = "broken"
        else:
            self.seen += [(p, n["id"]) for p in pics]
        self.nodes.append(n)
        return n

    def save(self):
        self.d.update(game=self.a.name, built=self.a.build)
        tmp = self.file.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.d, indent=1), encoding="utf-8")
        os.replace(tmp, self.file)


def node_of(m, parent, via, route, arrive, series, waits=0, skip=SKIP):
    """A new screen from the series of the run that reached it (pressing at `arrive`). A screen that keeps moving is tried `skip`
    vertical blanks in (a wait jumps near the end of what was watched, so a long movie takes a few steps, not dozens)."""
    kind, pt, pics = ar.settle(series, arrive)
    if kind == "moving":
        pt = ar.point_at([p for p in series if p[1] > arrive], arrive + skip)
        pics = [pt[3]] if pt else []
    fpv = (series[-1][0] - series[0][0]) / max(1, series[-1][1] - series[0][1]) if len(series) > 1 else 1.0
    return m.add(parent, via, route, arrive, kind, pt, pics, round(fpv, 3), waits)


def presses_text(route):
    return ",".join("%s@%d" % (b, vb) for b, vb in route)


def in_control(S, base, differ):
    """The player steers: two directions each change over a quarter of the picture a second later, differently, and keep moving.
    A movie that any button skips gives every direction the same pictures; a menu over a moving background changes only its cursor."""
    ref = ar.point_at(base, S + 60)
    if not ref or ref[1] <= S:
        return False
    moves = []
    for b in [b for b in differ if b in DIRS]:
        p = ar.point_at(differ[b], S + 60)
        if p and ar.settle(differ[b], S)[0] == "moving" and ar.changed(p[3], ref[3]) > 0.25 and not any(ar.same(p[3], q) for q in moves):
            moves.append(p[3])
    return len(moves) >= 2


def stick_control(n, S, base, differ, game, pool, a):
    """A game steered with the analog stick (a plane on its runway): the D-pad changes nothing, at least two other
    buttons do, and holding the left stick left or right for a second turns the view, each its own way. Two extra runs, only on such
    screens; a menu moves with the D-pad, and a movie that any button skips gives both sides the same picture."""
    if any(b in DIRS for b in differ) or len([b for b in differ if b != "START"]) < 2:
        return False
    ref = ar.point_at(base, S + 60)
    if not ref or ref[1] <= S:
        return False
    jobs = {s: pool.submit(game.run, n["route"] + [[s, "%d+60" % S]], S + 90, None, 4) for s in ("LSLEFT", "LSRIGHT")}
    pics = []
    for s, f in jobs.items():
        r = f.result()
        game.clean(r)
        p = ar.point_at(r["series"], S + 60) if r["series"] else None
        if not p or ar.changed(p[3], ref[3]) <= STICK_TOL or any(ar.same(p[3], q) for q in pics):
            return False
        pics.append(p[3])
    return True


def expand(m, n, game, a, pool):
    """Every button (and no press) at the screen's waiting point; the screenshot and save state come from the no-press run."""
    F, S = n["point"][0], n["point"][1]
    span = a.watch * max(n["fpv"], 0.05)
    step = max(1, math.ceil(span / SAMPLES))
    frames = [F + k * step for k in range(int(span / step) + 1)]
    jobs = {b: pool.submit(game.run, n["route"] + ([] if b == NOTHING else [[b, S]]), S + a.watch, frames,
                           keep={F} if b == NOTHING else None, state_vb=S if (b == NOTHING and m.d.get("states")) else None)
            for b in [NOTHING] + a.buttons}
    res = {b: f.result() for b, f in jobs.items()}
    nr = res[NOTHING]
    if nr["png"].get(F):
        n["shot"] = "shots/n%03d.png" % n["id"]
        shutil.copyfile(nr["png"][F], m.out / n["shot"])
    if nr.get("state"):
        n["state"] = "states/n%03d.state" % n["id"]
        shutil.copyfile(nr["state"], m.out / n["state"])
    else:  # a build from before save states (kit b61ced85, 2026-11-18): the route replays the screen exactly from boot
        n["state"] = "states/n%03d.route.txt" % n["id"]
        (m.out / n["state"]).write_text("--input %s --stop-at %d\n" % (presses_text(n["route"]) or '""', S), encoding="utf-8")
    for r in res.values():
        game.clean(r)  # the series are in memory; the run folders go now
    base = nr["series"]
    if not base:
        n.update(status="broken", why="the run with no press drew nothing: " + " / ".join(nr["log_tail"]))
        return
    after = ar.after(base, S)
    differ = {b: res[b]["series"] for b in a.buttons if res[b]["series"] and ar.after(res[b]["series"], S) != after}
    if (n["kind"] == "moving" and in_control(S, base, differ)) or stick_control(n, S, base, differ, game, pool, a):
        n.update(kind="control", status="control")
        return
    for b, ser in differ.items():
        c = node_of(m, n["id"], b, n["route"] + [[b, S]], S, ser)
        n["choices"][b] = c["id"] if c["status"] != "same" else c["same_as"]
    pics = [bytes.fromhex(p) for p in n["pics"]]
    moved_on = n["kind"] == "moving" or any(not any(ar.changed(p[3], q) <= ar.WAIT_TOL for q in pics) for p in base if p[1] > S)
    if moved_on and n["waits"] < a.max_waits:  # the screen changes by itself: wait on (a logo, a movie, a loading screen, a demo)
        c = node_of(m, n["id"], "wait", n["route"], S, base, n["waits"] + 1, a.watch - 60)
        n["choices"]["wait"] = c["id"] if c["status"] != "same" else c["same_as"]
    n["status"] = "done"


def route_words(m, n):
    out = []
    while n["parent"] is not None:
        out.append(n["via"])
        n = m.nodes[n["parent"]]
    return ", ".join(reversed(out)) or "start of the game"


def report(m, a, saves_ok, t0, game):
    ns = m.nodes
    real = [n for n in ns if n["status"] in ("done", "control", "open")]
    ctrl = [n for n in ns if n["status"] == "control"]
    lines = ["AUTOMAP %s (build %s), round %d" % (a.name, a.build or "?", m.d["rounds"]),
             "screens found: %d (%d waiting for a press, %d playing by themselves); presses that led to a screen already found: %d; broken: %d" % (
                 len(real), sum(n["kind"] == "still" for n in real), sum(n["kind"] == "moving" for n in real),
                 sum(n["status"] == "same" for n in ns), sum(n["status"] == "broken" for n in ns)),
             "player in control: " + ("; ".join("screen %d (%s)" % (n["id"], route_words(m, n)) for n in ctrl[:3]) if ctrl else "not reached yet"),
             "left to explore: %d screens%s" % (sum(n["status"] == "open" for n in ns), " (the time or size limit stopped it; run it again to carry on)"
                                                 if any(n["status"] == "open" for n in ns) else ""),
             "runs this round: %d in %d s (%.0f s of game runs); all rounds: %d runs" % (game.runs, time.time() - t0, game.seconds, m.d["runs"]),
             "save states: %d written by the game; %d kept as their route (the build has no --state-save)" % (
                 sum(n.get("state", "").endswith(".state") for n in ns), sum(n.get("state", "").endswith(".route.txt") for n in ns)),
             "saves given to it: %s" % ("unchanged" if saves_ok else "CHANGED (each run should write only its own copy)"),
             "out: %s" % m.out]
    (m.out / "summary.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    with open(m.out / "routes.txt", "w", encoding="utf-8") as f:
        for n in ns:
            if n.get("point") and n["status"] != "same":
                f.write("n%03d %-7s %s | --input %s --stop-at %d\n" % (n["id"], n["kind"], route_words(m, n), presses_text(n["route"]) or '""', n["point"][1]))
    print("\n".join(lines), flush=True)


def args_of(argv):
    gargs = []
    if "--" in argv:
        i = argv.index("--")
        argv, gargs = argv[:i], argv[i + 1:]
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--pkg", help="a package from the Game Monitor (gm_automap.py): exe, dlls, shaders, saves/, automap.json")
    ap.add_argument("--exe")
    ap.add_argument("--saves", help="the game's saves to start every run from (only read)")
    ap.add_argument("--work", help="where the package is unpacked and runs are made (default: --out's parent)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--name", default="the game")
    ap.add_argument("--build", default="", help="the build's hash, for the record")
    ap.add_argument("--jobs", type=int, default=6)
    ap.add_argument("--budget", type=int, default=2400, help="seconds; no new screen is explored after this")
    ap.add_argument("--max-screens", type=int, default=150)
    ap.add_argument("--max-depth", type=int, default=14)
    ap.add_argument("--max-waits", type=int, default=3, help="screens in a row reached only by waiting")
    ap.add_argument("--first", type=int, default=3600, help="vertical blanks the first run (no presses) goes")
    ap.add_argument("--watch", type=int, default=900, help="vertical blanks watched after each press")
    ap.add_argument("--run-timeout", type=int, default=600)
    ap.add_argument("--buttons", default=",".join(BUTTONS))
    ap.add_argument("--keep-runs", action="store_true", help="keep every run's folder (its log and frames)")
    ap.add_argument("--round", default="", help="ignored; makes each round's command its own job in tools/jobreg.py")
    a = ap.parse_args(argv)
    a.buttons = [b for b in a.buttons.split(",") if b]
    return a, gargs


def main(argv):
    a, gargs = args_of(argv)
    t0 = time.time()
    work = Path(a.work or Path(a.out).parent)
    exe, saves = unpack(a.pkg, work) if a.pkg else (Path(a.exe or ""), Path(a.saves) if a.saves else None)
    if not exe.is_file():
        sys.exit("AUTOMAP: no build at %s" % exe)
    before = tree_hash(saves)
    game = ar.Game(exe, gargs, saves, work / "runs", a.run_timeout)
    game.keep = a.keep_runs
    m = Map(a.out, a)
    with ThreadPoolExecutor(max(1, a.jobs)) as pool:
        if not m.nodes:  # the first run also asks for a save state, to learn whether this build can write one
            r = game.run([], a.first, every=4, state_vb=60)
            if not r["series"]:
                r = game.run([], a.first, every=4)
            if not r["series"]:
                sys.exit("AUTOMAP: the first run drew nothing (exit %s): %s" % (r["rc"], " / ".join(r["log_tail"])))
            m.d["states"] = bool(r.get("state"))
            node_of(m, None, "start", [], 0, r["series"])
            game.clean(r)
            m.save()
        while time.time() - t0 < a.budget:
            todo = sorted((n for n in m.nodes if n["status"] == "open" and n["depth"] < a.max_depth),
                          key=lambda n: (n["kind"] != "still", n["waits"], n["depth"], n["id"]))  # menus first, then logos and movies
            if not todo or sum(n["status"] != "same" for n in m.nodes) >= a.max_screens:
                break
            expand(m, todo[0], game, a, pool)
            m.save()
    m.d["runs"] = m.d.get("runs", 0) + game.runs
    m.d["seconds"] = round(m.d.get("seconds", 0) + time.time() - t0)
    m.save()
    if not a.keep_runs:
        shutil.rmtree(work / "runs", ignore_errors=True)
    report(m, a, tree_hash(saves) == before, t0, game)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
