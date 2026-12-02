"""Game Monitor: step 4 (Nativiser): can the report run, the exact command, and the slow parts read from the report it wrote.

Nearest existing: port/tools/nativiser.py (`report`) - that IS the tool; this file only builds its command line and reads report.json (REPORT.md's
numbers). It writes no second copy of anything. Its inputs are worked out, not typed (docs/NATIVISER.md "The report"): --seg is the newest
finished Time it on my laptop run (gm_timing.py: a perf.py segment kept with --keep, run.samples.bin/run.ticks.csv/run.frames.csv), --calls
that run's calls.txt when it has one (perf.py segment --calls: exact call counts, so time is shared between callers exactly), --map the map
file beside the build that run timed, --c-dir the translated C folder the game's port/game.json names. So the order is: time it, then the nativiser.
An optional override an agent may write: <game>/.work/nativiser-report/inputs.json {"seg": {"scene": "dir"}, "calls": {"scene": "file"}, "map": "file", "c_dir": ["dir"]}.
"""
import json
import sys
import time
from pathlib import Path

import gm_jobs
import gm_onboard
import gm_timing

TOOL = gm_onboard.KIT / "port" / "tools" / "nativiser.py"
CON = {"Dreamcast": "dreamcast", "Saturn": "saturn", "Xbox 360": "xbox360"}
LABEL = "Start the nativiser"
LIMIT = 3600
SAYS = {"report": "ranks every function by milliseconds per tick and lists what is left to speed up"}
AGAIN = ("It writes a new report and keeps the older ones; nothing is deleted. "
         "It only reads the kept timing runs, so it takes minutes, not hours.")
FRAME_MS = 16.67
PATTERNS = ["nativiser*/report*/report.json", "nativiser*/report.json", "nativiser*/*/*/report.json"]
_CACHE = {}


def _json(p):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None


def out_dir(game):
    return Path(game["dir"]) / ".work" / "nativiser-report" / "gm"


def _timed(game):
    """(scene name, run folder, map file) from the newest finished timing run, or (None, None, None)."""
    for run in gm_timing.finished_runs(game):
        seg = _json(run / "segment.json") or {}
        exe = Path((seg.get("cmd") or [""])[0])
        if (run / "run.samples.bin").is_file():
            mp = exe.with_suffix(".map")
            return Path(seg.get("replay") or "timing").stem, str(run), (str(mp) if mp.is_file() else "")
    return None, None, None


def inputs(game):
    """(record dict or None, [what is missing, in plain words]). Everything counts only if it exists on this machine."""
    base = Path(game["dir"])
    rec = _json(base / ".work" / "nativiser-report" / "inputs.json") or {}
    gj = base / "port" / "game.json"
    miss = []
    seg = {k: v for k, v in (rec.get("seg") or {}).items() if Path(v).is_dir()}
    scene, run, tmap = _timed(game)
    if not seg and run:
        seg = {scene: run}
    if not seg:
        miss.append("timing")
    mp = rec.get("map") if rec.get("map") and Path(rec["map"]).is_file() else tmap if not rec.get("seg") else None
    if seg and not mp:
        miss.append("map")
    cd = [d for d in (rec.get("c_dir") or []) if Path(d).is_dir()]
    if not cd:  # the folder of translated C: the game's own port/game.json names it for most Dreamcast games
        tc = (_json(gj) or {}).get("translator_c") or {}
        p = (gj.parent / tc["dir"]).resolve() if tc.get("dir") else None
        cd = [str(p)] if p and p.is_dir() else []
    if not cd:
        miss.append("c")
    if not gj.is_file():
        miss.append("game.json")
    calls = {k: v for k, v in (rec.get("calls") or {}).items() if k in seg and Path(v).is_file()}
    if not calls and run and seg.get(scene) == run and (Path(run) / "calls.txt").is_file():
        calls = {scene: str(Path(run) / "calls.txt")}
    return ({"seg": seg, "calls": calls, "map": mp, "c_dir": cd, "game_json": str(gj)} if not miss else None), miss


MISS = {"timing": ("Time it on your laptop first (step 7). The nativiser reads that timing run.", None),
        "map": ("The build you timed has no map file beside it, so the nativiser cannot name its parts.", "nativ-map"),
        "c": ("The game's files do not say where its translated C is.", "nativ-c"),
        "game.json": ("The game has no port/game.json.", "nativ-c")}


def eligibility(game, disc=None):
    """(ok, plain reason, job for 'Copy prompt' or None)."""
    if not game.get("dir"):
        return False, "This game has no folder on the main laptop yet.", "find", ""
    if game["console"] not in CON:
        return False, "The nativiser cannot report on %s games yet." % game["console"], "console", "port/tools/nativiser.py has no --console for %s." % game["console"]
    o = gm_jobs.off(game, 3)
    if o:
        return False, o[0], o[1], o[2]
    rec, miss = inputs(game)
    if miss:
        why, job = MISS[miss[0]]
        return (False, why, job, "Missing: " + ", ".join(miss) + ". The timing runs are read from " + str(gm_timing.runs_dir(game)) +
                "; the map is the build's .map beside its exe; the translated C from port/game.json translator_c. Optional override: " +
                str(Path(game["dir"]) / ".work" / "nativiser-report" / "inputs.json") + ".")
    return True, "", None, ""


def command(game, machine, remote_project=None, disc=None):
    """(argv, shown). Raises ValueError with the plain reason when it cannot be built."""
    rec, miss = inputs(game)
    if miss:
        raise ValueError(MISS[miss[0]][0])
    if machine != "Main laptop":
        raise ValueError("The nativiser tool has no remote option, and where DecompPipeline lives on %s is not recorded, so it cannot run there." % machine)
    argv = [sys.executable, str(TOOL), "report"]
    for k, v in rec["seg"].items():
        argv += ["--seg", "%s=%s" % (k, v)]
    for k, v in rec["calls"].items():
        argv += ["--calls", "%s=%s" % (k, v)]
    argv += ["--map", rec["map"]]
    for d in rec["c_dir"]:
        argv += ["--c-dir", d]
    argv += ["--console", CON[game["console"]], "--game-json", rec["game_json"], "--out", str(out_dir(game))]
    return argv, "py -3.12 " + " ".join('"%s"' % a if " " in a else a for a in argv[1:])


def picks(game, disc=None):
    try:
        command(game, "Main laptop")
        return [{"m": "Main laptop", "ok": True, "why": ""}]
    except ValueError as e:
        return [{"m": "Main laptop", "ok": False, "why": str(e)}]


def verdicts(game, since=0):
    p = out_dir(game) / "report.json"
    try:
        if p.stat().st_mtime < since - 5:
            raise OSError("older than this run")
        n = len((_json(p) or {}).get("scenes") or {})
        return [{"stage": "report", "say": SAYS["report"], "status": "ok" if n else "error", "at": time.strftime("%Y-%m-%d %H:%M", time.localtime(p.stat().st_mtime)),
                 "message": "%d scene%s measured." % (n, "" if n == 1 else "s") if n else "The report has no scenes."}]
    except OSError:
        return [{"stage": "report", "say": SAYS["report"], "status": "none", "message": "", "at": ""}]


def state_from(stages):
    """part when a report was written (whether the game is fast enough is his call and the 60 fps check's); failed when it ran and wrote none."""
    s = stages[0]["status"] if stages else "none"
    return "part" if s == "ok" else "failed" if s == "error" else None


def newest_report(game):
    base = Path(game["dir"]) / ".work"
    found = [p for pat in PATTERNS for p in base.glob(pat)] if base.is_dir() else []
    return max(found, key=lambda p: p.stat().st_mtime) if found else None


def plain(x):
    k, w = x.get("kind", ""), str(x.get("what", ""))
    if k == "kit part":
        return "The console emulation: " + w.replace("kit: ", "").replace(" (kit)", "")
    if k == "system":
        return "Operating system and driver time"
    if k == "guest function":
        return "A part of the game's own code (" + w + ")"
    return w or "A slow part"


def slow_parts(game):
    """The slow parts from the newest real report.json, biggest first, or None ('not recorded yet'). Nothing is queued from here."""
    p = newest_report(game)
    if not p:
        return None
    key = (str(p), p.stat().st_mtime)
    if key not in _CACHE:
        d = _json(p) or {}
        pr = d.get("priority") or {}
        seen, parts = set(), []
        for x in sorted(pr.get("left_alone") or [], key=lambda x: -(x.get("ms") or 0)):
            k = "%s|%s" % (x.get("scene"), x.get("what"))
            if k in seen:
                continue
            seen.add(k)
            ms, nm = round(x.get("ms") or 0, 2), plain(x)
            parts.append({"key": k, "name": nm, "scene": x.get("scene", ""), "ms": ms, "cls": x.get("class", ""), "why": x.get("why", ""), "what": x.get("what", ""),
                          "text": "Speed up %s in the %s scene of %s: it takes %s ms of each frame (a frame has %s ms). From the nativiser report %s; it was left alone because: %s"
                                  % (nm, x.get("scene", "?"), game["name"], ms, FRAME_MS, p, x.get("why", "no reason recorded"))})
        todo = [t for t in (pr.get("to_build") or []) if str(t.get("status", "")).startswith(("designed", "built and off"))]
        _CACHE.clear()
        _CACHE[key] = {"file": str(p), "when": time.strftime("%Y-%m-%d %H:%M", time.localtime(p.stat().st_mtime)), "finished": bool(pr.get("finished")),
                       "machine": next((s.get("machine") for s in (d.get("scenes") or {}).values() if s.get("machine")), ""), "parts": parts,
                       "todo": [{"name": t.get("transform"), "status": t.get("status"), "ms": round(t.get("max_ms") or 0, 2)} for t in todo]}
    return _CACHE[key]


def extra(game):
    _, run, _ = _timed(game)
    return {"nativ": slow_parts(game), "timed": {"run": run or "", "when": time.strftime("%d %b %Y, %H:%M", time.localtime(Path(run).stat().st_mtime)) if run else ""}}
