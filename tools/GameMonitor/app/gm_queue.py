"""Game Monitor: the fix queue, one JSON file per item under .data/queue/ (kept in memory too, so hundreds of items stay quick).

Nearest existing: tools/jobreg.py - it records heavy runs, not a user-ordered list of tasks with notes, so it does not fit.
Order: a waiting item has a number "ord"; the lowest is "Next". Moving one item rewrites at most two files.
"""
import json
import os
import re
import threading
import time
from pathlib import Path

DATA = Path(os.environ.get("GM_DATA") or Path(__file__).resolve().parent.parent / ".data") / "queue"
TYPES = ("problem", "new", "research", "tool")
LOCK = threading.RLock()
ITEMS = {}


def _write(it):
    DATA.mkdir(parents=True, exist_ok=True)
    p = DATA / (it["id"] + ".json")
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(it, indent=1, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, p)  # a crash leaves the old file or the new one, never half of one


def load():
    with LOCK:
        ITEMS.clear()
        if DATA.exists():
            for p in sorted(DATA.glob("Q*.json")):
                try:
                    it = json.loads(p.read_text(encoding="utf-8"))
                    ITEMS[it["id"]] = it
                except (OSError, ValueError, KeyError):
                    print("Skipped an unreadable queue file:", p.name)


def _exe(p):
    """A build path an agent gave: kept only if it names an exe that is on this laptop."""
    p = str(p or "").strip().strip('"')
    return p if p.lower().endswith(".exe") and Path(p).is_file() else ""


def _builds(it, text, data):
    """The build a fix made: the report route's "build" field is taken as the agent's; else a path in the report text (a "Build:" line first)
    is kept as build_seen, shown for him to confirm. He never types one."""
    b = _exe((data or {}).get("build"))
    if b:
        it["build"] = b
        return
    seen = [m.group(1) for m in re.finditer(r"(?im)^\s*build:\s*(.+?\.exe)\s*$", text)] + re.findall(r'([A-Za-z]:\\[^\r\n"*?<>|]+?\.exe)', text)
    b = next((x for x in map(_exe, seen) if x), "")
    if b:
        it["build_seen"] = b


def _now():
    return time.strftime("%Y-%m-%d %H:%M")


def _bottom():
    return max([i["ord"] for i in ITEMS.values() if i["s"] == "queued"] + [0]) + 1


def _log(it, what):
    it["hist"].append({"when": _now(), "what": what})


def waiting():
    return sorted((i for i in ITEMS.values() if i["s"] == "queued"), key=lambda i: i["ord"])


def listing():
    with LOCK:
        order = {i["id"]: n + 1 for n, i in enumerate(waiting())}
        return [dict(i, pos=order.get(i["id"], 0)) for i in sorted(ITEMS.values(), key=lambda i: i["id"])]


def create(d):
    """d: type, text, gid or con or tl, step, tn. Always goes on the queue, at the bottom."""
    text = str(d.get("text", "")).strip()
    if d.get("type") not in TYPES or len(text) < 3:
        raise ValueError("write what you want (at least a few words) and pick a type")
    with LOCK:
        n = max([int(k[1:]) for k in ITEMS] + [0]) + 1
        it = {"id": "Q%04d" % n, "type": d["type"], "text": text, "gid": d.get("gid") or "", "con": d.get("con") or "", "tl": 1 if d.get("tl") else 0,
              "step": d.get("step") if isinstance(d.get("step"), int) else None, "tn": str(d.get("tn") or "")[:80],
              "s": "queued", "ord": _bottom(), "notes": [], "hist": [], "made": _now()}
        if d.get("log"):  # the game's log of the run he started from the page (Start the game)
            it["log"] = str(d["log"])[:400]
        if d.get("state"):  # a save state he picked from the game's own save-state folder (checked by the helper before this)
            it["state"] = str(d["state"])[:400]
        if d.get("bw1"):  # a Black & White 1 item: exactly one unit of bw1-decomp (its prompt comes from gm_bw1_units.prompt)
            it["bw1"] = str(d["bw1"])[:200]
            it["bw1k"] = "ready" if d.get("bw1k") == "ready" else "match"  # its stage: match it, or make it PR-ready
        if d.get("pb"):  # made by the automatic run from a playbook (gm_autofix.py): its kind decides the agent's prompt
            it["pb"] = str(d["pb"])[:60]
            it["pbx"] = {k: str(v)[:4000] for k, v in (d.get("pbx") or {}).items() if k != "addrs"}  # what the playbook is filled with
        if d.get("fns"):  # a translator item: exactly the functions he ticked, "address: state" each
            it["fns"] = [str(x)[:300] for x in d["fns"]][:20000]
        _log(it, "put on the fix queue")
        ITEMS[it["id"]] = it
        _write(it)
        return it


def _swap(a, b):
    a["ord"], b["ord"] = b["ord"], a["ord"]
    _write(a)
    _write(b)


def act(iid, action, text="", data=None):
    with LOCK:
        it = ITEMS.get(iid)
        if not it:
            raise KeyError(iid)
        text = str(text or "").strip()
        if action in ("top", "up", "down"):
            if it["s"] != "queued":
                raise ValueError("only an item on the queue has a place")
            w = waiting()
            i = w.index(it)
            if action == "top" and i > 0:
                it["ord"] = w[0]["ord"] - 1
                _write(it)
            elif action == "up" and i > 0:
                _swap(it, w[i - 1])
            elif action == "down" and i < len(w) - 1:
                _swap(it, w[i + 1])
            return it
        if action == "note":
            if not text:
                raise ValueError("write the note first")
            it["notes"].append(text)
            _log(it, "note added")
        elif action == "off" and it["s"] == "queued":
            it["s"] = "off"
            _log(it, "taken off the queue by you")
        elif action == "back" and it["s"] == "off":
            it["s"], it["ord"] = "queued", _bottom()
            _log(it, "put back on the queue")
        elif action == "close" and it["s"] in ("queued", "off"):
            it["s"] = "closed"
            _log(it, "closed by you")
        elif action == "report" and it["s"] == "queued":  # an agent says a fix is ready: his test is next (nothing queues by itself)
            it["s"], it["report"], it["reported"] = "ready", text[:600], _now()
            _builds(it, text, data)
            it["noticed"] = [{"t": str(n)[:300], "item": ""} for n in (data or {}).get("noticed", []) if str(n).strip()][:20]
            _log(it, "an agent reported a fix ready for your test")
        elif action == "checkfail" and it["s"] == "ready":  # the automatic run's check still fails after an agent's fix: back on the queue
            it["s"], it["ord"] = "queued", _bottom()
            it["notes"].append("Game Monitor: " + (text or "the check still fails after the fix"))
            _log(it, "the Game Monitor's check still fails: back on the queue")
        elif action == "park" and it["s"] in ("queued", "ready"):  # the automatic run gives up on it: it waits for him
            it["s"], it["parked"] = "queued", text[:300] or "parked"
            _log(it, "parked for you by the automatic run: " + it["parked"])
        elif action == "usebuild" and it.get("build_seen") and _exe(it["build_seen"]):  # his click: the build the report text names is the fix's build
            it["build"] = it.pop("build_seen")
            _log(it, "you confirmed the build the agent named")
        elif action == "fixed" and it["s"] == "ready":
            it["s"] = "closed"
            _log(it, "you said: fixed")
        elif action == "notfixed" and it["s"] == "ready":
            it["s"], it["ord"] = "queued", _bottom()
            it["notes"].append("Not fixed, you said: " + text if text else "Not fixed, you said.")
            _log(it, "you said: not fixed, back on the queue")
        elif action == "noticed" and it["s"] in ("ready", "closed"):  # his ticked notes (indexes) become ordinary items, in the same place
            made = []
            for i in sorted({int(x) for x in str(text).split(",") if x.strip().isdigit()}):
                n = it.get("noticed", [])[i] if i < len(it.get("noticed", [])) else None
                if n and not n["item"]:
                    new = create({"type": "problem", "gid": it["gid"], "con": it["con"], "tl": it["tl"], "tn": it["tn"], "step": it["step"], "text": n["t"]})
                    new["notes"].append("Noticed by an agent while working on " + iid)
                    _write(new)
                    n["item"] = new["id"]
                    made.append(new["id"])
            if not made:
                raise ValueError("tick at least one new thing first")
            _log(it, "put on the queue: " + ", ".join(made))
        elif action == "reopen" and it["s"] == "closed":
            it["s"], it["ord"] = "queued", _bottom()
            if text:
                it["notes"].append("Came back, you said: " + text)
            _log(it, "reopened: it came back")
        else:
            raise ValueError("that does not apply to an item that is " + it["s"])
        _write(it)
        return it
