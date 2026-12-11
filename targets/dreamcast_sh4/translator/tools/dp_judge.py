"""Judge sh4-translate's C with DecompPipeline's judge, unchanged (core/check.run_check: lint, build, run, compare).

The game workspace is only read: its judge inputs (project.json, the binary, state/code_ranges.txt, the MSVC env
and fsca table caches, and each function's harness/ and packets/) are copied into a mirror workspace under
--out, and DP runs there (its builds and caches write into the mirror, never into the game folder).

usage: python tools/dp_judge.py --ws <workspace> --out <dir> [--baseline] [--only a,b|@FILE] [--jobs N (default: sized to the machine)]
           [--harness-from WORK]
--sp-input: the port form (translate_function sp_input): what a port compiles (port/tools/tx_port.py); each row
keeps the C's sha256, so the port takes only the very text judged here.
--memo FILE: PASSes kept across runs (core/verdict_memo.RawPass, its key over every judge input): a function whose
C, harness, packet and judge are as at a kept PASS is not judged again (its row says "memo": true).
--facts FILE: project.json keys (a JSON object) the mirror's project.json takes on top of the workspace's, to judge
with a game fact (say "written_code") before the game's project.json has it.
--native DIR: judge the C files DIR/ADDR.c as they are, byte for byte (port/tools/nativiser.py's copies, or any judged
file) in place of translating; each row carries the judge's own evidence (native_evidence: the level and mode it
ran at, the vector total and nativiser.judge_fingerprint of its runtime, tc_rt_inline.h and harness), which
`nativiser record` keeps and a build checks; --memo is refused with it (a memo key knows no level or mode);
--cl-opt /O2 builds them at that level for the judge's /O1 (no unoptimized fallback); --caller-visible
compares only what the caller and the callees see (core/compare.caller_visible_lo; the user's rule 2, 2026-11-24).
--harness-from WORK: judge on the harnesses of WORK (a tools/oracle_probe.py work dir, tests/.work/probe-TAG: its
harness/ and packets/), made fresh from today's oracle, instead of the workspace's, for the functions WORK has; the
functions judged are then WORK's (or --only's).
--translate-procs (the default; --no-translate-procs off): translate every function in --jobs processes first (threads
translate one at a time: the translator is Python), the parent writing wd/ADDR.c; the judge then runs as without it.
Not with --baseline/--native. Off and on give the same rows, C and memo keys (PenPen 600, 2026-11-29: kept 16 s -> 5 s).
--link-harness (the default; --no-link-harness copies): the mirror's harness/ADDR and packets/ADDR as hard links to the
workspace's files (harness_link.py; a copy where no link can be made; the sources checked unchanged after the run).
--keep-translation (the default with --memo; --no-keep-translation translates every function, as before): a function
whose translation inputs are as when its wd/ADDR.c was written is not translated again (tx_keep.py: the key, MEMO.tx,
one kept function in 50 translated again and checked equal).
--keep-pass FILE: a results file read before the run: a function whose C is byte for byte the C of a PASS row there
keeps that row (its row says "kept": true) and is not judged again, whatever else changed; every other function is
judged. The boot stage's bounded redo after the translator or the judge changed (onboard_dc_rejudge.py): failing rows
and changed C are judged, a passing function's unchanged C is not. A FAIL row there whose C and memo key (core/verdict_memo.key: the C,
harness, packets and judge stamp) are unchanged is kept too (every judged row carries its "key"): the same inputs give the
same FAIL. While the run is unfinished, its checkpoint writes keep that file's rows for the functions not yet done, so a
run cut short by its bound loses no row (PenPen, 2026-12-07: a cut run wrote 6,482 of 6,692 rows and the next judged
the missing ones again).
The Visual Studio environment caches the mirror copied are loaded (and written again when stale for this kit's config)
before anything takes the judge stamp (core/run_consts.fresh): written after it, they moved the stamp under the run, whose
minute re-check stopped it with JudgeChanged before any verdict (PenPen, laptop2, 2026-12-07: the workspace's cache was
keyed with a "vcvars_args" this kit's config does not set).
"""
import argparse
import concurrent.futures as cf
import hashlib
import json
import os
import pathlib
import queue
import shutil
import sys
import time

DP = pathlib.Path(__file__).resolve().parents[4]  # the DecompPipeline checkout this translator is part of
HERE = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))  # harness_link, also under py -I


CHECKPOINT_EVERY = 100  # rows before the first results write: a judge killed on a time limit keeps what it judged
CHECKPOINT_SECONDS = 5  # and at most this long with a finished row unsaved, at first (gather: both grow with the run)


def gather(futs, rows, save, every=CHECKPOINT_EVERY, secs=CHECKPOINT_SECONDS):
    """Append each result to rows as it finishes (a function that runs long holds back no other row), calling save(rows)
    after `every` new rows or `secs` seconds at first. Each save rewrites every row, so the row interval then grows to
    the rows already saved (about log2(N/100) count-driven saves, all of them together about twice the final one) and the
    time interval to a tenth of the run so far, between `secs` and 60 s: a kill loses at most 60 s of finished rows, and
    no more than 5 s in the first 50 s (stand-in, 2026-12-02: 80,000 rows took 801 saves, 313 s, 11.2 GB before; 11, 2 s, 0.06 GB now).
    DP_JUDGE_CHECKPOINT=fixed: `every` rows and `secs` seconds throughout, as before.
    Finished futures arrive on a queue: waiting on the whole pending set again after each one cost 157 s of an
    80,000-function run against 16 s this way (stand-in jobs, 2026-12-03)."""
    fixed = os.environ.get("DP_JUDGE_CHECKPOINT") == "fixed"
    clock = time.time if fixed else time.monotonic
    done, left = queue.SimpleQueue(), 0
    for f in futs:
        f.add_done_callback(done.put)
        left += 1
    started = last = clock()
    new, row_interval, time_interval = 0, every, secs
    while left:
        timeout = secs
        if new and not fixed:
            timeout = max(0, time_interval - (clock() - last))
        try:
            rows.append(done.get(timeout=timeout).result())
            new, left = new + 1, left - 1
        except queue.Empty:
            pass
        if new >= row_interval or (new and clock() - last >= time_interval):
            save(rows)
            new, last = 0, clock()
            if not fixed:
                row_interval = max(every, len(rows))
                time_interval = max(secs, min(60, (last - started) / 10))


def mirror(ws, dst, addrs, fresh=None, facts=None, link=None, guard=None):
    """link, guard: --link-harness (harness_link.py: Linker as copytree's copy function, Guard on each source)."""
    from harness_link import tree_sig  # beside this file: outside core/, so the judge's stamp does not move
    dst.mkdir(parents=True, exist_ok=True)
    proj = json.loads((ws / "project.json").read_text(encoding="utf-8"))
    proj.update(facts or {})
    src = ws / proj["binary"]
    proj["binary"] = "binary/" + src.name       # inside the mirror: two games' relative paths can name one file
    (dst / "project.json").write_text(json.dumps(proj, indent=2), encoding="utf-8")
    b = dst / proj["binary"]
    b.parent.mkdir(parents=True, exist_ok=True)
    if not b.exists() or b.stat().st_size != src.stat().st_size:
        shutil.copyfile(src, b)
    st = dst / "state"
    (st / "fsca").mkdir(parents=True, exist_ok=True)
    for f in ("code_ranges.txt", "msvc_env.json", "msvc_env.key.json", "function_bodies.txt", "fr0_results.txt",
              "fsca_table.bin", "branch_sleds.tsv"):  # the census's sleds (jumptab.sleds_of reads them beside the bodies)
        if (ws / "state" / f).exists():
            shutil.copyfile(ws / "state" / f, st / f)
    for f in (ws / "state" / "fsca").glob("*.bin"):
        if not (st / "fsca" / f.name).exists():
            shutil.copyfile(f, st / "fsca" / f.name)
    for a in addrs:
        for sub in ("harness", "packets"):
            s, d = ws / sub / a, dst / sub / a
            if fresh is not None and (fresh / "harness" / a / "meta.json").exists():
                s = fresh / sub / a
                shutil.rmtree(d, ignore_errors=True)  # a fresh harness replaces what an earlier run mirrored
            if not s.is_dir():
                continue
            ss = tree_sig(s)
            guard is None or guard.take(s, ss)
            if not d.exists() or ss != tree_sig(d):  # a re-prepared harness replaces the mirror's (it judged the old one)
                shutil.rmtree(d, ignore_errors=True)
                shutil.copytree(s, d, copy_function=link or shutil.copy2)


from tx_keep import TxKeep, tx_one, tx_procs, tx_setup  # noqa: E402  (beside this file, as harness_link)


def native_copy(nf, wf):
    """--native: the copy judged byte for byte as the port compiles it (no judged form in its place); returns wf."""
    wf.write_bytes(nf.read_bytes())
    return wf


def native_evidence(res, opt, caller_visible, fingerprint):
    """--native: what this judge did, for a row (nativiser record keeps it, nativiser.select checks it): the level
    and mode check.run_check reports it ran at (the arguments when it stopped before comparing), the vectors it
    compared and the fingerprint of the runtime, the port's tc_rt_inline.h and the harness it judged against."""
    return {"opt": res.get("opt") or opt or "/O1", "mode": res.get("mode") or ("caller_visible" if caller_visible
                                                                             else "strict"),
            "total": res.get("total") or 0, "fingerprint": fingerprint}


def novectors(harness):
    """The row for a harness with meta.json and no vectors.txt: the C linted and built, nothing ran (was ERROR
    FileNotFoundError with no sha256, which tx_unproven.choose could not take; Dynamite Cop, 2026-12-08)."""
    try:
        why = json.loads((harness / "meta.json").read_text(encoding="utf-8")).get("unsupported") or ""
    except (OSError, ValueError):
        why = ""
    return {"verdict": "NOVECTORS", "stage": "run", "why": f"no test inputs (no vectors.txt): {why}"[:300]}


def wsname(ws):
    """A name for the workspace's mirror and results: the game folder's when the workspace is decomp/ or main/."""
    parts = [x for x in ws.resolve().parts if x not in ("decomp", "main")]
    return "".join(ch for ch in parts[-1] if ch.isalnum())


def warm_runtime(check, cfg):
    """Compile DP's shared runtime objects (build/runtime_obj) once, before any parallel build: two builds that
    both find them missing race there (one replaces the folder while the other links from it: LNK1181)."""
    from core import ccdriver  # MSVC on Windows, clang on Linux
    ccdriver.warm(cfg)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ws", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--baseline", action="store_true", help="judge the workspace's matched (agent) C instead")
    ap.add_argument("--only", default="")
    ap.add_argument("--jobs", type=int, default=0, help="judge jobs (default: sized to the machine)")
    ap.add_argument("--nocomments", action="store_true")
    ap.add_argument("--discover", action="store_true",
                    help="no Ghidra body: find the extent from the entry (other functions' entries end it)")
    ap.add_argument("--simplify", default="all",
                    help="simplification passes: all, none, or a comma list of shift,const,copy,dce,inline")
    ap.add_argument("--compact", action="store_true",
                    help="judge the compact form (what functions near DP's 60 KB cap get) of every function")
    ap.add_argument("--all", action="store_true", help="every function with a harness, not only the matched ones")
    ap.add_argument("--sp-input", action="store_true", help="the port form: the body takes sp as an input")
    ap.add_argument("--memo", default="", help="a JSON-lines file of kept PASSes (core/verdict_memo.RawPass)")
    ap.add_argument("--harness-from", default="", help="an oracle_probe work dir: judge on its fresh harnesses")
    ap.add_argument("--facts", default="", help="a JSON file of project.json keys the mirror takes on top")
    ap.add_argument("--native", default="", help="judge DIR/ADDR.c as they are (tools/nativiser.py's copies)")
    ap.add_argument("--cl-opt", default="", help="build at this optimisation for the judge's /O1 (say /O2)")
    ap.add_argument("--fn-timeout", type=float, default=0, help="seconds of wall time for one function's build and "
                    "runs (paths.fn_limit); past it the function's row is TIMEOUT (0: no limit)")
    ap.add_argument("--caller-visible", action="store_true", help="compare only what the caller can see")
    ap.add_argument("--translate-procs", action=argparse.BooleanOptionalAction, default=True, help="translate in "
                    "--jobs processes first (else one at a time in threads); the judge as without it")
    ap.add_argument("--link-harness", action=argparse.BooleanOptionalAction, default=True,
                    help="hard-link the mirror's harness and packet files (harness_link.py), checked unchanged after")
    ap.add_argument("--keep-translation", action=argparse.BooleanOptionalAction, default=True, help="with --memo: "
                    "reuse wd/ADDR.c whose translation inputs are unchanged (tx_keep.py), checked by a sample")
    ap.add_argument("--part", default="", help="k/n: only every n-th function from the k-th (k = 0..n-1), so a long "
                    "run goes in bounded pieces; the results file is named after the part")
    ap.add_argument("--keep-pass", default="", help="a results file: a PASS row whose C is unchanged is kept unjudged")
    args = ap.parse_args()
    if not args.jobs:  # sized to this machine (tools/machine_size: cores and free RAM, headroom kept)
        sys.path.insert(0, str(DP / "tools"))
        import machine_size
        p = machine_size.plan(ghidra=False)
        args.jobs = max(1, p["jobs"])  # no room even for one: one all the same, said in why
        machine_size.say("dp_judge", p, jobs=(args.jobs, False))
    if args.native and args.memo:
        raise SystemExit("dp_judge: --memo with --native: a kept PASS knows no optimisation level or mode")
    ws, out = pathlib.Path(args.ws), pathlib.Path(args.out).resolve()
    addrs = sorted(p.stem for p in (ws / "matched").glob("*.c"))
    if args.all:
        addrs = sorted(p.parent.name for p in (ws / "harness").glob("*/meta.json"))
    fresh = pathlib.Path(args.harness_from).resolve() if args.harness_from else None
    if fresh is not None:
        addrs = sorted(p.parent.name for p in (fresh / "harness").glob("*/meta.json"))
    if args.only:
        only = args.only
        if only.startswith("@"):
            only = ",".join(pathlib.Path(only[1:]).read_text(encoding="utf-8").split())
        want = set(only.split(","))  # once, not per function
        addrs = sorted(want) if fresh is not None else [a for a in addrs if a in want]
    if not addrs:  # a plain sentence, not a traceback further on
        raise SystemExit(f"dp_judge: nothing to judge: no {'prepared harness' if args.all or fresh else 'matched C'}"
                         f" in {fresh or ws}{' among --only' if args.only else ''}")
    part = ""
    if args.part:
        k, n = map(int, args.part.split("/"))
        addrs = addrs[k::n]
        part = f"_part{k}of{n}"
    name = wsname(ws)
    mws = out / "mirror" / name
    import harness_link  # noqa: E402
    link, guard = (harness_link.Linker(), harness_link.Guard()) if args.link_harness else (None, None)
    tm = time.time()
    mirror(ws, mws, addrs, fresh, json.loads(pathlib.Path(args.facts).read_text(encoding="utf-8")) if args.facts else None,
           link, guard)
    guard is None or guard.sample()
    print(f"dp_judge mirror: {time.time() - tm:.1f}s{f', {link.linked} files linked' if link else ''}", flush=True)
    os.environ["DECOMP_PROJECT"] = str(mws)
    sys.path.insert(0, str(DP))
    from core import check, paths, verdict_memo  # noqa: E402
    if args.native:
        sys.path.insert(0, str(DP / "port" / "tools"))
        import nativiser  # noqa: E402  (judge_fingerprint)
    memo = verdict_memo.RawPass(pathlib.Path(args.memo).resolve()) if args.memo else None
    cfg = paths.config()
    from core import run_consts  # the caches first: TxKeep below takes the judge stamp, which hashes them
    run_consts.fresh(warm_runtime, check, cfg)
    opts = {k: getattr(args, k) for k in ("discover", "simplify", "nocomments", "sp_input", "compact")}
    if not (args.baseline or args.native):
        tx_setup(DP, opts)
    kind = "baseline" if args.baseline else "native" if args.native else "discovered" if args.discover else "translated"
    kind += "_sp" if args.sp_input else ""
    kind += "_compact" if args.compact else ""
    kind += "_fresh" if fresh is not None else ""
    kind += ("_" + args.cl_opt.strip("/-").lower()) if args.cl_opt else ""
    kind += "_cv" if args.caller_visible else ""
    wd = out / kind / name
    wd.mkdir(parents=True, exist_ok=True)
    pre = None  # --translate-procs: {addr: (seconds, why or None)}, wd/ADDR.c written
    keep = (TxKeep(pathlib.Path(args.memo).resolve(), opts, __file__)
            if args.memo and args.keep_translation and not (args.baseline or args.native) else None)
    kept = set()  # --keep-translation: the functions whose wd/ADDR.c is reused untranslated
    kp = pathlib.Path(args.keep_pass) if args.keep_pass else None
    want = set(addrs)
    prior = {r["addr"]: r for r in (json.loads(kp.read_text(encoding="utf-8")) if kp and kp.is_file() else [])
             if r.get("addr") in want}  # --keep-pass, read before this run writes
    kept_pass = {a: r for a, r in prior.items() if r.get("verdict") == "PASS" and r.get("sha256")}
    kept_fail = {a: r for a, r in prior.items() if r.get("verdict") == "FAIL" and r.get("sha256") and r.get("key")}

    def one(a):
        if not (paths.HARNESS / a / "meta.json").exists():
            return {"addr": a, "verdict": "NOHARNESS"}      # matched, but the workspace has no harness for it
        t0, tt = time.time(), None
        if args.baseline:
            wf = ws / "matched" / f"{a}.c"
        elif args.native:
            nf = pathlib.Path(args.native) / f"{a}.c"
            if not nf.is_file():
                return {"addr": a, "verdict": "NOTRANSLATE", "why": f"no {nf}"}
            wf = native_copy(nf, wd / f"{a}.c")
        else:
            wf = wd / f"{a}.c"
            if pre is not None and a in pre:  # translated in a worker (tx_procs)
                tt, why = pre[a]
            elif a in kept:
                tt, why = 0.0, None
            else:
                tt, src, why = tx_one(a)
                if why is None:
                    wf.write_text(src, encoding="utf-8", newline="\r\n")  # CRLF on every OS: the row's sha256 is the text a Windows port compares
                    keep is None or keep.record([a], wd)
            if why is not None:
                return {"addr": a, "verdict": why[0], "why": why[1]}
            t0 = time.time() - tt  # judge_s below counts from the end of the translation, as without workers
        tt = time.time() - t0 if tt is None else tt
        sha = hashlib.sha256(wf.read_bytes()).hexdigest()
        if kept_pass.get(a, {}).get("sha256") == sha:
            return dict(kept_pass[a], kept=True)
        key = memo.key_of(a, wf) if memo else None
        if key is not None and kept_fail.get(a, {}).get("sha256") == sha and kept_fail[a]["key"] == key:
            return dict(kept_fail[a], kept=True)
        total = memo.passed(a, key) if memo else None
        if total is not None:
            return {"addr": a, "verdict": "PASS", "stage": "memo", "failing": 0, "total": total, "memo": True,
                    "sha256": sha, "translate_s": round(tt, 3), "judge_s": 0.0}
        bd = out / "build" / kind / name / a
        tc = time.time()  # judge_s: this function's whole check, from where --fn-timeout starts (paths.fn_limit)
        paths.fn_limit(args.fn_timeout)
        try:
            res = check.run_check(cfg, a, wf, build_dir=bd, opt=args.cl_opt or None,
                                  caller_visible=args.caller_visible, trusted=True)
        except Exception as e:  # noqa: BLE001
            res = {"verdict": "ERROR", "why": repr(e)[:300]}
            if isinstance(e, FileNotFoundError) and not (paths.HARNESS / a / "vectors.txt").is_file():
                res = novectors(paths.HARNESS / a)  # linted and built: run_check reads the vectors only after the build
        finally:
            late = paths.fn_expired()  # a run_bounded of this function was cut (its tree killed), or the function ran past it
            paths.fn_limit(0)
            shutil.rmtree(bd, ignore_errors=True)
        js = round(time.time() - tc, 1)
        if late:  # a function finishing inside the limit is never touched; past it, its row is TIMEOUT and nothing else
            return {"addr": a, "sha256": sha, "verdict": "TIMEOUT", "fn_timeout_s": args.fn_timeout,
                    "why": f"TIMEOUT: the function ran past its {args.fn_timeout:g} s limit (--fn-timeout)",
                    "translate_s": round(tt, 3), "judge_s": js}
        if res["verdict"] == "NOVECTORS":
            return {"addr": a, "sha256": sha, **res, "translate_s": round(tt, 3), "judge_s": js}
        if res["verdict"] == "ERROR" and "stage" not in res:
            return {"addr": a, "verdict": "ERROR", "why": res["why"], "judge_s": js}
        d = res.get("first_diffs") or []
        if memo and res["verdict"] == "PASS":
            memo.record(a, key, res["total"])
        ev = {}
        if args.native:
            ev = native_evidence(res, args.cl_opt, args.caller_visible,
                                 nativiser.judge_fingerprint(paths.HARNESS / a, paths.RUNTIME))
        return {"addr": a, "sha256": sha, "key": key, "verdict": res["verdict"], "stage": res["stage"], "failing": res["failing"],
                **ev, "total": res["total"], "lint": res.get("lint", [])[:3], "build": res.get("build", [])[:4],
                "run_error": res.get("run_error"), "diff": d[0]["diffs"][:4] if d else [],
                "junk_ram": res.get("junk_ram"),  # the junk pass: judged, skipped, not_run (core/junk_fit), seconds
                "translate_s": round(tt, 3), "judge_s": js}

    t0 = time.time()
    rows = []
    matched = {p.stem for p in (ws / "matched").glob("*.c")}
    results_file = out / f"results_{kind}_{name}{'_all' if args.all else ''}{part}.json"

    def save(rs):
        if len(rs) < len(addrs) and prior:  # a checkpoint: --keep-pass rows stand for the functions not done yet
            rs = list({**prior, **{r["addr"]: r for r in rs}}.values())
        rs = sorted(rs, key=lambda r: r["addr"])
        for r in rs:
            r["agent_matched"] = r["addr"] in matched
        tmp = results_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(rs, indent=1), encoding="utf-8")
        os.replace(tmp, results_file)

    if keep is not None:
        tk = time.time()
        kept = {a for a in addrs if (paths.HARNESS / a / "meta.json").exists() and keep.reuse(a, wd)}
        print(f"dp_judge --keep-translation: {len(kept)} kept untranslated, {keep.check(wd)} of them translated again "
              f"and equal, {time.time() - tk:.1f}s", flush=True)
    if args.translate_procs and not (args.baseline or args.native):
        tp = time.time()
        todo = [a for a in addrs if (paths.HARNESS / a / "meta.json").exists() and a not in kept]
        pre = tx_procs(todo, args.jobs, DP, opts, wd)
        keep is None or keep.record([a for a, (_, w) in pre.items() if w is None], wd)
        print(f"dp_judge --translate-procs: {len(pre)} translated in {args.jobs} processes, {time.time() - tp:.1f}s",
              flush=True)
    from core import judge_selfcheck  # a deliberately wrong function first: a PASS stops the run
    judge_selfcheck.before_run(one, addrs, check)
    with cf.ThreadPoolExecutor(args.jobs) as ex:
        gather([ex.submit(one, x) for x in addrs], rows, save)
    rows.sort(key=lambda r: r["addr"])
    save(rows)
    assert len(rows) == len(addrs), f"dp_judge: {len(addrs) - len(rows)} functions asked have no row"
    if guard is not None:
        print("dp_judge --link-harness: %d source folders and %d sampled files unchanged" % guard.check(), flush=True)
    from collections import Counter
    c = Counter(r["verdict"] for r in rows)
    print(f"{name} {kind}: {len(rows)} functions {dict(c)}  {time.time() - t0:.0f}s")
    for r in rows:
        if r["verdict"] != "PASS":
            print(" ", r["addr"], "agent-matched" if r["agent_matched"] else "agent-unmatched", r["verdict"], r.get("stage", ""), r.get("why", ""), r.get("lint") or "",
                  r.get("build") or "", r.get("run_error") or "", r.get("diff") or "")


if __name__ == "__main__":
    main()
