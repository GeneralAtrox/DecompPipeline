"""Game Monitor: step 6 (Playtest loop), the go-live checks and the Go live button.

Nearest existing: port/tools/replay_compare.py (the replay compare) and tools/launcher_check.ps1 (the launcher check) are the tools; this file only
builds one command that runs them (at the same time, or in that order with GM_GOLIVE_OVERLAP=0) and reads their output. docs/launcher_backup/live/live_push.py is the Go live tool: it runs on
laptop2 (through gm_remote.py) only on his click and his confirm naming the game and the build.
Worked out, not typed: the live build is the one his Start Game.bat runs (gm_recs.build), the recording the one he picks (gm_recs.recordings),
the new build the one an agent named when it reported a fix on the fix queue ("build" on the item: the report route's field, or a path in the
report text he confirmed; gm_queue.py). Optional override an agent may write: <game>/.work/golive/record.json {"candidate": "new exe", and for Go
live "game_repo", "dp_repo", "port_copy" (its clones on laptop2)}.
"""
import json
import os
import re
import sys
import time
from pathlib import Path

import gm_jobs
import gm_onboard
import gm_play
import gm_queue
import gm_recs
import gm_remote
import gm_runs
import gm_visible

KIT = gm_onboard.KIT
COMPARE = KIT / "port" / "tools" / "replay_compare.py"
LCHECK = KIT / "tools" / "launcher_check.ps1"
LIVE_PUSH = KIT / "docs" / "launcher_backup" / "live" / "live_push.py"
LABEL = "Run the go-live checks"
LIMIT = 3600
ENV = {"MAIN_LAPTOP_OK": "launcher-check"}
# The launcher check runs beside the replay compare (both headless and hidden; the check runs the exe the launcher built, not the
# new build), and the run passes only when both pass, as before. GM_GOLIVE_OVERLAP=0 runs them one after the other again. 2026-12-01, Toy
# Commander, main laptop: 30.3 s in turn against 18.45 s overlapped; a planted compare failure and a bad -StopAt stop it as before.
OVERLAP = os.environ.get("GM_GOLIVE_OVERLAP", "1") != "0"
SAYS = {"replay": "the new build against the live build, every frame and the sound", "launcher": "starts the game from Start Game.bat, hidden, to the end of its run"}
AGAIN = "It compares and checks again from the start; the old results are replaced. Nothing is put live."


def _rec(game):
    try:
        return json.loads((Path(game["dir"]) / ".work" / "golive" / "record.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}


def work(game):
    return Path(game["dir"]) / ".work" / "golive"


def candidate(game):
    """(new exe path, queue item id) of the newest fix an agent reported with a build that is still on this laptop; ("", "") when none.
    A fix waiting for his test comes first, then one he said Fixed."""
    r = _rec(game)
    if r.get("candidate") and Path(r["candidate"]).is_file():
        return r["candidate"], ""
    its = [i for i in gm_queue.ITEMS.values() if i.get("gid") == game["id"] and i.get("build") and Path(i["build"]).is_file()
           and (i["s"] == "ready" or any(h["what"] == "you said: fixed" for h in i.get("hist", [])))]
    its.sort(key=lambda i: (i["s"] == "ready", i.get("reported", "")), reverse=True)
    return (its[0]["build"], its[0]["id"]) if its else ("", "")


def _disc(game, b):
    args = b.get("args") or []
    d = next((args[i + 1] for i, a in enumerate(args[:-1]) if a == "--disc"), None)
    if not d:
        gj = Path(game["dir"]) / "port" / "game.json"
        try:
            x = json.loads(gj.read_text(encoding="utf-8-sig")).get("disc")
            d = str((gj.parent / x).resolve()) if x else None
        except (OSError, ValueError):
            d = None
    d = d if d and Path(d).is_file() else gm_onboard.disc_of(game)
    return d if d and Path(d).is_file() else ""


def inputs(game, rec=None):
    """(record or None, [what is missing in plain words], plain reason). rec: the recording he picked, else the newest."""
    b, (cand, qid) = gm_recs.build(game), candidate(game)
    if not cand:
        return None, ["new build"], "No new build is waiting. This opens when a fix is ready."
    if not b["ok"]:
        return None, ["live build"], b["why"]
    r = gm_recs.pick(game, rec)
    if not r:
        return None, ["recording"], "This game has no recording yet. Play it with recording on, then come back."
    disc = _disc(game, b)
    if not disc:
        return None, ["disc"], "The replay compare needs the game's disc file, and this game's files do not name one."
    return {"live": b["exe"], "candidate": cand, "item": qid, "replay": r["path"], "disc": disc, "args": gm_recs.game_args(b), "live_dir": b["dir"]}, [], ""


def eligibility(game, disc=None):
    if not game.get("dir"):
        return False, "This game has no folder on the main laptop yet.", "find", ""
    _, miss, why = inputs(game)
    if miss:
        return (False, why, "golive-wait" if miss[0] == "new build" else None,
                "Missing: %s. The new build comes from a fix queue item an agent reported with a build (or %s \"candidate\"); the live build from "
                "Start Game.bat; the recording from the game's folders (%s)." % (miss[0], work(game) / "record.json", gm_recs.KEEP_HOW))
    return True, "", None, ""


def psq(s):
    return "'" + str(s).replace("'", "''") + "'"


def _side_args(args, live_dir, exe):
    """The .bat's arguments for one side: a file beside the live exe (Saturn's --image) is taken from beside this side's exe instead."""
    out = []
    for a in args:
        p = Path(a)
        if p.is_absolute() and p.parent == Path(live_dir) and (Path(exe).parent / p.name).exists():
            a = str(Path(exe).parent / p.name)
        out.append(a)
    return out


def hash_v2():
    """config "golive_hash_v2" (default on): the replay compare asks for frame hash version 2; off is version 1, as before it."""
    if str(KIT) not in sys.path:
        sys.path.insert(0, str(KIT))
    try:
        from core import toolcfg
        return bool(toolcfg.load(KIT).get("golive_hash_v2", True))
    except (OSError, ValueError, ImportError) as e:
        print("golive_hash_v2: config not read (%s); frame hash version 1" % e, flush=True)
        return False


def command(game, machine, remote_project=None, rec=None):
    """(argv, shown): the replay compare of the new build against the live one on the picked recording, and the launcher check: beside it (OVERLAP), else only if it matched."""
    r, miss, why = inputs(game, rec)
    if miss:
        raise ValueError(why)
    if machine != "Main laptop":
        raise ValueError("The kit's compare and launcher check need DecompPipeline and the game's builds on %s, and where they live there is not recorded." % machine)
    w = work(game)
    args = [a for a in r["args"] if a != "--disc" and a != r["disc"]]
    cmp_ = [sys.executable, str(COMPARE), "--disc", r["disc"], "--out", str(w / "compare"), "--old", r["live"], "--new", r["candidate"], "--replay", r["replay"],
            "--stop-early", "--keep-sides", str(w / "kept")]  # --stop-early and --keep-sides: same verdict as a full run, 2026-12-01 (planted 21:9 caught 5.0 to 1.2 s; kept live side 4.7 to 4.2 s); frame hash version 2 (no copy, 4.7 s against 12.1 s on Toy Commander); both sides must have --dump-hash-v, else the compare says so and uses 1
    cmp_ += ["--hash-v", "2"] if hash_v2() else []  # master: config golive_hash_v2 (default on)
    cmp_ += ["--old-arg=" + a for a in _side_args(args, r["live_dir"], r["live"])] + ["--new-arg=" + a for a in _side_args(args, r["live_dir"], r["candidate"])]
    png = w / "compare_png_route.txt"  # exit 7: a side's exe predates the kit's --dump-hashes; never a pass, so once more as PNGs
    cps = ("Remove-Item -LiteralPath " + psq(png) + " -ErrorAction SilentlyContinue; & " + " ".join(psq(a) for a in cmp_) +
           "; if ($LASTEXITCODE -eq 7) { Set-Content -LiteralPath " + psq(png) + " 'png-frames'; & " + " ".join(psq(a) for a in cmp_ + ["--png-frames"]) + " }")
    lc = ["-NoProfile", "-NonInteractive", "-File", str(LCHECK), "-Game", game["dir"], "-Out", str(w / "lcheck")]
    ps = (_overlapped(cps, lc, w) if OVERLAP else
          cps + "; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }; & pwsh " + " ".join(psq(a) for a in lc))
    shown = ("py -3.12 " + " ".join('"%s"' % a if " " in a else a for a in cmp_[1:]) + "   (on exit 7, again with --png-frames)" +
             ('   and at the same time (the push needs both to pass)   ' if OVERLAP else '   then   ') +
             'MAIN_LAPTOP_OK=launcher-check pwsh -File tools\\launcher_check.ps1 -Game "%s" -Out "%s"' % (game["dir"], w / "lcheck"))
    return ["pwsh", "-NoProfile", "-NonInteractive", "-Command", ps], shown


def _overlapped(cps, lc, w):
    """The compare (cps) in this shell while the launcher check (pwsh lc) runs hidden beside it, its output kept in w and printed after.
    A failed compare stops the check (its own PID and tree) and removes the check's log, so the page shows the same as when the check
    never started; otherwise the run's exit code is the check's, so the push still needs both to pass."""
    lo, le, lg = w / "lcheck_out.txt", w / "lcheck_err.txt", w / "lcheck" / "port.log"
    return ("New-Item -ItemType Directory -Force " + psq(w) + " | Out-Null; Remove-Item -LiteralPath " + psq(lo) + ", " + psq(le) + " -ErrorAction SilentlyContinue; "
            "$lp = Start-Process -FilePath pwsh -ArgumentList @(" + ", ".join(psq('"%s"' % a if " " in a else a) for a in lc) + ") -WindowStyle Hidden -PassThru"
            " -RedirectStandardOutput " + psq(lo) + " -RedirectStandardError " + psq(le) + "; $null = $lp.Handle; 'launcher check: started beside the compare, pid ' + $lp.Id; " +
            cps + "; $cx = $LASTEXITCODE; if ($cx -ne 0) { taskkill /PID $lp.Id /T /F | Out-Null; $null = $lp.WaitForExit(15000); "
            "Remove-Item -LiteralPath " + psq(lg) + " -ErrorAction SilentlyContinue; 'launcher check: stopped, the compare failed'; exit $cx }; "
            "if (-not $lp.WaitForExit(240000)) { 'launcher check: timeout'; taskkill /PID $lp.Id /T /F | Out-Null; exit 1 }; "
            "Get-Content -LiteralPath " + psq(lo) + ", " + psq(le) + " -ErrorAction SilentlyContinue; exit $lp.ExitCode")


def picks(game, disc=None):
    ok, why = eligibility(game)[:2]
    return [{"m": "Main laptop", "ok": ok, "why": why}]


def verdicts(game, since=0):
    w, out = work(game), []
    rows = []
    try:
        if (w / "compare" / "results.jsonl").stat().st_mtime >= since - 5:
            rows = [json.loads(x) for x in (w / "compare" / "results.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
            rows = list({(x.get("job"), x.get("pair")): x for x in rows}.values())  # a cached row repeats an earlier one: the last of each counts
    except (OSError, ValueError):
        rows = []
    bad = [x for x in rows if x.get("differ") or not x.get("wav_same", True)]
    out.append({"stage": "replay", "say": SAYS["replay"], "at": "", "status": "none" if not rows else "error" if bad else "ok",
                "message": "" if not rows else "%d of %d recording%s differ from the live build." % (len(bad), len(rows), "" if len(rows) == 1 else "s") if bad
                else "%d recording%s, no differing frame." % (len(rows), "" if len(rows) == 1 else "s")})
    try:
        if rows and (w / "compare_png_route.txt").stat().st_mtime >= since - 5:
            out[-1]["message"] += (" The first compare could not use in-game frame hashes (exit 7), so it ran again on the"
                                   " older picture route (every frame saved as a picture and compared).")
    except OSError:
        pass
    try:
        lg = w / "lcheck" / "port.log"
        if lg.stat().st_mtime < since - 5:
            raise OSError("older than this run")
        text = lg.read_text(encoding="utf-8", errors="replace")
        # Clean: the log says exit 0, or the run ended at the --stop-at the check itself passes (older builds log only "EXIT: --stop-at reached"),
        # and no END line gives a non-zero code. A watchdog, crash, closed window or early exit has another reason and stays "partial".
        stopped = re.search(r"^\s*exit:\s*--stop-at reached\b", text, re.I | re.M)
        badend = re.search(r"END:.*\(exit code [1-9]", text)
        clean = (re.search(r"exit:?\s*(?:code\s*)?0\b", text, re.I) or stopped) and not badend
        out.append({"stage": "launcher", "say": SAYS["launcher"], "at": "", "status": "ok" if clean else "partial",
                    "message": "" if clean else "It ended, but its log does not show a clean exit. Open the log."})
    except OSError:
        out.append({"stage": "launcher", "say": SAYS["launcher"], "status": "none", "message": "", "at": ""})
    return out


def state_from(stages):
    return None  # the playtest passing is his own tick, never a run's


def live_games():
    try:
        m = re.search(r"GAMES\s*=\s*\(([^)]*)\)", LIVE_PUSH.read_text(encoding="utf-8"))
        return [g.strip(" \"'") for g in m.group(1).split(",") if g.strip()] if m else []
    except OSError:
        return []


def push_job(game):
    """(job for gm_remote.start or None, plain reason, details, build name). live_push.py on laptop2, in the live folder the game's records name."""
    nm = gm_jobs.LIVE_NAME.get(game["id"])
    root, src = gm_jobs.live_root(game)
    r = _rec(game)
    cand = candidate(game)[0]
    build = Path(cand).parent.name if cand else "not recorded yet"
    if not nm or nm not in live_games():
        return None, "This game is not on the live line yet.", "live_push.py GAMES lists %s." % ", ".join(live_games()), build
    if not root:
        return None, "Where this game's live line is on laptop2 is not recorded.", "No live folder in the game's records (gm_jobs.REC step 6).", build
    rc = gm_jobs.clones(game)
    clones = [r.get(k) or rc.get(k) for k in ("game_repo", "dp_repo", "port_copy")]
    argv = ["{py}", root + "\\live_push.py", nm, "--game", clones[0] or "<game clone>", "--dp", clones[1] or "<kit clone>", "--port", clones[2] or "<port copy>",
            "--note", "Game Monitor: %s" % build]
    work = str(Path(root).parent / Path(game["dir"]).name / ".work")
    job = {"kind": "remote", "argv": argv, "cwd": root, "work": work, "need": [root + "\\live_push.py"] + [c for c in clones if c], "env": {"LIVE_ROOT": root}, "limit": 1800}
    det = "Live folder from %s (moved paths per MOVE_STATUS.md); clones: %s. " % (Path(game["dir"]) / src, "; ".join(x for x in clones if x) or "none recorded")
    if not all(clones):
        return None, "No new build has passed the go-live checks yet.", det + "laptop2's clones (game_repo, dp_repo, port_copy) are recorded in gm_jobs.CLONES or in " + str(work_dir(game) / "record.json") + "; this game has none.", build
    last = next((x for x in gm_runs.runs_for(game["id"]) if x["step"] == 5 and x.get("label") == LABEL), None)
    if not (last and last["state"] == "finished" and any(cand and cand in a for a in last.get("argv", []))
            and all(v["status"] == "ok" for v in verdicts(game, last["started"]))):
        return None, "No new build has passed the go-live checks yet.", det + "The last go-live checks run did not pass on this build.", build
    if gm_remote.off_reason("laptop2"):
        return None, gm_remote.off_reason("laptop2"), det, build
    return job, "", det, build


def work_dir(game):
    return work(game)


def live_info(game):
    """The Go live button: {ok, why, job, det, shown, build}. It runs only on his click and his confirm naming the game and the build."""
    job, why, det, build = push_job(game)
    nm = gm_jobs.LIVE_NAME.get(game["id"], game["name"])
    shown = gm_remote.shown("laptop2", job) if job else "py -3.12 <laptop2 live folder>\\live_push.py %s --game <game clone> --dp <kit clone> --port <port copy>  (on laptop2)" % nm
    if job is None and why != "This game is not on the live line yet.":
        root = gm_jobs.live_root(game)[0]
        if root:
            shown = shown.replace("<laptop2 live folder>", root)
    return {"ok": job is not None, "why": why, "job": "golive-line" if why.startswith("This game is not on") else "golive-candidate",
            "det": det, "shown": shown, "build": build, "name": game["name"]}


def extra(game):
    cand, qid = candidate(game)
    return {"checks": gm_play.info(game), "live": live_info(game), "rb": gm_recs.info(game),
            "cand": {"exe": cand, "item": qid, "when": time.strftime("%d %b %Y, %H:%M", time.localtime(Path(cand).stat().st_mtime)) if cand else ""}}
