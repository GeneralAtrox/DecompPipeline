"""Game Monitor: the run buttons of the steps - what a step shows (can it start, machines, command, running run, last result) and starting it.
Every heavy job, his click or the automatic runner's (gm_auto.py), starts here, so only the machines he ticked (gm_autoset.py) take it.

Nearest existing: server.py run_info / start_run / launch - moved here unchanged apart from the machine ticks, so server.py stays under
400 lines and the runner can call the same code his buttons call (never a second way to start a step).
"""
from pathlib import Path

import gm_agentwt
import gm_autoset
import gm_boot
import gm_chain
import gm_gamewt
import gm_funcs
import gm_golive
import gm_hosts
import gm_jobs
import gm_move
import gm_nativiser
import gm_onboard
import gm_probe
import gm_rawc
import gm_release
import gm_remote
import gm_routes
import gm_runs
import gm_selfcheck
import gm_space
import gm_srvjob
import gm_states
import gm_timing
import gm_visible

MODS = {0: gm_onboard, 1: gm_rawc, 2: gm_boot, 3: gm_nativiser, 5: gm_golive, 6: gm_timing, 7: gm_release}  # one module per step that has a run button (the step's number, 0-based)
LABELS = {0: "Onboard", 1: "Run translate and judge", 2: "Check that it boots", 3: "Nativiser report", 5: "Go-live checks", 6: "60 fps check", 7: "Release"}


def picks(g, step):
    """The machines the step offers, with the ones he has not ticked turned off."""
    return gm_selfcheck.picks(g, step, gm_autoset.allowed(step, no_room(g, step, workspace_picks(g, step, MODS[step].picks(g))), g["id"]))


def no_room(g, step, ps):
    """A remote machine whose last disk check (gm_space.py, cached: no ssh here) says the step would not fit is not offered: its one plain
    sentence, and the game whose Bring back and clear frees room."""
    out = []
    for p in ps:
        s = gm_space.short(g, step, p["m"]) if p.get("ok") else None
        out.append(dict(p, ok=False, why=s["why"], space=s) if s else p)
    return out


def limit_for(g, step, machine):
    """The time limit start_run gives the run on that machine (the number that goes into the run record): a recorded remote job ends within
    gm_remote.LIMIT, anything else runs under the step module's own LIMIT."""
    j = gm_jobs.job(g, step, machine)
    return min(j.get("limit", gm_remote.LIMIT), gm_remote.LIMIT) if j and j["kind"] == "remote" else MODS[step].LIMIT


NEEDS_WS = (1, 2)  # Raw C and the boot check run the onboarding tool on <game>/decomp/project.json (Onboard makes it; the nativiser reads the port's own files)


def ws_home(g):
    """The machine LOCATIONS.md records the game's workspace on (laptop2 or MAGNUS), else a machine he added that its onboarding ran on, or None."""
    w = gm_hosts.where(g)
    return gm_rawc.elsewhere(g)[0] or (w if gm_hosts.is_added(w) else None) or gm_hosts.onboarded_on(g)[0]


def workspace_picks(g, step, ps):
    """workspace_home_picks, and while a move of the files is cut off half way (gm_move.cut) no machine is offered: finishing it comes first."""
    ps = workspace_home_picks(g, step, ps)
    if step in NEEDS_WS and gm_move.cut(g):
        why = "Moving %s's working files stopped part way; press Finish moving them first." % g["name"]
        ps = [dict(p, ok=False, why=why) if p.get("ok") else p for p in ps]
    return ps


def workspace_home_picks(g, step, ps):
    """A machine that does not hold the game's workspace is not offered (ok False, nows True, the plain sentence). Known from the game's own folder and its
    LOCATIONS.md rows, no ssh: this laptop when <game>/decomp has no workspace; another machine only when LOCATIONS.md names a different home."""
    if step not in NEEDS_WS or not g.get("dir") or gm_jobs.machines(g, step):  # a recorded job names its own workspace
        return ps
    if (Path(g["dir"]) / "decomp" / "project.json").is_file() or any(not w.get("machine") for w in gm_funcs.workspaces(g)):
        return ps
    home, out = ws_home(g), []
    for p in ps:
        cov = gm_hosts.is_added(p["m"]) and any(i["gid"] == g.get("id") and i.get("coverage") and i["state"] in ("waiting", "onboard", "rawc")
                                                 for i in __import__("gm_srvqueue").load(p["m"]).get("items", []))
        if p.get("ok") and not cov and p["m"] != home and (p["m"] == "Main laptop" or home):
            here = "this laptop" if p["m"] == "Main laptop" else p["m"]
            p = dict(p, ok=False, nows=True, why="%s's working files are %s, so this step cannot run %s." % (
                g["name"], ("on %s, not on %s" % (home, here)) if home else "not on this laptop", "here" if p["m"] == "Main laptop" else "there"))
            if home:  # the one button that brings them here (gm_move.py): ok False with the plain reason when it cannot run now
                p["move"] = gm_move.offer(g, home, p["m"])
            elif p["m"] == "Main laptop":  # on no machine: made here from the disc (gm_move.setup_offer)
                p["setup"] = gm_move.setup_offer(g, p["m"])
        out.append(p)
    return out


def refusal(ps, machine):
    """The plain reason a machine is not taken: a busy machine or one without the workspace says only its sentence."""
    p = next((p for p in ps if p["m"] == machine), None)
    return p["why"] if p and (p.get("busy") or p.get("nows") or p.get("space")) else "That machine cannot run it: " + (p["why"] if p else "not offered.")


def run_info(gid, step=0):
    """Everything a step shows: can it start, machines, the command, the running run and the last result."""
    g, mod = gm_routes.GAME(gid), MODS[step]
    e = gm_selfcheck.apply(g, step, mod.eligibility(g))  # a kit file the step needs is missing: the sentence replaces the button (cached answer)
    ok, why, job = e[:3]
    info = {"step": step, "ok": ok, "why": why, "det": e[3] if len(e) > 3 else "", "job": job, "picks": picks(g, step) if ok else [], "hold": gm_onboard.HOLD.exists(),
            "active": None, "last": None, "again": getattr(mod, "AGAIN", ""), "label": getattr(mod, "LABEL", "")}
    if step == 1:
        info["recorded"] = gm_funcs.recorded(g)
        info["helpers"] = __import__("gm_share").offers(g) if ok else []  # Also use: every other machine that can take a part
    if step in (2, 5, 6):  # his own visible game (Start the game), on Boot and on Playtest
        info["play"] = gm_visible.info(g)
    if step == 1:
        info["result"] = gm_rawc.result_line(g)  # the plain result of the conversion (shown when it finished)
    if step == 2:
        info["facts"] = gm_boot.facts(g)
        pf = gm_boot.plain_fail(g)
        info["plain_fail"] = {"say": pf[0], "tech": pf[1], "edge": pf[2]} if pf else None  # edge: the kit's known limit, no Fix prompt
    if hasattr(mod, "extra"):  # steps 4 and 6: slow parts, checklist, Go live (read only)
        info.update(mod.extra(g))
    try:
        gm_remote.refresh(gid)  # a job running on laptop2 or MAGNUS: one short read, at most every 30 s, only when the page asks
        last = gm_runs.runs_for(gid)[:1]
        if last:
            gm_probe.refresh(last[0])  # a press over ssh: still going there although this side ended? how many rows so far (gm_probe.py)
    except (OSError, ValueError):
        pass
    if step == 1:
        info["chain"] = gm_chain.info(g)
    info["wait"] = __import__("gm_wait").view(gid, step)  # pressed while its machine was busy: starts by itself when it frees (gm_wait.py)
    there = gm_hosts.onboarded_on(g)[0]
    info["files_on"] = there and "%s's files are on %s: its Onboard ran there, so its steps run there." % (g["name"], there)
    every = [r for r in gm_runs.runs_for(gid) if not r.get("move")]  # a move of the working files is shown by its own box (info["move"])
    runs = [r for r in every if r["step"] == step]
    info["times"] = [{"step": r["step"], "label": r.get("label", ""), "machine": r["machine"], "state": r["state"], "started": r["started"],
                      "secs": round(r["ended"] - r["started"])} for r in every if r.get("ended")]  # wall-clock time of each ended run (the page's Time taken)
    if ok and step in MODS:
        try:
            info["limits"] = {p["m"]: limit_for(g, step, p["m"]) for p in info["picks"] if p["ok"]}  # what the start path will really use
        except ValueError:
            info["limits"] = {}
    if step in NEEDS_WS:
        info["ws_home"] = ws_home(g)
        info["move"] = gm_move.info(g)
    if ok:
        m = next((p["m"] for p in info["picks"] if p["ok"]), None)
        info["shown"] = shown_for(g, mod, step, m) if m else ""
    for r in runs[:1]:
        stages = (gm_remote.verdicts(r, {"golive": "puts the new build on the live line"} if r.get("label") == "Go live" else mod.SAYS)
                  if r.get("remote") and not gm_srvjob.local_verdicts(r)
                  else mod.verdicts(gm_jobs.game_for(g, step), r["started"]))
        r = dict(r, stages=gm_rawc.later(stages) if step == 1 else stages, tail=gm_runs.tail(r))  # only the boot attempt failed: that is Step 3's
        if r["state"] == "running":
            info["active"] = r
        else:
            info["last"] = r
            ss = mod.state_from(stages)
            if r["state"] == "finished" and not r["applied"] and ss:
                gm_states.set_from_run(gid, step, ss, "%s ran on %s: %s." % (LABELS[step], r["machine"], ss), r["log"])
                gm_runs.mark_applied(r["id"])
    return info


def shown_for(g, mod, step, m):
    j = gm_jobs.job(g, step, m)
    return j["shown"] if j else mod.command(g, m, gm_onboard.onboard_path(g, m) if step == 0 else gm_onboard.step_path(g, m, step))[1]


def start_run(gid, machine, step=0, rec=None, kit=None, game_copy=None, again=False, helpers=(), keep_on=False):
    """rec: the recording he picked from the step's list (steps 6 and 7: a path the helper listed, checked again by the module).
    kit: an agent's fix worktree (gm_agentwt.py) the run takes the kit from instead of the app's own copy (the check after a fix).
    game_copy: the fix's game copy (gm_gamewt.prepare); when it holds commits they go to the machine's game checkout first."""
    if step == 0:
        return launch(gm_routes.GAME(gid), machine, keep_on=keep_on)
    g, mod = gm_routes.GAME(gid), MODS[step]
    ok, why = mod.eligibility(g)[:2]
    if not ok:
        raise ValueError(why)
    gm_selfcheck.require(g, step, machine)  # the kit's imports resolve for this step (cached per kit state)
    gm_space.guard(g, step, machine)  # a remote machine with too little room for the step: the step does not start
    ps = picks(g, step)
    if machine not in [p["m"] for p in ps if p["ok"]]:
        raise ValueError(refusal(ps, machine))
    j = gm_jobs.job(g, step, machine)  # what the game's records say runs there (gm_jobs.py), else the module's own command
    if gm_gamewt.commits(game_copy) and j and j["kind"] == "remote":
        raise ValueError("this check cannot take a fix to the game's own files yet")
    if j and j["kind"] == "remote" and step == 1 and helpers:
        raise ValueError("this game's Raw C on %s is started from its own records, which cannot take other machines yet; untick them to start it" % machine)
    if j and j["kind"] == "remote":
        return gm_remote.start(gid, step, mod.LABEL, machine, dict(j, kit=kit) if kit else j)
    sj = None if (j or kit or game_copy) else gm_srvjob.job(g, step, machine)  # Onboard / Raw C on a machine he added: detached there
    if sj:
        if helpers:
            raise ValueError("Raw C on %s runs on that machine by itself; untick the other machines to start it there." % machine)
        return gm_remote.start(gid, step, mod.LABEL, machine, dict(sj, extra={"keep_on": True} if keep_on else {}))
    argv, shown = (j["argv"], j["shown"]) if j else mod.command(g, machine, gm_onboard.step_path(g, machine, step), *([rec or None] if step in (5, 6) else []), **({"again": True} if again and step == 6 else {}))
    more = __import__("gm_share").args(g, machine, helpers) if step == 1 and helpers else []  # Raw C on more machines
    argv, shown = argv + more, " ".join([shown] + more)
    env = mod.env_for(g) if hasattr(mod, "env_for") else getattr(mod, "ENV", None)  # the final-timing / launcher-check mark (CLAUDE.md)
    argv, cwd = gm_agentwt.kit_argv(argv, gm_onboard.KIT, kit)
    if gm_gamewt.commits(game_copy):
        if "--remote-project" not in argv:
            raise ValueError("a fix to the game's own files is checked only on laptop2 or MAGNUS (its commit is sent to the game's checkout "
                             "there, never into the game's folder here); tick one of them for the boot check")
        shown += "   (%s)" % gm_gamewt.send(machine, game_copy, argv[argv.index("--remote-project") + 1])
    return gm_runs.start(gid, step, mod.LABEL, machine, argv, cwd, g["dir"], limit_for(g, step, machine), shown + ("   (the kit from %s)" % kit if kit else ""), env,
                         dict({"also": [m for m in dict.fromkeys(helpers) if m != machine]} if more else {}, **({"keep_on": True} if keep_on else {})) or None)


def launch(g, machine, disc=None, keep_on=False):
    """The one start path for Onboard: the game page's button, the wizard's and the runner's all end here (disc: the wizard's pick)."""
    ok, why = gm_onboard.eligibility(g, disc)[:2]
    if not ok:
        raise ValueError(why)
    gm_selfcheck.require(g, 0, machine)
    gm_space.guard(g, 0, machine)
    ps = gm_autoset.allowed(0, gm_onboard.picks(g, disc), g["id"])
    if machine not in [p["m"] for p in ps if p["ok"]]:
        raise ValueError(refusal(ps, machine))
    sj = gm_srvjob.job(g, 0, machine, disc)  # a machine he added: detached there, polled (gm_srvjob.py)
    if sj:
        return gm_remote.start(g["id"], 0, "Onboard", machine, dict(sj, extra={"keep_on": True} if keep_on else {}))
    argv, shown = gm_onboard.command(g, machine, gm_onboard.onboard_path(g, machine), disc)
    return gm_runs.start(g["id"], 0, "Onboard", machine, argv, gm_onboard.KIT, g["dir"], gm_onboard.LIMIT, shown, extra={"keep_on": True} if keep_on else None)
