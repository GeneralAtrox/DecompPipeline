"""Runs the Ghidra answer key (ghidra_scripts/XbOracle.java) on a slice job, split over several headless
processes, on the machine it is started on. Heavy: start it on a build machine through tools/jobreg.py.

usage: python answer_key.py --ghidra HOME --image image.bin --base 0x10000 --job job.txt --mem mem.bin
                            --out expected.txt --work DIR [--procs N] [--timeout S]
The job is split by function into N parts of about equal size; each part gets its own Ghidra project under --work
(deleted afterwards) and imports the image as raw bytes with no analysis. The first process starts alone, so the
script is compiled once. Every process is bounded: at the timeout its tree is stopped by the process id this tool
started. Ghidra refuses a project path with an element starting with "."; the project is then reached through a
junction under %LOCALAPPDATA%/DecompPipeline/ghidra_links (the kit's own way, core/paths._ghidra_base), removed at
the end, so the files stay under --work. Prints one summary line per part and the total; exit 1 when a part gave no result.
"""
import argparse
import hashlib
import os
import pathlib
import shutil
import subprocess
import sys
import time


def split(job, n):
    blocks, cur = [], []
    with open(job, encoding="ascii") as fh:
        for ln in fh:
            if ln[0] == "F" and cur:
                blocks.append(cur)
                cur = []
            cur.append(ln)
    if cur:
        blocks.append(cur)
    parts = [[] for _ in range(n)]
    size = [0] * n
    for b in sorted(blocks, key=len, reverse=True):
        k = size.index(min(size))
        parts[k].append(b)
        size[k] += len(b)
    return [sorted(p, key=lambda b: b[0]) for p in parts if p]


def main():
    ap = argparse.ArgumentParser()
    for k in ("--ghidra", "--image", "--job", "--mem", "--out", "--work"):
        ap.add_argument(k, required=True)
    ap.add_argument("--base", default="0x10000")
    ap.add_argument("--procs", type=int, default=4)
    ap.add_argument("--timeout", type=int, default=780)
    a = ap.parse_args()
    work = pathlib.Path(a.work)
    work.mkdir(parents=True, exist_ok=True)
    scripts = pathlib.Path(__file__).resolve().parents[1] / "ghidra_scripts"
    bat = pathlib.Path(a.ghidra) / "support" / ("analyzeHeadless.bat" if os.name == "nt" else "analyzeHeadless")
    parts = split(a.job, a.procs)
    link = None
    if os.name == "nt" and any(e.startswith(".") for e in work.resolve().parts):
        link = pathlib.Path(os.environ["LOCALAPPDATA"]) / "DecompPipeline" / "ghidra_links" / (
            "xbkey-" + hashlib.sha1(str(work.resolve()).lower().encode()).hexdigest()[:8])
        link.parent.mkdir(parents=True, exist_ok=True)
        if not link.exists():
            subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(work.resolve())], capture_output=True, timeout=30)
        assert link.is_dir(), "no junction to the work folder: %s" % link
    t0, procs = time.time(), []

    def start(k):
        d = work / ("p%d" % k)
        shutil.rmtree(d, ignore_errors=True)
        (d / "proj").mkdir(parents=True)
        (d / "job.txt").write_text("".join(ln for b in parts[k] for ln in b), encoding="ascii")
        log = open(d / "log.txt", "w", encoding="utf-8", errors="replace")
        cmd = [*(["cmd", "/c"] if os.name == "nt" else []), str(bat), str((link or work) / ("p%d" % k) / "proj"), "xb%d" % k, "-import", a.image, "-processor", "x86:LE:32:default",
               "-loader", "BinaryLoader", "-loader-baseAddr", a.base, "-noanalysis", "-scriptPath", str(scripts),
               "-postScript", "XbOracle.java", str(d / "job.txt"), a.mem, str(d / "expected.txt"), "-deleteProject"]
        procs.append((k, d, subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL), log))

    start(0)
    while time.time() - t0 < 120 and procs[0][2].poll() is None and not (work / "p0" / "expected.txt").exists():
        time.sleep(2)
    for k in range(1, len(parts)):
        start(k)
    ok = True
    for k, d, p, log in procs:
        try:
            p.wait(timeout=max(1, a.timeout - (time.time() - t0)))
        except subprocess.TimeoutExpired:
            subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True)
            print("part %d: stopped at the timeout" % k)
            ok = False
        log.close()
    with open(a.out, "w", encoding="ascii", newline="\n") as out:
        for k, d, p, log in procs:
            text = (d / "log.txt").read_text(encoding="utf-8", errors="replace")
            line = [ln for ln in text.splitlines() if "XbOracle:" in ln]
            exp = d / "expected.txt"
            if not line or not exp.exists():
                ok = False
                errs = [ln.strip() for ln in text.splitlines() if "ERROR" in ln or "Exception" in ln or "error:" in ln]
                print("part %d: no result; %s" % (k, " | ".join(errs[:4])[:900] or " | ".join(text.splitlines()[-6:])[-600:]))
                continue
            print("part %d: %s" % (k, line[-1].split("XbOracle:")[1].strip()))
            out.write(exp.read_text(encoding="ascii"))
    for k, d, p, log in procs:
        shutil.rmtree(d, ignore_errors=True)
    if link is not None:
        os.rmdir(link)  # the junction only; the work folder stays
    print("answer_key: %d parts, %.0f s, %s" % (len(parts), time.time() - t0, "complete" if ok else "INCOMPLETE"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
