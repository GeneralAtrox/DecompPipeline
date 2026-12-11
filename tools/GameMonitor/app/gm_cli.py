"""Game Monitor CLI driver: boots games and sweeps a console through the LIVE Game Monitor's own HTTP API (127.0.0.1:8765), so every run is
one the app itself starts, records and shows on its page. It never writes in Integrations/ (the app's runner does, as with his button) and
never stops or interrupts a run.

    py -3.12 tools/GameMonitor/app/gm_cli.py status [--url U]
    py -3.12 tools/GameMonitor/app/gm_cli.py boot HydroThunder DynamiteCop PenPen [--wait] [--timeout 1800]
    py -3.12 tools/GameMonitor/app/gm_cli.py sweep --console DreamCast [--limit N] [--all] [--report PATH]

boot: Step 3's button (POST /api/run/start step 2) for each game in turn; a game that already has a run going is refused, or with --wait waited for.
Without --wait it starts the run(s) it can and returns. sweep always waits. Exit 0 when every game booted, 1 otherwise.

Nearest existing: tools/gm.py - it runs the steps through a private copy of the app (gm_app.py); this one drives the app that is already
running, over HTTP, reusing its routes (/api/world, /api/states, /api/machines, /api/run/*), and adds the fleet table.
"""
import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

URL = "http://127.0.0.1:8765"
BOOT = 2  # step 3 (0-based)
POLL = 10


def api(path, data=None):
    req = urllib.request.Request(URL + path, headers={"X-GM": "1", "Content-Type": "application/json"} if data is not None else {},
                                 data=json.dumps(data).encode() if data is not None else None)
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        try:
            msg = json.load(e).get("error", "")
        except ValueError:
            msg = ""
        raise RuntimeError(msg or "HTTP %d on %s" % (e.code, path))
    except (urllib.error.URLError, OSError) as e:
        raise RuntimeError("Game Monitor is not answering at %s (%s)" % (URL, e))


def norm(s):
    return re.sub(r"[^a-z0-9]", "", s.lower())


def find(world, key):
    games, k = world["games"], norm(key)
    for f in (lambda g: norm(g["id"]) == k, lambda g: norm(g["name"]) == k, lambda g: norm(g["id"]) == "f" + k,
              lambda g: k in norm(g["name"]) or k in norm(g["id"])):
        hit = [g for g in games if f(g)]
        if len(hit) == 1:
            return hit[0]
        if len(hit) > 1:
            raise RuntimeError("'%s' is ambiguous: %s" % (key, ", ".join(g["id"] for g in hit[:6])))
    raise RuntimeError("no game matches '%s'" % key)


def working():
    return [w for w in api("/api/machines").get("working", []) if w.get("kind") == "run"]


def game_busy(gid):
    return next((w for w in working() if w.get("gid") == gid), None)


def numbers(game):
    try:
        v = json.loads((Path(game["dir"]) / ".work" / "onboard" / "boot.json").read_text(encoding="utf-8"))
        return v.get("numbers") or {}, v.get("message") or "", v.get("status") or ""
    except (OSError, ValueError):
        return {}, "", ""


def summary(game, info):
    """One row for a finished (or refused) boot: state, vblanks, stubs, the next action, the launcher path."""
    n, msg, status = numbers(game)
    last = info.get("last") or {}
    st = last.get("stages") or []
    s0 = st[0] if st else {}
    pf = info.get("plain_fail")
    state = {"ok": "booted", "partial": "booted", "error": "failed"}.get(s0.get("status") or status, s0.get("status") or status or last.get("state") or "no result")
    vb = n.get("vertical blanks", "")
    if not vb:
        vb = next((v for k, v in info.get("facts") or [] if k.startswith("Screens drawn")), "")
    stubs = n.get("stubs hit", "")
    bat = Path(game["dir"]) / "Start Game.bat"
    nxt = (pf["say"] if pf else "") or (n.get("first stubs") and "stubs: %s" % str(n["first stubs"])[:80]) or s0.get("message") or msg
    if state == "booted" and not nxt:
        nxt = "confirm the main menu (Step 3 'Start the game')"
    return {"game": game["name"], "id": game["id"], "state": state, "vblanks": vb, "stubs": stubs, "next": str(nxt)[:160].replace("|", "/").replace("\n", " "),
            "bat": str(bat) if bat.exists() else "(none)", "edge": bool(pf and pf.get("edge"))}


def wait_idle(gid, deadline, wait):
    while game_busy(gid):
        if not wait or time.time() > deadline:
            return False
        time.sleep(POLL)
    return True


def boot_one(game, wait, deadline):
    gid = game["id"]
    if not wait_idle(gid, deadline, wait):
        return dict(summary(game, {}), state="refused", next="a run of this game is already going; not interrupted")
    info = api("/api/run/%s?step=%d" % (gid, BOOT))
    if not info.get("ok"):
        return dict(summary(game, info), state="blocked", next=(info.get("why") or "not eligible")[:160])
    machine = next((p["m"] for p in info.get("picks", []) if p.get("ok")), None)
    if not machine:
        return dict(summary(game, info), state="blocked", next="no machine can take the boot check now")
    t0 = time.time()
    try:
        api("/api/run/start", {"gid": gid, "machine": machine, "step": BOOT})
    except RuntimeError as e:  # e.g. the machine is held by another game: refused by the app, not forced
        return dict(summary(game, info), state="refused", next=str(e)[:160])
    print("  started Boot of %s on %s" % (game["name"], machine), flush=True)
    if not wait:
        return dict(summary(game, {}), state="started", next="on %s; read it with: status / boot %s --wait" % (machine, gid))
    while time.time() < deadline:
        time.sleep(POLL)
        info = api("/api/run/%s?step=%d" % (gid, BOOT))
        last = info.get("last")
        if not info.get("active") and last and last.get("started", 0) >= t0 - 5:
            return dict(summary(game, info), run=last.get("state"))
    return dict(summary(game, info), state="timeout", next="still running after the timeout; left running (not stopped)")


def table(rows):
    out = ["| Game | State | Vblanks | Stubs | Top blocker / next action |", "|---|---|---|---|---|"]
    out += ["| %s | %s | %s | %s | %s |" % (r["game"], r["state"], r["vblanks"], r["stubs"], r["next"]) for r in rows]
    return "\n".join(out)


def cmd_status(a):
    w = api("/api/world")
    runs = working()
    print("Game Monitor at %s: %s" % (URL, "idle" if not runs else "%d run(s) active" % len(runs)))
    for r in runs:
        print("  running: %s - %s on %s (%d min)" % (r.get("game"), r.get("what"), r.get("machine"), (time.time() - r.get("started", time.time())) // 60))
    for c in w["consoles"]:
        print("  %-12s %d games" % (c["name"], len(c.get("games", []))))
    return 0


def cmd_boot(a):
    world = api("/api/world")
    games = [find(world, k) for k in a.games]
    deadline = time.time() + a.timeout
    rows = []
    for g in games:
        print("Boot: %s" % g["name"], flush=True)
        rows.append(boot_one(g, a.wait, deadline))
        r = rows[-1]
        print("  -> %s | vblanks %s | stubs %s | %s\n     Start Game.bat: %s" % (r["state"], r["vblanks"] or "-", r["stubs"] or "-", r["next"] or "-", r["bat"]))
    return 0 if all(r["state"] == "booted" for r in rows) else 1


def cmd_sweep(a):
    world = api("/api/world")
    con = next((c for c in world["consoles"] if norm(c["name"]) == norm(a.console) or norm(c["folder"]) == norm(a.console)), None)
    if not con:
        raise RuntimeError("no console '%s'" % a.console)
    states = api("/api/states")
    ids = set(con["games"])
    todo = []
    for g in world["games"]:
        if g["id"] not in ids:
            continue
        steps = states.get(g["id"], {}).get("steps", {})
        if (steps.get("0") or {}).get("state") != "done":
            continue  # not onboarded
        if not a.all and (steps.get(str(BOOT)) or {}).get("state") in ("done", "part"):
            continue  # already booted on the current kit
        todo.append(g)
    todo = todo[:a.limit] if a.limit else todo
    print("sweep %s: %d game(s) to boot" % (con["name"], len(todo)), flush=True)
    deadline, rows = time.time() + a.timeout, []
    for g in todo:
        print("Boot: %s" % g["name"], flush=True)
        r = boot_one(g, True, time.time() + a.timeout)
        rows.append(r)
        print("  -> %s | %s" % (r["state"], r["next"]), flush=True)
    md = "# Fleet ladder: %s boot sweep (%s)\n\n%s\n" % (con["name"], time.strftime("%Y-%m-%d %H:%M"), table(rows))
    if a.report:
        Path(a.report).parent.mkdir(parents=True, exist_ok=True)
        Path(a.report).write_text(md, encoding="utf-8")
        print("report: %s" % a.report)
    else:
        print(md)
    return 0 if all(r["state"] == "booted" for r in rows) else 1


def main(argv=None):
    global URL
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--url", default=URL)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status").set_defaults(f=cmd_status)
    b = sub.add_parser("boot")
    b.add_argument("games", nargs="+")
    b.add_argument("--wait", action="store_true")
    b.add_argument("--timeout", type=int, default=1800, help="seconds for the whole command")
    b.set_defaults(f=cmd_boot)
    s = sub.add_parser("sweep")
    s.add_argument("--console", required=True)
    s.add_argument("--limit", type=int, default=0)
    s.add_argument("--all", action="store_true", help="every onboarded game, not only those not booted yet")
    s.add_argument("--report")
    s.add_argument("--timeout", type=int, default=1800, help="seconds per game")
    s.set_defaults(f=cmd_sweep)
    for sp in sub.choices.values():
        sp.add_argument("--url", default=argparse.SUPPRESS)
    a = p.parse_args(argv)
    URL = a.url.rstrip("/")
    try:
        return a.f(a)
    except RuntimeError as e:
        print("error: %s" % e, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
