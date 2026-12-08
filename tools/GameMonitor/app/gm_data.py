"""Game Monitor: reads the real games and consoles (read-only).

Sources: Base/data/catalogue.json, the folders under Integrations/<console>/<game>, each game's progress.json and LOCATIONS.md.
Nearest existing: Base/scripts launcher catalogue reader (PowerShell, no console folders) - it does not list folders, progress or LOCATIONS.md.
"""
import json
import re
from pathlib import Path

import gm_settings

ROOT = gm_settings.path("phangrade")  # machines.local.json game_monitor
CATALOGUE = ROOT / "Base" / "data" / "catalogue.json"
INTEG = gm_settings.path("integrations")
# Folders that are not games, and games the user said are not listed (Power Stone 1, every PS2 folder).
NOT_GAMES = {"pdbs", "play", "bios", "reference", "spawn_clean", "spawn_stage", "powerstone1"}
NOT_CONSOLES = {"ps2"}
CONSOLE_NAME = {"dreamcast": "Dreamcast", "segasaturn": "Saturn", "xbox360": "Xbox 360", "gamecube": "GameCube", "xbox": "Xbox", "arcade": "Arcade"}
BIOS_CONSOLES = {"Saturn", "Dreamcast"}  # the usual build machine is laptop2 for these, MAGNUS for the rest (as in the mockup)


def norm(s):
    return re.sub(r"[^a-z0-9]", "", s.lower())


def read_json(p):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None


def parse_locations(path):
    """{machine: [{what, path}]} from the backticked absolute paths in a LOCATIONS.md, or None if there is none."""
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    out, mach = {}, None
    for line in text.splitlines():
        if line.startswith("## "):
            h = line.lower()
            mach = "Main laptop" if "main laptop" in h else "laptop2" if "laptop2" in h else "MAGNUS" if "magnus" in h else None
            continue
        if not mach:
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")] if line.startswith("|") else [line.lstrip("- ").strip()]
        for m in re.findall(r"`([A-Za-z]:\\[^`]+)`", line):
            out.setdefault(mach, []).append({"what": re.split(r"\s*\(", re.sub(r"[`*]", "", cells[0]))[0][:70], "path": m})
    return out


def console_dirs():
    return sorted(d for d in INTEG.iterdir() if d.is_dir() and d.name.lower() not in NOT_CONSOLES) if INTEG.exists() else []


def load():
    """All consoles and games. Nothing here is written back."""
    cat = (read_json(CATALOGUE) or {}).get("games", [])
    consoles, games, used = [], [], set()
    new = {str(n.get("dir") or "").lower(): n for n in __import__("gm_wait").new_games()}  # the wizard's and the queue's new games, by folder
    for cd in console_dirs():
        cname = CONSOLE_NAME.get(cd.name.lower(), cd.name)
        loc_c = cd / "LOCATIONS.md"
        con = {"name": cname, "folder": cd.name, "path": str(cd), "locations": str(loc_c) if loc_c.exists() else "", "games": []}
        for gd in sorted(p for p in cd.iterdir() if p.is_dir()):
            if gd.name.lower() in NOT_GAMES or gd.name.lower().startswith("mednafen"):
                continue
            n = norm(gd.name)
            ce = next((c for c in cat if norm(c["platform"]) == norm(cname) or CONSOLE_NAME.get(norm(c["platform"])) == cname
                       if (norm(Path(c["folder"]).name) == n or norm(c["title"]) == n
                           or (len(n) > 5 and norm(Path(c["folder"]).name).startswith(n)))), None)
            prog_p, loc_p = gd / "progress.json", gd / "LOCATIONS.md"
            if not (ce or prog_p.exists() or loc_p.exists()):
                continue  # a folder with nothing that marks it as a game
            if ce:
                used.add(ce["id"])
            # Display name: catalogue title, progress.json, the name the onboarding tool recorded (the user's typed name; the folder name
            # may not carry it, "&" is written "and" there), then the folder name. A game with no catalogue entry has its id from the
            # recorded name, else the folder name (progress.json's name is not used: Dragon Force II keeps f-dragonforce2).
            rec = (read_json(gd / ".work" / "onboard" / "project.json") or {}).get("name") or (new.get(str(gd).lower()) or {}).get("name")  # a record set aside: the name it was queued under
            name = ce["title"] if ce else (read_json(prog_p) or {}).get("game") or rec or gd.name
            gid = ce["id"] if ce else "f-" + norm(rec or gd.name)
            g = {"id": gid, "name": name, "console": cname,
                 "dir": str(gd), "catalogue": bool(ce), "repo": ce.get("repository", "") if ce else "",
                 "progress": read_json(prog_p) if prog_p.exists() else None, "locations": str(loc_p) if loc_p.exists() else "",
                 "loc": parse_locations(loc_p) if loc_p.exists() else None}
            games.append(g)
            con["games"].append(gid)
        consoles.append(con)
    for ce in cat:  # in the catalogue but no folder found
        if ce["id"] not in used and norm(ce["title"]) not in {norm(g["name"]) for g in games}:
            games.append({"id": ce["id"], "name": ce["title"], "console": CONSOLE_NAME.get(norm(ce["platform"]), ce["platform"]), "dir": "",
                          "catalogue": True, "repo": ce.get("repository", ""), "progress": None, "locations": "", "loc": None})
            for c in consoles:
                if c["name"] == games[-1]["console"]:
                    c["games"].append(ce["id"])
    seen = {g["id"] for g in games} | {g["dir"].lower() for g in games if g["dir"]}
    for n in __import__("gm_wait").new_games():  # started or queued from the wizard, before its folder marks it as a game (gm_wait.py)
        if n["id"] not in seen and n["dir"].lower() not in seen and Path(n["dir"]).is_dir():
            games.append(dict(n, catalogue=False, repo="", progress=None, locations="", loc=None))
            for c in consoles:
                if c["name"] == n["console"]:
                    c["games"].append(n["id"])
    return {"consoles": [c for c in consoles if c["games"]], "games": games, "settings": gm_settings.problem()}
