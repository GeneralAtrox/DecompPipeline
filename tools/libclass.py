"""Library code as a class of a workspace's functions. state/library_functions.json says which functions a library
matcher recognised (Xbox 360: tools/AutoOnboard/onboard_xdklib.py, from the XDK's own .lib files): per function its
name, library and confidence, and under "ambiguous" the places it could not tell apart (candidates, never a name).
Any console's matcher may write the same file; the readers here are console-free.

Nothing is skipped or stubbed because of it: a library function is translated and judged like any other. What the
class changes:
  summaries  tools/batch_summary.py and GAPS.md count game code and library code apart (split, text, page, gaps)
  the queue  config "library_last" (default false; a project.json may set it): the translate stage puts every
             catalogue function that is not library code ahead of the rest (game_first, through wave_game --first)
  a check    a function the matcher named whose translated C FAILs the judge is listed as "library name under doubt"
             (doubt): the judge compares behaviour and cannot say whether the name or the translation is at fault, so
             a person looks at the name first

Nearest existing: core/scope.py - which functions are in a game's scope (ranges, extras), with no notion of where a
function came from; the names registry (readable/names) carries names, not origin, and only for the readable stage.
"""
import html
import json
import os
import pathlib

FILE = pathlib.Path("state") / "library_functions.json"
KEY = "library_last"
CLASSES = ("PASS", "FAIL", "NOTRANSLATE", "other")
DOUBT = "library name under doubt"
WHAT = "functions a library matcher named, state/library_functions.json; translated and judged like any other"


def read(path, default):
    try:
        return json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def load(ws):
    """The workspace's record, {} when it has none (or ws is None)."""
    rec = read(pathlib.Path(ws) / FILE, {}) if ws else {}
    return rec if isinstance(rec, dict) and isinstance(rec.get("functions"), dict) else {}


def write(ws, rec):
    """Writes the record whole (a reader sees the old file or the new one); returns its path."""
    f = pathlib.Path(ws) / FILE
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_name(f"{f.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(rec, indent=0) + "\n", encoding="utf-8", newline="\n")
    os.replace(tmp, f)
    return f


def of(ws):
    """{addr: {"name", "library", "confidence", ...}} of the functions named as library code; {} with no record."""
    return load(ws).get("functions", {})


def game_first(ws, tool):
    """The catalogue's functions that are not library code, when config "library_last" is on and the workspace has a
    record; else []. Only the order changes: every function is still translated and judged."""
    cfg = {}
    for f in (pathlib.Path(tool) / "config.json", pathlib.Path(tool) / "config.local.json", pathlib.Path(ws) / "project.json"):
        got = read(f, {})
        cfg.update(got if isinstance(got, dict) else {})
    libs = of(ws)
    if not cfg.get(KEY) or not libs:
        return []
    cat = (read(pathlib.Path(ws) / "state" / "catalog.json", {}) or {}).get("functions") or []
    return [f["addr"] for f in cat if f.get("addr") and f["addr"] not in libs]


def klass(kind, why):
    """PASS / FAIL / NOTRANSLATE / other from onboard_gaps.outcome's own words (batch_summary.cause_class's rule)."""
    if kind == "translated":
        return "PASS"
    return "FAIL" if str(why).startswith("FAIL at") else "NOTRANSLATE" if str(why).startswith("no C:") else "other"


def split(outs, libs):
    """{"game": counts, "library": counts} of outs {addr: (kind, why)}; None when no record names a library function."""
    if not libs:
        return None
    out = {k: dict.fromkeys(("functions",) + CLASSES, 0) for k in ("game", "library")}
    for a, (kind, why) in outs.items():
        row = out["library" if a in libs else "game"]
        row["functions"] += 1
        row[klass(kind, why)] += 1
    assert sum(r["functions"] for r in out.values()) == len(outs), "library split lost a function"
    return out


def doubt(outs, libs):
    """The functions the matcher named whose translated C fails the judge, in address order."""
    return sorted(a for a, (_kind, why) in outs.items() if a in libs and str(why).startswith("FAIL at"))


def doubt_rows(outs, libs):
    return [{"addr": a, "name": libs[a].get("name", ""), "library": libs[a].get("library", ""),
             "confidence": libs[a].get("confidence", "")} for a in doubt(outs, libs)]


def text(games):
    """batch_summary's plain-text lines: the split per game, then each game's names under doubt; [] with no record."""
    rows = [g for g in games if g.get("split")]
    if not rows:
        return []
    out = ["", f"Game code and library code, per game (library: {WHAT}):",
           "%-34s %-8s %7s %6s %5s %5s %5s" % ("game", "class", "funcs", "PASS", "FAIL", "NOTR", "other")]
    for g in rows:
        for k in ("game", "library"):
            s = g["split"][k]
            out.append("%-34s %-8s %7d %6d %5d %5d %5d" % (g["name"][:34] if k == "game" else "", k, s["functions"],
                                                         s["PASS"], s["FAIL"], s["NOTRANSLATE"], s["other"]))
    for g in rows:
        d = g.get("library_doubt") or []
        out.append("%s, %s: %d (named by the matcher, translated C fails the judge)%s" % (
            DOUBT, g["name"], len(d), ": " + ", ".join("%s %s (%s)" % (x["addr"], x["name"], x["library"]) for x in d[:8])
            + (" ..." if len(d) > 8 else "") if d else ""))
    return out


def page(games):
    """The same as an HTML section; '' with no record."""
    rows = [g for g in games if g.get("split")]
    if not rows:
        return ""
    e = html.escape
    body = "".join("<tr><td>%s</td><td>%s</td>%s</tr>" % (
        e(g["name"]) if k == "game" else "", k + " code", "".join("<td class=n>%d</td>" % g["split"][k][c] for c in ("functions",) + CLASSES))
        for g in rows for k in ("game", "library"))
    bad = "".join("<li>%s: %d%s</li>" % (e(g["name"]), len(g["library_doubt"]), e(": " + ", ".join(
        "%s %s (%s)" % (x["addr"], x["name"], x["library"]) for x in g["library_doubt"][:8])) if g["library_doubt"] else "")
        for g in rows)
    return ("<h2>Game code and library code</h2><p class=mu>Library: %s.</p><table><tr><th>Game</th><th>Class</th><th class=n>Functions</th>"
            "<th class=n>PASS</th><th class=n>FAIL</th><th class=n>No C</th><th class=n>Other</th></tr>%s</table>"
            "<p>%s (named by the matcher, translated C fails the judge):</p><ul>%s</ul>") % (e(WHAT), body, e(DOUBT.capitalize()), bad)


def gaps(outs, libs):
    """(GAPS.md's section, the numbers for the gaps verdict) for one workspace; ([], {}) with no record."""
    s = split(outs, libs)
    if s is None:
        return [], {}
    d = doubt_rows(outs, libs)
    lines = ["", "## 6. Game code and library code", "", f"Library: {WHAT}.", "",
             "| class | functions | translated | FAIL | no C | other |", "|---|---|---|---|---|---|"]
    lines += [f"| {k} code | {s[k]['functions']} | {s[k]['PASS']} | {s[k]['FAIL']} | {s[k]['NOTRANSLATE']} | {s[k]['other']} |"
              for k in ("game", "library")]
    lines += ["", f"{DOUBT.capitalize()} (named by the matcher, translated C fails the judge): {len(d)}"]
    lines += [f"- `{x['addr']}` {x['name']} ({x['library']}, {x['confidence']})" for x in d]
    return lines, {"library functions": s["library"]["functions"], "library translated": s["library"]["PASS"],
                   "game functions": s["game"]["functions"], "game translated": s["game"]["PASS"], "library names under doubt": len(d)}
