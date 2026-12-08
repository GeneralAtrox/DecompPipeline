"""Orchestrator: a pool of workers, each taking one function at a time from a shared queue.

Every function is judged in isolation (callees are mocked), so workers never depend on each other.
Shared resources: Ghidra (ghidra_parallel project slots, ghidra.slot), the ledger (self.lock),
the API account (rate limits back off without using up attempts) and money (budget_total_usd stops all).
"""
import collections
import os
import threading
import time
import traceback

from . import (brief, build_prune, busylog, filelock, hw_ops, idle_guard, job, oplog, paths, proof, retire, systems,
               usage, watcher)

ACTIVE = ("waiting", "preparing", "running")


def score(f):
    return (f["insns"] + 6 * f["cyclo"] + 40 * f["fpu_special"] + 30 * f["fp_mode"] + 30 * f["jump_tables"]
            + 25 * f["indirect_calls"] + 10 * f["callees"] + 3 * f["globals"])


def tier(f, matched=False, listed=None):
    """listed: core/hw_ops.listed(cfg); a function whose every hardware op it lists is judged on the rest (TcHw)."""
    if not matched and hw_ops.excluded(f, listed):
        return "excluded"
    auto_hw = getattr(listed, "auto", False) and (f.get("hw_refs") or f.get("sys_ops"))  # TcHw.derive at prepare
    if f.get("sr_ops") or f.get("sq_refs") or auto_hw:  # SR, the store queues, derived hardware: modelled, hard
        return "hard"
    s = score(f)
    return "easy" if s < 80 else ("medium" if s < 250 else "hard")


def keep_matched(functions, ledger, listed=None):
    """A function matched before the catalog flagged it hardware keeps a normal tier, its ledger row and its verdict:
    the flag only keeps functions not matched yet out of the queue (core/coverage.excluded_functions)."""
    for a, f in functions.items():
        if f["tier"] == "excluded" and (ledger["functions"].get(a) or {}).get("status") == "matched":
            f["tier"] = tier(f, matched=True, listed=listed)


def scoped_functions(catalog, sc, cfg=None):
    """The catalog's functions in scope (core/scope), each given its score and tier: the queue's candidates. cfg:
    paths.config(), for project.json "hw_ops" (None: nothing listed)."""
    out, listed = {}, hw_ops.listed(cfg or {})
    for f in catalog["functions"]:
        if f["addr"] in sc:
            f["score"], f["tier"] = score(f), tier(f, listed=listed)
            out[f["addr"]] = f
    return out


def open_order(functions, rows, priority):
    """Eligible functions not yet taken, easiest first (priority list first): what claim() picks from. rows: the
    ledger's functions."""
    taken = {a for a, r in rows.items() if r.get("status") not in (None, "queued", "stopped")}
    pri = [a for a in priority if a in functions and a not in taken]
    rest = sorted((f for a, f in functions.items() if a not in taken and f["tier"] != "excluded"
                   and a not in pri), key=lambda f: (f["score"], f["addr"]))
    return pri + [f["addr"] for f in rest]


class Worker:
    def __init__(self, orch, wid, addr=None):
        self.o, self.id, self.first = orch, wid, addr
        self.stop_flag = threading.Event()
        self.stop_reason = "stopped by user"
        self.current, self.system, self.cost, self.done = None, None, 0.0, 0
        self.thread = None
        self.next = None  # config "prefetch": the next function's job.Prefetch
        self.claimed_prev = None  # the status of the function claim() last reserved, before it did

    def prefetch_next(self):
        """Config "prefetch" (job.investigate calls it when its agent starts): reserve the next function now and
        prepare it on another thread while this agent works. One deep, and only while the loop goes on."""
        o = self.o
        if not o.cfg.get("prefetch") or self.next or self.stop_flag.is_set() or not o.ledger.get("loop"):
            return
        addr = o.claim(self, current=False)
        if addr is not None:
            self.next = job.Prefetch(o, self, addr, self.claimed_prev)

    def _drop_next(self):
        """The worker ends before it gets to its prefetched function: wait for that prepare (bounded by its own
        Ghidra timeout; a stop ends it sooner), then give the function back to the queue."""
        pre, self.next = self.next, None
        if pre is None:
            return
        pre.thread.join(float(self.o.cfg.get("ghidra_kill_s") or self.o.cfg.get("ghidra_timeout_s", 600)) + 60)
        with self.o.lock:
            r = self.o.ledger["functions"].get(pre.addr)
            if r and r.get("status") in ACTIVE:
                r["status"] = pre.prev_status or "queued"

    def set_phase(self, addr, phase, attempt=None):
        with self.o.lock:
            same = self.current and self.current["addr"] == addr
            self.current = {"addr": addr, "phase": phase, "attempt": attempt, "since": time.time(),
                            "started": self.current["started"] if same else time.time()}

    def add_cost(self, usd):
        with self.o.lock:
            self.cost += usd

    def run(self):
        o = self.o
        busylog.event(busylog.of(self), "+")  # its busy/idle record (core/busylog)
        try:
            addr = self.first
            while not self.stop_flag.is_set():
                pre, self.next = self.next, None
                if pre is not None:  # reserved and prepared while the last agent worked
                    target = pre.addr
                    self.system = o.system_of.get(target)
                    self.set_phase(target, "claimed (prefetched)")
                else:
                    target = o.claim(self, addr)
                addr = None
                if target is None:
                    o.log(f"[W{self.id}] queue is empty" + (
                        f"; not complete: {o.retire_pending} removed function(s) still have artefacts "
                        "(tools/retire.py)" if o.retire_pending else ""))
                    return
                self.cost = 0.0
                status = job.investigate(o, self, target, pre=pre)
                build_prune.after_job(o.cfg, target, o.log, o.ledger["functions"])  # its build outputs
                self.done += 1
                if self.stop_flag.is_set() or not o.ledger.get("loop"):
                    return
                o.log(f"[W{self.id}] loop: {target} ended {status}, continuing")
        except job.Fatal as e:
            if not self.stop_flag.is_set():  # the first worker to hit it: one stop for the person to clear
                oplog.record([paths.ROOT], "orch", "stop", f"all workers stopped: {e}")
            o.log(f"STOPPING ALL WORKERS: {e}")
            o.stop_all(str(e))
        except Exception as e:  # noqa: BLE001 - surfaced in the UI
            o.log(f"[W{self.id}] ERROR " + str(e).splitlines()[0])
            oplog.record([paths.ROOT], "orch", "stop", f"worker W{self.id} stopped on an error: {e}")
            (paths.STATE / "last_error.txt").write_text(traceback.format_exc(), encoding="utf-8")
        finally:
            busylog.event(busylog.of(self), "-")
            self._drop_next()
            with o.lock:
                if self.current and o.ledger["functions"].get(self.current["addr"], {}).get("status") in ACTIVE:
                    o.ledger["functions"][self.current["addr"]]["status"] = "stopped"
                self.current = None
                o.workers.pop(self.id, None)
            o.save()
            o.log(f"[W{self.id}] finished ({self.done} function(s))")


class Orchestrator:
    def __init__(self):
        self.cfg = paths.config()
        self.lock = threading.RLock()
        self.log_lines = collections.deque(maxlen=600)
        self.workers, self.next_id = {}, 1
        self.usage = usage.Usage()
        idle_guard.end_job(paths.STATE, self.log)  # an idle prepare (tools/idle_prepare.py) gives Ghidra back
        catalog = paths.read_json(paths.CATALOG)
        if not catalog:
            raise RuntimeError(f"no catalog: run  python {paths.TOOL / 'decomp.py'} --project {paths.ROOT} setup  first")
        sc = paths.scope()  # the game ranges plus project.json "extra_functions" (core/scope.py)
        self.functions = scoped_functions(catalog, sc, self.cfg)
        self.extras = {a for a in self.functions if sc.is_extra(a)}
        self.sdk_count = len(catalog["functions"]) - len(self.functions)
        self.system_of, self.systems = systems.load()
        self.ledger, self.base = filelock.load_rows(paths.LEDGER, {"loop": False, "functions": {}})  # save merges
        keep_matched(self.functions, self.ledger, hw_ops.listed(self.cfg))
        for rec in self.ledger["functions"].values():
            if rec.get("status") in ACTIVE:
                rec["status"] = "stopped"
        self.save()
        self.proof_states = {}  # addr -> core/proof state of matched functions (filled by overview, job.finish)
        self.watcher = watcher.Watcher(self)
        self.retire_pending = self.removed_with_artefacts({f["addr"] for f in catalog["functions"]})

    def removed_with_artefacts(self, funcs):
        """How many addresses that are no longer functions still have artefacts (core/retire.py). The project is not
        complete until tools/retire.py moves them: the UI and the empty-queue message say so."""
        try:
            n = len({i["addr"] for i in retire.scan(paths.ROOT, funcs)["items"]})
        except Exception as e:  # noqa: BLE001 - a report, never a reason not to serve
            self.log(f"retire scan failed: {e}")
            return None
        if n:
            self.log(f"WARNING: {n} address(es) removed from the catalog still have artefacts (ledger rows, systems, "
                     f"harnesses, matched or readable C...): python tools/retire.py --project {paths.ROOT} --dry, "
                     "then without --dry, with the server stopped")
        return n

    # ---------- persistence ----------
    def save(self):
        """A row-by-row merge with what other processes saved since (filelock.save_rows: parallel `decomp.py
        investigate` runs each hold the ledger), under the file lock; one line per function."""
        with self.lock:
            self.base = filelock.save_rows(paths.LEDGER, self.ledger, getattr(self, "base", None))

    def log(self, msg):
        line = f"{time.strftime('%H:%M:%S')}  {msg}"
        with self.lock:
            self.log_lines.append(line)
            with open(paths.STATE / "events.log", "a", encoding="utf-8") as f:
                f.write(line + "\n")

    def rec(self, addr):
        with self.lock:
            return self.ledger["functions"].setdefault(addr, {"addr": addr, "status": "queued", "attempts": []})

    def spent(self):
        with self.lock:
            return sum(a.get("cost_usd") or 0 for r in self.ledger["functions"].values() for a in r.get("attempts", []))

    def check_budget(self):
        cap = self.cfg.get("budget_total_usd")
        if cap and self.spent() >= cap:
            raise job.Fatal(f"total spend ${self.spent():.2f} reached budget_total_usd ${cap:.2f} (config.json)")

    # ---------- queue ----------
    def _open(self):
        """Eligible functions not yet taken, easiest first (priority list first)."""
        return open_order(self.functions, self.ledger["functions"], self.cfg["priority"])

    def claim(self, w, addr=None, current=True):
        """Atomically pick (and reserve) the next function for worker w.

        Preference: the priority list, then the worker's current system, then a system no other worker is in,
        then anything. Within each group, easiest first. current=False (a prefetch): the worker keeps showing the
        function it works on; w.claimed_prev keeps the reserved function's status from before."""
        with self.lock:
            if addr is None:
                cands = self._open()
                if not cands:
                    return None
                busy = {x.system for x in self.workers.values() if x is not w and x.system}
                pri = [a for a in cands if a in self.cfg["priority"]]
                mine = [a for a in cands if w.system and self.system_of.get(a) == w.system]
                free = [a for a in cands if self.system_of.get(a) not in busy]
                addr = (pri or mine or free or cands)[0]
            w.system = self.system_of.get(addr)
            w.claimed_prev = self.ledger["functions"].get(addr, {}).get("status")
            self.rec(addr)["status"] = "waiting"
            if current:
                w.set_phase(addr, "claimed")
        self.save()
        return addr

    def queue_preview(self, n=8):
        return [{"addr": a, "tier": self.functions[a]["tier"], "score": self.functions[a]["score"],
                 "insns": self.functions[a]["insns"], "system": self.system_of.get(a)} for a in self._open()[:n]]

    # ---------- control ----------
    def busy(self):
        return bool(self.workers)

    def set_loop(self, enabled):
        with self.lock:
            self.ledger["loop"] = bool(enabled)
        self.save()

    def start(self, count=1, addr=None):
        """Start `count` new workers (or one worker on a specific address)."""
        cap = int(self.cfg.get("max_workers", 8))
        build_prune.maybe_sweep(self.cfg, self.log)  # by age and size, when due (a daemon thread)
        with self.lock:
            if addr:
                addr = paths.norm_addr(addr)
                if addr not in self.functions:
                    raise RuntimeError(f"{addr} is not a function to decompile (catalog, game ranges or "
                                       "extra_functions)")
                st = self.ledger["functions"].get(addr, {}).get("status")
                if st in ACTIVE:
                    raise RuntimeError(f"{addr} is already being worked on")
                count = 1
            count = max(0, min(int(count), cap - len(self.workers)))
            if count == 0:
                raise RuntimeError(f"already at the worker limit ({cap}, max_workers in config.json)")
            self.check_budget()
            for _ in range(count):
                w = Worker(self, self.next_id, addr)
                self.next_id += 1
                self.workers[w.id] = w
                w.thread = threading.Thread(target=w.run, daemon=True, name=f"worker-{w.id}")
                w.thread.start()
        self.log(f"started {count} worker(s)" + (f" on {addr}" if addr else ""))

    def requeue(self, addrs, note):
        """Put finished functions back in the queue (after a checker change). Active ones are left alone."""
        done = []
        with self.lock:
            for a in addrs:
                a = paths.norm_addr(a)
                r = self.ledger["functions"].get(a)
                if not r or r.get("status") in ACTIVE or r.get("status") == "queued":
                    continue
                r["requeued"] = f"{time.strftime('%Y-%m-%d %H:%M')}: was {r['status']}; {note}"
                r["status"] = "queued"
                r.pop("matched_file", None)
                m = paths.MATCHED / f"{a}.c"
                if m.exists():  # matched/ only holds C that passes the current checker; the job judges this first
                    (paths.ROOT / "matched_stale").mkdir(exist_ok=True)
                    os.replace(m, paths.ROOT / "matched_stale" / f"{a}.c")
                done.append(a)
        self.save()
        self.log(f"requeued {len(done)} function(s): {note}")
        return done

    def requeue_stale_skips(self):
        """At `serve`: requeue the finished functions whose blocker kind a landing fixed after they were judged
        (target.json blocker_kinds "fixed_at", core/stale_skips.py). Returns the addresses requeued."""
        from . import stale_skips
        ok = {a for a, f in self.functions.items() if f["tier"] != "excluded"}  # never hardware or system ops
        notes = stale_skips.stale(self.ledger["functions"], self.cfg.get("blocker_kinds") or [], ok)
        return [a for note, addrs in stale_skips.by_note(notes).items() for a in self.requeue(addrs, note)]

    def stop_worker(self, wid):
        w = self.workers.get(int(wid))
        if w:
            w.stop_flag.set()
            self.log(f"[W{w.id}] stop requested")

    def stop_all(self, reason="stopped by user"):
        for w in list(self.workers.values()):
            w.stop_reason = reason
            w.stop_flag.set()
        self.log("stop requested for all workers")

    def run_one(self, addr):
        """Synchronous single investigation (CLI)."""
        w = Worker(self, 0)
        self.workers[0] = w
        busylog.event(busylog.of(w), "+")
        try:
            addr = self.claim(w, addr)
            status = job.investigate(self, w, addr)
            build_prune.after_job(self.cfg, addr, self.log, self.ledger["functions"])
            return status
        finally:
            busylog.event(busylog.of(w), "-")
            self.workers.pop(0, None)

    # ---------- reporting ----------
    def overview(self):
        funcs = self.functions
        eligible = sum(1 for f in funcs.values() if f["tier"] != "excluded")
        # only rows of current functions count: a removed function's leftover row is not progress
        st = collections.Counter(r["status"] for a, r in self.ledger["functions"].items() if a in funcs)
        matched = [a for a, r in self.ledger["functions"].items() if r["status"] == "matched" and a in funcs]
        ex = self.extras  # counted in every total below, and apart here (project.json "extra_functions")
        extra = {"extra_functions": len(ex), "extra_eligible": sum(1 for a in ex if funcs[a]["tier"] != "excluded"),
                 "extra_matched": sum(1 for a in matched if a in ex)} if ex else {}
        return extra | {
            "game_functions": len(funcs) - len(ex), "eligible": eligible, "sdk_functions": self.sdk_count,
            "matched": st["matched"], "failed": st["failed"], "skipped": st["skipped"], "errors": st["error"],
            "remaining": eligible - st["matched"] - st["failed"] - st["skipped"] - st["error"],
            "bytes_matched": sum(funcs[a]["bytes"] for a in matched),
            "bytes_total": sum(f["bytes"] for f in funcs.values()),
            "tiers": dict(collections.Counter(f["tier"] for f in funcs.values())),
            "matched_by_tier": dict(collections.Counter(funcs[a]["tier"] for a in matched)),
            "cost_usd": round(self.spent(), 4), "budget_usd": self.cfg.get("budget_total_usd"),
            "retire_pending": self.retire_pending, **self.proof_counts(matched),
        }

    def proof_counts(self, matched):
        """verified / matched_low_coverage / weak_harness among the matched functions (core/proof.py). States come
        from the harness summaries once per server run (then from job.finish at each match)."""
        todo = [a for a in matched if a not in self.proof_states]
        if todo:
            try:
                for a, row in proof.scan(paths.ROOT, todo, self.cfg).items():
                    self.proof_states[a] = row["state"]
            except Exception as e:  # noqa: BLE001 - a report, never a reason not to serve
                self.log(f"proof scan failed: {e}")
                return {}
        st = collections.Counter(self.proof_states.get(a) for a in matched)
        return {"verified": st[proof.VERIFIED], "matched_low_coverage": st[proof.LOW], "weak_harness": st[proof.WEAK]}

    def state(self):
        attempt_keys = ("n", "verdict", "summary", "cost_usd", "duration_s", "tokens_in", "tokens_out", "turns",
                        "denials", "tamper", "killed", "final_message", "model", "effort", "thinking_tokens")
        with self.lock:
            hist = sorted(self.ledger["functions"].values(), key=lambda r: r.get("started", ""), reverse=True)
            workers = [{"id": w.id, "system": w.system, "cost": round(w.cost, 4), "done": w.done,
                        "stopping": w.stop_flag.is_set(), **(w.current or {})} for w in self.workers.values()]
            return {
                "project": self.cfg.get("name"), "overview": self.overview(), "loop": self.ledger.get("loop", False), "busy": self.busy(),
                "workers": workers, "usage": self.usage.view(), "watcher": self.watcher.view(), "queue": self.queue_preview(), "log": list(self.log_lines)[-150:],
                "systems": systems.summary(self.systems, self.functions, self.ledger["functions"]),
                "history": [{k: v for k, v in r.items() if k != "attempts"} | {
                    "attempt_count": len(r.get("attempts", [])),
                    "attempts": [{k: a.get(k) for k in attempt_keys} for a in r.get("attempts", [])],
                    "features": self.functions.get(r["addr"], {})} for r in hist[:80]],
                "config": {k: self.cfg.get(k) for k in ("model", "max_attempts", "stall_limit", "attempt_timeout_s",
                                                         "attempt_budget_usd", "vectors_dev", "vectors_hidden",
                                                         "workers", "max_workers", "budget_total_usd", "effort")},
            }

    def agent_prompt(self, addr):
        return brief.agent_prompt(self, addr)
