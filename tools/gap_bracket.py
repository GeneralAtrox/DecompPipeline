"""Report the native-ready floor and the known function gaps from existing workspace and boot records.

Nearest existing: tools/AutoOnboard/onboard_gaps.py - reports translator outcomes and kit coverage, but does not
combine judged code, bindings and the latest observed stubs into one count per known function.

A current per-function PASS counts even in a results-only workspace. The report identifies passes whose C is
absent locally. Runtime stubs take precedence, with their static cause retained when available. The denominator
includes catalog addresses and identified runtime stubs outside the catalog. It cannot count undiscovered code.
"""
import argparse
from collections import Counter
import datetime
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
for directory in (ROOT, ROOT / "tools" / "AutoOnboard", ROOT / "port" / "tools"):
    sys.path.insert(0, str(directory))

from core import port_map, port_map_native, proof, scope  # noqa: E402
from core.filelock import read_json  # noqa: E402
import onboard_dc_bootsplit as boot_split  # noqa: E402
from onboard_dc_multi import programs  # noqa: E402
from onboard_dc_rejudge import tsv_rows  # noqa: E402
from onboard_stages import CONSOLES, STATE_DIR, StageError  # noqa: E402
from tx_port import judge_rows  # noqa: E402

CATALOG = "state/catalog.json"
CAUSES = ("runtime_stub_hit", "judge_fail", "low_coverage", "unproven", "never_prepared", "kit_or_boundary")
BOUNDARIES = {"boundary", "frame_helper", "import", "library", "replaced", "sdk_import"}
BOOT_STUB = re.compile(r"(?:^|, )([0-9a-f]{8}) ([^,\s]+)")
BOOT_REASON = re.compile(r"; ([0-9a-f]{8}) [^:;]+: ([^;]+)")
BOOT_RATIO = re.compile(r"\b(\d+) of (\d+) tests? differ")
GAPS_COUNT = re.compile(r"^- functions called with no C \(STUB lines, in call order\): (\d+)", re.M)
GAPS_STUB = re.compile(r"  - `([0-9a-f]{8})` (\S+)")
LOG_COUNT = re.compile(r"^STUBS: (\d+) distinct stubbed functions called", re.M)
NO_HOST = "no host function"
WAVE_RATIO = re.compile(r"dev (\d+)/(\d+) match, hidden (\d+)/(\d+) match")


def ratio(failing, total):
    if isinstance(failing, int) and isinstance(total, int) and 0 < failing <= total:
        return {"failing": failing, "total": total, "ratio": failing / total}
    return {}


def judge_failure(port, ledger, wave):
    if port.get("verdict") == "FAIL" and (
            port.get("stage") != "compare" or port.get("failing") != 0):
        return {"reason": f"port-form judge failed at {port.get('stage') or 'unknown stage'}",
                **ratio(port.get("failing"), port.get("total"))}
    attempt = (ledger.get("translated_fail") or {}).get("att") or next(
        (a for a in reversed(ledger.get("attempts") or [])
         if a.get("model") == "translated" and a.get("verdict") == "FAIL"), {})
    if attempt.get("verdict") == "FAIL":
        failing = (attempt.get("dev_failing"), attempt.get("hidden_failing"))
        total = (attempt.get("dev_total"), attempt.get("hidden_total"))
        counts = {}
        if attempt.get("stage") == "compare" and all(n is not None for n in (*failing, *total)):
            counts = ratio(sum(failing), sum(total))
        return {"reason": attempt.get("summary") or f"translator judge failed at {attempt.get('stage')}", **counts}
    if wave[0] == "FAIL" and wave[2] == "current":
        match = WAVE_RATIO.search(wave[3])
        counts = {}
        if match:
            dp, dt, hp, ht = map(int, match.groups())
            counts = ratio(dt + ht - dp - hp, dt + ht)
        return {"reason": wave[3] or f"translator judge failed at {wave[1]}", **counts}
    return None


def binding(ws, addr, bindings):
    if bindings is None:
        return None
    for bound in bindings.native.get(addr, ()):
        if bound["kind"] != "wrap" and bound["defined"] and bound["built"]:
            return "native"
    kit = bindings.kit_addr.get(addr) or bindings.kit.get(ws.names.get(addr))
    if kit and kit["on"]:
        return "kit"
    return None


def classify(ws, addr, entry, bound, in_scope, wave, tx):
    """Return the floor source or a static cause and its evidence."""
    row = ws.ledger.get(addr) or {}
    port, source = tx
    if bound:
        return {"floor": bound}
    boundary = next((v for v in (entry.get("kind"), row.get("status")) if v in BOUNDARIES), None)
    if boundary:
        return {"cause": "kit_or_boundary", "reason": boundary}
    gate = row.get("proof")
    gate = gate.get("state") if isinstance(gate, dict) else gate
    gate = gate or row.get("status")
    if gate in port_map.WEAK_PROOF:
        return {"cause": "low_coverage" if gate == proof.LOW else "unproven", "reason": gate}
    if addr in ws.readable and port_map.readable_pass(ws, addr)[0]:
        return {"floor": "readable"}
    if port.get("verdict") == "PASS" and port.get("sha256") and port_map.file_sha(source) == port["sha256"]:
        return {"floor": "port_translation"}
    passed = (row.get("status") == "matched" and (
        str(row.get("verdict_detail") or "").startswith("PASS")
        or any(a.get("verdict") == "PASS" for a in row.get("attempts") or ())))
    wave_pass = wave[0] == "PASS" and wave[2] == "current"
    recorded_pass = not wave[0] and ws.translator_pass.get(addr)
    if passed or wave_pass or recorded_pass:
        return {"floor": "raw" if ws.raw_file(addr).is_file() else "pass_record_only"}
    failure = judge_failure(port, row, wave)
    if failure:
        return {"cause": "judge_fail", **failure}
    if not in_scope:
        return {"cause": "kit_or_boundary", "reason": "outside the project's decompile scope"}
    verdict = port.get("verdict") or wave[0]
    if verdict == "PASS":
        return {"cause": "unproven", "reason": "port-form PASS has no matching C"}
    if port.get("verdict") == "FAIL" and port.get("stage") == "compare" and port.get("failing") == 0:
        return {"cause": "unproven", "reason": "port-form judge could not test the body"}
    if verdict or entry.get("refuse"):
        return {"cause": "unproven", "reason": port.get("why") or wave[3] or entry.get("refuse") or verdict}
    detail = row.get("verdict_detail") or ""
    if row.get("status") == "skipped" and detail.startswith("oracle could not produce"):
        return {"cause": "unproven", "reason": detail}
    if (ws.harness(addr) / "meta.json").is_file():
        meta = ws.meta(addr) or {}
        return {"cause": "unproven", "reason": meta.get("unsupported") or detail or "harness exists with no recorded PASS"}
    return {"cause": "never_prepared", "reason": "no harness"}


def stamp(path, value=None):
    if isinstance(value, (int, float)):
        return value
    if value:
        try:
            return datetime.datetime.fromisoformat(value).timestamp()
        except ValueError:
            pass
    return path.stat().st_mtime


def gap_stubs(path):
    """Read the emitted boot list, which GAPS.md bounds to the first 60 hits."""
    text = path.read_text(encoding="utf-8", errors="replace")
    count = GAPS_COUNT.search(text)
    if not count:
        return None
    rows = []
    for line in text[count.end():].strip("\n").splitlines():
        m = GAPS_STUB.fullmatch(line.strip("\r"))
        if not m:
            break
        rows.append(m.groups())
    return int(count[1]), rows


def runtime_evidence(game, port):
    """Most recent boot/log evidence. Summary counts may exceed the number of addresses available."""
    stage = game / STATE_DIR
    boot_path, gap_path = stage / "boot.json", stage / "gaps.json"
    boot, gaps = read_json(boot_path, {}), read_json(gap_path, {})
    numbers = boot.get("numbers") or {}
    candidates = []

    def add(path, when, hits, count=None, reasons=None, fault=None):
        hits = dict(hits)
        candidates.append((when, path, hits, max(len(hits), count or 0), reasons or {}, fault))

    reported = numbers.get("stubs hit")
    if type(reported) is int:
        hits = BOOT_STUB.findall(str(numbers.get("first stubs") or ""))
        reasons = dict(BOOT_REASON.findall(boot.get("message") or ""))
        add(boot_path, stamp(boot_path, boot.get("at")), hits, reported, reasons, numbers.get("deep_fault"))

    run = boot_split.rdir(port)
    mark_path = run / boot_split.MARK
    marker = read_json(mark_path, {})
    gap_active = marker.get("state") in ("pending", "failed")
    local_log = run / "port.log"
    named_log = (boot.get("paths") or {}).get("port.log")
    logs = [game / "port.log", port / "port.log", game / "data/logs/port.log"]
    if named_log:
        logs.append(game / named_log)
    if not gap_active:
        logs.append(local_log)
    for path in dict.fromkeys(p.with_name(n) for p in logs for n in (p.name, "port_sym.log")):
        local = path.parent == run and path.name in ("port.log", "port_sym.log")
        if not path.is_file() or (gap_active and local):
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        rows = sorted(boot_split.STUB_LINE.findall(text), key=lambda r: int(r[0]))
        hits = {addr: name for _, addr, name in rows}
        missing = dict.fromkeys(addr.lower() for addr in boot_split.NO_HOST_LINE.findall(text))
        count = LOG_COUNT.findall(text)
        fault = boot_split.FAULT_LINE.search(text)
        if not (hits or missing or count or fault or boot_split.EXIT_LINE.search(text)):
            continue
        reported = int(count[-1]) if count else 0
        when = stamp(path)
        if local and marker.get("state") == "complete":
            when = stamp(mark_path, marker.get("finished"))
            reported = max(reported, marker.get("stubs") or 0)
        if named_log and path in (game / named_log, (game / named_log).with_name("port_sym.log")):
            when = max(when, stamp(boot_path, boot.get("at")))
        total = max(len(hits), reported) + len(missing.keys() - hits.keys())
        add(path, when, {**dict.fromkeys(missing, "NO_HOST"), **hits}, total,
            dict.fromkeys(missing, NO_HOST), fault[0] if fault else None)
    if marker.get("state") == "complete" and not local_log.is_file() and type(marker.get("stubs")) is int:
        add(mark_path, stamp(mark_path, marker.get("finished")), [], marker["stubs"])

    markdown = stage / "GAPS.md"
    # Split boot rewrites the Markdown without resetting the gaps stage's stale verdict.
    if markdown.is_file() and (gaps.get("status") != "stale"
                               or marker.get("state") == "complete" and local_log.is_file()):
        listing = gap_stubs(markdown)
        if listing:
            count, hits = listing
            # A generated Markdown copy cannot supersede the run from which it was written.
            boot_log = local_log if local_log.is_file() else mark_path if mark_path.is_file() else None
            when = min(stamp(markdown), stamp(boot_log)) if boot_log else stamp(markdown, gaps.get("at"))
            add(markdown, when, hits, count)

    if not candidates:
        return {"source": None, "reported": None, "unidentified": 0, "fault": None}, {}, {}
    _, path, hits, count, reasons, fault = max(candidates, key=lambda c: (c[0], len(c[2]), c[1].suffix == ".log", bool(c[5])))
    return {"source": str(path), "reported": count, "unidentified": count - len(hits), "fault": fault}, hits, reasons


def workspace_report(path, port, hits, reasons, overlay=False):
    ws = port_map.Workspace(path)
    if not ws.catalog:
        data = read_json(path / CATALOG)
        if not isinstance(data, dict) or data.get("functions") != []:
            raise ValueError(f"no usable function catalog at {path / CATALOG}")
    binds = port_map_native.Bindings(ws, port) if (port / "game.json").is_file() else None
    game = read_json(port / "game.json", {}) if binds else {}
    tx_dir = (game.get("translator_c") or {}).get("dir")
    tx = judge_rows(port / tx_dir if tx_dir else path / "translated_port")
    waves, sc = tsv_rows(path, details=True), scope.Scope(ws.project, path)
    floor, buckets = Counter(), {c: [] for c in CAUSES}
    normalized = {}
    for addr, name in hits.items():
        a = ws.function(addr) if ws.project.get("target") == "dreamcast_sh4" else addr
        a = a or addr
        why = reasons.get(addr)
        if why == NO_HOST and a not in ws.catalog:
            why += " (absent from catalog)"
        normalized.setdefault(a, (name, why))
    for addr, (name, why) in normalized.items():
        buckets["runtime_stub_hit"].append({"addr": addr, "name": name, "workspace": str(path),
                                             **({"boot_reason": why} if why else {})})
    stub_rows = {r["addr"]: r for r in buckets["runtime_stub_hit"]}
    for addr, entry in ws.catalog.items():
        if overlay and addr not in sc:
            continue
        state = classify(ws, addr, entry, binding(ws, addr, binds), addr in sc,
                         waves.get(addr, ("", "", "", "")), tx.get(addr, ({}, None)))
        if addr in stub_rows:
            stub_rows[addr]["underlying"] = state
        elif "floor" in state:
            floor[state["floor"]] += 1
        else:
            cause = state.pop("cause")
            buckets[cause].append({"addr": addr, "name": ws.names.get(addr), "workspace": str(path), **state})
    for r in stub_rows.values():
        reason = r.get("boot_reason") or ""
        if match := BOOT_RATIO.search(reason):
            r.update(ratio(*map(int, match.groups())))
        if "underlying" not in r:
            r["underlying"] = {"reason": "address absent from this catalog"}
    return ws.project.get("name") or path.name, floor, buckets


def workspace_for(path):
    explicit = (path / CATALOG).is_file() and (path / "project.json").is_file()
    cfg = read_json(path / "port/game.json", {})
    configured = cfg.get("decomp")
    candidates = [path] if explicit else [path / "decomp", path / "workspace", path]
    if configured and not explicit:
        candidates.append(path / "port" / configured)
    return next((p.resolve() for p in candidates
                 if (p / "project.json").is_file() and (p / CATALOG).is_file()), None)


def game_report(path, main):
    explicit = main == path
    parent = path.parent if explicit else path
    game = parent if explicit and workspace_for(parent) == main else path
    port = game / "port"
    others = {}
    if not explicit and main == game / "decomp":
        project = read_json(main / "project.json")
        console = next((c for c, info in CONSOLES.items() if info[0] == project.get("target")), "")
        others = {p.ws: p.kind == "overlay" for p in programs(game, console) if p.ws != main}
    runtime, hits, reasons = runtime_evidence(game, port)
    name, floor, gaps = workspace_report(main, port, hits, reasons)
    for ws_path, overlay in others.items():
        _, f, g = workspace_report(ws_path, ws_path / "port", {}, {}, overlay=overlay)
        floor.update(f)
        for cause in CAUSES:
            gaps[cause].extend(g[cause])
    counts = {cause: len(items) for cause, items in gaps.items()}
    ready, gap = sum(floor.values()), sum(counts.values())
    return {"game": name,
            "workspaces": [str(main), *map(str, others)], "floor": ready, "floor_sources": dict(floor),
            "known_gap": gap, "native_share": ready / (ready + gap) if ready + gap else None,
            "counts": counts, "gaps": gaps, "runtime": runtime}


def render(reports):
    headings = ("Game", "Floor", "Known gap", "Native share", *CAUSES, "Record only")
    rows = []
    for g in reports:
        share = g["native_share"]
        rows.append((g["game"], g["floor"], g["known_gap"], "n/a" if share is None else f"{share:.1%}",
                     *(g["counts"][c] for c in CAUSES), g["floor_sources"].get("pass_record_only", 0)))
    widths = [max(map(len, map(str, col))) for col in zip(headings, *rows)]
    for row in [headings, *rows]:
        print("  ".join(f"{str(cell):{width}}" for cell, width in zip(row, widths)).rstrip())
    for g in reports:
        hits = g["gaps"]["runtime_stub_hit"]
        show = [r for i, r in enumerate(hits) if i < 5 or (r.get("boot_reason") or "").startswith(NO_HOST)]
        for r in show:
            evidence = r["underlying"] if not r.get("boot_reason") else {}
            tests = f" ({evidence['failing']}/{evidence['total']} tests failed)" if "ratio" in evidence else ""
            note = r.get("boot_reason") or r["underlying"].get("reason") or "PASS or binding on record"
            label = "NO_HOST" if note.startswith(NO_HOST) else "STUB"
            name = "" if r["name"] == label else f" {r['name']}"
            print(f"{g['game']} {label} {r['addr']}{name}{tests} - {note}")
        if fault := g["runtime"]["fault"]:
            print(f"{g['game']} {fault}")
        unknown = g["runtime"]["unidentified"]
        if len(hits) > len(show) or unknown:
            print(f"{g['game']} runtime stubs: {len(hits) - len(show)} more identified, {unknown} without addresses")
        if g["runtime"]["reported"] is None:
            print(f"{g['game']} runtime stubs: no boot evidence")
    if len(reports) == 1:
        g = reports[0]
        for r in [r for r in g["gaps"]["judge_fail"] if "ratio" in r][:3]:
            print(f"{g['game']} judge FAIL {r['addr']} ({r['failing']}/{r['total']} tests failed)")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("paths", nargs="*", type=Path, metavar="PATH")
    parser.add_argument("--game", action="extend", nargs="+", type=Path, default=[], metavar="PATH",
                        help="game folder or workspace; accepts multiple paths")
    parser.add_argument("--console", choices=CONSOLES, type=str.lower)
    parser.add_argument("--integrations", type=Path, help="location of the Integrations folder for --console")
    parser.add_argument("--json", action="store_true", help="print full JSON, including addresses and evidence")
    args = parser.parse_args(argv)
    paths = args.game + args.paths
    if bool(paths) == bool(args.console):
        parser.error("supply game/workspace paths or --console")
    if args.console:
        base = args.integrations or next((p / "Integrations" for p in (Path.cwd(), *ROOT.parents)
                                         if (p / "Integrations").is_dir()), None)
        folder = base / CONSOLES[args.console][1] if base else None
        if not folder or not folder.is_dir():
            parser.error("console directory unavailable; supply --integrations pointing to the Integrations folder")
        paths = sorted((p for p in folder.iterdir() if p.is_dir()), key=lambda p: p.name.casefold())
    reports, seen = [], set()
    try:
        for path in paths:
            path = path.resolve()
            ws = workspace_for(path)
            if ws is None:
                if args.console:
                    continue
                raise ValueError(f"no workspace with project.json and {CATALOG} under {path}")
            if ws not in seen:
                reports.append(game_report(path, ws))
                seen.add(ws)
    except (OSError, ValueError, StageError) as exc:
        parser.error(str(exc))
    if not reports:
        parser.error("no game workspaces with a catalog found")
    if args.json:
        print(json.dumps(reports, indent=2))
    else:
        render(reports)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
