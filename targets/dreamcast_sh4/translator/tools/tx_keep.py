"""dp_judge's translation step (tx_setup, tx_one, tx_procs), and --keep-translation: a function whose translation inputs
are as when its C was written is not translated again (its wd/ADDR.c is reused byte for byte).

The translation key (TxKeep.key) holds everything the translator path reads, read 2026-11-30:
- every file of translator/sh4translate/ and this file and dp_judge.py (tx_one's glue);
- the five options (dp_judge opts: discover, simplify, nocomments, sp_input, compact): two change the C, not the folder;
- core/verdict_memo.judge_stamp(): core/*.py (paths, ret_reg), target.json (TargetFacts), the config (project.json's
  spin_waits, written_code, fpscr_sz_from_caller; binary_path), state/fr0_results.txt (ret_reg.listed);
- state/function_bodies.txt (tx_setup's entries and ranges), state/branch_sleds.tsv (its sleds) and the binary's bytes
  (Image): none is in the stamp;
- the function's harness/ADDR/meta.json (blocks, signature, fr0 as the judge reads it);
- env SH4_FMAC_TWO_ROUNDINGS (sh4translate/translate.py:136) and SH4_CFG_CHECK (cfgstruct.py:1223, 1234), and the
  Python version.
A JSON-lines file beside the memo (MEMO.tx) holds {addr, tkey, sha256} of each C written; a function is kept when its
tkey is recorded and wd/ADDR.c still has that sha256. The judge's memo is untouched: its key is still taken from the C.
Built-in check: one kept function in KEEP_CHECK_EVERY (at least one, a different set each run) is translated again in
the parent and must equal the file, or the run stops before judging (an input nobody listed shows up within a few runs).

Nearest existing: core/verdict_memo.RawPass - it keys a judge verdict on the C's bytes, so it can only be asked after
translating; this keys the translation on its inputs, outside core/ so the judge's stamp does not move.
"""
import concurrent.futures as cf
import hashlib
import json
import os
import pathlib
import random
import sys
import threading
import time

TX_STALL_S = 120  # --translate-procs: no worker result for this long fails the functions still out (ERROR rows)
TX_CHECK_EVERY = 50  # --translate-procs: one function in this many is translated again in the parent, must be equal
KEEP_CHECK_EVERY = 50  # --keep-translation: one kept function in this many is translated again, must equal its file
TX_ENV = ("SH4_FMAC_TWO_ROUNDINGS", "SH4_CFG_CHECK")  # the env reads that change the translator's output
_TX = {}  # per process: the translator's inputs, built once by tx_setup
HERE = pathlib.Path(__file__).resolve()


def tx_setup(dp, opts):
    """The translator's inputs, built once per process from the mirror (DECOMP_PROJECT): the parent's and each
    --translate-procs worker's, the same way. opts: discover, simplify, nocomments, sp_input, compact."""
    if str(dp) not in sys.path:
        sys.path.insert(0, str(dp))
    from core import paths, ret_reg
    from sh4translate.jumptab import sleds_of
    import sh4translate.translate  # noqa: F401  (fold_p0.ce below)
    from sh4translate.translate import Image, TargetFacts, spin_ranges, sz_from_caller, written_code
    cfg = paths.config()
    # a Windows CE program's window form of its addresses (project.json ce_user_window), as the contract's
    # targets/dreamcast_sh4/translate.py sets it: without it the judge's C differed from what the port compiles (Rune
    # Jade's 0x000xxxxx jump tables and calls)
    sys.modules["sh4translate.translate"].fold_p0.ce = bool(cfg.get("ce_user_window"))
    tj = json.loads((paths.TARGET / "target.json").read_text(encoding="utf-8"))
    facts = TargetFacts.from_target_json(tj)
    entries, ranges = set(), {}
    fb = paths.STATE / "function_bodies.txt"
    if fb.exists():
        lines = fb.read_text().splitlines()
        entries = {int(ln.split()[0], 16) for ln in lines if ln.strip()}
        for ln in lines:
            if len(ln.split()) == 3:
                e, lo, hi = (int(x, 16) for x in ln.split())
                ranges.setdefault(e, []).append((lo, hi))
    _TX.update(opts=opts, facts=facts, img=Image(cfg["binary_path"].read_bytes(), facts.image_base, facts.little),
               entries=entries, ranges=ranges, spins=spin_ranges(cfg), written=written_code(cfg),
               sz1=sz_from_caller(cfg), fr0_listed=ret_reg.listed(paths.STATE), sleds=sleds_of(paths.STATE))
    return _TX


def tx_one(a):
    """(seconds, C text, None) or (seconds, None, ("NOTRANSLATE", why)) for one address: the translation dp_judge's
    one() judges (tx_setup first in this process)."""
    from core import paths, ret_reg
    from sh4translate.translate import Signature, TranslateError, compact, translate_function
    t, o = _TX, _TX["opts"]
    t0 = time.time()
    meta = ret_reg.judged(paths.read_json(paths.HARNESS / a / "meta.json"), t["fr0_listed"], a)  # as the judge reads it
    try:
        body = [(int(lo, 16), int(hi, 16)) for lo, hi in meta.get("blocks", [])]
        if o["discover"]:
            body = None
        passes = (None if o["simplify"] == "all" else () if o["simplify"] == "none"
                  else tuple(o["simplify"].split(",")))
        src = translate_function(t["img"], int(a, 16), Signature.from_meta(meta), t["facts"], body or None,
                                 entries=t["entries"], comments=not o["nocomments"], simplify=passes,
                                 ranges=t["ranges"].get(int(a, 16)), spin=t["spins"].get(int(a, 16)),
                                 sp_input=o["sp_input"], written=t["written"], sz_from_caller=int(a, 16) in t["sz1"],
                                 sleds=t["sleds"].get(int(a, 16)))
    except TranslateError as e:
        return time.time() - t0, None, ("NOTRANSLATE", str(e))
    if o["compact"]:
        src = compact(src, helper_min=1)
    return time.time() - t0, src, None


def tx_procs(addrs, jobs, dp, opts, wd, stall=TX_STALL_S):
    """--translate-procs: every address translated in `jobs` processes, the parent writing wd/ADDR.c. Returns
    {addr: (seconds, why or None)}. A worker that dies, raises or gives no result for `stall` seconds leaves an
    ERROR row for each function still out, said once (never a silent skip). One address in TX_CHECK_EVERY, a different
    set each run, is translated again here and must be byte-equal, or the run stops."""
    got, pending = {}, {}
    if not addrs:
        return got
    ex = cf.ProcessPoolExecutor(jobs, initializer=tx_setup, initargs=(dp, opts))
    try:
        pending = {ex.submit(tx_one, a): a for a in addrs}
        while pending:
            done, _ = cf.wait(pending, timeout=stall, return_when=cf.FIRST_COMPLETED)
            if not done:
                break
            for f in done:
                a = pending.pop(f)
                try:
                    tt, src, why = f.result()
                except Exception as e:  # noqa: BLE001  (a worker that died: BrokenProcessPool)
                    got[a] = (0.0, ("ERROR", f"translate worker: {e!r}"[:300]))
                    continue
                if src is not None:
                    (wd / f"{a}.c").write_text(src, encoding="utf-8", newline="\r\n")  # as dp_judge: the same bytes on every OS
                got[a] = (tt, why)
    finally:
        if pending:
            for pr in list((getattr(ex, "_processes", None) or {}).values()):  # this pool's own children only
                pr.kill()
        ex.shutdown(wait=not pending, cancel_futures=True)
    for a in pending.values():
        got[a] = (0.0, ("ERROR", f"translate worker: no result in {stall} s"))
    bad = sorted(a for a, (_, w) in got.items() if w and w[0] == "ERROR")
    if bad:
        print(f"dp_judge --translate-procs: {len(bad)} functions have no translation from a worker (ERROR rows), "
              f"first {bad[:5]}", flush=True)
    ok = sorted(a for a, (_, w) in got.items() if w is None)
    for a in random.Random().sample(ok, min(len(ok), max(1, len(ok) // TX_CHECK_EVERY))):
        if tx_one(a)[1] != (wd / f"{a}.c").read_text(encoding="utf-8"):
            raise SystemExit(f"dp_judge --translate-procs: {a} translated in a worker differs from the same function "
                             "translated here: the translator keeps state between functions. Stopping before judging.")
    return got


def _sha(p):
    try:
        return hashlib.sha256(p.read_bytes()).hexdigest()
    except OSError:
        return None


class TxKeep:
    """--keep-translation: MEMO.tx's lines, the shared part of the key taken once per run, and the record."""

    def __init__(self, memo_path, opts, judge_py):
        from core import paths, verdict_memo
        self.path, self.lock, self.kept = pathlib.Path(str(memo_path) + ".tx"), threading.Lock(), []
        self.seen = {}
        if self.path.is_file():
            for ln in self.path.read_text(encoding="utf-8").splitlines():
                if ln.strip():
                    r = json.loads(ln)
                    self.seen[(r["addr"], r["tkey"])] = r["sha256"]
        tr = HERE.parents[1] / "sh4translate"
        h = hashlib.sha256(f"translation 1 python {sys.version}\n".encode())
        verdict_memo._files(h, "translator", sorted((q for q in tr.rglob("*") if q.is_file()
                                                     and "__pycache__" not in q.parts),
                                                    key=lambda q: q.relative_to(tr).as_posix()))
        verdict_memo._files(h, "glue", [HERE, pathlib.Path(judge_py).resolve()])
        h.update(f"opts {json.dumps(opts, sort_keys=True)}\njudge {verdict_memo.judge_stamp()}\n".encode())
        verdict_memo._files(h, "state", [paths.STATE / "function_bodies.txt", paths.STATE / "branch_sleds.tsv"])
        h.update(f"binary {_sha(pathlib.Path(paths.config()['binary_path']))}\n".encode())
        h.update(("env " + json.dumps({k: os.environ.get(k) for k in TX_ENV}, sort_keys=True) + "\n").encode())
        self.base = h.hexdigest()

    def key(self, a):
        from core import paths
        return hashlib.sha256(f"{self.base} {a} meta {_sha(paths.HARNESS / a / 'meta.json')}\n".encode()).hexdigest()

    def reuse(self, a, wd):
        """True when wd/ADDR.c is the C the translator would write now (its key recorded, its bytes the same)."""
        want = self.seen.get((a, self.key(a)))
        if want is not None and _sha(wd / f"{a}.c") == want:
            self.kept.append(a)
            return True
        return False

    def record(self, addrs, wd):
        """One line per function whose C was written (translated) this run."""
        lines = []
        for a in addrs:
            s = _sha(wd / f"{a}.c")
            if s is not None:
                lines.append(json.dumps({"addr": a, "tkey": self.key(a), "sha256": s}) + "\n")
        with self.lock, self.path.open("a", encoding="utf-8") as f:
            f.writelines(lines)

    def check(self, wd):
        """The built-in check: a sample of the kept C translated again here; a difference stops the run."""
        kept = sorted(set(self.kept))
        pick = random.Random().sample(kept, min(len(kept), max(1, len(kept) // KEEP_CHECK_EVERY)))
        for a in pick:
            if tx_one(a)[1] != (wd / f"{a}.c").read_text(encoding="utf-8"):
                raise SystemExit(f"dp_judge --keep-translation: {a} kept, but translating it now gives other C: the "
                                 "translation key misses an input the translator reads. Stopping before judging.")
        return len(pick)
