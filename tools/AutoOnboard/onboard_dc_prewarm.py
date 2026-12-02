"""Dreamcast boot judge pre-warm (autoonboard.py, default on): while the translate stage runs, judge the harnesses
it has finished in port form, in small background batches, so that the boot stage's own judge pass (onboard_dc_boot
judge_port_form: dp_judge --sp-input --all --memo) finds their PASSes kept instead of judging them cold.

Only the memo is filled. Each batch is Boot's judge command plus `--only @LIST --part 0/1 --jobs 2`: `--part 0/1` names
its results file `..._all_part0of1.json`, never Boot's own, and that file is deleted after the batch, so the boot stage's
`unjudged()` still sees every new harness and its final `--all --memo` pass always runs, unchanged. What stays is
memo.jsonl, memo.jsonl.tx and translated_sp/*/ADDR.c, each keyed by the harness bytes (core/verdict_memo.key): a harness
re-prepared after its batch gets another key and is judged again by the final pass. A batch that exits non-zero (a
harness changed under it: harness_link.Guard.check) is left to the final pass, not an error of the stage.

Which functions: the rows of state/wave_game_translate.tsv (translate_backlog --follow writes one when wave_game.Feed
has fed a function whose harness is final), with a harness, not yet pre-warmed. Design and proof:
.work/checklist-1129/boot-overlap-review.md section 4, P2 in boot-prewarm-p2.md. Default on; off = the parent run.

DP_BOOT_PREWARM_WAKE=S (unset: WAKE_S, 600): a batch every S seconds (at least 30) in place of every 10 minutes. What
is left for the boot stage's final pass is the harnesses finished since the last batch, judged there cold after the
translate stage ends, and a batch still running when it ends is waited for; a shorter wait leaves less of both. The
rows, C files and memo keys are the same at any wait (the pre-warm only fills the memo).

Nearest existing: tools/AutoOnboard/onboard_dc_boot.py judge_port_form - the same judge command, but run once after the
translate stage and in the boot stage's results file; onboard_dc_boot.py is at its 400-line limit and the batch needs
its own results file and a background thread beside the translate stage's one bounded call.
"""
import hashlib
import json
import os
import subprocess
import sys
import threading
import time

import onboard_estimate as EST
import onboard_stages as S
from onboard_dc_boot import DP_JUDGE, MEMO, TX_DIR

WAKE_S, BATCH_S, BATCH_MAX, JOBS = 600, 900, 300, 2  # a batch every 10 minutes, bounded; 300 x 1.5 thread-s at 2 jobs
DONE = "boot_prewarm_done.txt"  # state/: addresses pre-warmed by an earlier batch (a resumed pass skips them)
WAKE_ENV = "DP_BOOT_PREWARM_WAKE"  # seconds between batches; unset = WAKE_S
LOW = 0x00004000  # BELOW_NORMAL_PRIORITY_CLASS: inherited by jobreg, bounded and the judge's own workers


def wake_seconds():
    """The wait between batches: DP_BOOT_PREWARM_WAKE seconds (at least 30), else WAKE_S."""
    v = os.environ.get(WAKE_ENV, "").strip()
    return max(30, int(v)) if v else WAKE_S


def tx_dir(ctx, ws):
    """The boot stage's judge output folder: port/game.json translator_c dir, else decomp/translated_port (as Boot)."""
    gj = ctx.project / "port" / "game.json"
    try:
        d = (json.loads(gj.read_text(encoding="utf-8")).get("translator_c") or {}).get("dir")
    except (OSError, ValueError):
        d = None
    return (gj.parent / (d or f"../decomp/{TX_DIR}")).resolve()


class Prewarm:
    """One background thread; one bounded child at a time, stopped by its recorded PID tree only."""

    def __init__(self, ctx, ws, txd, wake_s=None):
        self.ctx, self.ws, self.txd = ctx, ws, txd
        self.wake_s = wake_seconds() if wake_s is None else wake_s
        self.state = ws / "state"
        self.done_file = self.state / DONE
        self.log = S.log_path(ctx, "boot_prewarm")
        self.stop_ev, self.child = threading.Event(), None
        self.done = set(self.done_file.read_text(encoding="utf-8").split()) if self.done_file.is_file() else set()
        self.stats = {"batches": 0, "functions": 0, "left to the final pass": 0, "seconds": 0.0}
        if os.environ.get(WAKE_ENV, "").strip():  # switch off: the verdict's numbers as before
            self.stats["wake s"] = self.wake_s
        self.thread = threading.Thread(target=self.loop, name="boot-prewarm", daemon=True)

    def ready(self):
        """Fed and judged raw (a row in the translate rows), with a harness, not pre-warmed yet; in row order."""
        try:
            text = (self.state / "wave_game_translate.tsv").read_text(encoding="utf-8", errors="replace")
        except OSError:
            return []
        out, seen = [], set()
        for ln in text.splitlines():
            a = ln.split("\t", 1)[0].strip()
            if "\t" in ln and a not in seen and a not in self.done and (self.ws / "harness" / a / "meta.json").is_file():
                seen.add(a)
                out.append(a)
        return out

    def command(self, lst):
        """Boot's judge command (onboard_dc_boot.judge_port_form) plus --only @LIST --part 0/1 --jobs 2, under jobreg
        and bounded.py, as onboard_stages.run_tool builds it."""
        t = self.ctx.tool
        judge = [DP_JUDGE, "--ws", self.ws, "--out", self.txd, "--sp-input", "--all", "--memo", self.txd / MEMO,
                 "--only", f"@{lst}", "--part", "0/1", "--jobs", JOBS]
        base = [sys.executable, str(t / "tools" / "bounded.py"), str(BATCH_S), "--", sys.executable,
                str(t / judge[0]), *map(str, judge[1:])]
        return [sys.executable, str(t / "tools" / "jobreg.py"), "run", "--why",
                f"boot judge pre-warm of {self.ctx.name}: port-form PASSes into the memo beside translate", "--", *base]

    def batch(self, addrs):
        """Judge addrs into the memo; returns the child's exit code. The part results file is deleted after."""
        self.state.mkdir(parents=True, exist_ok=True)
        body = "".join(a + "\n" for a in addrs)
        lst = self.state / f"boot_prewarm_{hashlib.sha256(body.encode()).hexdigest()[:12]}.txt"
        lst.write_text(body, encoding="utf-8", newline="\n")
        cmd, t0 = self.command(lst), time.monotonic()
        self.log.parent.mkdir(parents=True, exist_ok=True)
        with open(self.log, "a", encoding="utf-8", errors="replace") as f:
            f.write(f"\n$ {subprocess.list2cmdline(map(str, cmd))}\n")
            f.flush()
            kw = {"creationflags": LOW} if os.name == "nt" else {"preexec_fn": lambda: os.nice(10)}
            self.child = subprocess.Popen(cmd, cwd=self.ctx.tool, stdout=f, stderr=subprocess.STDOUT, **kw)
            try:
                rc = self.child.wait(timeout=BATCH_S + 300)
            except subprocess.TimeoutExpired:
                self.kill()
                rc = 124
            self.child = None
        for p in self.txd.glob("results_translated_sp_*_part0of1.json"):
            p.unlink(missing_ok=True)  # never Boot's results file: unjudged() must still see these harnesses
        lst.unlink(missing_ok=True)
        dt = time.monotonic() - t0
        assert not list(self.txd.glob("results_translated_sp_*_part0of1.json")), "a pre-warm part file was left"
        self.done.update(addrs)
        with open(self.done_file, "a", encoding="utf-8", newline="\n") as f:
            f.write(body)
        self.stats["batches"] += 1
        self.stats["functions"] += len(addrs)
        self.stats["left to the final pass"] += len(addrs) if rc else 0
        self.stats["seconds"] = round(self.stats["seconds"] + dt, 1)
        with open(self.log, "a", encoding="utf-8") as f:
            f.write(f"boot prewarm: {len(addrs)} function(s), rc {rc}, {dt:.1f} s"
                    f"{' (left to the boot stage final pass)' if rc else ''}\n")
        return rc

    def kill(self):
        c = self.child
        if c is not None and c.poll() is None:  # the PID this thread started, and its tree; never by name
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(c.pid), "/T", "/F"], capture_output=True, timeout=60)
            else:
                c.kill()

    def loop(self):
        while not self.stop_ev.wait(self.wake_s):
            got = self.ready()
            for i in range(0, len(got), BATCH_MAX):
                if self.stop_ev.is_set():
                    return
                self.batch(got[i:i + BATCH_MAX])

    def start(self):
        self.thread.start()

    def stop(self):
        """No new batch; the running one ends (it is bounded); then join. A child still alive after that is killed."""
        self.stop_ev.set()
        self.thread.join(BATCH_S + 360)
        self.kill()


class Translate(EST.Translate):
    """The translate stage with the boot judge pre-warm beside it unless --boot-prewarm off."""

    def run(self, ctx):
        if getattr(ctx, "boot_prewarm", None) == "off":
            return super().run(ctx)
        ws = S.ws_of(ctx)
        pw = Prewarm(ctx, ws, tx_dir(ctx, ws))
        pw.start()
        try:
            res = super().run(ctx)
        finally:
            pw.stop()
        if isinstance(res, dict):
            res.setdefault("numbers", {})["boot prewarm"] = dict(pw.stats)
        return res
