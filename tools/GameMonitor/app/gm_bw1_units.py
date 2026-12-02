"""Game Monitor: the units of the Black & White 1 project (bw1-decomp), his pick, and the one guarded prompt for one unit.

Nearest existing: gm_bw1.py (counts of the build list only) and gm_prompt.py (the prompt for a game's queue item) - neither
lists units, keeps a pick or knows the project's own pull request rules. Units come from the project's build list (configure.py)
and its unit lists (config/<version>/splits.txt and each library's splits.txt), read only. The pick is saved in the app's data
folder (GM_DATA, else tools/GameMonitor/.data), never in the project.
"""
import json
import os
import re
import threading
import time
from pathlib import Path

import gm_settings

ROOT = gm_settings.path("bw1")
DATA = Path(os.environ.get("GM_DATA") or Path(__file__).resolve().parent.parent / ".data") / "bw1"
VERSIONS = ["BW1W100", "BW1W110", "BW1W120", "BW1W130", "BW1WCI"]  # configure.py VERSIONS (the Windows builds it can build)
VNAME = {"BW1W100": "1.00", "BW1W110": "1.10", "BW1W120": "1.20", "BW1W130": "1.30", "BW1WCI": "Creature Isle"}
FOCUS = "BW1W120"  # configure.py DEFAULT_VERSION, and the version whose line numbers the source uses
LINE = re.compile(r'^\s+(\w*Object)\(\s*(Matching|NonMatching|Equivalent|MatchingFor\([^)]*\))\s*,\s*"([^"]+)"(?:\s*,\s*([^,()]*"[^"]+"))?(.*)$')
LOCK = threading.Lock()
CACHE = {"key": None, "units": None}


def _read(p):
    try:
        return Path(p).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _versions_of(state):
    """The versions configure.py marks the unit Matching in."""
    if state == "Matching":
        return list(VERSIONS)
    if state.startswith("MatchingFor"):
        return [v for v in re.findall(r'"(\w+)"', state) if v in VERSIONS]
    return []  # NonMatching, and Equivalent (linked only with --non-matching)


def _split_units():
    """{version: set of unit names} from every splits.txt of each version (the exe's and each library's)."""
    out = {}
    for v in VERSIONS:
        names = set()
        d = ROOT / "config" / v
        for p in (d.rglob("splits.txt") if d.is_dir() else []):
            names |= {u for u in re.findall(r"^(\S[^\r\n]*?):\s*$", _read(p), re.M) if u != "Sections"}
        out[v] = names
    return out


def _group(name, lib, helper):
    if helper == "LibObject":
        return "Library code (Microsoft and Intel)"
    parts = name.split("/")
    if parts[0] == "Lionhead" and len(parts) > 1:
        return "Lionhead " + parts[1]
    if parts[0] in ("LHAudio", "LHMultiplayer") and lib != "runblack":
        return parts[0] + (" " + parts[1] if len(parts) > 2 and parts[1] not in ("Lionhead",) else "")
    return {"Black": "Black (the game's own code)"}.get(parts[0], parts[0])


def units():
    """Every unit on the build list, once: name, group, library, source, the versions it matches in and the versions it is in."""
    cfg = ROOT / "configure.py"
    try:
        key = (cfg.stat().st_mtime, max((p.stat().st_mtime for p in (ROOT / "config").rglob("splits.txt")), default=0))
    except (OSError, ValueError):
        return []
    with LOCK:
        if CACHE["key"] == key:
            return CACHE["units"]
        splits, lib, out, seen = _split_units(), None, [], set()
        for line in _read(cfg).splitlines():
            m = re.match(r'\s*"lib": "(\w+)"', line)
            if m:
                lib = m.group(1)
                continue
            m = LINE.match(line)
            if not m or lib is None:
                continue
            helper, state, a, b, rest = m.groups()
            mod = re.search(r'module="([^"]+)"', rest or "")
            src = re.search(r'source="([^"]+)"', rest or "")
            if helper == "LibObject":
                member = re.findall(r'"([^"]+)"', b or "")
                name = "lib/" + a + "/" + (member[-1] if member else "?").replace("\\\\", "/").replace("\\", "/").rsplit("/", 1)[-1]
                name, source = (mod.group(1) + "/" + name) if mod else name, None
            elif helper in ("GameSpyObject", "MultiplayerGameSpyObject"):
                source = a.replace("GameSpy/", "GameSpy/src/GameSpy/", 1)
                name = ("LHMultiplayer/" + a) if helper.startswith("Multiplayer") or mod else a
            else:
                name, source = a, src.group(1) if src else a
            if name in seen:
                continue
            seen.add(name)
            inv = [v for v in VERSIONS if name in splits[v]]
            if helper == "LibObject" or not inv:  # library names differ between the lists; then every version is assumed
                inv = list(VERSIONS)
            ok = [v for v in _versions_of(state) if v in inv]
            out.append({"n": name, "g": _group(name, lib, helper), "lib": lib, "src": source, "kind": helper, "line": state,
                        "ok": ok, "in": inv, "state": "m" if len(ok) == len(inv) else "f" if ok else "n",
                        "unit": lib + "/" + name.rsplit(".", 1)[0]})
        CACHE["key"], CACHE["units"] = key, out
        return out


def unit(name):
    u = next((x for x in units() if x["n"] == name), None)
    if not u:
        raise ValueError("That unit is not on the project's build list.")
    return u


def pick():
    """His pick {unit, version, when} or {}."""
    try:
        return json.loads((DATA / "pick.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def set_pick(name, version=None):
    """name '' clears the pick. version: the one Check it builds (kept with the pick)."""
    with LOCK:
        cur = pick()
    if name:
        unit(name)
        cur = {"unit": name, "version": version if version in VERSIONS else cur.get("version") or FOCUS, "when": time.strftime("%Y-%m-%d %H:%M")}
    elif version in VERSIONS and cur:
        cur["version"] = version
    else:
        cur = {}
    DATA.mkdir(parents=True, exist_ok=True)
    p = DATA / "pick.json"
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(cur, indent=1), encoding="utf-8")
    os.replace(tmp, p)
    return cur


def vlist(vs):
    return ", ".join(VNAME[v] for v in vs) or "none"


GUARD = ("Work only on this one unit: its source file and, only where the unit cannot match without it, the headers it needs. "
         "Do not pick or change any other unit and do not tidy anything else; note what you saw in your report instead. "
         "Follow the project's AGENTS.md and our pull request rules in CLAUDE.local.md (one unit per pull request, Matching in every version, "
         "no extern, no new helpers in the .cpp, no source comments, no fakematches). Do not write tests or test cases. "
         "Run the project's symbol, label and comdat passes for this unit only (--unit, --only <file>), never over whole files. "
         "Work on a branch and never push, open a pull request or post anything to GitHub: the user approves every pull request. "
         "Never change or delete the original game files (orig, assets).")
LOOP = ("Write the code, run the project's own checker for this unit, fix what it reports, and repeat until the unit matches in every "
        "version or you are stuck. Run the build and the checker yourself on MAGNUS, in the workspace the project's LOCATIONS.md records "
        "(set it up there once if it is missing and record it); never build or compare on the user's laptop. One build-and-compare per "
        "round covering every function you changed, not one per function. Read a whole file or function in one call, not a few lines at a "
        "time. A function that has not improved after five rounds: leave it, go on, and name it in the report. Stop when the unit matches "
        "or when only such functions are left.")
REPORT = ("start with Fixed, Could not fix, or Needs from the user: <plain ask>. Then the branch and the files you changed; per version, "
          "the checker's own result (matches, or how many functions match of how many); the functions you left and why; every file you changed outside this unit, and why; names you "
          "invented and guesses (they go in the pull request description); one plain sentence starting \"Try this:\" (normally: press "
          "Check it on the Black & White 1 page); anything you noticed but left alone.")


def prompt(it):
    """The prompt for one unit (a queue item with "bw1", or a draft): stage "match" (bw1k absent or match) or "ready" (make it PR-ready).
    Paths here are for the agent; the user never sees them on the page."""
    import gm_bw1_ready as R
    u = unit(it["bw1"])
    ready = it.get("bw1k") == "ready"
    miss = [v for v in u["in"] if v not in u["ok"]]
    goal = R.goal(u) if ready else ("Take the Black & White 1 unit %s to Matching in every version that has it (%s). This one unit only. "
                                    "Stop when it matches: making it ready for review is a separate item." % (u["n"], vlist(u["in"])))
    lines = ["GOAL: " + goal,
             "WHAT IS WANTED: " + (it.get("text") or goal).strip()[:300],
             "THE UNIT (exactly this one, nothing else): %s; objdiff unit %s; source %s; configure.py line: %s"
             % (u["n"], u["unit"], "src/" + u["src"] if u["src"] else "a library member (no source of ours)", u["line"]),
             "WHERE IT STANDS (from configure.py on the user's laptop): matches in %s%s." % (vlist(u["ok"]), "; not yet in " + vlist(miss) if miss else "")]
    lines += ["USER'S NOTE (as written): " + n for n in it.get("notes", [])]
    lines += ["PROJECT (Main laptop): %s (read its LOCATIONS.md, AGENTS.md and CLAUDE.local.md first)" % ROOT,
              "TAKEN UPSTREAM: not recorded yet. Before you start, check the project's open pull requests for this unit and stop with "
              "\"Needs from the user\" if someone else has one.",
              "HOW TO WORK: " + (R.how(u) if ready else LOOP),
              "GUARD: " + GUARD + (R.GUARD if ready else ""),
              "REPORT (on fix queue item %s): %s" % (it.get("id") or "made from this prompt", R.REPORT if ready else REPORT),
              "RULES: " + str(Path.home() / ".claude" / "CLAUDE.md") + " (files in .work, bounded commands, no kill by name, nothing on the user's desktop)."]
    return "\n".join(lines)
