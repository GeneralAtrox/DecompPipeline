"""Game Monitor: the one prompt template for a fix queue item, ported from the mockup (promptText in pages.js, XP.task in addtask.js).

Nearest existing: tools/GameMonitor/mockup/pages.js promptText - it is JavaScript over example data; this reads the real LOCATIONS.md.
"""
import re
from pathlib import Path

import gm_settings

GUARD = ("Do only this task. You may read and inspect to find the cause. "
         "Never change or delete the user's original game or disc files; put any repaired copy in the project's .work folder. "
         "Do not fix or tidy anything else, even if you notice it: note it in your report instead. "
         "Do not run the step's own scripts (onboarding, translate and judge, the Nativiser, go-live checks), replays, playtests or timing runs; "
         "do not write tests or test cases. The user tests. Stop when the change is made.")
RGUARD = ("Read and report only. Change nothing and build nothing, and copy nothing you read into our repositories: no code, data, names or files. "
          "You may read the kit, our projects and the links. Do not run scripts; do not write tests or test cases. Stop when the report is written.")
RREP = ("start with Reported, or Could not find out: <plain reason>. Then the findings, as a list of one-line learnings: each is one plain line, "
        "then \"helps: <what it helps>\", then \"for: <what it applies to>\", then \"licence: free to reuse, or read and take names only\". "
        "Put file names and addresses after the plain lines. Then anything you noticed but left alone.")
REPORT = ("start with Fixed, Could not fix, or Needs from the user: <plain ask>. Then what you changed (files); what the user should test and how, "
          "as one plain sentence starting \"Try this:\"; if you made a build, its full path (the exe) on a line starting \"Build:\" "
          "(also sent as \"build\" when you report to the Game Monitor); anything you noticed but left alone.")
STEPS = ["Onboard", "Raw C", "Boot to main menu", "Nativiser", "Fix queue", "Playtest loop", "60 fps check", "Release"]
KIT = str(gm_settings.KIT)
WL = {"problem": "WHAT FAILED", "new": "WHAT IS WANTED", "research": "WHAT TO FIND OUT", "tool": "WHAT TO CHANGE"}


def on_mach(p, m):
    """A main-laptop path as it is on machine m: the main laptop's projects root swapped for m's (machines.local.json game_monitor)."""
    here, there = gm_settings.root("Main laptop", "projects"), gm_settings.root(m, "projects")
    if m == "Main laptop" or not here or not there or not p.lower().startswith(here.lower()):
        return p
    return there + p[len(here):]


def machine(console):
    import gm_hosts
    return gm_hosts.first_for(console)  # laptop2 for the BIOS consoles, MAGNUS for the rest


def project_on(game, con, am):
    """Where the project is on the agent's machine, as its LOCATIONS.md records it; 'not recorded' if it records none."""
    if game:
        if am == "Main laptop" or not game["dir"]:
            return game["dir"] or "not recorded"
        for e in (game.get("loc") or {}).get(am, []):
            if (re.search(r"project|checkout|clone|new work goes in|workspace", e["what"], re.I) and not re.search(r"absent|removed|no ", e["what"], re.I)
                    and "..." not in e["path"] and "dpwork" not in e["path"]):
                return "%s (as LOCATIONS.md records it: %s)" % (e["path"], e["what"].strip())
        return "not recorded for %s in LOCATIONS.md (on the main laptop: %s)" % (am, game["dir"])
    if con:
        return on_mach(KIT, am) + ", tools/AutoOnboard; console folder " + on_mach(con["path"], am) + " (read its LOCATIONS.md first, if it exists)"
    return on_mach(KIT, am) + " (the kit; read its LOCATIONS.md first, if it exists)"


def build(it, game, con):
    """it: a queue item (or a draft). game: a game dict or None. con: a console dict or None."""
    if it.get("bw1"):  # one unit of the Black & White 1 project: its own guarded prompt
        import gm_bw1_units
        return gm_bw1_units.prompt(it)
    kind, tx = it["type"], it["text"].strip() or "(not written yet)"
    console = game["console"] if game else con["name"] if con else ""
    am = machine(console) if console else "MAGNUS"
    where = game["name"] if game else (con["name"] + " console") if con else "the tools"
    step = it.get("step")
    if kind == "research":
        goal, guard, rep = "Find out and report: " + tx + ". This one task only.", RGUARD, RREP
    elif kind == "new":
        goal, guard, rep = "Add this to " + where + ": " + tx + ". This one task only.", GUARD, REPORT
    elif kind == "tool":
        goal, guard, rep = "Change " + (it.get("tn") or "a tool (the user did not say which)") + ": " + tx + ". This one task only.", GUARD, REPORT
    else:
        goal = ("Fix this so step %d (%s) works for %s: %s. This one task only." % (step + 1, STEPS[step], where, tx) if game and step is not None
                else "Fix this problem in " + where + ": " + tx + ". This one task only.")
        guard, rep = GUARD, REPORT
    proj = project_on(game, con, am)
    ev = []
    if game:
        ev.append("game: %s (%s)%s" % (game["name"], console, ", the step the user was on: " + STEPS[step] if step is not None else ""))
        ev.append("project folder [on %s]: %s" % (am, proj))
        ev.append("game repo: " + ("GeneralAtrox/" + game["repo"] if game.get("repo") else "none in the catalogue"))
        if it.get("log"):
            ev.append("the game's log from the run the user started from the Game Monitor [on Main laptop]: " + it["log"])
        if it.get("state"):
            ev.append("the save state the user linked [on Main laptop]: %s (start there: \"Start Game.bat\" --state-load 1:<that file>)" % it["state"])
        ev.append("LOCATIONS.md [on Main laptop]: " + (game["locations"] + " (read it first)" if game.get("locations") else "none"))
    elif con:
        ev.append("console: " + con["name"])
        if con.get("locations"):
            ev.append("console LOCATIONS.md [on Main laptop]: " + con["locations"] + " (read it first)")
    else:
        ev.append("the tools page of the Game Monitor; the kit: " + KIT)
    if game:
        proj += " (read its LOCATIONS.md first)"
    lines = ["GOAL: " + goal, WL[kind] + ": " + (tx if len(tx) <= 90 else tx[:87] + "...")]
    if it.get("fns"):  # an item made from ticked functions: it covers exactly these
        fns = it["fns"]
        lines += ["THE FUNCTIONS (exactly these %d, nothing else): " % len(fns) + "; ".join(fns[:200]) + ("; and %d more, all listed in the item's file under .data/queue" % (len(fns) - 200) if len(fns) > 200 else "")]
        guard += (" Work only on the listed functions. If the fix has to change how other functions translate, say so in your report and name what may be affected; "
                  "do not go on to fix other functions.")
    lines += ["USER'S NOTE (as written): " + n for n in it.get("notes", [])]
    lines += ["EVIDENCE: " + "; ".join(ev), "ALREADY TRIED: nothing yet", "PROJECT (%s): %s" % (am, proj), "GUARD: " + guard,
              "REPORT (on fix queue item %s): %s" % (it.get("id") or "made from this prompt", rep),
              "RULES: " + str(Path.home() / ".claude" / "CLAUDE.md") + " (files in .work, bounded commands, no kill by name, nothing on the user's desktop)."]
    return "\n".join(lines)
