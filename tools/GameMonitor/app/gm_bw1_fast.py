"""Game Monitor: fast rounds for a Black & White 1 unit - all five versions at once, on this laptop.

Nearest existing: gm_bw1_check.py (Check it: one unit in ONE version, in the project's own folder) - the project's build is set up for one
version at a time, so five versions meant five builds one after another. This keeps one mirror of the project per version
(<project>/.work/v/<version>, each with its own build) and runs the five side by side:
  round <unit>   mirror the sources, rebuild only that unit's object in every version, print one table
  check          clean-build every version, check the hashes, make the reports, compare them with the kept baseline of main
  baseline       build upstream main's reports once per upstream commit (kept in <project>/.work/baseline)
Run with the project's Python, marked for the heavy-work hook:  MAIN_LAPTOP_OK=bw1-check py -3.12 gm_bw1_fast.py round DeadTree
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import gm_settings

ROOT = Path(os.environ.get("BW1_ROOT") or gm_settings.path("bw1"))
VERSIONS = ["BW1W100", "BW1W110", "BW1W120", "BW1W130", "BW1WCI"]
VNAME = {"BW1W100": "1.00", "BW1W110": "1.10", "BW1W120": "1.20", "BW1W130": "1.30", "BW1WCI": "CI"}
WORK = ROOT / ".work"
BIN = WORK / "venv" / "Scripts"
PY, NINJA = str(BIN / "python.exe"), str(BIN / "ninja.exe")
SKIP_DIRS = ["build", ".work", ".git", "orig", "assets", "reports"]  # never mirrored, never purged in the mirror
SKIP_FILES = ["build.ninja", "objdiff.json", "compile_commands.json", ".ninja_log", ".ninja_deps", ".ninja_lock"]
SEC = re.compile(r"^(\.\S+)\s+(\d+B|-)\s+(\d+B|-)\s+([\d.]+%|N/A)\s*$")
FUN = re.compile(r"^(match|nonmatching|missing|extra)\s+(\S+)\s+(\d+)B\s+(\S+)\s+(.+)$")


def env():
    e = dict(os.environ, PATH=str(BIN) + os.pathsep + os.environ.get("PATH", ""))
    tmp = WORK / "tmp" / "fast"
    tmp.mkdir(parents=True, exist_ok=True)
    e["TEMP"] = e["TMP"] = str(tmp)
    return e


def run(argv, cwd, limit=1500):
    """(exit code, output). Bounded; no window."""
    try:
        r = subprocess.run(argv, cwd=str(cwd), env=env(), capture_output=True, text=True, errors="replace", timeout=limit,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return r.returncode, (r.stdout or "") + (r.stderr or "")
    except subprocess.TimeoutExpired:
        return 124, "timed out after %d s" % limit


def robocopy(src, dst, mirror_all=False):
    a = ["robocopy", str(src), str(dst), "/MIR", "/MT:8", "/R:1", "/W:1", "/NFL", "/NDL", "/NJH", "/NJS", "/NP"]
    if not mirror_all:
        a += ["/XD"] + SKIP_DIRS + ["/XF"] + SKIP_FILES
    rc, out = run(a, ROOT, 600)
    if rc >= 8:
        raise RuntimeError("copy failed (%d): %s" % (rc, out[-300:]))


def mirror(v, src=ROOT, base=None):
    """Bring <base>/<v> level with src (sources, config, tools), give it the game files and the build tools, and set it up for v."""
    d = (base or WORK / "v") / v
    d.mkdir(parents=True, exist_ok=True)
    robocopy(src, d)
    if not (d / "orig").exists():
        run(["cmd", "/c", "mklink", "/J", str(d / "orig"), str(ROOT / "orig")], ROOT, 30)
    for t in ("tools", "compilers"):
        if not (d / "build" / t).is_dir():
            robocopy(ROOT / "build" / t, d / "build" / t, True)
    split = d / "build" / v / "config.json"  # the split's own unit list; the page's unit list (objdiff.json) is written from it
    for last in (False, False, True):
        rc, out = run([PY, "configure.py", "--version", v], d, 300)
        if rc and "Missing configuration" in out and split.is_file() and not last:
            split.unlink()  # split before the unit lists changed (a rebase): set up without it, split again below
            (d / "objdiff.json").unlink(missing_ok=True)
            continue
        if rc:
            raise RuntimeError("configure failed for %s: %s" % (v, out[-400:]))
        if (d / "objdiff.json").is_file() or last:
            return d
        rc, out = run([NINJA, "build/%s/config.json" % v], d, 900)
        if rc:
            raise RuntimeError("splitting %s failed: %s" % (v, out[-400:]))
    return d


def each(fn, items=VERSIONS):
    """fn(version) for every version side by side: {version: result or the error}."""
    def safe(v):
        try:
            return fn(v)
        except Exception as e:  # one version failing must not hide the others
            return {"error": str(e)[-500:]}
    with ThreadPoolExecutor(len(items)) as ex:
        return dict(zip(items, ex.map(safe, items)))


def find_unit(d, name):
    """The objdiff unit whose name is, or ends with, name. None when this version does not have it."""
    try:
        units = json.loads((d / "objdiff.json").read_text(encoding="utf-8")).get("units", [])
    except (OSError, ValueError):
        return None
    name = name.replace("\\", "/").rsplit(".", 1)[0] if name.lower().endswith((".cpp", ".c")) else name.replace("\\", "/")
    hits = [u for u in units if u.get("name") == name or u.get("name", "").endswith("/" + name)]
    return hits[0] if len(hits) == 1 else None


def diff(d, unit):
    """{funcs: [(status, pct, name)], secs: {section: pct}} from the project's own decomp-diff."""
    out = {"funcs": [], "secs": {}}
    for line in run([PY, "tools/decomp-diff.py", "--unit", unit, "--sections"], d, 300)[1].splitlines():
        m = SEC.match(line)
        if m and m.group(2) != "-" and m.group(4).endswith("%"):
            out["secs"][m.group(1)] = float(m.group(4)[:-1])
    for line in run([PY, "tools/decomp-diff.py", "--unit", unit, "-t", "function"], d, 300)[1].splitlines():
        m = FUN.match(line)
        if m:
            out["funcs"].append((m.group(1), m.group(2), m.group(5).strip()))
    return out


def round_one(v, name):
    d = mirror(v)
    u = find_unit(d, name)
    if not u:
        return {"absent": True}
    obj, target = u.get("base_path"), u.get("target_path")
    newest = max((h.stat().st_mtime for top in ("src", "include") for h in (d / top).rglob("*.h")), default=0)
    for pch in (d / "build" / v).rglob("*.pch"):
        if pch.stat().st_mtime < newest:
            pch.unlink()  # a header changed since it was made, and the build does not know that
    if obj and (d / obj).is_file():
        (d / obj).unlink()  # the compile rule does not know about headers, so always recompile this one object
    rc, out = run([NINJA] + [p for p in (obj, target, "build/tools/objdiff-cli.exe") if p], d, 900)
    if rc:
        errs = [l for l in out.splitlines() if re.search(r"error|FAILED", l)][:6]
        return {"error": "build failed: " + " | ".join(errs or out.splitlines()[-3:])}
    return dict(diff(d, u["name"]), unit=u["name"])


def cmd_round(names):
    t0 = time.time()
    for name in names:
        res = each(lambda v: round_one(v, name))
        print("%s  (%s)" % (name, next((r.get("unit") for r in res.values() if r.get("unit")), "unit not found")))
        for v in VERSIONS:
            r = res[v]
            if r.get("absent") or r.get("error"):
                print("  %-5s %s" % (VNAME[v], "not in this version" if r.get("absent") else "FAILED: " + r["error"]))
                continue
            mine = [f for f in r["funcs"] if f[0] != "extra" and not f[2].startswith("gap_")]  # gap_: padding between functions
            good = sum(f[0] == "match" for f in mine)
            low = ", ".join("%s %.1f%%" % (s, p) for s, p in r["secs"].items() if p < 100)
            code = r["secs"].get(".text", 100) >= 100 or good == len(mine)
            print("  %-5s %s  functions %d/%d%s" % (VNAME[v], "code matches" if good == len(mine) and code else "not yet", good, len(mine),
                                                    "; data sections below 100 (the hash check decides): " + low if low else ""))
            for st, pct, fn in mine:
                if st != "match":
                    print("        %-11s %6s  %s" % (st, pct, fn[:110]))
    print("time: %.0f s" % (time.time() - t0))


def report_index(path, key):
    out = {}
    for u in json.loads(Path(path).read_text(encoding="utf-8")).get("units", []):
        for f in u.get(key) or []:
            out[(u["name"], f["name"])] = float(f.get("fuzzy_match_percent", 0) or 0)
    return out


def compare(base, new):
    """Lines for every function or section whose score dropped against the baseline report."""
    lines = []
    for key in ("functions", "sections"):
        a, b = report_index(base, key), report_index(new, key)
        lines += ["DROP %s | %s: %.2f -> %.2f" % (k[0], k[1][:90], a[k], b[k]) for k in a if k in b and b[k] < a[k] - 1e-6]
    return lines


def build_all(v, d, hashes=True):
    """Clean-compile version v in d: (hash verdict, seconds, report path or None, error text)."""
    t0 = time.time()
    for pat in ("*.o", "*.pch"):  # the compile rule does not know about headers: objects and precompiled headers both go
        for o in (d / "build" / v).rglob(pat) if (d / "build" / v).is_dir() else []:
            o.unlink()
    ok = None
    if hashes:
        rc, out = run([NINJA, "build/%s/ok" % v], d, 1500)
        ok = rc == 0
        if rc:
            return ok, time.time() - t0, None, " | ".join([l for l in out.splitlines() if re.search(r"FAILED|error|mismatch", l)][:6])
    rc, out = run([NINJA, "build/%s/report.json" % v], d, 1500)
    rep = d / "build" / v / "report.json"
    return ok, time.time() - t0, rep if rc == 0 and rep.is_file() else None, "" if rc == 0 else out[-300:]


def cmd_check():
    t0 = time.time()
    base = WORK / "baseline"
    sha = (base / "sha.txt").read_text().strip() if (base / "sha.txt").is_file() else ""
    res = each(lambda v: build_all(v, mirror(v)))
    bad = 0
    for v in VERSIONS:
        r = res[v]
        if isinstance(r, dict):
            print("%-5s FAILED: %s" % (VNAME[v], r["error"]))
            bad += 1
            continue
        ok, secs, rep, err = r
        drops = compare(base / (v + ".json"), rep) if rep and (base / (v + ".json")).is_file() else None
        print("%-5s hashes %s, %.0f s, %s" % (VNAME[v], "PASS" if ok else "FAIL", secs, "no report: " + err if not rep
                                               else "no baseline to compare with" if drops is None else "%d drops against main" % len(drops)))
        for line in (drops or [])[:20]:
            print("      " + line)
        bad += (not ok) or (not rep)
    print("baseline: upstream main at %s" % (sha[:8] or "none kept: run baseline first"))
    print("time: %.0f s; %s" % (time.time() - t0, "CHECK FAILED" if bad else "hashes pass in all five versions"))
    return 1 if bad else 0


def unlink_orig(tmp):
    """Remove the links to the game files first, so removing the folder cannot reach the game files themselves."""
    for v in VERSIONS:
        if (tmp / v / "orig").exists():
            run(["cmd", "/c", "rmdir", str(tmp / v / "orig")], ROOT, 30)


def cmd_baseline():
    t0 = time.time()
    base, tmp = WORK / "baseline", WORK / "base"
    run(["git", "fetch", "-q", "origin"], ROOT, 120)
    sha = run(["git", "rev-parse", "origin/main"], ROOT, 30)[1].strip()
    if (base / "sha.txt").is_file() and (base / "sha.txt").read_text().strip() == sha and all((base / (v + ".json")).is_file() for v in VERSIONS):
        print("baseline is current: upstream main at %s" % sha[:8])
        return 0
    unlink_orig(tmp)
    shutil.rmtree(tmp, ignore_errors=True)
    (tmp / "src").mkdir(parents=True)
    rc, out = run(["git", "archive", "--format=tar", "-o", str(tmp / "src.tar"), sha], ROOT, 300)
    if rc:
        print("could not export upstream main: " + out[-300:])
        return 1
    with tarfile.open(tmp / "src.tar") as tf:
        tf.extractall(tmp / "src", filter="data")
    (tmp / "src.tar").unlink()
    res = each(lambda v: build_all(v, mirror(v, tmp / "src", tmp), hashes=False))
    base.mkdir(parents=True, exist_ok=True)
    bad = 0
    for v in VERSIONS:
        r = res[v]
        if isinstance(r, dict) or not r[2]:
            print("%-5s FAILED: %s" % (VNAME[v], r["error"] if isinstance(r, dict) else r[3]))
            bad += 1
        else:
            shutil.copyfile(r[2], base / (v + ".json"))
            print("%-5s report kept, %.0f s" % (VNAME[v], r[1]))
    if not bad:
        (base / "sha.txt").write_text(sha)
        unlink_orig(tmp)
        shutil.rmtree(tmp, ignore_errors=True)
    print("time: %.0f s; baseline %s" % (time.time() - t0, "FAILED" if bad else "is upstream main at " + sha[:8]))
    return 1 if bad else 0


if __name__ == "__main__":
    a = sys.argv[1:]
    if a[:1] == ["round"] and len(a) > 1:
        sys.exit(cmd_round(a[1:]))
    if a == ["check"]:
        sys.exit(cmd_check())
    if a == ["baseline"]:
        sys.exit(cmd_baseline())
    print(__doc__)
    sys.exit(2)
