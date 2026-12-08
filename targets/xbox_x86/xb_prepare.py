"""The kit's prepare for an original Xbox workspace (core/target_hooks prepare and prepare_batch, through hooks.py):
packets/ADDR and harness/ADDR made from the translator's walk and our own reference, without Ghidra's TcPrepare.

Per function: the translator walks it (xbx86/func.translate). A walk that refuses is the kit's refusal: meta.json
only, "unsupported" = the translator's first blocker, "notranslate": true (tools/translate_backlog.py reports it
NOTRANSLATE with that reason), no vectors. Otherwise xbref chooses the vectors by running the original (xbref/vectors:
seeded starts, pointer repair, edge vectors): the development set from the kit's seed (core/ghidra.vector_seed) and
the hidden set from another seed, the same choice on an independent draw, so overfitting the visible set fails as on
the other targets. A function whose dev count is raised (state/vectors.json: wave_game's one wider re-prepare) keeps
both sets of the first draw (the seed without DP_SEED_OFFSET) and adds to each the wide draw's (vectors.generate pool,
on the offset seed) up to the raised count: a superset, so a vector valid before stays valid. Built-in check: each
vector the first draw alone makes valid is valid in the wide job too (oracle_summary.json "first_draw"). Both sets go
into one job block, dev first: oracle_summary.json "dev_count" says where the hidden set starts. xbref runs every vector (slice_ref) and writes expected.txt; a vector counts as valid by
slice_compare's rules. A function with no valid vector in a set is the kit's "could not produce" (never a PASS).

The Ghidra answer key is an optional second reference: with config "xb_ghidra_key" "auto" (target.json) and a machine
whose config has "ghidra_home", prepare_batch runs tools/answer_key.py once over the batch's non-x87 functions
(Ghidra's x87 model ignores the control word: xbref alone is the x87 key), bounded by paths.run_bounded, and each
harness gets expected_ghidra.txt. "off", or no Ghidra: "references": ["xbref"], and the check says xbref alone.

prepare_batch does the work of a list in a pool of processes and stages each function's files under
state/xb_staged/ADDR; prepare(addr) then moves them in when their oracle stamp is today's, else does the one function.
Nearest existing: core/ghidra.prepare - its harness is Ghidra's TcPrepare output, and no TcPrepare exists for x86;
tools/kit_judge.py made harnesses only inside its own batch judge, outside the kit's prepare (removed: the kit route replaces it).
"""
import collections
import json
import multiprocessing
import os
import pathlib
import shutil
import sys
import threading

HERE = pathlib.Path(__file__).resolve().parent
for _p in (HERE / "tools", HERE / "translator", HERE):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import kit_harness  # noqa: E402
import slice_compare  # noqa: E402

HIDDEN_SALT = 0x48494445  # the hidden set's seed is the dev seed xor this
WIDE_SALT = 0x57494445  # the wide draw's seed when no seed offset is set
STAGED = "xb_staged"
_P = {}
_LOCK = threading.Lock()


def _init(ws_dir):
    """This process's workspace and machines (the generator's and the reference's), and xbref's x87 self-check."""
    from xbref import machine, vectors, x87_check
    from xbx86 import workspace
    import slice_ref
    ws = workspace.Workspace(ws_dir)
    mem = vectors.mem_image()
    slice_ref.WS, slice_ref.MACH = ws, machine.Machine(ws.buf, ws.base, mem)
    x87_check.quick()  # the x87 answer key agrees with its second oracle, or no reference is written
    _P.update(root=str(ws_dir), ws=ws, gen=machine.Machine(ws.buf, ws.base, mem), mem=mem)


def asm_text(res):
    """packets/ADDR/asm.txt: the walk's instructions, bytes and decoding, and any blocker."""
    buf, base = _P["ws"].buf, _P["ws"].base
    out = ["; %08x: %d instructions" % (res.addr, len(res.walk.insns))]
    out += ["; not translated: %s (x%d)" % (k, n) for k, n in sorted(res.blockers.items())]
    for a in sorted(res.walk.insns):
        i = res.walk.insns[a]
        out.append("%08x  %-24s %s %s" % (a, buf[a - base:a - base + i.size].hex(), i.mn or "?", i.ops))
    return "\n".join(out) + "\n"


def _generate(fn, seed, res):
    return __import__("xbref.vectors").vectors.generate(_P["gen"], fn, seed, pool=False, xmm=res.uses_xmm, fp=res.uses_x87)


def widen(res, fn, a, sets, wseed, count, stats):
    """The wide draw's vectors added to each set (dev, hidden) up to count, after the first draw's, which stay first.
    It runs on a copy of fn: a callee's purge or x87 result it guesses does not change the first draw's job."""
    from xbref import machine, vectors
    fw = machine.Fn(a, res.walk.insns, fn.purge, fn.sites, fn.fdelta)
    for vs, sd in zip(sets, (wseed, wseed ^ HIDDEN_SALT)):
        more, st = vectors.generate(_P["gen"], fw, sd, pool=True, xmm=res.uses_xmm, fp=res.uses_x87)
        if st.get("base", 0) + st.get("edge", 0):  # none valid: its starting vectors would add nothing
            vs.extend(more[:max(0, count - len(vs))])
        stats.update({k: v for k, v in st.items() if isinstance(v, int)})


def make_one(job):
    """One function in this process: {addr, name, asm, why} for a refusal, else also job and ref texts, the dev count,
    x87 and the generator's statistics; a widened one also "narrow": (dev, hidden, ref) of its first draw alone."""
    addr, seed, wseed, count, wide = job
    import collections
    from xbref import machine
    from xbx86 import func
    import slice_ref
    import slice_translate
    ws, a = _P["ws"], int(addr, 16)
    res = func.translate(ws, a)
    rec = dict(addr=addr, name=(ws.functions[a].get("names") or [""])[0], asm=asm_text(res))
    if res.c is None:
        return dict(rec, why=res.why)
    fn = machine.Fn(a, res.walk.insns, res.purges, res.sites, res.fdeltas)
    dev, st = _generate(fn, seed, res)
    hid, st2 = _generate(fn, seed ^ HIDDEN_SALT, res)
    gen = collections.Counter({k: v for k, v in st.items() if isinstance(v, int)})
    gen.update({k: v for k, v in st2.items() if isinstance(v, int)})
    narrow = None
    if wide:
        lines0 = list(slice_translate.job_lines(res, fn, dev + hid))
        narrow = (len(dev), len(hid), slice_ref._run([ln for ln in lines0 if ln[0] in "FTSPXVY"]) + "\n")
        widen(res, fn, a, (dev, hid), wseed, count, gen)
    lines = list(slice_translate.job_lines(res, fn, dev + hid))
    ref = slice_ref._run([ln for ln in lines if ln[0] in "FTSPXVY"])
    return dict(rec, why=None, job="\n".join(lines) + "\n", ref=ref + "\n", ndev=len(dev), nhid=len(hid),
                x87=res.uses_x87, gen=dict(gen), narrow=narrow)


def _work(job):
    if _P.get("root") != job[5]:
        _init(job[5])
    return make_one(job[:5])


def _make_all(cfg, addrs, procs=None):
    """{addr: make_one result} for addrs: in this process for one, else in a pool of processes."""
    from core import ghidra, paths
    root = str(paths.ROOT)
    jobs = []
    for a in addrs:  # a raised count: the first draw on the seed without an offset, the wide one on the offset seed
        count = ghidra.dev_vectors(cfg, a)
        wide = count > int(cfg["vectors_dev"])
        seed = ghidra.vector_seed(a, {}) if wide else ghidra.vector_seed(a)
        wseed = ghidra.vector_seed(a) if ghidra.vector_seed(a) != seed else seed ^ WIDE_SALT
        jobs.append((a, seed, wseed, count, wide, root))
    procs = procs or max(1, min(int(cfg.get("xb_prepare_procs") or 10), (os.cpu_count() or 2) - 2, len(jobs)))
    if procs <= 1:
        with _LOCK:
            return {j[0]: _work(j) for j in jobs}
    with multiprocessing.Pool(procs) as pool:
        return {r["addr"]: r for r in pool.imap_unordered(_work, jobs, 4)}


def ghidra_key(cfg, made):
    """{addr: Ghidra's record} of the non-x87 functions in made, or {} (off, no Ghidra here, or nothing to key)."""
    from core import paths
    if str(cfg.get("xb_ghidra_key", "auto")) != "auto" or not cfg.get("ghidra_home"):
        return {}
    todo = [r for r in made.values() if r.get("job") and not r["x87"]]
    if not todo:
        return {}
    work = paths.BUILD / "xb_key"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    (work / "job.txt").write_text("".join(r["job"] for r in todo), encoding="ascii", newline="\n")
    cmd = [sys.executable, str(HERE / "tools" / "answer_key.py"), "--ghidra", str(cfg["ghidra_home"]),
           "--image", str(paths.ROOT / "image.bin"), "--base", hex(json.loads((paths.ROOT / "image.json").read_text())["base"]),
           "--job", str(work / "job.txt"), "--mem", str(mem_file()), "--out", str(work / "expected.txt"),
           "--work", str(work / "parts"), "--procs", str(int(cfg.get("xb_ghidra_procs") or 4))]
    rc, out, reason = paths.run_bounded(cmd, int(cfg.get("xb_ghidra_timeout_s") or 840), cwd=str(work))
    got = kit_harness.blocks(work / "expected.txt") if (work / "expected.txt").is_file() else {}
    shutil.rmtree(work, ignore_errors=True)
    if rc != 0 or reason:  # a part that gave no result leaves those functions to xbref alone, and they say so
        print(f"xb_prepare: Ghidra answer key incomplete ({reason or rc}): {out.strip().splitlines()[-1:] or ''}")
    return got


def mem_file():
    """state/xb_mem.bin: the scratch and painted stack image every executor starts from (written when it differs)."""
    from core import paths
    from xbref import vectors
    f, mem = paths.STATE / "xb_mem.bin", vectors.mem_image()
    if not f.is_file() or f.read_bytes() != mem:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(mem)
    return f


def summarise(r, gtext):
    """oracle_summary.json of one made function: the valid vectors per set by slice_compare's rules."""
    R = slice_compare.parse_text(r["ref"])[r["addr"]]
    E = slice_compare.parse_text(gtext)[r["addr"]] if gtext else R
    notes = collections.Counter()
    v = slice_compare.judge_vectors(E["v"], R["v"], None, notes)
    n, total = r["ndev"], r["ndev"] + r["nhid"]
    ok = set(v["counted"])
    cov = R["cov"] or (0, 0)
    return dict(dev_valid=sum(1 for i in ok if i < n), hidden_valid=sum(1 for i in ok if i >= n), dev_tried=n,
                hidden_tried=total - n, dev_count=n, references=["xbref"] + (["ghidra"] if gtext else []),
                refdis=len(v["refdis"]), refdis_first=v["refdis"][0] if v["refdis"] else None,
                invalid=dict(v["bad"].most_common()), insns_hit_all=cov[0], insns_total=cov[1], x87=r["x87"],
                xbref_alone=dict(notes), generator={k: c for k, c in r["gen"].items() if not k.startswith("why: ")},
                first_draw=first_draw(r, R, n))


def first_draw(r, R, n):
    """A widened function's first draw alone: tried and valid per set (xbref's validity), or None. Built-in check: every
    vector valid there is valid at its place in the wide job (first-draw dev i at i, hidden j at n + j)."""
    if not r.get("narrow"):
        return None
    n1d, n1h, ref0 = r["narrow"]
    R0 = slice_compare.parse_text(ref0)[r["addr"]]
    ok0 = set(slice_compare.judge_vectors(R0["v"], R0["v"], None, collections.Counter())["counted"])
    okw = set(slice_compare.judge_vectors(R["v"], R["v"], None, collections.Counter())["counted"])
    lost = [i for i in sorted(ok0) if (i if i < n1d else n + i - n1d) not in okw]
    assert not lost, "xb_prepare %s: the wide draw lost valid vectors of the first draw %s" % (r["addr"], lost[:6])
    return dict(dev_tried=n1d, hidden_tried=n1h, dev_valid=sum(1 for i in ok0 if i < n1d),
                hidden_valid=sum(1 for i in ok0 if i >= n1d))


def stage(cfg, made, keys, stamper):
    """Each made function's packet and harness files under state/xb_staged/ADDR, stamped."""
    from core import paths
    oracle = kit_harness.oracle_hash()
    for addr, r in made.items():
        d = paths.STATE / STAGED / addr
        shutil.rmtree(d, ignore_errors=True)
        meta = dict(addr=addr, name=r["name"], signature=kit_harness.SIGNATURE % addr, unsupported=None, callees=[],
                    params=[], uninit_stack=[], xb_oracle=oracle, oracle_stamp=stamper.today(addr))
        files = {"asm.txt": r["asm"]}
        if r["why"]:
            meta.update(unsupported=r["why"], notranslate=True)
        else:
            g = keys.get(addr)
            summary = summarise(r, g)
            meta["references"] = summary["references"]
            files.update({"vectors.txt": r["job"], "expected.txt": r["ref"],
                          "oracle_summary.json": json.dumps(summary, indent=1)})
            if g:
                files["expected_ghidra.txt"] = g
        files["meta.json"] = json.dumps(meta, indent=1)
        kit_harness.write(d, files)


def _stamper(cfg):
    from core import oracle_fresh
    with _LOCK:
        if "stamper" not in _P:
            _P["stamper"] = oracle_fresh.Stamper(cfg)
        return _P["stamper"]


def prepare_batch(cfg, addrs):
    """The work of every function of addrs, staged (core/target_hooks prepare_batch: tools/prepare_list.py's list)."""
    if not addrs:
        return
    mem_file()
    made = _make_all(cfg, addrs)
    stage(cfg, made, ghidra_key(cfg, made), _stamper(cfg))


def prepare(cfg, addr, on_line=None):
    """(meta, summary) of addr, made now unless prepare_batch staged it with today's stamp (core/target_hooks prepare)."""
    from core import paths
    stamper = _stamper(cfg)
    d = paths.STATE / STAGED / addr
    meta = paths.read_json(d / "meta.json")
    if not meta or meta.get("oracle_stamp") != stamper.today(addr):
        mem_file()
        made = _make_all(cfg, [addr], procs=1)
        stage(cfg, made, ghidra_key(cfg, made), stamper)
    pk, h = paths.PACKETS / addr, paths.HARNESS / addr
    for old in (pk, h):
        shutil.rmtree(old, ignore_errors=True)
    pk.mkdir(parents=True)
    os.replace(d / "asm.txt", pk / "asm.txt")
    h.parent.mkdir(parents=True, exist_ok=True)
    os.replace(d, h)
    if on_line:
        on_line(f"xb_prepare {addr}: " + ("unsupported: " + str(paths.read_json(h / "meta.json").get("unsupported"))
                                          if not (h / "oracle_summary.json").is_file() else "harness written"))
    return paths.read_json(h / "meta.json"), paths.read_json(h / "oracle_summary.json")
