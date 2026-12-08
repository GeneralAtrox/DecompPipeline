"""Game Monitor: step 7 (60 fps check): the Time it on my laptop button, and the last real verdict read from the game's own log.

Nearest existing: port/tools/perf.py segment (port/tools/perf_late.py) - that IS the timing tool: one run of the launcher's play path on the real
clock that writes the game log's `play verdict` line (--play-summary on, base/play_stats.c) and keeps its frame, tick and sample files for the
nativiser (--keep), and with --calls a fixed-clock headless pass after it counts calls (calls.txt, nativiser.py --calls). It starts the exe itself and passes the game's own arguments after `--`, where this adds the port base's --no-window
(base/present_device.c) and --stop-at (the recording's end), so no window opens. On the main laptop it runs only as MAIN_LAPTOP_OK=final-timing
(perf_late.py). tools/scorecard_runtime.py parse_summary / target_machine read the verdict and name his laptop; this file imports them.
The build is the one his Start Game.bat runs, the recording the one he picks (gm_recs.py). Nothing is typed or recorded per game.
"""
import json
import sys
import time
from pathlib import Path

import gm_onboard
import gm_recs
import gm_visible

LABEL = "Time it on my laptop"
LIMIT = 3 * 3600  # the run's own --timeout bounds the game; this bounds the whole tool
SIZE = (2560, 1600)
TOOL = gm_onboard.KIT / "port" / "tools" / "perf.py"
ENV = {"MAIN_LAPTOP_OK": "final-timing"}
SAYS = {"timing": "plays the recording on your laptop at 2560x1600 with no window and times every frame"}
AGAIN = "It times the build again on the recording you pick; the earlier timing runs are kept."
MAX_S = 3600  # at most the first hour of a recording is timed
KEPT_S = 300  # the kit's sample buffer (port/base/perf.c WORDS_MAX) holds five minutes at the 2,000 samples a second this run uses
LONG = "Warning: this is longer than 5 minutes, and the timing keeps samples for only the first 5 minutes, so samples beyond 5 minutes are not kept."


def _scorecard():
    sys.path[:0] = [str(gm_onboard.KIT / "tools")]
    import scorecard_runtime
    return scorecard_runtime


def runs_dir(game):
    return Path(game["dir"]) / ".work" / "timing" / "gm"


def eligibility(game, disc=None):
    """(ok, plain reason, job, details). On when the game has the build he plays and at least one recording."""
    if not game.get("dir"):
        return False, "This game has no folder on the main laptop yet.", "find", ""
    b = gm_recs.build(game)
    if not b["ok"]:
        return False, b["why"], None, "Read from %s." % (b.get("bat") or "the game's folder")
    if not gm_recs.recordings(game):
        return (False, "This game has no recording yet. Play it with recording on, then come back.", None,
                gm_recs.KEEP_HOW + " Looked in: " + "; ".join(str(f) for f, _ in gm_recs.folders(game, b)) + ".")
    return True, "", None, ""


def picks(game, disc=None):
    ok, why = eligibility(game)[:2]
    return [{"m": "Main laptop", "ok": ok, "why": why}]


def command(game, machine, remote_project=None, rec=None, again=False):
    """(argv, shown). rec: the recording he picked (a path from gm_recs.recordings), else the newest. again: --again, measure even if the verdict is kept."""
    if machine != "Main laptop":
        raise ValueError("The 60 fps verdict counts only on your laptop.")
    b, r = gm_recs.build(game), gm_recs.pick(game, rec)
    if not b["ok"]:
        raise ValueError(b["why"])
    if not r:
        raise ValueError("This game has no recording yet.")
    rate = gm_recs.rate(game, b)
    stop = min(r["blanks"], rate * MAX_S)
    secs = int(stop / rate * 1.5) + 300
    out = runs_dir(game) / time.strftime("%Y%m%d-%H%M%S")
    argv = [sys.executable, str(TOOL), "segment", "--name", game["name"], "--a", b["dir"], "--exe", b["name"], "--out", str(out),
            "--replay", r["path"], "--from", "0", "--size", "%dx%d" % SIZE, "--timeout", str(secs), "--keep", "--calls"] + (["--again"] if again else []) + ["--"]
    argv += gm_recs.game_args(b, out / "data") + ["--no-window", "--stop-at", str(stop)]
    shown = "MAIN_LAPTOP_OK=final-timing py -3.12 " + " ".join('"%s"' % a if " " in a else a for a in argv[1:])
    return argv, shown


def env_for(game):
    """The run's environment: the final-timing mark, the .bat's own variables (Xbox 360: XB_GAME_DIR), and its save folder moved aside."""
    b = gm_recs.build(game)
    e = dict(ENV, **(b.get("env") or {}))
    if "XB_SAVE_DIR" in e:
        e["XB_SAVE_DIR"] = str(runs_dir(game) / "save")
    return e


def finished_runs(game):
    """Timing runs that ended with their files kept, newest first: [Path]. A run folder holds segment.json (exit 0) and run.log."""
    d = runs_dir(game)
    out = []
    for f in sorted(d.glob("*/segment.json"), reverse=True) if d.is_dir() else []:
        try:
            if json.loads(f.read_text(encoding="utf-8")).get("exit") == 0 and (f.parent / "run.log").is_file():
                out.append(f.parent)
        except (OSError, ValueError):
            continue
    return out


def kept_stub(game):
    """The newest press that showed a kept verdict (perf_kept.py wrote its segment.json: kept_from, kept_at), when no real run is newer: else None."""
    d = runs_dir(game)
    for f in sorted(d.glob("*/segment.json"), reverse=True) if d.is_dir() else []:
        try:
            seg = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if seg.get("kept_from"):
            return dict(seg, folder=str(f.parent), pressed=f.stat().st_mtime) if (Path(seg["kept_from"]) / "run.log").is_file() else None
        if seg.get("exit") == 0 and (f.parent / "run.log").is_file():
            return None  # a real run is newer
    return None


def verdicts(game, since=0):
    f, kept = next((x for x in finished_runs(game) if (x / "run.log").stat().st_mtime >= since - 5), None), None
    if not f:
        k = kept_stub(game)
        if k and k["pressed"] >= since - 5:
            f, kept = Path(k["kept_from"]), k
    if not f:
        return [{"stage": "timing", "say": SAYS["timing"], "status": "none", "message": "", "at": ""}]
    s = latest_in([f / "run.log"], game)
    ok = s and s.get("verdict") in ("pass", "fail")
    say = SAYS["timing"] + ("; kept verdict, measured %s, not played again" % kept["kept_at"] if kept else "")
    return [{"stage": "timing", "say": say, "status": "ok" if ok else "error", "at": kept["kept_at"] if kept else time.strftime("%Y-%m-%d %H:%M", time.localtime(f.stat().st_mtime)),
             "message": ("Passes 60 fps." if s["verdict"] == "pass" else "Too slow: fails 60 fps.") if ok else "The run wrote no play verdict line. Open the log."}]


def state_from(stages):
    return None  # the 60 fps result is accepted only by him


def target():
    try:
        return _scorecard().target_machine({"machine": ""}, str(gm_onboard.KIT)) or ""
    except Exception:  # noqa: BLE001  (a kit that does not import is reported as unreadable, not guessed at)
        return ""


def logs(game):
    """The logs a play of the launcher's build writes, newest first: the .bat's own log path and the newest .log beside it."""
    out, bat = [], gm_visible.bat_of(game)
    if not bat:
        return [], {}
    try:
        info = gm_visible.read_bat(bat)
    except OSError:
        return [], {}
    lg = Path(info["log"]) if info.get("log") else None
    if lg and lg.parent.is_dir():
        out = [p for p in lg.parent.glob("*.log") if p.is_file()]
        if lg.is_file() and lg not in out:
            out.append(lg)
    out += [r / "run.log" for r in finished_runs(game)[:4]]
    return sorted(out, key=lambda p: -p.stat().st_mtime)[:8], info


def _day(t):
    return time.strftime("%d %b %Y, %H:%M", time.localtime(t))


def latest(game):
    """The newest log that carries a play verdict: {verdict, p99, late, shown, machine, size, when, file, build, counts, why}; None when no log has one.
    counts: only his laptop (the computer the kit's target_machine names) at 2560x1600 with a 60 fps verdict line counts as pass or fail."""
    files, info = logs(game)
    return latest_in(files, game, info)


def latest_in(files, game, info=None):
    info = info or {}
    try:
        sc = _scorecard()
    except Exception as e:  # noqa: BLE001
        return {"unreadable": str(e)[:120]}
    me = target()
    for f in files:
        try:
            s = sc.parse_summary(f.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
        if not s or "verdict" not in s:
            continue
        size, mach = (s["w"], s["h"]), s.get("machine") or ""
        why = ("" if size == SIZE else "That play was at %dx%d, not 2560x1600." % size)
        if not why and not me:
            why = "The app does not know which computer is your laptop."
        elif not why and mach.lower() != me.lower():
            why = "That play was on another computer, and only your laptop counts."
        elif not why and s.get("old_line"):
            why = "The game was built before the 60 fps bar, so its line is the older kind."
        build = Path(info.get("build") or "")
        return {"verdict": s["verdict"], "p99": s.get("make_ms", (0, 0, 0))[1], "late": s.get("late", s.get("late144")), "shown": s["judged"],
                "machine": mach, "size": "%dx%d" % size, "when": _day(f.stat().st_mtime), "file": str(f), "counts": not why, "why": why,
                "build": _day(build.stat().st_mtime) if build.is_file() else "", "build_file": str(build) if str(build) != "." else "",
                "old_line": bool(s.get("old_line"))}
    return None


def records(game):
    """Final-timing notes the game's files hold (.work/**/final-timing*.md): [(path, date)], newest first. Only listed, never read for numbers."""
    base = Path(game["dir"]) / ".work" if game.get("dir") else None
    if not base or not base.is_dir():
        return []
    found = [p for pat in ("final-timing*", "*/final-timing*", "*/*/final-timing*") for p in base.glob(pat) if p.is_file()]
    return [(str(p), _day(p.stat().st_mtime)) for p in sorted(found, key=lambda p: -p.stat().st_mtime)[:5]]


_STALE = {}


def stale_warning(game):
    """Plain words when the build he plays is too old to be timed (a check would run a long time and give no answer), else "".
    The same test perf_late.py makes before it starts (perf_machine.cannot_count); remembered per exe, size and write time."""
    b = gm_recs.build(game)
    if not b["ok"]:
        return ""
    st = Path(b["exe"]).stat()
    key = (b["exe"], st.st_size, st.st_mtime)
    if key not in _STALE:
        sys.path[:0] = [str(gm_onboard.KIT / "port" / "tools")]
        try:
            import perf_machine
            _STALE[key] = perf_machine.cannot_count(b["exe"])
        finally:
            del sys.path[0]
    return _STALE[key]


def extra(game):
    ok, why, job, det = eligibility(game)
    rb = gm_recs.info(game)
    rate = gm_recs.rate(game, gm_recs.build(game)) if rb["recs"] else 1
    for r in rb["recs"]:  # the pick list shows the span warning beside each recording the buffer cannot hold
        if min(r["blanks"], rate * MAX_S) / rate > KEPT_S:
            r["say"] += ". " + LONG
    fps, k = latest(game), kept_stub(game)
    if fps and k and not fps.get("unreadable"):
        fps["kept"] = k["kept_at"]  # the newest press showed a kept verdict (the page says so and offers Measure again)
    return {"fps": fps, "records": records(game), "time": {"ok": ok, "why": why, "job": job, "det": det},
            "warn": stale_warning(game),
            "target": target() or "not recorded yet", "rb": rb}
