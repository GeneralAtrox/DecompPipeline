"""Translates every catalogue function of an original Xbox workspace with xbx86, in bounded worker processes, for the
port kit (gen_xbox_x86.py translate). Each worker loads the workspace once; each function's C goes to OUT/c/ADDR.c
(rewritten only when it changed) and its row to OUT/translate.json: "ok", or "refused" / "crash" with the reason.
Rows are kept while the translator's sources are unchanged (their hash is the file's "rev"); a new revision
translates everything again.

Nearest existing: targets/gamecube_ppc/translator/tools/compile_all.py - it runs the GameCube translator's command
per function and builds each one; xbx86 is a library call (func.translate), and the port builds all of them at once.
"""
import concurrent.futures
import hashlib
import json
import os
import pathlib
import sys
import time

TR = pathlib.Path(__file__).resolve().parents[2] / "translator"
sys.path.insert(0, str(TR))
_WS = None
_OUT = None


def rev():
    h = hashlib.sha1()
    for p in sorted((TR / "xbx86").glob("*.py")):
        h.update(p.name.encode() + p.read_bytes())
    sj = os.environ.get("XBX86_SETJMP", "")  # the setjmp call sites change what a port translation is
    return h.hexdigest()[:12] + ("p" if os.environ.get("XBX86_PORT") == "1" else "") + (
        hashlib.sha1(sj.encode()).hexdigest()[:4] if sj else "")


def _init(ws_dir, out):
    global _WS, _OUT
    from xbx86 import workspace
    _WS, _OUT = workspace.Workspace(ws_dir), pathlib.Path(out)


def _one(a):
    from xbx86 import func
    try:
        r = func.translate(_WS, a)
    except Exception as e:  # a translator crash is that function's row, not the run's end
        return a, "crash", f"{type(e).__name__}: {e}"[:300]
    if r.c is None:
        return a, "refused", r.why
    p = _OUT / "c" / f"{a:08x}.c"
    if not p.exists() or p.read_text(encoding="utf-8") != r.c:
        p.write_text(r.c, encoding="utf-8")
    return a, "ok", ""


def translate_all(ws_dir, out, jobs, log=print, salt=""):
    from xbx86 import workspace
    out = pathlib.Path(out)
    (out / "c").mkdir(parents=True, exist_ok=True)
    starts = workspace.Workspace(ws_dir).starts
    old, rv = out / "translate.json", rev() + salt
    have = json.loads(old.read_text(encoding="utf-8")) if old.exists() else {}
    rows = have.get("rows", {}) if have.get("rev") == rv else {}
    todo = [a for a in starts if f"{a:08x}" not in rows]
    t0 = time.time()
    if todo:
        with concurrent.futures.ProcessPoolExecutor(jobs, initializer=_init, initargs=(str(ws_dir), str(out))) as ex:
            for i, (a, st, why) in enumerate(ex.map(_one, todo, chunksize=24)):
                rows[f"{a:08x}"] = {"status": st, "why": why}
                if (i + 1) % 1000 == 0:
                    log(f"  translated {i + 1}/{len(todo)} ({time.time() - t0:.0f} s)", flush=True)
    keep = {f"{k}.c" for k, r in rows.items() if r["status"] == "ok"}
    for p in (out / "c").glob("*.c"):
        if p.name not in keep:
            p.unlink()
    old.write_text(json.dumps({"rev": rv, "rows": rows}, indent=0), encoding="utf-8")
    st = {}
    for r in rows.values():
        st[r["status"]] = st.get(r["status"], 0) + 1
    log(f"translated {len(todo)} of {len(rows)} functions in {time.time() - t0:.0f} s (translator {rv}): {st}", flush=True)
    return rows
