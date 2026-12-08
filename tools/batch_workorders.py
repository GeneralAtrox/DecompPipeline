"""Work orders and the round-over-round comparison, from a batch summary (tools/batch_summary.py: `--work-orders DIR`, `--compare OLD NEW`).

write(summary, dir): one short markdown file (60 lines at most) per top cause, highest functions hit first, and INDEX.md listing them in rank
order with counts. Each file has the cause, its group and likely area (tools/batch_groups.py: only where the verdict text makes it certain),
the functions and games hit, example functions with paths into each game's repair pack (<game>/.work/repair-pack, tools/repair_pack.py,
read from its pack.json), the command to reproduce one locally, and the rule that a fix is game-agnostic and proven by the judge plus one replay.
These are for agents; the HTML page stays plain for the user.

compare(old, new): per game and per cause the functions before, after and the change; causes that went away; new causes; and one top line
"N more functions pass than last round (X% -> Y%)". Works on any two batch_summary.json (an older one without "groups" is regrouped).

Nearest existing: tools/batch_summary.py (one round's page and JSON; no files per cause, nothing across rounds) and tools/scorecard.py (counts
jobs per day, not causes).
"""
import json
import pathlib
import re

import batch_groups as BG

MAX_LINES = 60
PER_GROUP = 8
EXAMPLES_SHOWN = 6
RULE = ("A fix is game-agnostic: a console-wide translator, oracle or generator rule that helps every game, never a patch for one function. "
        "Proof: the judge passes the examples above and every function this cause hit, then one replay on a game; no new test files "
        "(a fault worth guarding becomes an assert).")
MEAN = {"wrong": "FAIL: the translator wrote C, the judge ran it and it was not accepted (stage lint = broke a judge rule, build = did not compile, compare = a different answer).",
        "noconvert": "NOTRANSLATE: the translator wrote no C; the reason is the translator's own.",
        "untested": "The test could not be made or run, so the translator's C was never judged (NEEDS_INPUTS / NOVECTORS: too few valid test inputs).",
        "other": "Not a failure."}
HOW = {"wrong": "Same C again: {same_c}\nAfter a fix, translate and judge again: {retranslate}",
       "noconvert": "Translate and judge again (needs the translator's current code): {retranslate}",
       "untested": "Make the test inputs again (needs Ghidra and the game's Ghidra project, not in the pack): {prepare}\n"
                   "What the oracle said is in <pack>/ws/harness/ADDR/oracle_summary.json and meta.json; the function is in <pack>/ws/packets/ADDR/."}


def slug(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:48] or "cause"


def pack_of(game):
    d = pathlib.Path(game.get("pack") or pathlib.Path(game["path"]) / ".work" / "repair-pack")
    try:
        return d, json.loads((d / "pack.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return d, None


def examples(r, row, key):
    """[(game, addr, pack dir)] of this row's example functions that a repair pack holds, at most one game's cause at a time."""
    out = []
    for g in r["games"]:
        if g["name"] not in row["per_game"]:
            continue
        d, man = pack_of(g)
        for c in (man or {}).get("causes", []):
            if c["group"] == key and (c["cause"] == row["cause"] or (row["children"] and BG.is_inputs(c["cause"]))):
                out += [(g["name"], a, d) for a in c["examples"]]
    return out


def order(r):
    """[(group key, row)] in rank order: highest functions first across the groups, then the onboarding failures by games."""
    rows = [(g["key"], c) for g in r["groups"] if g["key"] != "other" for c in g["rows"][:PER_GROUP]]
    rows.sort(key=lambda kc: (-kc[1]["functions"], -kc[1]["games"], kc[1]["cause"]))
    return rows


def order_text(r, n, key, row):
    t = ["# Work order %02d: %s" % (n, row["cause"][:150]), "",
         "- Group: %s. Likely area: %s." % (BG.TITLE[key], row["area"]),
         "- Hit: %d functions in %d games. %s" % (row["functions"], row["games"], MEAN[key])]
    t += ["- Where: " + "; ".join("%s %d" % (g, v["count"]) for g, v in list(row["per_game"].items())[:8])]
    if row["children"]:
        t += ["", "Details (sub-causes, most first):"] + ["- %d functions, %d games: %s" % (k["functions"], k["games"], k["cause"][:140]) for k in row["children"][:8]]
    ex = examples(r, row, key)
    t += ["", "Examples held in a repair pack (functions/ADDR.json has the judge's failure detail):"]
    t += ["- %s %s: %s" % (g, a, (d / "ws").as_posix()) for g, a, d in ex[:EXAMPLES_SHOWN]] or [
        "- none: no repair pack for these games. Example addresses: " + "; ".join("%s %s" % (g, ", ".join(v["examples"][:3])) for g, v in list(row["per_game"].items())[:4])]
    pk = ex[0][2].as_posix() if ex else "<game>/.work/repair-pack"
    cmds = {k: v.format(pack=pk, addr=ex[0][1] if ex else "ADDR") for k, v in __import__("repair_pack").COMMANDS.items()}
    t += ["", "Reproduce one locally (from the kit folder, on a machine with the Visual Studio toolchain):"] + HOW[key].format(**cmds).split("\n")
    return t + ["", "Rule: " + RULE]


def called_no_c(r):
    """Lines of the work order for 'called but no C' (static, tools/AutoOnboard/onboard_missing_callees.py): per reason, across games, the
    most functions first, then the games whose entry has no C; None when no game has a figure."""
    reasons, entry, unknown = {}, [], []
    for g in r["games"]:
        cg = g.get("callee_gaps") or {}
        if not cg.get("available"):
            unknown.append("%s (%s)" % (g["name"], (cg.get("why") or "no figure")[:60]))
            continue
        if cg["entry_has_c"] == "no":
            entry.append("%s (%s: %s)" % (g["name"], cg["entry"], cg["entry_why"]))
        for k, n in cg["by_reason"].items():
            reasons.setdefault(k, {})[g["name"]] = (n, cg["examples"].get(k, []))
    if not reasons and not unknown:
        return None
    t = ["# Work order: functions the entry reaches that have no C (static)", "",
         "Each is a function the boot run would stop on (a STUB line, \"N missing function(s) called\"). Walked by direct calls from the entry through functions",
         "with C, so it is a lower bound (pointer tables are not in graph.tsv). Fix the most common reason first; the batch does not boot games, so this is where it shows.", ""]
    t += ["Games whose entry has no C: %s" % ("; ".join(entry) if entry else "none")]
    t += ["", "By reason, most functions first:"]
    for k, per in sorted(reasons.items(), key=lambda kv: (-sum(v[0] for v in kv[1].values()), kv[0])):
        t.append("- %s: %d functions in %d games: %s" % (k, sum(v[0] for v in per.values()), len(per), "; ".join(
            "%s %d (e.g. %s)" % (n, v[0], ", ".join(v[1])) for n, v in sorted(per.items(), key=lambda kv: -kv[1][0])[:5])))
    if unknown:
        t += ["", "Not known (no call graph or entry for): " + "; ".join(unknown[:12])]
    return t[:MAX_LINES]


def write(r, out):
    out = pathlib.Path(out)
    out.mkdir(parents=True, exist_ok=True)
    idx = ["# Work orders, highest functions hit first", "", "| # | file | group | area | functions | games |", "|---|---|---|---|---|---|"]
    n = 0
    for key, row in order(r):
        n += 1
        f = "%02d-%s-%s.md" % (n, key, slug(row["cause"]))
        lines = order_text(r, n, key, row)
        assert len(lines) <= MAX_LINES, "work order %s has %d lines" % (f, len(lines))
        (out / f).write_text("\n".join(lines) + "\n", encoding="utf-8")
        idx.append("| %d | %s | %s | %s | %d | %d |" % (n, f, BG.TITLE[key], row["area"], row["functions"], row["games"]))
    cn = called_no_c(r)
    if cn:
        n += 1
        (out / ("%02d-called-but-no-c.md" % n)).write_text("\n".join(cn) + "\n", encoding="utf-8")
        idx.append("| %d | %02d-called-but-no-c.md | called but no C (static) | translator, census | %d | %d |" % (
            n, n, sum(g["callee_gaps"].get("reachable_no_c") or 0 for g in r["games"] if g.get("callee_gaps")),
            sum(1 for g in r["games"] if (g.get("callee_gaps") or {}).get("reachable_no_c"))))
    for o in BG.split_onb(r)[0][:3]:
        n += 1
        f = "%02d-stopped-%s.md" % (n, slug(o["cause"]))
        (out / f).write_text("\n".join(["# Work order %02d: %s" % (n, o["cause"][:150]), "", "- Group: %s. Likely area: onboarding." % BG.STOPPED,
                                        "- Hit: %d games: %s" % (o["count"], ", ".join(o["games"][:8])),
                                        "- Reproduce: read each game's .work/onboard/<stage>.json and .log; run the stage again with tools/AutoOnboard/autoonboard.py.",
                                        "", "Rule: " + RULE]) + "\n", encoding="utf-8")
        idx.append("| %d | %s | %s | onboarding | - | %d |" % (n, f, BG.STOPPED, o["count"]))
    (out / "INDEX.md").write_text("\n".join(idx) + "\n", encoding="utf-8")
    return "%d files in %s" % (n + 1, out)


def _causes(r):
    """{(group, cause): {game: functions}} with NEEDS_INPUTS folded into its parent row."""
    return {(g["key"], c["cause"]): {n: v["count"] for n, v in c["per_game"].items()} for g in BG.regroup(r["causes"]) for c in g["rows"]}


def compare(old, new):
    ot, nt = old["totals"], new["totals"]
    pct = lambda t: 100.0 * t["PASS"] / t["functions"] if t["functions"] else 0.0  # noqa: E731
    d = nt["PASS"] - ot["PASS"]
    head = "%d %s functions pass than last round (%.1f%% -> %.1f%%)" % (abs(d), "more" if d >= 0 else "fewer", pct(ot), pct(nt))
    og, ng = {g["name"]: g for g in old["games"]}, {g["name"]: g for g in new["games"]}
    games = [{"game": n, **{k: (og.get(n, {}).get(k), ng.get(n, {}).get(k)) for k in ("functions", "PASS", "FAIL", "NOTRANSLATE", "other")}} for n in ng if n in og]
    oc, nc = _causes(old), _causes(new)
    causes = [{"group": k[0], "cause": k[1], "before": sum(oc.get(k, {}).values()), "after": sum(nc.get(k, {}).values()),
               "per_game": {g: (oc.get(k, {}).get(g, 0), nc.get(k, {}).get(g, 0)) for g in sorted(set(oc.get(k, {})) | set(nc.get(k, {})))}} for k in sorted(set(oc) | set(nc))]
    causes.sort(key=lambda c: (-abs(c["after"] - c["before"]), c["cause"]))
    return {"headline": head, "games": games, "causes": causes, "gone": [c["cause"] for c in causes if c["before"] and not c["after"]],
            "new": [c["cause"] for c in causes if c["after"] and not c["before"]], "only_old": sorted(set(og) - set(ng)), "only_new": sorted(set(ng) - set(og))}


def compare_text(old_path, new_path, top=15):
    c = compare(*[json.loads(pathlib.Path(p).read_text(encoding="utf-8")) for p in (old_path, new_path)])
    t = [c["headline"], "", "Per game (before -> after):", "  %-30s %13s %11s %11s %11s" % ("game", "PASS", "FAIL", "no C", "other")]
    f = lambda p: "%s -> %s (%+d)" % (p[0], p[1], (p[1] or 0) - (p[0] or 0))  # noqa: E731
    t += ["  %-30s %s" % (g["game"][:30], "  ".join(f(g[k]) for k in ("PASS", "FAIL", "NOTRANSLATE", "other"))) for g in c["games"]]
    t += ["", "Per cause (before -> after, change; biggest change first):"]
    for x in c["causes"][:top]:
        t.append("  %5d -> %5d (%+d)  [%s] %s" % (x["before"], x["after"], x["after"] - x["before"], BG.TITLE[x["group"]], x["cause"][:120]))
        t += ["        %s: %d -> %d" % (g, a, b) for g, (a, b) in list(x["per_game"].items())[:4] if a != b]
    t += ["", "Causes that disappeared: %d" % len(c["gone"])] + ["  " + x[:130] for x in c["gone"][:top]]
    t += ["", "New causes: %d" % len(c["new"])] + ["  " + x[:130] for x in c["new"][:top]]
    t += (["", "Games only in the old round: " + ", ".join(c["only_old"])] if c["only_old"] else []) + (["Games only in the new round: " + ", ".join(c["only_new"])] if c["only_new"] else [])
    return "\n".join(t)
