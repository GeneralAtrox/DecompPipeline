"""Soft catalog seeds from a matching symbol file: functions Ghidra missed, added at the code symbols' addresses.

  python tools/bounded.py 1800 -- python tools/symbol_seeds.py <workspace>

Runs only in a workspace whose project.json "symbol_set" names disc/symbol_names.tsv, which the census writes for a set
that passed dc_programs.match against that very program (tools/AutoOnboard/onboard_dc_programs.apply_symbols): a set of
a different build (Crazy Taxi's t.sym against its 1ST_READ.BIN) is refused there and writes neither, so it adds nothing.
Without "symbol_set" this does nothing: the workspace's catalog stays byte-identical.

One Ghidra launch on the existing master project: tools/ghidra_tools/TcSymSeed.java (each symbol not yet a function's
entry gets one where Ghidra makes it cleanly; a seed inside another function's body, not code, a bad decode or one
catalog_overrides lists as data is skipped with its reason, never stopping the run), then the target's catalog fixups
and TcCatalog as `decomp.py catalog` runs them. A seed a fixup removes again counts as skipped ("removed by a catalog
fixup"). Writes disc/symbol_seeds.tsv beside symbol_names.tsv (every symbol the census had not found: added, or skipped
and why) and state/game_setup.json "symbol_seeds"; prints "N functions added from symbols, K skipped". Run again, it
finds the added ones already there and adds nothing. tools/game_setup.py ghidra runs it after setup, before the decode
check, so the check covers the added functions.

Stamps: TcSymSeed is not copied into the oracle scripts folder (as TcDecodeCheck, core/setup_phases) and nothing here
is in core/ or the target's files, so no oracle or judge stamp moves; only a workspace it changes gets a new catalog,
whose hash every one of its harness stamps holds.

Nearest existing: project.json catalog_overrides "entry" (TcOverride) - a hand-checked start: it stops the whole setup
at the first address Ghidra cannot make a function of (NFL 2K's 8c0e9140, a real leaf inside another body); TcSeed
finds starts from pointers and gaps, not from names, and is an oracle script (an edit moves every Dreamcast stamp).
"""
import json
import os
import pathlib
import sys
import time

TOOL = pathlib.Path(__file__).resolve().parents[1]
TOOLS_SCRIPTS = TOOL / "tools" / "ghidra_tools"
NAMES, OUT = "symbol_names.tsv", "symbol_seeds.tsv"


def wanted(ws):
    """The names file of a workspace whose project.json carries a matching set's "symbol_set", else None."""
    ws = pathlib.Path(ws)
    try:
        cfg = json.loads((ws / "project.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    sym = cfg.get("symbol_set") or {}
    names = ws / (sym.get("names") or f"disc/{NAMES}")
    return names if sym and names.is_file() else None


def _addrs(catalog):
    return {f["addr"].lower() for f in json.loads(pathlib.Path(catalog).read_text(encoding="utf-8"))["functions"]}


def run(ws):
    """Seed, re-catalog, report. Returns (added, skipped) or None when the workspace has no matching set."""
    ws = pathlib.Path(ws).resolve()
    names = wanted(ws)
    if names is None:
        return None
    os.environ["DECOMP_PROJECT"] = str(ws)
    sys.path.insert(0, str(TOOL))
    from core import ghidra, ghidra_server, paths  # noqa: E402  (the workspace is chosen by DECOMP_PROJECT at import)
    cfg = paths.config()
    assert "\t" not in str(names) and paths.CATALOG.is_file(), f"{ws}: no catalog to add symbol seeds to"
    before, t = _addrs(paths.CATALOG), time.perf_counter()
    out = names.parent / OUT
    ghidra_server.stop_all()
    fix = ghidra.fixups(cfg)  # writes state/catalog_overrides.txt, which TcSymSeed honours too
    ghidra._headless(cfg, [
        "-process", cfg["binary_path"].name, "-scriptPath", f"{paths.sync_scripts()};{TOOLS_SCRIPTS}",
        "-postScript", "TcSymSeed.java", str(names), str(out), str(paths.STATE / "catalog_overrides.txt"),
        *fix, "-postScript", "TcCatalog.java", str(paths.CATALOG), str(paths.CODE_RANGES), str(paths.FUNCTION_BODIES),
    ], "ghidra_symbol_seeds.log", timeout=ghidra.whole_timeout(cfg))
    after = _addrs(paths.CATALOG)
    rows = [ln.split("\t") for ln in out.read_text(encoding="utf-8").splitlines() if ln.strip()]
    for r in rows:  # a seed a fixup took away again (TcPrune: its code runs into a non-instruction; TcJumpIn ...)
        if r[2] == "added" and r[0].lower() not in after:
            r[2:] = ["skipped", "removed by a catalog fixup (state/*_functions.tsv)"]
    out.write_text("".join("\t".join(r) + "\n" for r in rows), encoding="utf-8", newline="\n")
    added = sum(r[2] == "added" for r in rows)
    skipped = len(rows) - added
    assert added <= len(after - before), (added, len(after - before))
    sys.path.insert(0, str(TOOL / "tools"))
    import game_setup
    game_setup.timing(ws, "symbol_seeds", time.perf_counter() - t, added=added, skipped=skipped,
                      functions_before=len(before), functions_after=len(after), file=f"{names.parent.name}/{OUT}")
    print(f"{added} functions added from symbols, {skipped} skipped ({names.parent.name}/{OUT}); "
          f"catalog {len(before):,} -> {len(after):,} functions")
    return added, skipped


def main(argv):
    if len(argv) != 2:
        print(__doc__)
        return 2
    got = run(argv[1])
    if got is None:
        print("no matching symbol set (project.json symbol_set): nothing to seed")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
