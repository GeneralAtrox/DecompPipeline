"""Game Monitor: the "Onboard a new game" wizard's data. Which consoles the kit's onboarding tool supports, which disc folders are waiting to be
onboarded, the console's BIOS line, and games saved as "waiting on console support" (.data/waiting/<id>.json).

Nearest existing: tools/AutoOnboard/onboard_stages.py (CONSOLES, REFUSED) - that is the list; this file only reads it (by parsing the
source, so importing runs nothing) and does not keep a second one. gm_data.py lists games that already have a folder with a marker; this
lists the folders that have a disc image but no marker yet. The run itself is started by the same code as the game page's button.
Read-only on disk except the waiting files. Scans are bounded: depth 4 from the console folder, at most 4000 entries per folder.
"""
import ast
import json
import os
import re
import threading
import time
from pathlib import Path

import gm_data
import gm_onboard
import gm_prompt
import gm_unpack

STAGES_SRC = gm_onboard.KIT / "tools" / "AutoOnboard" / "onboard_stages.py"
DATA = Path(os.environ.get("GM_DATA") or Path(__file__).resolve().parent.parent / ".data") / "waiting"
SKIP_DIRS = {".work", ".git", "node_modules", "__pycache__"}
MAX_DEPTH, MAX_ENTRIES, MAX_IMAGES = 4, 4000, 24
LOCK = threading.Lock()
_CACHE = {"mtime": None, "v": None}


def tool_lists():
    """(CONSOLES, REFUSED, consoles whose launcher entry the tool writes) read from onboard_stages.py without importing it."""
    try:
        m = STAGES_SRC.stat().st_mtime
        if _CACHE["mtime"] == m:
            return _CACHE["v"]
        tree = ast.parse(STAGES_SRC.read_text(encoding="utf-8"))
    except (OSError, SyntaxError, ValueError):
        return {}, {}, set()
    cons, refused, reg = {}, {}, set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name) and n.targets[0].id in ("CONSOLES", "REFUSED"):
            try:
                v = ast.literal_eval(n.value)
            except ValueError:
                continue
            if n.targets[0].id == "CONSOLES":
                cons = v
            else:
                refused = v
        elif (isinstance(n, ast.Call) and getattr(n.func, "id", "") == "Stage" and n.args and isinstance(n.args[0], ast.Constant)
              and n.args[0].value == "register" and isinstance(n.args[-1], ast.Dict)):
            reg = {k.value for k in n.args[-1].keys if isinstance(k, ast.Constant)}
    _CACHE.update(mtime=m, v=(cons, refused, reg))
    return cons, refused, reg


def display(folder):
    return gm_data.CONSOLE_NAME.get(folder.lower(), folder)


def bios_line(folder):
    """The first line of the console's LOCATIONS.md that mentions the BIOS, in plain text, or '' when it says nothing."""
    try:
        text = (gm_data.INTEG / folder / "LOCATIONS.md").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    for line in text.splitlines():
        if re.search(r"bios", line, re.I) and not line.startswith("#"):
            t = re.sub(r"\s*\|\s*", "  ", line.strip().strip("|")).replace("**", "").replace("`", "").lstrip("- ").strip()
            return t if len(t) <= 240 else t[:237] + "..."
    return ""


def consoles():
    """[{name, key, folder, level yes/partial/no, why, det, formats, machine, bios}] from the tool's own lists."""
    cons, refused, reg = tool_lists()
    out = []
    for key, v in cons.items():
        name, lvl = display(v[1]), "yes" if key in reg else "partial"
        why = ("" if lvl == "yes" else "Onboard and Raw C work. The game cannot start yet.")
        det = "" if lvl == "yes" else "The tool writes no launcher entry or Start Game.bat for %s yet (its 'register' stage is not applicable)." % name
        out.append({"name": name, "key": key, "folder": v[1], "level": lvl, "why": why, "det": det, "formats": " ".join(v[2]),
                    "machine": gm_prompt.machine(name), "bios": bios_line(v[1])})
    for key, why in refused.items():
        folder = key.capitalize()
        out.append({"name": display(folder), "key": key, "folder": folder, "level": "no", "why": "%s games cannot be onboarded yet, because the kit has no translator for them." % display(folder),
                    "det": why, "formats": "", "machine": "", "bios": ""})
    return out


def candidates(con, listed_dirs):
    """Folders under the console's Integrations folder that hold a disc image but are not a listed game: [{name, dir, images:[{name, path}]}]."""
    import gm_srvcons
    suf, opens = gm_onboard.SUFFIX.get(con["key"], ()), tuple(gm_srvcons.of(con["folder"]).get("opens", ()))  # and the packed discs the tool opens itself
    root, out = gm_data.INTEG / con["folder"], []
    try:
        kids = sorted(p for p in root.iterdir() if p.is_dir())
    except OSError:
        return out
    for kid in kids:
        n = kid.name.lower()
        if n in gm_data.NOT_GAMES or n.startswith("mednafen") or n.startswith(".") or str(kid).lower() in listed_dirs:
            continue
        imgs, seen, stack = [], 0, [(kid, 2)]  # kid itself is depth 2 under Integrations\<console>
        while stack and seen < MAX_ENTRIES and len(imgs) < MAX_IMAGES:
            d, depth = stack.pop()
            try:
                with os.scandir(d) as it:
                    for e in it:
                        seen += 1
                        if e.is_dir(follow_symlinks=False):
                            if e.name.lower() not in SKIP_DIRS and depth + 1 <= MAX_DEPTH:
                                stack.append((Path(e.path), depth + 1))
                        elif e.name.lower().endswith(suf + opens) or gm_srvcons.package(con["folder"], e.path):
                            imgs.append(e.path)
            except OSError:
                continue
        if imgs:
            imgs.sort(key=lambda p: (suf.index(Path(p).suffix.lower()) if Path(p).suffix.lower() in suf else len(suf), p.lower()))
            out.append({"name": kid.name, "dir": str(kid), "images": [{"name": Path(p).name, "path": p} for p in imgs]})
    return out


def info(world):
    listed = {g["dir"].lower() for g in world["games"] if g.get("dir")}
    cons = consoles()
    for c in cons:
        c["discs"] = candidates(c, listed) if c["level"] != "no" else []
        c["archives"] = gm_unpack.archives(c, listed) if c["level"] != "no" else []
    return {"consoles": cons, "root": str(gm_data.INTEG)}


def level_of(name):
    return next((c["level"] for c in consoles() if c["name"].lower() == str(name).lower()), "unknown")


# ---------------------------------------------------------------- starting (shared with the game page's button)
def game_for_start(world, con_name, folder, disc, name):
    """The game dict a start needs, from a candidate the page listed. A path that was not listed is refused: no typed paths."""
    c = next((c for c in info(world)["consoles"] if c["name"] == con_name), None)
    if not c or c["level"] == "no":
        raise ValueError("The app cannot onboard %s games yet." % con_name)
    d = next((d for d in c["discs"] if d["dir"].lower() == str(folder).lower()), None)
    if not d or not any(i["path"].lower() == str(disc).lower() for i in d["images"]):
        raise ValueError("That disc is not in the list found for %s." % con_name)
    name = str(name).strip()
    if len(name) < 2:
        raise ValueError("Give the game a name.")
    if any(g["console"] == con_name and g["name"].lower() == name.lower() for g in world["games"]):
        raise ValueError("A %s game with this name is already listed." % con_name)
    g = {"id": "f-" + gm_data.norm(name), "name": name, "console": con_name, "dir": d["dir"], "locations": "", "loc": None}
    return g, next(i["path"] for i in d["images"] if i["path"].lower() == str(disc).lower())


# ---------------------------------------------------------------- waiting on console support
def _now():
    return time.strftime("%Y-%m-%d %H:%M")


def waiting_list():
    out = []
    if DATA.exists():
        for p in sorted(DATA.glob("w-*.json")):
            try:
                w = json.loads(p.read_text(encoding="utf-8"))
                out.append(dict(w, level=level_of(w["console"])))
            except (OSError, ValueError, KeyError):
                pass
    return out


def _put(w):
    DATA.mkdir(parents=True, exist_ok=True)
    p = DATA / (w["id"] + ".json")
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(w, indent=1, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, p)


def save_waiting(console, form):
    """The game (if one is named) is saved as waiting on the console. The console alone is saved too, so its page can be opened."""
    console = str(console or "").strip()
    if len(console) < 2:
        raise ValueError("Name the console.")
    f = {k: str((form or {}).get(k, ""))[:4000] for k in ("q", "r", "sis", "pdb", "links", "game")}
    game = f["game"].strip()
    with LOCK:
        wid = "w-%s-%s" % (gm_data.norm(console) or "console", gm_data.norm(game) or "console")
        old = next((w for w in waiting_list() if w["id"] == wid), None)
        w = {"id": wid, "console": console, "game": game, "form": f, "made": old["made"] if old else _now(), "task": old["task"] if old else ""}
        _put(w)
        return w


def forget(wid):
    if re.fullmatch(r"w-[\w-]+", wid or ""):
        try:
            (DATA / (wid + ".json")).unlink()
        except OSError:
            pass


def task_text(console, form):
    """The research brief the prompt and the fix queue item carry: the research goal plus what the user wrote."""
    f = form or {}
    said = lambda t, k: ["%s (as written): %s" % (t, " | ".join(x.strip() for x in str(f.get(k, "")).splitlines() if x.strip()))] if str(f.get(k, "")).strip() else []
    parts = ["what it takes to support %s to the level of Saturn and Dreamcast (the kit's docs/DEFINITION_OF_DONE.md, Gate 1)" % console]
    parts += said("the user's questions", "q") + said("research notes", "r") + said("sister decomp projects", "sis") + said("PDBs and symbols", "pdb")
    links = [x.strip() for x in str(f.get("links", "")).splitlines() if x.strip()]
    parts += ["links: " + "; ".join(links)] if links else []
    parts += ["the game the user wants: " + str(f["game"]).strip()] if str(f.get("game", "")).strip() else []
    return ". ".join(parts)


def mark_task(wid, qid):
    with LOCK:
        w = next((w for w in waiting_list() if w["id"] == wid), None)
        if not w:
            raise ValueError("no such waiting game")
        w.pop("level", None)
        w["task"] = qid
        _put(w)
