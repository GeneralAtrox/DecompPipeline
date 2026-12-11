"""Game Monitor: step 1 (Onboard): can it start, the exact command a click runs, and the result read from the tool's own verdict files.

Nearest existing: tools/AutoOnboard/autoonboard.py - that IS the onboarding; this file only builds its command line and reads its
.work/onboard/<stage>.json verdicts. It writes no second copy of any stage.
"""
import json
import os
import re
import sys
from pathlib import Path

import gm_hosts
import gm_prompt

KIT = Path(__file__).resolve().parents[3]
TOOL = KIT / "tools" / "AutoOnboard" / "autoonboard.py"
STAGES = ["project", "machine", "disc", "extract", "census", "symbols"]  # the six that decide whether Onboard is done
EXTRA = ["window"]  # also run by "--until window", shown once it has a verdict, never counted: a game onboarded before it stays done
SAYS = {"project": "game folder and git", "machine": "this machine's build settings", "disc": "reads the disc", "extract": "pulls out the game's files",
        "census": "lists every function", "symbols": "finds the game's names", "window": "makes the empty game window"}
CONS = {"Dreamcast": "dreamcast", "Saturn": "saturn", "GameCube": "gamecube", "Xbox 360": "xbox360", "Xbox": "xbox"}
SUFFIX = {"dreamcast": (".gdi", ".cue"), "saturn": (".cue", ".iso", ".bin"), "gamecube": (".iso", ".gcm", ".rvz", ".wia", ".ciso"), "xbox360": (".iso", ".xex"), "xbox": (".iso", ".xbe")}
# gm_srvcons.QUEUE adds, per console: the packed discs the tool itself opens (an Xbox 360 .7z) and disc files with no suffix (an Arcade package)
HOLD = gm_hosts.HOLD  # laptop2.hold (gm_hosts.py: which machine has a hold file)
AGAIN = ("It keeps everything already there and only redoes what is not done; nothing is deleted. The records of later steps are marked out of date, and an unfinished one is set aside in the game's .work/onboard/history folder. On a game set up by hand it may read "
         "the disc again into a new folder (several GB) and list every function again (hours).")
LIMIT = 2900 * 2  # seconds the helper lets one run last (the tool's own stages are bounded inside it)


def disc_seen(game):
    """The disc the tool itself read (.work/onboard/disc.json, status ok) or an earlier run was given with --disc, if it still exists, else None.
    A disc picked in the wizard is only ever on the command line, so LOCATIONS.md can say "not filled in yet" for a game whose disc was read."""
    try:
        v = json.loads((Path(game["dir"]) / ".work" / "onboard" / "disc.json").read_text(encoding="utf-8"))
        img = (v.get("paths") or {}).get("image")
        if v.get("status") == "ok" and img and os.path.exists(img):
            return img
    except (OSError, ValueError, KeyError, TypeError):
        pass
    d = __import__("gm_wait").new_disc(game)  # a new game: the disc it was made from (the wizard's pick, or Add several games')
    if d and os.path.exists(d):
        return d
    for w in __import__("gm_wait").waits():  # pressed in the wizard while its machine was busy: the disc it was given
        if w["gid"] == game["id"] and w.get("disc") and os.path.exists(w["disc"]):
            return w["disc"]
    try:
        import gm_runs
        for r in gm_runs.runs_for(game["id"]):
            a = [str(x) for x in r.get("argv") or []]
            if "--disc" in a[:-1] and os.path.exists(a[a.index("--disc") + 1]):
                return a[a.index("--disc") + 1]
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def disc_of(game):
    """The disc recorded in the game's LOCATIONS.md for the Main laptop (a path that exists), else the one the tool or an earlier run used, or None."""
    p = game.get("locations")
    if not p or not os.path.exists(p):
        return disc_seen(game)
    text, mach, base, col = Path(p).read_text(encoding="utf-8", errors="replace"), None, Path(game["dir"]), None
    suf = SUFFIX.get(CONS.get(game["console"], ""), ()) + tuple(__import__("gm_srvcons").of(game["console"]).get("opens", ()))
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
    return disc_seen(game)


def disc_for(game):
    """A queue's game added with no disc named: the recorded one (disc_of), else the first disc or packed disc in its own folder."""
    return disc_of(game) or __import__("gm_srvbatch")._fresh(game["dir"], SUFFIX.get(CONS.get(game["console"], ""), ()))


def remote_dp():
    import gm_settings
    return gm_settings.remote_dp()


def command(game, machine, remote_project=None, disc=None):
    """(argv, shown) for this game on this machine, as the tool wants it. Raises ValueError with the plain reason when it cannot be built."""
    con = CONS.get(game["console"])
    if not con:
        raise ValueError("The kit's onboarding tool cannot do %s games." % game["console"])
    disc = disc or disc_of(game)  # a disc the wizard listed, or the one LOCATIONS.md records
    argv = [sys.executable, str(TOOL), "--project", game["dir"], "--console", con, "--name", game["name"], "--until", "window"]
    if disc:
        argv += ["--disc", disc]
    return where_to_run(argv, machine, remote_project)


def where_to_run(argv, machine, remote_project=None):
    """Adds the machine part (the same for every step that calls autoonboard.py) and returns (argv, shown)."""
    if machine == "Main laptop":
        argv += ["--here", "--user-started"]  # he started it from this page: the tool lets the heavy stages run, below normal priority
    else:
        dp = gm_hosts.dp_of(machine)  # a built-in machine: machines.local.json onboard_remote_dp; an added one: its own kit folder
        if not dp:
            raise ValueError("Where the onboarding copy of DecompPipeline lives on %s is not recorded (the tool's --remote-dp, or "
                             "onboard_remote_dp in machines.local.json), so it cannot run there yet." % machine)
        if not remote_project:
            raise ValueError("The game's folder on %s is not recorded in its LOCATIONS.md (the tool needs --remote-project)." % machine)
        argv += ["--host", gm_hosts.host_of(machine), "--remote-project", remote_project, "--remote-dp", dp, "--dedicated"]  # he picked this machine: the run may use all of it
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
    """The game's folder on machine m as its LOCATIONS.md records it, or None (the same reading the prompt's PROJECT line uses).
    A machine he added: its games folder with the game's place under Integrations (gm_hosts.game_dir_on)."""
    if gm_hosts.is_added(m):  # the folder its Onboard ran in there (its verdicts), so a later check naming another games folder never moves a game in flight
        there, d = gm_hosts.onboarded_on(game)
        return d if there == m and d else gm_hosts.game_dir_on(game, m)
    for e in (game.get("loc") or {}).get(m, []):
        if (re.search(r"project|checkout|clone|new work goes in|workspace", e["what"], re.I) and not re.search(r"absent|removed|no ", e["what"], re.I)
                and "..." not in e["path"] and "dpwork" not in e["path"]):
            return e["path"]
    there, d = gm_hosts.onboarded_on(game)  # its Onboard ran there over ssh: the folder the tool's verdicts name
    return d if there == m else None


def is_new(game):
    """No onboarding stage has run for this game yet, here or on another machine (its verdicts come back here)."""
    return state_from(verdicts(game)) is None if game.get("dir") else True


def coverage_seed(game):
    """True when this laptop holds the game's lean workspace from an AWS coverage run (decomp/project.json, no Ghidra project:
    onboard_seed_sync.is_lean), which a boot on another machine sends there once."""
    ao = str(KIT / "tools" / "AutoOnboard")
    if ao not in sys.path:
        sys.path.append(ao)
    import onboard_seed_sync
    return bool(game.get("dir")) and onboard_seed_sync.is_lean(Path(game["dir"]) / "decomp")


def step_path(game, m, step=None):
    """remote_path, and for the boot (step 2) on laptop2 of a game whose LOCATIONS.md has no workspace row there while this laptop
    holds its coverage workspace (coverage_seed), the folder a new game gets there (gm_hosts.new_game_dir): the boot's sync sends
    the lean workspace and the disc there (onboard_seed_sync), so no Onboard on laptop2 comes first."""
    p = remote_path(game, m)
    if p or step != 2 or m != "laptop2" or not coverage_seed(game):
        return p
    return gm_hosts.new_game_dir(game, "laptop2")


def onboard_path(game, m):
    """remote_path, and for a new game the folder its Onboard makes there (Onboard is the step that sets a game up on a machine).
    A new game counts as new until its Onboard has run on another machine: while its first Onboard runs, the stages it already
    finished are not a home elsewhere (2026-12-07, the route check: the step's page answer failed right after the wizard's start)."""
    there = gm_hosts.onboarded_on(game)[0]
    return remote_path(game, m) or (gm_hosts.new_game_dir(game, m) if m != "Main laptop" and (is_new(game) or there in (None, m)) else None)


def picks(game, disc=None, cmd=None, step=None):
    """Machines to offer: [{m, ok, why}], the default first. A held laptop2 or an unrecorded remote says so plainly.
    cmd: another step's command builder with the same arguments (Raw C and Boot reuse this); step: its number (step_path)."""
    ob = cmd is None  # Onboard itself: every machine is listed, each with one true reason when it cannot take it
    cmd, where = cmd or command, onboard_path if cmd is None else (lambda g, m: step_path(g, m, step))
    first = gm_prompt.machine(game["console"])
    out, rest = [], [n for n in gm_hosts.names() if n not in (first, "Main laptop") and not gm_hosts.is_added(n)] if ob else []
    for m in ([first, "Main laptop"] if first != "Main laptop" else ["Main laptop"]) + rest + gm_hosts.added_names():  # then the machines he added
        if gm_hosts.on_hold(m):
            out.append({"m": m, "ok": False, "why": "%s is on hold, so nothing runs there." % m})
            continue
        if ob and gm_hosts.no_bios(m, game["console"]):
            out.append({"m": m, "ok": False, "why": "%s has no %s BIOS, so %s games are set up on %s." % (m, game["console"], game["console"], first)})
            continue
        off = gm_hosts.offer(game, m) if gm_hosts.is_added(m) else None  # not set up yet, or the game's files are on another machine
        if off:
            out.append(off)
            continue
        try:
            cmd(game, m, where(game, m), disc)
            out.append(dict({"m": m, "ok": True, "why": ""}, **({"autostop": True} if gm_hosts.stops(m) else {})))
        except ValueError as e:  # plain words on screen, the tool's own terms under Details
            plain = ("It cannot run on this laptop yet." if m == "Main laptop" else "The app does not know where the kit is on %s yet." % m if "DecompPipeline lives" in str(e) else str(e) if "cannot do" in str(e)
                     else "%s is on, but this game is not set up there yet, so this step cannot run there." % m)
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
            out.append({"stage": s, "say": says.get(s, s), "status": v.get("status", "none"), "message": v.get("message", ""), "at": v.get("at", ""), "was": v.get("was", ""),
                        "missing": v.get("missing") or [], "supply": v.get("supply") or ""})
        except (OSError, ValueError):
            out.append({"stage": s, "say": says.get(s, s), "status": "none", "message": "", "at": ""})
    return out


def verdicts(game, since=0):
    """The six stages from the tool's verdict files, then each EXTRA stage that has a verdict (marked extra)."""
    extra = [dict(x, extra=True) for x in read_stages(game, EXTRA, SAYS, since, keep_done=True) if x["status"] != "none"]
    return read_stages(game, STAGES, SAYS, since, keep_done=True) + extra


def state_from(stages):
    """done / failed / part from the six verdicts (extras left out), or None when none of them ran."""
    st = [x["status"] for x in stages if not x.get("extra")]
    if all(x == "ok" or x == "not-applicable" for x in st):
        return "done"
    if "error" in st:
        return "failed"
    return "part" if any(x != "none" for x in st) else None
