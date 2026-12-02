"""Game Monitor: step 1 (Onboard): can it start, the exact command a click runs, and the result read from the tool's own verdict files.

Nearest existing: tools/AutoOnboard/autoonboard.py - that IS the onboarding; this file only builds its command line and reads its
.work/onboard/<stage>.json verdicts. It writes no second copy of any stage.
"""
import json
import os
import re
import sys
from pathlib import Path

import gm_prompt

KIT = Path(__file__).resolve().parents[3]
TOOL = KIT / "tools" / "AutoOnboard" / "autoonboard.py"
STAGES = ["project", "machine", "disc", "extract", "census", "symbols"]  # the six that "--until symbols" covers
SAYS = {"project": "game folder and git", "machine": "this machine's build settings", "disc": "reads the disc", "extract": "pulls out the game's files",
        "census": "lists every function", "symbols": "finds the game's names"}
CONS = {"Dreamcast": "dreamcast", "Saturn": "saturn", "GameCube": "gamecube", "Xbox 360": "xbox360"}
SUFFIX = {"dreamcast": (".gdi", ".cue"), "saturn": (".cue", ".iso", ".bin"), "gamecube": (".iso", ".gcm", ".rvz", ".wia", ".ciso"), "xbox360": (".iso", ".xex")}
HOLD = Path(os.path.expanduser("~")) / ".claude" / "hooks" / "laptop2.hold"
AGAIN = ("It keeps everything already there and only redoes what is not done; nothing is deleted or overwritten. On a game set up by hand it may read "
         "the disc again into a new folder (several GB) and list every function again (hours).")
LIMIT = 2900 * 2  # seconds the helper lets one run last (the tool's own stages are bounded inside it)


def disc_of(game):
    """The disc recorded in the game's LOCATIONS.md for the Main laptop (a path that exists), or None."""
    p = game.get("locations")
    if not p or not os.path.exists(p):
        return None
    text, mach, base, col = Path(p).read_text(encoding="utf-8", errors="replace"), None, Path(game["dir"]), None
    suf = SUFFIX.get(CONS.get(game["console"], ""), ())
    for line in text.splitlines():
        if line.startswith("## "):
            mach, col = ("main" if "main laptop" in line.lower() else "other"), None
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")] if line.startswith("|") else None
        if cells and mach is None and any(c.lower().startswith("main laptop") for c in cells):
            col = next(i for i, c in enumerate(cells) if c.lower().startswith("main laptop"))  # a table with one column per machine
            continue
        if (mach != "main" and col is None) or not re.search(r"disc|\.iso|\.cue|\.gdi", line, re.I):
            continue
        part = cells[col] if col is not None and cells and len(cells) > col else line
        for m in re.findall(r"`([^`]+)`", part):
            m = m.replace("<main folder>\\", "")
            if "*" in m or not m.lower().endswith(suf):
                continue
            c = Path(m) if re.match(r"[A-Za-z]:\\", m) else base / m
            if c.exists():
                return str(c)
    return None


def remote_dp():
    import gm_settings
    return gm_settings.remote_dp()


def command(game, machine, remote_project=None, disc=None):
    """(argv, shown) for this game on this machine, as the tool wants it. Raises ValueError with the plain reason when it cannot be built."""
    con = CONS.get(game["console"])
    if not con:
        raise ValueError("The kit's onboarding tool cannot do %s games." % game["console"])
    disc = disc or disc_of(game)  # a disc the wizard listed, or the one LOCATIONS.md records
    argv = [sys.executable, str(TOOL), "--project", game["dir"], "--console", con, "--name", game["name"], "--until", "symbols"]
    if disc:
        argv += ["--disc", disc]
    return where_to_run(argv, machine, remote_project)


def where_to_run(argv, machine, remote_project=None):
    """Adds the machine part (the same for every step that calls autoonboard.py) and returns (argv, shown)."""
    if machine == "Main laptop":
        argv += ["--here", "--user-started"]  # he started it from this page: the tool lets the heavy stages run, below normal priority
    else:
        dp = remote_dp()
        dp = dp.get(machine.lower()) if isinstance(dp, dict) else dp  # machines.local.json: {"laptop2": path, "magnus": path}
        if not dp:
            raise ValueError("Where the onboarding copy of DecompPipeline lives on %s is not recorded (the tool's --remote-dp, or "
                             "onboard_remote_dp in machines.local.json), so it cannot run there yet." % machine)
        if not remote_project:
            raise ValueError("The game's folder on %s is not recorded in its LOCATIONS.md (the tool needs --remote-project)." % machine)
        argv += ["--host", machine.lower(), "--remote-project", remote_project, "--remote-dp", dp]
    return argv, "py -3.12 " + " ".join('"%s"' % a if " " in a else a for a in argv[1:] if a != sys.executable)


def eligibility(game, disc=None):
    """(ok, plain reason, job for 'Copy prompt' or None). Off means: console not supported, or disc not recorded."""
    if not game.get("dir"):
        return False, "This game has no folder on the main laptop yet.", "find", ""
    if game["console"] not in CONS:
        return False, "The app cannot onboard %s games yet." % game["console"], "console", "autoonboard.py has no --console for %s." % game["console"]
    if not (disc or disc_of(game)):
        return (False, "No disc is recorded for this game, so there is nothing to read.", "disc",
                "No existing disc image path under the Main laptop section of %s." % (game.get("locations") or "its LOCATIONS.md (there is none)"))
    return True, "", None, ""


def remote_path(game, m):
    """The game's folder on machine m as its LOCATIONS.md records it, or None (the same reading the prompt's PROJECT line uses)."""
    for e in (game.get("loc") or {}).get(m, []):
        if (re.search(r"project|checkout|clone|new work goes in|workspace", e["what"], re.I) and not re.search(r"absent|removed|no ", e["what"], re.I)
                and "..." not in e["path"] and "dpwork" not in e["path"]):
            return e["path"]
    return None


def picks(game, disc=None, cmd=None):
    """Machines to offer: [{m, ok, why}], the default first. A held laptop2 or an unrecorded remote says so plainly.
    cmd: another step's command builder with the same arguments (Raw C and Boot reuse this)."""
    cmd = cmd or command
    first = gm_prompt.machine(game["console"])
    out = []
    for m in ([first, "Main laptop"] if first != "Main laptop" else ["Main laptop"]):
        if m == "laptop2" and HOLD.exists():
            out.append({"m": m, "ok": False, "why": "laptop2 is on hold, so nothing runs there."})
            continue
        try:
            cmd(game, m, remote_path(game, m), disc)
            out.append({"m": m, "ok": True, "why": ""})
        except ValueError as e:  # plain words on screen, the tool's own terms under Details
            plain = ("%s is on, but this game is not set up there yet, so this step cannot run there." % m) if m != "Main laptop" else "It cannot run on this laptop yet."
            out.append({"m": m, "ok": False, "why": plain, "det": str(e)})
    return out


def read_stages(game, names, says, since=0, keep_done=False):
    """Stages from the tool's verdict files: [{stage, say, status, message, at}], status ok / error / partial / stale / none.
    keep_done (Onboard only): a stage finished by an earlier run still counts. The tool skips a stage that is already done and
    leaves its verdict file as it was, so a run that continued an earlier one used to read as "not reached" for those stages."""
    d, out = Path(game["dir"]) / ".work" / "onboard", []
    for s in names:
        try:
            old = (d / (s + ".json")).stat().st_mtime < since - 5
            v = json.loads((d / (s + ".json")).read_text(encoding="utf-8"))
            if old and not (keep_done and v.get("status") in ("ok", "not-applicable")):
                raise OSError("older than this run")
            out.append({"stage": s, "say": says.get(s, s), "status": v.get("status", "none"), "message": v.get("message", ""), "at": v.get("at", "")})
        except (OSError, ValueError):
            out.append({"stage": s, "say": says.get(s, s), "status": "none", "message": "", "at": ""})
    return out


def verdicts(game, since=0):
    """The six stages from the tool's verdict files."""
    return read_stages(game, STAGES, SAYS, since, keep_done=True)


def state_from(stages):
    """done / failed / part from the six verdicts, or None when none of them ran."""
    st = [x["status"] for x in stages]
    if all(x == "ok" or x == "not-applicable" for x in st):
        return "done"
    if "error" in st:
        return "failed"
    return "part" if any(x != "none" for x in st) else None
