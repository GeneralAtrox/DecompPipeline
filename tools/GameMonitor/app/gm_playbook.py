"""Game Monitor: playbooks - one data file per failure kind (playbooks/<kind>.json), filled with one fix item and handed to an agent.
A playbook says the problem (exact functions, error, log lines), what to do and how, the files the agent may touch, what it must not do,
the model (the rules' ladder: haiku, sonnet, opus), the check that decides, and the tries (tries on its model, then "up" on the next model up, then parked).

Nearest existing: gm_prompt.py build - the one prompt for a fix item he queues by hand (GOAL, EVIDENCE, GUARD, REPORT, RULES). Its report
line and rules line are reused here word for word; a playbook adds the exact steps, the allowed files and the check, which a hand-made item has not got.
"""
import json
from pathlib import Path

import gm_prompt
import gm_settings

DIR = Path(__file__).resolve().parent / "playbooks"
LADDER = ["haiku", "sonnet", "opus"]
MODEL_ID = {"haiku": "claude-haiku-5-5", "sonnet": "claude-sonnet-5-5", "opus": "claude-opus-5-5"}
KIT_NOTE = ("THE KIT COPY: {kit} is a kit worktree made for this fix alone, reset before each try. Make and commit every kit change there, on "
            "its current branch, and leave nothing uncommitted. The Game Monitor checks the fix from it and brings it in only when the check passes.")
GAME_NOTE = ("THE GAME COPY: {gamecopy} is a copy of the game's own repository made for this fix alone, reset before each try. Make and "
             "commit every change to the game's own files there, on its current branch, and leave nothing uncommitted; never change or commit "
             "in {gamedir} itself. The Game Monitor checks the fix from it and brings it in only when the check passes.")
NO_GAME = ("{gamedir} has no game copy for this fix ({why}), so change only the kit copy; a fix that needs the game's own files is "
           "a Needs from the user.")
APP_RULE = "change anything in {kit}\\tools\\GameMonitor\\ (the Game Monitor app itself): a fix that does is refused and thrown away"
TARGET = {"Dreamcast": "dreamcast_sh4", "Saturn": "saturn_sh2", "GameCube": "gamecube_ppc", "Xbox 360": "xbox360_ppc", "Xbox": "xbox_x86"}


def load(kind):
    """The playbook for a failure kind, or None when there is none yet (the item is then parked for him)."""
    try:
        return json.loads((DIR / (kind + ".json")).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def kinds():
    return sorted(p.stem for p in DIR.glob("*.json"))


def model_for(pb, tried):
    """(short name, model id) for the next try, or (None, None) when its tries are used up: tries on its own model, then up on the next one up."""
    base = LADDER.index(pb.get("model", "sonnet"))
    if tried < pb.get("tries", 2):
        m = LADDER[base]
    elif tried < pb.get("tries", 2) + pb.get("up", 1) and base + 1 < len(LADDER):
        m = LADDER[base + 1]
    else:
        return None, None
    return m, MODEL_ID[m]


def total_tries(pb):
    base = LADDER.index(pb.get("model", "sonnet"))
    return pb.get("tries", 2) + (pb.get("up", 1) if base + 1 < len(LADDER) else 0)


class _Keep(dict):
    def __missing__(self, k):  # a placeholder the item has no value for stays visible, never a crash
        return "{" + k + "}"


def values(it, game, extra, kit=None, gcopy=None):
    """The placeholders: the game's, the kit's and the item's own (extra: why, fns, ws, log, log_lines, machine, n).
    kit: the agent's own fix worktree (gm_agentwt.py); an automatic agent is never given the app's own kit copy."""
    kit = str(kit or gm_settings.KIT)
    target = TARGET.get((game or {}).get("console", ""), "")
    gd = (game or {}).get("dir") or ""
    v = {"game": (game or {}).get("name", "the game"), "console": (game or {}).get("console", ""), "gamedir": gd, "kit": kit, "target": target,
         "translator": "%s\\targets\\%s\\translator" % (kit, target) if target else "%s\\targets\\<console>\\translator" % kit,
         "work": "%s\\.work\\gm-agents\\%s" % (gd, it.get("id", "")) if gd else "", "machine": "", "log": "not recorded", "log_lines": "(none recorded)"}
    v.update({k: x for k, x in (extra or {}).items() if x not in (None, "")})
    v["gamecopy"] = (gcopy.get("wt") or "(no game copy)") if gcopy else gd  # a prompt he sends by hand keeps the game's folder
    return _Keep(v)


def fill(pb, it, game, extra, tried=0, history=(), kit=None, gcopy=None):
    """The whole prompt for one try. history: [(model, first line of its report)] of the earlier tries on this item.
    kit: the agent's fix worktree; {kit} in the playbook names it, and the prompt says it is the only kit copy to change."""
    v = values(it, game, extra, kit, gcopy)  # gcopy: the game copy (gm_gamewt.prepare) of a "game_copy" playbook
    f = lambda s: str(s).format_map(v)
    name, _ = model_for(pb, tried)
    lines = ["PLAYBOOK: %s (%s). Fix item %s, try %d of %d, model %s." % (pb["title"], pb["kind"], it.get("id", ""), tried + 1, total_tries(pb), name),
             "GOAL: " + f(pb["do"][0]) + " This one item only.",
             "THE PROBLEM:\n" + f(pb["problem"]),
             "WHAT TO DO:\n" + "\n".join("- " + f(x) for x in pb["do"]),
             "HOW:\n" + "\n".join("%d. %s" % (k, f(x)) for k, x in enumerate(pb["how"], 1)),
             "FILES YOU MAY CHANGE (nothing else):\n" + "\n".join("- " + f(x) for x in pb["may_touch"]),
             "YOU MUST NOT:\n" + "\n".join("- " + f(x) for x in pb["must_not"]) + "\n- " + f(APP_RULE) + "\n- " + gm_prompt.GUARD,
             "THE CHECK THAT DECIDES (the Game Monitor runs it after you stop; you do not): " + f(pb["check"]),
             f(KIT_NOTE) if kit else "",
             (f(GAME_NOTE) if gcopy.get("wt") else NO_GAME.format(gamedir=v["gamedir"], why=gcopy.get("why", ""))) if gcopy else "",
             "ALREADY TRIED: " + ("; ".join("try %d (%s): %s" % (k, m, r) for k, (m, r) in enumerate(history, 1)) if history else "nothing yet")]
    lines += ["USER'S NOTE (as written): " + n for n in it.get("notes", []) if not n.startswith("Game Monitor:")]
    lines += ["PROJECT: %s (read its LOCATIONS.md first). Work folder for your notes and copies: %s" % (v["gamedir"] or "none", v["work"]),
              "REPORT (on fix queue item %s): %s Write it as your final message; the Game Monitor reads it." % (it.get("id", ""), f(pb["report"])),
              "RULES: " + str(Path.home() / ".claude" / "CLAUDE.md") + " (files in .work, bounded commands, no kill by name, nothing on the user's desktop)."]
    return "\n\n".join(x for x in lines if x)


def roots(game, kit=None, gcopy=None):
    """The folders the agent may need beyond its work folder (Claude Code --add-dir): its kit copy (kit), its game copy and the game's
    folder (to read its records and logs)."""
    gc = [gcopy["wt"]] if (gcopy or {}).get("wt") else []
    return [str(kit or gm_settings.KIT)] + gc + ([game["dir"]] if (game or {}).get("dir") else [])
