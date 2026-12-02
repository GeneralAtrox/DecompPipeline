"""Game Monitor: the Black & White 1 page's data and clicks, from the bw1-decomp project's own folder and tools.

Nearest existing: gm_data.py (reads game folders under Integrations) - bw1-decomp lives in its own folder (machines.local.json game_monitor bw1), is not a console game and has its own build
list (configure.py). Units and his pick: gm_bw1_units.py. Check it and the progress report: gm_bw1_check.py (runs only on his click).
What no file records reads "not recorded yet" (None). Nothing is fetched from GitHub.
"""
import subprocess

import gm_bw1_check as C
import gm_bw1_ready as R
import gm_bw1_units as U
import gm_queue

ROOT = U.ROOT


def _git(*a):
    try:
        r = subprocess.run(["git", "-C", str(ROOT)] + list(a), capture_output=True, text=True, timeout=20)
        return r.stdout.strip() if r.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def _queued(name, kind=None):
    """The open fix queue item for this unit (of one stage, "match" or "ready", or of any), or None."""
    return next((i for i in gm_queue.ITEMS.values() if i.get("bw1") == name and i["s"] in ("queued", "ready")
                 and kind in (None, i.get("bw1k", "match"))), None)


def info():
    if not ROOT.is_dir():
        return {"found": False, "path": str(ROOT)}
    us = U.units()
    nums, per = C.report_numbers()
    pk = U.pick()
    if pk.get("unit") and not any(u["n"] == pk["unit"] for u in us):
        pk = {}
    ver = pk.get("version") or U.FOCUS
    rows = []
    for u in us:
        close = per.get(u["unit"], {})
        rows.append({"n": u["n"], "g": u["g"], "s": u["state"], "ok": u["ok"], "in": u["in"], "lib": u["kind"] == "LibObject",
                     "close": close, "q": (_queued(u["n"]) or {}).get("id", "")})
    out = {"found": True, "path": str(ROOT), "branch": _git("rev-parse", "--abbrev-ref", "HEAD"), "last": _git("log", "-1", "--format=%h %s")[:120],
           "versions": [{"id": v, "name": U.VNAME[v], "orig": (ROOT / "orig" / v).is_dir() and any((ROOT / "orig" / v).iterdir()),
                         "report": nums[v], "focus": v == U.FOCUS} for v in U.VERSIONS],
           "units": rows, "pick": pk, "version": ver, "upstream": None,
           "rules": (ROOT / "CLAUDE.local.md").is_file(), "locations": (ROOT / "LOCATIONS.md").is_file(),
           "heavy": C.HEAVY, "limit": C.LIMIT, "runs": C.runs()}
    why, det = C.setup_problem(ver)
    out["report"] = {"ok": not why, "why": why, "det": det, "shown": C.report_argv(ver)[1] if not why else ""}
    if pk.get("unit"):
        u = U.unit(pk["unit"])
        ok, why, det = C.check_eligibility(u, ver)
        out["check"] = {"ok": ok, "why": why, "det": det, "shown": C.check_argv(u, ver)[1] if ok else "", "unit": u["unit"],
                        "src": u["src"] or "", "line": u["line"]}
        out["stage"] = {"q": (_queued(u["n"], "match") or {}).get("id", ""), "qr": (_queued(u["n"], "ready") or {}).get("id", ""),
                        "outside": R.outside(u), "work": R.work(u)}
    return out


def post(u, d):
    """The page's clicks: pick, version, prompt (a draft), queue, check, report, stop. Each returns JSON."""
    name = str(d.get("unit", ""))
    if u == "pick":
        return U.set_pick(name, d.get("version"))
    if u == "version":
        return U.set_pick("", str(d.get("version", "")))
    if u in ("prompt", "queue"):
        U.unit(name)
        notes = [str(d["note"]).strip()] if str(d.get("note", "")).strip() else []
        kind = "ready" if d.get("kind") == "ready" else "match"
        text = ("Make %s ready for upstream review (it already matches)" if kind == "ready" else "Take %s to Matching in every version that has it") % name
        if u == "prompt":
            return {"text": U.prompt({"bw1": name, "bw1k": kind, "text": text, "notes": notes, "id": ""})}
        if _queued(name, kind):
            raise ValueError("This is already on the fix queue (%s)." % _queued(name, kind)["id"])
        it = gm_queue.create({"type": "new", "text": text, "bw1": name, "bw1k": kind, "tn": "Black & White 1"})
        for n in notes:
            gm_queue.act(it["id"], "note", n)
        return gm_queue.ITEMS[it["id"]]
    if u == "check":
        pk = U.pick()
        if not pk.get("unit"):
            raise ValueError("Pick a unit first.")
        return C.start(C.CHECK, pk.get("version") or U.FOCUS, pk["unit"])
    if u == "report":
        return C.start(C.REPORT, str(d.get("version") or U.pick().get("version") or U.FOCUS))
    if u == "stop":
        import gm_runs
        return gm_runs.stop(C.GID)
    raise ValueError("not found")
