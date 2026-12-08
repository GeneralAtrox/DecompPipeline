"""Game Monitor: "Start when <machine> is free". A step pressed while its machine is busy with another game waits here and starts by
itself when that machine frees, in the order he pressed; "Don't wait" takes it off. The user, 2026-12-03: "There is no way for me to
onboard Giga Wing, when a game is in progress, i cannot choose another machine either, so new games are blocked while processing a game".

The waits are a file in the app's data folder (GM_DATA/waits.json), so they survive a restart of the Game Monitor: tick() (from
gm_auto.loop, every few seconds) starts each one through the same start paths as his press (gm_steps.launch for Onboard,
gm_steps.start_run for the others), so every rule of a press still holds. A wait whose machine stops being offered for another reason
(he unticked it, a hold, the machine was switched off) is taken off with that reason shown on the step, never started elsewhere.
A new game from the wizard is kept in GM_DATA/newgames.json until its own folder marks it (gm_data.load lists it from there), so its
page opens at once, also while its Onboard runs on another machine.

Nearest existing: gm_chain.py (starts the next Raw C press by itself after a run ends) - that carries one game's own passes on; this
holds a press of any step until another game's run frees the machine. gm_auto.py's automatic route waits on a busy machine too, but only
for a game on the automatic route, and picks its own machine.
"""
import json
import os
import threading
import time

import gm_hosts

FILE = gm_hosts.DATA / "waits.json"
NEW = gm_hosts.DATA / "newgames.json"
LOCK = threading.RLock()


def _read(p):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write(p, d):
    gm_hosts._ro()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
    os.replace(tmp, p)


def waits():
    return _read(FILE).get("waits", [])


def remember_new(g, disc=None):
    """The wizard's new game (id, name, console, dir): listed by gm_data.load until its folder marks it as a game. disc: the disc it was
    made from. That pick was kept only on the first run's command line and in the queue's entry, so a later add of the game to a queue
    found no disc when it lies outside the game's own folder (a packed disc beside it, one in the folder of symbol sets)."""
    with LOCK:
        d = _read(NEW)
        d[g["id"]] = dict({k: g.get(k) for k in ("id", "name", "console", "dir")}, **({"disc": str(disc)} if disc else {}))
        _write(NEW, d)


def new_disc(g):
    """The disc this game was made from as a new game (remember_new), or None."""
    same = lambda n: n.get("id") == g["id"] or str(n.get("dir") or "").lower() == str(g.get("dir") or "?").lower()  # noqa: E731
    return next((n["disc"] for n in new_games() if n.get("disc") and same(n)), None)


def new_games():
    return list(_read(NEW).values())


def _picks(gid, step, g, disc):
    import gm_autoset
    import gm_onboard
    import gm_steps
    return gm_autoset.allowed(0, gm_onboard.picks(g, disc), gid) if step == 0 else gm_steps.picks(g, step)


def add(g, step, machine, disc=None, keep_on=False, helpers=()):
    """His press on a busy machine. ValueError when that machine is not offered for another reason, or the step already waits."""
    p = next((p for p in _picks(g["id"], step, g, disc) if p["m"] == machine), None)
    if not p or not (p.get("ok") or p.get("busy")):
        import gm_steps
        raise ValueError(gm_steps.refusal([p] if p else [], machine))
    with LOCK:
        ws = waits()
        if any(w["gid"] == g["id"] and w["step"] == step for w in ws):
            raise ValueError("This step is already waiting for a machine.")
        ws.append({"gid": g["id"], "step": step, "machine": machine, "disc": disc, "keep_on": bool(keep_on), "helpers": list(helpers),
                   "pressed": time.time(), "game": {k: g.get(k) for k in ("id", "name", "console", "dir")} if step == 0 else None})
        _write(FILE, {"waits": ws, "ended": _read(FILE).get("ended", {})})
    return view(g["id"], step)


def cancel(gid, step):
    """His Don't wait."""
    with LOCK:
        d = _read(FILE)
        d["waits"] = [w for w in d.get("waits", []) if not (w["gid"] == gid and w["step"] == step)]
        _write(FILE, d)


def view(gid, step):
    """{machine, line, pressed, place} of this step's wait, or {ended: the plain line} once it was taken off for a reason, or None."""
    import gm_autoset
    d = _read(FILE)
    ws = sorted(d.get("waits", []), key=lambda w: w["pressed"])
    w = next((w for w in ws if w["gid"] == gid and w["step"] == step), None)
    if not w:
        e = d.get("ended", {}).get("%s:%d" % (gid, step))
        return {"ended": e["line"]} if e and time.time() - e["at"] < 3600 else None
    r = gm_autoset._running(gid).get(w["machine"].lower())
    who = "this laptop" if w["machine"] == "Main laptop" else w["machine"]
    ahead = [x for x in ws if x["machine"] == w["machine"] and x["pressed"] < w["pressed"]]
    line = "Waiting for %s%s. It starts by itself when %s is free%s." % (
        who, " (busy with %s)" % gm_autoset._game_name(r["gid"]) if r else "", who,
        ", after %d pressed before it" % len(ahead) if ahead else "")
    return {"machine": w["machine"], "line": line, "pressed": w["pressed"], "place": len(ahead) + 1}


def _start(w):
    import gm_routes
    import gm_steps
    if w["step"] == 0:
        g = w.get("game") or gm_routes.GAME(w["gid"])
        return gm_steps.launch(g, w["machine"], w.get("disc"), keep_on=w.get("keep_on"))
    rec = gm_steps.start_run(w["gid"], w["machine"], w["step"], helpers=w.get("helpers") or (), keep_on=w.get("keep_on"))
    if w["step"] == 1:
        __import__("gm_chain").begin(rec["gid"], rec["machine"], rec)  # as his own press of Raw C: it carries on by itself
    return rec


def tick(start=None):
    """Starts every wait whose machine is free now, oldest press first. start: the start function (a check passes a stand-in)."""
    if os.environ.get("GM_READONLY"):
        return []
    import gm_autoset
    import gm_routes
    done = []
    with LOCK:
        d = _read(FILE)
        for w in sorted(d.get("waits", []), key=lambda w: w["pressed"]):
            if w["gid"] in gm_autoset.running_games():
                continue  # its own run is going: the wait is for after it
            try:
                g = w.get("game") or gm_routes.GAME(w["gid"])
                p = next((p for p in _picks(w["gid"], w["step"], g, w.get("disc")) if p["m"] == w["machine"]), None)
            except (OSError, ValueError) as e:
                p = {"ok": False, "why": str(e)}
            if p and p.get("busy"):
                continue
            if p and p.get("ok"):
                try:
                    (start or _start)(w)
                    line = "It started on %s when that machine became free." % w["machine"]
                except ValueError as e:
                    line = "It did not start on %s: %s" % (w["machine"], e)
            else:
                line = "It stopped waiting: %s" % ((p or {}).get("why") or "%s is no longer offered for this step." % w["machine"])
            d["waits"] = [x for x in d["waits"] if x is not w and not (x["gid"] == w["gid"] and x["step"] == w["step"])]
            d.setdefault("ended", {})["%s:%d" % (w["gid"], w["step"])] = {"line": line, "at": time.time()}
            _write(FILE, d)
            done.append((w["gid"], w["step"], line))
    return done
