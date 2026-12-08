"""Game Monitor: the runner starts an agent itself - Claude Code headless (claude -p) with a filled playbook, the playbook's model, bounded by
its time limit, its work folder in the game's .work - and reads its report (Fixed / Could not fix / Needs from the user) onto the fix queue.

Nearest existing: gm_agents.py _start_one (the whole-queue run) - same claude.exe, same environment clean-up, same run registry key ("agent",
so never two agents at once, and never beside his own Start an agent), same record file, so the Fix queue page shows it like any agent.
That one has one fixed model and the queue's generic prompt; this takes the playbook's model and prompt, adds the folders it may change
(--add-dir), counts tonight's runs and hours (gm_autoset.py) and turns the report into a queue action.
"""
import time
from pathlib import Path

import gm_agents
import gm_autoset
import gm_queue
import gm_runs

EFFORT = "medium"


def can_start():
    """'' when the runner may start an agent now, 'busy' when another agent works, else the plain reason it waits."""
    if not gm_autoset.get()["agents"]:
        return "You chose to send fix items to agents yourself (Machines page)."
    c = gm_agents.can()
    if not c["ok"]:
        return c["why"]
    if not c.get("signed"):
        return c["unsigned"]
    if gm_agents.busy() or gm_agents.sweep().get("on"):
        return "busy"
    return gm_autoset.night_room()


def argv(e, model, dirs):
    a = [e, "-p", "--model", model, "--effort", EFFORT, "--output-format", "json", "--permission-prompts", "none"]
    for d in dirs:
        a += ["--add-dir", d]
    return a


def start(qid, text, game, model, minutes, dirs):
    """One unattended agent on fix item qid. Its work folder: <game>/.work/gm-agents/<qid>. Returns its run id; raises ValueError or OSError."""
    gd = Path(game["dir"])
    cwd = gd / ".work" / "gm-agents" / qid
    cwd.mkdir(parents=True, exist_ok=True)
    pf = cwd / ("%s-%d.prompt.txt" % (qid, int(time.time())))
    pf.write_text(text + "\n" + gm_agents.REPORT_TO + str(gm_agents.report_path(pf)), encoding="utf-8")  # the report file, any program
    e = gm_agents.exe()
    if not e:
        raise ValueError("No agent program is set up on this laptop.")
    a = argv(e, model, dirs)
    shown = "%s < \"%s\"   (in %s, no window, time limit %d minutes)" % (" ".join(["claude"] + a[1:]), pf, cwd, minutes)
    r = gm_runs.start(gm_agents.KEY, qid, "Agent on %s (%s)" % (qid, model), "Main laptop", a, str(cwd), str(gd), int(minutes * 60), shown,
                      dict(gm_agents.noenv(), GM_STDIN=str(pf)))
    gm_agents._write(qid, {"q": qid, "mode": "auto", "started": r["started"], "prompt": str(pf), "report": str(gm_agents.report_path(pf)), "rid": r["id"], "shown": shown, "model": model})
    gm_autoset.count(runs=1)
    return r["id"]


def result(qid, rid):
    """None while the agent works; else (verdict, report text): verdict fixed / notfixed / needs / failed. Counts its minutes once."""
    r = gm_runs._read(gm_runs.DATA / (rid + ".json"))
    if not r:
        return "failed", "The agent's run record is missing."
    st = gm_runs.status(r)
    if st["state"] == "running":
        return None
    rec = gm_agents._read(gm_agents.DATA / (qid + ".json")) or {}
    if rec.get("rid") == rid and not rec.get("counted"):
        gm_autoset.count(seconds=max(0, (st.get("ended") or time.time()) - st["started"]))
        gm_agents._write(qid, dict(rec, counted=True))
    v = gm_agents.view(qid) or {}
    text = (v.get("report") or "").strip()
    if v.get("state") != "done":
        return "failed", v.get("say") or "The agent ended without a report."
    first = text.splitlines()[0].strip().lower() if text else ""
    if first.startswith("fixed"):
        return "fixed", text
    if first.startswith("needs from the user"):
        return "needs", text
    return "notfixed", text or "The agent wrote no report."


def to_queue(qid, verdict, text, model):
    """The agent's report on the fix queue item: a fix goes to "ready" (his Fixed / Not fixed stays his); anything else is a note on the item."""
    it = gm_queue.ITEMS.get(qid)
    if not it:
        return
    first = text.splitlines()[0][:300] if text else verdict
    if verdict == "fixed" and it["s"] == "queued":
        gm_queue.act(qid, "report", text)
    else:
        gm_queue.act(qid, "note", "Game Monitor: an agent (%s) reported: %s" % (model, first))
