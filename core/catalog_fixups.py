"""The catalog fixup scripts every census run puts before TcCatalog (core/ghidra.setup, catalog, seed), and the
census's built-in body check (TcBodyCheck: state/outside_transfers.tsv).

Nearest existing: core/ghidra - held this list; it is over its size allowance, and the list grew by three scripts.
"""
BODY_CHECK = "outside_transfers.tsv"
SETTLED = "census_rounds.tsv"  # TcCensus: the fixups run to a fixed point, and what each round of them changed
ROUNDS = 24  # the bound on those rounds; reaching it is a fault (require_settled), never a census


def _fixups(cfg):
    """TcOverride: hand-checked corrections from project.json "catalog_overrides" ({"data"|"not_entry"|"entry":
    [addr, ...], "entry_tables": [{"addr", "count"}]}, written to state/catalog_overrides.txt). TcPools: literal
    pools decoded as functions are removed and the real code after them gets its own function
    (state/pool_functions.tsv). TcDead: never-decoded dead functions (undefined bytes at a clean function boundary
    that nothing refers to, decoding to a prologue, a balanced frame or a leaf) are disassembled and made functions
    (state/dead_functions.tsv). TcRuns: unreferenced runs of hand-written code in the game range with no such signal
    (whole spans between two functions that decode as routines ending in rts, plus their tail-jump stubs) become
    functions (state/run_functions.tsv). TcOrphans:
    functions for instructions in no function that are referenced from outside or start a prologue
    (state/orphan_functions.tsv). TcJumpIn: a function reached only by `jmp` from one function whose frame it pops
    (a jump-in continuation) joins that function (state/jumpin_functions.tsv). TcPrune: functions whose code runs into non-instructions, and literal-pool words that
    decode as code, are data seeded as code, removed (state/pruned_functions.tsv lists them).
    TcSwitch: switch cases (and the slots of a jump into an unrolled sled) Ghidra left outside their function become
    part of it (state/switch_tables.tsv lists every table dispatch found). TcCont: the code a callee returns into after the function set PR to it before a tail jump
    (a PR continuation) is decoded, and its part in no function joins the function's body (state/pr_continuations.tsv
    lists every PR redirect). With target.json "catalog_entry_fixups" (the SH-4): TcEntries, after TcOrphans: a call
    target inside a function becomes an entry, a constant `jsr`/`jmp @rN` target the earlier scripts left open gets its
    reference and its function, and an epilogue fragment only jumps or data words refer to joins the function running
    into it (state/entry_fixes.tsv); TcSled, after TcSwitch: the slots of an unbounded `shll2; braf` sled and their
    cases join the function (state/branch_sleds.tsv); TcBodyCheck, last: the census's own check, every transfer out of
    a body that lands on no function entry, counted by kind (state/outside_transfers.tsv, body_check()).
    All run on the master before every TcCatalog, so slot copies refresh after them.
    With target.json "catalog_settle" (the SH-4) the list runs through TcCensus instead: the whole list, in this
    order, round after round until a round changes nothing (state/census_rounds.tsv; settled(), require_settled()),
    with TcSeed first in each round for a project with "seed_functions": what it finds after the fixups is theirs too."""
    from . import paths  # here: body_check() is read by tools that have no project (onboard's census verdict)
    entries = cfg.get("catalog_entry_fixups")
    over = paths.STATE / "catalog_overrides.txt"
    paths.STATE.mkdir(parents=True, exist_ok=True)
    rules = paths.PROJECT.get("catalog_overrides") or {}
    runs = in_runs(paths.STATE)
    over.write_text("".join(f"{'not_entry' if kind == 'entry' and runs(a) else kind} {paths.norm_addr(a)}\n"
                            for kind, addrs in rules.items() if kind in ("data", "not_entry", "entry") for a in addrs)
                    + "".join(f"table {paths.norm_addr(t['addr'])} {int(t['count'])}\n"
                              for t in rules.get("entry_tables") or []), encoding="utf-8")
    games = ",".join(f"{lo:x}-{hi:x}" for lo, hi in paths.game_ranges(paths.config()))
    st = paths.STATE
    # kind, output, script, arguments. "log": the output lists what that run changed; "report": what stands (TcCensus)
    seed = [("-", "-", "TcSeed.java", [])] if cfg.get("seed_functions") and cfg.get("catalog_settle") else []
    chain = [*seed, ("-", "-", "TcOverride.java", [str(over)]),
             ("log", st / "pool_functions.tsv", "TcPools.java", ["fix", str(st / "pool_functions.tsv"), str(over)]),
             ("log", st / "dead_functions.tsv", "TcDead.java", [str(st / "dead_functions.tsv"), str(over)]),
             ("log", st / "run_functions.tsv", "TcRuns.java", [str(st / "run_functions.tsv"), str(over), games]),
             ("log", st / "orphan_functions.tsv", "TcOrphans.java", [str(st / "orphan_functions.tsv"), str(over)]),
             *([("log", st / "entry_fixes.tsv", "TcEntries.java", [str(st / "entry_fixes.tsv"), str(over)])] if entries else []),
             ("log", st / "jumpin_functions.tsv", "TcJumpIn.java", [str(st / "jumpin_functions.tsv"), games, str(over)]),
             ("log", st / "pruned_functions.tsv", "TcPrune.java", ["fix", str(st / "pruned_functions.tsv")]),
             ("report", st / "switch_tables.tsv", "TcSwitch.java", ["fix", str(st / "switch_tables.tsv")]),
             *([("report", st / "branch_sleds.tsv", "TcSled.java", [str(st / "branch_sleds.tsv"), str(over)])] if entries else []),
             ("report", st / "pr_continuations.tsv", "TcCont.java", [str(st / "pr_continuations.tsv"), games])]
    check = ["-postScript", "TcBodyCheck.java", str(st / BODY_CHECK)] if entries else []
    (st / SETTLED).unlink(missing_ok=True)  # never an earlier run's verdict
    if not cfg.get("catalog_settle"):
        return [x for _, _, script, args in chain for x in ("-postScript", script, *args)] + check
    listed = st / "census_fixups.txt"
    listed.write_text("".join("\t".join([kind, str(out), script, *args]) + "\n" for kind, out, script, args in chain),
                      encoding="utf-8", newline="\n")
    return ["-postScript", "TcCensus.java", str(listed), str(st / SETTLED), str(ROUNDS)] + check


def in_runs(state):
    """A test of an address: inside a run the last census's TcSled recorded in the offset form (branch_sleds.tsv rows
    ending in 2: a braf into a run with an entry at every 2-byte step, Dynamite Cop 8c0aef20). An "entry" override
    there is the old translation's mistake (it called into the run, and the boot made the address an entry: 8c0aef2c),
    so it is passed on as "not_entry" and the run joins its function's body."""
    f = state / "branch_sleds.tsv"
    runs = []
    for ln in f.read_text(encoding="utf-8").splitlines() if f.is_file() else ():
        p = ln.split("\t")
        if len(p) >= 6 and p[5] == "2":
            runs.append((int(p[2], 16), int(p[2], 16) + 2 * int(p[3]) + 2))
    return lambda a: any(lo <= int(str(a), 16) < hi for lo, hi in runs)


def fixups(cfg):
    """The catalog fixup scripts (_fixups) for targets that use them (target.json "catalog_fixups", default on: the
    SH-4 literal-pool, dead-code and switch repairs; the PowerPC target has none)."""
    return _fixups(cfg) if cfg.get("catalog_fixups", True) else []


def body_check(state):
    """TcBodyCheck's first line in the state folder as {"functions": n, "faults": n, kind: count, ...}, or None when
    the census has not written it (a target without "catalog_entry_fixups", or a catalog from before the check)."""
    f = state / BODY_CHECK
    if not f.exists():
        return None
    head = f.read_text(encoding="utf-8").splitlines()[0].split()
    out = {"functions": int(head[2]), "faults": int(head[4])}
    out.update((k, int(v)) for k, v in (x.split("=") for x in head[5:]))
    return out


def settled(state):
    """TcCensus's verdict in the state folder as {"settled": bool, "rounds": n, "line": its first line}, or None when
    the census has not written one (a target without "catalog_settle", or a catalog from before it)."""
    f = state / SETTLED
    if not f.exists():
        return None
    line = f.read_text(encoding="utf-8").splitlines()[0].lstrip("# ")
    return {"settled": line.startswith("census settled in "), "rounds": int(line.split(" rounds")[0].split()[-1]), "line": line}


def require_settled(cfg):
    """After a census run (core/ghidra setup, catalog, seed): an error unless the fixups reached their fixed point. A
    census that did not would give another function list on its next run, so nothing may be built on its catalog."""
    if not (cfg.get("catalog_settle") and cfg.get("catalog_fixups", True)):
        return
    from . import paths
    got = settled(paths.STATE)
    if got is None or not got["settled"]:
        raise RuntimeError("the census did not settle: " + (got["line"] if got else f"TcCensus wrote no {SETTLED}")
                           + f" (read {paths.STATE / SETTLED} and state/logs/ghidra_setup.log)")
