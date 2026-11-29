"""The job folder: a fix step with no agent program becomes a folder any agent or person can take.

Nearest existing: core/brief.py - describes a job as JSON for the clipboard; it writes no folder and no manifest, and
nothing checks what came back.

park() builds the function's sandbox as an attempt would (agent.build_sandbox: TASK.md, the one editable work.c,
read-only context, `python check.py`), adds HANDOFF.md (plain words) and handoff.json (sha256 of every other file in
the folder, of the function's harness and of the judge's own files), and the function ends `skipped` with DETAIL: the
worker moves on. verify() is the built-in check tools/agent_job.py runs before judging a hand-in: any file but work.c
changed, added or removed, or a harness or judge file changed, refuses the hand-in (TAMPER) and it is never judged.
Nothing is read from any agent's messages; only work.c and the judge count.
"""
import datetime
import hashlib
import json
import os
import stat

from . import agent, agent_runner, paths

DETAIL = "handoff: waiting for an edit (no agent program set)"
NOTE_HEAD = "handed in from a job folder"  # first words of import/ADDR.note written by tools/agent_job.py
SKIP = ("work.c", "handoff.json")

HANDOFF_MD = """# Job folder for fn_{addr}

This function needs an edit. No agent program is set on this machine, so any agent or person can do it.

1. Read TASK.md in this folder: it is the whole task (the rules, the signature, the files to read).
2. Edit only work.c in this folder. Every other file here is read-only and recorded in handoff.json; if any of them,
   the function's test harness or the judge's own files change, the hand-in is refused and not judged.
3. Check your work with exactly: python check.py   (dev vectors; the hidden vectors run only at hand-in)
4. Hand it in:
   py -3.12 {tool}/tools/agent_job.py submit --project {ws} {addr}
   The pipeline's own judge decides (dev + hidden). PASS is recorded as matched through the normal import route
   (the server's workers record it; with no server running, at the next `serve`). FAIL changes nothing: edit
   work.c and hand in again.

Nothing written in messages or reports counts: only work.c and the judge.
"""


def tree(box):
    """sha256 of every file in the folder (any depth) but work.c and handoff.json."""
    out = {}
    for dp, _dirs, files in os.walk(box):
        for n in files:
            p = os.path.join(dp, n)
            rel = os.path.relpath(p, box).replace(os.sep, "/")
            if rel not in SKIP:
                with open(p, "rb") as f:
                    out[rel] = hashlib.sha256(f.read()).hexdigest()
    return out


def judge_files():
    """The judge's own files: core/check.py, core/lint.py, target.json and the target runtime."""
    files = [paths.TOOL / "core" / "check.py", paths.TOOL / "core" / "lint.py", paths.TARGET / "target.json"]
    files += sorted(p for p in paths.RUNTIME.rglob("*") if p.is_file())
    return {paths.show(p): paths.sha256_file(p) for p in files if p.is_file()}


def harness(addr):
    from .job import HARNESS_FILES
    return {n: paths.sha256_file(paths.HARNESS / addr / n) for n in HARNESS_FILES}


def park(o, w, addr, meta, summary, prev_work, previous_text, finish):
    """Write addr's job folder and end the function as skipped/DETAIL (finish: core/job.finish)."""
    cfg = agent_runner.model_cfg(o.cfg, addr)
    w.set_phase(addr, "no agent program: writing the job folder")
    box, _task = agent.build_sandbox(cfg, addr, meta, summary, prev_work, previous_text)
    md = box / "HANDOFF.md"
    md.write_text(HANDOFF_MD.format(addr=addr, tool=paths.TOOL.as_posix(), ws=paths.ROOT.as_posix()), encoding="utf-8")
    manifest = {"addr": addr, "made": datetime.datetime.now().isoformat(timespec="seconds"), "folder": str(box),
                "sandbox": tree(box), "harness": harness(addr), "judge": judge_files()}
    (box / "handoff.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    for p in (md, box / "handoff.json"):
        os.chmod(p, stat.S_IREAD)
    o.rec(addr)["handoff"] = str(box)
    o.log(f"[W{w.id}] fn_{addr} needs an edit. " +
          agent_runner.NO_PROGRAM.format(folder=box, ws=paths.ROOT.as_posix(), addr=addr))
    return finish(o, addr, "skipped", DETAIL)


def verify(box):
    """The built-in check before a hand-in is judged: [] when only work.c changed, else what changed."""
    try:
        m = json.loads((box / "handoff.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ["handoff.json (missing or unreadable)"]
    now = tree(box)
    bad = sorted(k for k in set(m["sandbox"]) | set(now) if m["sandbox"].get(k) != now.get(k))
    h = harness(m["addr"])
    bad += [f"harness/{m['addr']}/{k}" for k in sorted(h) if m["harness"].get(k) != h[k]]
    j = judge_files()
    bad += sorted(k for k in set(m["judge"]) | set(j) if m["judge"].get(k) != j.get(k))
    return bad


READABLE_MD = """# Readable job folder for fn_{addr}

No agent program is set on this machine. TASK.md here is the whole readable-C task; work.c is the one file to edit
and `python check.py` checks it. Handing a readable work.c back through tools/agent_job.py is not wired yet (raw C
only); until it is, this folder is the task for reference, and `refine.py run` with an agent program does the rest.
"""


def park_readable(box, _task, addr):
    """refine.run_one with no agent program: HANDOFF.md in the readable sandbox; returns the row's note."""
    md = box / "HANDOFF.md"
    md.write_text(READABLE_MD.format(addr=addr), encoding="utf-8")
    os.chmod(md, stat.S_IREAD)
    return f"handoff: no agent program set; readable job folder {box} (readable hand-in not wired yet)"


def park_refine(cfg, reg, addr, meta, prev_work, previous, kept, log):
    """core/refine.refine with no agent program: the readable sandbox as a job folder; the row ends with its note
    (a redo keeps its old verdict). Returns refine's outcome word."""
    from . import refine
    note = park_readable(*refine.build_sandbox(cfg, reg, addr, meta, prev_work, previous), addr)
    log(note)
    if kept:
        return refine.redo_not_passed(addr, kept, "handoff", note)
    refine.update(addr, status="failed", finished=refine.now(), note=note)
    return "failed"


def import_text(imported):
    """The PASS detail's source words for import/ADDR.c (core/job.investigate)."""
    note = imported.with_suffix(".note")
    handed = note.exists() and note.read_text(encoding="utf-8").startswith(NOTE_HEAD)
    return NOTE_HEAD if handed else "imported from an earlier project"


def mark(att, imported):
    """Record the hand-in's lockdown on its attempt 0."""
    if import_text(imported) == NOTE_HEAD:
        att["lockdown"] = agent_runner.LOCKDOWN["handoff"]
    return att
