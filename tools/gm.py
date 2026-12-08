"""gm: the Game Monitor's steps for agents, from the shell, exactly as his buttons run them. The only way agents test games (the user,
2026-12-07: "All testing on games goes through Game Monitor CLI. That means you go through each step that i do. Then you can fix
the problems as we go.").

    py -3.12 tools/gm.py steps <game>                     each step: its state, whether its button can start, the last result
    py -3.12 tools/gm.py run <game> <step> [--machine M]  press one step's button and wait; step: onboard|rawc|boot|nativiser|... or 1-8
    py -3.12 tools/gm.py route <disc|game> [--fix 3]      his steps in his order (Onboard, Raw C, Boot); a disc: a fresh folder
                                                          (tools/route_check.py); on a fault the fixer runs, then the same step again
    py -3.12 tools/gm.py prompt <game> <step>             the copyable fix note his page makes for the step's last result
    py -3.12 tools/gm.py stop                             end the CLI's copy of the app

Every verdict is one line: pass | fault <first error> | edge <named kit gap> (tools/AutoOnboard/support.json). On a fault the
app's own fix note is written to .work/gm-cli/prompts. The steps run through a private copy of the app (tools/gm_app.py) under
.work/gm-cli/data with his machines.local.json; they write the game's own verdicts and logs, which his app shows.

The route driver is this script, not an agent: it holds the order, the tries and the stop. A fault starts the headless fixer
(`claude -p --agent route-fixer`, .claude/agents/route-fixer.md) with the app's fix note, at most --fix times per step, under
tools/route_hook.py (route mode: it may read anything and edit this kit, never run a step tool, ssh or write in the game's folder).
The fixer's change is committed on this checkout's branch (never join4 or master) and the step is pressed again. An edge stops
the route with its plain sentence; nothing is fixed for it. Landing: tools/route_landing.py (the Route: line) and merge_check.

Nearest existing: tools/route_check.py - the fresh-disc route this reuses; the step buttons on a game he already has, the fixer
loop and the CLI entry are new here, and the app itself (gm_steps.py) has no shell entry.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gm_app  # noqa: E402
import route_check  # noqa: E402
from gm_app import KIT, STEPS, Fault  # noqa: E402

CLI = KIT / ".work" / "gm-cli"
LANDED = ("join4", "master", "game-monitor")
FIX_TOOLS = "Read Grep Glob Edit Write Bash PowerShell"
FIX_S = 2700


def app():
    return gm_app.App(CLI / "data", gm_app.HIS_APP / "machines.local.json").start()


def step_no(s):
    s = str(s).lower()
    if s.isdigit():
        return int(s) - 1  # his page numbers the steps from 1
    if s not in gm_app.NAMES:
        raise SystemExit("unknown step %s (onboard, rawc, boot, nativiser, golive, timing, release or 1-8)" % s)
    return gm_app.NAMES[s]


def say(n, v, text, note=""):
    print("%-28s %-5s %s%s" % (STEPS.get(n, n), v, text[:400], note))


def write_prompt(a, gid, n, text):
    p = CLI / "prompts" / ("%s-step%d-%s.md" % (gid, n + 1, time.strftime("%Y%m%d-%H%M%S")))
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(a.prompt(gid, n, "%s failed: %s" % (STEPS[n], text)), encoding="utf-8")
    return p


# ------------------------------------------------------------------ the fixer: Claude only fixes, this script decides
def fixer(a, gid, n, text, k, game_dir, remote):
    br = gm_app.git("rev-parse", "--abbrev-ref", "HEAD")
    if br in LANDED or br == "HEAD":
        print("  fixer not started: this checkout is on %s; fixes land on a route branch (git switch -c route-<game>)" % br)
        return False
    note = write_prompt(a, gid, n, text)
    rules = ("\n\nRoute mode (tools/gm.py): fix the cause in this kit checkout (%s) and stop. Do not run any step or step tool: the driver "
             "presses '%s' again through the Game Monitor after you finish (try %d). Do not write in the game's folder (%s) or on the build "
             "machine. Do not edit tools/AutoOnboard/support.json: an edge is the kit owner's call, not a fix. Do not commit; the driver "
             "commits your change. End with two lines: CAUSE: <one line> and CHANGED: <files>.") % (KIT, STEPS[n], k + 1, game_dir)
    hook = {"hooks": {"PreToolUse": [{"matcher": "Bash|PowerShell|Edit|Write|NotebookEdit|MultiEdit",
                                      "hooks": [{"type": "command", "command": '"%s" "%s"' % (sys.executable, KIT / "tools" / "route_hook.py")}]}]}}
    env = dict(os.environ, GM_ROUTE_MODE="1", GM_ROUTE_KIT=str(KIT), GM_ROUTE_GAME=str(game_dir or ""), GM_ROUTE_REMOTE=str(remote or ""))
    log = CLI / "fixer" / ("%s-step%d-try%d.log" % (gid, n + 1, k))
    log.parent.mkdir(parents=True, exist_ok=True)
    hook_file = log.with_suffix(".settings.json")
    hook_file.write_text(json.dumps(hook), encoding="utf-8")
    exe = shutil.which("claude")  # claude.cmd on Windows: found by PATHEXT; the prompt goes on stdin, the settings in a file
    if not exe:
        print("  fixer not started: no claude on PATH")
        return False
    cmd = [exe, "-p", "--agent", "route-fixer", "--settings", str(hook_file),
           "--allowedTools", *FIX_TOOLS.split(), "--max-turns", "80", "--output-format", "text"]
    print("  fixer (try %d) on %s: note %s" % (k, STEPS[n], note))
    with open(log, "w", encoding="utf-8") as out:
        p = subprocess.Popen(cmd, cwd=str(KIT), env=env, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.PIPE, creationflags=0x08000000)
        try:
            p.stdin.write((note.read_text(encoding="utf-8") + rules).encode("utf-8"))
            p.stdin.close()
            p.wait(FIX_S)
        except subprocess.TimeoutExpired:
            subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True)  # the fixer this script started, by its PID
            print("  fixer ran past %d s and was stopped (log %s)" % (FIX_S, log))
    tail = [ln for ln in log.read_text(encoding="utf-8", errors="replace").splitlines() if ln.startswith(("CAUSE:", "CHANGED:"))]
    print("  " + " | ".join(tail[-2:]) if tail else "  the fixer gave no CAUSE line (log %s)" % log)
    if not gm_app.git("status", "--porcelain"):
        print("  the fixer changed nothing, so the step is not pressed again")
        return False
    subprocess.run(["git", "-C", str(KIT), "add", "-A"], capture_output=True, timeout=120)
    first = next((ln[6:].strip() for ln in tail if ln.startswith("CAUSE:")), text[:80])
    subprocess.run(["git", "-C", str(KIT), "commit", "-q", "-m", "Route fix: %s (try %d): %s\n\nFound by tools/gm.py route; fix note %s"
                    % (STEPS[n], k, first[:120], note.name)], capture_output=True, timeout=120)
    print("  committed %s on %s" % (gm_app.git("rev-parse", "--short", "HEAD"), br))
    return True


# ------------------------------------------------------------------ the commands
def cmd_steps(a, key):
    g = a.game(key)
    st = (a.call("/api/states").get(g["id"]) or {}).get("steps") or {}
    print("%s (%s, %s)" % (g["name"], g["console"], g["dir"] or "no folder"))
    for n in STEPS:
        i = a.info(g["id"], n)
        last = i.get("last") or i.get("active") or {}
        state = (st.get(str(n)) or {}).get("state") or "-"
        can = "can start on %s" % ", ".join(p["m"] for p in i.get("picks") or [] if p.get("ok")) if i.get("ok") else "off: " + i.get("why", "")
        run = "%s %s" % (last.get("machine", ""), last.get("state", "")) if last else "never run"
        print("  %d. %-26s %-7s %-40s last: %s" % (n + 1, STEPS[n], state, can[:40], run))


def cmd_run(a, key, n, machine, minutes):
    g = a.game(key)
    try:
        v, text = a.press(g["id"], n, machine, gm_app.con_key(g["console"]), time.time() + minutes * 60)
    except gm_app.Unfinished as e:  # still running at --minutes: stopped; pressing again resumes it
        v, text = "unfinished", e.first
    except Fault as e:
        v, text = "fault", e.first
    say(n, v, text)
    if v == "fault":
        print("  fix note: %s" % write_prompt(a, g["id"], n, text))
    return v != "fault"


def cmd_route_game(a, key, tries, machine, minutes):
    g, rows = a.game(key), []
    con = gm_app.con_key(g["console"])

    def step(n):
        if ((a.call("/api/states").get(g["id"]) or {}).get("steps") or {}).get(str(n), {}).get("state") == "done":
            return "pass", "already done (his page shows it done; not pressed again)"
        if n == 2:
            i = a.info(g["id"], 2)
            if i.get("plain_fail"):
                return gm_app.judge(2, i)
        return a.press(g["id"], n, machine, con, time.time() + minutes * 60)  # each press its own limit, not one for the route

    def fix(n, text, k):
        i = a.info(g["id"], n)
        argv = [str(x) for x in ((i.get("last") or {}).get("argv") or [])]
        remote = argv[argv.index("--remote-project") + 1] if "--remote-project" in argv else ""
        return fixer(a, g["id"], n, text, k, g["dir"], remote)

    ok = route_check.walk(step, rows, fix if tries else None, tries, {"con": con})
    for x in rows:
        say(x["step"], x["verdict"], x["text"], " (try %d)" % x["try"] if x.get("try", 1) > 1 else "")
    print("ROUTE %s: %s" % (g["name"], "OK" if ok or rows[-1]["verdict"] == "edge" else "FAULT"))
    return rows[-1]["verdict"] != "fault"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("what", choices=["steps", "run", "route", "prompt", "stop"])
    ap.add_argument("target", nargs="?", default="")
    ap.add_argument("step", nargs="?", default="")
    ap.add_argument("--machine", default="")
    ap.add_argument("--minutes", type=int, default=150, help="each press's limit (Raw C of a 6,000-function Dreamcast game takes about 2 h)")
    ap.add_argument("--total", type=int, default=330, help="route: the whole route's limit, fixes included")
    ap.add_argument("--fix", type=int, default=3, help="fixer tries per step (0: none)")
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--neighbours", action="store_true", help="route: link his games beside the fresh one (not the gate's lone-game run)")
    o = ap.parse_args(argv)
    if o.what == "route" and Path(o.target).is_file():  # a disc: the fresh-folder route, its own copy of the app
        ra = route_check.args(["--disc", o.target, "--minutes", str(o.minutes)] + (["--machine", o.machine] if o.machine else []) + (["--keep"] if o.keep else []) + ["--wait", "60", "--total", str(o.total)] + (["--neighbours"] if o.neighbours else []))

        def fix(r, n, text, k):
            if not (r.gid or n == 0) or not fixer(r.app, r.gid, n, text, k, r.game_dir, r.remote):
                return False
            # The next press must run the fixed code: the private app loaded the kit's app code (gm_chain.py, gm_steps.py...) when it
            # started, so it starts again on the same data folder; the build machine gets the fix with the next press's kit sync.
            # The route's own tools are not the fixer's to change (route_hook.DRIVER), so this process needs no reload.
            r.app.stop()
            return True
        return 0 if route_check.run(ra, fix if o.fix else None, o.fix)["ok"] else 1
    a = app()
    if o.what == "stop":
        a.stop()
        return 0
    if o.what == "steps":
        cmd_steps(a, o.target)
        return 0
    if o.what == "prompt":
        g, n = a.game(o.target), step_no(o.step)
        v, text = gm_app.judge(n, a.info(g["id"], n))
        print(a.prompt(g["id"], n, "%s failed: %s" % (STEPS[n], text)) if v == "fault" else "%s: %s, no fix note" % (v, text))
        return 0
    if o.what == "run":
        return 0 if cmd_run(a, o.target, step_no(o.step), o.machine, o.minutes) else 1
    return 0 if cmd_route_game(a, o.target, o.fix, o.machine, o.minutes) else 1


if __name__ == "__main__":
    sys.exit(main())
