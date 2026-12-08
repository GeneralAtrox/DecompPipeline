"""Called but no C: a static report of the functions a game's entry reaches that have no usable C, so the boot stage's
"N missing function(s) called" (the STUB lines) can be read before any build. No build, no run, read-only on the workspace.

usage: py -3.12 tools/AutoOnboard/onboard_missing_callees.py --workspace WS --console dreamcast|saturn|gamecube|xbox360|xbox [--out FILE.md]

The walk: from the entry function (port/game.json "entry" when the game has one - what the boot run calls - else the
Dreamcast boot's own rule, onboard_dc_boot.pick_entry) along the direct calls of every function that has usable C:
state/graph.tsv (column 2, direct calls; pointer columns are left out) joined with the callees in the function's
harness or packet meta.json. A function has usable C when the records onboard_gaps reads call it translated (a matched
translated ledger row, or a PASS row of wave_game_translate.tsv on a current harness) or its row says "PASS at cap". A
callee with no usable C is listed and not walked into (the boot stops there). Left out: callees the kit's SDK supplies
(Dreamcast: a registry name that port/tools/kit_features.py finds in port/sdk/*.c). A callee that is not a catalog
function start is listed as such. A second count walks on through the functions without C too, to show what lies behind
them.
Known limit: calls through pointer tables and vtables are not in graph.tsv, so the list is a lower bound.
Not available (said, never shown as 0): no entry known, no call edges for any function reached, entry not in the
catalog. Other consoles work where the same files exist; where they do not the section says so.

Nearest existing: tools/AutoOnboard/onboard_gaps.py kit section (reads graph.tsv but only lists named library callees no
kit module defines, over the scope, with no entry, no depth and no look at which callees have C); core/sysassign.py edges()
(the same graph.tsv, for grouping systems, not for what has no C).
"""
import collections
import json
import pathlib
import re
import sys

TOOL = pathlib.Path(__file__).resolve().parents[2]
sys.path[:0] = [str(TOOL), str(TOOL / "tools"), str(TOOL / "tools" / "AutoOnboard"), str(TOOL / "port" / "tools")]

SHOWN = 10        # rows in the GAPS.md table
CHAINS = 5        # rows that also show the call chain
CHAIN_MAX = 8     # addresses in a shown chain
NOT_START = "not a function start"
AGENT = "agent"   # kind_of's reason for C that an agent matched (ledger), counted apart from the translated results
CLASSES = ("not a function start", "FAIL", "translator wrote no C", "could not test", "no row", "other")


def _read(path, default):
    try:
        return json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def registry_names(ws):
    """{addr: name} from readable/names/*.json, names only (the proto's function name)."""
    names = {}
    for f in sorted((pathlib.Path(ws) / "readable" / "names").glob("*.json")):
        for addr, e in (_read(f, {}).get("functions") or {}).items():
            m = re.search(r"(\w+)\s*\(", (e or {}).get("proto", ""))
            if m:
                names[addr] = m.group(1)
    return names


def reason_class(kind, why):
    """(class, words) for a function without usable C, from onboard_gaps.outcome's own words."""
    if kind == "not translated":
        if why.startswith("FAIL at"):
            return "FAIL", why
        if why.startswith("no C:"):
            return "translator wrote no C", why[5:].strip()
        return "other", why
    if kind == "refused":
        return "could not test", why
    return "no row", why


def kind_of_factory(ws, outcome, led, rows, tv, st, refusals):
    """kind_of(addr) -> (kind, why) with kind "translated" for usable C: onboard_gaps.outcome's, and a "PASS at cap" row
    on a current harness (core/cap_mode: compared at a call count, not matched, but C that runs)."""
    def kind_of(a):
        row = rows.get(a)
        if row and row[0].startswith("PASS at cap") and row[2] == "current":
            return "translated", ""
        k = outcome(a, ws, led, rows, tv, st, refusals)
        if k[0] == "not translated" and k[1].startswith("matched by an agent"):
            return "translated", AGENT  # the ledger has a matching C an agent wrote: C the port can use, not from the translated results
        return k
    return kind_of


def entry_of(ws, console, catalog):
    """(addr, how) of the entry, or (None, why)."""
    ws = pathlib.Path(ws)
    for d in (ws.parent, ws.parent.parent):
        g = _read(d / "port" / "game.json", None)
        if isinstance(g, dict) and (g.get("entry") or {}).get("addr"):
            return g["entry"]["addr"].lower(), f"{d / 'port' / 'game.json'} \"entry\""
    if console == "dreamcast" and catalog:
        try:
            import onboard_dc_boot
            a = onboard_dc_boot.pick_entry(ws, _read(ws / "project.json", {}))
        except Exception as e:  # noqa: BLE001 - said below, never an empty report
            return None, f"onboard_dc_boot.pick_entry failed: {e}"
        return (a, "onboard_dc_boot.pick_entry (no port/game.json entry yet)") if a else (None, "the catalog is empty")
    return None, f"no port/game.json entry, and no entry rule for {console}"


class Edges:
    """Direct calls per function: graph.tsv column 2, joined with the callees of its harness or packet meta.json."""

    def __init__(self, ws):
        self.ws, self.graph, self.have_graph = pathlib.Path(ws), {}, False
        g = self.ws / "state" / "graph.tsv"
        if g.is_file():
            self.have_graph = True
            for line in g.read_text(encoding="utf-8", errors="replace").splitlines():
                p = line.split("\t")
                if len(p) > 1:
                    self.graph[p[0]] = {c for c in p[1].split(",") if c}

    def of(self, a):
        """(set of direct callees, whether any record of this function exists)."""
        out, rec = set(self.graph.get(a) or ()), a in self.graph
        for d in ("harness", "packets"):
            m = self.ws / d / a / "meta.json"
            if m.is_file():
                rec = True
                out |= {c["addr"] for c in (_read(m, {}).get("callees") or []) if isinstance(c, dict) and c.get("addr")}
        return out, rec


def walk(edges, entry, has_c, skip, through_all=False):
    """BFS from entry. Returns (visited depth, parent, callers {callee: set of walked callers}, walked, records seen)."""
    depth, parent, callers, walked, recs = {entry: 0}, {}, collections.defaultdict(set), [], 0
    queue = collections.deque([entry])
    while queue:
        a = queue.popleft()
        if not through_all and not has_c(a):
            continue
        out, rec = edges.of(a)
        walked.append(a)
        recs += rec
        for c in sorted(out):
            if c == a or c in skip:
                continue
            callers[c].add(a)
            if c not in depth:
                depth[c], parent[c] = depth[a] + 1, a
                queue.append(c)
    return depth, parent, callers, walked, recs


def chain(parent, a):
    out = [a]
    while out[-1] in parent:
        out.append(parent[out[-1]])
    return out[::-1]


def report(ws, console, kind_of, catalog=None, skip=(), names=None):
    """The report dict. rep["available"] False means it could not be made (rep["why"] says why): never an empty list."""
    ws = pathlib.Path(ws)
    cat = {f["addr"] for f in (_read(ws / "state" / "catalog.json", {}) or {}).get("functions", [])} if catalog is None else catalog
    rep = {"available": False, "console": console}
    if not cat:
        return {**rep, "why": "no state/catalog.json (the census stage writes it): the function starts are not known"}
    entry, how = entry_of(ws, console, cat)
    if not entry:
        return {**rep, "why": f"no entry function known: {how}"}
    if entry not in cat:
        return {**rep, "why": f"the entry {entry} ({how}) is not a function start in state/catalog.json", "entry": entry}
    edges = Edges(ws)
    has_c = lambda a: kind_of(a)[0] == "translated"  # noqa: E731
    depth, parent, callers, walked, recs = walk(edges, entry, has_c, set(skip))
    entry_c = has_c(entry)
    if entry_c and walked and not recs:
        return {**rep, "why": "no call edges: neither state/graph.tsv nor a harness or packet meta.json has a record of "
                              f"any of the {len(walked)} functions reached, so the walk is not meaningful "
                              "(`decomp.py systems --graph` writes graph.tsv)", "entry": entry}
    names = names or {}
    rows = []
    for a, d in depth.items():
        if a == entry and entry_c or has_c(a):
            continue
        cls, why = (NOT_START, "the census found no function here (data, or the middle of a function)") if a not in cat \
            else reason_class(*kind_of(a))
        rows.append({"addr": a, "name": names.get(a) if names.get(a) and not names[a].startswith("fn_") else "",
                     "class": cls, "why": why, "callers": len(callers.get(a, ())), "depth": d, "chain": chain(parent, a)})
    rows.sort(key=lambda r: (r["depth"], -r["callers"], r["addr"]))
    wc = len([a for a in walked if a != entry or entry_c])
    agent = sum(1 for a in walked if kind_of(a) == ("translated", AGENT))
    by = collections.Counter(r["class"] for r in rows)
    d2, _, _, _, _ = walk(edges, entry, has_c, set(skip), through_all=True)
    return {**rep, "available": True, "entry": entry, "entry_how": how, "entry_name": names.get(entry, ""),
            "entry_has_c": entry_c, "entry_why": "" if entry_c else (reason_class(*kind_of(entry))
                                                                    if entry in cat else (NOT_START, ""))[0],
            "edge_source": "state/graph.tsv + meta.json callees" if edges.have_graph else "harness/packets meta.json callees (no state/graph.tsv)",
            "reachable": len(depth), "with_c": wc, "with_c_agent": agent, "without_c": len(rows), "by_reason": dict(by), "rows": rows,
            "skipped_kit": len(set(skip)), "beyond_reachable": len(d2),
            "beyond_without_c": sum(1 for a in d2 if not has_c(a))}


def nums(rep):
    """The numbers a verdict and the batch carry. Not available is "not known", never 0."""
    if not rep["available"]:
        return {"entry has C": "not known", "reachable without C": "not known"}
    return {"entry has C": "yes" if rep["entry_has_c"] else "no", "reachable without C": rep["without_c"]}


def lines(rep):
    """GAPS.md section lines."""
    head = ["Static, from the call graph: the functions the entry reaches that have no usable C. The boot stage's STUB lines "
            "(\"N missing function(s) called\") are these; this list needs no build."]
    if not rep["available"]:
        return head + ["", f"Not available for this game: {rep['why']}."]
    e = rep["entry"]
    out = head + ["", f"- entry: `{e}`{' ' + rep['entry_name'] if rep['entry_name'] else ''} (from {rep['entry_how']}); "
                  + ("entry has C: yes" if rep["entry_has_c"] else
                     f"**entry has C: NO** ({rep['entry_why']}): the boot run stops in its first call, and nothing "
                     "below the entry is walked")]
    out += [f"- reachable by direct calls through functions with C: {rep['reachable']}; with C: {rep['with_c']}"
            + (f" ({rep['with_c_agent']} of them C an agent matched, from the ledger, not the translated results)" if rep["with_c_agent"] else "")
            + "; "
            f"without C: {rep['without_c']}" + (" (by reason: " + ", ".join(f"{k} {v}" for k, v in sorted(
                rep["by_reason"].items(), key=lambda kv: -kv[1])) + ")" if rep["without_c"] else ""),
            f"- if the walk went on through the functions without C too: {rep['beyond_reachable']} reachable, "
            f"{rep['beyond_without_c']} without C",
            f"- edges read: {rep['edge_source']}; callees the kit's SDK supplies, left out: {rep['skipped_kit']}",
            "- limit: calls through pointer tables and vtables are not in graph.tsv, so this list is a lower bound.", ""]
    if not rep["rows"]:
        return out + ["Every function the walk reached has C."]
    out += ["| depth | address | name | why no C | called by | chain from the entry |", "|---|---|---|---|---|---|"]
    for i, r in enumerate(rep["rows"][:SHOWN]):
        ch = " > ".join(r["chain"][:CHAIN_MAX]) + (" > ..." if len(r["chain"]) > CHAIN_MAX else "") if i < CHAINS else ""
        out.append(f"| {r['depth']} | {r['addr']} | {r['name'] or '-'} | {r['class']}: {r['why'].replace('|', '/')[:100]} "
                   f"| {r['callers']} | {ch} |")
    return out + ([f"... and {len(rep['rows']) - SHOWN} more, nearest the entry first."] if len(rep["rows"]) > SHOWN else [])


def batch_row(rep):
    """What a batch row keeps: the figures, the reasons with counts, and a few example addresses per reason."""
    if not rep["available"]:
        return {"available": False, "why": rep["why"], "entry_has_c": "not known", "reachable_no_c": None}
    ex = collections.defaultdict(list)
    for r in rep["rows"]:
        if len(ex[r["class"]]) < 3:
            ex[r["class"]].append(r["addr"])
    return {"available": True, "entry": rep["entry"], "entry_has_c": "yes" if rep["entry_has_c"] else "no",
            "entry_why": rep["entry_why"], "reachable": rep["reachable"], "with_c": rep["with_c"],
            "reachable_no_c": rep["without_c"], "with_c_agent": rep["with_c_agent"], "by_reason": rep["by_reason"], "examples": dict(ex)}


def report_ws(ws, console):
    """The report for a workspace on its own (the batch summary): loads the records onboard_gaps reads."""
    import onboard_gaps as G
    from wave_game import given_up
    ws = pathlib.Path(ws)
    led = (G.read(ws / "state" / "ledger.json", {}) or {}).get("functions") or {}
    tv = (G.read(ws / "state" / "translator_verdicts.json", {}) or {}).get("functions") or {}
    st = G.read(ws / "state" / "wave_game.json", {})
    rows = {}
    tsv = ws / "state" / "wave_game_translate.tsv"
    if tsv.is_file():
        for line in tsv.read_text(encoding="utf-8", errors="replace").splitlines():
            p = line.split("\t")
            if len(p) >= 5:
                rows[p[0]] = p[1:5]
    refusals = {a: why for a, (_, why) in given_up(ws, None).items()}
    return report_for(ws, console, G.outcome, led, rows, tv, st, refusals)


def report_for(ws, console, outcome, led, rows, tv, st, refusals):
    """The report, given the records already loaded (onboard_gaps.build has them)."""
    try:
        names = registry_names(ws)
        return report(ws, console, kind_of_factory(ws, outcome, led, rows, tv, st, refusals), names=names,
                      skip=kit_supplied(ws, console, names))
    except Exception as e:  # noqa: BLE001 - a console whose files differ: said in the section, GAPS.md still written
        return {"available": False, "console": console, "why": f"not available for this console's files ({type(e).__name__}: {e})"}


def kit_supplied(ws, console, names):
    """Addresses whose registry name the kit's SDK modules define (Dreamcast only; others have no kit list)."""
    if console != "dreamcast":
        return set()
    import kit_features
    have = kit_features.features()["names"]
    return {a for a, n in names.items() if not n.startswith("fn_") and n in have}


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--workspace", required=True)
    ap.add_argument("--console", required=True, choices=("dreamcast", "saturn", "gamecube", "xbox360", "xbox"))
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    rep = report_ws(a.workspace, a.console)
    text = "\n".join(["## Called but no C", ""] + lines(rep)) + "\n"
    if a.out:
        pathlib.Path(a.out).write_text(text, encoding="utf-8", newline="\n")
    print(text)
    print(json.dumps({"numbers": nums(rep), "by_reason": rep.get("by_reason"), "reachable": rep.get("reachable")}))


if __name__ == "__main__":
    main()
