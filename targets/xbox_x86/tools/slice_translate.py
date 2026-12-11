"""The slice judge, step 1: translate every function of a workspace, choose its vectors, and write the job that the
C runner, the Ghidra answer key and our own reference (xbref) all read. Stand-alone: the kit's own judge path needs
the oracle scripts of docs/XBOX_X86_TARGET.md.

usage: python slice_translate.py WORKSPACE OUT [--plant NAME] [--sample N] [--only ADDR,ADDR|@FILE] [--procs N]
Writes OUT/c/ADDR.c for each translated function (with --only or --sample: the chosen ones only), OUT/translate.json
(every function: translated or the blockers, vector statistics, time), OUT/job.txt and OUT/mem.bin. Every translated
function is in the job. --sample N keeps every Nth function (a trial run); --only keeps the listed ones (hex, a comma
list or @FILE with one per line). --plant NAME translates one instruction wrongly on purpose (lift.PLANTS): only the
planted-fault check uses it.

Job lines per function: F addr; I addr kind defined undefined read (the body's instructions and their flag effects;
kind 1: a shift by CL, 2: a direct call, 3: an indirect call or jump, 5: a repeated compare or scan); T target purge
(direct callees: the argument bytes each removes); S site purge (the same per indirect call site); then per vector
optional P addr bytes (memory pokes), optional X (32 xmm lane words), and V index, 7 registers (eax ecx edx ebx ebp
esi edi), flags, 16 stack words above the return address, 8 scripted call results. Vectors: ../xbref/vectors.py.
A function that uses x87 has a Y line per vector (control word, then se and sig of each entry value, st0 first), and a
third field on T and S lines where the callee changes the x87 stack depth. job_key.txt is the job without the x87
functions: it is what the Ghidra answer key runs.
"""
import argparse
import collections
import json
import multiprocessing
import os
import pathlib
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "translator"))
sys.path.insert(0, str(HERE.parent))
from xbref import machine, vectors  # noqa: E402
from xbx86 import func, lift, workspace  # noqa: E402

WS = MACH = OPTS = None


def _init(ws_dir, plant, opts):
    global WS, MACH, OPTS
    WS, OPTS = workspace.Workspace(ws_dir), opts
    lift.PLANT = plant
    MACH = machine.Machine(WS.buf, WS.base, vectors.mem_image())


def job_lines(res, fn, vecs):
    w = res.walk
    yield "F %08x" % res.addr
    for a in sorted(w.insns):
        kind, d, u, rd = res.flags[a]
        ins = w.insns[a]
        if ins.mn in ("call", "jmp") and ins.ops[0][0] != "j":
            kind = 0 if getattr(ins, "table", None) is not None else 3
        elif ins.mn == "call":
            kind = 2
        yield "I %x %x %x %x %x" % (a, kind, d, u, rd)
    for t, p in sorted(fn.purge.items()):
        yield "T %x %x" % (t, p or 0) + (" %d" % fn.fdelta["T", t] if fn.fdelta.get(("T", t)) else "")
    for s, p in sorted(fn.sites.items()):
        yield "S %x %x" % (s, p or 0) + (" %d" % fn.fdelta["S", s] if fn.fdelta.get(("S", s)) else "")
    for i, v in enumerate(vecs):
        yield from v.lines(i)


def _one(addr):
    t = time.perf_counter()
    res = func.translate(WS, addr)
    f = WS.functions[addr]
    rec = dict(name=f["names"][0], lib=f["lib"], section=f["section"], insns=len(res.walk.insns),
               blockers=res.blockers, translated=res.c is not None, ms=round(1000 * (time.perf_counter() - t), 3))
    job = None
    if res.c is not None and OPTS["vectors"] and (OPTS["only"] is None or addr in OPTS["only"]):
        t = time.perf_counter()
        fn = machine.Fn(addr, res.walk.insns, res.purges, res.sites, res.fdeltas)
        guessed = sum(1 for p in (*fn.purge.values(), *fn.sites.values()) if p is None)
        vecs, st = vectors.generate(MACH, fn, addr, pool=OPTS["pool"], xmm=res.uses_xmm, fp=res.uses_x87)
        rec.update(in_job=True, x87=res.uses_x87, vectors=len(vecs), guessed_purge=guessed, gen=dict(st),
                   vec_ms=round(1000 * (time.perf_counter() - t), 2))
        job = "\n".join(job_lines(res, fn, vecs))
    return addr, rec, res.c, job


def run(ws_dir, out_dir, plant=None, sample=1, vecs=True, only=None, pool=False, procs=None):
    ws = workspace.Workspace(ws_dir)
    out = pathlib.Path(out_dir)
    (out / "c").mkdir(parents=True, exist_ok=True)
    for f in (out / "c").glob("*.c"):
        f.unlink()
    if sample > 1:
        only = set(ws.starts[::sample]) if only is None else only
    opts = dict(vectors=vecs, only=only, pool=pool)
    procs = procs or max(1, min(10, (os.cpu_count() or 2) - 2))
    funcs, t0 = {}, time.perf_counter()
    with open(out / "job.txt", "w", encoding="ascii", newline="\n") as job, \
            open(out / "job_key.txt", "w", encoding="ascii", newline="\n") as key:
        def take(results):
            for addr, rec, c, text in results:
                if c is not None and (only is None or addr in only):
                    (out / "c" / ("%08x.c" % addr)).write_text(c, encoding="utf-8")
                if text:
                    job.write(text + "\n")
                    if not rec.get("x87"):  # Ghidra's x87 model ignores the control word: xbref alone judges those
                        key.write(text + "\n")
                funcs["%08x" % addr] = rec
        if procs == 1:
            _init(str(ws_dir), plant, opts)
            take(map(_one, ws.starts))
        else:
            with multiprocessing.Pool(procs, _init, (str(ws_dir), plant, opts)) as p:
                take(p.imap(_one, ws.starts, 16))
    secs = time.perf_counter() - t0
    (out / "mem.bin").write_bytes(vectors.mem_image())
    tr = [r for r in funcs.values() if r["translated"]]
    inj = [r for r in tr if r.get("in_job")]
    gen = collections.Counter()
    for r in inj:
        gen.update(r["gen"])
    summary = dict(functions=len(funcs), translated=len(tr), in_job=len(inj), plant=plant, sample=sample,
                   wall_s=round(secs, 1), translate_ms_per_function=round(sum(r["ms"] for r in funcs.values()) / max(1, len(funcs)), 3),
                   vector_ms_per_function=round(sum(r["vec_ms"] for r in inj) / max(1, len(inj)), 2),
                   vectors=sum(r["vectors"] for r in inj), base_valid=gen["base"], edge_vectors=gen["edge"],
                   repairs=gen["repairs"], generation_runs=gen["runs"], goals=gen["goals"],
                   guessed_purges=sum(r["guessed_purge"] for r in inj),
                   no_valid_vector=sum(1 for r in inj if not r["gen"].get("base") and not r["gen"].get("edge")),
                   invalid_runs={k[5:]: n for k, n in gen.most_common() if k.startswith("why: ")},
                   instructions=sum(r["insns"] for r in funcs.values()),
                   instructions_translated=sum(r["insns"] for r in tr))
    (out / "translate.json").write_text(json.dumps(dict(summary=summary, functions=funcs)), encoding="utf-8")
    return summary, funcs


def blockers(funcs):
    """Ranked work order: (blocker, functions it blocks, functions it alone blocks, its instructions)."""
    blocked, alone, count = collections.Counter(), collections.Counter(), collections.Counter()
    for r in funcs.values():
        for k, n in r["blockers"].items():
            blocked[k] += 1
            count[k] += n
        if len(r["blockers"]) == 1:
            alone[next(iter(r["blockers"]))] += 1
    return [(k, v, alone[k], count[k]) for k, v in blocked.most_common()]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("workspace")
    ap.add_argument("out")
    ap.add_argument("--plant", choices=lift.PLANTS)
    ap.add_argument("--sample", type=int, default=1)
    ap.add_argument("--procs", type=int)
    ap.add_argument("--only")
    ap.add_argument("--top", type=int, default=30)
    a = ap.parse_args()
    only = None
    if a.only:
        text = pathlib.Path(a.only[1:]).read_text(encoding="utf-8") if a.only.startswith("@") else a.only
        only = {int(x, 16) for x in text.replace(",", " ").split() if not x.startswith("#")}
    summary, funcs = run(a.workspace, a.out, a.plant, a.sample, only=only, procs=a.procs)
    print(json.dumps(summary, indent=1))
    for k, v, alone, n in blockers(funcs)[:a.top]:
        print("%5d functions (%4d alone) %6d instructions  %s" % (v, alone, n, k))
    return 0


if __name__ == "__main__":
    sys.exit(main())
