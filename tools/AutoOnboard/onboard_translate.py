"""tools/AutoOnboard/autoonboard.py's translate stage (moved out of onboard_estimate.py, which keeps the estimate): the translator's first pass
over the scope, one program workspace after another when a Dreamcast game has several (onboard_dc_multi).

Translate: tools/wave.py run --game WS --stop-after translate --tx-chunk N --fn-seconds FN_S under tools/jobreg.py and
tools/bounded.py, each run under the 50-minute wait (or autoonboard.py --seconds) and resumed by the next: wave_game prepares
and translates one chunk at a time and records each function as it ends (wave_game.recorded), so a run cut off mid-chunk
keeps what it finished. One function's prepare is killed after FN_S s and recorded as a timeout, not tried again at that
limit; N, sized from the estimate so a chunk ends within TX_FILL of one run, is only tuning. A resumed run tells jobreg
how far the pass is (--changed): the same command, but its inputs have moved on; a run that recorded nothing refuses
the next identical one. No harness_reuse
needed (recording refuses a stale harness; the agent step, which needs it, is not run). A run that does not finish the
pass writes a partial GAPS.md (onboard_gaps) and stops with how much is done; the next run goes on.

Several programs (a game with workspaces decomp, decomp-MAIN, ...; onboard_dc_multi.programs, largest first): the same pass runs on
each in that order inside the stage's one time bound (a program already finished takes seconds: wave_game skips its done steps),
the stage stops partial at the program that did not finish and the next run starts there, at the function it stopped on (each
workspace keeps its own state/wave_game.json). The verdict's numbers are the game's totals with one row per program
("programs"). One program: exactly the pass above, same paths and numbers. DP_ONBOARD_SAMPLE=N limits each program's scope to N
functions spread over it (wave_game --only), for a short proof; unset, the whole scope.

Nearest existing: onboard_estimate.py (Estimate) - the stage this was part of; it translates a sample, never the scope.
"""
import json
import os
import pathlib
import re
import time

import onboard_dc_multi as M
import onboard_stages as S
from onboard_estimate import SLOTS  # a measured pace with no estimate file

TX_BOUND_S, TX_CHUNK, TX_FILL = 2700, 100, 0.66  # a run under the 50-minute wait; default chunk; a chunk's share of a run
# The bound: what --seconds leaves after the stages before it (T0: the stage table imports this first) and TAIL_S of wrap-up (Dynamite Cop,
# laptop2, 2026-12-07: 196 s after a 2,700 s slice left 3.5 s of the 2,900 s press wrapper; the next slice was killed with no verdict).
T0, TAIL_S = time.time(), 480
REUSE_NEXT = ("Before the agent step (tools/wave.py run --game WS, no --stop-after) a person decides harness_reuse: no "
              "check proves a workspace's harnesses reusable (the oracle stamp does not cover the Ghidra project's own "
              "state; AGENTS.md, harness_reuse, on only in the gamecube_ppc target.json). This pass needed no key: "
              "recording refuses a stale harness")


# Two prepare limits (prepare_list --kill-s), one function each. Saturn Bomberman's first chunk, 2026-11-16: 117 functions in
# 40 min, 11 timeouts (8.5% of rows) at 300 s, about 70% of the chunk's time. So every function gets FN_S first; the ones
# killed there get one try at FN_LATE_S once nothing unrecorded is left (wave_game --fn-seconds-late); a kill at FN_LATE_S
# is final. The sample's prepares took about 8 s. jobreg keys the command text, so 60 and 300 are two different jobs.
FN_S, FN_LATE_S = 60, 300
PACE_N, PACE_MIN = 40, 10  # the latest prepares that set the measured pace; fewer than this and it is not used
# The bound follows progress (tools/bounded.py --follow): past the run's bound a pass that still records rows goes on; one that
# recorded no row for STALL_S is stopped, and nothing else of ours stops it (the user's pause or stop does). STALL_S is the
# longest one function may take: core/kill_limit's WALL_X limits of the late prepare limit, plus a judge's build. Linux server,
# 2026-12-06: with four games on one machine every pass ended at its 45-minute wall limit, all together, mid-chunk; after that
# Hydro Thunder's first pass was cut at the cap of 3 bounds (8,100 s) while still recording rows.
STALL_S = 3 * FN_LATE_S + 120
# The pass follows its rows past its bound only where the press's own wrapper follows them too (gm_srvjob's server press, gm_runner
# GM_FOLLOW), which sets FOLLOWED_ENV=1. Under a hard wrapper (the --host press: bounded.py at --seconds, 2,900 s) the stage keeps its
# bound, and wave_game's late pass a deadline END_S before it. PenPen on laptop2, 2026-12-07: a followed pass outlived that wrapper.
FOLLOWED_ENV, END_S = "DP_PASS_FOLLOWED", 240  # END_S: the judge's drain and the summary after the last late prepare
ROWS = ("wave_game_prepare.tsv", "wave_game_translate.tsv")  # what a pass records as it goes (state/)


def measured_per(ws, slots=None):
    """Seconds per function on this box, from the latest PACE_N prepares in state/prepare_timing.jsonl (each record's
    phases.total, failures included: a prepare that hangs to its own timeout costs its slot that long), over the
    slots. None with fewer than PACE_MIN records. Saturn Bomberman, 2026-11-15: the estimate's sample gave about 8 s
    a function, but four functions (06006372, KRNL's endless main loop, among them) each ran about 900 s and failed, so
    a chunk of 219 did not end in 2700 s."""
    try:
        rows = [json.loads(ln) for ln in (ws / "state" / "prepare_timing.jsonl").read_text(
            encoding="utf-8").splitlines() if ln.strip()]
    except (OSError, ValueError):
        return None
    tot = [r["phases"]["total"] for r in rows[-PACE_N:] if isinstance(r.get("phases", {}).get("total"), (int, float))]
    if len(tot) < PACE_MIN:
        return None
    return sum(tot) / len(tot) / (slots or SLOTS)


def chunk_size(ctx, bound):
    """Functions per chunk: TX_FILL of one bound run at the slower of the estimate's projected seconds per function
    (prepare and translate, on its slots and jobs) and the pace this workspace's latest prepares measured
    (measured_per), else TX_CHUNK."""
    per = []
    try:
        est = json.loads((ctx.project / S.STATE_DIR / f"estimate_detail{getattr(ctx, 'tag', '')}.json").read_text(
            encoding="utf-8"))
        per.append(est["projection"]["hours"][0] * 3600 / est["scope"])
    except (OSError, ValueError, KeyError, ZeroDivisionError, TypeError, IndexError):
        est = {}
    m = measured_per(S.ws_of(ctx), est.get("slots") if isinstance(est, dict) else None)
    if m:
        per.append(m)
    per = max(per, default=0)
    return max(10, min(1000, int(TX_FILL * bound / per))) if per > 0 else TX_CHUNK


STUB_ADDR = re.compile(r"^STUB #\d+ ([0-9a-f]{8})", re.M)  # port/runtime/port_stub.c (onboard_dc_boot.STUB_LINE)


def boot_path(project, ws):
    """The functions the boot reaches as far as is known, entry first: port/game.json's entry, what it calls by the
    prepared packets' callee records (packets/ADDR/meta.json "callees"), transitively, and what the last boot run
    called with no C (STUB lines in its port.log). Empty until the boot stage has chosen an entry. The translate stage
    puts these ahead of the rest (wave_game --first): PenPen, 2026-11-24, booted to the entry's first callee, 8c0100d8,
    whose 60 s prepare timeout waited for its 300 s try behind the other 1,945 functions."""
    try:
        entry = (json.loads((project / "port" / "game.json").read_text(encoding="utf-8")).get("entry") or {}).get("addr")
    except (OSError, ValueError, AttributeError):
        entry = None
    if not entry:
        return []
    out, todo = [], [str(entry).lower()]
    try:
        log = __import__("onboard_dc_bootsplit").settled_log(project)  # DP_BOOT_SPLIT: the whole run, never a part
        todo += STUB_ADDR.findall(log.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        pass
    seen = set()
    while todo:
        a = todo.pop(0)
        if a in seen:
            continue
        seen.add(a)
        out.append(a)
        try:
            meta = json.loads((ws / "packets" / a / "meta.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        todo += [str(c.get("addr", "")).lower() for c in meta.get("callees") or [] if c.get("addr")]
    return [out[0]] + sorted(out[1:])


def stale_ghidra_locks(ws):
    """Removes the Ghidra project locks a time-bound stop leaves: bounded.py has killed the whole tree, so no Ghidra
    owns them (Skies, 2026-11-15: ghidra_slots/slot1/geae8p.lock stayed after the stopped run). Returns the paths."""
    try:
        cfg = json.loads((ws / "project.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cfg = {}
    gdir = pathlib.Path(cfg.get("ghidra_dir") or ws)
    gone = []
    for q in (*gdir.glob("ghidra_slots/*/*.lock*"), *gdir.glob("ghidra/*.lock*")):
        # a lock the killed tree's last process still holds for a moment (Saturn Bomberman, 2026-11-16: WinError 32 on
        # slot1's .lock~ ended the stage with no verdict, after it had recorded its rows): a few tries, then left for the
        # next run, which clears it before it starts
        for _ in range(5):
            try:
                if q.is_file():
                    q.unlink()
                    gone.append(q)
                break
            except PermissionError:
                time.sleep(2)
            except FileNotFoundError:
                break
    return gone


MIN_RUN_S = 300  # a program's run is never given less than this; with less left in the stage's bound the stage stops there
SAMPLE_ENV = "DP_ONBOARD_SAMPLE"  # N: translate N functions of each program's scope (spread over it), for a short proof
ADD = ("scope", "rows recorded", "recorded this run", "set aside this run", "set aside", "minutes", "no harness",
       "prepare timeouts", f"timeouts at {FN_S} s", f"timeouts at {FN_LATE_S} s", "left")


def progress(ws, fin=FN_LATE_S):
    """(recorded, scope size) of a workspace's translate pass from its own state; (0, 0) before its scope step ran.
    Recorded: final, so a prepare killed under fin (the late limit) still waiting for its late try is not."""
    import wave_game
    f = ws / "state" / "wave_game.json"
    st = json.loads(f.read_text(encoding="utf-8")) if f.is_file() else {}
    sc = set(st.get("scope") or [])
    return len(wave_game.recorded(ws, st, fin) & sc), len(sc)


def only_args(ctx, ws):
    """['--only', '@LIST'] when DP_ONBOARD_SAMPLE=N: the list is N functions spread over the program's scope, written once
    (.work/onboard/translate_only<tag>.txt) so a resumed run takes the same N; else []."""
    n = int(os.environ.get(SAMPLE_ENV) or 0)
    if n <= 0:
        return []
    lst = ctx.project / S.STATE_DIR / f"translate_only{getattr(ctx, 'tag', '')}.txt"
    if not lst.is_file():
        import onboard_estimate as EST
        sc = sorted(EST.scope(ctx, ws))
        lst.parent.mkdir(parents=True, exist_ok=True)
        lst.write_text("".join(a + "\n" for a in sc[::max(1, len(sc) // n)][:n]), encoding="utf-8", newline="\n")
    return ["--only", f"@{lst}"]


def table(progs, this):
    """One row per program: where it stands (finished, partial, not started), recorded of scope, and this run's numbers."""
    rows = []
    for p in progs:
        done, total = progress(p.ws)
        got = this.get(p.tag)
        state = "not started" if not total else "finished" if got and not got.get("left") else (
            "finished" if done >= total else "partial")
        rows.append({"program": p.path, "workspace": p.ws.name, "state": state, "recorded": done, "scope": total,
                     **({k: v for k, v in got.items() if k != "hours"} if got else {})})
    return rows


def totals(rows):
    """The game's numbers from the programs' rows (counts add; pace is recomputed from the sums)."""
    out = {k: sum(r[k] for r in rows if isinstance(r.get(k), (int, float))) for k in ADD if any(k in r for r in rows)}
    out["rows recorded"] = sum(r["recorded"] for r in rows)
    out["scope"] = sum(r["scope"] for r in rows)
    out["left"] = out["scope"] - out["rows recorded"]
    mins = out.get("minutes") or 0
    out["per minute"] = round(out.get("recorded this run", 0) / mins, 2) if mins else 0
    out["programs"], out["programs not started"] = rows, sum(1 for r in rows if r["state"] == "not started")
    return out


def child_said(ws):
    """'; its last child said: LINE' for a wave that ended on a child's exit code: the last line of the newest log in
    state/wave_game_logs (translate_backlog's own stop names the rows or the judge file; the wave's line only said "rc 1")."""
    try:
        f = max((ws / "state" / "wave_game_logs").glob("*.log"), key=lambda p: p.stat().st_mtime)
        said = [ln for ln in f.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()][-1]
    except (OSError, ValueError, IndexError):
        return ""
    return f"; its last child said: {' '.join(said.split())[:600]}"


class Translate(S.Built):
    """The translator's first pass: tools/wave.py run --game WS --stop-after translate --tx-chunk N, bounded, resumed
    by the next run (wave_game's state file and its recorded chunks). Only the summary comes back."""
    tools = ("tools/wave.py", "tools/wave_game.py", "tools/translate_backlog.py", "tools/prepare_list.py",
             "tools/jobreg.py", "tools/bounded.py")

    def bound(self, ctx):
        s = getattr(ctx, "seconds", None)  # no --seconds: no wrapper outside, the plain bound
        return max(300, min(TX_BOUND_S, int(s - (time.time() - T0) - TAIL_S))) if s else TX_BOUND_S

    @staticmethod
    def late(ctx):
        """The retry pass limit: autoonboard.py --late-seconds, else FN_LATE_S; 0 runs no retry pass."""
        got = getattr(ctx, "late_seconds", None)
        return FN_LATE_S if got is None else got

    def calls(self, ctx):
        b = self.bound(ctx)
        return [f"tools/jobreg.py run -- tools/bounded.py {b} -- tools/wave.py run --game WS --stop-after translate "
                f"--tx-chunk N --fn-seconds {FN_S} --fn-seconds-late {self.late(ctx)} [--first @boot_path.txt] (N from the "
                f"estimate: {TX_FILL:.0%} of a {b} s run; --first: boot_path(), the entry and what it calls, when the boot "
                "stage has chosen an entry); a Dreamcast game with several programs: this for each program workspace, "
                "largest first (onboard_dc_multi.programs)",
                "read state/wave_game.json, wave_game_summary.json, wave_game_translate.tsv; on a run that does not "
                "finish, onboard_dc_multi.gaps_write (a partial GAPS.md)"]

    def run(self, ctx):
        progs, b = M.programs(ctx.project, ctx.console), self.bound(ctx)
        if len(progs) == 1:
            return self.run_ws(ctx, b)
        t0, this = time.time(), {}
        for i, p in enumerate(progs):
            left = b - (time.time() - t0)
            if i and left < MIN_RUN_S:
                raise self.stopped(progs, this, f"the time of this run is spent before {p.path}: the next run goes on there")
            try:
                got = self.run_ws(M.view(ctx, p), int(max(MIN_RUN_S, min(b, left))))
            except S.StageError as e:
                raise self.stopped(progs, this, f"{p.path} ({p.ws.name}): {e}", e)
            this[p.tag] = got["numbers"]
            this[p.tag]["_message"], this[p.tag]["_paths"], this[p.tag]["_next"] = got["message"], got["paths"], got["next"]
        rows = table(progs, {t: {k: v for k, v in n.items() if not k.startswith("_")} for t, n in this.items()})
        nums = {**{k: v for k, v in this[progs[0].tag].items() if k in ("prepare limit s", "late limit s")}, **totals(rows)}
        nums["hours"] = {}
        for n in this.values():
            for k, v in (n.get("hours") or {}).items():
                nums["hours"][k] = round(nums["hours"].get(k, 0) + v, 3)
        for k in sorted({k for n in this.values() for k, v in n.items() if isinstance(v, int) and k not in nums
                         and not k.startswith("_") and k not in ("sample",)}):
            nums[k] = sum(n.get(k, 0) for n in this.values() if isinstance(n.get(k), int))  # the routes: PASS, FAIL ...
        return {"numbers": nums, "paths": {f"summary {p.ws.name}": this[p.tag]["_paths"]["summary"] for p in progs},
                "message": f"translator pass over {nums['scope']} functions of {len(progs)} programs: " + "; ".join(
                    f"{p.path} ({p.ws.name}): {this[p.tag]['_message'].split(': ', 1)[-1]}" for p in progs),
                "next": this[progs[0].tag]["_next"]}

    def stopped(self, progs, this, why, err=None):
        """The StageError for a stage that stops at a program: partial (the next run resumes there) or the program's own error;
        the numbers are the game's totals so far."""
        nums = totals(table(progs, {t: {k: v for k, v in n.items() if not k.startswith("_")} for t, n in this.items()}))
        if err is not None:
            nums.update({k: v for k, v in err.numbers.items() if k not in nums})
        left = next((r for r in nums["programs"] if r["state"] != "finished"), None)
        return S.StageError(f"translate: stopped at {left['program'] if left else 'the end'}: {why}",
                            err.missing if err else [f"the other {nums['left']} function(s) of the first pass"],
                            err.supply if err else "autoonboard.py again: it resumes at the program it stopped on",
                            status=err.status if err else "partial", numbers=nums)

    def run_ws(self, ctx, b):
        """The first pass over one workspace (S.ws_of(ctx)) in a run of at most b seconds."""
        import onboard_history as H
        import wave_game
        ws = S.ws_of(ctx)
        n = chunk_size(ctx, b)
        f, mark = ws / "state" / "wave_game.json", ws / "state" / "onboard_translate_start.json"
        st0 = json.loads(f.read_text(encoding="utf-8")) if f.is_file() else {}
        sc0 = set(st0.get("scope") or [])
        fin, followed = max(FN_S, self.late(ctx) or 0), os.environ.get(FOLLOWED_ENV) == "1"  # fin: a timeout is final
        before = len(wave_game.recorded(ws, st0, fin) & sc0)
        try:
            m0 = json.loads(mark.read_text(encoding="utf-8"))
            last, last_aside = m0.get("recorded"), m0.get("aside", 0)
        except (OSError, ValueError, AttributeError):
            last, last_aside = None, 0
        aside0 = len(__import__("tx_aside").aside(ws))
        # the same command resumes a pass whose state has moved on since the last start: jobreg's key cannot see that.
        # No progress since the last start: no --changed, and jobreg refuses an identical re-run of a timed-out job;
        # functions newly set aside (a slice that recorded nothing, tools/tx_aside.py) are a change too
        changed = (f"resume: {before} of {len(sc0)} functions recorded (was {last or 0} at the last start), {aside0} set aside"
                   if sc0 and (before > (last or 0) or aside0 > last_aside) else None)  # last None: the first start wrote no mark
        if sc0:
            mark.write_text(json.dumps({"recorded": before, "aside": aside0, "at": S.stamp()}) + "\n", encoding="utf-8")
        first = boot_path(ctx.project, ws) if not getattr(ctx, "tag", "") else []  # the entry is the boot file's
        first += [a for a in __import__("libclass").game_first(ws, ctx.tool) if a not in first]  # config "library_last"
        extra = only_args(ctx, ws)
        if first:
            bp = ctx.project / S.STATE_DIR / "boot_path.txt"
            bp.parent.mkdir(parents=True, exist_ok=True)
            bp.write_text("".join(a + "\n" for a in first), encoding="utf-8", newline="\n")
            extra += ["--first", f"@{bp}"]
        hist = H.history_mark(ws)  # this pass's lines, for the history
        t0 = time.time()
        extra += [] if followed else ["--deadline", max(0, b - END_S)]  # s from wave_game's start: a stable jobreg key
        rc, tail = S.run_tool(ctx, "translate", ["tools/wave.py", "run", "--game", ws, "--stop-after", "translate",
                                                 "--tx-chunk", n, "--fn-seconds", FN_S, "--fn-seconds-late",
                                                 self.late(ctx)] + extra, b,
                              why=f"onboard translate of {ctx.name}: the translator's first pass, no agents",
                              produces=ws / "state" / "wave_game.json", changed=changed,
                              follow=([ws / "state" / r for r in ROWS], STALL_S, 0) if followed else None)
        mins = max((time.time() - t0) / 60, 1e-6)
        H.history_since(ctx.project / S.STATE_DIR, "onboard", ws, hist, mins * 60, f"rc {rc}")
        if rc == 124:
            stale_ghidra_locks(ws)
        st = json.loads(f.read_text(encoding="utf-8")) if f.is_file() else {"steps": {}}
        sc = set(st.get("scope") or [])
        done, total = len(wave_game.recorded(ws, st, fin) & sc), len(sc)
        rows = wave_game.prepare_rows(ws)
        t1 = sum(1 for a, (s, lim, _) in rows.items() if s == "timeout" and lim == FN_S and a in sc)
        t2 = sum(1 for a, (s, lim, _) in rows.items() if s == "timeout" and lim == FN_LATE_S and a in sc)
        this, new_aside = done - (before if sc0 else 0), (0, 0)
        if rc == 124 and this <= 0:  # a slice that recorded nothing: what it had in flight steps aside (tools/tx_aside.py)
            import tx_aside
            new_aside = tx_aside.set_aside(ws, b, tx_aside.jobs_from_log(ws))
            done = len(wave_game.recorded(ws, st, fin) & sc)  # a function stuck again in its last try is final now
            this = done - (before if sc0 else 0)
        n_aside = len(__import__("tx_aside").aside(ws))
        pace = {"recorded this run": this, "set aside this run": sum(new_aside), "set aside": n_aside,
                "minutes": round(mins, 1), "per minute": round(this / mins, 2),
                "prepare timeouts": t1 + t2, f"timeouts at {FN_S} s": t1, f"timeouts at {FN_LATE_S} s": t2,
                "prepare limit s": FN_S, "late limit s": FN_LATE_S}
        pl = (f"; this run recorded {this} in {pace['minutes']} min ({pace['per minute']} a "
              f"minute), {t1} prepare timeout(s) at {FN_S} s and {t2} at {FN_LATE_S} s (the {FN_S} s ones get one "
              f"{FN_LATE_S} s try once nothing else is left; a {FN_LATE_S} s one is final)")
        import prepare_halt  # a prepare pass stopped by the run, not its functions: an error, said plainly
        smf = ws / "state" / "wave_game_summary.json"
        bad = prepare_halt.stage_problem(tail, json.loads(smf.read_text(encoding="utf-8"))
                                         if st["steps"].get("translate") and smf.is_file() else {})
        if bad:
            raise S.StageError(bad, ["prepared functions for the translator"], "press Raw C again once the reason is "
                               "fixed (a stopped pass gave none up; state/wave_game_prepare.tsv holds each reason)",
                               numbers=pace)
        if not st["steps"].get("translate"):
            out = ctx.project / S.STATE_DIR / "GAPS.md"
            try:
                g = M.gaps_write(ctx.project / "decomp", ctx.console, out, ctx.name)
                gl = (f"; partial GAPS.md written ({g['translated']} translated so far, {g['not translated']} not, "
                      f"{g['refused/unjudged']} refused or unjudged, {g['not tried']} not tried yet): {out}")
            except (SystemExit, OSError, ValueError) as e:
                gl = f"; no partial GAPS.md ({e})"
            why = (f"it recorded no row for {STALL_S} s" if rc == 124 and followed else f"its bound of {b} s" if rc == 124
                   else f"wave rc {rc}: {' | '.join(tail[-2:])}" + (child_said(ws) if rc else ""))
            left_n = total - done
            eta = round(left_n / pace["per minute"], 1) if pace["per minute"] else None
            nums = {"rows recorded": done, "scope": total, "recorded this run": this, "set aside this run": sum(new_aside),
                    "set aside": n_aside, "minutes": pace["minutes"],
                    "per minute": pace["per minute"], f"timeouts at {FN_S} s": t1, f"timeouts at {FN_LATE_S} s": t2,
                    "left": left_n, "projected minutes left": eta}
            raise S.StageError(f"translate: not finished in this run ({why}): {done} of {total} recorded "
                               f"(per function; chunks of {n}), {total - done} left" + pl + gl,
                               [f"the other {total - done} function(s) of the first pass"],
                               "autoonboard.py again: it resumes at translate, the chunks already done are kept",
                               status="partial", numbers=nums)
        logs = ws / "state" / "wave_game_logs"  # the summary and the short rows stay; the children's logs go
        if rc == 0 and logs.is_dir():
            for q in logs.glob("*.log"):
                q.unlink(missing_ok=True)
        sm = json.loads((ws / "state" / "wave_game_summary.json").read_text(encoding="utf-8"))
        route = sm.get("route", {})
        return {"numbers": {"scope": sm.get("scope"), **{k: v for k, v in sorted(route.items())},
                            "no harness": len(sm.get("no_harness") or []), "hours": sm.get("hours"), **pace},
                "paths": {"summary": str(ws / "state" / "wave_game_summary.json"),
                          "rows": str(ws / "state" / "wave_game_translate.tsv")},
                "message": f"translator pass over {sm.get('scope')} functions in chunks of {n}: "
                           + ", ".join(f"{k} {v}" for k, v in sorted(route.items())) + "; no harness_reuse needed" + pl
                           + (f"; {sm['tx_retry']}" if sm.get("tx_retry") else ""),
                "next": ["Read GAPS.md (the gaps stage) before any agent run on the FAILs", REUSE_NEXT]}
