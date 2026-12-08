"""The causes of one batch (tools/batch_summary.py) sorted into the plain groups a person reads, each ranked by functions hit then games hit.

Groups, from the kit's own verdict words (tools/translate_backlog.py rows, tools/AutoOnboard/onboard_gaps.outcome's reasons):
  wrong      "Translator got it wrong": the translator gave C and the judge ran it. FAIL at lint (the C broke a judge rule), FAIL at build
             (it did not compile) or FAIL at compare (it ran and gave a different answer than the original).
  noconvert  "Translator could not convert it": NOTRANSLATE, the translator wrote no C ("no C: <its reason>").
  untested   "Could not be tested": the test itself could not be made or run: NEEDS_INPUTS / NOVECTORS (too few valid test inputs; folded
             under one parent row with the details as sub-rows), an instruction the oracle refuses, a prepare that failed or never ran,
             a tester error. Nothing is known about the translator's C there.
  other      only when present: matched by an agent, or a PASS on a harness that is not current (not recorded).
  stopped    "Stopped before conversion": a game's onboarding, extract or census stage failed (not per function).
Each row names the area it most likely belongs to (translator rule, input generator, oracle, onboarding) only where the verdict text makes
that certain, else "unknown". Pure text in, pure text out: it reads no file, so it also sorts the causes of an older batch_summary.json.

Nearest existing: tools/batch_summary.py (its cause_class() splits FAIL / NOTRANSLATE / other only, one row per distinct reason, NEEDS_INPUTS
spread over many rows) - this regroups those rows; tools/AutoOnboard/onboard_gaps.py groups one game's reasons without a group above them.
"""
import html
import re

GROUPS = [
    ("wrong", "Translator got it wrong",
     "The translator wrote C and the judge ran it: the C broke a judge rule, did not compile, or gave a different answer than the original."),
    ("noconvert", "Translator could not convert it",
     "The translator wrote no C for these functions: it has no rule for something in them."),
    ("untested", "Could not be tested",
     "The test itself could not be made or run (too few valid test inputs, an instruction the tester refuses, a prepare that failed). "
     "Nothing is known about the translator's C for these."),
    ("other", "Other", "Not a failure of the translator or the test: matched by an agent, or judged on a harness that is not current."),
]
TITLE = {k: t for k, t, _ in GROUPS}
MEANING = {k: m for k, _, m in GROUPS}
STOPPED = "Stopped before conversion"
LATER = "Stopped after conversion (boot and launcher stages)"
LATE_STAGES = ("boot:", "register:")
INPUTS = "The test inputs could not be made (NEEDS_INPUTS / NOVECTORS)"
CHILD = 6


def group_of(why):
    """wrong / noconvert / untested / other, from a cause's text."""
    why = str(why)
    if why.startswith("FAIL at"):
        return "wrong"
    if why.startswith("no C:"):
        return "noconvert"
    m = re.match(r"translator (\w+) \(no detail kept\)", why)
    if m:
        return "wrong" if "FAIL" in m.group(1) else "noconvert" if "NOTRANSLATE" in m.group(1) else "other"
    if why.startswith(("matched by an agent", "PASS on a harness")):
        return "other"
    return "untested"


def is_inputs(why):
    return str(why).startswith(("NEEDS_INPUTS", "NOVECTORS", "too few valid vectors"))


def detail(why):
    """The part of a NEEDS_INPUTS reason that tells the causes apart: what the oracle said was invalid."""
    why = str(why)
    return why.split("invalid:", 1)[1].strip() if "invalid:" in why else why.split(":", 1)[-1].strip()


def area(group, why):
    """Where a fix most likely goes, or "unknown": only what the verdict text itself makes certain."""
    low = str(why).lower()
    if group == "wrong":
        return "unknown" if re.search(r"vcvars|environment|could not (load|start)|timeout|timed out", low) else "translator rule"
    if group == "noconvert":
        return "translator (a crash or time-out, not a missing rule)" if re.search(r"timeout|exited|could not start|no c written", low) else "translator rule"
    if group == "untested":
        if is_inputs(why):
            return "input generator"
        if low.startswith("oracle refused"):
            return "oracle (an instruction the test cannot run)"
        return "unknown"
    return "unknown"


def _merge(rows):
    pg = {}
    for c in rows:
        for n, v in c["per_game"].items():
            e = pg.setdefault(n, {"count": 0, "examples": []})
            e["count"] += v["count"]
            e["examples"] += [a for a in v["examples"] if a not in e["examples"]]
    return dict(sorted(pg.items(), key=lambda kv: -kv[1]["count"]))


def regroup(causes):
    """[{key, title, meaning, functions, games, rows}] from batch_summary's cause list. A row: {cause, functions, games, area, per_game,
    children}. The NEEDS_INPUTS / NOVECTORS rows of a group are one parent row; each distinct detail is a child."""
    out = []
    for key, title, meaning in GROUPS:
        mine = [c for c in causes if group_of(c["cause"]) == key]
        if not mine:
            continue
        rows = [dict(c, area=area(key, c["cause"]), children=[]) for c in mine if not (key == "untested" and is_inputs(c["cause"]))]
        kids = [c for c in mine if key == "untested" and is_inputs(c["cause"])]
        if kids:
            kids.sort(key=lambda c: (-c["functions"], -c["games"], c["cause"]))
            pg = _merge(kids)
            rows.append({"cause": INPUTS, "functions": sum(c["functions"] for c in kids), "games": len(pg), "area": "input generator", "per_game": pg,
                         "children": [{"cause": detail(c["cause"]), "functions": c["functions"], "games": c["games"], "per_game": c["per_game"]} for c in kids]})
        rows.sort(key=lambda r: (-r["functions"], -r["games"], r["cause"]))
        names = {n for r in rows for n in r["per_game"]}
        out.append({"key": key, "title": title, "meaning": meaning, "functions": sum(r["functions"] for r in rows), "games": len(names), "rows": rows})
    return out


def split_onb(r):
    """(before conversion, later) onboarding failures: boot and register come after the translator, so they are listed apart."""
    late = [o for o in r["onboarding"] if o["cause"].startswith(LATE_STAGES)]
    return [o for o in r["onboarding"] if o not in late], late


def _ex(v, n=3):
    return ", ".join(v["examples"][:n])


def text(r, top=8):
    """The plain-text groups: the three (four) function groups, then what stopped before conversion."""
    out = []
    for g in r["groups"]:
        out += ["", "%s: %d functions in %d games" % (g["title"], g["functions"], g["games"]), "  " + g["meaning"]]
        for c in g["rows"][:top]:
            out.append("  %5d functions, %2d games  %s  [area: %s]" % (c["functions"], c["games"], c["cause"], c["area"]))
            for n, v in list(c["per_game"].items())[:4]:
                out.append("        %s: %d (%s)" % (n, v["count"], _ex(v)))
            for k in c["children"][:CHILD]:
                out.append("      - %4d functions, %2d games  %s" % (k["functions"], k["games"], k["cause"]))
    for title, rows in zip((STOPPED, LATER), split_onb(r)):
        out += ["", "%s: %d games" % (title, sum(o["count"] for o in rows))]
        out += ["  %2d games  %s: %s" % (o["count"], o["cause"], ", ".join(o["games"][:6])) for o in rows] or ["  none"]
    return out


def page(r, top=12):
    """The HTML for the same groups (plain words; one table per group)."""
    e, out = html.escape, []
    for g in r["groups"]:
        rows = ""
        for c in g["rows"][:top]:
            hit = "; ".join("%s %d (%s)" % (n, v["count"], _ex(v)) for n, v in list(c["per_game"].items())[:5])
            kids = "".join("<li>%d functions, %d games: %s</li>" % (k["functions"], k["games"], e(k["cause"])) for k in c["children"][:CHILD])
            rows += "<tr><td class=n>%d</td><td class=n>%d</td><td>%s<br><span class=mu>%s</span>%s</td></tr>" % (
                c["functions"], c["games"], e(c["cause"]), e(hit), "<ul>%s</ul>" % kids if kids else "")
        out.append("<h2>%s <span class=mu>(%d functions, %d games)</span></h2><p class=mu>%s</p><table><tr><th class=n>Functions</th><th class=n>Games</th>"
                   "<th>Cause, and where it hit (example addresses)</th></tr>%s</table>" % (e(g["title"]), g["functions"], g["games"], e(g["meaning"]), rows))
    for title, rows in zip((STOPPED, LATER), split_onb(r)):
        ob = "".join("<tr><td class=n>%d</td><td>%s</td><td>%s</td></tr>" % (o["count"], e(o["cause"]), e(", ".join(o["games"]))) for o in rows)
        out.append("<h2>%s</h2>%s" % (title, "<table><tr><th class=n>Games</th><th>Cause</th><th>Which</th></tr>%s</table>" % ob if ob
                                      else "<p class=mu>No game stopped here.</p>"))
    return "".join(out)
