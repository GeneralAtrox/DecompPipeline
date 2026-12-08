"""Game Monitor: step 2 (Raw C): can it start, the exact command a click runs, and the result read from the tool's own verdict files.

Nearest existing: gm_onboard.py (step 1, same shape). Two existing kit routes, chosen per game:
- onboarded by the tool (its census verdict in .work/onboard): the onboarding tool's translate and gaps stages
  (autoonboard.py --from translate --until gaps), results in .work/onboard/translate.json and gaps.json;
- set up by hand (a workspace with project.json in the game's decomp folder): what docs/NEW_GAME.md section 4 tells agents to run,
  tools/translate_backlog.py --project WS --record over the functions the workspace has prepared (no Ghidra), under jobreg and
  bounded; its --json goes to <game>/.work/gm-runs/rawc-translate.json and its verdicts merge into WS/state/translator_verdicts.json,
  which the translator page reads.
"""
import json
import re
import sys
import time
from pathlib import Path

import gm_funcs
import gm_jobs
import gm_kit
import gm_onboard

KIT = gm_onboard.KIT
LABEL = "Run translate and judge"
LIMIT = 4200  # this side of one press: the ssh sync (up to 900 s) and one translate slice of 2900 s; the press never starts a second slice (--partial-again 0), gm_chain.py starts the next
HAND_S = 3500  # bounded.py's limit for one hand-made pass (inside the helper's LIMIT)
SAYS = {"translate": "converts every function to C and judges it", "boot": "(Dreamcast only: the tool builds and boots it at this point)",
        "register": "(Dreamcast only: the launcher's entry)", "gaps": "lists what is not translated, and why"}
HAND_SAY = "translates every prepared function to C, judges it, and keeps each one that passes"
AGAIN = ("It resumes where the translate pass stopped and keeps every function already recorded; nothing is deleted. "
         "It marks the later stages (the boot check, the launcher entry) as out of date, and a full pass over thousands of functions takes hours.")
HAND_AGAIN = ("It translates and judges every prepared function again and keeps each new pass; nothing is deleted. "
              "A run that failed or ran out of time is not repeated unchanged: the kit's job list refuses it.")
MACH = {"laptop2": "laptop2", "MAGNUS": "MAGNUS"}


def stage_names(game):
    o = gm_kit.order(gm_onboard.CONS.get(game["console"], ""))
    return o[o.index("translate"):o.index("gaps") + 1] if "translate" in o and "gaps" in o else ["translate", "gaps"]


def _harnessed(ws):
    h = Path(ws) / "harness"
    return sum(1 for x in h.iterdir() if (x / "meta.json").is_file()) if h.is_dir() else 0


def onboarded(game):
    return gm_kit.needs_met(game, "translate")[0]


def hand(game):
    """The hand-made workspace on this laptop with the most prepared functions: {name, path, n} (n 0 when none is prepared), or None."""
    best = None
    for w in [w for w in gm_funcs.workspaces(game) if not w.get("machine")]:  # not a copy from another machine
        n = _harnessed(w["path"])
        if best is None or n > best["n"]:
            best = dict(w, n=n)
    return best


def elsewhere(game):
    """The other machine whose workspace the game's LOCATIONS.md records (laptop2 or MAGNUS), and that path; (None, '') when none."""
    for m in ("laptop2", "MAGNUS"):
        for e in (game.get("loc") or {}).get(m, []):
            if "workspace" in e["what"].lower() and "absent" not in e["what"].lower():
                return m, e["path"]
    return None, ""


def resume_at(game):
    """The stage a press starts at: translate, unless translate is done and a stage after it is not (a press ends after a long translate
    slice, autoonboard.leave_rest, so the stages after it get their own press); every stage done: translate (he presses it again)."""
    names = stage_names(game)
    st = {x["stage"]: x["status"] for x in gm_onboard.read_stages(game, names, {}, 0)}
    rest = [n for n in names if st.get(n) not in ("ok", "not-applicable")]
    return rest[0] if rest and st.get("translate") in ("ok", "not-applicable") else "translate"


def out_json(game):
    return Path(game["dir"]) / ".work" / "gm-runs" / "rawc-translate.json"  # gm_runs.start makes .work/gm-runs before the run starts


def eligibility(game, disc=None):
    """(ok, plain reason, job for 'Copy prompt' or None, details for agents)."""
    if not game.get("dir"):
        return False, "This game has no folder on the main laptop yet.", "find", ""
    if gm_jobs.machines(game, 1):  # the game's records name the machine, workspace and command (gm_jobs.py)
        return True, "", None, gm_jobs.details(game, 1)
    key = gm_onboard.CONS.get(game["console"])
    if not key:
        return False, "The app cannot translate %s games yet." % game["console"], "console", ""
    kind, why = gm_kit.adapter(key, "translate")
    if kind != "built":
        return False, "The app cannot translate %s games yet." % game["console"], "console", why
    if onboarded(game):
        return True, "", None, ""
    w = hand(game)
    if w and w["n"]:
        return True, "", None, ""
    m, p = elsewhere(game)
    if m:
        return (False, "Its workspaces on %s are copies kept for another tool, and none on this laptop is prepared for judging." % m, "rawc-remote",
                "Workspace on %s (LOCATIONS.md): %s. The command there would be: py -3.12 tools/jobreg.py run --why ... -- tools/bounded.py %d -- "
                "tools/translate_backlog.py --project <that workspace> --record. %s" % (m, p, HAND_S, ("This laptop's copy (%s) has no prepared functions." % w["path"]) if w else ""))
    if w:
        return (False, "None of this game's functions are prepared for judging on this laptop, so there is nothing to translate here yet.", "rawc-prepare",
                "Workspace %s has no harness/*/meta.json. Preparing needs Ghidra (tools/prepare_list.py, or tools/wave.py run --game WS --stop-after translate)." % w["path"])
    return (False, "This game was set up by hand and has no translation work on this laptop, so the app cannot translate it yet.", "rawc-prepare",
            "No .work/onboard census verdict and no decomp workspace (project.json and state/) in %s." % game["dir"])


def command(game, machine, remote_project=None, disc=None):
    con = gm_onboard.CONS.get(game["console"])
    if not con:
        raise ValueError("The kit's onboarding tool cannot do %s games." % game["console"])
    if onboarded(game):
        argv = [sys.executable, str(gm_onboard.TOOL), "--project", game["dir"], "--console", con, "--name", game["name"], "--from", resume_at(game), "--until", "gaps", "--partial-again", "0"]  # one slice a press; gm_chain.py carries on
        return gm_onboard.where_to_run(argv, machine, remote_project)
    w = hand(game)
    if not (w and w["n"]):
        raise ValueError("No workspace with prepared functions on this laptop.")
    if machine != "Main laptop":
        raise ValueError("translate_backlog.py has no remote option, and the game's workspace and DecompPipeline on %s are not set up for the app." % machine)
    out = out_json(game)
    tb = [sys.executable, str(KIT / "tools" / "translate_backlog.py"), "--project", w["path"], "--record", "--json", str(out),
          "--history", str(Path(game["dir"]) / ".work" / "onboard" / "translate_history.tsv")]
    argv = [sys.executable, str(KIT / "tools" / "jobreg.py"), "run", "--why", "translate and judge the %d prepared functions of %s (Game Monitor step 2)" % (w["n"], game["name"]),
            "--", sys.executable, str(KIT / "tools" / "bounded.py"), str(HAND_S), "--"] + tb
    shown = "py -3.12 " + " ".join('"%s"' % a if " " in a else a for a in argv[1:] if a != sys.executable).replace(" -- ", " -- py -3.12 ", 2)
    return argv, shown


def picks(game, disc=None):
    return gm_jobs.picks(game, 1, gm_onboard.picks(game, None, command) if not gm_jobs.machines(game, 1) else [])


def verdicts(game, since=0, fill=True):
    """The stages' verdicts written since `since`. fill: a translate finished by an earlier press counts when a later stage has a
    verdict file now; fill False gives only the files this press wrote (gm_chain: a stage it merely marked stale is no verdict)."""
    if onboarded(game) or not game.get("dir"):
        out = gm_onboard.read_stages(game, stage_names(game), SAYS, since)
        t = next((x for x in out if x["stage"] == "translate"), None)
        if fill and t and t["status"] == "none" and any(x["stage"] != "translate" and x["status"] != "none" for x in out):  # a press that began after translate (gaps, the boot attempt): translate was finished by an earlier press, and one more press of everything is not owed (Dynamite Cop, 2026-12-05: 3 presses)
            old = gm_onboard.read_stages(game, ["translate"], SAYS, 0)[0]
            t.update(old) if old["status"] in ("ok", "not-applicable") else None
        return out
    p = out_json(game)
    try:
        if p.stat().st_mtime < since - 5:
            raise OSError("older than this run")
        rows = json.loads(p.read_text(encoding="utf-8")).get("rows") or []
    except (OSError, ValueError):
        return [{"stage": "translate", "say": HAND_SAY, "status": "none", "message": "", "at": ""}]
    ok = sum(1 for r in rows if r.get("verdict") == "PASS")
    return [{"stage": "translate", "say": HAND_SAY, "status": "ok" if rows else "partial", "at": time.strftime("%Y-%m-%d %H:%M", time.localtime(p.stat().st_mtime)),
             "message": "%d of %d prepared functions pass the judge." % (ok, len(rows)) if rows else "No prepared function was judged."}]


def state_from(stages):
    """done / failed / part from the translate and gaps verdicts (or the hand-made pass), or None when nothing ran."""
    st = {x["stage"]: x["status"] for x in stages}
    t, g = st.get("translate", "none"), st.get("gaps", "none")
    if "gaps" not in st:  # a hand-made workspace's pass: the judge's result is in, whether the whole game is done is the translator page's
        return "failed" if t == "error" else "part" if t in ("ok", "partial") else None
    if "error" in (t, g):
        return "failed"
    if t in ("ok", "not-applicable") and (g in ("ok", "not-applicable") or (g in ("none", "later") and st.get("boot") in ("error", "later"))):
        return "done"  # the boot attempt after the conversion is Step 3's: its failure does not make the conversion fail (gaps does not run after it)
    return "part" if (t, g) != ("none", "none") else None


def boot_only_failure(stages):
    """True when the conversion finished (translate ok) and the only thing that went wrong is the boot attempt after it (the Dreamcast route boots before gaps)."""
    st = {x["stage"]: x["status"] for x in stages}
    return st.get("boot") == "error" and st.get("translate") in ("ok", "not-applicable") and st.get("gaps", "none") != "error"


def later(stages):
    """The stages as Step 2 shows them when only the boot attempt failed: the boot attempt and what did not run after it are Step 3's ('later', message kept for agents)."""
    if not boot_only_failure(stages):
        return stages
    return [dict(x, status="later") if x["stage"] != "translate" and x["status"] in ("error", "none") else x for x in stages]


def result_line(game):
    """The plain result of the conversion, from the translate verdict's own numbers; '' when it has none."""
    n, _ = gm_kit.numbers(game, "translate")
    scope, done = n.get("scope"), n.get("matched (translated)", n.get("rows recorded"))
    if not scope or done is None:
        return ""
    left, f = max(0, int(scope) - int(done)), "{:,}".format
    return "Every part converted and matching the original." if not left else "%s of %s parts converted and matching the original. %s still need%s work and are listed in the Fix queue." % (
        f(int(done)), f(int(scope)), f(left), "s" if left == 1 else "")


def estimate(game):
    """The onboarding estimate for the whole pass (.work/onboard/estimate.json): {hours, lo, hi, gb, machine, press_min}, or None when there is none.
    press_min is how long one press runs: the remote limit every job on laptop2 or MAGNUS ends within (gm_remote.LIMIT)."""
    import gm_remote
    n, _ = gm_kit.numbers(game, "estimate")
    m = re.match(r"\s*([\d.]+)\s*\(\s*([\d.]+)\s*-\s*([\d.]+)\s*\)", str(n.get("projected hours", "")))
    if not m:
        return None
    gb = re.match(r"\s*([\d.]+)", str(n.get("projected GB", "")))
    try:
        mach = json.loads((Path(game["dir"]) / ".work" / "onboard" / "estimate.json").read_text(encoding="utf-8")).get("machine", "")
    except (OSError, ValueError):
        mach = ""
    return {"hours": float(m.group(1)), "lo": float(m.group(2)), "hi": float(m.group(3)), "gb": float(gb.group(1)) if gb else None,
            "machine": mach if mach in MACH else "", "press_min": round(gm_remote.LIMIT / 60)}


def extra(game):
    """The mode (the tool's onboarding record, or a hand-made workspace) and that workspace's judge counts for the step's summary."""
    out = {"mode": "onboard" if onboarded(game) else "hand", "again": AGAIN if onboarded(game) else HAND_AGAIN}
    est = estimate(game)
    if est:
        out["est"] = est
    try:
        i = gm_funcs.info(game, None, size=0)
        if i.get("have"):
            out["ws"] = dict(i["counts"], total=i["total"], name=i["ws"])
    except Exception:  # the counts are a convenience; the step works without them
        pass
    return out
