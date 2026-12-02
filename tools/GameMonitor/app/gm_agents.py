"""Game Monitor: Claude Code agents on fix queue tasks, started only by his click on the Fix queue page.

Nearest existing: gm_visible.py - it opens his game in a window and watches its PID tree, which is right for "Start an agent" (a window
he sees) but knows no prompt or Claude Code command; gm_runs.py runs hidden, time-limited commands, which is right for the whole-queue
sweep, so every unattended agent goes through it under one key ("agent"), never two at once. This file builds the claude command lines,
keeps each task's agent record and moves the sweep on. Nothing here marks a task fixed: only he does.
Records (GM_DATA moves .data): agents/<Qid>.json (the last agent on that task), agents/sweep.json (the whole-queue run).
Window: py -3.12 gm_agents.py window PROMPT_FILE   (in a console of its own, in the project folder; it starts claude with the prompt).
"""
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import gm_runs
import gm_settings
import gm_visible

HERE = Path(__file__).resolve().parent
MODEL, EFFORT = "claude-opus-5-5", "medium"
LIMIT = 3600  # seconds per task in the whole-queue run
KEY = "agent"  # the gm_runs key of every unattended agent: one at a time, app-wide
DATA = Path(os.environ.get("GM_DATA") or HERE.parent / ".data") / "agents"
LOCK = threading.RLock()
MAXARG = 30000  # a longer prompt is handed over by its file (a Windows command line holds 32767 characters)
TASK = None  # server.py sets it: Qid -> (item, prompt text, project folder) or None


def _read(p):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _write(name, d):
    DATA.mkdir(parents=True, exist_ok=True)
    tmp = DATA / (name + ".tmp")
    tmp.write_text(json.dumps(d, indent=1, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, DATA / (name + ".json"))


def _when(t):
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(t))


def exe():
    """claude.exe itself (never a .cmd shim, so the prompt never goes through cmd's quoting), or None."""
    p = shutil.which("claude.exe")
    if p:
        return p
    for shim in ("claude.cmd", "claude"):
        s = shutil.which(shim)
        c = Path(s).parent / "node_modules" / "@anthropic-ai" / "claude-code" / "bin" / "claude.exe" if s else None
        if c and c.is_file():
            return str(c)
    return None


def can():
    e = exe()
    if not e:
        return {"ok": False, "why": "Claude Code is not installed on this laptop, so no agent can be started from here.",
                "det": "No claude.exe on PATH, nor beside a claude.cmd on PATH."}
    s = signed_in(e)
    return {"ok": True, "why": "", "det": "Claude Code: " + e + ("" if s else " (claude auth status: not signed in)"), "signed": s,
            "unsigned": "" if s else ("Claude Code on this laptop is not signed in, so agents cannot work unattended yet. Click Start an agent "
                                      "on one task and sign in in its window once; this button turns on after that.")}


SIGNED = {"t": 0, "v": False}


def signed_in(e):
    """claude auth status (read only, at most once a minute): is the command line signed in on this laptop?"""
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


def project_dir(it, game, con):
    """The folder the agent starts in: the game's folder, else the console's, else bw1-decomp for its units, else the kit."""
    for p in ((game or {}).get("dir"), (con or {}).get("path"), str(gm_settings.path("bw1")) if it.get("bw1") else ""):
        if p and Path(p).is_dir():
            return str(p)
    return str(gm_settings.KIT)


def noenv():
    """CLAUDE* and ANTHROPIC* variables this helper has but his own Windows environment does not set: they come from a Claude Code session
    the helper was started from (its sign-in, its session), and an agent that inherits them fails to sign in. {name: None} removes them."""
    import winreg
    keep = set()
    for root, sub in ((winreg.HKEY_CURRENT_USER, "Environment"), (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment")):
        try:
            with winreg.OpenKey(root, sub) as k:
                keep |= {winreg.EnumValue(k, i)[0].upper() for i in range(winreg.QueryInfoKey(k)[1])}
        except OSError:
            pass
    return {n: None for n in os.environ if re.match(r"(CLAUDE|ANTHROPIC)", n.upper()) and n.upper() not in keep}


def _prompt_file(cwd, qid, text):
    d = Path(cwd) / ".work" / "gm-agents"
    d.mkdir(parents=True, exist_ok=True)
    p = d / ("%s-%d.prompt.txt" % (qid, int(time.time())))
    p.write_text(text + "\n" + REPORT_TO + str(report_path(p)), encoding="utf-8")
    return str(p)


REPORT_TO = ("WHERE TO WRITE YOUR REPORT: when you have finished, write your report, as plain text, to this file, and write it only once, "
             "at the very end, never earlier: ")


def report_path(pf):
    """The report file beside a prompt file: same folder and stem, .report.txt."""
    pf = Path(pf)
    return pf.with_name(pf.name[:-len(".prompt.txt")] + ".report.txt") if pf.name.endswith(".prompt.txt") else pf.with_suffix(".report.txt")


def _report(rec):
    """(text, time it was written) of a visible session's report file, or ("", 0). A session started before the file existed has none."""
    p = rec.get("report")
    try:
        t = Path(p).read_text(encoding="utf-8", errors="replace").strip() if p else ""
        return (t, Path(p).stat().st_mtime) if t else ("", 0)
    except OSError:
        return "", 0


def window_argv(pf):
    return [sys.executable, str(HERE / "gm_agents.py"), "window", pf]


def window_shown(qid, pf, cwd):
    return ('claude --model %s --effort %s -n "Fix queue %s" "<the task\'s prompt, read from %s>"   (in %s, a window of its own, '
            'no time limit; started by: %s)' % (MODEL, EFFORT, qid, pf, cwd, subprocess.list2cmdline(window_argv(pf))))


def sweep_argv(e):
    """Unattended: the prompt comes on stdin. No permission flag: his own Claude Code settings decide; anything that would ask is refused."""
    return [e, "-p", "--model", MODEL, "--effort", EFFORT, "--output-format", "json", "--permission-prompts", "none"]


def sweep_shown(pf, cwd, log):
    return "%s < \"%s\"   (in %s, no window, time limit %d minutes, log %s)" % (
        subprocess.list2cmdline(["claude"] + sweep_argv("x")[1:]), pf, cwd, LIMIT // 60, log)


def _alive(rec):
    if rec.get("ended"):
        return False
    if gm_visible.tree(rec):
        return True
    rec["ended"] = time.time()
    _write(rec["q"], rec)
    return False


def _run(rec):
    r = _read(gm_runs.DATA / (rec["rid"] + ".json"))
    return gm_runs.status(r) if r else None


def _result(log):
    """The final JSON line claude -p --output-format json prints, or None."""
    try:
        lines = Path(log).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    for ln in reversed(lines):
        if ln.startswith("{"):
            try:
                j = json.loads(ln)
            except ValueError:
                continue
            if j.get("type") == "result":
                return j
    return None


def view(qid):
    """What the task shows about its last agent: {state, say, at, report, det} (state: working, started, done, failed, timeout, stopped, lost)."""
    rec = _read(DATA / (qid + ".json"))
    if not rec:
        return None
    v = {"mode": rec["mode"], "at": _when(rec["started"]), "report": "", "det": {"shown": rec.get("shown", ""), "prompt": rec.get("prompt", "")}}
    if rec.get("failed"):
        return dict(v, state="failed", say="The agent could not be started. The queue moved on.", det=dict(v["det"], error=rec["failed"]))
    if rec["mode"] == "window":
        v["det"]["report_file"] = rec.get("report", "")
        text, when = _report(rec)
        if text:
            return dict(v, state="done", say="Agent finished %s. Its report:" % _when(when), report=text[:8000])
        if _alive(rec):
            return dict(v, state="working", say="Agent working since %s, in its own window." % v["at"])
        return dict(v, state="closed", say="The agent's window was closed without a report.")
    r = _run(rec)
    if not r or r["state"] == "running":
        return dict(v, state="working", say="Agent working since %s. It cannot ask you anything." % v["at"])
    j = _result(r["log"]) or {}
    v["det"].update(log=r["log"], rc=r["rc"], minutes=round(((r["ended"] or r["started"]) - r["started"]) / 60, 1),
                    cost=j.get("total_cost_usd"), tail=[] if j else gm_runs.tail(r["log"], 8))
    if r["state"] == "stopped":
        return dict(v, state="stopped", say="You stopped this agent.")
    if r["state"] == "timeout":
        return dict(v, state="timeout", say="The agent ran out of time (%d minutes) and was stopped. The queue moved on." % (LIMIT // 60))
    if r["state"] == "lost":
        return dict(v, state="lost", say="The agent stopped answering (the laptop may have restarted). The queue moved on.")
    if r["rc"] != 0 or not j or j.get("is_error"):
        return dict(v, state="failed", say="The agent ended with an error. The queue moved on.", report=str(j.get("result") or "")[:4000])
    return dict(v, state="done", say="Agent finished %s. Its report:" % _when(r["ended"]), report=str(j.get("result") or "")[:8000])


def busy():
    """The agent working now, or None: {q, mode}."""
    r = gm_runs.active(KEY)
    if r:
        return {"q": r["step"], "mode": "sweep"}
    for p in DATA.glob("Q*.json") if DATA.exists() else []:
        rec = _read(p)
        if rec and rec["mode"] == "window" and not _report(rec)[0] and _alive(rec):
            return {"q": rec["q"], "mode": "window"}
    return None


def sweep():
    return _read(DATA / "sweep.json") or {}


def _free(qid):
    if not can()["ok"]:
        raise ValueError(can()["why"])
    if sweep().get("on"):
        raise ValueError("Agents are working through the queue. Stop them first.")
    b = busy()
    if b:
        raise ValueError("An agent is already working%s. Wait for it to finish first." % (" on this task" if b["q"] == qid else ""))
    t = TASK(qid)
    if not t or t[0]["s"] != "queued":
        raise ValueError("Only a task waiting on the queue can get an agent.")
    return t


def start_window(qid):
    """His click on one task: a Claude Code session in a window of its own, in the project folder, the prompt as its first message."""
    with LOCK:
        it, text, cwd = _free(qid)
        pf = _prompt_file(cwd, qid, text)
        env = {k: v for k, v in os.environ.items() if k not in noenv()}
        p = subprocess.Popen(window_argv(pf), cwd=cwd, env=env, creationflags=0x00000010)  # CREATE_NEW_CONSOLE: a window he sees
        _write(qid, {"q": qid, "mode": "window", "pid": p.pid, "started": time.time(), "prompt": pf, "report": str(report_path(pf)),
                    "shown": window_shown(qid, pf, cwd)})


def _start_one(qid):
    it, text, cwd = TASK(qid)
    pf = _prompt_file(cwd, qid, text)
    rec = {"q": qid, "mode": "sweep", "started": time.time(), "prompt": pf, "report": str(report_path(pf))}
    try:
        r = gm_runs.start(KEY, qid, "Agent on " + qid, "Main laptop", sweep_argv(exe()), cwd, cwd, LIMIT, "", dict(noenv(), GM_STDIN=pf))
        rec.update(rid=r["id"], started=r["started"], shown=sweep_shown(pf, cwd, r["log"]))
    except (OSError, ValueError) as e:
        rec["failed"] = str(e)
    _write(qid, rec)
    return "failed" not in rec


def start_sweep(order):
    """His click: the open tasks, in queue order, one agent at a time."""
    with LOCK:
        c = can()
        if not c["ok"] or not c["signed"]:
            raise ValueError(c["why"] or c["unsigned"])
        if busy() or sweep().get("on"):
            raise ValueError("An agent is already working. Wait for it to finish first.")
        if not order:
            raise ValueError("No task is waiting on the queue.")
        _write("sweep", {"on": True, "started": time.time(), "order": list(order), "done": [], "cur": None, "ended": None, "why": ""})
        tick()


def tick():
    """Moves the whole-queue run on: when the current agent has ended, the next task still waiting gets one. Called every few seconds."""
    with LOCK:
        sw = sweep()
        if not sw.get("on"):
            return
        if sw["cur"]:
            v = view(sw["cur"])
            if v and v["state"] == "working":
                return
            sw["done"].append(sw["cur"])
            sw["cur"] = None
        for q in sw["order"]:
            if q in sw["done"]:
                continue
            t = TASK(q)
            if not t or t[0]["s"] != "queued":  # closed, taken off or reported ready while waiting: left alone
                sw["done"].append(q)
                continue
            if _start_one(q):
                sw["cur"] = q
                _write("sweep", sw)
                return
            sw["done"].append(q)
        sw.update(on=False, ended=time.time(), why="done")
        _write("sweep", sw)


def stop():
    """The Stop button: ends the whole-queue run, then the current agent by its runner's PID tree (gm_runs.stop, never by name)."""
    with LOCK:
        sw = sweep()
        if sw.get("on"):
            sw.update(on=False, ended=time.time(), why="stopped")
            _write("sweep", sw)
        if gm_runs.active(KEY):
            gm_runs.stop(KEY)


def loop():
    while True:
        try:
            tick()
        except Exception as e:  # the helper keeps serving; the next tick tries again
            print("Agent queue:", e, flush=True)
        time.sleep(5)


def info():
    tick()
    sw, items = sweep(), {}
    for p in DATA.glob("Q*.json") if DATA.exists() else []:
        items[p.stem] = view(p.stem)
    if sw.get("on"):
        for q in sw["order"]:
            if q not in sw["done"] and q != sw["cur"]:
                items[q] = {"state": "waiting", "say": "Waiting for its turn.", "mode": "sweep", "report": "", "det": {}}
    return {"can": can(), "busy": busy(), "limit": LIMIT // 60, "items": items,
            "sweep": {"on": bool(sw.get("on")), "n": len(sw.get("order", [])), "done": len(sw.get("done", [])), "cur": sw.get("cur"),
                      "ended": _when(sw["ended"]) if sw.get("ended") else "", "why": sw.get("why", "")},
            "shown": {"sweep": sweep_shown("<the task's prompt file>", "<the task's project folder>", "<project>\\.work\\gm-runs\\agent-<time>.log"),
                      "perm": "No permission flag is passed: his own Claude Code settings decide. --permission-prompts none refuses anything that would ask."}}


def window_main(pf):
    """Runs inside his window: claude with the prompt as its first message (an argument list, no shell, so nothing is re-quoted)."""
    e = exe()
    if not e:
        input("Claude Code is not installed on this laptop. Press Enter to close.")
        return 1
    text = Path(pf).read_text(encoding="utf-8")
    first = text if len(text) <= MAXARG else "Your task is in this file. Read all of it, then do it: " + pf
    qid = Path(pf).name.split("-")[0]
    return subprocess.run([e, "--model", MODEL, "--effort", EFFORT, "-n", "Fix queue " + qid, first]).returncode


if __name__ == "__main__" and len(sys.argv) == 3 and sys.argv[1] == "window":
    sys.exit(window_main(sys.argv[2]))
