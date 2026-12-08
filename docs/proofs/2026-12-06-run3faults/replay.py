"""Replays the Linux server's recorded memory samples (runs 2 and 3, 2026-12-06) through core/admit's limiter, this checkout's
and a given commit's (the code the runs had), and prints what each would have admitted and how low memory would go.

    py -3.12 docs/proofs/2026-12-06-run3faults/replay.py EVIDENCE_DIR [--old COMMIT] [--work DIR]

EVIDENCE_DIR holds evidence2/ (run 2: server_sampler.txt) and evidence3/ (run 3: server_sampler_A/B.txt, server_workers_A/B.txt).
The workers file gives, about once a minute and per game, the Ghidra JVMs, their summed RSS and the largest; each game's
workers are made up as one at the largest and the rest equal, and core/admit.look() computes the reservation from them with
memory() answering the recorded MemAvailable. Judge jobs: JOB_MB each, at least one per game (the floor), at most the cores
per game; the jobs the run really had (the old rule) are in its recorded available memory, so the new rule's are swapped in
for them. Workers admitted but not started (pending tokens): the JVMs that appear before the next sample. The fall over a
job's life: the fastest fall of recorded available memory around a reading, over intervals where no JVM started.

Nearest existing: tools/batch_summary.py and the evidence's analysis scripts - they summarise a run's results; none
replays the limiter's decisions on recorded memory.
"""
import argparse
import importlib.util
import json
import pathlib
import re
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
TOTAL, CORES, GB = 30.8 * 1024, 16, 1024.0
LIFE = {"dc": 1.44, "x360": 1.1}  # measured judge job length on the server: 41.7 a job-minute (DC), 53 a minute on one job (X360)


def load_admit(name, src):
    import core  # noqa: F401  (the package the module's relative imports resolve in)
    spec = importlib.util.spec_from_loader("core." + name, loader=None)
    mod = importlib.util.module_from_spec(spec)
    mod.__package__ = "core"
    exec(compile(src, f"core/{name}.py", "exec"), mod.__dict__)
    return mod


def sampler(path):
    out = []
    for ln in pathlib.Path(path).read_text(encoding="utf-8").splitlines():
        m = re.match(r"(\d\d):(\d\d):(\d\d) .*memavail_gb=([\d.]+) java=(\d+)", ln)
        if m:
            out.append((int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3]), float(m[4]) * GB, int(m[5])))
    return out


def workers(path):
    out = []
    for ln in pathlib.Path(path).read_text(encoding="utf-8").splitlines():
        parts = ln.split(" | ")
        h = re.match(r"(\d\d):(\d\d):(\d\d)", parts[0])
        if not h:
            continue
        games = {}
        for p in parts[1:]:
            m = re.match(r"(\S+) j=(\d+) rss=(\d+)M max=(\d+)M", p)
            if m:
                games[m[1]] = (int(m[2]), float(m[3]), float(m[4]))
        out.append((int(h[1]) * 3600 + int(h[2]) * 60 + int(h[3]), games))
    return out


def replay(mod, samp, work, heap, life, d):
    """Per workers sample: (avail as replayed, reserved, jobs, extra workers admissible, stranded) under mod's rule."""
    rows = []
    mod._xmx.clear()
    mod._grow.update(prev=None, rates=[]) if hasattr(mod, "_grow") else None
    for t, games in work:
        k = min(range(len(samp)), key=lambda i: abs(samp[i][0] - t))
        near = samp[k]
        if abs(near[0] - t) > 90 or not games:
            continue
        avail = near[1]
        # how fast available memory fell around this reading, over intervals where no JVM started (a start was admitted
        # as a token before it, pending below, which the jobs leave alone)
        fall = max([(samp[i - 1][1] - samp[i][1]) / max(1, samp[i][0] - samp[i - 1][0]) for i in (k, k + 1)
                    if 0 < i < len(samp) and samp[i][2] <= samp[i - 1][2]] or [0.0])
        starts = max(0, samp[k + 1][2] - near[2]) if k + 1 < len(samp) else 0  # JVMs that start before the next reading
        mem, pid = {}, 1000
        for n, rss, big in games.values():
            for i in range(n):
                pid += 1
                mem[pid] = big if i == 0 else (rss - big) / max(1, n - 1)
                mod._xmx[pid] = heap if hasattr(mod, "_heap") else heap + mod.OVERHEAD_MB
        mod.memory = lambda a=avail: (TOTAL, a)
        pending = starts * (heap + (mod.overhead(d) if hasattr(mod, "overhead") else mod.OVERHEAD_MB))
        s = mod.look(d, mem, pending, 0, now=float(t))
        keep, reserved, g = s["keep_mb"], s["reserved_mb"], len(games)
        old_jobs = max(g, min(CORES * g, g + int(max(0.0, avail - reserved - keep) // 400)))  # what the run had (old rule)
        base = avail + old_jobs * 400  # memory with no judge job running
        if hasattr(mod, "_grow"):  # the new rule: jobs wait only on the growth within one job
            soon = min(reserved, s.get("pending_mb", 0.0) + s.get("grow_mb_s", 0.0) * life)
            jobs = max(g, min(CORES * g, int(max(0.0, base - keep - soon) // 400)))
            stranded = min(soon - min(soon, pending), max(0.0, base - keep))
        else:  # pending is about to be used: not stranded
            jobs, stranded = old_jobs, min(reserved - min(reserved, pending), max(0.0, base - keep))
        size = heap + (mod.overhead(d) if hasattr(mod, "overhead") else mod.OVERHEAD_MB)
        now_avail = base - jobs * 400
        extra = int(max(0.0, now_avail - reserved - keep) // size)
        lag = now_avail - max(0.0, fall) * life  # the fastest recorded fall in available memory, over one job's life
        rows.append((t, now_avail, lag, reserved, jobs, extra, stranded, keep))
    return rows


def say(label, rows):
    if not rows:
        return print(f"{label}: no samples")
    low = min(rows, key=lambda r: r[1])
    lag = min(r[2] for r in rows)
    med = lambda xs: sorted(xs)[len(xs) // 2]  # noqa: E731
    print(f"{label}: {len(rows)} samples; lowest available {low[1] / GB:.2f} GB (buffer {low[7] / GB:.2f}), "
          f"{lag / GB:.2f} GB after the fastest recorded fall over one job's life; reserved median {med([r[3] for r in rows]) / GB:.1f} "
          f"max {max(r[3] for r in rows) / GB:.1f} GB; stranded from judging median {med([r[6] for r in rows]) / GB:.1f} "
          f"max {max(r[6] for r in rows) / GB:.1f} GB; judge jobs median {med([r[4] for r in rows])} "
          f"(sum {sum(r[4] for r in rows)}); workers admissible beyond those running median {med([r[5] for r in rows])}")


def run2(samp, ceiling, keep, grown=854.0):
    """Run 2: every worker may reach `grown` (the most one was seen at). The limiter keeps the sum of ceilings plus what
    else runs within total - keep, so the workers it lets live are at most cap; the lowest available is with all grown."""
    others = min(TOTAL - a - n * grown for _, a, n in samp if n)  # the least the rest of the machine used (a lower bound)
    others = max(0.0, others)
    cap = int((TOTAL - keep - others) // ceiling)
    low = min(TOTAL - others - min(n, cap) * grown for _, a, n in samp)
    return cap, low, others


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("evidence")
    ap.add_argument("--old", default="b5eb9e07")
    ap.add_argument("--work", default=None)
    a = ap.parse_args()
    ev = pathlib.Path(a.evidence)
    old = load_admit("admit_old", subprocess.run(["git", "show", f"{a.old}:core/admit.py"], cwd=ROOT, capture_output=True,
                                                 text=True, check=True).stdout)
    new = load_admit("admit_new", (ROOT / "core" / "admit.py").read_text(encoding="utf-8"))
    base = pathlib.Path(a.work or tempfile.mkdtemp(prefix="replay-"))
    keep = max(new.KEEP_MB_MIN, TOTAL * new.KEEP_SHARE)
    for tag, sfile, wfile, heaps, life in (
            ("run 3, four Dreamcast games", "server_sampler_A.txt", "server_workers_A.txt", (512, 512), LIFE["dc"]),
            ("run 3, Puzzle Quest 2", "server_sampler_B.txt", "server_workers_B.txt", (2048, 1024), LIFE["x360"])):
        samp, work = sampler(ev / "evidence3" / sfile), workers(ev / "evidence3" / wfile)
        if "Puzzle" in tag:
            work = [(t, {k: v for k, v in g.items() if k == "PuzzleQuest2"}) for t, g in work]
        else:
            work = [(t, {k: v for k, v in g.items() if k != "PuzzleQuest2"}) for t, g in work if t < 16 * 3600]
        for label, mod, heap in (("old", old, heaps[0]), ("new", new, heaps[1])):
            d = base / f"{tag[:5]}-{label}-{heap}".replace(" ", "")
            d.mkdir(parents=True, exist_ok=True)
            say(f"{tag}, {label} rule (heap {heap} MB)", replay(mod, samp, work, heap, life, d))
    s2 = sampler(ev / "evidence2" / "server_sampler.txt")
    print(f"run 2 as recorded (reservation ended 120 s after a start): lowest available {min(a for _, a, _ in s2) / GB:.1f} GB, "
          f"buffer {keep / GB:.1f} GB")
    for label, ceiling in (("old rule, lifelong headroom at 512+300", 812.0), ("new rule, 512+measured overhead", 512.0 + new.OVERHEAD_MB)):
        cap, low, others = run2(s2, ceiling, keep)
        print(f"run 2 replayed, {label}: at most {cap} workers (the rest of the machine at least {others / GB:.2f} GB), "
              f"all grown to 854 MB: lowest available {low / GB:.1f} GB against the {keep / GB:.1f} GB buffer "
              f"({'above' if low >= keep else 'BELOW'})")
    print(json.dumps({"work": str(base)}))


if __name__ == "__main__":
    main()
