"""Game Monitor: which agent program this laptop has for the fix queue, read from the kit's own runner choice.

Nearest existing: gm_agents.exe / can - they knew one program (Claude Code) and said "not installed" without it; the kit's
core/agent_runner.py makes the same choice for the pipeline's own fix steps. This reads the kit's config.json and
config.local.json key `agent_runner` ("none" turns starting a program off) and finds claude.exe as before. With no program
the Fix queue still works: any agent or person takes a task from its Details (prompt and report file), and an automatic
fix item waits as "manual" for that report. Nothing here marks a task fixed or queues anything.
"""
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import gm_settings

NO_PROGRAM = ("No agent program is set up on this laptop, so the Game Monitor cannot start one itself. Any agent or person can still "
              "take a task: its prompt and where to write the report are in the task's Details.")
SIGNED = {"t": 0, "v": False}


def runner():
    """The kit's config `agent_runner` (config.local.json over config.json), or None."""
    v = None
    for n in ("config.json", "config.local.json"):
        try:
            v = json.loads((Path(gm_settings.KIT) / n).read_text(encoding="utf-8")).get("agent_runner", v)
        except (OSError, ValueError):
            pass
    return v


def exe():
    """claude.exe itself (never a .cmd shim, so the prompt never goes through cmd's quoting), or None; None too when the kit's
    agent_runner is "none"."""
    if runner() == "none":
        return None
    p = shutil.which("claude.exe")
    if p:
        return p
    for shim in ("claude.cmd", "claude"):
        s = shutil.which(shim)
        c = Path(s).parent / "node_modules" / "@anthropic-ai" / "claude-code" / "bin" / "claude.exe" if s else None
        if c and c.is_file():
            return str(c)
    return None


def signed_in(e, noenv):
    """claude auth status (read only, at most once a minute): is the program signed in on this laptop?"""
    if time.time() - SIGNED["t"] > 60:
        env = {k: v for k, v in os.environ.items() if k not in noenv()}
        try:
            r = subprocess.run([e, "auth", "status"], env=env, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL,
                               creationflags=0x08000000)
            SIGNED["v"] = bool(json.loads(r.stdout or "{}").get("loggedIn"))
        except (OSError, ValueError, subprocess.TimeoutExpired):
            SIGNED["v"] = False
        SIGNED["t"] = time.time()
    return SIGNED["v"]


def can(noenv):
    e = exe()
    if not e:
        why = "the kit's config agent_runner is \"none\"" if runner() == "none" else "looked for: claude.exe on PATH, or beside a claude.cmd"
        return {"ok": False, "why": NO_PROGRAM, "det": "No agent program found (%s)." % why}
    s = signed_in(e, noenv)
    return {"ok": True, "why": "", "det": "Claude Code: " + e + ("" if s else " (claude auth status: not signed in)"), "signed": s,
            "unsigned": "" if s else ("Claude Code on this laptop is not signed in, so agents cannot work unattended yet. Click Start an agent "
                                      "on one task and sign in in its window once; this button turns on after that.")}
