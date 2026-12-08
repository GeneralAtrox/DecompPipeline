"""One summary of how a batch of games went: per game the onboard stage it reached, its function counts (PASS, FAIL, NOTRANSLATE, other),
its time and cost; across games the causes that stopped functions, ranked by how many functions and how many games each one hits, and the
onboarding failures grouped the same way. A cause is the judge's or translator's own reason, normalised (addresses and numbers folded to #).

usage: py -3.12 tools/batch_summary.py [--games FILE.json] [--out DIR] [--text] [--work-orders DIR] [PATH ...]
       py -3.12 tools/batch_summary.py --compare OLD.json NEW.json
  PATH      a game folder (holds .work/onboard and decomp/), or a workspace (holds project.json and state/); the folder a server queue's
            Bring back copies into is the same layout. FILE.json is a list of PATH strings or {"path", "name", "seconds", "cost", "pack"} (pack: where its repair pack is, default <game>/.work/repair-pack).
  --out DIR writes batch_summary.json and batch_summary.html there. --text prints the plain-text page. Read-only on the games.

Per function the records are the ones tools/AutoOnboard/onboard_gaps.py reads (state/wave_game_translate.tsv, ledger.json,
translator_verdicts.json, harness meta): its outcome() is called, not copied, so a game's row here equals its GAPS.md. The scope is
state/wave_game.json's; a game with none is counted over the functions its records name. Nothing is judged or run here.
Game code and library code are counted apart for a game whose workspace has state/library_functions.json (tools/libclass.py).
Each game also gets "entry has C" and "reachable without C" (tools/AutoOnboard/onboard_missing_callees.py: static, from its entry; "not known" when
the files are missing); tools/batch_workorders.py ranks those reasons across games.
Groups: tools/batch_groups.py (the plain groups); repair packs: tools/repair_pack.py; work orders and --compare: tools/batch_workorders.py.
Nearest existing: tools/AutoOnboard/onboard_gaps.py (GAPS.md: the same grouping for ONE game, and its write() starts a scope run when
there is none) - it never compares games, and onboarding failures are outside it; tools/scorecard.py counts jobs, not causes.
"""
import argparse
import collections
import html
import json
import pathlib
import re
import sys
import time

TOOL = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(TOOL), str(TOOL / "tools"), str(TOOL / "tools" / "AutoOnboard"), str(TOOL / "port" / "tools")]
import batch_groups as BG  # noqa: E402
import libclass as LC  # noqa: E402
import onboard_gaps as G  # noqa: E402
import onboard_missing_callees as MC  # noqa: E402  (called but no C: static, from the entry)

ORDER = ["project", "machine", "disc", "extract", "census", "symbols", "window", "boot", "register", "estimate", "translate", "gaps", "overview"]
EXAMPLES = 5  # per cause per game in the JSON (the repair pack's number); the text and page show 3
CAP_GAMES = 200


def resolve(p):
    """(game folder or None, workspace or None) for a path given as a game folder or a workspace."""
    p = pathlib.Path(p)
    if (p / "project.json").is_file() and (p / "state").is_dir():
        ws, game = p, (p.parent if (p.parent / ".work" / "onboard").is_dir() else None)
    else:
        game = p
        ws = next((c for c in (p / "decomp", p / "ws", p / ".work" / "live" / "decomp") if (c / "project.json").is_file()), None)  # live: gm_stream.py
    if game is None and (p / ".work" / "onboard").is_dir():
        game = p
    return game, ws


def stages(game):
    """{stage: verdict dict} from <game>/.work/onboard/*.json, in the tool's order."""
    out = {}
    d = pathlib.Path(game) / ".work" / "onboard" if game else None
    for f in sorted(d.glob("*.json")) if d and d.is_dir() else []:
        v = G.read(f, None)
        if isinstance(v, dict) and v.get("stage") and v.get("status"):
            out[v["stage"]] = v
    return dict(sorted(out.items(), key=lambda kv: ORDER.index(kv[0]) if kv[0] in ORDER else 99))


def cause_class(kind, why):
    """FAIL / NOTRANSLATE / other, from onboard_gaps.outcome's own words."""
    if why.startswith("FAIL at"):
        return "FAIL"
    if why.startswith("no C:"):
        return "NOTRANSLATE"
    return "other"


def functions(ws):
    """(scope size or None, {addr: (kind, why)}) from the records onboard_gaps reads; a game with no record gives (None, {})."""
    if not ws:
        return None, {}
    ws = pathlib.Path(ws)
    st = G.read(ws / "state" / "wave_game.json", {})
    led = (G.read(ws / "state" / "ledger.json", {}) or {}).get("functions") or {}
    tv = (G.read(ws / "state" / "translator_verdicts.json", {}) or {}).get("functions") or {}
    rows, tsv = {}, ws / "state" / "wave_game_translate.tsv"
    if tsv.is_file():
        for line in tsv.read_text(encoding="utf-8", errors="replace").splitlines():
            p = line.split("\t")
            if len(p) >= 5:
                rows[p[0]] = p[1:5]
    scope = list(st["scope"]) if st.get("scope") else sorted(set(rows) | {a for a, r in led.items() if r.get("source") == "translated"} | set(tv))
    if not scope:
        return None, {}
    refusals = {a: why for a, (_, why) in G.given_up(ws, None).items()}
    return len(scope), {a: G.outcome(a, ws, led, rows, tv, st, refusals) for a in scope}


def disk_line(ws, game):
    """Peak disk ops/s, peak MB/s and the minutes the queue was over 2, from the game's run_timing.json (None: not recorded)."""
    for f in ([pathlib.Path(ws) / "state" / "run_timing.json"] if ws else []) + ([pathlib.Path(game) / ".work" / "onboard" / "timing.json"] if game else []):
        rec = G.read(f, None)
        if not isinstance(rec, dict):
            continue
        mins = [m for m in rec.get("minutes") or [] if m.get("disk_ops") is not None]
        if not mins:
            return {"measured": False, "why": (rec.get("disk") or {}).get("why") or "no disk samples"}
        return {"measured": True, "peak_ops": max(m["disk_ops"] for m in mins),
                "peak_mbs": round(max((m.get("disk_read_mbs") or 0) + (m.get("disk_write_mbs") or 0) for m in mins), 1),
                "queue_over_2_minutes": sum(1 for m in mins if (m.get("disk_queue") or 0) > 2), "minutes": len(mins)}
    return None


def disk_text(d):
    if not d:
        return ""
    if not d["measured"]:
        return "disk not measured (%s)" % d["why"]
    return "disk peak %s ops/s, %s MB/s; %s" % (d["peak_ops"], d["peak_mbs"], "disk was the limit for %d minutes (queue over 2)" % d["queue_over_2_minutes"] if d["queue_over_2_minutes"] else "disk was not the limit (queue never over 2)")


def program_workspaces(game, ws):
    """[(suffix, workspace)] of a game's program workspaces (a Dreamcast game with several: decomp, decomp-MAIN, ...,
    onboard_dc_multi.programs, the same list the stages work on); [("", ws)] for one. The suffix ("@MAIN") keeps two programs'
    functions at the same address apart."""
    import onboard_dc_multi as MP
    cons = (G.read(pathlib.Path(game) / ".work" / "onboard" / "project.json", {}) or {}).get("console") if game else None
    try:
        progs = MP.programs(game, cons) if game and ws and pathlib.Path(ws).name == "decomp" else []
    except Exception:  # a game whose census is not whole: its one workspace, as before
        progs = []
    return [("@" + p.tag.lstrip("_") if p.tag else "", p.ws) for p in progs] if len(progs) > 1 else [("", ws)]


def one(item):
    """The summary row of one game and the (cause -> addresses) it contributes."""
    item = {"path": item} if isinstance(item, str) else dict(item)
    game, ws = resolve(item["path"])
    sv = stages(game)
    proj = G.read(pathlib.Path(game) / ".work" / "onboard" / "project.json", {}) if game else {}
    row = {"name": item.get("name") or proj.get("name") or pathlib.Path(game or ws or item["path"]).name, "path": str(game or ws or item["path"]),
           "workspace": str(ws) if ws else "", "stages": {k: v["status"] for k, v in sv.items()}, "reached": "", "onboard_failed": [],
           "functions": None, "PASS": 0, "FAIL": 0, "NOTRANSLATE": 0, "other": 0, "seconds": item.get("seconds"), "cost": item.get("cost"), "pack": item.get("pack")}
    cov = any(v.get("coverage") is True for v in sv.values())  # Translator coverage only (onboard_coverage.py): no boot by design
    if item.get("coverage") is not None:  # the queue's own mark (Game Monitor's Batch results): it holds for a game that never started
        cov = bool(item["coverage"])
    ok = [k for k, v in sv.items() if v["status"] in ("ok", "not-applicable") and k not in ("overview", "gaps") and v.get("coverage") is not True]
    row["reached"] = ok[-1] if ok else ("nothing yet" if not sv else "nothing finished")
    row["route"] = "coverage" if cov else "full"
    judged = sv.get("translate", {}).get("status") == "ok" and sv.get("gaps", {}).get("status") in ("ok", "not-applicable")
    row["complete"] = judged if cov else sv.get("boot", {}).get("status") == "ok"  # coverage: every function judged is the finish line
    if cov and judged:
        row["reached"] = "all judged"
    row["onboard_failed"] = [{"stage": k, "cause": norm_stage(k, v)} for k, v in sv.items() if v["status"] == "error"]
    parts, n, outs = program_workspaces(game, ws), None, {}
    for suffix, w in parts:  # every program of the game; an address carries its program's suffix
        k, o = functions(w)
        n = None if k is None and n is None else (n or 0) + (k or 0)
        outs.update({a + suffix: v for a, v in o.items()})
    row["functions"] = n
    libs = {a + suffix: f for suffix, w in parts for a, f in LC.of(w).items()}  # tools/libclass.py: library code as a class
    row["split"], row["library_doubt"] = LC.split(outs, libs), LC.doubt_rows(outs, libs)
    row["programs"] = [str(w) for _, w in parts] if len(parts) > 1 else []
    row["disk"] = disk_line(ws, game)
    row["callee_gaps"] = callee_gaps(game, ws, parts)
    causes = collections.defaultdict(list)
    for a, (kind, why) in outs.items():
        if kind == "translated":
            row["PASS"] += 1
        else:
            c = cause_class(kind, why)
            row[c] += 1
            causes[(c, kind, why)].append(a)
    if row["seconds"] is None and ws:
        hrs = [(G.read(pathlib.Path(w) / "state" / "wave_game.json", {}) or {}).get("hours") for _, w in parts]
        hrs = [h for h in hrs if isinstance(h, dict) and h]
        row["seconds"] = round(sum(sum(h.values()) for h in hrs) * 3600) if hrs else None
    return row, causes


def callee_gaps(game, ws, parts):
    """tools/AutoOnboard/onboard_missing_callees.batch_row of the game's boot workspace (the one program, or the boot program of
    several); "not known" with the reason when the files are not there, never 0."""
    cons = (G.read(pathlib.Path(game) / ".work" / "onboard" / "project.json", {}) or {}).get("console") if game else None
    if ws and not cons:  # an older layout: the console from the workspace's target ("dreamcast_sh4", "xbox360_ppc", ...)
        cons = str((G.read(pathlib.Path(ws) / "project.json", {}) or {}).get("target") or "").split("_")[0]
        cons = cons if cons in ("dreamcast", "saturn", "gamecube", "xbox360", "xbox") else None
    if not ws or not cons:
        return MC.batch_row({"available": False, "why": "no workspace or console recorded"})
    boot = ws
    if len(parts) > 1:
        import onboard_dc_multi as MP
        boot = next((p.ws for p in MP.programs(game, cons) if p.kind == "boot"), ws)
    return MC.batch_row(MC.report_ws(boot, cons))


def norm_stage(stage, v):
    """An onboarding failure's cause: the stage and its message, numbers and paths folded, first 140 characters."""
    msg = re.sub(r"[A-Za-z]:\\[^\s;,)]*", "<path>", str(v.get("message") or ""))
    msg = re.sub(r"^%s:\s*" % stage, "", msg)
    return "%s: %s" % (stage, G.short(msg.split(" | ")[0], 140))


def summarize(items):
    items = list(items)[:CAP_GAMES]
    games, by_cause, by_onb = [], collections.defaultdict(dict), collections.defaultdict(list)
    for it in items:
        row, causes = one(it)
        games.append(row)
        for (c, kind, why), addrs in causes.items():
            by_cause[(c, why)][row["name"]] = sorted(addrs)
        for f in row["onboard_failed"]:
            by_onb[f["cause"]].append(row["name"])
    cl = [{"cause": why, "class": c, "functions": sum(map(len, g.values())), "games": len(g),
           "per_game": {n: {"count": len(a), "examples": a[:EXAMPLES]} for n, a in sorted(g.items(), key=lambda kv: -len(kv[1]))}}
          for (c, why), g in by_cause.items()]
    cl.sort(key=lambda x: (-x["functions"], -x["games"], x["cause"]))
    ob = sorted(({"cause": c, "games": sorted(set(g)), "count": len(set(g))} for c, g in by_onb.items()), key=lambda x: (-x["count"], x["cause"]))
    tot = {k: sum(g[k] or 0 for g in games) for k in ("functions", "PASS", "FAIL", "NOTRANSLATE", "other")}
    tot["games"] = len(games)
    tot["entry_no_c"] = sum(1 for g in games if g["callee_gaps"]["entry_has_c"] == "no")
    tot["reachable_no_c"] = sum(g["callee_gaps"]["reachable_no_c"] or 0 for g in games)
    tot["complete"] = sum(1 for g in games if g["complete"])
    tot["coverage"] = sum(1 for g in games if g["route"] == "coverage")
    tot["cost"] = round(sum(g["cost"] for g in games if g["cost"] is not None), 2) if any(g["cost"] is not None for g in games) else None
    return {"made": time.strftime("%Y-%m-%d %H:%M"), "totals": tot, "games": games, "causes": cl, "groups": BG.regroup(cl), "onboarding": ob}


def hm(s):
    return "" if s is None else ("%d min" % round(s / 60) if s < 7200 else "%.1f h" % (s / 3600))


def text(r, top=8):
    t = r["totals"]
    out = ["Batch results: %d games (%d complete, %d translator coverage only), %s functions: %d PASS, %d FAIL, %d NOTRANSLATE, %d other%s" %
           (t["games"], t["complete"], t["coverage"], t["functions"], t["PASS"], t["FAIL"], t["NOTRANSLATE"], t["other"],
            ", cost about $%.2f" % t["cost"] if t["cost"] is not None else ""), ""]
    out.append("%-34s %-14s %7s %6s %5s %5s %5s %8s %7s %6s %9s" % ("game", "onboard", "funcs", "PASS", "FAIL", "NOTR", "other", "time", "cost", "entryC", "reach-noC"))
    for g in r["games"]:
        out.append("%-34s %-14s %7s %6s %5s %5s %5s %8s %7s %6s %9s" % (g["name"][:34], g["reached"][:14], g["functions"] if g["functions"] is not None else "-", g["PASS"], g["FAIL"],
                                                        g["NOTRANSLATE"], g["other"], hm(g["seconds"]), "$%.2f" % g["cost"] if g["cost"] is not None else "",
                                                        g["callee_gaps"]["entry_has_c"], "-" if g["callee_gaps"]["reachable_no_c"] is None else g["callee_gaps"]["reachable_no_c"]))
    out += ["", "entryC: the entry function has C; reach-noC: functions the entry reaches by direct calls (through functions with C) that have none (static, a lower bound; - = not known)."]
    out += ["", "Disk, per game:"] + ["  %-34s %s" % (g["name"][:34], disk_text(g.get("disk"))) for g in r["games"] if g.get("disk")]
    return chr(10).join(out + LC.text(r["games"]) + BG.text(r, top))


CSS = ("body{font:15px/1.45 system-ui,sans-serif;margin:16px auto;max-width:1000px;padding:0 16px;color:#222;background:#fff}"
       "table{border-collapse:collapse;width:100%;margin:8px 0}td,th{border-bottom:1px solid #ddd;padding:4px 8px;text-align:left;vertical-align:top}"
       "td.n,th.n{text-align:right}.mu{color:#666}code{font-size:13px}@media(prefers-color-scheme:dark){body{background:#181818;color:#ddd}td,th{border-color:#444}.mu{color:#999}}")


def page(r, top=12):
    e, t = html.escape, r["totals"]
    rows = "".join("<tr><td>%s</td><td>%s</td><td class=n>%s</td><td class=n>%d</td><td class=n>%d</td><td class=n>%d</td><td class=n>%d</td><td class=n>%s</td><td class=n>%s</td><td class=n>%s</td><td class=n>%s</td></tr>" %
                   (e(g["name"]), e(g["reached"] + ("; stopped at " + g["onboard_failed"][0]["stage"] if g["onboard_failed"] else "")), g["functions"] if g["functions"] is not None else "-",
                    g["PASS"], g["FAIL"], g["NOTRANSLATE"], g["other"], hm(g["seconds"]), "$%.2f" % g["cost"] if g["cost"] is not None else "",
                    g["callee_gaps"]["entry_has_c"], "-" if g["callee_gaps"]["reachable_no_c"] is None else g["callee_gaps"]["reachable_no_c"]) for g in r["games"])
    dk = "".join("<tr><td>%s</td><td>%s</td></tr>" % (e(g["name"]), e(disk_text(g["disk"]))) for g in r["games"] if g.get("disk"))
    dsk = "<h2>Disk, per game</h2><table>%s</table>" % dk if dk else ""
    return ("<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'><title>Batch results</title><style>%s</style></head><body>"
            "<h1>Batch results</h1><p>%d games (%d complete), %s functions: %d PASS, %d FAIL, %d NOTRANSLATE, %d other%s. <span class=mu>Made %s.</span></p>"
            "<h2>Each game</h2><table><tr><th>Game</th><th>Onboard</th><th class=n>Functions</th><th class=n>PASS</th><th class=n>FAIL</th><th class=n>No C</th><th class=n>Other</th><th class=n>Time</th><th class=n>Cost</th><th class=n>Entry has C</th><th class=n>Reachable without C</th></tr>%s</table>"
            "%s%s%s</body></html>") % (
        CSS, t["games"], t["complete"], t["functions"], t["PASS"], t["FAIL"], t["NOTRANSLATE"], t["other"], ", cost about $%.2f" % t["cost"] if t["cost"] is not None else "", e(r["made"]), rows, dsk, LC.page(r["games"]), BG.page(r, top))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("paths", nargs="*")
    ap.add_argument("--games")
    ap.add_argument("--out")
    ap.add_argument("--text", action="store_true")
    ap.add_argument("--work-orders", help="DIR: one short markdown file per top cause, and INDEX.md (tools/batch_workorders.py)")
    ap.add_argument("--compare", nargs=2, metavar=("OLD.json", "NEW.json"), help="two rounds' batch_summary.json: what changed per game and per cause")
    a = ap.parse_args(argv)
    if a.compare:
        import batch_workorders as W
        print(W.compare_text(*a.compare))
        return
    items = list(a.paths) + (json.loads(pathlib.Path(a.games).read_text(encoding="utf-8")) if a.games else [])
    assert items, "give at least one game folder or workspace"
    r = summarize(items)
    if a.out:
        o = pathlib.Path(a.out)
        o.mkdir(parents=True, exist_ok=True)
        (o / "batch_summary.json").write_text(json.dumps(r, indent=1), encoding="utf-8")
        (o / "batch_summary.html").write_text(page(r), encoding="utf-8")
    if a.work_orders:
        import batch_workorders as W
        print("work orders:", W.write(r, a.work_orders))
    if a.text or not (a.out or a.work_orders):
        print(text(r))


if __name__ == "__main__":
    main()
