"""Game Monitor: Check it (one unit) and Make the progress report on the Black & White 1 page: the commands, whether they can start, and the plain result.

Nearest existing: gm_onboard.py (the shape: eligibility, command, result read from the tool's output) - it builds autoonboard.py's command for
a console game; this builds the bw1-decomp project's own: configure.py, ninja and tools/decomp-diff.py (objdiff-cli). Runs go through
gm_runs.start (detached gm_runner.py: no window, below-normal priority, time limit, log in the project's .work/gm-runs). Nothing here runs by itself.
"""
import re
import shutil
import sys

import gm_bw1_units as U
import gm_runs

GID = "bw1"  # the run registry's id for this project: one run at a time, as for a game
CHECK, REPORT = 0, 1  # the run's "step" field: which button started it
LIMIT = {CHECK: 2700, REPORT: 10800}  # seconds: 45 min for one unit (the first time also sets up the build), 3 h for a whole version
LABEL = {CHECK: "Check it", REPORT: "Make the progress report"}
HEAVY = {CHECK: ("This builds on your laptop. The first check of a version also sets up its whole build (downloads the compilers and splits the "
                 "game), which takes a long time; after that a check builds only this unit."),
         REPORT: "This builds every unit of the version on your laptop and takes a long time."}
AND = "--and--"  # gm_runner.py: the next command of the same run


def ninja():
    return shutil.which("ninja")


def setup_problem(version):
    """('' or one plain reason, details) for anything that stops a build of this version on this laptop."""
    if not U.ROOT.is_dir():
        return "The project folder is not recorded yet.", "machines.local.json game_monitor bw1: %s" % U.ROOT
    if not ninja():
        return ("The build tool the project needs is not installed on this laptop.",
                "ninja was not found on PATH (see the project's docs/dependencies.md).")
    o = U.ROOT / "orig" / version
    if not (o.is_dir() and any(o.iterdir())):
        return "The game's original files for %s are not in place." % U.VNAME[version], "orig/%s is missing or empty" % version
    return "", ""


def _py(args):
    return [sys.executable] + args


def check_argv(u, version):
    """(argv, shown): configure for the version, split (no work once done), build this unit's object and objdiff-cli, then compare."""
    b = "build/%s/src/%s.o" % (version, u["n"].rsplit(".", 1)[0])
    steps = [_py(["configure.py", "--version", version]), [ninja(), "build/%s/config.json" % version], [ninja(), b, "build/tools/objdiff-cli.exe"],
             _py(["tools/decomp-diff.py", "--unit", u["unit"], "--sections"]), _py(["tools/decomp-diff.py", "--unit", u["unit"], "-t", "function"])]
    return _join(steps)


def report_argv(version):
    """(argv, shown): configure, split, then the project's own report target (builds every unit of the version, then objdiff-cli report)."""
    steps = [_py(["configure.py", "--version", version]), [ninja(), "build/%s/config.json" % version], [ninja(), "build/%s/report.json" % version]]
    return _join(steps)


def _join(steps):
    argv, shown = [], []
    for s in steps:
        argv += ([AND] if argv else []) + s
        shown.append(" ".join(["py -3.12" if a == sys.executable else "ninja" if a == ninja() else a for a in s]))
    return argv, " && ".join(shown)


def check_eligibility(u, version):
    """(ok, plain reason, details)."""
    if u["kind"] == "LibObject":
        return False, "This is library code copied in from Microsoft's or Intel's own files, so there is nothing of ours to check.", u["line"]
    if version not in u["in"]:
        return False, "This unit is not part of %s." % U.VNAME[version], "not in config/%s splits" % version
    why, det = setup_problem(version)
    return (not why), why, det


def start(kind, version, name=None):
    """Only on his click. kind CHECK (the picked unit) or REPORT."""
    if version not in U.VERSIONS:
        raise ValueError("Pick a version first.")
    if kind == CHECK:
        u = U.unit(name)
        ok, why = check_eligibility(u, version)[:2]
        if not ok:
            raise ValueError(why)
        argv, shown = check_argv(u, version)
        label = "%s: %s (%s)" % (LABEL[CHECK], u["n"], U.VNAME[version])
    else:
        why = setup_problem(version)[0]
        if why:
            raise ValueError(why)
        argv, shown = report_argv(version)
        label = "%s (%s)" % (LABEL[REPORT], U.VNAME[version])
    rec = gm_runs.start(GID, kind, label, "Main laptop", argv, U.ROOT, U.ROOT, LIMIT[kind], shown)
    gm_runs.save(dict(rec_of(rec["id"]), unit=name or "", version=version))
    return rec


def rec_of(rid):
    import json
    return json.loads((gm_runs.DATA / (rid + ".json")).read_text(encoding="utf-8"))


SEC = re.compile(r"^(\.\S+)\s+(\d+B|-)\s+(\d+B|-)\s+([\d.]+%|N/A)\s*$")
FUN = re.compile(r"^(match|nonmatching|missing|extra)\s+(\S+)\s+(\d+)B\s+(\S+)\s+(.+)$")


def result(r):
    """A finished check, in plain words: {verdict: matches / not / failed / stopped, say, close, funcs}. r: a run with state."""
    if r["state"] == "running":
        return None
    if r["state"] in ("stopped", "lost"):
        return {"verdict": "stopped", "say": "It was stopped before it finished." if r["state"] == "stopped" else "It ended without a result."}
    if r["state"] == "timeout":
        return {"verdict": "failed", "say": "It did not finish within its time limit (%d minutes)." % (r["limit"] // 60)}
    lines = gm_runs.tail(r, 4000)
    step = max([int(m.group(1)) for m in (re.match(r"\[gm\] step (\d+) of", x) for x in lines) if m] or [0])
    if r.get("rc") != 0:
        where = {1: "setting up the build", 2: "setting up the build", 3: "building", 4: "comparing", 5: "comparing"}.get(step, "starting")
        return {"verdict": "failed", "say": "It stopped while %s, so the unit was not checked." % where, "step": step}
    if r["step"] == REPORT:
        return {"verdict": "done", "say": "The progress report was made."}
    secs = {m.group(1): m.group(4) for m in map(SEC.match, lines) if m}
    funcs = [m.groups() for m in map(FUN.match, lines) if m]
    if not secs:
        return {"verdict": "failed", "say": "The compare gave no result."}
    mine = [f for f in funcs if f[0] != "extra"]
    good = sum(f[0] == "match" for f in mine)
    scored = [float(v[:-1]) for v in secs.values() if v.endswith("%")]
    close = secs.get(".text", "")
    if good == len(mine) and not any(f[0] == "extra" for f in funcs) and all(s >= 100 for s in scored):
        return {"verdict": "matches", "say": "It matches.", "funcs": [good, len(mine)], "close": close}
    say = "It does not match yet: %d of %d functions match" % (good, len(mine)) + ("; the code is %s the same." % close if close.endswith("%") else ".")
    return {"verdict": "not", "say": say, "funcs": [good, len(mine)], "close": close}


def runs():
    """The newest run of each kind, with its log's last lines and its plain result; and the one running, if any."""
    out = {"active": None, "last": {}}
    for r in gm_runs.runs_for(GID):
        r = dict(r, tail=gm_runs.tail(r, 25))
        if r["state"] == "running":
            out["active"] = out["active"] or r
        elif str(r["step"]) not in out["last"]:
            out["last"][str(r["step"])] = dict(r, res=result(r))
    return out


def report_numbers():
    """Per version, from the project's own build/<version>/report.json (objdiff-cli report): percent of code matching and linked,
    and per unit how close it is. A version without a report reads None (not recorded yet)."""
    import json
    vs, per = {}, {}
    for v in U.VERSIONS:
        p = U.ROOT / "build" / v / "report.json"
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            vs[v] = None
            continue
        m = d.get("measures", {})
        vs[v] = {"code": float(m.get("matched_code_percent", 0) or 0), "linked": float(m.get("complete_code_percent", 0) or 0),
                 "units": [int(m.get("complete_units", 0) or 0), int(m.get("total_units", 0) or 0)], "when": int(p.stat().st_mtime)}
        for x in d.get("units", []):
            fz = (x.get("measures") or {}).get("fuzzy_match_percent")
            if fz is not None:
                per.setdefault(x.get("name", ""), {})[v] = round(float(fz), 1)
    return vs, per
