"""Game Monitor: automatic mode - one Run button per game walks the fixed route: onboard, translate and judge, the headless boot, (his
playtest of the opening and main menu), timing, the nativiser, (Go live), (Release). The bracketed three are his: the run always stops there.
Each step's own check decides pass or fail (its verdict files, read by the step's module), never an agent. A failed step's items go
through playbooks (gm_autofix.py). With "stop after every step" on, it runs one step and waits for him. Pause stops after the current step.
State: GM_DATA/auto/<game>.json, so a restart of the app resumes where it was. Moved on by loop() every few seconds.

Nearest existing: gm_agents.py tick / loop (moves the whole-queue agent run on, state on disk) - same pattern; that one walks queue items
with one agent, this walks a game's steps, and starts each step through gm_steps.py, the code his own buttons use.
"""
import json
import os
import threading
import time
import traceback
from pathlib import Path

import gm_autofix
import gm_autoset
import gm_boot
import gm_chain
import gm_nativiser
import gm_remote
import gm_routes
import gm_runs
import gm_states
import gm_steps

DATA = gm_autoset.DATA
LOCK = threading.RLock()
ROUTE = [{"k": "onboard", "step": 0, "say": "Onboard"},
         {"k": "rawc", "step": 1, "say": "Translate and judge"},
         {"k": "boot", "step": 2, "say": "Boot to the main menu (headless)"},
         {"k": "playtest", "step": 5, "say": "Your playtest of the opening and main menu", "user": True,
          "ask": "Play the opening and the main menu (Start the game on step 3), with recording on. Then press Carry on."},
         {"k": "timing", "step": 6, "say": "Timing on your laptop"},
         {"k": "nativ", "step": 3, "say": "Nativiser report"},
         {"k": "golive", "step": 5, "say": "Go live", "user": True, "ask": "Run the go-live checks and press Go live on step 6 if you want it live. Then press Carry on."},
         {"k": "release", "step": 7, "say": "Release", "user": True, "ask": "Approve the release on step 8 when you want it out. Then press Carry on."}]


def _path(gid):
    return DATA / ("game-%s.json" % gid)


def load(gid):
    try:
        return json.loads(_path(gid).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def save(st):
    DATA.mkdir(parents=True, exist_ok=True)
    tmp = Path(str(_path(st["gid"])) + ".tmp")
    tmp.write_text(json.dumps(st, indent=1, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, _path(st["gid"]))


def _ev(st, kind, text):
    st["events"].append({"t": time.time(), "kind": kind, "text": text, "step": ROUTE[min(st["i"], len(ROUTE) - 1)]["say"]})
    st["events"] = st["events"][-300:]


def run(gid):
    """His Run (or Carry on) button: starts the route, or goes on from where it stopped. At a stop of his own, Carry on means he did it."""
    gm_routes.GAME(gid)
    with LOCK:
        st = load(gid)
        if st and st["on"]:
            raise ValueError("It is already running.")
        if not st or st["i"] >= len(ROUTE):
            st = {"gid": gid, "on": False, "i": 0, "phase": "start", "pause": False, "events": [], "started": time.time(), "night": gm_autoset.night_key()}
        if st.get("why") == "user":
            _ev(st, "you", "You said: done. Carrying on.")
            st["i"] += 1
        if st["i"] >= len(ROUTE):
            _stop(st, "done", "The route is finished.")
            save(st)
            return
        st.update(on=True, pause=False, why="", phase="start", ended=None)
        if st.get("night") != gm_autoset.night_key():  # a new night: a new morning summary
            st.update(night=gm_autoset.night_key(), events=[], started=time.time())
        _ev(st, "info", "Started by you.")
        save(st)
    tick_game(gid)


def pause(gid):
    with LOCK:
        st = load(gid)
        if not st or not st["on"]:
            raise ValueError("It is not running.")
        st["pause"] = True
        _ev(st, "info", "You pressed Pause: it stops after the current step.")
        save(st)


def _stop(st, why, text):
    st.update(on=False, why=why, ended=time.time())
    _ev(st, "stop", text)


def _advance(st, passed_text=None, skip=False):
    if passed_text:
        _ev(st, "skip" if skip else "pass", passed_text)
    st["i"] += 1
    st.update(phase="start", fix=None, rid=None, chunks=0)
    if st["i"] >= len(ROUTE):
        return _stop(st, "done", "The route is finished.")
    if st.get("pause"):
        return _stop(st, "paused", "Paused, as you asked. Press Run to go on.")
    if gm_autoset.get()["stop_each"] and not skip and not ROUTE[st["i"]].get("user"):
        return _stop(st, "step", "Stopped after the step, as your setting says. Press Run for the next step.")


def tick_game(gid):
    with LOCK:
        st = load(gid)
        if not st or not st["on"]:
            return
        try:
            _tick(st)
        except Exception as e:  # noqa: BLE001 (the app keeps serving; the plain error is in the summary and the run stops for him)
            _stop(st, "error", "The automatic run stopped on an error in the app: %s" % e)
            print("Automatic run", gid, traceback.format_exc(), flush=True)
        save(st)


def _tick(st):
    r, g = ROUTE[st["i"]], gm_routes.GAME(st["gid"])
    if st["phase"] == "start":
        return _start(st, r, g)
    if st["phase"] == "run":
        return _running(st, r, g)
    if st["phase"] == "fix":
        if gm_autofix.tick(g, st["fix"]["items"], lambda k, t: _ev(st, k, t)):
            c = gm_autofix.counts(st["fix"]["items"])
            _advance(st, "%s: %d fixed, %d parked for you." % (r["say"], c["fixed"], c["parked"]))
    return None


def _state(gid, step):
    return ((gm_states.merged([gid]).get(gid) or {}).get("steps") or {}).get(str(step)) or {}


def _start(st, r, g):
    gid, step = g["id"], r["step"]
    if r.get("user"):
        if _state(gid, step).get("state") == "done" and r["k"] == "release":
            return _advance(st, "%s is recorded as done." % r["say"], True)
        _stop(st, "user", "Waits for you: " + r["ask"])
        return None
    if _state(gid, step).get("state") == "done":
        return _advance(st, "%s was already done; skipped." % r["say"], True)
    if gm_runs.active(gid):
        return None  # a run he started himself is going: wait for it
    pf = gm_boot.plain_fail(g) if r["k"] == "boot" else None
    if pf:  # the boot attempt of the Raw C route already failed: the same boot would fail the same way, so it is not started again
        _ev(st, "parked", "%s was tried at the end of Raw C and failed: %s" % (r["say"], pf[0]))
        return _advance(st)
    info = gm_steps.run_info(gid, step)
    if not info["ok"]:
        _ev(st, "parked", "%s cannot start: %s" % (r["say"], info["why"]))
        return _advance(st)
    m, why = gm_autoset.choose(info["picks"])
    if why == "busy":
        if st.get("waiting") != "busy":
            _ev(st, "info", "%s waits for a free machine." % r["say"])
            st["waiting"] = "busy"
        return None
    if not m:
        _ev(st, "parked", "%s: no machine you ticked can run it (%s)." % (r["say"], why))
        return _advance(st)
    try:
        rec = gm_steps.start_run(gid, m, step)
    except (OSError, ValueError) as e:
        _ev(st, "parked", "%s could not start on %s: %s" % (r["say"], m, e))
        return _advance(st)
    st.update(phase="run", rid=rec["id"], machine=m, waiting="")
    gm_chain.begin(gid, m, rec)  # Raw C: the route is his own press, so the passes carry on by themselves (gm_chain.py)
    _ev(st, "info", "%s started on %s.%s" % (r["say"], m, " " + gm_autoset.WARN if m == "Main laptop" else ""))
    return None


def _verdict(r, g, run):
    """(passed, plain sentence) from the step's own check, as its module reads it. None when the run is not over."""
    step, mod = r["step"], gm_steps.MODS[r["step"]]
    if run["state"] == "running":
        return None
    stages = run.get("stages") or []
    ss = mod.state_from(stages) if run["state"] == "finished" else None
    bad = next((x for x in stages if x["status"] in ("error", "partial")), None)
    why = ("%s: %s" % (bad["stage"], bad["message"])) if bad and bad.get("message") else {"timeout": "it ran out of time", "lost": "the run vanished",
                                                                                         "stopped": "it was stopped"}.get(run["state"], "it did not finish")
    if step == 6:  # the timing run passes when it wrote a verdict; pass or fail of 60 fps is his to accept
        ok = bool(stages) and stages[0]["status"] == "ok"
        return ok, (stages[0]["message"] if ok else why)
    if step == 3:
        ok = ss == "part"
        slow = (gm_nativiser.slow_parts(g) or {}).get("parts") or []
        return ok, ("The report lists %d slow part%s (no playbook for native rewrites yet: they wait for you)." % (len(slow), "" if len(slow) == 1 else "s") if ok else why)
    if step == 2:
        return ss == "part", "it built and booted headless" if ss == "part" else why
    good = ("done",) if step == 0 else ("done", "part")  # onboarding passes only when all six stages are done
    return ss in good, why if ss not in good else "done"


def _running(st, r, g):
    gid, step = g["id"], r["step"]
    try:
        gm_remote.refresh(gid)
    except (OSError, ValueError):
        pass
    if step == 1 and gm_chain.on(gid):  # the chain starts the next passes; the route waits until it ends
        st["rid"] = gm_chain.load(gid)["rid"]
        return None
    if step == 1 and (gm_chain.load(gid) or {}).get("rid"):
        st["rid"] = gm_chain.load(gid)["rid"]  # the chain's last press is the one judged
    info = gm_steps.run_info(gid, step)
    run = info["active"] if info["active"] and info["active"]["id"] == st["rid"] else info["last"]
    if not run or run["id"] != st["rid"]:
        rec = gm_runs._read(gm_runs.DATA / (st["rid"] + ".json"))
        if rec and gm_runs.status(rec)["state"] == "running":
            return None
        _ev(st, "parked", "%s: its run record is gone." % r["say"])
        return _advance(st)
    v = _verdict(r, g, run)
    if v is None:
        return None
    ok, say = v
    if run["state"] == "stopped":
        _ev(st, "parked", "%s was stopped by you." % r["say"])
        return _advance(st)
    if ok and step != 1:
        return _advance(st, "%s passed: %s" % (r["say"], say))
    pf = gm_boot.plain_fail(g) if step == 2 and not ok else None
    if pf and pf[2]:  # the edge of what the kit supports on this console: kit work, no fix items
        _ev(st, "parked", "%s: %s" % (r["say"], pf[0]))
        return _advance(st)
    if step in (1, 2) and (ok or run["state"] in ("finished", "timeout")):
        items, note = gm_autofix.make(g, step, run)
        if note:
            _ev(st, "info", note)
        if not items:
            return _advance(st, "%s passed: no function fails the judge." % r["say"]) if ok else (_ev(st, "parked", "%s failed: %s" % (r["say"], say)), _advance(st))[1]
        st.update(phase="fix", fix={"items": items})
        _ev(st, "fail", "%s: %d item%s to fix (%s)." % (r["say"], len(items), "" if len(items) == 1 else "s", ", ".join(i["q"] for i in items)))
        return None
    _ev(st, "parked", "%s failed: %s (no playbook for this yet)." % (r["say"], say))
    return _advance(st)


def games():
    return sorted(p.stem[5:] for p in DATA.glob("game-*.json")) if DATA.exists() else []


def loop():
    while True:
        __import__("gm_update").gate()  # nothing new starts while an update is applied
        try:
            gm_chain.loop_once()  # Raw C passes that carry on by themselves (his own press started them)
        except Exception as e:  # noqa: BLE001
            print("Raw C chain", e, flush=True)
        try:
            __import__("gm_wait").tick()  # a step he pressed while its machine was busy starts once it frees (gm_wait.py)
        except Exception as e:  # noqa: BLE001
            print("Start when free", e, flush=True)
        try:
            __import__("gm_srvqueue").tick()  # each added machine's queue of games (gm_srvqueue.py)
        except Exception as e:  # noqa: BLE001
            print("Server queue", e, flush=True)
        try:
            __import__("gm_srvhome").tick()  # each game's small results copied home while it runs there (gm_srvhome.py)
        except Exception as e:  # noqa: BLE001
            print("Results home", e, flush=True)
        try:
            __import__("gm_srvbatchrun").tick()  # a server batch's time limit on the server, and its progress read (gm_srvbatchrun.py)
        except Exception as e:  # noqa: BLE001
            print("Server batch", e, flush=True)
        try:
            __import__("gm_autostop").tick()  # a machine he marked shuts down once its last run ended (gm_autostop.py)
        except Exception as e:  # noqa: BLE001
            print("Shut down after a run", e, flush=True)
        for gid in games():
            try:
                tick_game(gid)
            except Exception as e:  # noqa: BLE001 (a game that left the list: the others go on)
                print("Automatic run", gid, e, flush=True)
        time.sleep(10)
