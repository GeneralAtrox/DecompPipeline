"""`nativiser judge` (docs/NATIVISER.md, "The judge built in"): one command judges what the nativiser needs judged.

For a game it takes the hot set: a report's report.json (the functions holding 80% of translated time in each scene,
nativiser_threads.hot_set) or a list. Through the console's judge (JUDGES: one interface over each console's
translator/tools/dp_judge.py) it then:
  1. judges in raw C form every hot function with no current verdict (Dreamcast: no PASS or FAIL row for its file in
     game.json translator_c, tx_port.judged; elsewhere: none in --verdicts). These verdicts are for the report only:
     the port takes raw C from translator_c's own judged rows, so a build with the nativiser off stays today's;
  2. with transforms (game.json "native", or --transforms), makes the nativised copy of each hot judged function where
     it is missing or out of date (nativiser.make_copy), and judges it as built (dp_judge --native at the level natc
     compiles it: strict, then caller-visible for a strict FAIL) wherever its row has no verdict or stale evidence
     (nativiser.why_stale: a changed judge runtime, tc_rt_inline.h or harness is judged again, not left to a build to
     drop). The evidence goes into native/state.json (nativiser.record_rows). A copy that fails is judged again in its
     raw form, byte for byte at /O1, to tell a transform's fault from a raw PASS that today's harness no longer gives;
  3. writes judge.json (native/judge/ in the game's workspace, or --out) and, with --report DIR, a judge section in
     DIR/REPORT.md and DIR/report.json: per hot function PASS, FAIL or cannot judge with the reason, the failures as work
     orders, and the share of the hot set's time the passes cover.
A function that fails in nativised form is never admitted: nativiser.select takes only a PASS with current evidence,
and the build's "native" line names each function not taken, with the judge's reason.

Nearest existing: docs/proofs/2026-11-24-nativiser-m1/job.py ran apply, dp_judge and record by hand, per variant, for
one game; `nativiser record` keeps a results file made elsewhere. This is that chain as one game-agnostic command,
with the staleness check, the raw control and the report section added.
"""
import json
import pathlib
import shutil
import sys
import time

import nativiser as nv
from nativiser_run import NO_VECTORS, RAW_S, TIMEOUTS, no_vectors, run  # noqa: F401 (moved: this file is at the 400-line limit)
import nativiser_setup as ns
from nativiser_setup import nv_funcs  # noqa: F401 (kept name)

DP = nv.DP
MARK, END = "<!-- nativiser judge -->", "<!-- /nativiser judge -->"
STALE_RAW = ("changed since judged (no sha256 match)", "no verdict")  # tx_port.judged: no current raw verdict
SATURN_LACKS = ("its dp_judge translates afresh and has no --native (judge a given file byte for byte), no --cl-opt, "
                "no --caller-visible, and its rows carry no sha256 or judge evidence (level, mode, vectors, "
                "fingerprint); and the Saturn port (gen_saturn) has no nativiser select: its translated C is not "
                "game.json translator_c")
X360_LACKS = ("its dp_judge translates afresh and has no --native, no --cl-opt and no --caller-visible, its rows keep a "
              "16-digit c_sha256 and no judge evidence; and the Xbox 360 port (gen_xbox) has no nativiser select")


class Judge:
    """One console's judge: its dp_judge, how to ask it for raw C and, where it can, for a nativised copy."""

    fn_timeout = 0  # seconds for one function (nativiser judge --fn-timeout); only a judge with `native` has the flag

    def __init__(self, target, raw_extra, native=False, at_file=False, memo=False, lacks=""):
        self.target, self.raw_extra, self.native, self.at_file, self.memo, self.lacks = (
            target, raw_extra, native, at_file, memo, lacks)

    def script(self):
        return DP / "targets" / self.target / "translator" / "tools" / "dp_judge.py"

    def _base(self, ws, out, addrs, jobs):
        lst = out / "funcs.txt"
        lst.write_text("\n".join(addrs) + "\n", encoding="utf-8")
        only = "@" + str(lst) if self.at_file else ",".join(addrs)
        return [sys.executable, "-B", str(self.script()), "--ws", str(ws), "--out", str(out), "--all", "--only", only,
                "--jobs", str(jobs)] + (
            ["--fn-timeout", str(self.fn_timeout)] if self.fn_timeout and self.native else [])

    def raw_cmd(self, ws, out, addrs, jobs, memo=None):
        return self._base(ws, out, addrs, jobs) + self.raw_extra + (["--memo", str(memo)] if memo and self.memo else [])

    def native_cmd(self, ws, out, folder, addrs, jobs, opt, cv):
        if not self.native:
            raise SystemExit(f"nativiser judge: this console's judge cannot judge a nativised copy: {self.lacks}")
        return (self._base(ws, out, addrs, jobs) + ["--native", str(folder)] + (["--cl-opt", "/" + opt] if opt != "O1"
                                                                                else []) + (["--caller-visible"] if cv else []))


JUDGES = {"dreamcast": Judge("dreamcast_sh4", ["--sp-input"], native=True, at_file=True, memo=True),
          "saturn": Judge("saturn_sh2", [], lacks=SATURN_LACKS),
          "xbox360": Judge("xbox360_ppc", ["--tag", "nat"], lacks=X360_LACKS)}


def reason(r):
    """A judge row's reason in one line: what failed, or why it could not be judged."""
    v = r.get("verdict")
    if v == "NOHARNESS":
        return "no harness in the judge workspace (the oracle made no vectors for it)"
    if v == "NOVECTORS":
        return NO_VECTORS
    bits = [r.get("stage") or "", r.get("why") or "", r.get("run_error") or ""]
    bits += [str(x) for x in (r.get("build") or [])[:1]] + [str(x) for x in (r.get("diff") or [])[:1]]
    return "; ".join(b.strip()[:160] for b in bits if b and str(b).strip()) or (v or "no row")


def status(verdict, why):
    v = (verdict or "").upper()
    return ("PASS", "") if v == "PASS" else ("FAIL", why) if v == "FAIL" else ("CANNOT", f"{v or 'not judged'}: {why}")


def hot_from_report(d):
    """[(addr, ms per tick)] of report.json's hot sets over its scenes (a function's largest ms), heaviest first."""
    import nativiser_threads as nt  # noqa: E402
    ms = {}
    for sc in json.loads((pathlib.Path(d) / "report.json").read_text(encoding="utf-8"))["scenes"].values():
        funcs = sc.get("summed_functions") or sc.get("functions") or []
        hot = (sc.get("hot_set") or nt.hot_set(funcs, None))["functions"]
        by = {f["addr"]: f["self_ms"] for f in funcs}
        for a in hot:
            ms[a] = max(ms.get(a, 0.0), by.get(a, 0.0))
    return sorted(ms.items(), key=lambda x: -x[1])


def sync_harness(ws, decomp, a):
    """The judge's harness of a into the game's workspace, where it differs: the build's fingerprint (select) reads the
    game's harness/a and must see the vectors the judge saw. True when it copied."""
    s, d = pathlib.Path(ws) / "harness" / a, pathlib.Path(decomp) / "harness" / a
    if not s.is_dir() or s.resolve() == d.resolve() or nv.judge_fingerprint(s) == nv.judge_fingerprint(d):
        return False
    shutil.rmtree(d, ignore_errors=True)
    shutil.copytree(s, d)
    return True


def judge(a):
    J = JUDGES[a.console]
    J.fn_timeout = a.fn_timeout
    hot = hot_from_report(a.report) if a.report else [(x, None) for x in nv_funcs(a.funcs)]
    addrs = [x for x, _ in hot]
    cfg = decomp = tx_dir = None
    ok, why, want = {}, {}, []
    if a.game:
        sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
        import game_config  # noqa: E402
        import tx_port  # noqa: E402
        cfg = game_config.load(game_config.find_game(a.game))
        decomp, tx_dir = nv.game_paths(a.game)
        ok, why = tx_port.judged(tx_dir, ns.hash_only(addrs))
        want = sorted(t for t in (a.transforms.split(",") if a.transforms is not None else cfg.get("native") or ()) if t)
    elif not (a.ws and a.out):
        raise SystemExit("nativiser judge: without --game, give --ws (the judge workspace) and --out")
    ws = pathlib.Path(a.ws or decomp).resolve()
    ns.preflight(ws, len(addrs))
    out = pathlib.Path(a.out or pathlib.Path(decomp) / "native" / "judge").resolve()
    out.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    print(f"nativiser judge ({a.console}): {len(addrs)} hot functions, transforms {want or 'none'}, judge workspace {ws}")
    raw = {}  # addr: (verdict, why, from)
    if tx_dir is not None:
        for x in addrs:
            if x in ok:
                raw[x] = ("PASS", "", "translator_c")
            elif x in why and why[x] not in STALE_RAW:
                raw[x] = (why[x], "translator_c's judged row", "translator_c")
    elif a.verdicts:
        import perf_split  # noqa: E402
        vd = perf_split.load_verdicts(a.verdicts) or {}
        raw.update({x: (str(vd[int(x, 16)]).upper(), "the verdict file", "verdicts") for x in addrs if int(x, 16) in vd})
    need = [x for x in addrs if x not in raw]
    if need:
        memo = pathlib.Path(decomp) / "native" / "raw_memo.jsonl" if decomp else None
        rows, _, _ = run(lambda o: J.raw_cmd(ws, o, need, a.jobs, memo), out / "raw", a.timeout, f"raw C ({len(need)})", need)
        got = {r["addr"]: r for r in rows}
        for x in need:
            r = got.get(x, {"verdict": "ERROR", "why": TIMEOUTS.get(x) or f"the judge returned no row (log {out / 'raw' / 'out.log'})"})
            RAW_S[x] = r.get("judge_s")
            raw[x] = (r["verdict"], reason(r), "judged now (the translator's C of today; the port does not take it)")
    nat, counts = {}, {}
    if want and decomp is not None:
        nat, counts = judge_native(a, J, cfg, decomp, ws, out, [x for x in addrs if x in ok], ok, want, raw)
    res = summarise(a, hot, raw, nat, want, counts, ws, time.time() - t0)
    (out / "judge.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
    if a.report:
        put_section(pathlib.Path(a.report), res)
    n = {k: sum(1 for f in res["functions"] if f["status"] == k) for k in ("PASS", "FAIL", "CANNOT")}
    print(f"status: {n['PASS']} PASS, {n['FAIL']} FAIL, {n['CANNOT']} cannot judge; passes cover {res['covered']}")
    for f in res["functions"]:
        if f["status"] != "PASS":
            print(f"  {f['addr']} {f['status']} ({f['form']}): {f['why'][:150]}")
    print(f"judge.json: {out / 'judge.json'}" + (f"; report section in {pathlib.Path(a.report) / 'REPORT.md'}" if a.report else ""))
    if TIMEOUTS:  # finished rows are kept; the run is not finished: a job registry records it failed
        raise SystemExit(f"nativiser judge: TIMEOUT: {len(TIMEOUTS)} functions ran out of time: {' '.join(sorted(TIMEOUTS))}")
    ns.check(res, TIMEOUTS)


def judge_native(a, J, cfg, decomp, ws, out, addrs, ok, want, raw):
    """Step 2 (module doc). Returns ({addr: {verdict, why, judged}}, counts)."""
    state, game_o2 = nv.load_state(decomp), bool(cfg.get("game_o2"))
    opt = nv.need_opt(want, game_o2)
    made, synced, stale, todo, how = [], 0, {}, [], {}
    for x in addrs:
        row, src = state["functions"].get(x), ok[x]
        copy = pathlib.Path(decomp) / "native" / "gen" / f"{x}.c"
        if (not row or sorted(row.get("transforms", ())) != want or row.get("source_sha") != nv.sha256(src)
                or (pathlib.Path(decomp) / row.get("source", "")).resolve() != src.resolve()
                or not copy.is_file() or nv.sha256(copy) != row.get("sha")):
            state["functions"][x] = row = nv.make_copy(decomp, x, src, want)
            made.append(x)
        synced += sync_harness(ws, decomp, x)
        w = None if row.get("verdict") is None else nv.why_stale(row, want, game_o2,
                                                                nv.judge_fingerprint(pathlib.Path(decomp) / "harness" / x))
        if w and row.get("verdict") != "PASS" and "ran no vectors" in w:
            w = None  # a failure before any vector (lint, build) is that failure still: not judged again for it
        if row.get("verdict") is None or w:
            if w:
                stale[x] = w
                row.pop("judges", None)
                row.pop("judged_sha", None)
                row["verdict"] = None
            todo.append(x)
            how[x] = "judged now" + (f" (stale: {w})" if w else "")
        else:
            how[x] = "kept (current evidence)"
    nv.save_state(decomp, state)
    print(f"native: {len(made)} copies made, {synced} harness folders brought from the judge workspace, "
          f"{len(addrs) - len(todo)} kept with current evidence, {len(stale)} stale, {len(todo)} to judge at /{opt}")
    last = {}
    gen = pathlib.Path(decomp) / "native" / "gen"
    if todo:
        rows, name, _ = run(lambda o: J.native_cmd(ws, o, gen, todo, a.jobs, opt, False), out / "strict", a.timeout,
                            f"nativised, strict ({len(todo)})", todo)
        print("  record strict:", nv.record_rows(state, rows, "strict", name))
        last.update({r["addr"]: r for r in rows})
        fails = [r["addr"] for r in rows if r["verdict"] == "FAIL"]
        if fails and not a.no_caller_visible:
            rows, name, _ = run(lambda o: J.native_cmd(ws, o, gen, fails, a.jobs, opt, True), out / "caller_visible",
                                a.timeout, f"nativised, caller-visible ({len(fails)})", fails)
            print("  record caller-visible:", nv.record_rows(state, rows, "caller_visible", name))
            last.update({r["addr"]: r for r in rows})
        nv.save_state(decomp, state)
    fns = state["functions"]
    bad = [x for x in addrs if fns[x].get("verdict") == "FAIL" and (x in last or (fns[x].get("raw_control") or {}).get(
        "source_sha") != fns[x].get("source_sha"))]
    for d in sorted({ok[x].parent for x in bad}):  # the raw control: the judged raw file itself, /O1, the same harness
        sub = [x for x in bad if ok[x].parent == d]
        rows, _, _ = run(lambda o: J.native_cmd(ws, o, d, sub, a.jobs, "O1", False), out / "raw_control", a.timeout,
                         f"raw control at /O1 ({len(sub)})", sub)
        for r in rows:  # kept in the row for its source: a later run that keeps the FAIL keeps what the control found
            fns[r["addr"]]["raw_control"] = {"verdict": r["verdict"], "why": reason(r),
                                             "source_sha": fns[r["addr"]].get("source_sha")}
    fresh = [x for x in addrs if fns[x].get("verdict") == "FAIL" and (fns[x].get("raw_control") or {}).get(
        "verdict") == "FAIL" and "fresh" not in fns[x]["raw_control"]]
    if fresh:  # today's translator on today's harness: regenerate the row, or a translator fault (or a rewrite)
        rows, _, _ = run(lambda o: J.raw_cmd(ws, o, fresh, a.jobs), out / "raw_fresh", a.timeout,
                         f"raw C translated afresh ({len(fresh)})", fresh)
        got = {r["addr"]: r for r in rows}
        for x in fresh:
            r = got.get(x, {"verdict": "ERROR", "why": "the judge returned no row"})
            fns[x]["raw_control"]["fresh"] = {"verdict": r["verdict"], "why": reason(r)}
    nv.save_state(decomp, state)
    for x in addrs:
        rc = fns[x].get("raw_control") or {}
        if fns[x].get("verdict") == "FAIL" and rc.get("verdict") == "FAIL":
            fr = rc.get("fresh") or {}
            then = ("translated afresh today: PASS: regenerate its translator_c row" if fr.get("verdict") == "PASS" else
                    f"translated afresh today: {fr.get('verdict')} ({fr.get('why')})" if fr else "not translated afresh")
            raw[x] = (rc["verdict"], "raw control FAIL (the judged raw file, byte for byte at /O1, the same harness): "
                      f"translator_c's PASS is stale; {then}. First difference: {rc['why']}", "raw control")
    nat = {}
    for x in addrs:
        row = state["functions"][x]
        j = row.get("judges") or {}
        w = next((e.get("why") for e in j.values() if e.get("verdict") != "PASS" and e.get("why")), "")
        nat[x] = {"verdict": row.get("verdict"), "why": reason(last[x]) if x in last else (TIMEOUTS.get(x) or w), "judged": how[x],
                  "modes": {m: e.get("verdict") for m, e in j.items()},
                  "judge_s": {m: e["judge_s"] for m, e in j.items() if e.get("judge_s") is not None}}  # kept rows keep theirs
    return nat, {"made": len(made), "harness_synced": synced, "kept": len(addrs) - len(todo), "stale": len(stale),
                 "judged": len(todo), "opt": "/" + opt}


def summarise(a, hot, raw, nat, want, counts, ws, secs):
    fs = []
    for x, ms in hot:
        rv, rwhy, rfrom = raw.get(x, ("ERROR", "no raw verdict", ""))
        f = {"addr": x, "ms": ms, "raw": {"verdict": rv, "why": rwhy, "from": rfrom, "judge_s": RAW_S.get(x)}}
        if x in nat:
            f["native"] = nat[x]
            f["status"], f["why"] = status(nat[x]["verdict"], nat[x]["why"])
            f["form"] = "nativised"
            if f["status"] == "FAIL" and rv != "PASS":
                f["why"] = f"raw: {rwhy} | nativised: {f['why']}"
        else:
            f["status"], f["why"] = status(rv, rwhy)
            f["form"] = "raw C" + (" (not nativised: no judged raw C)" if want else "")
        fs.append(f)
    tot = sum(f["ms"] or 0 for f in fs)
    got = sum(f["ms"] or 0 for f in fs if f["status"] == "PASS")
    npass = sum(f["status"] == "PASS" for f in fs)
    covered = (f"{got:.2f} of {tot:.2f} ms per tick ({100 * got / tot:.0f}%) of the hot set" if tot else
               f"{npass} of {len(fs)} functions (no report: no ms)")
    return {"when": time.strftime("%Y-%m-%d %H:%M"), "console": a.console, "transforms": want, "judge_ws": str(ws),
            "hot_from": "report " + str(a.report) if a.report else "list", "native": counts, "seconds": round(secs),
            "covered": covered, "functions": fs}


def section(res, orders=False):
    """The judge section of REPORT.md from judge.json."""
    c = res.get("native") or {}
    md = [MARK, "## Judge (nativiser judge)", "",
          f"Judged {res['when']} on {res['console']}'s judge, workspace `{res['judge_ws']}`; hot set from {res['hot_from']}; "
          f"transforms {', '.join(res['transforms']) or 'none'}"
          + (f"; nativised copies at {c.get('opt')}: {c.get('made')} made, {c.get('kept')} kept with current evidence, "
             f"{c.get('stale')} judged again for stale evidence, {c.get('judged')} judged" if c else "") + ".", "",
          f"**Passes cover {res['covered']}.** Only a nativised PASS with current evidence reaches a build; a build pass "
          "that rewrites a function (sq_fast, tx_edits, move_tables) still keeps it out, and the build's native line says so.", "",
          "| function | ms per tick | raw C | nativised | status | reason |", "|---|---|---|---|---|---|"]
    for f in res["functions"]:
        n, ms = f.get("native"), "-" if f["ms"] is None else f"{f['ms']:.2f}"
        md.append(f"| {f['addr']} | {ms} | {f['raw']['verdict']} | "
                  f"{(n['verdict'] or 'not judged') + ' (' + n['judged'] + ')' if n else '-'} | {f['status']} | "
                  f"{f['why'].replace('|', '/')[:320] or '-'} |")
    md += ["", "### Judge work orders" if orders else "### Judge: translator matters", ""]
    k = 0
    for f in res["functions"]:
        if f["status"] != "FAIL":
            continue
        k += 1
        nat_fail = f["form"] == "nativised" and f["raw"]["verdict"] == "PASS"
        regen = "regenerate its translator_c row" in f["raw"]["why"]
        fix = ("the transform changes what the function's callers see: fix the transform (game-agnostic, nativiser.py) "
               "or judge it caller-visible if only its own stack differs" if nat_fail else
               "raw C is stale: regenerate the function's translator_c row through today's translator (it passes on "
               "this harness), then judge the new copy" if regen else
               "raw C fails: a translator fix (the judge's first difference names the fact) or a native rewrite of the "
               "function, judged on its vectors" if orders else
               "raw C fails: a translator fix (the judge's first difference names the fact); until then it stays raw C, "
               "listed under Top priority for performance (left alone)")
        md.append(f"- {'WO-' if orders else ''}J{k}: {f['addr']}" + (f", {f['ms']:.2f} ms per tick" if f["ms"] else "") +
                  f", {f['form']} FAIL: {f['why'][:300]}. Not admitted. Fix: {fix}.")
    md += ["None: no hot function fails."] if not k else []
    return "\n".join(md + ["", END, ""])


def put_section(d, res):
    """The judge section into DIR/REPORT.md (replacing an earlier one) and judge.json into DIR/report.json."""
    p = d / "REPORT.md"
    md = p.read_text(encoding="utf-8") if p.is_file() else ""
    if MARK in md and END in md:
        md = md[:md.index(MARK)] + md[md.index(END) + len(END):].lstrip("\n")
    p.write_text(md.rstrip("\n") + "\n\n" + section(res), encoding="utf-8")
    rj = d / "report.json"
    if rj.is_file():
        data = json.loads(rj.read_text(encoding="utf-8"))
        data["judge"] = res
        rj.write_text(json.dumps(data, indent=1, default=str), encoding="utf-8")


def add_parser(sub):
    j = sub.add_parser("judge", help="judge the hot set: raw C without a verdict, nativised copies as built")
    j.add_argument("--game", help="the port folder (game.json): its translator_c, native list and workspace")
    j.add_argument("--ws", help="the judge workspace (harness with vectors); default the game's decomp")
    j.add_argument("--console", default="dreamcast", choices=sorted(JUDGES))
    j.add_argument("--report", help="a nativiser report folder: its hot set, and the judge section written into it")
    j.add_argument("--funcs", help="a,b|@FILE: the hot set as a list, without a report")
    j.add_argument("--transforms", help="in place of game.json native (empty: raw C only)")
    j.add_argument("--verdicts", help="without --game: a translator verdict file (perf_split.load_verdicts)")
    j.add_argument("--out", help="where the judge runs and judge.json go (default native/judge in the workspace)")
    j.add_argument("--jobs", type=int, default=6)
    j.add_argument("--timeout", type=int, default=2400, help="seconds for each judge run")
    j.add_argument("--fn-timeout", type=float, default=600, help="seconds of wall time for each function in each judge "
                   "pass (strict, caller-visible, raw control); past it its row is TIMEOUT and the run exits non-zero "
                   "(0: no per-function limit). Dreamcast's judge only")
    j.add_argument("--no-caller-visible", action="store_true", help="no caller-visible judge for a strict FAIL")
