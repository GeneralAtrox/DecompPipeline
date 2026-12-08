"""tx_share.py: one game's translate pass shared by several machines (the Game Monitor's Raw C step with more than one
machine ticked). This file is the workspace side of a share: which functions are this machine's, the hook wave_game's
translate step runs through, how the open work is dealt, and the read-only split report. Moving results between
machines is tools/tx_share_pack.py; the press that drives every machine is tools/AutoOnboard/onboard_share.py.

What a function's result reads from other functions (so what a split must respect):
- its prepare (core/ghidra.prepare) takes each callee's own harness signature into its callee records
  (core/callee_drift.adopt); a callee with no harness on that machine keeps Ghidra's signature. The harness is current
  only while every record equals the callee's harness signature (oracle_stamp.current, core/job.reusable_harness);
- its judge compares a callee's arguments at a call no record lists once that callee is matched in the ledger
  (callee_drift.signature_regs): stricter, never looser, and already order dependent on one machine;
- nothing else: catalog, binary, Ghidra install, kit and vector counts (state/vectors.json) are the same on every
  machine of a share (the helper's workspace is planted from the home workspace, tx_share_pack seed/plant).
So shares are contiguous address ranges (a module's functions call each other: few calls cross a share), and the merge
on the home machine checks every merged function and each home caller of one with reusable_harness: one that is no
longer current (a cross-share callee landed with another signature) loses its rows and is prepared and judged again
there. Measured on a real workspace by `split` below (cut calls, and how many of those Ghidra and the harness disagree).

The share file (WS/state/wave_game_share.json, written by `share` before each press): {"role": "home"|"helper",
"machine", "mine": [addr...], "others": N (functions dealt to other machines this press), "acked": pack id, "stamp"}.
wave_game's translate step then runs over `mine` only (scoped); its late pass, set-aside last tries and NOVECTORS
re-prepares are over `mine` too, so no two machines ever touch one function in a press. The home machine's step is not
done while others > 0 (st["stuck"]): their results arrive at the next press. With no share file nothing changes.

usage: python tools/tx_share.py open WS [--fn-s 60] [--late 300]   (the open work, one JSON line)
       python tools/tx_share.py share WS FILE                      (FILE: the share as JSON; written atomically)
       python tools/tx_share.py split WS --machines A,B[,C] [--weights 1,1,1]   (read only: the dry run of a deal)

Nearest existing: targets/dreamcast_sh4/translator/tools/dp_judge.py --part k/n - every n-th function of one judge run
on one machine (no prepare, no rows, nothing merged); tools/wave_game.py --only - a fixed list at the scope step, so a
share that moves between presses (a slower machine's tail dealt to a faster one) could not follow it.
"""
import argparse
import hashlib
import json
import os
import pathlib
import subprocess
import sys

TOOL = pathlib.Path(__file__).resolve().parents[1]
SHARE = "wave_game_share.json"
FN_S, LATE_S = 60, 300  # onboard_estimate.FN_S, FN_LATE_S: the route's two prepare limits


def wave():
    """tools/wave_game.py as loaded (wave_game imports this module, so it is never imported back while it loads)."""
    if "wave_game" in sys.modules:
        return sys.modules["wave_game"]
    sys.path.insert(0, str(TOOL / "tools"))
    import wave_game
    return wave_game


def read(ws):
    try:
        sh = json.loads((pathlib.Path(ws) / "state" / SHARE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    assert isinstance(sh, dict) and sh.get("role") in ("home", "helper") and isinstance(sh.get("mine"), list), sh
    return sh if sh.get("until", 0) > __import__("time").time() else None  # a share outlives its press only by minutes


def write(ws, sh):
    """The share file, stamped by its content (a new deal reopens the translate step: reopen)."""
    sh = dict(sh, mine=sorted(set(sh["mine"])))
    sh["stamp"] = hashlib.sha256(json.dumps([sh["role"], sh["mine"], sh.get("others", 0)]).encode()).hexdigest()[:16]
    p = pathlib.Path(ws) / "state" / SHARE
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(sh) + "\n", encoding="utf-8")
    os.replace(tmp, p)
    return sh


def reopen(run):
    """Run.go, before the steps (from tx_retry.reopen): a share other than the one the translate step last ran over
    reopens that step, as a translator change does."""
    sh = read(run.ws)
    stamp = sh["stamp"] if sh else None
    if stamp != run.st.get("share_stamp"):
        if run.st["steps"].pop("translate", None):
            run.log(f"translate: the share changed ({run.st.get('share_stamp')} -> {stamp}): the step runs again")
        run.st["share_stamp"] = stamp


def scoped(run, fn):
    """wave_game's translate step through the share: over this machine's functions only (module doc)."""
    def go():
        sh = read(run.ws)
        if not sh or (sh["role"] == "home" and not sh.get("others")):
            return fn()  # one machine, or the home machine with everything: the step as it always was
        full = list(run.st["scope"])
        if sh["role"] == "home":  # every row merged here, once per translator change (tx_retry.py), before its own share
            __import__("tx_retry").retry(run, getattr(run.o, "tx_chunk", 0), run.fn_seconds())
        mine = set(sh["mine"])
        run.st["scope"] = [a for a in full if a in mine]
        run.log(f"translate: {sh['role']} share on {sh.get('machine')}: {len(run.st['scope'])} of {len(full)} "
                f"functions; {sh.get('others', 0)} with the other machines")
        try:
            fn()
        finally:
            run.st["scope"] = full
        if sh["role"] == "home":
            run.st["stuck"] = (f"translate: {sh['others']} function(s) were dealt to the other machines; their results "
                               "are merged here at the next press")
    return go


def cost(cat):
    """A function's rough weight for dealing: 1, plus its size, plus 4 for a loop (the slow class, prepared at the
    late limit). Only the ratio between shares matters; each machine's measured pace corrects the weights."""
    return 1 + min(int(cat.get("insns") or 0), 4000) / 400 + (4 if int(cat.get("loops") or 0) > 0 else 0)


def catalog(ws):
    try:
        return {f["addr"]: f for f in json.loads((pathlib.Path(ws) / "state" / "catalog.json").read_text(
            encoding="utf-8")).get("functions", [])}
    except (OSError, ValueError):
        return {}


def deal(items, weights, costs):
    """{machine: [addr...]}: items (in address order) cut into contiguous runs, one per machine, each run's cost in
    proportion to the machine's weight. Disjoint and complete by construction (asserted)."""
    names = list(weights)
    total_w = sum(max(weights[m], 1e-9) for m in names)
    total_c = sum(costs.get(a, 1) for a in items) or 1
    out, i, acc, edge = {m: [] for m in names}, 0, 0.0, 0.0
    for k, m in enumerate(names):
        edge += total_c * max(weights[m], 1e-9) / total_w
        while i < len(items) and (k == len(names) - 1 or acc + costs.get(items[i], 1) / 2 <= edge):
            out[m].append(items[i])
            acc += costs.get(items[i], 1)
            i += 1
    flat = [a for m in names for a in out[m]]
    assert len(flat) == len(set(flat)) == len(items) and set(flat) == set(items), "deal lost or doubled a function"
    return out


def open_work(ws, fn_s=FN_S, late=LATE_S):
    """The functions the home machine's translate step would still touch, in scope order: not recorded at fn_s, killed
    at under the late limit (the late pass), set aside and not yet given their last try, NOVECTORS not yet widened.
    Also the scope's size and how many are recorded. Read only."""
    w, ws = wave(), pathlib.Path(ws)
    try:
        st = json.loads((ws / "state" / "wave_game.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        st = {}
    scope = st.get("scope")
    if not scope:  # no translate pass yet: the list its scope step would make (wave_game _scope, a child: no Ghidra)
        r = subprocess.run([sys.executable, "-B", str(TOOL / "tools" / "wave_game.py"), "_scope", str(ws)],
                           capture_output=True, text=True, timeout=1800, cwd=TOOL)
        if r.returncode:
            raise SystemExit(f"wave_game _scope: {r.stderr[-600:]}")
        scope = json.loads(r.stdout.strip().splitlines()[-1])
    rec, rows, trows = w.recorded(ws, st, fn_s), w.prepare_rows(ws), w.translate_rows(ws)
    tried = set(st.get("novectors_tried") or [])
    out = []
    for a in scope:
        p, t = rows.get(a), (trows.get(a) or ("",))[0]
        if a not in rec or (late > fn_s and p and p[0] == "timeout" and p[1] is not None and p[1] < late) \
                or (t == "NOVECTORS" and a not in tried):  # not recorded covers a set-aside one before its last try
            out.append(a)
    return {"open": out, "scope": len(scope), "recorded": len(rec & set(scope))}


def calls(ws):
    """{caller: [(callee, Ghidra and the harness disagreed)]} from the prepared functions' records (harness, else
    packet meta.json): the call graph as far as it is known on this machine."""
    out = {}
    for sub in ("packets", "harness"):  # the harness's records win (they carry ghidra_signature after adopt)
        root = pathlib.Path(ws) / sub
        for d in root.iterdir() if root.is_dir() else ():
            try:
                meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            out[d.name] = [(c["addr"], "ghidra_signature" in c) for c in meta.get("callees") or []
                           if isinstance(c, dict) and c.get("addr") and c["addr"] != d.name]
    return out


def split_report(ws, machines, weights=None):
    """The dry run: the scope dealt to the machines (contiguous, as a press deals it) and, for comparison, every n-th
    function (dp_judge --part's shape): sizes, costs, disjoint and complete, calls that cross a share, and how many of
    those cross calls had a record the callee's harness changed (adopt: the ones a merge may send back)."""
    cat = catalog(ws)
    try:  # the whole scope, not only its open part
        st = json.loads((pathlib.Path(ws) / "state" / "wave_game.json").read_text(encoding="utf-8"))
        scope = st.get("scope")
    except (OSError, ValueError):
        scope = None
    scope = sorted(scope or cat)
    costs = {a: cost(cat.get(a) or {}) for a in scope}
    wts = {m: (weights or {}).get(m, 1.0) for m in machines}
    g = calls(ws)
    out = {"scope": len(scope), "machines": machines, "weights": wts, "known_callers": len(g),
           "calls": sum(len(v) for v in g.values()), "adopted_calls": sum(1 for v in g.values() for _, x in v if x)}
    for how, shares in (("contiguous", deal(scope, wts, costs)),
                        ("every_nth", {m: scope[k::len(machines)] for k, m in enumerate(machines)})):
        own = {a: m for m, fs in shares.items() for a in fs}
        flat = [a for fs in shares.values() for a in fs]
        cut = [(a, c, x) for a, cs in g.items() if a in own for c, x in cs if c in own and own[c] != own[a]]
        out[how] = {"sizes": {m: len(fs) for m, fs in shares.items()},
                    "cost": {m: round(sum(costs[a] for a in fs)) for m, fs in shares.items()},
                    "slow": {m: sum(1 for a in fs if int((cat.get(a) or {}).get("loops") or 0) > 0) for m, fs in shares.items()},
                    "disjoint": len(flat) == len(set(flat)), "complete": set(flat) == set(scope),
                    "cross_calls": len(cut), "cross_callers": len({a for a, _, _ in cut}),
                    "cross_adopted": sum(1 for _, _, x in cut if x),
                    "cross_adopted_callers": len({a for a, _, x in cut if x})}
    return out


def main(argv):
    ap = argparse.ArgumentParser(prog="tx_share.py", description=__doc__.splitlines()[0])
    ap.add_argument("cmd", choices=("open", "share", "split"))
    ap.add_argument("ws")
    ap.add_argument("file", nargs="?")
    ap.add_argument("--fn-s", type=int, default=FN_S)
    ap.add_argument("--late", type=int, default=LATE_S)
    ap.add_argument("--machines", default="")
    ap.add_argument("--weights", default="")
    a = ap.parse_args(argv)
    sys.path[:0] = [str(TOOL), str(TOOL / "tools")]
    if a.cmd == "open":
        res = open_work(a.ws, a.fn_s, a.late)
    elif a.cmd == "share":
        res = write(a.ws, json.loads(pathlib.Path(a.file).read_text(encoding="utf-8")))
        res = {k: v for k, v in res.items() if k != "mine"} | {"mine": len(res["mine"])}
    else:
        ms = [m for m in a.machines.split(",") if m]
        if len(ms) < 2:
            ap.error("--machines needs two or more names")
        ws_ = [float(x) for x in a.weights.split(",")] if a.weights else []
        res = split_report(a.ws, ms, dict(zip(ms, ws_)) if ws_ else None)
    print(json.dumps(res))


if __name__ == "__main__":
    main(sys.argv[1:])
