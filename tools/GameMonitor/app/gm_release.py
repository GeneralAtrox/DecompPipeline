"""Game Monitor: step 8 (Release): what would be released, the checks to pass first, and the two buttons (Check the release first, Approve the release).

Nearest existing: Phangrade's Base\\scripts\\publish-release.ps1 - the only way a release goes out (it signs, uploads a draft, checks it, then
makes it public). This file only builds its command line and reads its result; it never publishes. Repository: Base/data/catalogue.json (through
gm_data). Version tag and files: the game's own .work/release/record.json {"tag": "v1.0.0", "files": ["path of the zip", "path of SHA256SUMS"],
"prerelease": false} (paths relative to the game folder or absolute); port/tools/package_release.py writes it; until a game has packaged once the buttons are off.
"""
import json
from pathlib import Path

import gm_golive
import gm_runs
import gm_settings
import gm_states
import gm_timing

SCRIPT = gm_settings.path("publish_script")  # machines.local.json game_monitor
LABEL = "Approve the release"
LIMIT = 1800
AGAIN = ""
JOB = ("Make the packaging step write, in %s's own files (.work/release/record.json: tag, files, prerelease), the version tag and the exact files to publish "
       "(the zip and its SHA256SUMS), so the Game Monitor can build the publish-release.ps1 command for it")


def record(game):
    try:
        return json.loads((Path(game["dir"]) / ".work" / "release" / "record.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, KeyError):
        return {}


def plan(game):
    """{repo, tag, files, prerelease, missing: [plain words]} from the catalogue and the game's release record."""
    r, miss = record(game), []
    tag = str(r.get("tag") or "").strip()
    base = Path(game["dir"]) if game.get("dir") else Path(".")
    files = [str(p if p.is_absolute() else base / p) for p in map(Path, r.get("files") or [])]
    if not tag:
        miss.append("the version")
    if not files:
        miss.append("the files to publish")
    elif [f for f in files if not Path(f).is_file()]:
        miss.append("the files to publish (some are not there)")
    return {"repo": game.get("repo") or "", "tag": tag, "files": files, "prerelease": bool(r.get("prerelease")), "missing": miss}


def _checks(game, p):
    """[(ok True/False/None, text, blocking)] read from real state; None = not recorded yet."""
    steps = (gm_states.merged([game["id"]]).get(game["id"]) or {}).get("steps", {})
    done = lambda i: (steps.get(str(i)) or {}).get("state") == "done"
    f = gm_timing.latest(game) or {}
    names = {n.lower() for n in gm_golive.live_games()}
    live = any(n in game["id"].lower() or game["id"].lower() in n for n in names)
    fps = (f["verdict"] == "pass") if f.get("counts") else None
    return [
        (bool(p["repo"]) and game.get("catalogue", False), "The game has a release page in the catalogue", True),
        (not p["missing"], "The version and the files to publish are recorded" + ("" if not p["missing"] else " (missing: " + ", ".join(p["missing"]) + ")"), True),
        (done(5) if steps.get("5") else None, "The playtest (step 6) is done", True),
        (fps, "The 60 fps check passed on your laptop (step 7)" + ("" if fps is not None else ": not recorded yet"), True),
        (done(6) if steps.get("6") else None, "You accepted the 60 fps result", True),
        (True if live else None, "The build is on the live line" if live else "The live build: not recorded yet", False)]


def _first_off(checks):
    why = {0: "This game has no release page in the catalogue, so there is nowhere to publish it.",
           1: "The app does not know which version and files to publish for this game yet.",
           2: "The playtest (step 6) is not done yet.", 3: "The 60 fps check has not passed on your laptop yet.",
           4: "You have not accepted the 60 fps result yet."}
    for k, (ok, _, block) in enumerate(checks):
        if block and ok is not True:
            return why[k], "release-record" if k == 1 else None
    return "", None


def argv_for(game, dry):
    """(argv, shown): publish-release.ps1 with the repository from the catalogue and the recorded tag and files. -DryRun for Check the release first."""
    p = plan(game)
    if not p["repo"] or p["missing"]:
        raise ValueError("The game's files do not record " + (", ".join(p["missing"]) or "a release repository") + ".")
    q = gm_golive.psq
    cmd = "& %s -Repository %s -Tag %s -Files %s" % (q(SCRIPT), q(p["repo"]), q(p["tag"]), ",".join(q(f) for f in p["files"]))
    cmd += (" -Prerelease" if p["prerelease"] else "") + (" -DryRun" if dry else "") + "; exit $LASTEXITCODE"
    shown = "pwsh %s -Repository %s -Tag %s -Files %s" % (SCRIPT, p["repo"], p["tag"], ",".join(p["files"])) + (" -Prerelease" if p["prerelease"] else "") + (" -DryRun" if dry else "")
    return ["pwsh", "-NoProfile", "-NonInteractive", "-Command", cmd], shown


def eligibility(game, disc=None, checks=None):
    """The Approve the release button: (ok, plain reason, job, details). checks: the page's already computed _checks, so they run once."""
    if not game.get("dir"):
        return False, "This game has no folder on the main laptop yet.", "find", ""
    if not SCRIPT.is_file():
        return False, "The app does not know where the release script is on this laptop.", None, gm_settings.problem() or str(SCRIPT)
    why, job = _first_off(checks if checks is not None else _checks(game, plan(game)))
    if why:
        return False, why, job, "Read from %s (nothing writes it yet) and the catalogue." % (Path(game["dir"]) / ".work" / "release" / "record.json")
    return True, "", None, ""


def command(game, machine, remote_project=None, disc=None):
    if machine != "Main laptop":
        raise ValueError("A release is started from this laptop only.")
    return argv_for(game, False)


def picks(game, disc=None):
    ok, why = eligibility(game)[:2]
    return [{"m": "Main laptop", "ok": ok, "why": why}]


def verdicts(game, since=0):
    """The newest release run of this game as one stage: 'check' (the dry run) or 'release'."""
    r = next((x for x in gm_runs.runs_for(game["id"]) if x["step"] == 7 and x["started"] >= since - 5), None)
    if not r:
        return [{"stage": "release", "say": "signs, uploads a draft, checks it, makes it public", "status": "none", "message": "", "at": ""}]
    dry = "-DryRun" in r["shown"]
    st = "none" if r["state"] == "running" else "ok" if r["state"] == "finished" and r.get("rc") == 0 else "error"
    tail = [x for x in gm_runs.tail(r["log"], 6) if x.strip()]
    return [{"stage": "check" if dry else "release", "say": "signs the files and lists what would be published, nothing is uploaded" if dry else "signs, uploads a draft, checks it, makes it public",
             "status": st, "message": tail[-1][:200] if st == "error" and tail else "", "at": ""}]


def state_from(stages):
    s = stages[0] if stages else {}
    return None if s.get("stage") != "release" else "done" if s.get("status") == "ok" else "failed" if s.get("status") == "error" else None


def extra(game):
    p = plan(game)
    ch = _checks(game, p)
    ok, why, job, det = eligibility(game, checks=ch)
    dry_ok = bool(p["repo"]) and not p["missing"]
    shown = dshown = ""
    if dry_ok:
        shown, dshown = argv_for(game, False)[1], argv_for(game, True)[1]
    return {"rel": {"repo": p["repo"], "tag": p["tag"], "files": [Path(f).name for f in p["files"]], "prerelease": p["prerelease"], "missing": p["missing"],
                    "checks": [{"ok": c[0], "t": c[1], "block": c[2]} for c in ch],
                    "approve": {"ok": ok, "why": why, "job": job, "det": det, "shown": shown},
                    "dry": {"ok": dry_ok, "why": "" if dry_ok else "The app does not know which version and files to publish for this game yet.", "shown": dshown},
                    "prompt": JOB % game["name"], "script": str(SCRIPT)}}
