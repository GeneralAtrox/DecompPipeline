"""The boot stage's judge again after the translator or the judge changed, bounded: the stamp of their files is kept in
the translator C folder (STAMP), and when it moves the port-form judge runs once with dp_judge --keep-pass, so failing
and never-judged rows are judged again and so is any function whose C changed, while a passing function's unchanged C
keeps its row unjudged. Nothing runs again while the stamp holds.

Why: the stage judged only harnesses with no row, so a stale FAIL or NOTRANSLATE row was never redone after the
translator improved, and good functions stayed out of the build (Dynamite Cop, 2026-12-06: two of them).

Nearest existing: onboard_dc_boot.unjudged - harnesses with no row at all; core/verdict_memo.judge_stamp - the judge's
own stamp, which needs a mirror workspace (DECOMP_PROJECT) and does not cover the translator; tx_keep.TxKeep - keys
one function's translation, not a whole run. onboard_dc_boot.py is at its 400-line cap.

Also here, prepare_new: catalog functions with no harness, which the translate stage never prepared because the catalog
grew after its pass (Dynamite Cop, 2026-12-07: 5,932 catalog functions, 5,741 in the translate stage's scope of
2026-12-03; 10 the boot called had no C, and MAGNUS ran past them only because they were prepared by hand). Nearest
existing: onboard_dc_boot.start_gap - prepares the game's start alone; onboard_translate - the whole scope's pass,
far longer than a boot try.

Also here, bound: the boot's jobs (this prepare, the port-form judge, the build) end inside the press's own bound.
PenPen on laptop2, 2026-12-07: under the --host press's wrapper (onboard_remote: bounded.py 2,900 s, no follow) the
prepare (its 1,800 s) and the judge (2,400 s) ran past it every press, so the wrapper killed the run and no boot.json
was written. Nearest existing: onboard_sat's boot deadline (ctx.t0 + ctx.seconds) - for its flag sets only.

Also here, settle: the stamp is recorded only when the judge ended whole (exit 0), and a judge that stopped on an error
stops the boot instead of building from results it did not write. PenPen, laptop2, 2026-12-07: dp_judge stopped with
JudgeChanged before any verdict, the stage recorded the new stamp all the same and built from the morning's rows, whose
C the run had just translated over, so the next boot would not have judged again. A run cut at its bound (exit 124)
still builds from what it judged, and is judged again at the next boot.

prepare_new prepares the functions the last boot run called with no C (its STUB lines) first, in a list of their own:
in one list prepare_list puts a function with a loop last, and PenPen's first stubs (hardware set-up, all with loops)
were not reached before the press's bound (2026-12-07). A called stub whose recorded refusal is a kill at a shorter
limit is tried once more at RETRY_KILL_S (prepare_list keys a refusal on its kill limit, so a kill there is final):
PenPen's 8c141a88 and 8c140f90, 2026-12-08, were killed at 300 s and stayed stubs every boot; at 1,500 s each
prepared in about 2 minutes. The retry takes the limit the press has left for it (retry_kill: RETRY_KILL_S at most),
when that is at least RETRY_FACTOR times the limit that killed the stub: PenPen, laptop2, 2026-12-09, a press leaves
the prepare about 1,270 s (bound, with the judge and the build kept back), so a retry asking for 1,500 s plus MIN_S
never ran and 8c141a88, 8c0cffae and 8c0a3fbc stayed stubs at every boot. A retry killed again is recorded at its own
limit, which no later press's limit is RETRY_FACTOR times, so it is tried once.

A called stub with a failed judge row or missing judge inputs is in that first list too (failed_stubs): it is prepared when
its harness is not current by its oracle stamp, and leaves a current one alone. A harness made before the census found
more code holds vectors today's oracle rejects (rule R8: the original reads an address the code ranges now mark as an
instruction, TcLoads), and the C, read the same way, fails them. PenPen, 2026-12-09: 8c13e9ac and 8c13ecbc, each 1
hidden vector of about 100, indexed Kamui's table at 8c18e60c past its end into 8c18fe80..8c1902ba, code since; both
stayed stubs at every boot.

Also here, restore_ghidra: a workspace brought back from an AWS coverage run has no Ghidra project (only its harnesses' meta.json and
the translate stage's rows), so prepare_new and auto_entries had nothing to work with (Hydro Thunder, 2026-12-08: 84 catalog functions
with no harness, 84 FileNotFoundErrors on decomp/ghidra, and the boot stuck on the stubs among them). When functions a boot called
need Ghidra, the project is rebuilt from the workspace's boot file by the census's own call (tools/game_setup.py ghidra, which
onboard_dc.Census runs). Nearest existing: onboard_dc.Census - builds it only in the census stage, which such a workspace passed.

Also here, coverage_rows and merge_coverage: on such a workspace the coverage harnesses have no vectors.txt, so the
port-form judge cannot judge them again; their rows come from the translate stage's rows file (translate_from_tsv) and
only the harnesses with vectors.txt (the ones prepare_new made here) go to dp_judge (--only), its rows merged with them.
Before, one prepared harness sent all 3,928 coverage passes to dp_judge --all, to be judged with no vectors.
"""
import hashlib
import json
import math
import os
import pathlib
import time

import onboard_stages as S

STAMP = "boot_judge_stamp.txt"
FILES = ("targets/dreamcast_sh4/translator/sh4translate/*.py", "targets/dreamcast_sh4/translator/tools/dp_judge.py",
         "targets/dreamcast_sh4/translator/tools/tx_keep.py", "targets/dreamcast_sh4/runtime/*.[ch]",
         "targets/dreamcast_sh4/target.json", "targets/dreamcast_sh4/hooks.py", "core/*.py")  # what the translator and the judge read of the kit


def stamp(tool):
    """The hash of FILES' paths and bytes in the kit at tool."""
    h = hashlib.sha256()
    for pat in FILES:
        for f in sorted(pathlib.Path(tool).glob(pat)):
            h.update(f"{f.relative_to(tool).as_posix()}\n".encode())
            h.update(f.read_bytes())
    return h.hexdigest()[:16]


def results(txd):
    """The full port-form results file in txd, or None."""
    got = sorted(pathlib.Path(txd).glob("results_translated_sp_*_all.json"))
    return got[0] if got else None


def _has_sp_c(txd):
    sp = pathlib.Path(txd) / "translated_sp"
    return sp.is_dir() and any(sp.rglob("*.c"))


def _has_pass(txd):
    r = results(txd)
    if not r or not r.is_file():
        return False
    try:
        rows = json.loads(r.read_text(encoding="utf-8"))
        return any(x.get("verdict") == "PASS" for x in rows)
    except (OSError, ValueError, TypeError):
        return False


def has_ghidra(ws):
    ws = pathlib.Path(ws)
    cfg = json.loads((ws / "project.json").read_text(encoding="utf-8"))
    return S.ghidra_project(ws, cfg).exists()


def due(tool, txd, ws=None):
    """Why the judge runs again although every harness has a row (the stamp moved, or none is kept yet; or a harness
    of ws was prepared again after the stamp was recorded; or translated_sp lacks passing C), or None."""
    if not results(txd):
        return None
    if not _has_sp_c(txd) or not _has_pass(txd):
        return "translated_sp has no passing C files (re-translate port form)"
    f = pathlib.Path(txd) / STAMP
    was = f.read_text(encoding="utf-8").strip() if f.is_file() else None
    now = stamp(tool)
    if was != now:
        return f"translator or judge files changed (stamp {was or 'none'} -> {now})"
    since = f.stat().st_mtime_ns
    new = [m.parent.name for m in pathlib.Path(ws or ".").glob("harness/*/meta.json") if ws and m.stat().st_mtime_ns > since]
    return f"{len(new)} harness(es) prepared again since the last judge: {' '.join(sorted(new)[:6])}" if new else None


def keep_args(txd):
    """dp_judge's --keep-pass over the full results file, when there is one and passing C is present."""
    r = results(txd)
    return ["--keep-pass", r] if r and _has_sp_c(txd) and _has_pass(txd) else []


COV_ROWS = "coverage_rows.json"  # in the translator C folder: the rows translate_from_tsv made, merged after dp_judge
# Translate rows of a harness with no test inputs: translate_from_tsv writes its C and dp_judge's NOVECTORS row (with the
# C's sha256), as dp_judge --all does, so port/tools/tx_unproven takes it under "unproven" (no_inputs). Before, only PASS
# rows were translated and these got a row with no C: SA2, 2026-12-10, 8c102f92 and 8c10312a stayed stubs in every boot.
NO_INPUTS = ("NEEDS_INPUTS", "NOVECTORS")
# translate_from_tsv's worker stall (tx_keep.tx_procs: no result for this long fails the functions still out). SA2's
# 8c09c0a8 takes 181 s alone on laptop2, so the default 120 s failed it whenever it was the last left (2026-12-10).
TX_STALL_S = 600


def tsv_rows(ws, details=False):
    """{addr: (verdict, stage, harness state[, reason])} from the last translate row for each address."""
    tsv, out = pathlib.Path(ws) / "state" / "wave_game_translate.tsv", {}
    for ln in tsv.read_text(encoding="utf-8", errors="replace").splitlines() if tsv.is_file() else ():
        p = ln.split("\t")
        if len(p) >= 2 and len(p[0]) == 8 and all(c in "0123456789abcdef" for c in p[0]):
            out[p[0]] = (p[1], p[2] if len(p) > 2 else "", p[3] if len(p) > 3 else "current")
            if details:
                out[p[0]] += (p[4] if len(p) > 4 else "",)
    return out


def coverage_harnesses(ws):
    """The harnesses of ws with meta.json and no vectors.txt whose translate row is PASS or compare PASS at cap on a
    current harness, and those with vectors.txt: ([], _) on a workspace the port-form judge can judge whole."""
    ws, rows = pathlib.Path(ws), tsv_rows(ws)
    dirs = [m.parent for m in ws.glob("harness/*/meta.json")]
    vec = sorted(d.name for d in dirs if (d / "vectors.txt").is_file())
    cov = sorted(d.name for d in dirs if d.name not in set(vec) and (r := rows.get(d.name))
                 and r[2] == "current" and (r[0] == "PASS" or (r[0] == "PASS at cap" and r[1] == "compare")))
    return cov, vec


def translate_from_tsv(ctx, ws, txd, skip=()):
    """The coverage harnesses (no vectors.txt) translated in port form: PASS (or compare PASS at cap) on a current
    harness, that row's verdict for the rest (tx_port compiles PASS; tx_unproven reads compare PASS at cap); a NO_INPUTS
    row's C too, with a NOVECTORS row (tx_unproven.no_inputs decides).
    skip: harnesses with vectors.txt, judged by dp_judge. Rows go to COV_ROWS and full results; returns PASS count."""
    ws, txd = pathlib.Path(ws).resolve(), pathlib.Path(txd).resolve()
    rows_t, skip = tsv_rows(ws), set(skip)
    mine = [p.parent.name for p in ws.glob("harness/*/meta.json") if p.parent.name not in skip and p.parent.name in rows_t]
    addrs = [a for a in mine if (r := rows_t[a])[2] == "current"
             and (r[0] in NO_INPUTS or r[0] == "PASS" or (r[0] == "PASS at cap" and r[1] == "compare"))]
    if not addrs:
        return 0
    import sys
    tr_root = pathlib.Path(ctx.tool) / "targets" / "dreamcast_sh4" / "translator"
    for p in (str(tr_root), str(tr_root / "tools")):
        if p not in sys.path:
            sys.path.insert(0, p)
    import dp_judge
    import tx_keep
    os.environ["DECOMP_PROJECT"] = str(ws)
    name = dp_judge.wsname(ws)
    wd = txd / "translated_sp" / name
    wd.mkdir(parents=True, exist_ok=True)
    opts = {"discover": False, "simplify": "all", "nocomments": False, "sp_input": True, "compact": False}
    tx_keep.tx_setup(pathlib.Path(ctx.tool), opts)
    got = tx_keep.tx_procs(sorted(set(addrs)), max(1, min(16, os.cpu_count() or 4)), pathlib.Path(ctx.tool), opts, wd,
                           stall=TX_STALL_S)
    rows = []
    for a in sorted(got):
        p, (_, why), v = wd / f"{a}.c", got[a], rows_t[a][0]
        if why is None and p.is_file():
            sha, st = hashlib.sha256(p.read_bytes()).hexdigest(), "compare" if v == "PASS at cap" else "coverage_tsv"
            rows.append({"addr": a, "verdict": v, "stage": st, "sha256": sha} if v not in NO_INPUTS else
                        {"addr": a, "verdict": "NOVECTORS", "stage": "run", "sha256": sha,
                         "why": f"no test inputs (no vectors.txt): the translate stage's {v} row"})
        elif why:
            rows.append({"addr": a, "verdict": why[0], "why": why[1]})
    rows += [{"addr": a, "verdict": rows_t[a][0], "stage": "coverage_tsv", "why": "the translate stage's row (no vectors.txt "
              "here to judge it again)"} for a in sorted(set(mine) - set(addrs))]
    (txd / COV_ROWS).write_text(json.dumps(rows, indent=1) + "\n", encoding="utf-8")
    res = results(txd) or txd / f"results_translated_sp_{name}_all.json"
    was = json.loads(res.read_text(encoding="utf-8")) if res.is_file() else []
    keep = [r for r in was if r.get("addr") in skip]  # the judged rows of harnesses with vectors.txt stay
    res.write_text(json.dumps(sorted(keep + rows, key=lambda r: r["addr"]), indent=1) + "\n", encoding="utf-8")
    if not skip:
        record(ctx.tool, txd)
    return sum(1 for r in rows if r.get("verdict") == "PASS")


def coverage_rows(ctx, ws, txd):
    """(PASS rows made from the translate stage's rows, the harnesses dp_judge should judge: None for all of them) of a
    workspace brought back from an AWS coverage run (coverage_harnesses); (0, None) on any other workspace."""
    cov, vec = coverage_harnesses(ws)
    if not cov:
        return 0, None
    return translate_from_tsv(ctx, ws, txd, skip=vec), vec


def only_args(ctx, only):
    """dp_judge --only @LIST for the harnesses with vectors.txt of a coverage workspace ([] when only is None). The list's
    name holds a hash of its contents, so tools/jobreg.py's key sees another list."""
    if only is None:
        return []
    body = "".join(f"{a}\n" for a in only)
    d = pathlib.Path(ctx.project) / S.STATE_DIR
    d.mkdir(parents=True, exist_ok=True)
    for old in d.glob("judge_only_*.txt"):
        old.unlink()
    f = d / f"judge_only_{hashlib.sha256(body.encode()).hexdigest()[:12]}.txt"
    f.write_text(body, encoding="utf-8")
    return ["--only", f"@{f}"]


def merge_coverage(txd, only):
    """After dp_judge --only on a coverage workspace: the COV_ROWS rows put back into the full results file beside the
    judged ones (dp_judge writes the rows of the functions it was asked for only); the judged row wins."""
    res, cov = results(txd), pathlib.Path(txd) / COV_ROWS
    if only is None or not res or not cov.is_file():
        return
    judged = {r["addr"]: r for r in json.loads(res.read_text(encoding="utf-8"))}
    rows = {r["addr"]: r for r in json.loads(cov.read_text(encoding="utf-8"))}
    rows.update(judged)
    res.write_text(json.dumps(sorted(rows.values(), key=lambda r: r["addr"]), indent=1) + "\n", encoding="utf-8")


GHIDRA_S, GHIDRA_MIN_S, RESTORE = 5400, 900, "ghidra_restore.txt"  # the census's bound; least worth starting; state marker


def ghidra_wanted(ctx, ws):
    """Why ws needs its Ghidra project for this boot (catalog functions with no harness, called stubs to prepare again, calls with
    no host function for auto_entries), or None. With none (an AWS coverage workspace) only a function a boot run called counts,
    never an uncalled one (hw_refs), so a first boot rebuilds nothing (Crazy Taxi: 143 uncalled asked 5,400 s of Ghidra)."""
    import onboard_dc_bootsplit as BS
    from onboard_dc_entry import NO_HOST
    new, stubs, retry = wanting(ctx, ws)
    new = new if has_ghidra(ws) else [a for a in new if a in set(stubs)]
    retry = set(retry) | set(failed_stubs(ws, stubs))
    log = BS.last_log(ctx.project)  # a pending gap boot's whole log, else the gate's
    nohost = len(set(NO_HOST.findall(log.read_text(encoding="utf-8", errors="replace")))) if log else 0
    why = [f"{len(new)} catalog function(s) with no harness"] * bool(new) + [f"{len(retry)} called stub(s) to prepare "
           "again"] * bool(retry) + [f"{nohost} call(s) with no host function"] * bool(nohost)
    return ", ".join(why) or None


def restore_ghidra(ctx, ws):
    """Rebuilds the missing Ghidra project of ws from its boot file (tools/game_setup.py ghidra, the census's own call) when
    functions need it (ghidra_wanted); a rebuild cut off before (RESTORE says "started") is made again (reghidra). A
    StageError when the boot file is missing or is not the workspace's. Returns what was done, or None."""
    ws, cfg = pathlib.Path(ws), json.loads((pathlib.Path(ws) / "project.json").read_text(encoding="utf-8"))
    mark, inputs = ws / "state" / RESTORE, ws / "oracle" / "TcInputs.java"
    cut = mark.is_file() and mark.read_text(encoding="utf-8").strip() == "started"
    why = ghidra_wanted(ctx, ws) if not has_ghidra(ws) or cut or not inputs.is_file() else None
    if not why:
        return None
    if not inputs.is_file():  # an AWS coverage workspace comes back without oracle/: the target's template, as game_setup.setup writes it
        inputs.parent.mkdir(parents=True, exist_ok=True)
        __import__("shutil").copyfile(pathlib.Path(ctx.tool) / "targets" / cfg["target"] / "template" / "TcInputs.java", inputs)
    if has_ghidra(ws) and not cut:
        return f"oracle/TcInputs.java put back from the target's template ({why})"
    binf = ws / cfg["binary"]
    if not binf.is_file():
        raise S.StageError(f"this workspace has no Ghidra project and no boot file ({binf}), so the {why} cannot be prepared",
                           [f"the boot file {binf}"], f"copy {cfg['binary']} back into {ws} (the AWS run's workspace has it, "
                           "or gdrom.py extract of the disc's boot file), then press Boot again")
    have = hashlib.sha256(binf.read_bytes()).hexdigest()
    if cfg.get("binary_sha256") and have != cfg["binary_sha256"]:
        raise S.StageError(f"{binf} is not this workspace's boot file (sha256 {have[:12]}, project.json says "
                           f"{cfg['binary_sha256'][:12]})", [f"the boot file of sha256 {cfg['binary_sha256']}"],
                           f"put the workspace's own {cfg['binary']} back, then press Boot again")
    b = bound(ctx, GHIDRA_S, JUDGE_KEEP_S + BUILD_KEEP_S, "the Ghidra rebuild")
    if b < GHIDRA_MIN_S:
        return f"no Ghidra project ({why}): its rebuild waits for a press with {GHIDRA_MIN_S} s left ({b} s now)"
    cat = ws / "state" / "catalog.json"
    before = len(json.loads(cat.read_text(encoding="utf-8"))["functions"]) if cat.is_file() else 0
    mark.write_text("started\n", encoding="utf-8")
    rc, tail = S.run_tool(ctx, "boot", ["tools/game_setup.py", "reghidra" if cut else "ghidra", ws], b,
                          why=f"onboard boot of {ctx.name}: the Ghidra project rebuilt from {cfg['binary']} ({why})",
                          produces=S.ghidra_project(ws, cfg), changed="no Ghidra project in this workspace")
    if rc or not has_ghidra(ws):
        raise S.StageError(f"the Ghidra rebuild (tools/game_setup.py ghidra) exited {rc}: {' | '.join(tail[-3:])}",
                           ["a Ghidra project of this workspace's boot file"], f"read {S.log_path(ctx, 'boot')}; press "
                           "Boot again (a rebuild cut off is made again from the start)")
    mark.write_text("done\n", encoding="utf-8")
    after = len(json.loads(cat.read_text(encoding="utf-8"))["functions"])
    return f"rebuilt the missing Ghidra project from {cfg['binary']} ({why}; catalog {before} -> {after} functions)"


def record(tool, txd):
    (pathlib.Path(txd) / STAMP).write_text(stamp(tool) + "\n", encoding="utf-8")


def settle(ctx, txd, rc, tail, only=None):
    """After the port-form judge: a coverage workspace's rows merged back (merge_coverage, first: whatever follows); the
    stamp recorded when it ended whole; a StageError when it stopped on an error (not its bound, 124), naming its last
    lines, so no build is made from rows it did not write."""
    merge_coverage(txd, only)
    if rc == 0:
        record(ctx.tool, txd)
    elif rc != 124:
        raise S.StageError(f"the port-form judge (dp_judge.py) stopped with exit {rc} and wrote no new rows; no build "
                           f"tried from the older ones: {' | '.join(tail[-3:])}",
                           ["the translator's C judged in port form"], f"read {S.log_path(ctx, 'boot')}; press it again")


NEW_S, NEW_KILL_S, NEW_SLOW_S = 1800, 60, 300  # the whole list's bound; one function's kill (loops: the slow class)
RETRY_KILL_S = 1500  # a called stub killed at a shorter limit: one more try at this one, or what the press has left
RETRY_FACTOR = 2  # ... when what it has left is at least this many times the limit that killed it
# Kept back from a job's bound for what comes after it in the press: the verdict and the gaps stage (END_S), the build
# (BUILD_KEEP_S, before the judge), the judge (JUDGE_KEEP_S, before the prepare). A job never gets under MIN_S.
END_S, BUILD_KEEP_S, JUDGE_KEEP_S, MIN_S = 240, 600, 600, 60


def bound(ctx, full, keep=0, what=None):
    """A boot job's bound in s: full, cut so that keep s and END_S still fit before the press's own end (ctx.t0 +
    ctx.seconds: the stage batch's start and its --seconds, which on a --host press is the remote wrapper's bound).
    Not cut where the press's wrapper follows its rows past --seconds (a server press: onboard_translate.FOLLOWED_ENV).
    A cut bound is noted on ctx for the verdict (cut_notes) when what names the job."""
    from onboard_translate import FOLLOWED_ENV
    if os.environ.get(FOLLOWED_ENV) == "1":
        return full
    end = getattr(ctx, "t0", time.time()) + getattr(ctx, "seconds", 2900)
    b = max(MIN_S, min(full, int(end - END_S - keep - time.time())))
    if b < full and what:
        ctx.__dict__.setdefault("boot_cuts", []).append(f"{what} bounded at {b} s of its {full} s to end inside this press")
    return b


def cut_notes(ctx):
    """The bounds cut so far in this stage (bound), for its message; each said once."""
    out, ctx.boot_cuts = list(getattr(ctx, "boot_cuts", [])), []
    return out


def retry_list(refs, called, ws, kill=RETRY_KILL_S):
    """The called stubs with no harness whose recorded refusal is a kill at a limit kill is at least RETRY_FACTOR
    times, in call order."""
    def short_kill(r):
        return r.get("kind") == "timeout" and int(r.get("kill_s") or 0) * RETRY_FACTOR <= kill
    return [a for a in dict.fromkeys(called) if short_kill(refs.get(a) or {})
            and not (ws / "harness" / a / "meta.json").is_file()]


def retry_kill(b):
    """The retry's kill limit in a prepare job bounded at b s: RETRY_KILL_S, or what b leaves after MIN_S."""
    return min(RETRY_KILL_S, b - MIN_S)


def retry_pace():
    """Sample the local pace against the quiet-machine baseline used by prepare."""
    from core import kill_limit
    try:
        best = float(json.loads(kill_limit._file().read_text(encoding="utf-8"))["lap_s"])
    except (OSError, ValueError, KeyError, TypeError):
        return 1.0
    return min(1.0, best / kill_limit._lap()) if math.isfinite(best) and best > 0 else 1.0


def fitting_retries(ctx, ws, addrs, kill, remaining):
    """Keep retries whose outer deadline leaves time for the oracle at today's pace."""
    if not addrs:
        return addrs
    from core import kill_limit, oracle_limits, toolcfg
    cfg = toolcfg.load(ctx.tool)
    cfg.update(json.loads((pathlib.Path(ctx.tool) / "targets/dreamcast_sh4/target.json").read_text(encoding="utf-8")))
    cfg.update(json.loads((pathlib.Path(ws) / "project.json").read_text(encoding="utf-8")))
    if not cfg.get("oracle_work_per_s"):
        return addrs
    pace, fit, deferred = retry_pace(), [], []
    scaled = kill_limit.tree_cpu(os.getpid()) is not None
    for addr in addrs:
        run = oracle_limits.run_cfg(dict(cfg, ghidra_kill_s=kill), addr)
        timeout = int(run["ghidra_timeout_s"])
        # Match the generation and overtime rescue budgets in core/ghidra.py.
        budget = max(60, timeout - 150)
        if run.get("min_valid_vectors"):
            budget += max(0, int(run.get("oracle_rescue_s", min(90, (timeout - budget) * 3 // 5))))
        need = math.ceil(budget / pace)
        own = run.get("ghidra_kill_s", timeout)
        kill_wall = min(own * kill_limit.WALL_X, math.floor(own / pace)) if scaled else own
        wall = min(remaining, kill_wall)
        if need <= wall:
            fit.append(addr)
        else:
            deferred.append(f"{addr} needs ~{need} s, {wall} s available (configured kill {own} s)")
    if deferred:
        line = f"Deferred {len(deferred)} prepare retr{'y' if len(deferred) == 1 else 'ies'} at pace {pace:.2f}: "
        line += ", ".join(deferred)
        ctx.__dict__.setdefault("boot_cuts", []).append(line)
        log = S.log_path(ctx, "boot")
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("a", encoding="utf-8") as out:
            out.write(line + "\n")
    return fit


def failed_stubs(ws, stubs):
    """Called stubs with harness metadata whose port-form row failed or lacks judge inputs, in call order."""
    r = results(pathlib.Path(ws) / "translated_port")
    try:
        rows = json.loads(r.read_text(encoding="utf-8")) if r and r.is_file() else []
    except (OSError, ValueError):
        rows = []
    failed = {x.get("addr") for x in rows if isinstance(x, dict) and x.get("verdict") in ("FAIL", *NO_INPUTS)}
    return [a for a in dict.fromkeys(stubs) if a in failed and (pathlib.Path(ws) / "harness" / a / "meta.json").is_file()]


def prepare_new(ctx, ws):
    """Prepares (tools/prepare_list.py, resumable) the catalog functions with no harness and no recorded refusal, so the
    port-form judge translates them with the rest, the called stubs killed at a short limit once more (retry_kill), and
    the called stubs the judge failed again when their harness is not current (failed_stubs);
    bounded, a try cut short goes on at the next boot. With partial translation, boot only prepares the boot path;
    the translation stage owns the rest of that backlog. First infer Kamui 1's list-table setting from the named SDK
    code so the build can use the native modules even if none of those guest functions have harnesses."""
    S.import_tools(ctx, "dreamcast_sh4")
    from core import kill_limit
    from libkamui import configure
    sdk = configure(ws, ctx.project / "port" / "game.json")
    if not has_ghidra(ws):
        return sdk
    keep = JUDGE_KEEP_S + BUILD_KEEP_S
    retry_b = bound(ctx, RETRY_KILL_S * kill_limit.WALL_X + MIN_S, keep)
    rk = retry_kill(retry_b)
    new, stubs, retry = wanting(ctx, ws, rk)
    partial = getattr(ctx, "verdicts", {}).get("translate", {}).get("status") == "partial"
    priority = stubs
    if partial:
        from onboard_translate import boot_path
        priority = boot_path(ctx.project, ws) + stubs
        reachable = set(priority)
        new = [a for a in new if a in reachable]
    retry = fitting_retries(ctx, ws, retry, rk, retry_b - MIN_S)
    again = failed_stubs(ws, stubs)
    if not new and not retry and not again:
        return sdk
    b = bound(ctx, NEW_S, keep)
    if b < NEW_SLOW_S + MIN_S:  # not one slow prepare would end before the judge and the build must start
        return ((f"{sdk}. " if sdk else "") +
                f"{len(new) + len(retry)} catalog function(s) with no harness left for the next boot: {b} s of this press "
                f"are left for them before the judge and the build, and one prepare may take {NEW_SLOW_S} s")
    wanted = set(new) | set(again)
    first, rc, notes = [a for a in dict.fromkeys(priority) if a in wanted], 0, [sdk] if sdk else []
    parts = ((retry, "prepare_retry.txt", rk, rk), (first, "prepare_first.txt", NEW_KILL_S, NEW_SLOW_S),
             ([a for a in new if a not in set(first)], "prepare_new.txt", NEW_KILL_S, NEW_SLOW_S))
    for part, name, kill, slow in parts:
        b = retry_b if name == "prepare_retry.txt" else bound(ctx, NEW_S, keep)
        if not part or b < slow + MIN_S:
            continue
        lst = ctx.project / S.STATE_DIR / name
        lst.write_text("\n".join(part) + "\n", encoding="utf-8")
        rc, _ = S.run_tool(ctx, "boot", ["tools/prepare_list.py", "--project", ws, f"@{lst}", "--serve",
                                         "--kill-s", kill, "--kill-s-slow", slow,
                                         "--rows", ws / "state" / "wave_game_prepare.tsv"], b,
                           why=f"onboard boot of {ctx.name}: prepare {len(part)} catalog function(s) with no harness"
                               + {"prepare_first.txt": ", on the boot path",
                                  "prepare_retry.txt": f", called stubs killed at a shorter limit, again at {kill} s"}.get(name, ""),
                           changed=f"{len(part)} catalog functions without a harness")
        if name == "prepare_first.txt" and again:
            notes.append(f"{len(again)} called stub(s) the judge failed given to prepare_list again (a harness that is "
                         f"not current is prepared anew: {' '.join(again)})")
        if name == "prepare_retry.txt":
            got = sum(1 for a in part if (ws / "harness" / a / "meta.json").is_file())
            notes.append(f"{got} of {len(part)} called stub(s) killed at a shorter limit prepared at {kill} s")
    got = sum(1 for a in new if (ws / "harness" / a / "meta.json").is_file())
    cut = f" (cut at {b} s to end inside this press)" if rc == 124 and b < NEW_S else ""
    scope = "on the boot path" if partial else "the translate stage's scope predates them"
    return "; ".join(notes + [f"prepared {got} of {len(new)} catalog function(s) with no harness, with {len(first)} "
                              f"prioritized ({scope}"
                              f"{'' if rc == 0 else f'; prepare_list exit {rc}{cut}, the rest at the next boot'})"])


def wanting(ctx, ws, kill=RETRY_KILL_S):
    """(catalog functions with no harness and no recorded refusal, the last boot's called stubs, those of them to prepare
    again at the kill limit kill: retry_list): prepare_new's work list."""
    ws = pathlib.Path(ws)
    cat = json.loads((ws / "state" / "catalog.json").read_text(encoding="utf-8"))["functions"]
    ref = ws / "state" / "prepare_refusals.json"
    refs = json.loads(ref.read_text(encoding="utf-8")) if ref.is_file() else {}
    new = [f["addr"] for f in cat if f["addr"] not in refs and not (ws / "harness" / f["addr"] / "meta.json").is_file()]
    stubs = last_stubs(ctx)
    return new, stubs, retry_list(refs, stubs, ws, kill)


def last_stubs(ctx):
    """The addresses the last boot run called with no C (STUB lines, then calls with no host function: BS.called_addrs),
    in call order; [] without a run. A pending gap boot is waited for; failed, the gate's log up to the pass line
    (BS.last_log). PenPen sandbox, 2026-12-09: the gap boot died, so the next press saw no called stub and prepared,
    retried and re-prepared none of them first. A call with no host function auto_entries made a catalog function is
    prepared first too (Dynamite Cop 8c09b48c..8c09b6a0, 2026-12-09)."""
    import onboard_dc_bootsplit as BS
    log = BS.last_log(ctx.project)
    return BS.called_addrs(log) if log else []
