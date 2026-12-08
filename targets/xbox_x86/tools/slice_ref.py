"""The slice judge's second answer key: runs the ORIGINAL code of every function of a job in xbref, our own
reference interpreter (../xbref), and writes the same record the Ghidra answer key writes.

usage: python slice_ref.py WORKSPACE OUT [--job F] [--to F] [--procs N]      OUT/job.txt -> OUT/ref.txt
It reads the job like the other executors do: the vectors are the written ones, nothing is regenerated. A vector
that faults (memory outside the regions, a divide fault, a step or call limit, an undefined flag read) is BAD.
"""
import argparse
import multiprocessing
import os
import pathlib
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "translator"))
sys.path.insert(0, str(HERE.parent))
from xbref import machine, vectors  # noqa: E402,F401
from xbx86 import func, workspace  # noqa: E402

WS = MACH = None


def blocks(path):
    cur = None
    with open(path, encoding="ascii") as fh:
        for ln in fh:
            if ln[0] == "F":
                if cur:
                    yield cur
                cur = [ln.rstrip()]
            elif cur is not None and ln[0] in "TSPXVY":
                cur.append(ln.rstrip())
    if cur:
        yield cur


def _init(ws_dir, mem_path):
    global WS, MACH
    WS = workspace.Workspace(ws_dir)
    MACH = machine.Machine(WS.buf, WS.base, pathlib.Path(mem_path).read_bytes())


def _run(block):
    addr = int(block[0].split()[1], 16)
    w = func.walk(WS, addr, WS.limit(addr))
    purge, sites, pokes, xmm, out, cov = {}, {}, {}, None, [block[0]], set()
    fdel, fp = {}, None
    fn = None
    for ln in block[1:]:
        t = ln.split()
        if t[0] == "T":
            purge[int(t[1], 16)] = int(t[2], 16)
            if len(t) > 3:
                fdel["T", int(t[1], 16)] = int(t[3])
        elif t[0] == "S":
            sites[int(t[1], 16)] = int(t[2], 16)
            if len(t) > 3:
                fdel["S", int(t[1], 16)] = int(t[3])
        elif t[0] == "P":
            a = int(t[1], 16)
            for i, b in enumerate(bytes.fromhex(t[2])):
                pokes[a + i] = b
        elif t[0] == "X":
            xmm = [int(x, 16) for x in t[1:]]
        elif t[0] == "Y":
            y = [int(x, 16) for x in t[1:]]
            fp = [y[0], [(y[i], y[i + 1]) for i in range(1, len(y), 2)]]
        else:
            x = [int(v, 16) for v in t[1:]]
            fn = fn or machine.Fn(addr, w.insns, purge, sites, fdel)
            v = machine.Vec(x[1:8], x[8], x[9:25], x[25:33], pokes, xmm, fp)
            pokes, xmm, fp = {}, None, None
            try:
                MACH.run(fn, v)
                out += MACH.result(x[0])
                cov |= MACH.hit
            except machine.Fault as f:
                out.append("V %d BAD %s" % (x[0], f.why))
    out.append("N %d %d" % (len(cov), len(w.insns)))
    return "\n".join(out)


def run(ws_dir, out_dir, job=None, to=None, procs=None):
    out = pathlib.Path(out_dir)
    from xbref import x87_check
    x87_check.quick()  # the x87 answer key agrees with its second oracle, or no reference is written
    t0 = time.perf_counter()
    n = 0
    procs = procs or max(1, min(10, (os.cpu_count() or 2) - 2))
    with multiprocessing.Pool(procs, _init, (str(ws_dir), str(out / "mem.bin"))) as p, \
            open(to or out / "ref.txt", "w", encoding="ascii", newline="\n") as fh:
        for text in p.imap(_run, blocks(job or out / "job.txt"), 16):
            fh.write(text + "\n")
            n += 1
    return dict(functions=n, ref_s=round(time.perf_counter() - t0, 1))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("workspace")
    ap.add_argument("out")
    ap.add_argument("--job")
    ap.add_argument("--to")
    ap.add_argument("--procs", type=int)
    a = ap.parse_args()
    print(run(a.workspace, a.out, a.job, a.to, a.procs))
    return 0


if __name__ == "__main__":
    sys.exit(main())
