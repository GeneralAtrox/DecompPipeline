"""Game Monitor: the translator page's data: every function of a game with what the judge records say about it. Read only.

Nearest existing: tools/AutoOnboard/onboard_gaps.py - its outcome() already decides, per function, translated / not translated / refused / not tried
from state/wave_game_translate.tsv, ledger.json, translator_verdicts.json and the harness; this file calls it and keeps one letter per function
(p passes the judge, f fails it, j refused or not judged, n not translated yet) for the page. It runs no translator and no judge.
Without a workspace on this machine the counts come from the last onboarding run's gaps.json and the list says it is not here.
"""
import collections
import json
import threading
from pathlib import Path

import gm_kit

SQUARES = 600
LOCK = threading.Lock()
CACHE = {}
STATE = {"p": "passes the judge", "f": "fails the judge", "j": "not judged (refused, or no current harness)", "n": "not translated yet"}


def workspaces(game):
    """[{name, path}] of workspaces on this machine: <game>/decomp itself, else each decomp/<name> that has a state folder; then the
    judge records copied from another machine ({name, path, machine}: <game>/.work/remote-ws/<machine>, gm_trrun.py)."""
    if not game.get("dir"):
        return []
    d, out = Path(game["dir"]) / "decomp", []
    if (d / "state").is_dir():
        out = [{"name": "decomp", "path": str(d)}]
    elif d.is_dir():
        out = [{"name": p.name, "path": str(p)} for p in sorted(d.iterdir()) if (p / "state").is_dir() and (p / "project.json").exists()]
    for p in sorted(Path(game["dir"]).glob("decomp-*")):  # a Dreamcast game's other programs (onboard_dc_multi)
        if (p / "state").is_dir() and (p / "project.json").exists():
            out.append({"name": p.name, "path": str(p)})
    rw = Path(game["dir"]) / ".work" / "remote-ws"
    for p in sorted(rw.iterdir()) if rw.is_dir() else []:
        if (p / "source.json").is_file() and (p / "state").is_dir():
            out.append({"name": "%s copy" % p.name, "path": str(p), "machine": p.name})
    return out


def _read(p, default):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _letter(kind, why):
    if kind == "translated":
        return "p"
    if kind == "not tried":
        return "n"
    if kind == "refused":
        return "j"
    if why.startswith("PASS on a harness"):
        return "j"
    if why.startswith("translator PASS"):
        return "p"
    if why.startswith("no C") or why.startswith("matched by an agent"):
        return "n"
    return "f"


def _build(ws):
    gm_kit._stages()  # puts the kit's tool folders on sys.path
    import onboard_gaps as G  # the kit's own per-function reader
    ws = Path(ws)
    st = _read(ws / "state" / "wave_game.json", {})
    led = (_read(ws / "state" / "ledger.json", {}) or {}).get("functions") or {}
    tv = (_read(ws / "state" / "translator_verdicts.json", {}) or {}).get("functions") or {}
    hx = ws / "harnessed.txt"  # a copy from another machine (gm_trrun.py): the functions prepared there, as that machine listed them
    prepared = set(hx.read_text(encoding="utf-8").split()) if hx.is_file() else set()
    if st.get("scope"):
        scope, src = list(st["scope"]), "the translate pass's list of functions (state/wave_game.json)"
    else:  # no scope file: only the functions the records mention (never the slow wave_game _scope, never invented)
        scope, src = sorted(set(led) | set(tv) | prepared), "only the functions the judge records mention (no state/wave_game.json)"
    rows = {}
    tsv = ws / "state" / "wave_game_translate.tsv"
    if tsv.is_file():
        for line in tsv.read_text(encoding="utf-8", errors="replace").splitlines():
            p = line.split("\t")
            if len(p) >= 5:
                rows[p[0]] = p[1:5]
    try:
        refusals = {a: why for a, (_, why) in G.given_up(ws, None).items()}
    except (OSError, ValueError):  # a copy without the prepare records
        refusals = {}
    states, whys = [], []
    for a in scope:
        kind, why = G.outcome(a, ws, led, rows, tv, st, refusals)
        if kind == "not tried" and a in prepared:
            why = "prepared, never translated"
        states.append(_letter(kind, why))
        whys.append(why)
    return {"addrs": scope, "s": "".join(states), "why": whys, "src": src}


def load(ws):
    """The cached function table of one workspace (rebuilt when its record files change)."""
    st = Path(ws) / "state"
    key = tuple((st / f).stat().st_mtime if (st / f).exists() else 0 for f in ("wave_game.json", "ledger.json", "translator_verdicts.json", "wave_game_translate.tsv"))
    with LOCK:
        hit = CACHE.get(ws)
        if hit and hit[0] == key:
            return hit[1]
    t = _build(ws)
    n = max(1, -(-len(t["addrs"]) // SQUARES))
    t["n"], t["map"] = n, [[x.count(c) for c in "pjfn"] for x in (t["s"][i:i + n] for i in range(0, len(t["s"]), n))]
    with LOCK:
        CACHE[ws] = (key, t)
    return t


def recorded(game):
    """The last onboarding run's own numbers for the translate pass: {} when there are none (translate.json / gaps.json)."""
    tn, tm = gm_kit.numbers(game, "translate")
    gn, _ = gm_kit.numbers(game, "gaps")
    out = {}
    if gn:
        out["counts"] = {"p": gn.get("translated"), "n": gn.get("not translated"), "j": gn.get("refused/unjudged"), "t": gn.get("not tried"), "scope": gn.get("scope")}
    if tn:
        out["pace"] = {k: tn.get(k) for k in ("rows recorded", "scope", "recorded this run", "minutes", "per minute", "left", "projected minutes left")}
    return out


def info(game, ws=None, flt="all", q="", page=0, size=100, sq=-1, ids=False):
    """Everything the translator page shows for one game: counts, the map, one page of functions (or, ids=True, just the addresses)."""
    wl = workspaces(game)
    out = {"game": game["name"], "workspaces": wl, "recorded": recorded(game), "have": False, "states": STATE}
    import gm_trrun  # here, not at the top: gm_trrun imports this module
    out.update(remote=gm_trrun.remotes(game), history=gm_trrun.history(game) if game.get("dir") else [])
    sel = next((w for w in wl if w["name"] == ws), wl[0] if wl else None)
    if not sel:
        out["why"] = "This game's list of functions is not on this laptop, so it cannot be shown here."
        out["det"] = "No workspace (decomp/state, or decomp/<name> with state/ and project.json) under %s." % (game.get("dir") or "a game folder")
        return out
    out["run_on"], out["run_why"] = gm_trrun.runnable(game, sel)
    out["copy"] = sel.get("machine", "")
    try:
        t = load(sel["path"])
    except Exception as e:  # a kit that does not import, a workspace being written: say so, show nothing made up
        out["why"] = "The judge's records for this game could not be read."
        out["det"] = "%s: %s" % (sel["path"], str(e)[:200])
        return out
    out.update(have=True, ws=sel["name"], path=sel["path"], src=t["src"], total=len(t["addrs"]), per_square=t["n"], map=t["map"],
               counts={c: t["s"].count(c) for c in "pjfn"})
    lo, hi = (sq * t["n"], (sq + 1) * t["n"]) if sq >= 0 else (0, len(t["addrs"]))
    ql = q.strip().lower().replace(",", "")
    ks = [k for k in range(lo, min(hi, len(t["addrs"]))) if (flt == "all" or t["s"][k] == flt)
          and (not ql or ql in t["addrs"][k].lower() or ql == str(k + 1) or ql in t["why"][k].lower())]
    if not ids:  # the commonest reasons among what does not pass: a quick way to tick a group that stopped for the same cause
        cn = collections.Counter(t["why"][k] for k in range(len(t["addrs"])) if t["s"][k] != "p" and t["why"][k])
        out["groups"] = [{"why": w, "n": n} for w, n in cn.most_common(6)]
    out["match"] = len(ks)
    if ids:
        out["addrs"] = [t["addrs"][k] for k in ks]
    else:
        out["rows"] = [{"k": k + 1, "a": t["addrs"][k], "s": t["s"][k], "why": t["why"][k]} for k in ks[page * size:(page + 1) * size]]
    return out
