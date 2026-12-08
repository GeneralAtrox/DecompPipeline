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
import sys
import threading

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


class Disc(S.Built):
    tools = ("targets/dreamcast_sh4/tools/gdrom.py", "tools/game_setup.py")

    def calls(self, ctx):
        return ["find the .gdi/.cue in the project root", "tools/game_setup.detect", "gdrom.py info + list",
                "gdrom.py scan -> .work/onboard/disc_scan.tsv"]

    def run(self, ctx):
        image = S.find_image(ctx, S.CONSOLES["dreamcast"][2])
        S.import_tools(ctx, "dreamcast_sh4")
        import game_setup
        import gdrom
        try:
            target = game_setup.detect(image)
        except SystemExit as e:
            raise S.StageError(str(e), [f"a Dreamcast boot header in {image}"], "the right disc image")
        if target != "dreamcast_sh4":
            raise S.StageError(f"{image} is a {target} disc; this project is {ctx.console}", ["a Dreamcast disc"],
                             "the right disc image, or onboard it as its own console's project")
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
        rows = [ln.split("\t") for ln in tsv.read_text(encoding="utf-8").splitlines()[1:]]
        code = [r for r in rows if float(r[2]) >= gdrom.CODE_PER_KB or r[0] == ip["boot_file"]]
        boot = next((r for r in rows if r[0] == ip["boot_file"] or r[0].split("/")[-1] == ip["boot_file"]), None)
        if boot is None:
            raise S.StageError(f"{image}: the boot file {ip['boot_file']} that IP.BIN names is not on the disc",
                             [ip["boot_file"]], "a good dump of the disc")
        p1, p0 = int(boot[3]), int(boot[4])
        return {"numbers": {"title": ip["title"], "product": ip["product"], "version": ip["version"],
                            "boot file": ip["boot_file"], "files": len(files), "MB": round(sum(s for _, _, s in files)
                                                                                          / 2**20, 1),
                            "code files": len(code), "link": "P0 (seed_functions)" if p0 > 4 * max(p1, 1) else "P1"},
                "paths": {"image": str(image), "scan": str(tsv)},
                "message": f"{ip['title']} ({ip['product']} {ip['version']}), {len(code)} file(s) look like SH-4 code",
                "next": [f"Look at the code files in {tsv.name} other than the boot file: an overlay of the game's "
                         "own needs a workspace of its own (docs/NEW_GAME.md step 1)"] if len(code) > 1 else []}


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
        ws, reused, side = S.ws_of(ctx), [], None
        if (ws / "project.json").exists():
            have = json.loads((ws / "project.json").read_text(encoding="utf-8")).get("binary_sha256")
            if have != want_sha:
                raise S.StageError(f"{ws / 'project.json'} is of another boot file ({have}, the disc's is {want_sha})",
                                 [f"a workspace of this disc at {ws}"], f"move {ws} away, then run again")
            reused.append("workspace")
        elif (ws / "disc").exists():
            raise S.StageError(f"{ws / 'disc'} exists without project.json: an earlier extract stopped part way",
                             [f"{ws / 'disc'} removed"], f"delete {ws / 'disc'} (it holds only that extract), then run "
                             "again")
        else:
            # setup --no-ghidra never reads game-data, so a fresh extract may run in a thread beside it (measured on
            # MAGNUS, Toy Commander: 0.35 s a game, same outputs). DP_EXTRACT_OVERLAP=0 = the order without it.
            data0 = ctx.project / "game-data"
            if (os.environ.get("DP_EXTRACT_OVERLAP", "1") != "0" and not data0.exists()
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
        if total > S.ASSET_LIMIT:
            raise S.StageError(f"the disc's files are {total / 2**30:.1f} GB, over the 5 GB output limit",
                             ["a smaller extraction"], "the user decides what to extract (CLAUDE.md, 5 GB rule)")
        data = ctx.project / "game-data"
        have = sum(1 for q in data.rglob("*") if q.is_file()) if data.exists() and not side else 0
        if not side and data.exists() and have == len(files):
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
        ws = S.ws_of(ctx)
        cfg = json.loads((ws / "project.json").read_text(encoding="utf-8"))
        gpr = S.ghidra_project(ws, cfg)
        gdir = gpr.parent.parent
        cat_f, timing_f = ws / "state" / "catalog.json", ws / "state" / "game_setup.json"
        timing = json.loads(timing_f.read_text(encoding="utf-8")) if timing_f.exists() else {}
        if gpr.exists() and not cat_f.exists():
            raise S.StageError(f"{gpr} exists without state/catalog.json: an earlier Ghidra setup stopped part way",
                             [f"{gdir / 'ghidra'} rebuilt"], f"py -3.12 decomp.py --project {ws} setup --force (under "
                             "tools/jobreg.py and tools/bounded.py), then run again")
        if not (cat_f.exists() and timing.get("decode_check", {}).get("passes")):
            rc, tail = S.run_tool(ctx, "census", ["tools/game_setup.py", "ghidra" if not gpr.exists() else "check", ws],
                                5400, why=f"onboard census of {ctx.name}: Ghidra catalog and decode check",
                                produces=cat_f)
            timing = json.loads(timing_f.read_text(encoding="utf-8")) if timing_f.exists() else {}
            if rc or not cat_f.exists():
                raise S.StageError(f"game_setup.py exited {rc}: {' | '.join(tail[-3:])}",
                                 ["a Ghidra catalog with a passing decode check"],
                                 f"read {S.log_path(ctx, 'census')} and {ws / 'state'}")
        sys.path.insert(0, str(ctx.tool))
        from core import scope
        funcs = json.loads(cat_f.read_text(encoding="utf-8"))["functions"]
        ranges, extras = scope.game_ranges(cfg), set(scope.listed(cfg, ws))
        game = [f for f in funcs if any(lo <= int(f["addr"], 16) < hi for lo, hi in ranges)]
        bands = {"<64 B": 0, "64-511 B": 0, "512-4095 B": 0, ">=4 KB": 0}
        for f in game:
            b = f.get("bytes", 0)
            bands["<64 B" if b < 64 else "64-511 B" if b < 512 else "512-4095 B" if b < 4096 else ">=4 KB"] += 1
        dc = timing.get("decode_check", {})
        return {"numbers": {"functions": len(funcs), "found by": "analysis only (a floor, see message)",
                            "game range": len(game),
                            "outside (library)": len(funcs) - len(game) - len(extras & {f['addr'] for f in funcs}),
                            "extra_functions": len(extras), "hw_refs": sum(1 for f in game if f.get("hw_refs")),
                            "sys_ops": sum(1 for f in game if f.get("sys_ops")), **bands,
                            "decode check": "passes" if dc.get("passes") else "FAILS",
                            "ghidra s": timing.get("ghidra_setup", {}).get("seconds")},
                "paths": {"catalog": str(cat_f), "decode_check": str(ws / "state" / "decode_check.tsv")},
                "message": f"{denominator(len(funcs))}; {len(game)} in the game range (game_end {cfg.get('game_end')})",
                "next": ["Narrow game_end to where the SDK starts (docs/NEW_GAME.md step 3: tools/sdk_fid.py, "
                         "tools/sdk_classify.py) and pick the references and broken control (step 2)", ENTRY_TABLES_NEXT]}


def tx_count(txd):
    """dp_judge --sp-input --out DIR writes DIR/translated_sp/<game>/ADDR.c (port/tools/tx_port.py reads it there)"""
    return sum(1 for _ in txd.glob("translated_sp/*/*.c")) if txd.is_dir() else 0


def tx_key(ctx, gj, txd):
    """'boot inputs SHA16 (N files)': what boot's build reads that jobreg's key cannot see (build.py --game DIR is no
    --ws): game.json (game_config.load) and the judged C, the PASS rows of results_translated_sp_*.json and the
    translated_sp/*/*.c they name (tx_port.py). One stat a file (harness_link.tree_sig, the judge's own mirror check).
    The count alone reused the old exe and port.log after a re-judge that changed C but not the count (2026-11-29).
    A stat, not a content hash: build/onboard holds the newest build, so a reverted file must build again too."""
    sys.path.insert(0, str(ctx.tool / "targets" / "dreamcast_sh4" / "translator" / "tools"))
    from harness_link import tree_sig
    import hashlib
    sig = [(p.name, p.stat().st_size, p.stat().st_mtime_ns) for p in [gj, *sorted(txd.glob("results_translated_sp_*"))]]
    sig += tree_sig(txd / "translated_sp") if (txd / "translated_sp").is_dir() else []
    return f"boot inputs {hashlib.sha256(repr(sig).encode()).hexdigest()[:16]} ({len(sig)} files)"
