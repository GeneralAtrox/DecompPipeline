"""Game Monitor: which machine holds each live game's inputs for steps 2-4 and 6, and the command agents used there, as the game's own
records say (LOCATIONS.md, handover notes, the card scripts). Each recorded path is checked against the file that records it: a record that
no longer says it is not used. laptop2's and MAGNUS's folders moved under Phangrade on 2026-11-12/13 (MOVE_STATUS.md); old paths are mapped.
Paths are written with {projects} / {dpx}: that machine's roots in machines.local.json game_monitor "machines".

Nearest existing: gm_onboard.remote_path (reads one "project folder" line per machine from LOCATIONS.md) - it cannot tell a translation
workspace from a regress copy, or which card script ran the judge; the records below name the file each fact comes from.
"""
import re
from pathlib import Path

import gm_onboard
import gm_remote
import gm_settings

MOVES = {"laptop2": [(r"{projects}\ToyCommander", r"{projects}\Phangrade\Integrations\DreamCast\ToyCommander"),
                     (r"{projects}\Spawn", r"{projects}\Phangrade\Integrations\DreamCast\Spawn In the Demon's Hand"),
                     (r"{projects}\SegaSaturn", r"{projects}\Phangrade\Integrations\SegaSaturn"),
                     (r"{projects}\GameCube", r"{projects}\Phangrade\Integrations\GameCube"),
                     (r"{projects}\DreamCast", r"{projects}\Phangrade\Integrations\DreamCast")],
         "MAGNUS": [(r"{projects}\ToyCommander", r"{projects}\Phangrade\Integrations\DreamCast\ToyCommander"),
                    (r"{projects}\PowerStone2", r"{projects}\Phangrade\Integrations\DreamCast\PowerStone2")]}
LIVE_NAME = {"toycommander": "ToyCommander", "powerstone2": "PowerStone2", "spawn": "Spawn"}  # live_push.py GAMES

# step (0-based) -> the record. src: the file (relative to the game folder) that must still contain every recorded path.
REC = {
    "toycommander": {
        6: {"m": "laptop2", "live": r"{projects}/DreamCast/live", "src": r".work\bonus\push\push_bonus.py"}},
    "powerstone2": {
        1: {"m": "laptop2", "tool": "judge", "con": "dreamcast_sh4", "jobs": 10, "ws": r"{projects}\PowerStone2\.work\ws\recheck-ps2\decomp\main",
            "src": "LOCATIONS.md", "cmd": r".work\ps2-regen285\job.py"},
        6: {"m": "laptop2", "live": r"{projects}\DreamCast\live", "src": "LOCATIONS.md"}},
    "spawn": {
        6: {"m": "laptop2", "live": r"{projects}\Phangrade\Integrations\DreamCast\live", "src": "LOCATIONS.md"}},
    "arcadia": {
        1: {"m": "laptop2", "tool": "judge", "con": "gamecube_ppc", "jobs": 8, "ws": r"{projects}\GameCube\.work\gc100\ws", "src": "LOCATIONS.md",
            "cmd": r".work\gc100\HANDOVER.md"}},
    "f-dragonforce2": {
        1: {"m": "laptop2", "tool": "backlog", "ws": r"{projects}\SegaSaturn\.work\saturn\ws-btl", "src": "LOCATIONS.md"}},
    "dragonforce": {
        1: {"m": "MAGNUS", "tool": "onboard", "remote": "{dpx}/DragonForce/auto", "src": "LOCATIONS.md"},
        2: {"m": "MAGNUS", "tool": "onboard", "remote": "{dpx}/DragonForce/auto", "flags": "--pointers off --overlays off --fallback on", "src": "LOCATIONS.md"}},
    "saturnbomberman": {
        1: {"m": "MAGNUS", "tool": "onboard", "remote": "{dpx}/SaturnBomberman/auto", "src": r".work\auto\HANDOVER.md"},
        2: {"m": "MAGNUS", "tool": "onboard", "remote": "{dpx}/SaturnBomberman/auto", "src": r".work\auto\HANDOVER.md"}},
}
# laptop2's clones live_push.py takes (--game, --dp, --port), checked 2026-11-27 over ssh: each exists there, and a missing one stops the job with a
# plain reason (gm_remote.start "need"). Spawn has none there (only bundles in its spawn-fe), so its Go live waits for an agent's record.json.
# A go-live record.json beside the game's .work (gm_golive) overrides them for a new build; these are the live line's last-pushed clones.
_DC = r"{projects}\Phangrade\Integrations\DreamCast"
CLONES = {"toycommander": {"game_repo": _DC + r"\ToyCommander\.work\tc-fe\game", "dp_repo": _DC + r"\ToyCommander\.work\tc-fe\kit",
                           "port_copy": _DC + r"\ToyCommander\.work\bots16\portcopy"},
          "powerstone2": {"game_repo": r"{projects}\PowerStone2\.work\ps2-fe\game", "dp_repo": r"{projects}\PowerStone2\.work\ps2-fe\kit",
                          "port_copy": r"{projects}\PowerStone2\.work\ps2-fe\pushport"}}
NO_BUILD = {"arcadia", "f-dragonforce2"}  # no build of the port is recorded (progress.json / LOCATIONS.md)
ROW = "translation workspace"  # the LOCATIONS.md row (its first cell) naming where translate and judge run for the Game Monitor


def _norm(s):
    return str(s).lower().replace("/", "\\").rstrip("\\")


def moved(machine, p):
    for old, new in MOVES.get(machine, []):
        old, new = gm_settings.expand(machine, old), gm_settings.expand(machine, new)
        if not old or not new:
            continue
        if _norm(p).startswith(_norm(old) + "\\") or _norm(p) == _norm(old):
            return new + str(p).replace("/", "\\")[len(old):]
    return str(p).replace("/", "\\") if re.match(r"[A-Za-z]:", str(p)) and "\\" in str(p) else str(p)


def ws_row(game, machine):
    """The translation workspace the game's LOCATIONS.md records on that machine (its "Translation workspace" row), or None."""
    for e in (game.get("loc") or {}).get(machine, []):
        if e["what"].strip().lower().startswith(ROW):
            return e["path"].rstrip("\\")
    return None


def _rec(game, step):
    """REC's entry; else, for step 2, the LOCATIONS.md row: translate_backlog --record on that workspace."""
    r = (REC.get(game["id"]) or {}).get(step)
    if r or step != 1:
        return r
    for m in gm_remote.HOSTS:
        ws = ws_row(game, m) if game.get("dir") else None
        if ws:
            return {"m": m, "tool": "backlog", "ws": ws, "src": "LOCATIONS.md"}
    return None


def record(game, step):
    """The record for this game and step, with its paths checked against its source file; None when there is none or it no longer holds."""
    r = _rec(game, step)
    if not r or r.get("off"):
        return r
    r = dict(r)
    for k in ("ws", "remote", "live"):
        if r.get(k):
            r[k] = gm_settings.expand(r["m"], r[k])
            if not r[k]:
                return None  # that machine's root is not in the settings
    try:
        text = _norm((Path(game["dir"]) / r["src"]).read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return None
    for k in ("ws", "remote", "live", "flags"):
        if r.get(k) and _norm(r[k]) not in text:
            return None
    return r


def work_of(ws):
    """The remote game's .work for a workspace path (where the log and outputs go)."""
    i = ws.lower().find("\\.work\\")
    return ws[:i + 6] if i >= 0 else ws + "\\.work"


def _remote(r, machine, argv, need, work, why):
    jr = ["{py}", "tools/jobreg.py", "run", "--why", why, "--", "{py}", "tools/bounded.py", str(gm_remote.LIMIT - 100), "--"]
    return {"kind": "remote", "argv": jr + argv, "cwd": gm_remote.dp_of(machine), "work": work, "need": need, "env": {}, "limit": gm_remote.LIMIT,
            "src": r["src"]}


def job(game, step, machine):
    """The job for this machine, or None when the records give none there. Raises ValueError (plain words) when it is recorded but cannot run."""
    r = record(game, step)
    if not r or r.get("off") or r["m"] != machine:
        return None
    why = gm_remote.off_reason(machine) if machine in gm_remote.HOSTS else ""
    if why:
        raise ValueError(why)
    if r.get("tool") in ("backlog", "judge"):
        ws = moved(machine, r["ws"])
        work = work_of(ws)
        out = work + "\\gm-runs\\"
        if r["tool"] == "backlog":
            argv = ["{py}", "tools/translate_backlog.py", "--project", ws, "--record", "--json", out + "rawc-translate.json", "--rows", out + "rawc-rows.tsv"]
        else:
            argv = ["{py}", "targets/%s/translator/tools/dp_judge.py" % r["con"], "--ws", ws, "--out", out + "judge", "--all", "--jobs", str(r["jobs"])]
        j = _remote(r, machine, argv, [ws + "\\project.json", ws + "\\harness"], work,
                    "translate and judge %s on %s (Game Monitor step 2)" % (game["name"], machine))
        j["fetch"] = {"ws": ws, "json": out + "rawc-translate.json" if r["tool"] == "backlog" else None, "route": "step 2"}  # gm_trrun.after_run
        j["shown"] = gm_remote.shown(machine, j)
        return j
    if r.get("tool") == "onboard":  # the onboarding tool's own --host path: it syncs and waits on the remote machine itself
        auto = dict(game, dir=str(Path(game["dir"]) / ".work" / "auto"))
        con = gm_onboard.CONS[game["console"]]
        argv = [gm_onboard.sys.executable, str(gm_onboard.TOOL), "--project", auto["dir"], "--console", con, "--name", game["name"]]
        argv += ["--from", "translate", "--until", "gaps", "--partial-again", "0"] if step == 1 else ["--only", "boot"] + r.get("flags", "").split()
        argv, shown = gm_onboard.where_to_run(argv + ["--seconds", "2700"], machine, r["remote"])
        return {"kind": "local", "argv": argv, "shown": shown, "project": auto, "src": r["src"]}
    return None


def machines(game, step):
    r = record(game, step)
    return [r["m"]] if r and not r.get("off") else []


def game_for(game, step):
    """The game as the onboarding tool knows it for this step: its .work/auto project when the records run the tool there."""
    r = record(game, step)
    return dict(game, dir=str(Path(game["dir"]) / ".work" / "auto")) if r and r.get("tool") == "onboard" else game


def picks(game, step, base):
    """The machines the step offers: only the recorded machine when the records name one (on, or off with its plain reason), else base."""
    out = []
    for m in machines(game, step):
        try:
            job(game, step, m)
            out.append({"m": m, "ok": True, "why": ""})
        except ValueError as e:
            out.append({"m": m, "ok": False, "why": str(e)})
    return out or base


def off(game, step):
    """(plain reason, job, details) when the records say this step cannot run for this game; None otherwise."""
    r = (REC.get(game["id"]) or {}).get(step)
    if r and r.get("off"):
        return r["off"], r.get("job"), r.get("det", "")
    if step == 2 and game["id"] in NO_BUILD:
        return "This game has no build to boot yet.", "boot-build", "No port build is recorded in its LOCATIONS.md or progress.json."
    return None


def details(game, step):
    """For agents: where the record came from."""
    r = _rec(game, step)
    if not r or r.get("off"):
        return ""
    ok = record(game, step) is not None
    return "Recorded in %s%s%s." % (Path(game["dir"]) / r["src"], "" if ok else " (that file no longer says it, so it is not used)",
                                     ("; the command as agents ran it: " + str(Path(game["dir"]) / r["cmd"])) if r.get("cmd") else "")


def live_root(game):
    """(laptop2's live folder holding live_push.py, source file) as the game's records say, or (None, '')."""
    r = record(game, 6)
    return (moved("laptop2", r["live"]), r["src"]) if r and r.get("live") else (None, "")


def clones(game):
    """{"game_repo", "dp_repo", "port_copy"}: laptop2's recorded clones for live_push.py (CLONES), or {} when none are recorded or its root is unset."""
    out = {k: gm_settings.expand("laptop2", v) for k, v in (CLONES.get(game["id"]) or {}).items()}
    return {k: moved("laptop2", v) for k, v in out.items()} if out and all(out.values()) else {}
