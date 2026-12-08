"""PreToolUse hook for the route fixer (tools/gm.py route): in route mode only (GM_ROUTE_MODE=1, set by the driver for the fixer it
starts), the fixer may read anything and edit this kit checkout, and nothing else. Steps run only through the gm CLI, from the driver.

Refused in route mode, each with the reason and the way that is allowed:
  - a step tool run directly: autoonboard.py, prepare_list.py, dp_judge.py, build.py, decomp.py, gen_port.py, translate_backlog.py,
    wave.py, Ghidra (analyzeHeadless), port.exe, Start Game.bat, and gm.py run/route itself (the driver presses the step again)
  - ssh, scp, rsync (the build machine is reached only by the step the driver presses)
  - an edit or write outside the kit checkout (GM_ROUTE_KIT), under its .work, in the game's folder (GM_ROUTE_GAME), in his app
    (.work/gm-save), of tools/AutoOnboard/support.json (an edge is the kit owner's call, not a fix), or of the route driver (DRIVER)
  - a shell command that names the game's folder or his app together with a writing verb
Outside route mode it allows everything (exit 0, no output). The settings that start it are passed by gm.py with --settings, so no
settings file of anyone's session changes.

Nearest existing: ~/.claude/hooks/call-budget.py - a per-session budget reminder; this is a per-run tool fence that only
the route driver switches on.
"""
import json
import os
import re
import sys

STEP_TOOLS = re.compile(r"autoonboard|prepare_list|dp_judge|\bbuild\.py|\bdecomp\.py|gen_port|translate_backlog|\bwave\.py|analyzeHeadless|"
                        r"ghidra|port\.exe|Start Game\.bat|gm\.py\s+(run|route)|route_check\.py", re.I)
REMOTE = re.compile(r"(^|[\s;&|(])(ssh|scp|rsync)(\.exe)?\s", re.I)
WRITE = re.compile(r"(>|\b(rm|del|rmdir|mv|move|cp|copy|xcopy|robocopy|mkdir|git|Remove-Item|Set-Content|Add-Content|Out-File|"
                   r"New-Item|Copy-Item|Move-Item|Rename-Item)\b)", re.I)


DRIVER = {"tools/route_check.py", "tools/gm.py", "tools/gm_app.py", "tools/route_hook.py", "tools/route_landing.py",
          ".claude/agents/route-fixer.md"}  # the route itself: a fault in it is fixed by its owner between runs, not mid-route


def norm(p):
    return os.path.normcase(os.path.abspath(p)).replace("\\", "/") if p else ""


def deny(why):
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                             "permissionDecisionReason": "Route mode: " + why + " Steps run only through `py -3.12 tools/gm.py run "
                                             "<game> <step>`, pressed by the route driver after you finish; fix the kit and stop."}}))
    return 0


def main():
    if os.environ.get("GM_ROUTE_MODE") != "1":
        return 0
    try:
        ev = json.load(sys.stdin)
    except ValueError:
        return deny("the hook could not read the tool call, so it is refused.")
    tool, inp = ev.get("tool_name", ""), ev.get("tool_input") or {}
    kit, game = norm(os.environ.get("GM_ROUTE_KIT")), norm(os.environ.get("GM_ROUTE_GAME"))
    if tool in ("Bash", "PowerShell"):
        c = str(inp.get("command", ""))
        if STEP_TOOLS.search(c):
            return deny("running a step tool directly is not allowed (%s)." % STEP_TOOLS.search(c).group(0))
        if REMOTE.search(c):
            return deny("ssh, scp and rsync are not allowed; the build machine is reached only by the step the driver presses.")
        low = c.replace("\\", "/").lower()
        if WRITE.search(c) and ((game and game.lower() in low) or "gm-save" in low or "/integrations/" in low):
            return deny("writing in the game's folder or his app is not allowed; change the kit instead.")
        return 0
    path = norm(inp.get("file_path") or inp.get("notebook_path") or "")
    if not path or not kit or not path.startswith(kit + "/"):
        return deny("only files in the kit checkout (%s) may be changed, not %s." % (kit, path or "an unnamed file"))
    rel = path[len(kit) + 1:]
    if rel.startswith(".work/") or rel == "tools/autoonboard/support.json" or rel in DRIVER or (game and path.startswith(game)):
        return deny("%s may not be changed by a fix (the run's own files, the support record, or the route driver itself)." % rel)
    return 0


if __name__ == "__main__":
    sys.exit(main())
