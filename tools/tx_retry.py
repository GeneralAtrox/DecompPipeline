"""The translator pass after the translator changed: a Raw C press brings the recorded rows up to date by itself.

tools/wave_game.py's translate step counts a function with a line in state/wave_game_translate.tsv as done, so a
translator fixed after the pass was never asked again (Dynamite Cop, 2026-12-03: commit 2e31410b passed 27 of its
37 failures in a mirror, and the route's rerun judged 0). Each row's translator is now stamped:
state/wave_game_tx_stamp.json holds the translator stamp the rows were recorded under (stamp(): every file of the
translator's folder and the command's own scripts, by content). A start whose stamp differs (none recorded counts as
differs, but a game with no row yet is stamped at its start: 200 Dynamite Cop PASSes re-translated for nothing
cost 13 CPU-s, and every FAIL was judged twice) runs the translate step again (reopen), and that step first judges again (retry):
- every FAIL, NOTRANSLATE, NOJUDGE or ERROR row of the scope (a fix may have reached it);
- every PASS row whose C the translator now writes differently from the C that passed (runs/ADDR/translated/work.c,
  or none kept): translated here, all of them, through core/translate_stage.translate (the kept child), nothing judged;
and leaves a PASS whose C is unchanged alone (the same C, the same verdict). The judge is translate_backlog --record
--rows over that list (Run.translate_chunk), so the newer row wins as for any pass; the stamp is written once it ends.
NOVECTORS and NEEDS_INPUTS rows wait for vectors, not the translator: left alone. So does any row whose harness has
no judge inputs here (no vectors.txt, or fewer than min_valid_vectors valid per set: judgeable()): a workspace judged
elsewhere and copied without its vectors and runs/ (Sonic Adventure 2's 1ST_READ, translated on AWS, 868 of 5,864
harnesses with vectors here, 2026-12-10) had all 5,617 PASS rows retried, judged NOVECTORS, the newer row won, and the
NOVECTORS pass re-prepared them in Ghidra for hours, so the stage never reached the overlay workspaces. The verdict ("N retried after a
translator change: X now pass, Y of them passed before") goes to the run's log, state/wave_game.json "tx_retry" and the
summary. Cost (Dynamite Cop, 5,676 functions): one translation each, about a minute, plus the judge of the retried.

usage (wave_game's child, DECOMP_PROJECT set): python tools/tx_retry.py stamp | plan SCOPE_FILE JOBS | mark STAMP

Nearest existing: targets/dreamcast_sh4/translator/tools/tx_keep.py - keys one dp_judge run's translations on their
inputs (one console, outside the route, never a ledger row); core/translate_stage._kept_fail - keeps a FAIL per DP
revision, so a PASS row is never looked at again and a FAIL is retried only when the route asks for it.
"""
import concurrent.futures as cf
import hashlib
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile

TOOL = pathlib.Path(__file__).resolve().parents[1]
STAMP_FILE = "wave_game_tx_stamp.json"
RETRY = ("FAIL", "NOTRANSLATE", "NOJUDGE", "ERROR")  # the rows a translator change can turn


def stamp(cfg, paths, translate_stage):
    """The translator's stamp: its name and command, every file of its folder (but caches, results/ and docs) and the
    scripts the command runs (a target's translate.py), by content. None when the stage is off."""
    st, _ = translate_stage.settings(cfg)
    if st is None:
        return None
    name, cmd, repo, _ = st
    h = hashlib.sha256(f"translator {name} {json.dumps(cmd)}\n".encode())
    root = pathlib.Path(repo)
    files = [q for q in root.rglob("*") if q.is_file() and not {"__pycache__", "results", ".git"} & set(q.parts)
             and q.suffix not in (".pyc", ".md")]
    for q in sorted(files, key=lambda q: q.relative_to(root).as_posix()):
        h.update(f"{q.relative_to(root).as_posix()} {hashlib.sha256(q.read_bytes()).hexdigest()}\n".encode())
    for part in translate_stage.command(cfg, cmd, repo, "0", "-"):
        p = pathlib.Path(part)
        if p.suffix == ".py" and p.is_file() and root not in p.parents:
            h.update(f"script {p.name} {hashlib.sha256(p.read_bytes()).hexdigest()}\n".encode())
    return h.hexdigest()[:16]


def saved(state):
    try:
        return json.loads((pathlib.Path(state) / STAMP_FILE).read_text(encoding="utf-8")).get("stamp")
    except (OSError, ValueError, AttributeError):
        return None


def plan(scope, jobs):
    """(in the child) {"stamp", "same"} and, when the stamp moved, {"retry": [...], "fails", "passes", "changed"}."""
    from core import paths, translate_stage
    import wave_game
    cfg = paths.config()
    now = stamp(cfg, paths, translate_stage)
    out = {"stamp": now, "same": now is None or now == saved(paths.STATE)}
    if out["same"]:
        return out
    rows = wave_game.translate_rows(paths.ROOT)
    mv = cfg["min_valid_vectors"]
    scope = [a for a in scope if a in rows and (paths.HARNESS / a / "meta.json").is_file()]
    blind = [a for a in scope if not judgeable(paths, a, mv)]  # a judge here could only say NOVECTORS: row kept
    scope = [a for a in scope if a not in set(blind)]
    fails = [a for a in scope if rows[a][0] in RETRY]
    passes = [a for a in scope if rows[a][0] == "PASS"]
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="tx_retry_", dir=paths.STATE))

    def differs(a):
        old = paths.RUNS / a / "translated" / "work.c"
        new = tmp / f"{a}.c"
        if not old.is_file() or not translate_stage.translate(cfg, a, new)["ok"]:
            return True
        return new.read_bytes() != old.read_bytes()
    try:
        with cf.ThreadPoolExecutor(max(1, int(jobs))) as ex:
            changed = [a for a, d in zip(passes, ex.map(differs, passes)) if d]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return dict(out, retry=sorted(set(fails) | set(changed)), fails=len(fails), passes=len(passes),
                changed=changed, blind=len(blind))


def judgeable(paths, a, mv):
    """Whether a's harness holds what the judge needs here: vectors.txt, and at least mv valid vectors in each set
    (translate_backlog's NOVECTORS test, over oracle_summary.json)."""
    h = paths.HARNESS / a
    s = paths.read_json(h / "oracle_summary.json") or {}
    return (h / "vectors.txt").is_file() and s.get("dev_valid", 0) >= mv and s.get("hidden_valid", 0) >= mv


def reopen(run):
    """Run.go, before the steps: a translator stamp other than the rows' reopens the translate step (a new share too)."""
    __import__("tx_share").reopen(run)
    now = ask(run, "stamp")
    if now is not None and saved(run.ws / "state") is None and not wave_game().translate_rows(run.ws):
        ask(run, "mark", now)  # a fresh game: every row will be this translator's (else retry re-translated each PASS)
    if now is not None and now != saved(run.ws / "state") and run.st["steps"].pop("translate", None):
        run.log(f"translate: the translator changed since the rows were recorded (stamp {saved(run.ws / 'state')} -> "
                f"{now}): the translate step runs again, its rows retried first")
    elif now == saved(run.ws / "state"):
        run.st.pop("tx_retry", None)  # said once, by the start that retried


def retry(run, per, fn_s):
    """Run.translate, first: the rows a translator change may turn, judged again (module doc); then the stamp."""
    lst = run.listfile("tx_retry_scope", run.st["scope"])
    p = ask(run, "plan", lst, run.jobs())
    if p["same"]:
        return
    todo = p["retry"]
    if todo:
        before = wave_game().translate_rows(run.ws)
        run.log(f"translate: translator changed: {len(todo)} retried ({p['fails']} FAIL/NOTRANSLATE rows, "
                f"{len(p['changed'])} of {p['passes']} PASS rows whose C changed); {p.get('blind', 0)} row(s) kept "
                f"as recorded, their harness has no judge inputs here (no vectors)")
        rc = run.translate_chunk(todo, per, fn_s)
        if rc != 0:
            raise SystemExit(f"translate_backlog.py ended rc {rc} in the translator-change retry: see {run.log_file}")
        now = wave_game().translate_rows(run.ws)
        ok = [a for a in todo if (now.get(a) or ("",))[0] == "PASS"]
        was = sum(1 for a in ok if (before.get(a) or ("",))[0] == "PASS")
        lost = [a for a in todo if (before.get(a) or ("",))[0] == "PASS" and a not in ok]
        blinded = [a for a in lost if (now.get(a) or ("",))[0] == "NOVECTORS"]
        assert not blinded, (f"tx_retry: {len(blinded)} PASS row(s) re-judged with no vectors ({blinded[:5]}): "
                             "judgeable() should have kept them")
        msg = (f"{len(todo)} retried after a translator change: {len(ok)} now pass ({len(ok) - was} newly, {was} "
               f"passed before with other C)" + (f"; {len(lost)} passed before and do not now: {lost[:10]}" if lost
                                                 else ""))
        run.st["tx_retry"] = msg
        run.log(f"translate: {msg}")
    ask(run, "mark", p["stamp"])
    run.save()


def wave_game():
    return sys.modules.get("wave_game") or sys.modules["__main__"]


def ask(run, what, *args):
    r = subprocess.run([sys.executable, "-B", __file__, what, *map(str, args)], capture_output=True, text=True,
                       encoding="utf-8", timeout=3600, env=run.env(), cwd=TOOL)
    if r.returncode != 0:
        raise RuntimeError(f"tx_retry {what}: {r.stderr[-1500:]}")
    return json.loads(r.stdout.strip().splitlines()[-1])


def main(argv):
    sys.path[:0] = [str(TOOL), str(TOOL / "tools")]
    from core import paths, translate_stage
    if argv[0] == "stamp":
        res = stamp(paths.config(), paths, translate_stage)
    elif argv[0] == "plan":
        res = plan(pathlib.Path(argv[1]).read_text(encoding="utf-8").split(), argv[2])
    elif argv[0] == "mark":
        (paths.STATE / STAMP_FILE).write_text(json.dumps({"stamp": argv[1]}) + "\n", encoding="utf-8")
        res = argv[1]
    else:
        raise SystemExit(f"unknown command {argv[0]}")
    print(json.dumps(res))


if __name__ == "__main__":
    main(sys.argv[1:])
