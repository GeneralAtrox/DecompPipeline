"""Game Monitor: the run buttons of the steps - what a step shows (can it start, machines, command, running run, last result) and starting it.
Every heavy job, his click or the automatic runner's (gm_auto.py), starts here, so only the machines he ticked (gm_autoset.py) take it.

Nearest existing: server.py run_info / start_run / launch - moved here unchanged apart from the machine ticks, so server.py stays under
400 lines and the runner can call the same code his buttons call (never a second way to start a step).
"""
import gm_agentwt
import gm_autoset
import gm_boot
import gm_gamewt
import gm_funcs
import gm_golive
import gm_jobs
import gm_nativiser
import gm_onboard
import gm_rawc
import gm_release
import gm_remote
import gm_routes
import gm_runs
import gm_states
import gm_timing
import gm_visible

MODS = {0: gm_onboard, 1: gm_rawc, 2: gm_boot, 3: gm_nativiser, 5: gm_golive, 6: gm_timing, 7: gm_release}  # one module per step that has a run button (the step's number, 0-based)
LABELS = {0: "Onboard", 1: "Run translate and judge", 2: "Check that it boots", 3: "Nativiser report", 5: "Go-live checks", 6: "60 fps check", 7: "Release"}


def picks(g, step):
    """The machines the step offers, with the ones he has not ticked turned off."""
    return gm_autoset.allowed(step, MODS[step].picks(g))


def run_info(gid, step=0):
    """Everything a step shows: can it start, machines, the command, the running run and the last result."""
    g, mod = gm_routes.GAME(gid), MODS[step]
    e = mod.eligibility(g)
    ok, why, job = e[:3]
    info = {"step": step, "ok": ok, "why": why, "det": e[3] if len(e) > 3 else "", "job": job, "picks": picks(g, step) if ok else [], "hold": gm_onboard.HOLD.exists(),
            "active": None, "last": None, "again": getattr(mod, "AGAIN", ""), "label": getattr(mod, "LABEL", "")}
    if step == 1:
        info["recorded"] = gm_funcs.recorded(g)
    if step in (2, 5, 6):  # his own visible game (Start the game), on Boot and on Playtest
        info["play"] = gm_visible.info(g)
    if step == 2:
        info["facts"] = gm_boot.facts(g)
    if hasattr(mod, "extra"):  # steps 4 and 6: slow parts, checklist, Go live (read only)
        info.update(mod.extra(g))
    try:
        gm_remote.refresh(gid)  # a job running on laptop2 or MAGNUS: one short read, at most every 30 s, only when the page asks
    except (OSError, ValueError):
        pass
    runs = [r for r in gm_runs.runs_for(gid) if r["step"] == step]
    if ok:
        m = next((p["m"] for p in info["picks"] if p["ok"]), None)
        info["shown"] = shown_for(g, mod, step, m) if m else ""
    for r in runs[:1]:
        stages = (gm_remote.verdicts(r, {"golive": "puts the new build on the live line"} if r.get("label") == "Go live" else mod.SAYS) if r.get("remote")
                  else mod.verdicts(gm_jobs.game_for(g, step), r["started"]))
        r = dict(r, stages=stages, tail=gm_runs.tail(r))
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
    return j["shown"] if j else mod.command(g, m, gm_onboard.remote_path(g, m))[1]


def start_run(gid, machine, step=0, rec=None, kit=None, game_copy=None, again=False):
    """rec: the recording he picked from the step's list (steps 6 and 7: a path the helper listed, checked again by the module).
    kit: an agent's fix worktree (gm_agentwt.py) the run takes the kit from instead of the app's own copy (the check after a fix).
    game_copy: the fix's game copy (gm_gamewt.prepare); when it holds commits they go to the machine's game checkout first."""
    if step == 0:
        return launch(gm_routes.GAME(gid), machine)
    g, mod = gm_routes.GAME(gid), MODS[step]
    ok, why = mod.eligibility(g)[:2]
    if not ok:
        raise ValueError(why)
    ps = picks(g, step)
    if machine not in [p["m"] for p in ps if p["ok"]]:
        raise ValueError("That machine cannot run it: " + next((p["why"] for p in ps if p["m"] == machine), "not offered."))
    j = gm_jobs.job(g, step, machine)  # what the game's records say runs there (gm_jobs.py), else the module's own command
    if gm_gamewt.commits(game_copy) and j and j["kind"] == "remote":
        raise ValueError("this check cannot take a fix to the game's own files yet")
    if j and j["kind"] == "remote":
        return gm_remote.start(gid, step, mod.LABEL, machine, dict(j, kit=kit) if kit else j)
    argv, shown = (j["argv"], j["shown"]) if j else mod.command(g, machine, gm_onboard.remote_path(g, machine), *([rec or None] if step in (5, 6) else []), **({"again": True} if again and step == 6 else {}))
    env = mod.env_for(g) if hasattr(mod, "env_for") else getattr(mod, "ENV", None)  # the final-timing / launcher-check mark (CLAUDE.md)
    argv, cwd = gm_agentwt.kit_argv(argv, gm_onboard.KIT, kit)
    if gm_gamewt.commits(game_copy):
        if "--remote-project" not in argv:
            raise ValueError("a fix to the game's own files is checked only on laptop2 or MAGNUS (its commit is sent to the game's checkout "
                             "there, never into the game's folder here); tick one of them for the boot check")
        shown += "   (%s)" % gm_gamewt.send(machine, game_copy, argv[argv.index("--remote-project") + 1])
    return gm_runs.start(gid, step, mod.LABEL, machine, argv, cwd, g["dir"], mod.LIMIT, shown + ("   (the kit from %s)" % kit if kit else ""), env)


def launch(g, machine, disc=None):
    """The one start path for Onboard: the game page's button, the wizard's and the runner's all end here (disc: the wizard's pick)."""
    ok, why = gm_onboard.eligibility(g, disc)[:2]
    if not ok:
        raise ValueError(why)
    ps = gm_autoset.allowed(0, gm_onboard.picks(g, disc))
    if machine not in [p["m"] for p in ps if p["ok"]]:
        raise ValueError("That machine cannot run it: " + next((p["why"] for p in ps if p["m"] == machine), "not offered."))
    argv, shown = gm_onboard.command(g, machine, gm_onboard.remote_path(g, machine), disc)
    return gm_runs.start(g["id"], 0, "Onboard", machine, argv, gm_onboard.KIT, g["dir"], gm_onboard.LIMIT, shown)
