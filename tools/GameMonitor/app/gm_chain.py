"""Game Monitor: Raw C carries on by itself. A press of translate and judge is one bounded slice of the pass; when he started the press, the
next one starts on the same machine, with no limit on how many, until the step is done (translate's final verdict, then the stages after it,
each press starting at the first stage not done), a press fails on a real error, or he presses Stop. A slice that records nothing does not
stop it: the kit sets its stuck functions aside (tools/tx_aside.py) and the next slice goes on with the rest; only IDLE_MAX presses in a row
that neither record nor set anything aside (nothing is stuck, so the fault is around the functions) stop it, with one plain sentence.
State: GM_DATA/chain/<game>.json, so a restart of the app picks it up again (gm_auto.loop calls tick() every few seconds).

Nearest existing: gm_auto.py (the whole-route runner: it walked the same partial pass with a count of 12) - that one belongs to the automatic
route and gave up after a number of presses; this one is the step's own and goes on while the work moves. gm_auto now hands its Raw C step to it.
Only a chain he began (begin(), called from his press and from his Run of the route) continues; nothing else ever starts a Raw C press.
A game on a machine's queue that he paused (gm_srvqview.paused) starts no new press: the one going ends, the chain waits, and Start the queue
carries it on from there (before 2026-12-05 a paused queue's chains went on pressing).
"""
import json
import os
import re
import threading
import time
from pathlib import Path

import gm_probe
import gm_runs

DATA = Path(os.environ.get("GM_DATA") or Path(__file__).resolve().parent.parent / ".data") / "chain"
LOCK = threading.RLock()
STAGES = ("translate", "gaps")
IDLE_MAX = 2  # presses in a row that moved nothing on (no row recorded, nothing set aside, no stage finished)


def _path(gid):
    return DATA / ("%s.json" % gid)


def load(gid):
    try:
        return json.loads(_path(gid).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def save(st):
    DATA.mkdir(parents=True, exist_ok=True)
    tmp = Path(str(_path(st["gid"])) + ".tmp")
    tmp.write_text(json.dumps(st, indent=1), encoding="utf-8")
    os.replace(tmp, _path(st["gid"]))


def games():
    return sorted(p.stem for p in DATA.glob("*.json")) if DATA.exists() else []


def begin(gid, machine, rec):
    """His own press of Raw C (the tool's onboarding route) starts a chain; any other run does not."""
    if rec.get("step") != 1 or not any(str(a).endswith("autoonboard.py") for a in rec.get("argv") or []):
        return
    with LOCK:
        save({"gid": gid, "on": True, "machine": machine, "rid": rec["id"], "presses": 1, "since": rec["started"], "why": "", "say": "", "waiting": "", "last": None,
              "also": list(rec.get("also") or []), "keep_on": bool(rec.get("keep_on"))})  # Keep it on this time: for the whole chain


def on(gid):
    st = load(gid)
    return bool(st and st["on"])


def stop(gid):
    """His Stop: the chain ends, so no further press starts. True when a chain was on."""
    with LOCK:
        st = load(gid)
        if not st or not st["on"]:
            return False
        _off(st, "you", "")
        save(st)
        return True


def _off(st, why, say):
    st.update(on=False, why=why, say=say, waiting="", ended=time.time())
    __import__("gm_qlog").note(st["gid"], "Raw C chain ended after %s press(es): %s %s" % (st.get("presses"), why, say))


def plain_why(msg):
    """A stage's message as one plain clause: no build timing fragments ("gen 14.2 s, ninja 0.9 s ..."), no job-registry tail, no empty "first error:"."""
    m = re.split(r"\s*\|\s*jobreg:", str(msg))[0]
    m = re.sub(r";?\s*first error:\s*steps:.*$", "", m)
    m = re.sub(r"\b(?:steps:\s*)?(?:gen|ninja|sccache|build|compile|run|symbolize|total)\b[^,;|]*?\d[\d.]*\s*s\b[^,;|]*(?:,\s*|$)", "", m)
    return re.sub(r"(?:;?\s*first error:)?[\s,;.]*$", "", m)


def _json(g, stage):
    try:
        return json.loads((Path(g["dir"]) / ".work" / "onboard" / (stage + ".json")).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def numbers(g):
    """The numbers of the newest translate verdict: rows recorded, scope, speed, parts that ran out of time."""
    return _json(g, "translate").get("numbers") or {}


def _n(x):
    return "{:,}".format(int(x))


def _counts(g):
    n = numbers(g)
    return "%s of %s parts are done." % (_n(n["rows recorded"]), _n(n["scope"])) if n.get("rows recorded") is not None and n.get("scope") else ""


def all_judged(n, c=None):
    """True when every part of the game has a verdict: its rows recorded cover its scope. A part the judge could not test has a row, so it counts as judged;
    the pass that ended with only those left has nothing more to do (2026-12-07: PenPen, 7,674 of 7,674 judged with 187 could not test, was labelled failed).
    n: the translate verdict's numbers; c: the streamed counts ({judged, PASS, FAIL, untested}), used when the verdict's numbers are behind."""
    scope = n.get("scope") or 0
    return scope > 0 and max(n.get("rows recorded") or 0, (c or {}).get("judged") or 0) >= scope


def _progress(g, stage, st):
    """True when the pass that just ended moved the work on: the verdict's own 'recorded this run' or 'set aside this run', else a change in its numbers."""
    n = _json(g, stage).get("numbers") or {}
    if "recorded this run" in n:
        return n["recorded this run"] > 0 or (n.get("set aside this run") or 0) > 0
    changed = n != (st.get("last") or {}).get(stage)
    st["last"] = dict(st.get("last") or {}, **{stage: n})
    return changed


def _tick(st):
    import gm_rawc
    import gm_routes
    import gm_steps
    gid = st["gid"]
    dn = __import__("gm_reach").down(st["machine"]) or (__import__("gm_srvretry").taken(st["machine"]) and "AWS took the server back; "
                                                         "Raw C carries on from its saved progress when the server is back.")
    if dn:  # the machine stopped answering (gm_reach.py) or AWS took it back (gm_takeback.py): no press starts and the chain does not end
        st["waiting"] = dn
        return None
    rec = gm_runs._read(gm_runs.DATA / (st["rid"] + ".json"))
    if not rec:
        return _off(st, "error", "It stopped: the record of its last press is gone.")
    gm_probe.refresh(rec)
    s = gm_runs.status(rec)
    if s["state"] == "running":
        st["waiting"] = ""
        return None
    g = gm_routes.GAME(gid)
    if s["state"] == "interrupted":  # AWS took the server back: no press starts until he presses Continue
        return _off(st, "interrupted", "")
    if s["state"] == "stopped":
        return _off(st, "you", "")
    cut = __import__("gm_srvretry").press_cut(st["machine"], rec, s)  # lost while away, could not reach it, a take-back: resume, not a pass that got nowhere
    if cut and __import__("gm_reach").get(st["machine"]).get("fails"):  # still not answering: no press is sent into it (Linux64, 2026-12-07)
        st["waiting"] = "The server did not answer the last press; Raw C carries on from its saved progress when it answers again."
        return None
    if gm_runs.active(gid):
        return None  # another run of this game (his own) is going: wait for it
    hold = __import__("gm_srvqview").paused(st["machine"], gid)
    if hold or st.get("held"):  # his Pause of this machine's queue: the press that was going has ended; none starts until he presses Start the queue
        if bool(hold) != bool(st.get("held")):
            __import__("gm_qlog").note(gid, "Raw C chain after pass %s: %s" % (st.get("presses"), hold or "the queue was started again; the next pass starts now."))
        st.update(held=bool(hold), waiting=hold)
        if hold:
            return None
    every = gm_rawc.verdicts(g, rec["started"])  # translate, the Dreamcast boot and register, gaps: this press's verdicts
    stages = [x for x in every if x["stage"] in STAGES]
    if gm_rawc.state_from(every) == "done":  # the conversion finished; a boot attempt that failed after it is Step 3's, and the same boot is not started again
        return _off(st, "done", "")
    bad = next((x for x in every if x["status"] == "error"), None)
    if bad:
        why = bad["message"] or "the %s stage failed" % bad["stage"]
        return _off(st, "error", "It stopped on a problem: %s." % plain_why(why)[:240])
    tx = next((x for x in every if x["stage"] == "translate"), {})
    if tx.get("status") == "partial":  # one slice of the pass ended at its bound
        moved = _progress(g, "translate", st)
    else:  # moved: this press wrote a final verdict itself (translate's, or a stage's after it); the next press starts at the first not done.
        # Not the translate "ok" verdicts() fills in from an earlier press: every press marks the stages after its first one stale, which
        # rewrites gaps.json, and that alone filled it in, so a boot killed by the wrapper every press read as moved (PenPen, 2026-12-07: 4 presses).
        own = gm_rawc.verdicts(g, rec["started"], fill=False)
        moved = any(x["status"] in ("ok", "not-applicable") for x in own)  # none (cut off, vanished, only marked stale): not a stop by itself
    if tx.get("status") == "partial" and all_judged(numbers(g), __import__("gm_stream")._held(Path(g["dir"]) / ".work" / "live").get("counts")):
        return _off(st, "done", (_counts(g) + __import__("gm_stream").line(gid)).strip())  # every part has a verdict (could not test counts as one): finished, not stalled
    st["idle"] = 0 if moved or cut else st.get("idle", 0) + 1
    st["blank"] = 0 if tx.get("status") not in (None, "none") else st.get("blank", 0) + 1  # presses in a row that left no translate verdict at all
    if st["idle"] >= IDLE_MAX and st["blank"] >= IDLE_MAX:  # not "no progress": the runs were cut off before translate could say anything
        return _off(st, "error", "It stopped because %d presses in a row ended with no translate verdict (cut off before it could write one); "
                    "read %s and, for a run on another machine, .work/onboard/remote.log there." % (IDLE_MAX, rec.get("log", "the press log")))
    if st["idle"] >= IDLE_MAX and tx.get("status") in ("ok", "not-applicable"):  # the conversion is done: the stages after it wrote nothing
        return _off(st, "noprogress", "It stopped because %d passes in a row ended before the steps after the conversion wrote a result. %s"
                    % (IDLE_MAX, _counts(g)))
    if st["idle"] >= IDLE_MAX:
        return _off(st, "noprogress", "It stopped because %d passes in a row got no further and nothing in them was stuck to set aside, so the problem "
                    "is around the game's functions, not in them. %s" % (IDLE_MAX, _counts(g)))
    info = gm_steps.run_info(gid, 1)
    if not info["ok"]:
        return _off(st, "blocked", "It stopped: %s" % info["why"])
    pk = next((p for p in info["picks"] if p["m"] == st["machine"]), None)
    if not pk or not pk["ok"]:
        why = pk["why"] if pk else "%s is not offered for this step now." % st["machine"]
        if pk and (pk.get("busy") or "on hold" in why):
            st["waiting"] = why + " It carries on by itself when that is over."
            return None
        return _off(st, "blocked", "It stopped: %s" % why)
    try:
        new = gm_steps.start_run(gid, st["machine"], 1, helpers=st.get("also") or [], keep_on=bool(st.get("keep_on")))
    except (OSError, ValueError) as e:
        if "busy" in str(e):
            st["waiting"] = str(e) + " It carries on by itself when that is over."
            return None
        return _off(st, "error", "It stopped: the next press could not start (%s)." % e)
    st.update(rid=new["id"], presses=st["presses"] + 1, waiting="")
    return None


def tick(gid):
    with LOCK:
        st = load(gid)
        if not st or not st["on"]:
            return
        try:
            _tick(st)
        except Exception as e:  # noqa: BLE001 (the app keeps serving; the chain stops for him with the plain reason)
            _off(st, "error", "It stopped on a problem in the app: %s" % e)
        save(st)


def loop_once():
    for gid in games():
        tick(gid)


def info(g):
    """For the page (/api/run/<game>?step=1): {on, machine, since, rows, scope, left_min, timeouts, waiting, why, say}."""
    st = load(g["id"]) or {}
    if st.get("why") == "error" and not st.get("on"):  # an old stop: it may be only the boot attempt after a finished conversion, or carry build timings
        import gm_rawc
        if gm_rawc.state_from(gm_rawc.verdicts(g, st.get("since", 0))) == "done":
            st = dict(st, why="done", say="")
        elif st.get("say"):
            st = dict(st, say=plain_why(st["say"]).rstrip(".") + ".")
    n = numbers(g)
    rows, scope = n.get("rows recorded"), n.get("scope")
    if st.get("on") and st.get("rid"):  # live: the rows its pass has recorded so far, read from the machine
        p = gm_probe.read_file({"id": st["rid"]})
        if p.get("rows") is not None and time.time() - p.get("t", 0) < 180 and (rows is None or p["rows"] >= rows):
            rows = p["rows"]
    rate = n.get("per minute")
    left = max(0, scope - rows) / rate if rate and scope and rows is not None else n.get("projected minutes left")
    if left is None and not n:
        import gm_rawc
        est = gm_rawc.estimate(g)
        left = est["hours"] * 60 if est else None
    return {"on": bool(st.get("on")), "machine": st.get("machine", ""), "since": st.get("since"), "presses": st.get("presses", 0), "rows": rows, "scope": scope,
            "left_min": round(left) if left is not None else None, "timeouts": n.get("timeouts at 300 s") or 0, "aside": n.get("set aside") or 0, "waiting": st.get("waiting", ""),
            "why": st.get("why", ""), "say": st.get("say", "") or ("You stopped it. " + _counts(g) if st.get("why") == "you" else ""),
            "ended": st.get("ended"), "share": __import__("gm_share").lines(g) if st.get("also") else {}}
