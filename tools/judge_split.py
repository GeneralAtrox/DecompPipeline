"""judge_split.py: several judge processes for one tools/translate_backlog.py run (--procs N, config "judge_procs").

One judge process tops out near 360 functions/min on laptop2 with its CPUs a third busy: its per-function Python work
(keys, parsing, the build's bookkeeping) shares one interpreter lock. This splits the function list into N parts (every
Nth function, so slow and fast ones spread), runs N translate_backlog children of jobs/N threads each (--child) and
merges what they report back into the one run's: each child writes its --rows lines to a file of its own and this process
forwards them to the --rows file (tools/rows_check.append, under a cross-process lock) as the child produces them
(a run killed part way keeps them), and at the end the parent writes the --json rows, the --history line,
state/translator_verdicts.json and the summary, as one process would. With --follow the parent reads the list file
and hands each arriving function to the children in turn.

Built-in check: the merged rows hold every function asked exactly once (list runs) or no function twice (--follow);
otherwise the run stops with the addresses, before anything is merged. A child that exits non-zero stops the run too.
With --record every child holds the ledger and saves it with core/filelock.save_rows (the per-row merge the parallel
`decomp.py investigate` runs rely on); config "ledger_save_s" above 0 keeps N children from rewriting it at every pass.

Nearest existing: tools/wave_game.py Run.pool - runs whole commands N at a time with a STOP and RAM guard and keeps
their exit codes; it does not split one function list or merge per-function rows, JSON and verdicts back into one run.
"""
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import threading
import time

import rows_check


def shares(jobs, n):
    """Each child's thread count: jobs spread over n children, at least 1 each."""
    return [max(1, jobs // n + (1 if i < jobs % n else 0)) for i in range(n)]


def run(a, tb, paths, translate_stage, addrs):
    """translate_backlog's report for a.procs children; addrs: the list run's functions (None with --follow)."""
    cfg = paths.config()
    st, why = translate_stage.settings(cfg)
    if st is None:
        sys.exit(f"translator stage is off for this workspace: {why}")
    n = max(1, min(a.procs, a.jobs, len(addrs) if addrs is not None else a.procs) or 1)
    from core import check
    from core import ccdriver  # the shared runtime objects once, before N children race to make them (as report)
    ccdriver.warm(cfg)
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dp_split_"))
    sink, procs, rows_out = threading.Lock(), [], pathlib.Path(a.rows) if a.rows else None
    feeds = [tmp / f"follow_{i}.txt" for i in range(n)]
    child_rows = [tmp / f"rows_{i}.tsv" for i in range(n)]
    base = [sys.executable, str(tb.TOOL / "tools" / "translate_backlog.py"), "--project", a.project, "--child",
            "--procs", "1"] + (["--record"] if a.record else []) + (["--keep", a.keep] if a.keep else [])

    def pump(p):  # the children's output is only log text: their rows travel in files (forward)
        for line in p.stdout:
            with sink:
                sys.stdout.write(line)
                sys.stdout.flush()

    offs = [0] * n

    def forward():  # each child's --rows file, whole lines only, to the run's --rows file under the cross-process lock
        for i, f in enumerate(child_rows):
            try:
                data = f.read_bytes()[offs[i]:]
            except OSError:
                continue
            end = data.rfind(b"\n") + 1
            if end:
                rows_check.append(rows_out, data[:end].decode("utf-8"))
                offs[i] += end

    def feed():  # --follow: each arriving function to the next child, then END to all
        k = 0
        for x in tb.follow(pathlib.Path(a.follow), paths):
            with open(feeds[k % n], "a", encoding="utf-8", newline="\n") as f:
                f.write(x + "\n")
            k += 1
        for p in feeds:
            with open(p, "a", encoding="utf-8", newline="\n") as f:
                f.write("END\n")

    t0 = time.monotonic()
    try:
        pumps = []
        for i, j in enumerate(shares(a.jobs, n)):
            if addrs is None:
                feeds[i].write_text("", encoding="utf-8")
                src = ["--follow", str(feeds[i])]
            else:
                (lst := tmp / f"only_{i}.txt").write_text("".join(x + "\n" for x in addrs[i::n]), encoding="utf-8")
                src = ["--only", f"@{lst}"]
            p = subprocess.Popen(base + src + ["--jobs", str(j), "--json", str(tmp / f"part_{i}.json")]
                                 + ["--rows", str(child_rows[i])], cwd=tb.TOOL,
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, text=True,
                                 encoding="utf-8", errors="replace")
            procs.append(p)
            pumps.append(threading.Thread(target=pump, args=(p,), daemon=True))
            pumps[-1].start()
        if addrs is None:
            threading.Thread(target=feed, daemon=True).start()
        while rows_out is not None and any(p.poll() is None for p in procs):
            forward()  # a run killed part way keeps the rows so far
            time.sleep(0.5)
        rcs = [p.wait() for p in procs]
        for t in pumps:
            t.join(60)
        if rows_out is not None:
            forward()
    except BaseException:
        for p in procs:  # only the children this run started, by their own PIDs
            paths.kill_tree(p)
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    total = round(time.monotonic() - t0, 1)
    import json
    rows = []
    for i in range(n):
        f = tmp / f"part_{i}.json"
        rows += json.loads(f.read_text(encoding="utf-8"))["rows"] if f.is_file() else []
    shutil.rmtree(tmp, ignore_errors=True)
    bad = [(i, rc) for i, rc in enumerate(rcs) if rc != 0]
    if bad:
        sys.exit(f"translate_backlog: judge process(es) {bad} (index, exit code) failed; see their lines above")
    seen, twice = set(), []
    for r in rows:
        if r["addr"] in seen:
            twice.append(r["addr"])
        seen.add(r["addr"])
    lost = sorted(set(addrs) - seen) if addrs is not None and not tb.spot_stop.requested() else []  # a taken-back server leaves the rest
    if twice or lost:
        sys.exit(f"translate_backlog: merged rows wrong: {len(lost)} lost {lost[:8]}, {len(twice)} twice {twice[:8]}")
    order = {x: k for k, x in enumerate(addrs or [])}
    rows.sort(key=lambda r: order.get(r["addr"], len(order)))
    tb.summarise(a, paths, translate_stage, st, rows, total, addrs or [], f"{a.jobs} jobs in {n} processes")
    if addrs is None and tb.spot_stop.requested():
        tb.spot_stop.SKIPPED += 1  # a --follow run: its children stopped at the request
    tb.spot_stop.finish("translate_backlog", len(rows), len(addrs) if addrs else None)
    return rows


if __name__ == "__main__":
    sys.exit("judge_split is run by tools/translate_backlog.py --procs N")
