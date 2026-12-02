"""Game Monitor: step 6 (Playtest loop), the checklist: the game's own pass list from its files, and the user's Right / Wrong / Not judged marks.

Nearest existing: none reads the pass lists (the kit has no checklist tool: they are markdown tables the cards wrote, such as Spawn's
.work/spawn-fe/spawn_frontend_passlist.md, named in its progress.json). This file only finds that file and reads its "Pass list" table; it writes
nothing into the game. His marks are kept in .data/checks/<game>.json (GM_DATA moves .data), one file per game.
"""
import hashlib
import json
import os
import re
import threading
import time
from pathlib import Path

DATA = Path(os.environ.get("GM_DATA") or Path(__file__).resolve().parent.parent / ".data") / "checks"
LOCK = threading.Lock()
MARKS = ("right", "wrong")


def find_file(game):
    """The game's pass list: the file its progress.json names, else the newest *passlist*.md under .work or docs. None when there is none."""
    base = Path(game["dir"]) if game.get("dir") else None
    if not base or not base.is_dir():
        return None
    named = []
    try:
        named = re.findall(r"([\w.\- ]*pass_?list[\w.\- ]*\.md)", (base / "progress.json").read_text(encoding="utf-8", errors="replace"), re.I)
    except OSError:
        pass
    for n in named:
        hits = [p for pat in (".work/*/" + n, "docs/" + n, n) for p in base.glob(pat)]
        if hits:
            return max(hits, key=lambda p: p.stat().st_mtime)
    found = [p for pat in (".work/*/*passlist*.md", ".work/*/*pass_list*.md", "docs/*passlist*.md") for p in base.glob(pat)]
    return max(found, key=lambda p: p.stat().st_mtime) if found else None


def key_of(point):
    return hashlib.md5(point.strip().lower().encode("utf-8")).hexdigest()[:8]


def lines_of(path):
    """[{k, t, rec, ev}] from the 'Pass list' table: t is the point, rec what the agents recorded, ev their evidence."""
    out, inside = [], False
    for ln in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        if re.match(r"#+\s*pass list", ln, re.I):
            inside = True
            continue
        if inside and ln.startswith("#"):
            break
        if inside and ln.startswith("|"):
            c = [x.strip() for x in ln.strip().strip("|").split("|")]
            if len(c) < 2 or re.fullmatch(r"[-: ]+", c[0]) or c[0].lower() == "point":
                continue
            out.append({"k": key_of(c[0]), "t": re.sub(r"[*`]", "", c[0]), "rec": re.sub(r"\*", "", c[1]), "ev": " | ".join(c[2:])})
    return out


def marks(gid):
    try:
        return json.loads((DATA / (gid + ".json")).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save(gid, m):
    DATA.mkdir(parents=True, exist_ok=True)
    p = DATA / (gid + ".json")
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(m, indent=1), encoding="utf-8")
    os.replace(tmp, p)


def mark(gid, k, v):
    """v: right, wrong or '' (not judged yet). His answer, saved per game; nothing is queued from here."""
    if v not in MARKS + ("",) or not re.fullmatch(r"[0-9a-f]{8}", str(k)):
        raise ValueError("not a mark")
    with LOCK:
        m = marks(gid)
        if v:
            m[k] = {"v": v, "when": time.strftime("%Y-%m-%d %H:%M")}
        else:
            m.pop(k, None)
        _save(gid, m)


def clear(gid):
    with LOCK:
        _save(gid, {})


def info(game):
    """{file, lines, marks} or {file: None}: the plain 'no checklist is recorded' case."""
    f = find_file(game)
    if not f:
        return {"file": None, "lines": [], "marks": marks(game["id"])}
    return {"file": str(f), "when": time.strftime("%Y-%m-%d", time.localtime(f.stat().st_mtime)), "lines": lines_of(f), "marks": marks(game["id"])}
