"""The game route of `tools/wave.py run --game WS`: one hands-off run of a workspace from its catalog to readable C,
translator first (docs/DEFINITION_OF_DONE.md gate 2; its ledger and readable.json are gate 3's figures).

Nearest existing: tools/wave.py - its run is the Dreamcast re-stamp wave over a plan's workspaces (hold, broker live
test, landing, recatalog, re-prepare of matched harnesses); it never prepares a new function, translates, runs an
agent or the readable stage. This route chains the stage tools that exist (prepare_list.py, translate_backlog.py,
decomp.py investigate, refine.py run) under one start, with wave.py's STOP file and RAM guard.

usage: python tools/wave.py run --game WS [--slots N] [--jobs N] [--workers 3] [--readable-workers 4]
           [--draft off|adopt|start] [--rd-chunk 60] [--only a,b|@FILE] [--rd-max N] [--stop-after STEP]
           [--tx-chunk N] [--fn-seconds S] [--fn-seconds-late L] [--late-max N] [--retry-late] [--first @FILE]
           [--novectors-max N] [--novectors-give-up] [--normal-priority] [--no-overlap]
  --slots, --jobs  Ghidra slots (warm slot servers, prepare_list --serve) and translate+judge jobs. Default: sized to
             this machine (tools/machine_size.plan: cores and free RAM, a quarter of the cores and some GB kept, the
             Ghidra broker's cap), at the start and again at each --tx-chunk boundary (the wave's own children are not
             counted as outside load), logged when it changes. A number given is charged first and the other is sized
             from what it leaves. When the plan says prepare and judge do not fit at once, that chunk runs them one
             after the other; a stage that does not fit even alone waits for RAM, then stops the run. Before
             2026-11-24 they were 2 and 4
  --no-overlap  with --tx-chunk, the old barrier path: each chunk's translate starts only after its prepare and ends
             before the next chunk's prepare. The default streams (Run.stream): one prepare pass over the list and one
             translate_backlog --follow beside it, fed each function the moment its harness is final (Feed: its prepare
             row, after the rows of the callees it names in the pass) and the ones already current at once; recorded
             per function (--rows) as before. No slot waits for a chunk's judge, no judge for a chunk's slowest prepare
  The slow class (prepare_list.slow_class: a loop in the catalog), with --tx-chunk and --fn-seconds-late L > S, is
             not tried at S: it is prepared at L at once. The late pass would retry its S-second kills at L anyway, so
             those S seconds were lost (PenPen, 2026-11-24: 165 of the 173 prepares killed at 60 s had a loop).
             Streaming it goes last in the same pass (prepare_list --kill-s-slow L), so a slot a fast function frees
             takes it at once; with --no-overlap it is prepared after every other function, in chunks of its own
  --only     the run's list is these functions of the scope, not the whole scope (a sample workspace's first run)
  --rd-max   the readable step takes at most N of the matched functions (a seeded draw, kept in the state file)
  --stop-after STEP  the run ends after that step (and the summary): `translate` is the translator-only first pass
             (tools/AutoOnboard/autoonboard.py). A later run without it goes on at the next step. A run that stops at or before
             translate needs no harness_reuse: recording refuses a stale harness, and the agent step is never reached
  --tx-chunk N  the translate step takes N functions at a time (--no-overlap; the default streams them, below, and N
             only turns it on): it prepares the chunk's functions that have no current
             harness, then translates them (one translate_backlog call), and records the chunk when it ends; the
             prepare step leaves its work to these chunks. A run stopped or killed part way (an outer tools/bounded.py)
             has every finished chunk judged, and the next run translates only the chunks not done. Inside a chunk
             each function is recorded as it ends (prepare_list --rows: state/wave_game_prepare.tsv; translate_backlog
             --rows: state/wave_game_translate.tsv), so a run killed mid-chunk keeps those too (recorded())
  --fn-seconds-late L  a second pass: once no unrecorded function is left, the functions whose prepare was killed at a
             limit under L are prepared once more with --kill-s L (translated if that works); one killed at L is
             final. The first pass runs at a short --fn-seconds so a hung function costs little (FN_FIRST_S, FN_LATE_S)
  --first @FILE  these functions go ahead of the rest of the translate step: the unrecorded ones are prepared and
              translated first, then those of them killed at under --fn-seconds-late get that longer try at
              once, not after the whole pass (AutoOnboard's boot path: the entry and what it calls)
  --late-max N  the late pass tries at most N of those functions (the first N of the scope; a later run, with the
             tried ones now prepared or killed at L, takes the next N). --deadline T (s from this start): no more than its
             slots can end at L by then; a pass so cut stops there, its step not done, for the next run (tx_aside.late_take)
  --retry-late  run the translate step again although wave_game.json says it is done: its late pass and the
             NOVECTORS pass (below) take what is left. Nothing is edited by hand in the state file
  NOVECTORS  a function whose harness has fewer than min_valid_vectors valid vectors per set is not left with a message
             nobody acts on: after the late pass the step re-prepares it ONCE with a fresh harness (state/vectors.json
             raises its dev vector count to 4x config vectors_dev, so its stamp changes, and DP_SEED_OFFSET=1 draws
             other vectors; the late limit applies), then judges it again. One still short is recorded as NEEDS_INPUTS
             (a line in wave_game_translate.tsv: "needs a human input set" with the valid counts and why vectors were
             invalid). Saturn's oracle has no per-function limits (oracle_limits is SH-4 only), so count and seed are
             the knobs. --novectors-max N takes at most N; --novectors-give-up marks the ones not tried NEEDS_INPUTS
  --normal-priority  the children start at normal priority; the default on Windows is below normal, so a build
             or a player on the same machine is not starved by the Ghidra slots
  --fn-seconds S  one function's prepare is killed after S s (prepare_list --kill-s). A function killed so, or whose
             prepare failed, is recorded with its reason and not prepared again at that limit (given_up()): a later
             run with a larger S tries the timeouts again. Saturn Bomberman, 2026-11-15: a few functions (KRNL's
             endless main loop) each held a slot about 900 s, then failed, on every resumed run
Steps, each recorded in WS/state/wave_game.json when done, so a run after a stop goes on where it ended:
  1 scope      the in-scope catalog functions (core/scope) not tiered "excluded" (core/orch.tier): the run's list
  2 prepare    tools/prepare_list.py --serve over those without a current harness, in chunks bounded by CHUNK_S,
               until a chunk exits 0 or two chunks running prepare nothing new
  3 translate  tools/translate_backlog.py --record over the list: a PASS is matched (ledger source "translated", no
               agent); a FAIL is kept, so the agent starts from it and the same C is not judged again. One short row
               per function (verdict, why) goes to state/wave_game_translate.tsv (translate_backlog --rows)
  4 agent      decomp.py investigate ADDR, --workers at a time, for each function with a current harness and no final
               ledger status (config harness_reuse must be on: no prepare repeats; a run that never reaches this step
               does not need it). A function whose prepare failed is
               listed in the summary, never prepared again with the same limits
  5 readable   refine.py run over the matched functions without a final readable status, in chunks of --rd-chunk
               bounded by RD_CHUNK_S, until none is left or two chunks running finish none
  6 verify     refine.py verify over the readable step's files not yet verified (a passing file is gate 2's
               `verified`; the readable step's own PASS is not)
  7 summary    state/wave_game_summary.json: functions by route, readable by status, verified, hours per step
Every child inherits the run id (core/oplog), so the run is one start in state/operator_steps.jsonl. Exit 0 when every
step ended (failed functions are results, not stops), 1 when a step was stuck, 3 on `wave.py stop` (one written after
this start: an older STOP is another wave's, core/wave_ctl). A state file that is there but unreadable stops the start.
"""
import argparse
import collections
import importlib.util
import json
import os
import pathlib
import random
import subprocess
import sys
import threading
import time

TOOL = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOL))
from core import filelock, proof, wave_ctl  # noqa: E402  (none reads core.paths: safe before DECOMP_PROJECT is set)
sys.path.insert(1, str(TOOL / "tools"))
import prepare_halt  # noqa: E402  (core imported lazily inside)
import tx_aside  # noqa: E402  (a stuck slice's functions set aside; their last try)
import tx_retry  # noqa: E402  (a translator change: the rows it may turn, judged again)

PY = [sys.executable, "-B"]
BELOW_NORMAL = 0x00004000  # Windows BELOW_NORMAL_PRIORITY_CLASS (subprocess has it on Windows only)
NOVEC_DEV_X, NOVEC_SEED = 4, 1  # the NOVECTORS re-prepare: dev vectors x4, seed offset (core/ghidra.vector_seed)
# CHUNK_S, TRANSLATE_S: from a child's last new row (pool's follow); Linux server 2026-12-06: 2-hour kills of preparing chunks
CHUNK_S, TRANSLATE_S, AGENT_S, RD_CHUNK_S, POLL_S = 7200, 7200, 10800, 14400, 2.0
STREAM_S, FEED_S = 86400, 1.0  # the streamed judge's bound (it ends at END; the run's outer bound is the real one), feed poll
START_LOCK = threading.Lock()
ENDED = threading.local()  # .log: the log of the child pool() last saw end, in the calling thread (one(): that command's)
RAM_WAIT_S = 10  # between RAM readings while waiting out a guard kill (wave.py's levels)
WHOLE_CHUNK = 5  # --tx-chunk: a chunk this size or more with no prepare at all stops the run instead of being recorded as done
LEDGER_DONE = ("matched", "failed", "skipped")  # the main ledger's final statuses (core/orch), none of core/proof's
RD_PASSED = proof.PASSED  # an attempt passed (core/proof.readable_state): the file the verify step judges again
RD_DONE = RD_PASSED + ("failed", "blocked", "harness_stale", "raw_not_matched")  # and the ends a refine run records


def wave():
    """tools/wave.py by its path (Python has a wave module of its own): its STOP file, RAM reading, tree kill, tiers."""
    if "dp_wave" not in sys.modules:
        spec = importlib.util.spec_from_file_location("dp_wave", TOOL / "tools" / "wave.py")
        mod = importlib.util.module_from_spec(spec)
        sys.modules["dp_wave"] = mod
        spec.loader.exec_module(mod)
    return sys.modules["dp_wave"]


class Run:
    def __init__(self, ws, opts):
        self.ws, self.o = pathlib.Path(ws).resolve(), opts
        self.state_file = self.ws / "state" / "wave_game.json"
        self.log_file = self.ws / "state" / "wave_game.log"
        try:
            self.st = json.loads(filelock.read_text(self.state_file))
        except FileNotFoundError:  # a first start: step 1
            self.st = {"steps": {}, "hours": {}}
        except (OSError, ValueError) as e:
            self.st = f"{type(e).__name__}: {e}"
        if not isinstance(self.st, dict) or not isinstance(self.st.get("steps"), dict):  # never a silent step 1
            raise SystemExit(f"{self.state_file} is unreadable or not a wave_game state ({str(self.st)[:200]}): a run "
                             "would start again from step 1. Restore or fix it, or delete it to start from step 1")
        self.st.setdefault("hours", {})

    def log(self, msg):
        line = time.strftime("%Y-%m-%d %H:%M:%S ") + msg
        print(line, flush=True)
        with open(self.log_file, "a", encoding="utf-8") as f:
            f.write(line + "\n")

    def save(self):
        filelock.write_json(self.state_file, self.st, indent=1)  # atomic: a reader never sees half a state

    def env(self):
        env = dict(os.environ, DECOMP_PROJECT=str(self.ws), PYTHONUNBUFFERED="1")
        if getattr(self, "seed_offset", 0):  # the NOVECTORS re-prepare only (core/ghidra.SEED_OFFSET_ENV)
            env["DP_SEED_OFFSET"] = str(self.seed_offset)
        return env

    def stopped(self):
        return wave_ctl.stop_asked(wave().STOP_FILE)

    # --- children ---
    def start(self, cmd):
        logs = self.ws / "state" / "wave_game_logs"  # one per child: a pool's children run at once
        logs.mkdir(exist_ok=True)
        with START_LOCK:  # the overlapped translate starts children from its own thread
            self.n = getattr(self, "n", 0) + 1
            n = self.n
        out = open(logs / f"{time.strftime('%m%d-%H%M%S')}-{n}.log", "a", encoding="utf-8")
        out.write(f"$ {' '.join(map(str, cmd))}\n")
        out.flush()
        flags = BELOW_NORMAL if sys.platform == "win32" and not getattr(self.o, "normal_priority", False) else 0
        return subprocess.Popen([str(c) for c in cmd], cwd=TOOL, env=self.env(), stdout=out,
                                stderr=subprocess.STDOUT, creationflags=flags), out

    def pool(self, cmds, limit, width, follow=None):
        """Run cmds, `width` at a time, each bounded by `limit` s. A STOP kills them all (exit 3); RAM at wave.py's
        guard_pct kills the newest (its function stays to do: the next run takes it). [rc] in cmds' order. follow: a file
        (a rows file) whose growth restarts every child's `limit`, so only a child that adds no row for `limit` s is killed."""
        w, todo, live, rcs = wave(), list(enumerate(cmds)), {}, [None] * len(cmds)
        ended = threading.Event()  # set by a child's exit: the next one starts at once, not up to POLL_S later
        grew = [prepare_halt.size(follow) if follow else 0, time.monotonic()]  # the followed file's size, when it last grew

        def watch(p):
            p.wait()
            ended.set()
        while todo or live:
            while todo and len(live) < width:
                i, cmd = todo.pop(0)
                p, out = self.start(cmd)
                live[i] = (p, out, time.monotonic())
                threading.Thread(target=watch, args=(p,), daemon=True, name="wave_game-exit").start()
            ended.wait(POLL_S)  # STOP, RAM and the limit are still read every POLL_S
            ended.clear()
            stop, ram, kill_at = self.stopped(), w.ram(), __import__("core.admit").admit.guard_pct(w.KILL_AT)
            if follow and prepare_halt.size(follow) != grew[0]:
                grew[:] = [prepare_halt.size(follow), time.monotonic()]
            for i, (p, out, t0) in sorted(live.items(), key=lambda x: -x[1][2]):
                why = "stop" if stop else 124 if time.monotonic() - max(t0, grew[1] if follow else t0) > limit else (
                    "guard" if ram >= kill_at and p.poll() is None else None)
                if why is not None and p.poll() is None:
                    self.log(f"killing child {p.pid} ({why}, RAM {ram:.1f}%)")
                    w.kill_tree(p.pid)
                    p.wait(60)
                    ram = 0.0 if why == "guard" else ram  # one kill per reading
                if p.poll() is not None:
                    out.close()
                    ENDED.log = out.name
                    rcs[i] = why if why is not None else p.returncode
                    del live[i]
            if stop:
                self.save()
                self.log("STOP: state saved; run again to resume")
                sys.exit(3)
        return rcs

    def wait_ram(self):
        """After a RAM guard kill: wave.py's RESUME_READINGS readings in a row under admit.resume_pct (another job's
        memory on a shared box), so the run goes on instead of ending. Bounded by the run's outer bound; STOP exits 3."""
        w, ok = wave(), 0
        while ok < w.RESUME_READINGS:
            if self.stopped():
                self.save()
                self.log("STOP while waiting for RAM: state saved; run again to resume")
                sys.exit(3)
            ok = ok + 1 if w.ram() < __import__("core.admit").admit.resume_pct(w.RESUME_UNDER) else 0
            if ok < w.RESUME_READINGS:
                time.sleep(RAM_WAIT_S)

    def one(self, cmd, limit, follow=None):
        return self.pool([cmd], limit, 1, follow)[0]

    def ask(self, what, *args):
        """This module's internal command `what` in a child (core reads DECOMP_PROJECT at import): its JSON answer."""
        r = subprocess.run(PY + [__file__, "_" + what, str(self.ws), *map(str, args)], capture_output=True, text=True,
                           encoding="utf-8", timeout=1800, env=self.env(), cwd=TOOL)
        if r.returncode != 0:
            raise RuntimeError(f"_{what}: {r.stderr[-1500:]}")
        return json.loads(r.stdout.strip().splitlines()[-1])

    def ledger(self):
        try:
            return json.loads((self.ws / "state" / "ledger.json").read_text(encoding="utf-8"))["functions"]
        except (OSError, ValueError, KeyError):
            return {}

    def readable(self):
        try:
            rd = json.loads((self.ws / "state" / "readable.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return {a: r for a, r in rd.items() if isinstance(r, dict)}

    def listfile(self, name, addrs):
        p = self.ws / "state" / f"wave_game_{name}.txt"
        p.write_text("".join(a + "\n" for a in addrs), encoding="utf-8")
        return p

    # --- steps ---
    def step(self, name, fn):
        if self.st["steps"].get(name):
            return
        t0 = time.time()
        self.log(f"step {name}")
        self.st.pop("stuck", None)
        fn()
        self.st["hours"][name] = round(self.st["hours"].get(name, 0) + (time.time() - t0) / 3600, 3)
        if not self.st.get("stuck") and not getattr(self, "cut", None):  # a stuck or cut step is not done: tried again
            self.st["steps"][name] = time.time()
        self.save()

    def scope(self):
        self.st["scope"] = self.ask("scope")
        if getattr(self.o, "only", None):
            want = only_list(self.o.only)
            out = sorted(want - set(self.st["scope"]))
            self.st["scope"] = [a for a in self.st["scope"] if a in want]
            self.log(f"--only: {len(self.st['scope'])} of {len(want)} listed functions are in scope"
                     + (f"; not in scope: {', '.join(out[:10])}{' ...' if len(out) > 10 else ''}" if out else ""))
        self.log(f"scope: {len(self.st['scope'])} functions")

    def current(self, funcs=None):
        return set(self.ask("current", self.listfile("current", self.st["scope"] if funcs is None else funcs)))

    def prepare_step(self):
        if getattr(self.o, "tx_chunk", 0):
            self.log("prepare: per translate chunk (--tx-chunk), each chunk's functions just before it is translated")
            return
        self.st["prepare_failed"] = self.prepare(self.st["scope"])

    def fn_seconds(self):
        return int(getattr(self.o, "fn_seconds", 0) or 0)

    def slow_split(self, funcs):
        """(fast, slow): funcs split by the catalog's slow class (prepare_list.slow_class), each in funcs' order."""
        try:
            cat = {f["addr"]: f for f in json.loads((pathlib.Path(self.ws) / "state" / "catalog.json").read_text(
                encoding="utf-8")).get("functions", [])}
        except (OSError, ValueError):
            cat = {}
        slow = {a for a in funcs if int((cat.get(a) or {}).get("loops") or 0) > 0}  # prepare_list.slow_class
        return [a for a in funcs if a not in slow], [a for a in funcs if a in slow]

    def slots(self):
        """--slots, else sized to this machine (tools/machine_size.plan; sized())."""
        return self.sized()["slots"]

    def jobs(self):
        """--jobs, else sized to this machine, as slots()."""
        return self.sized()["jobs"]

    def sized(self, again=False):
        """{"slots", "jobs", "overlap"}: given widths charged first, the rest from machine_size.plan; read once, and
        again (again=True) at each translate chunk's boundary, with this process's own children left out of the busy
        reading. A stage with no room even alone: one RAM wait (wait_ram), then the run stops with the plan's why."""
        if again or not hasattr(self, "_sized"):
            import machine_size
            got = {k: getattr(self.o, k, None) for k in ("slots", "jobs")}
            got = {k: v if isinstance(v, int) and v > 0 else None for k, v in got.items()}
            both = bool(getattr(self.o, "tx_chunk", 0)) and getattr(self.o, "no_overlap", False) is not True
            if got["slots"] and got["jobs"]:  # both given: nothing to read
                self._sized = {"slots": got["slots"], "jobs": got["jobs"], "overlap": both}
                return self._sized
            cfg = json.loads((TOOL / "config.json").read_text(encoding="utf-8"))
            for tries in (1, 2):
                p = machine_size.plan(cfg, slots=got["slots"], jobs=got["jobs"], overlap=both, own=os.getpid(), gated=True)
                if p["slots"] and p["jobs"]:
                    break
                if tries == 2:
                    raise SystemExit(f"wave_game: no room on this machine: {p['why']}")
                self.log(f"sizing: {p['why']}; waiting for RAM")
                self.wait_ram()
            new = {"slots": p["slots"], "jobs": p["jobs"], "overlap": both and p.get("overlap", True)}
            if new != getattr(self, "_sized", None):
                machine_size.say("wave_game", p, **{k: (new[k], got[k] is not None) for k in got})
                self.log(f"slots {new['slots']}, jobs {new['jobs']}"
                         + ("" if new["overlap"] or not both else ", prepare and judge one after the other")
                         + f" ({p['why']})")
            self._sized = new
        return self._sized

    def gone(self, fn_s, slow=(), slow_s=0):
        """given_up at fn_s, and for the functions in slow at slow_s (a slow-class function killed at fn_s gets its
        slow_s try in the same pass)."""
        out = given_up(self.ws, fn_s)
        if slow and slow_s:
            late = given_up(self.ws, slow_s)
            out = {a: v for a, v in out.items() if a not in slow or a in late}
        return out

    def prepare(self, funcs, fn_s=None, slow=(), slow_s=0, cur=None):
        """prepare_list.py --serve over those of funcs without a current harness, in CHUNK_S-bounded runs, until one
        exits 0 or two running prepare nothing new. Returns how many of funcs are left without one. Each function's
        result goes to state/wave_game_prepare.tsv as it ends; one given up (given_up) is not tried again. slow,
        slow_s: those functions (the slow class) are killed at slow_s (prepare_list --kill-s-slow). cur: the caller's own
        current set made just before (stream), so the first loop does not scan the whole list again."""
        idle = 0
        fn_s = self.fn_seconds() if fn_s is None else fn_s
        rows_file = self.ws / "state" / PREPARE_ROWS
        while True:
            cur, gone = (self.current(funcs) if cur is None else cur), self.gone(fn_s, slow, slow_s)
            todo = [a for a in funcs if a not in cur and a not in gone]
            if not todo:
                return sum(1 for a in funcs if a not in cur)
            mark = prepare_halt.size(rows_file)
            rc = self.one(PY + ["tools/prepare_list.py", "--project", self.ws, f"@{self.listfile('prepare', todo)}",
                                "--serve", "--slots", self.slots(), "--rows", self.ws / "state" / PREPARE_ROWS,
                                "--started", self.ws / "state" / tx_aside.STARTED]
                          + (["--kill-s", fn_s] if fn_s else [])
                          + (["--kill-s-slow", slow_s] if slow and slow_s else []),
                          CHUNK_S, follow=rows_file)
            if rc == "guard" and getattr(self.o, "tx_chunk", 0):  # another job's memory: wait, then the rest
                self.log("prepare: killed by the RAM guard; waiting for RAM, then the functions not yet done")
                self.wait_ram()
                continue
            now = self.current(funcs)
            left = sum(1 for a in funcs if a not in now)
            self.log(f"prepare chunk: rc {rc}, {len(todo) - left} prepared, {left} without a current harness")
            why = prepare_halt.halted(rows_file, mark)  # the run's fault: the pass stops, not recorded, none given up
            if why:
                self.log(msg := prepare_halt.broke(len(todo) - left, why))
                raise SystemExit(msg)
            idle = idle + 1 if left == len(todo) else 0
            if rc == 0 or idle >= 2 or rc not in (124, "guard"):
                return left
            cur = self.sized(again=True) and None  # the next round scans again, its pools sized to the games running now

    def translate(self):
        """The translate step, timed: state/run_timing.json (tools/run_timing.py: where its minutes went)."""
        import run_timing
        tm = run_timing.start(self.ws)
        try:
            self.translate_all()
        finally:
            run_timing.finish(tm, self.log)

    def translate_all(self):
        per = getattr(self.o, "tx_chunk", 0)
        # The translator-change retry (tx_retry) re-judges recorded rows only; the pass below takes unrecorded ones only,
        # so the two never share a function. It used to run first, holding every Ghidra slot idle for its translate and
        # judge (Dynamite Cop, 2026-12-03: 62 s, 04:50:43 to 04:51:45 in state/wave_game.log); now the new functions start
        # at once and it runs after them. Its stamp is written only when it ends, so a slice cut short retries next start.
        done = recorded(self.ws, self.st, self.fn_seconds()) if per else set(self.st.get("translated", []))
        aside = set(tx_aside.aside(self.ws))  # stuck in a slice that recorded nothing: after everything else (tx_aside.py)
        left = [a for a in self.st["scope"] if a not in done and a not in aside]
        late = int(getattr(self.o, "fn_seconds_late", 0) or 0)
        first = only_list(self.o.first) if getattr(self.o, "first", None) else set()
        if first:  # --first: its unrecorded functions, then its timeouts' longer try, before everything else
            ahead = [a for a in left if a in first]
            left = [a for a in left if a not in first]
            self.log(f"translate: --first, {len(ahead)} unrecorded listed function(s) first")
            self.chunks(ahead, per, self.fn_seconds(), done)
            if per and late > self.fn_seconds():
                rows = prepare_rows(self.ws)
                slow = [a for a in self.st["scope"] if a in first and a in rows and rows[a][0] == "timeout"
                        and rows[a][1] is not None and rows[a][1] < late]
                self.log(f"translate: --first, {len(slow)} listed function(s) killed at under {late} s are prepared "
                         f"again at {late} s now")
                self.chunks(slow, per, late, set())
        if per and late > self.fn_seconds():  # the slow class: last, at the late limit at once
            fast, slow = self.slow_split(left)
            self.chunks(fast + slow, per, self.fn_seconds(), done, slow_s=late)
        else:
            self.chunks(left, per, self.fn_seconds(), done)
        if per and late > self.fn_seconds():  # nothing unrecorded is left: the 60 s timeouts get one longer try
            rows = prepare_rows(self.ws)
            slow = [a for a in self.st["scope"] if a in rows and rows[a][0] == "timeout" and rows[a][1] is not None
                    and rows[a][1] < late]
            self.log(f"translate: late pass, {len(slow)} function(s) killed at under {late} s are prepared again at {late} s")
            slow = tx_aside.late_take(self, slow, late)  # --late-max, --deadline: the rest wait for a later run
            self.chunks(slow, per, late, set())
            if getattr(self, "cut", None):  # the run's deadline: nothing more starts, and the step is not done
                return
        if aside:  # their last try; one stuck again gets its final STUCK row from the slice that ends (tx_aside.set_aside)
            again = [a for a in self.st["scope"] if a in aside and a not in recorded(self.ws, self.st, self.fn_seconds())]
            self.log(f"translate: {len(again)} set-aside function(s) get their last try at {late or self.fn_seconds()} s")
            self.chunks(again, per, late or self.fn_seconds(), set())
        tx_retry.retry(self, per, self.fn_seconds())
        if per:
            self.novectors(per, late or self.fn_seconds())

    def novectors(self, per, fn_s):
        """Each function the translator reported NOVECTORS (too few valid vectors) is re-prepared once, wider (state/
        vectors.json, a seed offset), and judged again; one still short is recorded NEEDS_INPUTS with the reason."""
        tried = self.st.setdefault("novectors_tried", [])
        rows = translate_rows(self.ws)
        todo = [a for a in self.st["scope"] if (rows.get(a) or ("",))[0] == "NOVECTORS" and a not in tried]
        if not todo:
            return
        cap = int(getattr(self.o, "novectors_max", 0) or 0)
        take, rest = (todo[:cap], todo[cap:]) if cap else (todo, [])
        self.log(f"novectors: {len(todo)} function(s) have too few valid vectors; {len(take)} re-prepared once, wider")
        if take:
            widened = self.ask("widen", self.listfile("widen", take), NOVEC_DEV_X)
            self.seed_offset = NOVEC_SEED
            try:
                self.chunks(take, per, fn_s, set())
            finally:
                self.seed_offset = 0
            now = translate_rows(self.ws)
            short = [a for a in take if (now.get(a) or ("NOVECTORS",))[0] == "NOVECTORS"]
            note = f"re-prepared once with {NOVEC_DEV_X}x dev vectors and seed offset {NOVEC_SEED}"
            short_rows(self.ws, [(a, f"needs a human input set: {(now.get(a) or ('', ''))[1] or 'no row'}; {note}"
                                  f" (dev vectors {widened.get(a)})") for a in short])
            tried.extend(take)
            self.log(f"novectors: {len(take) - len(short)} of {len(take)} now have enough valid vectors, "
                     f"{len(short)} are NEEDS_INPUTS")
            self.save()
        if rest and getattr(self.o, "novectors_give_up", False):
            short_rows(self.ws, [(a, "needs a human input set: " + (rows.get(a) or ("", ""))[1]
                                  + "; not re-prepared (--novectors-give-up after a stop rule)") for a in rest])
            tried.extend(rest)
            self.log(f"novectors: {len(rest)} not re-prepared, recorded NEEDS_INPUTS")
            self.save()

    def chunks(self, left, per, fn_s, done, slow_s=0):
        """left's prepare and translate: streamed (stream) when --tx-chunk is on, --no-overlap is not, and the plan
        fits both stages at once; else chunk by chunk, each prepared then translated (the barrier path), the slow
        class (with slow_s) after the rest in chunks of its own at slow_s."""
        n = per or max(len(left), 1)
        stream = bool(per and left) and self.sized(again=True)["overlap"]
        self.log(f"translate: {len(done & set(self.st['scope']))} of {len(self.st['scope'])} recorded by an earlier "
                 f"start, {len(left)} left" + ("" if not per else ", streamed: each judged once its prepare is final"
                                               if stream else f", in chunks of {n}, each prepared then translated"))
        if stream:
            return self.stream(left, fn_s, slow_s)
        groups = [(left, fn_s)]
        if per and slow_s:
            fast, slow = self.slow_split(left)
            groups = [(fast, fn_s), (slow, slow_s)]
            if slow:
                self.log(f"translate: the slow class (a loop), {len(slow)} function(s), prepared last at {slow_s} s")
        for funcs, lim in groups:
            for i in range(0, len(funcs), n):
                chunk = funcs[i:i + n]
                if per and i:
                    self.sized(again=True)  # re-sized at each chunk boundary
                failed = self.prepare(chunk, lim) if per else 0
                self.whole_check(chunk, failed, lim) if per else None
                self.tx_done(Tx(self, chunk, per, lim, failed, i + len(chunk), len(funcs)))

    def whole_check(self, funcs, failed, fn_s, slow=(), slow_s=0):
        """None of WHOLE_CHUNK or more functions prepared and none recorded as failing on its own: not the functions
        (Ghidra, a lock, a disk), so they are not recorded: the run stops."""
        if len(funcs) >= WHOLE_CHUNK and failed == len(funcs) and not set(self.gone(fn_s, slow, slow_s)) & set(funcs):
            raise SystemExit(f"prepare chunk: none of its {len(funcs)} function(s) prepared, so it is not "
                             f"recorded (a fault around them, e.g. Ghidra's project refused): see {self.log_file}")

    def stream(self, left, fn_s, slow_s=0):
        """One prepare pass over left (the slow class last in it, at slow_s) and one translate_backlog --follow beside
        it (Feed), fed each function once its harness is final and the ones already current at once. Recorded as a
        chunk was: the state file's translated list and prepare_failed when the judge ends."""
        slow = set(self.slow_split(left)[1]) if slow_s else set()
        cur = self.current(left)
        gone = self.gone(fn_s, slow, slow_s)
        if slow:
            self.log(f"translate: the slow class (a loop), {len(slow)} function(s), last in the same pass at {slow_s} s")
        feed = Feed(self, left, {a for a in left if a not in cur and a not in gone})
        feed.put([a for a in left if a in cur])
        failed = None
        try:
            failed = self.prepare(left, fn_s, slow, slow_s, cur=cur)
            self.whole_check(left, failed, fn_s, slow, slow_s)
        finally:  # a prepare that stops the run still lets what was fed be judged and its rows kept
            rc = feed.end()
        why = prepare_halt.said(getattr(feed, "log", None)) if rc != 0 else ""
        self.log(f"translate: rc {rc}, {len(left)} function(s) streamed, {len(feed.fed)} judged" + why)
        if rc != 0:
            raise SystemExit(f"translate_backlog.py ended rc {rc}{why}: see {self.log_file}")
        self.st.setdefault("translated", []).extend(left)
        self.st["prepare_failed"] = self.st.get("prepare_failed", 0) + failed
        self.save()

    def follow(self, feed):
        """translate_backlog.py --follow over feed's file (--record, --rows), until its END; after a RAM guard kill, a
        wait, then the fed functions with no verdict yet. Its rc."""
        while True:
            rc = self.one(PY + ["tools/translate_backlog.py", "--project", self.ws, "--follow", feed.file,
                                "--jobs", self.jobs(), "--record", "--rows", self.ws / "state" / TRANSLATE_ROWS], STREAM_S,
                          follow=self.ws / "state" / TRANSLATE_ROWS)
            feed.log = getattr(ENDED, "log", None)  # its own log: the reason of a non-zero end (prepare_halt.said)
            if rc != "guard":
                return rc
            self.log("translate: killed by the RAM guard; waiting for RAM, then the fed functions not yet judged")
            self.wait_ram()
            feed.restart()

    def translate_chunk(self, chunk, per, fn_s):
        """translate_backlog.py over chunk (--record, --rows); after a RAM guard kill, a wait and the rest. Its rc."""
        todo = chunk
        while True:
            rc = self.one(PY + ["tools/translate_backlog.py", "--project", self.ws, "--only",
                                f"@{self.listfile('translate', todo)}", "--jobs", self.jobs(), "--record", "--rows",
                                self.ws / "state" / TRANSLATE_ROWS], TRANSLATE_S, follow=self.ws / "state" / TRANSLATE_ROWS)
            if rc != "guard" or not per:
                return rc
            got = recorded(self.ws, {}, fn_s)  # the rows written before the kill are kept
            todo = [a for a in chunk if a not in got]
            self.log(f"translate: killed by the RAM guard; waiting for RAM, then {len(todo)} not yet judged")
            self.wait_ram()
            if not todo:
                return 0

    def tx_done(self, tx):
        """Wait for a chunk's translate (Tx) and record it: the state file's translated list, prepare_failed."""
        if tx is None or tx.recorded:
            return
        tx.recorded = True
        rc = tx.result()
        self.log(f"translate: rc {rc}, {tx.upto} of {tx.of} function(s)")
        if rc != 0:
            raise SystemExit(f"translate_backlog.py ended rc {rc}: see {self.log_file}")
        self.st.setdefault("translated", []).extend(tx.chunk)
        if tx.per:
            self.st["prepare_failed"] = self.st.get("prepare_failed", 0) + tx.failed
        self.save()

    def agent(self):
        cur = self.current()
        led = self.ledger()
        todo = [a for a in self.st["scope"] if a in cur and (led.get(a) or {}).get("status") not in LEDGER_DONE]
        self.st["no_harness"] = sorted(a for a in self.st["scope"] if a not in cur
                                       and (led.get(a) or {}).get("status") not in LEDGER_DONE)
        self.log(f"agent: {len(todo)} function(s) without a final status after the translator; "
                 f"{len(self.st['no_harness'])} without a current harness left alone")
        rcs = self.pool([PY + ["decomp.py", "--project", self.ws, "investigate", a] for a in todo], AGENT_S,
                        self.o.workers)
        self.st["agent_rc"] = dict(collections.Counter(str(rc) for rc in rcs))

    def readable_step(self):
        idle = 0
        while True:
            rd, led = self.readable(), self.ledger()
            todo = [a for a in self.rd_list(led) if (rd.get(a) or {}).get("status") not in RD_DONE]
            if not todo:
                return
            chunk = todo[:self.o.rd_chunk]
            cmd = PY + ["refine.py", "--project", self.ws, "run", f"@{self.listfile('readable', chunk)}",
                        "--workers", self.o.readable_workers] + (["--draft", self.o.draft] if self.o.draft else [])
            rc = self.one(cmd, RD_CHUNK_S)
            rd = self.readable()
            done = sum(1 for a in chunk if (rd.get(a) or {}).get("status") in RD_DONE)
            self.log(f"readable chunk: rc {rc}, {done}/{len(chunk)} finished, {len(todo) - done} left")
            idle = idle + 1 if done == 0 else 0
            if idle >= 2:
                self.st["stuck"] = f"readable: two chunks running finished none ({len(todo)} left)"
                return

    def verify(self):
        rd = self.readable()
        todo = [a for a in self.rd_list(self.ledger()) if (rd.get(a) or {}).get("status") in RD_PASSED
                and not (rd.get(a) or {}).get("verified")]
        if not todo:
            return
        rc = self.one(PY + ["refine.py", "--project", self.ws, "verify", f"@{self.listfile('verify', todo)}",
                            "--workers", self.o.readable_workers], RD_CHUNK_S)
        rd = self.readable()
        self.log(f"verify: rc {rc}, {sum(1 for a in todo if (rd.get(a) or {}).get('verified'))}/{len(todo)} verified")

    def rd_list(self, led):
        """The readable step's functions: the matched ones in the scope, or with --rd-max a seeded draw of N of them,
        drawn once and kept (st["rd_list"]) so a resumed run takes the same ones."""
        m = [a for a in self.st["scope"] if (led.get(a) or {}).get("status") == "matched"]
        n = getattr(self.o, "rd_max", None)
        if "rd_list" not in self.st and n and n < len(m):
            self.st["rd_list"] = sorted(random.Random(1).sample(m, n))
            self.log(f"--rd-max: the readable step takes {n} of {len(m)} matched functions")
            self.save()
        ms = set(m)
        return [a for a in self.st.get("rd_list", m) if a in ms]

    def summary(self):
        led, rd = self.ledger(), self.readable()
        route = collections.Counter()
        for a in self.st["scope"]:
            r = led.get(a) or {}
            src = r.get("source") if r.get("status") == "matched" else None
            route[f"matched ({src})" if src else (r.get("status") or "no row")] += 1
        out = {"scope": len(self.st["scope"]), "route": dict(route),
               "readable": dict(collections.Counter((rd.get(a) or {}).get("status") or "no row"
                                                    for a in self.st["scope"]
                                                    if (led.get(a) or {}).get("status") == "matched")),
               "verified": sum(1 for a in self.st["scope"] if (rd.get(a) or {}).get("status") == "readable"
                               and (rd.get(a) or {}).get("verified")),
               "no_harness": self.st.get("no_harness", []), "agent_rc": self.st.get("agent_rc"),
               "prepare_given_up": dict(collections.Counter(s for s, _ in given_up(self.ws, None).values())),
               "hours": self.st["hours"], "stuck": self.st.get("stuck"), "run": os.environ.get("DP_RUN"),
               "tx_retry": self.st.get("tx_retry")}
        filelock.write_json(self.ws / "state" / "wave_game_summary.json", out, indent=1)
        self.log("summary: " + json.dumps({k: v for k, v in out.items() if k != "no_harness"}))
        return out

    def go(self):
        early = getattr(self.o, "stop_after", None) in ("scope", "prepare", "translate")
        if not early and not self.ask("reuse"):  # else every agent job would prepare its function again
            raise SystemExit(
                f"{self.ws}: config harness_reuse is off. No check proves a workspace's harnesses reusable: the oracle "
                "stamp does not cover the Ghidra project's own state, so turning it on is a person's decision (proven "
                "only on gamecube_ppc, whose target.json turns it on; AGENTS.md, harness_reuse). Once decided, set "
                f"\"harness_reuse\": true in {self.ws / 'project.json'} and run again (a run with --stop-after translate or "
                "earlier needs no key: recording refuses a stale harness, and it never reaches the agent step)")
        self.st.setdefault("started", time.time())
        self.st["steps"].pop(str(self.st.pop("stuck", None)).split(":")[0], None)  # a stuck step saved as done (before 64cbabe7)
        wave_ctl.started(wave().STOP_FILE)  # a STOP there now was for the waves before this start: ignored, kept
        if getattr(self.o, "retry_late", False):  # the translate step runs again: its late and NOVECTORS passes
            self.st["steps"].pop("translate", None)
        tx_retry.reopen(self)
        self.log(f"toolchain caches before any stamp is held: {self.ask('toolchain')}")  # prepare_halt.warm
        for name, fn in (("scope", self.scope), ("prepare", self.prepare_step), ("translate", __import__("tx_share").scoped(self, self.translate)),
                         ("agent", self.agent), ("readable", self.readable_step), ("verify", self.verify)):
            self.step(name, fn)
            if self.st.get("stuck") or getattr(self, "cut", None):  # stuck: a later step must not clear it; cut: deadline
                break
            if name == getattr(self.o, "stop_after", None):
                self.log(f"--stop-after {name}: the run ends here; a run without it goes on at the next step")
                break
        return 1 if self.summary()["stuck"] else 0


def internal(cmd, ws, extra):
    """Child-process answers (DECOMP_PROJECT is ws): `_scope` the run's list, `_current` which of a list's functions
    have a current harness (core/job.reusable_harness, no writes)."""
    from core import paths
    if cmd == "_scope":
        t = wave().tiers(paths.read_json(paths.CATALOG), pathlib.Path(ws))
        return sorted(a for a, tier in t.items() if tier != "excluded")
    if cmd == "_reuse":
        return bool(paths.config().get("harness_reuse"))
    if cmd == "_toolchain":
        return prepare_halt.warm()
    if cmd == "_widen":  # {addr: dev vectors} after raising each listed function's count to factor x config vectors_dev
        from core import ghidra
        cfg, f = paths.config(), paths.STATE / "vectors.json"
        over = paths.read_json(f) or {}
        addrs = pathlib.Path(extra[0]).read_text(encoding="utf-8").split()
        for a in addrs:
            over[a] = max(ghidra.dev_vectors(cfg, a), int(extra[1]) * int(cfg["vectors_dev"]))
        paths.write_json(f, over)
        return {a: over[a] for a in addrs}
    if cmd == "_current":
        from core import job, reuse_batch
        batch = reuse_batch.ReuseBatch.make(cfg := paths.config())
        want = pathlib.Path(extra[0]).read_text(encoding="utf-8").split()
        return [a for a in want if job.reusable_harness(cfg, a, batch=batch)]
    raise SystemExit(f"unknown internal command {cmd}")


PREPARE_ROWS, TRANSLATE_ROWS = "wave_game_prepare.tsv", "wave_game_translate.tsv"



def prepare_rows(ws):
    """{addr: (state, kill limit or None, detail)}: each function's latest line of state/wave_game_prepare.tsv."""
    out, f = {}, pathlib.Path(ws) / "state" / PREPARE_ROWS
    try:
        lines = f.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return out
    for ln in lines:
        p = ln.split("\t")
        if len(p) >= 4 and p[1] in ("prepared", "error", "timeout"):
            out[p[0]] = (p[1], int(p[2]) if p[2].isdigit() else None, p[3])
    return out


def translate_rows(ws):
    """{addr: (verdict, why)}: each function's latest line of state/wave_game_translate.tsv."""
    out = {}
    try:
        lines = (pathlib.Path(ws) / "state" / TRANSLATE_ROWS).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return out
    for ln in lines:
        p = ln.split("\t")
        if len(p) >= 2:
            out[p[0]] = (p[1], p[4] if len(p) > 4 else "")
    return out


def short_rows(ws, items):
    """Append NEEDS_INPUTS lines (addr, reason) to the translate rows, in translate_backlog's columns."""
    import rows_check  # one write under the cross-process lock: a second appending process cannot overwrite it
    rows_check.append(pathlib.Path(ws) / "state" / TRANSLATE_ROWS, "".join(
        "\t".join([a, "NEEDS_INPUTS", "", "current", " ".join(why.split())[:300]]) + "\n" for a, why in items))


def given_up(ws, fn_s):
    """{addr: (state, reason)} of the functions not prepared again at kill limit fn_s (0: the config's): a prepare
    that failed on its own, or was killed at a limit at least fn_s. fn_s None: every function whose latest prepare
    failed or was killed, at any limit (the summary and GAPS.md). A Ghidra server that failed to start (StartError)
    and the functions not tried after it are not the functions' own failure: never given up."""
    out = {}
    for a, (state, lim, detail) in prepare_rows(ws).items():
        if state == "error" and not detail.startswith(prepare_halt.NOT_OWN):  # a run-wide stop is not theirs
            out[a] = ("error", f"prepare failed: {detail[:200]}")
        elif state == "timeout" and (fn_s is None or lim is None or (fn_s and fn_s <= lim)):
            out[a] = ("timeout", f"prepare killed at its limit ({lim or 'config'} s): not tried again at that limit")
    return out


def recorded(ws, st, fn_s=None):
    """The functions the translator pass has finished with, per function: those in recorded chunks, those with a
    translate_backlog --rows line (judged, or refused by it), and those whose prepare was given up (given_up)."""
    out = set(st.get("translated") or [])
    try:
        out |= {ln.split("\t", 1)[0] for ln in (pathlib.Path(ws) / "state" / TRANSLATE_ROWS).read_text(
            encoding="utf-8", errors="replace").splitlines() if "\t" in ln}
    except OSError:
        pass
    return out | set(given_up(ws, fn_s))


class Feed:
    """Run.stream's judge: Run.follow on a thread, and a watcher appending each function of the pass to its file
    (state/wave_game_follow.txt) once its harness is final: its latest prepare row of this pass says prepared, and each
    callee its meta.json names that is still to prepare in this pass (wait) has a row before it (prepare_list prepares
    callees first and re-prepares a caller whose callee landed after it, "again", which writes a later row). end(): every
    function of the pass with a meta.json not fed yet (what translate_backlog --only judged of a chunk), then END."""

    def __init__(self, run, todo, wait):
        self.run, self.todo, self.wait = run, list(todo), set(wait)
        self.file = run.ws / "state" / "wave_game_follow.txt"
        self.file.write_text("", encoding="utf-8")
        rows, txr = run.ws / "state" / PREPARE_ROWS, run.ws / "state" / TRANSLATE_ROWS
        self.pos = rows.stat().st_size if rows.exists() else 0  # this pass's rows only
        self.tx_at = txr.stat().st_size if txr.exists() else 0
        self.fed, self.seen, self.ended = [], set(), False
        self.idx, self.state, self.n = {}, {}, 0
        self.lock, self.done = threading.Lock(), threading.Event()
        self.rc, self.exc = None, None

        def judge():
            try:
                self.rc = run.follow(self)
            except BaseException as e:  # noqa: BLE001  (a STOP's exit 3 among them: re-raised by end())
                self.exc = e
        self.judge = threading.Thread(target=judge, name="wave_game-judge")
        self.watch = threading.Thread(target=self.watcher, name="wave_game-feed", daemon=True)
        self.judge.start()
        self.watch.start()

    def put(self, addrs):
        with self.lock:
            new = [a for a in addrs if a not in self.seen]
            self.seen.update(new)
            self.fed.extend(new)
            if new:
                with open(self.file, "a", encoding="utf-8", newline="\n") as f:
                    f.write("".join(a + "\n" for a in new))

    def callees(self, a):
        try:
            meta = json.loads((self.run.ws / "harness" / a / "meta.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return [c["addr"] for c in meta.get("callees") or [] if isinstance(c, dict) and c.get("addr")]

    def scan(self):
        """This pass's new prepare rows, then every function now final, in the pass's order."""
        try:
            with open(self.run.ws / "state" / PREPARE_ROWS, "rb") as f:
                f.seek(self.pos)
                data = f.read()
        except OSError:
            return
        data = data[:data.rfind(b"\n") + 1]
        self.pos += len(data)
        for ln in data.decode("utf-8", "replace").splitlines():
            p = ln.split("\t")
            if len(p) >= 2 and p[0] in self.wait:
                self.n += 1
                self.idx[p[0]], self.state[p[0]] = self.n, p[1]
        self.put([a for a in self.todo if a not in self.seen and self.state.get(a) == "prepared"
                  and all(self.idx.get(c, 1 << 62) < self.idx[a] for c in self.callees(a) if c in self.wait and c != a)])

    def watcher(self):
        while not self.done.wait(FEED_S):
            self.scan()

    def restart(self):
        """After a guard kill: the file again, with the fed functions that have no verdict line yet (and END if sent)."""
        txr = self.run.ws / "state" / TRANSLATE_ROWS
        try:
            with open(txr, "rb") as f:
                f.seek(self.tx_at)
                got = {ln.split("\t", 1)[0] for ln in f.read().decode("utf-8", "replace").splitlines() if "\t" in ln}
        except OSError:
            got = set()
        with self.lock:
            rest = [a for a in self.fed if a not in got]
            self.file.write_text("".join(a + "\n" for a in rest) + ("END\n" if self.ended else ""), encoding="utf-8")

    def end(self):
        """The last scan, every function of the pass with a harness not fed yet, END; waits for the judge. Its rc."""
        self.done.set()
        self.watch.join()
        self.scan()
        self.put([a for a in self.todo if a not in self.seen and (self.run.ws / "harness" / a / "meta.json").is_file()])
        with self.lock:
            self.ended = True
            with open(self.file, "a", encoding="utf-8", newline="\n") as f:
                f.write("END\n")
        self.judge.join()
        if self.exc is not None:
            raise self.exc
        return self.rc


class Tx:
    """One chunk's translate on a thread of its own (Run.chunks' barrier path; streaming is Feed). result() joins it
    and re-raises what ended it (a STOP's exit 3 among them)."""

    def __init__(self, run, chunk, per, fn_s, failed, upto, of):
        self.chunk, self.per, self.failed, self.upto, self.of, self.recorded = chunk, per, failed, upto, of, False
        self.rc, self.exc = None, None

        def go():
            try:
                self.rc = run.translate_chunk(chunk, per, fn_s)
            except BaseException as e:  # noqa: BLE001  (SystemExit from a STOP included: re-raised by result())
                self.exc = e
        self.thread = threading.Thread(target=go, name="wave_game-translate")
        self.thread.start()

    def result(self):
        self.thread.join()
        if self.exc is not None:
            raise self.exc
        return self.rc


def only_list(arg):
    """--only's addresses: 'a,b' or @FILE (whitespace-separated, '#' comments), lower-case 8-digit hex."""
    text = pathlib.Path(arg[1:]).read_text(encoding="utf-8") if arg.startswith("@") else arg.replace(",", " ")
    return {w.lower().removeprefix("0x").zfill(8) for line in text.splitlines()
            for w in line.split("#")[0].split()}


def main(cmd, game, rest):
    """wave.py's `run --game WS [options]`."""
    ap = argparse.ArgumentParser(prog="wave.py run --game WS", description=__doc__.splitlines()[0])
    for k, v in (("--slots", 0), ("--jobs", 0), ("--workers", 3), ("--readable-workers", 4), ("--rd-chunk", 60), ("--deadline", 0)):
        ap.add_argument(k, type=int, default=v)
    ap.add_argument("--no-overlap", action="store_true")
    ap.add_argument("--draft", choices=("off", "adopt", "start"))
    ap.add_argument("--only")
    ap.add_argument("--rd-max", type=int)
    ap.add_argument("--stop-after", choices=("scope", "prepare", "translate", "agent", "readable"))
    ap.add_argument("--tx-chunk", type=int, default=0)
    ap.add_argument("--fn-seconds", type=int, default=0)
    ap.add_argument("--fn-seconds-late", type=int, default=0)
    ap.add_argument("--late-max", type=int, default=0)
    ap.add_argument("--retry-late", action="store_true")
    ap.add_argument("--first")
    ap.add_argument("--novectors-max", type=int, default=0)
    ap.add_argument("--novectors-give-up", action="store_true")
    ap.add_argument("--normal-priority", action="store_true")
    o = ap.parse_args(rest)
    if cmd != "run" or not game:
        ap.error("the game route is `wave.py run --game WS`")
    ws = pathlib.Path(game).resolve()
    if not (ws / "project.json").is_file() or not (ws / "state" / "catalog.json").is_file():
        ap.error(f"{ws}: no project.json or state/catalog.json (set the workspace up first)")
    from core import oplog
    oplog.begin("wave.py run --game", [ws])
    return Run(ws, o).go()


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1].startswith("_"):
        os.environ["DECOMP_PROJECT"] = sys.argv[2]
        print(json.dumps(internal(sys.argv[1], sys.argv[2], sys.argv[3:])))
        sys.exit(0)
    sys.exit("run it as: python tools/wave.py run --game WS")
