"""Game Monitor: step 3's Automap. The Run the automap button sends the build he plays (exe, dlls, shaders, no texture packs) and a
copy of his saves to MAGNUS once per build, and starts port/tools/automap.py there as a remote job (gm_remote.py): headless, below-normal
priority, no window, ended within one wait. When it has ended, its map, routes and screenshots come back to the game's .work/automap
(one scp); the save states stay on MAGNUS beside them. The next run on the same build continues the map where it stopped.

Nearest existing: gm_timing.py (the build he plays, gm_recs.build) and gm_jobs.job (a recorded remote job, through tools/jobreg.py and
tools/bounded.py). Neither sends a build to a machine: the Dreamcast games have no build on MAGNUS, only their discs (LOCATIONS.md).
His files are only read: his saves are zipped, never written; the game's disc on MAGNUS is only read.
"""
import hashlib
import json
import subprocess
import time
import zipfile
from pathlib import Path

import gm_jobs
import gm_recs
import gm_remote
import gm_runs
import gm_settings

LABEL = "Automap"
STEP = "automap"
MACHINE = "MAGNUS"
LIMIT = gm_remote.LIMIT
# MAGNUS's copy of each disc, as the game's LOCATIONS.md names it (a record no longer in that file is not used); the
# roots {projects} and {dpx} are MAGNUS's, from machines.local.json (gm_settings.expand)
DISC = {"toycommander": r"{projects}\ToyCommander\.work\tc-fe\disc\Toy Commander (Europe) (En,Fr,De,Es).cue",
        "powerstone2": r"{dpx}\ps2\disc\Power Stone 2 (Europe).cue",
        "spawn": r"{dpx}\spawn\disc\Spawn - In the Demon's Hand (Europe).cue"}
CONSOLES = {"Dreamcast"}  # automap.py takes any port on the base; these consoles' builds are known to run headless
KEEP_DIRS = ("shaders", "lc")
SAYS = {"automap": "finds each screen and menu, presses every choice, and keeps a screenshot and a save state at each"}
PKG = gm_runs.DATA.parent / "automap"


def disc(game):
    p = gm_settings.expand(MACHINE, DISC[game["id"]]) if game["id"] in DISC else None
    try:
        text = (Path(game["dir"]) / "LOCATIONS.md").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    return p if p and Path(p).name in text else None


def remote_dir(game, build):
    name = gm_jobs.LIVE_NAME.get(game["id"]) or Path(game["dir"]).name.split()[0]
    root = gm_settings.expand(MACHINE, "{dpx}/%s/automap" % name)
    return (root, root + "/" + build) if root else (None, None)


def local_dir(game, build=""):
    return Path(game["dir"]) / ".work" / "automap" / build


def saves_dir(b):
    a = b.get("args") or []
    data = next((Path(a[i + 1]) for i in range(len(a) - 1) if a[i] == "--data-directory"), Path(b["dir"]) / "data")
    return data / "saves"


def eligibility(game):
    """(ok, plain reason, details for agents)."""
    if game.get("console") not in CONSOLES:
        return False, "The automap runs on Dreamcast games for now.", "port/tools/automap.py uses only the port base's options; " \
            "gm_automap.CONSOLES lists the consoles whose builds were run headless with it."
    b = gm_recs.build(game)
    if not b["ok"]:
        return False, b["why"], "Read from %s." % (b.get("bat") or "the game's folder")
    if not disc(game):
        return False, "The app does not know where this game's disc is on MAGNUS.", "gm_automap.DISC, checked against the game's LOCATIONS.md."
    why = gm_remote.off_reason(MACHINE)
    if why:
        return False, why, ""
    return True, "", ""


def package(game, b):
    """The zip MAGNUS runs: the exe, its dlls, shaders, saves/ (a copy of his), automap.json. Made once per build and saves."""
    sv = saves_dir(b)
    h = hashlib.sha256(b["hash"].encode())
    files = sorted(p for p in sv.rglob("*") if p.is_file()) if sv.is_dir() else []
    for p in files:
        h.update(str(p.relative_to(sv)).encode() + p.read_bytes())
    key = h.hexdigest()[:12]
    z = PKG / ("%s-%s.zip" % (game["id"], key))
    if not z.is_file():
        PKG.mkdir(parents=True, exist_ok=True)
        for old in PKG.glob(game["id"] + "-*.zip"):
            old.unlink()
        d = Path(b["dir"])
        tmp = z.with_suffix(".tmp")
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as out:
            for p in [d / b["name"]] + sorted(d.glob("*.dll")):
                out.write(p, p.name)
            for k in KEEP_DIRS:
                for p in sorted((d / k).rglob("*")) if (d / k).is_dir() else []:
                    if p.is_file():
                        out.write(p, str(p.relative_to(d)))
            for p in files:
                out.write(p, "saves/" + str(p.relative_to(sv)))
            out.writestr("automap.json", json.dumps({"exe": b["name"], "build": b["hash"], "made": time.time(), "saves_from": str(sv)}))
        tmp.replace(z)
    return z, key


PREP = r'''
import json, os, shutil, pathlib
P = json.loads(PARAMS)
root = pathlib.Path(P["root"]); root.mkdir(parents=True, exist_ok=True)
gone = []
for d in root.iterdir():  # an older build's automap folder (made by this app only): its map no longer matches the game
    if d.is_dir() and d.name != P["key"] and (d / "pkg.zip").exists():
        shutil.rmtree(d, ignore_errors=True); gone.append(d.name)
z = root / P["key"] / "pkg.zip"
print("GM-REMOTE " + json.dumps({"have": z.is_file() and z.stat().st_size == P["size"], "gone": gone}))
'''

FETCH = r'''
import json, pathlib
P = json.loads(PARAMS)
o = pathlib.Path(P["out"])
print("GM-REMOTE " + json.dumps({"ok": (o / "map.json").is_file(), "states": len(list((o / "states").glob("*"))) if (o / "states").is_dir() else 0}))
'''


def command(game):
    """(job for gm_remote.start, shown). Raises ValueError with a plain reason."""
    ok, why, _ = eligibility(game)
    if not ok:
        raise ValueError(why)
    b = gm_recs.build(game)
    z, key = package(game, b)
    root, base = remote_dir(game, key)
    if not root:
        raise ValueError("MAGNUS's build folder is not in the app's settings.")
    args, skip = [], False
    for a in gm_recs.game_args(b):
        if skip:
            skip = False
        elif a == "--disc":
            skip = True
        else:
            args.append(a)
    rnd = sum(1 for r in gm_runs.runs_for(game["id"]) if r["step"] == STEP) + 1
    argv = ["{py}", "tools/jobreg.py", "run", "--why", "automap of %s, build %s (Game Monitor step 3)" % (game["name"], key), "--",
            "{py}", "tools/bounded.py", str(LIMIT - 100), "--", "{py}", "port/tools/automap.py", "--pkg", base + "/pkg.zip", "--work", base,
            "--out", base + "/out", "--name", game["name"], "--build", b["hash"], "--budget", str(LIMIT - 500), "--round", str(rnd),
            "--", "--disc", disc(game)] + args
    job = {"argv": argv, "cwd": gm_remote.dp_of(MACHINE), "work": base, "need": [disc(game)], "env": {}, "limit": LIMIT,
           "zip": z, "key": key, "root": root, "base": base}
    return job, gm_remote.shown(MACHINE, job)


def start(game):
    job, _ = command(game)
    z = job.pop("zip")
    r = gm_remote.ssh(gm_remote.HOSTS[MACHINE], PREP, {"root": job["root"], "key": job["key"], "size": z.stat().st_size}, 120)
    if "_fail" in r:
        raise ValueError(r["_fail"])
    if not r.get("have"):
        q = subprocess.run(["scp", "-q", str(z), "%s:%s/pkg.zip" % (gm_remote.HOSTS[MACHINE], job["base"])], capture_output=True, text=True,
                           timeout=900, creationflags=0x08000000)
        if q.returncode:
            raise ValueError("The build could not be sent to MAGNUS: " + (q.stderr or q.stdout).strip()[-200:])
    job["need"].append(job["base"] + "/pkg.zip")
    return gm_remote.start(game["id"], STEP, LABEL, MACHINE, job)


def fetch(game, rec):
    """The ended run's map, routes, summary and screenshots into the game's .work/automap/<key> (one ssh, one scp). Once per run."""
    key = Path(rec["argv"][rec["argv"].index("--work") + 1]).name
    dest = local_dir(game, key)
    mark = dest / ("fetched-" + rec["id"])
    if mark.exists():
        return dest
    base = remote_dir(game, key)[1]
    r = gm_remote.ssh(gm_remote.HOSTS[MACHINE], FETCH, {"out": base + "/out"}, 60)
    if "_fail" in r or not r.get("ok"):
        return None
    dest.mkdir(parents=True, exist_ok=True)
    for sub in ("shots",):
        (dest / sub).mkdir(exist_ok=True)
    q = subprocess.run(["scp", "-q", "-r"] + ["%s:%s/out/%s" % (gm_remote.HOSTS[MACHINE], base, f) for f in ("map.json", "summary.txt", "routes.txt", "shots")]
                       + [str(dest)], capture_output=True, text=True, timeout=600, creationflags=0x08000000)
    if q.returncode == 0:
        mark.write_text(str(time.time()))
        return dest
    return None


def latest_map(game):
    """The newest map that came back: (folder, map dict) or (None, None)."""
    root = local_dir(game)
    maps = sorted(root.glob("*/map.json"), key=lambda p: -p.stat().st_mtime) if root.is_dir() else []
    for p in maps:
        try:
            return p.parent, json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
    return None, None


def words(nodes, n):
    out = []
    while n.get("parent") is not None:
        out.append("wait" if n["via"] == "wait" else n["via"])
        n = nodes[n["parent"]]
    return ", ".join(reversed(out)) or "start of the game"


def info(game):
    """What the Automap box shows: can it start, the running run, the last run and the map that came back."""
    ok, why, det = eligibility(game)
    out = {"ok": ok, "why": why, "det": det, "active": None, "last": None, "map": None, "shown": ""}
    try:
        gm_remote.refresh(game["id"])
    except (OSError, ValueError):
        pass
    runs = [r for r in gm_runs.runs_for(game["id"]) if r["step"] == STEP]
    for r in runs[:1]:
        r = dict(r, tail=gm_runs.tail(r), stages=gm_remote.verdicts(r, SAYS))
        out["active" if r["state"] == "running" else "last"] = r
        if r["state"] in ("finished", "timeout", "stopped"):
            fetch(game, r)
    if ok:
        try:
            out["shown"] = command(game)[1]
        except (ValueError, OSError) as e:
            out.update(ok=False, why=str(e))
    d, m = latest_map(game)
    if m:
        ns = m.get("nodes", [])
        out["map"] = {"folder": str(d), "summary": (d / "summary.txt").read_text(encoding="utf-8").splitlines() if (d / "summary.txt").is_file() else [],
                      "screens": [{"id": n["id"], "kind": n["kind"], "status": n["status"], "route": words(ns, n), "shot": bool(n.get("shot")) and (d / n["shot"]).is_file(),
                                   "state": n.get("state", ""), "choices": n.get("choices", {}), "same_as": n.get("same_as")}
                                  for n in ns if n["status"] != "same"],
                      "control": [n["id"] for n in ns if n["status"] == "control"], "rounds": m.get("rounds", 0),
                      "states_on": "MAGNUS " + str(remote_dir(game, d.name)[1]) + "/out/states"}
    return out


def shot(game, n):
    """One screenshot of the newest map: PNG bytes."""
    d, m = latest_map(game)
    nd = next((x for x in (m or {}).get("nodes", []) if x["id"] == int(n)), None)
    if not nd or not nd.get("shot"):
        raise ValueError("no such screenshot")
    return (d / nd["shot"]).read_bytes()
