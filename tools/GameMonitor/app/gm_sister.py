"""Game Monitor: sister projects of a console (projects that already decompile games on it): the list he keeps, saved in .data/sister.json.

Nearest existing: gm_wizard.py (saves what he typed about a console that is not supported yet) - that is per waiting game; this is the per-console
list of links with one line on why each matters. Nothing is fetched from a link: an agent studies it only when he puts it on the fix queue.
"""
import json
import os
import threading
import time
from pathlib import Path

import gm_queue

FILE = Path(os.environ.get("GM_DATA") or Path(__file__).resolve().parent.parent / ".data") / "sister.json"
LOCK = threading.Lock()


def _all():
    try:
        return json.loads(FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save(d):
    FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, FILE)


def listing(con):
    return {"items": _all().get(con, [])}


def add(con, link, why):
    link, why = str(link or "").strip(), str(why or "").strip()[:300]
    if not con or len(link) < 3:
        raise ValueError("Paste the link to the project first.")
    with LOCK:
        d = _all()
        l = d.setdefault(con, [])
        if any(x["link"] == link for x in l):
            raise ValueError("That project is already on the list.")
        l.append({"id": "S%d" % (max([int(x["id"][1:]) for v in d.values() for x in v] + [0]) + 1), "link": link[:500], "why": why,
                  "added": time.strftime("%Y-%m-%d %H:%M"), "q": ""})
        _save(d)
        return l[-1]


def study_text(con, e):
    return "Study the sister project %s for %s%s and report what it can teach us (licence first: what we may reuse and what is for reading only)" % (
        e["link"], con, (" (the user's note: " + e["why"] + ")") if e["why"] else "")


def to_queue(con, sid):
    """Only on his click: one research item on the fix queue for that sister project."""
    with LOCK:
        d = _all()
        e = next((x for x in d.get(con, []) if x["id"] == sid), None)
        if not e:
            raise ValueError("That sister project is not on the list.")
        if e["q"] and gm_queue.ITEMS.get(e["q"], {}).get("s") in ("queued", "ready"):
            raise ValueError("It is already on the fix queue.")
        e["q"] = gm_queue.create({"type": "research", "con": con, "text": study_text(con, e)})["id"]
        _save(d)
        return e
