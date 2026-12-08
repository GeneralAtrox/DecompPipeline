"""Game Monitor: a queue's time estimate, shown before it starts and under the queue beside the machine's cores-and-memory line, and
the rates it comes from, kept from each finished game's own files. The sums are core/run_rates.py (measured rates per console and
machine: functions listed, converted and checked per core-minute, and the fixed cost of sending and unpacking); this file gathers the
queue's games and the machine's core count for it, stores what Start showed, and learns from a game once its results are home.

for_queue(): the estimate for the games still to run. A game's size is its own census or extract verdict when it has one on this
laptop; else the usual size of that console's earlier games, said as a guess; a console with no measured rate gets "no estimate" and
why. The machine's cores are the ones its own sizing counts (gm_scale's last read), else its last check's.
learn(): after Bring back, the game's verdict folder gives its rates (census seconds, the translate step's timing record) and the
queue item its whole time; kept in GM_DATA/rates.json for this machine and console. It never raises: the queue goes on.
learn_listing(): the census rate and the game's size as soon as its Onboard ends on a server (gm_srvjob.after_run), so with the
first Raw C pass's rates (learn_pass) the next Start has an estimate; learn() then leaves them out for that game (LISTED).
Linux server, 2026-12-06: the census rate came only at a game's end, so Start said "no measured rate" until a whole game had
come home, though partial passes had already given the prepare and judge rates.
done(): when the queue empties, "Estimated X, took Y" for the estimate Start showed.

Nearest existing: gm_cloudcost.py - what a rented server has cost so far, from its hours and price; nothing before the start.
tools/AutoOnboard/onboard_estimate.py - one game's projection from a sample it runs itself, after the census.
"""
import json
import os
import sys
import time
from pathlib import Path

import gm_hosts

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from core import run_rates  # noqa: E402

RATES = gm_hosts.DATA / "rates.json"
SAMPLE_ENV = "DP_ONBOARD_SAMPLE"  # tools/AutoOnboard/onboard_translate.SAMPLE_ENV: a short proof's sample of N functions
LISTED = "estimate_listed.json"  # in the game's .work/onboard: its census rate was learned when its Onboard ended
LISTING = ("census", "functions")


def _game(gid):
    import gm_routes
    return gm_routes.GAME(gid)


def _console(g):
    import gm_onboard
    return gm_onboard.CONS.get(g.get("console"), str(g.get("console") or "").lower())


def cores(machine):
    """The cores the machine's own sizing counts (its last status read), else its last check's, else 0."""
    s = __import__("gm_scale").get(machine) or {}
    return int((s.get("seen") or {}).get("cores") or gm_hosts.status(machine).get("cores") or 0)


def _sample():
    try:
        return int(os.environ.get(SAMPLE_ENV) or 0) or None
    except ValueError:
        return None


def for_queue(name, q, states=("waiting", "onboard", "rawc")):
    """The estimate (core/run_rates.queue) for the queue's games in those states; {"line": why} when the machine's cores are not known."""
    n = cores(name)
    if not n:
        return {"line": "Time estimate: none yet (the machine's core count is not known until it has been checked).", "known": 0, "games": []}
    games = []
    for i in q.get("items", []):
        if i["state"] in states:
            try:
                g = _game(i["gid"])
            except ValueError:
                continue
            games.append({"name": i["name"], "gid": i["gid"], "console": _console(g), "translate": _sample(),
                          "functions": run_rates.size(Path(g["dir"]) / ".work" / "onboard") if g.get("dir") else None})
    return run_rates.queue(run_rates.load(RATES), games, n, name)


def started(name, q):
    """Start the queue: the estimate is made, kept in the queue's record and said (the line Start shows and the games' logs)."""
    est = for_queue(name, q)
    q["estimate"] = dict(est, pressed=time.time())
    for g in est.get("games", []):
        __import__("gm_qlog").note(g.get("gid"), "queue on %s: %s" % (name, est["line"]))
    return est["line"]


def learn(name, it):
    """A finished game's rates, kept (module docstring). Never raises."""
    try:
        if os.environ.get("GM_READONLY") or not it.get("t0"):
            return
        g = _game(it["gid"])
        n = cores(name)
        od = Path(g["dir"]) / ".work" / "onboard"
        got = run_rates.measure(od, n, time.time() - it["t0"], *_ends(it), passes=False) if n else {}
        if (od / LISTED).is_file():  # learned when its Onboard ended: not counted twice
            got = {k: v for k, v in got.items() if k not in LISTING}
        _keep(run_rates.learn(run_rates.load(RATES), _console(g), name, n, got, sampled=bool(_sample())))
        __import__("gm_qlog").note(it["gid"], "rates measured on %s: %s" % (name, json.dumps({k: round(v, 2) for k, v in got.items()})))
    except Exception as e:  # noqa: BLE001 - an estimate must never stop the queue
        print("Estimate: could not learn from %s: %r" % (it.get("name"), e), flush=True)


def _keep(rates):
    RATES.parent.mkdir(parents=True, exist_ok=True)
    tmp = RATES.with_suffix(".tmp")
    tmp.write_text(json.dumps(rates, indent=1), encoding="utf-8")
    os.replace(tmp, RATES)


def learn_listing(name, g):
    """The census rate and size of a game whose Onboard just ended (its verdicts are in its .work/onboard here). Never raises."""
    try:
        n, od = cores(name), Path(g["dir"]) / ".work" / "onboard"
        got = {k: v for k, v in run_rates.measure(od, n, passes=False).items() if k in LISTING} if n and not os.environ.get("GM_READONLY") else {}
        if not got.get("census"):
            return
        _keep(run_rates.learn(run_rates.load(RATES), _console(g), name, n, got, sampled=bool(_sample())))
        (od / LISTED).write_text(json.dumps({"machine": name, "at": time.time(), **got}), encoding="utf-8")
        __import__("gm_qlog").note(g["id"], "listing rate measured on %s: %s" % (name, json.dumps({k: round(v, 2) for k, v in got.items()})))
    except Exception as e:  # noqa: BLE001 - an estimate must never stop the queue
        print("Estimate: could not learn the listing rate of %s: %r" % (g.get("name"), e), flush=True)


def learn_pass(name, g, timing, status):
    """One Raw C pass's prepare, judge and use rates (run_rates.pass_rates), kept as it ends (gm_srvjob.after_run), finished or
    partial: the next Start has an estimate after one pass. Never raises."""
    try:
        n = cores(name)
        got = run_rates.pass_rates(timing, status, n) if n and not os.environ.get("GM_READONLY") else {}
        if not got:
            return
        _keep(run_rates.learn(run_rates.load(RATES), _console(g), name, n, got, sampled=bool(_sample())))
        __import__("gm_qlog").note(g["id"], "pass rates measured on %s: %s" % (name, json.dumps({k: round(v, 2) for k, v in got.items()})))
    except Exception as e:  # noqa: BLE001 - an estimate must never stop the queue
        print("Estimate: could not learn from a pass of %s: %r" % (g.get("name"), e), flush=True)


def _ends(it):
    """(seconds from the game's start to its first Raw C press, seconds bringing it back), or () when no press is recorded."""
    import gm_runs
    recs = [gm_runs._read(p) or {} for p in gm_runs.DATA.glob(it["gid"] + "-*.json")]
    first = min((r["started"] for r in recs if r.get("step") == 1 and r.get("started", 0) >= it["t0"]), default=None)
    return (first - it["t0"], time.time() - it["bring_at"] if it.get("bring_at") else 0.0) if first else ()


def left(est, now=None):
    """' N min gone, about M min left.' while the queue runs on the estimate Start showed ('' without one)."""
    if not est.get("known") or not est.get("pressed"):
        return ""
    gone = ((time.time() if now is None else now) - est["pressed"]) / 60
    if est["minutes"] - gone >= 1:
        return " %d min gone, about %d min left." % (gone, round(est["minutes"] - gone))
    return " %d min gone: it has passed the estimate." % gone


def done(q):
    """' Estimated X, took Y.' for the estimate Start showed, once the queue is empty ('' without one)."""
    est = q.get("estimate") or {}
    said = run_rates.against(est, (time.time() - est["pressed"]) / 60) if est.get("pressed") else ""
    if said:
        q["estimate"] = dict(est, took_min=round((time.time() - est["pressed"]) / 60, 1), line=est["line"] + " " + said)
    return " " + said if said else ""


def line(name, q):
    """Under the queue: what Start showed while it runs (and how it did, once finished); before Start, the estimate for the games waiting.
    Once a game has finished since Start (its rates are learned then), the games still to run are estimated again from those rates:
    before, the line stayed on Start's text, so the first queue on a machine kept saying "no measured rate" after one had been measured
    (laptop2, 2026-12-05)."""
    est = q.get("estimate") or {}
    kept = est.get("line")
    if kept and q.get("on") and any((i.get("t1") or 0) > (est.get("pressed") or 0) for i in q.get("items", [])):
        now = for_queue(name, q).get("line", "")
        return "For the games still to run: %s" % now if now else kept
    if kept and q.get("on"):
        return kept + left(est)
    return kept if kept and (q.get("on") or not any(i["state"] == "waiting" for i in q.get("items", []))) else for_queue(name, q).get("line", "")
