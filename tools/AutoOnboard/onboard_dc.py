"""The Dreamcast adapters of tools/AutoOnboard/autoonboard.py's stages (onboard_stages.STAGES): disc, extract and census, each calling
the existing tools (project, machine, boot and register are in onboard_dc_boot.py) (tools/game_setup.py, targets/dreamcast_sh4/tools/gdrom.py, decomp.py setup through game_setup).

Nearest existing: tools/game_setup.py - the Dreamcast setup steps themselves, which these call; it keeps no verdicts,
stops a re-run on its own folders and does not extract the disc's other files. One file per console keeps each under
the 400-line cap as the other consoles' adapters arrive.
"""
import contextlib
import io
import json
import os
import pathlib
import shutil
import subprocess
import sys
import threading

import onboard_dc_programs as P
import onboard_stages as S

# The proven oracle switches a new Dreamcast workspace starts with (docs/PERFORMANCE_CHECKLIST.md, TcCtxCap and the
# tail and small memos; commit 4ba46588 for the step memo: harness bytes, runs and steps equal on the 60-function
# sample; the decode memo, TcDecode: vectors, expected and summaries byte-equal, runs and steps equal and judge verdicts
# equal on 26 Toy Commander functions, 2026-12-01, docs/PERFORMANCE_CHECKLIST.md). Written into the game's own project.json by Extract, right after game_setup made it and before any prepare,
# so they enter only that game's oracle stamps (target.json stamp_scopes) and judge stamp, once, while it has no
# harness or kept verdict to restamp. config.json keeps them off: there they would move every game's stamps. A
# workspace that already exists is left as it is.
SWITCHES = ("ghidra_ctx_cap", "oracle_step_memo", "oracle_tail_memo", "oracle_small_memo", "oracle_decode_memo",
            "serve_keep_decompiler")


def switches_on(ws, coverage=False):
    """Sets SWITCHES true in ws/project.json (plus skip_ghidra_c on coverage runs; existing keys kept); returns keys written."""
    pj = ws / "project.json"
    cfg = json.loads(pj.read_text(encoding="utf-8"))
    want = SWITCHES + (("skip_ghidra_c",) if coverage else ())
    new = [k for k in want if k not in cfg]
    if new:
        cfg.update(dict.fromkeys(new, True))
        pj.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8", newline="\n")
    return new


def _why_not(image, game_setup, gdrom):
    """None when image is a whole Dreamcast disc; else the reason in a few plain words."""
    try:
        missing = [p.name for _, _, p, _, _ in gdrom.tracks(image) if not p.is_file()]
    except (OSError, ValueError, SystemExit) as e:
        return f"unreadable ({e})"
    if missing:  # Lodoss (2026-12-04): the server got the .gdi alone, read as "no boot header"
        return f"the track file(s) it names are not beside it ({', '.join(missing)})"
    try:
        target = game_setup.detect(image)
    except SystemExit:
        return "no Dreamcast boot header"
    return None if target == "dreamcast_sh4" else f"a {target} disc"


def pick_image(ctx, game_setup, gdrom):
    """(image, [why each disc tried before it was passed over]): --disc or the root's one image when it is a whole Dreamcast disc,
    else the first whole one in the project's own subfolders (three levels, none starting with '.'); a StageError when none is."""
    try:
        first, err = [S.find_image(ctx, S.CONSOLES["dreamcast"][2])], None
    except S.StageError as e:
        first, err = [], e
    others = []
    for d, ds, fs in os.walk(ctx.project):
        depth = len(pathlib.Path(d).relative_to(ctx.project).parts)
        ds[:] = [x for x in ds if depth < 3 and not x.startswith(".") and x not in ("decomp", "port")]
        others += [pathlib.Path(d, f) for f in fs if f.lower().endswith((".gdi", ".cue"))]
    others.sort()
    passed = []
    for image in first + [p for p in others if p.resolve() not in [f.resolve() for f in first]]:
        why = _why_not(image, game_setup, gdrom)
        if why is None:
            return image, passed
        passed.append(f"{image.relative_to(ctx.project) if image.is_relative_to(ctx.project) else image}: {why}")
    if not passed:
        raise err
    raise S.StageError("No disc image in this game's folder has a Dreamcast boot header, so it cannot be onboarded: "
                       + "; ".join(passed) + ".", ["a whole Dreamcast disc image (the .gdi or .cue and every track it names)"],
                       "the disc image again, with all its track files beside it")


class Disc(S.Built):
    tools = ("targets/dreamcast_sh4/tools/gdrom.py", "tools/game_setup.py")

    def calls(self, ctx):
        return ["find the .gdi/.cue in the project root", "tools/game_setup.detect", "gdrom.py info + list",
                "gdrom.py scan -> .work/onboard/disc_scan.tsv"]

    def run(self, ctx):
        S.import_tools(ctx, "dreamcast_sh4")
        import game_setup
        import gdrom
        image, passed = pick_image(ctx, game_setup, gdrom)
        tsv = ctx.project / S.STATE_DIR / "disc_scan.tsv"
        try:
            disc = gdrom.Disc(str(image))
            ip, files = disc.ip(), disc.walk()
            ip = {k: v.split("\0")[0].strip() for k, v in ip.items()}  # IP.BIN fields: space or NUL padded
            with contextlib.redirect_stdout(io.StringIO()) as out:
                gdrom.scan(disc, tsv)
        except (OSError, ValueError, IndexError, SystemExit) as e:
            raise S.StageError(f"{image}: unreadable ({type(e).__name__}: {e})", [f"a complete image ({image.name} "
                             "and every track file it names)"], "the disc image again")
        S.log_path(ctx, "disc").write_text(out.getvalue(), encoding="utf-8")
        if gdrom.wince(ip):  # the boot file is Microsoft's kernel; the game is in PE programs (wince_pe.py)
            return wince_disc(ctx, image, ip, files, tsv, P.wince_survey(disc, ip, files))
        rows = [ln.split("\t") for ln in tsv.read_text(encoding="utf-8").splitlines()[1:]]
        code = [r for r in rows if float(r[2]) >= gdrom.CODE_PER_KB or r[0] == ip["boot_file"]]
        boot = next((r for r in rows if r[0] == ip["boot_file"] or r[0].split("/")[-1] == ip["boot_file"]), None)
        if boot is None:
            raise S.StageError(f"{image}: the boot file {ip['boot_file']} that IP.BIN names is not on the disc",
                             [ip["boot_file"]], "a good dump of the disc")
        p1, p0 = int(boot[3]), int(boot[4])
        plist = P.survey(disc, ip, rows, files)  # every code file: program, overlay, system, unplaced (dc_programs)
        P.save(ctx, {"programs": plist})
        kinds = {k: sum(1 for e in plist if e["kind"] == k) for k in ("program", "overlay", "system", "overlaps", "unplaced")}
        return {"numbers": {"title": ip["title"], "product": ip["product"], "version": ip["version"],
                            "boot file": ip["boot_file"], "files": len(files), "MB": round(sum(s for _, _, s in files)
                                                                                          / 2**20, 1),
                            "code files": len(code), "link": "P0 (seed_functions)" if p0 > 4 * max(p1, 1) else "P1",
                            **{f"other {k}s": v for k, v in kinds.items() if v}},
                "paths": {"image": str(image), "scan": str(tsv), "programs": str(ctx.project / S.STATE_DIR / "programs.json")},
                "message": (f"Used {image.name}, passing over " + "; ".join(passed) + ". " if passed else "")
                + f"{ip['title']} ({ip['product']} {ip['version']}), {len(code)} file(s) look like SH-4 code: the boot "
                f"file, {kinds['program']} other program(s) and {kinds['overlay']} overlay(s) with a load address (each gets "
                f"a workspace of its own at the census), {kinds['system']} Sega system program(s), "
                f"{kinds['overlaps'] + kinds['unplaced']} with no usable load address",
                "next": []}


def wince_disc(ctx, image, ip, files, tsv, plist):
    """The disc verdict of a Windows CE game: every game PE becomes a program (the main one the boot workspace), or a
    stop naming what the disc holds when none is."""
    P.save(ctx, {"programs": plist})
    main = next((e for e in plist if e["kind"] == "boot"), None)
    if main is None:
        raise S.StageError(f"{ip['title']}: {P.wince_sentence(ip, plist)}. This game stops here.",
                           ["a game program among the disc's PE files (targets/dreamcast_sh4/tools/wince_pe.py)"],
                           "read .work/onboard/programs.json: why each PE was taken as Microsoft's")
    game = [e for e in plist if e["kind"] in ("boot", "program")]
    ms = sum(1 for e in plist if e.get("pe") and e["kind"] == "system")
    return {"numbers": {"title": ip["title"], "product": ip["product"], "version": ip["version"],
                        "boot file": ip["boot_file"], "files": len(files), "MB": round(sum(s for _, _, s in files) / 2**20, 1),
                        "windows ce": True, "game PE files": len(game), "Microsoft PE files": ms,
                        "game functions (.pdata)": sum(e["pdata"] for e in game)},
            "paths": {"image": str(image), "scan": str(tsv), "programs": str(ctx.project / S.STATE_DIR / "programs.json")},
            "message": f"{ip['title']} ({ip['product']} {ip['version']}), a Windows CE game: {ip['boot_file']} is "
                       f"Microsoft's kernel; {len(game)} game program(s) ({', '.join(e['path'] for e in game[:8])}"
                       f"{', ...' if len(game) > 8 else ''}; main {main['path']}), each loaded from its PE headers into a "
                       f"workspace of its own at the census; {ms} Microsoft PE file(s) left out (programs.json says why)",
            "next": []}


class _SideExtract:
    """gdrom.py extract --all of the disc's files, started in a thread; join() gives (exit code, last lines) or raises
    what the call raised."""

    def __init__(self, ctx, image, data):
        self.out = self.err = None
        self.t = threading.Thread(target=self._go, args=(ctx, image, data))
        self.t.start()

    def _go(self, ctx, image, data):
        try:
            self.out = S.run_tool(ctx, "extract", ["targets/dreamcast_sh4/tools/gdrom.py", "extract", image, data,
                                                 "--all"], 1800)
        except BaseException as e:
            self.err = e

    def wait(self):
        self.t.join()

    def join(self):
        self.t.join()
        if self.err:
            raise self.err
        return self.out


class Extract(S.Built):
    tools = ("tools/game_setup.py", "targets/dreamcast_sh4/tools/gdrom.py", "tools/bounded.py")

    def calls(self, ctx):
        return ["tools/game_setup.py setup IMAGE <project>/decomp --no-ghidra --name NAME",
                "a new workspace's project.json: " + ", ".join(SWITCHES) + " true",
                "targets/dreamcast_sh4/tools/gdrom.py extract IMAGE <project>/game-data --all"]

    def run(self, ctx):
        image = pathlib.Path(ctx.verdicts["disc"]["paths"]["image"])
        S.import_tools(ctx, "dreamcast_sh4")
        import game_setup
        import gdrom
        disc = gdrom.Disc(str(image))
        boot, files = disc.ip()["boot_file"], disc.walk()
        lba, size = next((lba, s) for p, lba, s in files if p == boot or p.split("/")[-1] == boot)
        want_sha = game_setup.sha256(disc.read(lba, size))
        if gdrom.wince(disc.ip()):  # the workspace's binary is the main PE's loaded image (game_setup.dreamcast)
            want_sha = game_setup.sha256(__import__("wince_pe").load(P.wince_main(disc, files)[1])[0])
        ws, reused, side = S.ws_of(ctx), [], None
        if (ws / "project.json").exists():
            have = json.loads((ws / "project.json").read_text(encoding="utf-8")).get("binary_sha256")
            if have != want_sha:
                raise S.StageError(f"{ws / 'project.json'} is of another boot file ({have}, the disc's is {want_sha})",
                                 [f"a workspace of this disc at {ws}"], f"move {ws} away, then run again")
            reused.append("workspace")
        else:
            if (ws / "disc").exists():  # an extract cut off part way (a Spot take-back): it holds only that extract, seconds to redo
                shutil.rmtree(ws / "disc")
            # setup --no-ghidra never reads game-data, so a fresh extract may run in a thread beside it (measured on
            # MAGNUS, Toy Commander: 0.35 s a game, same outputs). DP_EXTRACT_OVERLAP=0 = the order without it.
            data0 = ctx.project / "game-data"
            if (os.environ.get("DP_EXTRACT_OVERLAP", "1") != "0" and not data0.exists() and not assets_skipped(ctx)
                    and sum(s for _, _, s in files) <= S.ASSET_LIMIT):
                side = _SideExtract(ctx, image, data0)
            try:
                rc, tail = S.run_tool(ctx, "extract", ["tools/game_setup.py", "setup", image, ws, "--no-ghidra",
                                                     "--name", ctx.name], 900)
            except BaseException:
                if side:
                    side.wait()
                raise
            if rc and side:
                side.wait()
            if rc:
                raise S.StageError(f"game_setup.py setup exited {rc}: {' | '.join(tail[-3:])}",
                                 ["a workspace from game_setup.py"], f"read {S.log_path(ctx, 'extract')}")
            switches_on(ws, coverage=bool(getattr(ctx, "coverage", False)))
        total = sum(s for _, _, s in files)
        data = ctx.project / "game-data"
        if assets_skipped(ctx):  # census, symbols, translate and gaps read the workspace only; the boot (left out) is the reader of game-data
            reused.append("no game-data (translator coverage: no boot reads it)")
        elif total > S.ASSET_LIMIT:
            raise S.StageError(f"the disc's files are {total / 2**30:.1f} GB, over the 5 GB output limit",
                             ["a smaller extraction"], "the user decides what to extract (CLAUDE.md, 5 GB rule)")
        have = sum(1 for q in data.rglob("*") if q.is_file()) if data.exists() and not side else 0
        if assets_skipped(ctx):
            pass
        elif not side and data.exists() and have == len(files):
            reused.append("game-data")
        elif not side and data.exists():
            raise S.StageError(f"{data} holds {have} of the disc's {len(files)} files: an earlier extract stopped "
                               "part way", [f"{data} removed"], f"delete {data} (disc data only), then run again")
        else:
            rc, tail = side.join() if side else S.run_tool(ctx, "extract", [
                "targets/dreamcast_sh4/tools/gdrom.py", "extract", image, data, "--all"], 1800)
            if rc:
                raise S.StageError(f"gdrom.py extract exited {rc}: {' | '.join(tail[-3:])}", ["the disc's files"],
                                 f"read {S.log_path(ctx, 'extract')}")
        cfg = json.loads((ws / "project.json").read_text(encoding="utf-8"))
        return {"numbers": {"boot bytes": size, "game_end": cfg.get("game_end"),
                            "seed_functions": bool(cfg.get("seed_functions")), "asset files": len(files),
                            "oracle switches on": [k for k in SWITCHES if cfg.get(k)],
                            "asset MB": round(total / 2**20, 1)},
                "paths": {"workspace": str(ws), "binary": str(ws / cfg["binary"]), "game-data": str(data)},
                "message": ("reused " + ", ".join(reused) if reused else "extracted")
                           + f"; boot file sha256 {want_sha[:12]}",
                "next": []}


def assets_skipped(ctx):
    """True for a translator coverage run (autoonboard --coverage): no boot follows, and nothing else reads the disc's files from
    game-data (0.5-5 GB a game unpacked for nothing in the 2026-12 batch). A later full run extracts them (game-data is then missing)."""
    return bool(getattr(ctx, "coverage", False))


# The one finished Dreamcast project, Toy Commander: what this census finds on its disc (laptop2, 2026-11-15) and what
# its finished catalog holds. Of the 146 it lacks, 24 were added by hand (project.json catalog_overrides: 8 entry, 13
# from the entry table at 8c0a5598; extra_functions: 3) and 122 by catalog rules added while the project ran (batch 2b
# 81, batch 12 TcRuns 37, batch 13 4), which a fresh run of those rules does not reproduce here. A floor, not the game.
# Measured on that disc (laptop2, 2026-11-15, onboarding phase 3): giving a scratch census the 24 hand entries finds 28 of
# the 146 (21 hand, 7 of the 122 rule-made); the rule-made ones follow from them only in small part. The automatic source
# that exists, tools/data_funcs.py (code addresses in the image's data tables), named 13 candidates, all real and all
# among the 146, but feeding them in found 15 of 146 with 1 false extra and lost 2 the plain census had: not wired in.
# The 8c0a5598-style table (305 entries) is not one data_funcs finds. So a new game should expect about this shortfall.
REFERENCE = {"game": "Toy Commander", "found": 4040, "finished": 4183, "by hand": 24, "by later rules": 122,
             "data tables": "15 of 146, 1 false extra"}
ENTRY_TABLES_NEXT = ("Entry tables are not scanned: run tools/data_funcs.py on the workspace and add the code addresses it "
                     "names to project.json catalog_overrides.entry (Toy Commander: 13 named, all real), and look for "
                     "tables of code pointers like Toy Commander's 8c0a5598 (catalog_overrides.entry_tables)")


def denominator(n):
    r = REFERENCE
    more = (r["finished"] - r["found"]) / r["found"] * 100
    return (f"found by analysis: {n} functions. Not the whole game: {r['game']}, the finished Dreamcast project, "
            f"needed {more:.1f}% more than analysis of its disc finds ({r['found']} -> {r['finished']}), added as they "
            f"were discovered: {r['by hand']} by hand (catalog_overrides, extra_functions), {r['by later rules']} by "
            "catalog rules written during that project. Expected shortfall for a new game: about the same, since entry "
            f"tables are not scanned (on {r['game']} the existing data-table scan found {r['data tables']})")


class Census(S.Built):
    tools = ("tools/game_setup.py", "decomp.py", "tools/jobreg.py", "tools/bounded.py", "core/scope.py")

    def calls(self, ctx):
        return ["tools/jobreg.py run -- tools/bounded.py 5400 -- tools/game_setup.py ghidra <project>/decomp "
                "(decomp.py setup: Ghidra import, analysis, catalog; then the decode check)",
                "read state/catalog.json, state/game_setup.json: counts"]

    def run(self, ctx):
        self.t0 = __import__("time").time()
        ws = S.ws_of(ctx)
        cfg = json.loads((ws / "project.json").read_text(encoding="utf-8"))
        gpr = S.ghidra_project(ws, cfg)
        cat_f, timing_f = ws / "state" / "catalog.json", ws / "state" / "game_setup.json"
        timing = json.loads(timing_f.read_text(encoding="utf-8")) if timing_f.exists() else {}
        # A Ghidra setup cut off part way (a Spot take-back, 2026-12-04) is rebuilt from the start: Ghidra's analysis keeps no
        # checkpoint, so the census time is redone (about 8 minutes on a small game); the extract and the disc are kept.
        cut = gpr.exists() and not cat_f.exists()
        # Run main_ws census FIRST so Dreamcast overlays can clone its analyzed Ghidra project (fast overlay census).
        if ctx.console == "dreamcast":
            P.ensure_survey(ctx)  # a project whose disc stage ran before the survey existed gets it here
            P.apply_boot_symbols(ctx, ctx.verdicts["disc"]["paths"]["image"], ws, cfg)
        if not (cat_f.exists() and timing.get("decode_check", {}).get("passes")):
            # A project whose decode check failed is rebuilt (the scripts that made it may have been fixed since): a
            # check alone reads the same listing and fails the same way. Only before any Raw C work exists.
            failed = timing.get("decode_check", {}).get("passes") is False and not any((ws / "harness").glob("*"))
            mode = "ghidra" if not gpr.exists() else "reghidra" if failed or cut else "check"
            rc, tail = S.run_tool(ctx, "census", ["tools/game_setup.py", mode, ws],
                                5400, why=f"onboard census of {ctx.name}: Ghidra catalog and decode check",
                                produces=cat_f)
            timing = json.loads(timing_f.read_text(encoding="utf-8")) if timing_f.exists() else {}
            if rc or not cat_f.exists():
                raise S.StageError(f"game_setup.py exited {rc}: {' | '.join(tail[-3:])}",
                                 ["a Ghidra catalog with a passing decode check"],
                                 f"read {S.log_path(ctx, 'census')} and {ws / 'state'}")
        if ctx.console == "dreamcast":
            plist, sym = P.census_all(ctx, ctx.verdicts["disc"]["paths"]["image"], ws, cfg, self.t0,
                                      max(600, (getattr(ctx, "seconds", None) or 2900) - 300))
            P.save(ctx, {"programs": plist, "symbols": sym})
        else:
            plist, sym = [], []
        progs, warn, pn = P.summary(plist) if plist else ("", [], {})
        sys.path.insert(0, str(ctx.tool))
        from core import catalog_fixups, scope
        funcs = json.loads(cat_f.read_text(encoding="utf-8"))["functions"]
        ranges, extras = scope.game_ranges(cfg), set(scope.listed(cfg, ws))
        game = [f for f in funcs if any(lo <= int(f["addr"], 16) < hi for lo, hi in ranges)]
        bands = {"<64 B": 0, "64-511 B": 0, "512-4095 B": 0, ">=4 KB": 0}
        for f in game:
            b = f.get("bytes", 0)
            bands["<64 B" if b < 64 else "64-511 B" if b < 512 else "512-4095 B" if b < 4096 else ">=4 KB"] += 1
        dc = timing.get("decode_check", {})
        bc = catalog_fixups.body_check(ws / "state")  # TcBodyCheck: transfers out of a body to no function entry
        st = catalog_fixups.settled(ws / "state")  # TcCensus: the fixups ran until a round changed nothing
        if st is not None and not st["settled"]:
            raise S.StageError(st["line"], ["a census whose last round of fixups changes nothing"],
                               f"read {ws / 'state' / catalog_fixups.SETTLED}: it names the scripts that still changed the program")
        return {"numbers": {"functions": len(funcs), "found by": "analysis only (a floor, see message)",
                            "game range": len(game),
                            "outside (library)": len(funcs) - len(game) - len(extras & {f['addr'] for f in funcs}),
                            "extra_functions": len(extras), "hw_refs": sum(1 for f in game if f.get("hw_refs")),
                            "sys_ops": sum(1 for f in game if f.get("sys_ops")), **bands,
                            "decode check": "passes" if dc.get("passes") else "FAILS",
                            "out-of-body faults": "not checked" if bc is None else bc["faults"],
                            "census settled": "not checked" if st is None else f"in {st['rounds']} rounds",
                            "ghidra s": timing.get("ghidra_setup", {}).get("seconds"), **pn,
                            "other programs' functions": sum(e.get("functions", 0) for e in plist if e["kind"] != "boot"),
                            "symbol sets": "; ".join(m["sentence"] for m in sym) or "none"},
                "paths": {"catalog": str(cat_f), "decode_check": str(ws / "state" / "decode_check.tsv")},
                "message": (f"{warn}. " if warn else "") + f"{progs}. Boot file: {denominator(len(funcs))}; {len(game)} in "
                           f"the game range (game_end {cfg.get('game_end')}); other programs: " + ("; ".join(
                               f"{e['path']} at {e['base']}: {e['functions']} functions, decode check {e['decode']} ({e['workspace']})"
                               for e in plist if e.get("scanned") and e["kind"] != "boot") or "none"),
                "next": ["Narrow game_end to where the SDK starts (docs/NEW_GAME.md step 3: tools/sdk_fid.py, "
                         "tools/sdk_classify.py) and pick the references and broken control (step 2)", ENTRY_TABLES_NEXT]}


def tx_count(txd):
    """dp_judge --sp-input --out DIR writes DIR/translated_sp/<game>/ADDR.c (port/tools/tx_port.py reads it there)"""
    return sum(1 for _ in txd.glob("translated_sp/*/*.c")) if txd.is_dir() else 0


def tx_key(ctx, gj, txd):
    """'boot inputs SHA16 (N files)': what boot's build reads that jobreg's key cannot see (build.py --game DIR is no
    --ws): game.json (game_config.load), the registry (readable/names/*.json: the library names choose kit modules) and the judged C, the PASS rows of results_translated_sp_*.json and the
    translated_sp/*/*.c they name (tx_port.py). One stat a file (harness_link.tree_sig, the judge's own mirror check).
    The count alone reused the old exe and port.log after a re-judge that changed C but not the count (2026-11-29).
    A stat, not a content hash: build/onboard holds the newest build, so a reverted file must build again too."""
    sys.path.insert(0, str(ctx.tool / "targets" / "dreamcast_sh4" / "translator" / "tools"))
    from harness_link import tree_sig
    import hashlib
    names = sorted((S.ws_of(ctx) / "readable" / "names").glob("*.json"))  # the registry: kit modules replace what it names
    sig = [(p.name, p.stat().st_size, p.stat().st_mtime_ns) for p in [gj, *sorted(txd.glob("results_translated_sp_*")), *names]]
    sig += tree_sig(txd / "translated_sp") if (txd / "translated_sp").is_dir() else []
    return f"boot inputs {hashlib.sha256(repr(sig).encode()).hexdigest()[:16]} ({len(sig)} files)"


def ghidra_lang(tool):
    """The SH-4 tcfix language (targets/dreamcast_sh4/ghidra_lang/install_lang.py) in this machine's Ghidra, installed when its .sla
    is missing: (note or None, what is missing or None). The machine stage's own check, so a machine set up by machine_setup.py needs no
    hand step (AWS, 2026-12-03: census stopped on "Unsupported language: SuperH4:LE:32:tcfix")."""
    cfg = S.config_local(tool)
    home, lang = cfg.get("ghidra_home"), "Ghidra/Processors/SuperH4/data/languages/SuperH4_tc_le.sla"
    if not home or not (pathlib.Path(home) / lang).parent.is_dir() or (pathlib.Path(home) / lang).is_file():
        return None, None
    inst = pathlib.Path(tool) / "targets" / "dreamcast_sh4" / "ghidra_lang" / "install_lang.py"
    env = dict(os.environ, **({"JAVA_HOME": cfg["java_home"]} if cfg.get("java_home") else {}))
    try:
        r = subprocess.run([sys.executable, str(inst), home], capture_output=True, text=True, errors="replace", timeout=900, env=env)
        ok = r.returncode == 0 and (pathlib.Path(home) / lang).is_file()
    except (OSError, subprocess.TimeoutExpired):
        ok = False
    return ("installed the SH-4 tcfix language into Ghidra", None) if ok else (None, f"py -3.12 {inst} {home}")
