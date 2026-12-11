"""Every SH-4 program on a Dreamcast disc, not only the boot file: the disc stage's survey (which code files are programs,
where each loads, which are Sega's own), a workspace of its own for each program of the game, its census through the
same tool as the boot file's, symbol files tested before they are used, and the plain counts the census verdict and
GAPS.md show ("N code files found, M scanned, K bytes of code not scanned").

One workspace per program, beside the boot file's: <project>/decomp-<NAME> (NAME the disc path, "/" as "_", no
extension). A program loaded at 0x8c010000 (or its P0 mirror 0x0c010000, as NFL 2K's MAIN.BIN, which replaces the
loader that 1ST_READ.BIN is) is that workspace's binary as it stands; an overlay loaded elsewhere sits in a combined image
after the boot file (targets/dreamcast_sh4/tools/overlay_image.py's layout: the gap is uninitialised RAM, game_ranges is
the overlay alone, so the boot file's code is there only for its callees and globals). The judge, harness and
translator take each as any workspace: one binary at 0x8c010000, its functions decoded from its own bytes. Two programs
at the same address (the loader and MAIN.BIN, two overlays sharing a slot) never meet in one image, so each function is
seen once, with its own bytes; a port joining them later prefixes each workspace's names (port/tools/gen_overlays.py).

Symbol files: any file in <project>/symbols/ and any .MAP or .SYM on the disc, read by dc_programs.read_symbols (GNU ld
maps, ".sym" lists). Each is tested against the boot file and every placed program (dc_programs.match); one that
matches gives that workspace <ws>/disc/symbol_names.tsv (address, name) for naming later and the count of its symbols the census found as functions
(not catalog seeds: see apply_symbols); one that matches nothing is refused with the test's sentence.

Nearest existing: onboard_dc.py - the disc and census stages for the boot file alone (they call this); tools/game_setup.py
setup takes only the boot file IP.BIN names, and its Saturn --file route builds an image but has no Dreamcast path and
finds no load address.
"""
import concurrent.futures
import json
import os
import pathlib
import re
import threading
import time

import onboard_stages as S

KINDS_SCANNED = ("program", "overlay")
SYM_SUFFIXES = (".MAP", ".SYM")


def _dc():
    import dc_programs
    return dc_programs


def survey(disc, ip, rows, files):
    """[entry] for each code-like row of gdrom scan (rows: [path, size, score, p1, p0]) and the boot file: path, size,
    kind (boot | dc_programs.classify's), base, form, z, hits, why, system."""
    D, boot = _dc(), ip["boot_file"]
    where = {p: (lba, s) for p, lba, s in files}
    is_boot = lambda p: p == boot or p.split("/")[-1] == boot
    boot_len = next((int(r[1]) for r in rows if is_boot(r[0])), 0)
    out = D.packed_survey(disc, files, boot_len)  # PRS files holding code, decompressed
    done = {e["path"] for e in out}
    for r in rows:
        path, size, score = r[0], int(r[1]), float(r[2])
        if path in done:
            continue
        if is_boot(path):
            out.append({"path": path, "size": size, "kind": "boot", "base": f"{D.LOAD:08x}",
                        "form": "P0" if int(r[4]) > 4 * max(int(r[3]), 1) else "P1"})
            continue
        if score < __import__("gdrom").CODE_PER_KB or path not in where:
            continue
        c = D.classify(disc.read(*where[path]), boot_len)
        out.append({"path": path, "size": size, "kind": c["kind"], "base": f"{c['base']:08x}" if c["base"] else None,
                    "form": c["form"], "z": c["z"], "hits": c["hits"], "why": c["why"], "system": c["system"]})
    return out


def _pe():
    import wince_pe
    return wince_pe


def wince_survey(disc, ip, files):
    """A Windows CE game's programs.json entries (targets/dreamcast_sh4/tools/wince_pe.py): the kernel image the disc
    boots (system), every SH-4 PE on the disc, game ("program") or Microsoft's ("system", with the header evidence), and
    the game's main program (wince_pe.main_program) as the "boot" entry, whose workspace is <project>/decomp. Every PE
    loads at 0x8c010000 in a workspace of its own (an EXE at its image base through ce_user_window)."""
    W = _pe()
    plist = [{"path": p, "size": s, "kind": "system", "base": None, "form": "",
              "why": "the Windows CE kernel image the disc boots", "system": "Microsoft's Windows CE kernel"}
             for p, _, s in files if p.split("/")[-1] == ip["boot_file"]]
    found = W.survey(disc, files)
    main = W.main_program(found)
    for e in found:
        plist.append({"path": e["path"], "size": e["size"], "kind": "boot" if e is main else e["kind"],
                      "base": f"{W.RAM_LOAD:08x}" if e["kind"] == "program" else None, "form": "P1", "pe": True,
                      "pdata": e["functions"], "image_base": e["image_base"], "dll": e["dll"], "imports": e["imports"],
                      "why": e["why"], "system": e["why"] or None,
                      "evidence": "PE headers (wince_pe.py): image base " + e["image_base"]
                                  + (", rebased by its .reloc" if e["relocs"] else ", kept at its image base")})
    return plist


def wince_main(disc, files):
    """(disc path, wince_pe.PE) of the game's main program, or (None, None)."""
    W = _pe()
    main = W.main_program(W.survey(disc, files))
    if not main:
        return None, None
    lba, size = next((lba, s) for p, lba, s in files if p == main["path"])
    return main["path"], W.PE(disc.read(lba, size), main["path"])


def wince_sentence(ip, plist):
    """The stop sentence for a Windows CE disc with no game program the loader can take: what the disc holds."""
    ms = [e for e in plist if e.get("pe") and e["kind"] == "system"]
    groups = {}
    for e in ms:
        groups.setdefault(e["why"].split(" (")[0], []).append(e["path"])
    return (f"Windows CE game ({ip['boot_file']} is Microsoft's kernel), but none of its {len(ms)} SH-4 PE file(s) is "
            "a game program: " + "; ".join(f"{len(v)} {k}: {', '.join(v[:4])}" for k, v in groups.items()))


def ws_name(path):
    return "decomp-" + re.sub(r"[^A-Za-z0-9_-]", "_", path.rsplit(".", 1)[0].replace("/", "_"))


def programs(ctx):
    return json.loads((ctx.project / S.STATE_DIR / "programs.json").read_text(encoding="utf-8"))


def ensure_survey(ctx):
    """programs.json from the disc stage's disc_scan.tsv when it is missing (a disc stage older than the survey)."""
    if (ctx.project / S.STATE_DIR / "programs.json").is_file():
        return
    S.import_tools(ctx, "dreamcast_sh4")
    import gdrom
    disc = gdrom.Disc(str(ctx.verdicts["disc"]["paths"]["image"]))
    tsv = ctx.project / S.STATE_DIR / "disc_scan.tsv"
    rows = [ln.split(chr(9)) for ln in tsv.read_text(encoding="utf-8").splitlines()[1:]]
    save(ctx, {"programs": survey(disc, disc.ip(), rows, disc.walk())})


def save(ctx, got):
    (ctx.project / S.STATE_DIR / "programs.json").write_text(json.dumps(got, indent=1) + "\n", encoding="utf-8",
                                                           newline="\n")


# ----------------------------------------------------------------------------------------------------- symbol files
def symbol_sets(ctx, disc, files):
    """[(name, path of a readable copy)]: <project>/symbols/* and the disc's .MAP/.SYM files (copied to .work/onboard)."""
    sets = sorted((f.name, f) for f in (ctx.project / "symbols").glob("*") if f.is_file()) \
        if (ctx.project / "symbols").is_dir() else []
    for p, lba, size in files:
        if p.upper().endswith(SYM_SUFFIXES) and size <= 64 << 20:
            out = ctx.project / S.STATE_DIR / "symbols_from_disc" / p.replace("/", "_")
            if not out.is_file():
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(disc.read(lba, size))
            sets.append((p, out))
    return sets


def match_sets(sets, placed):
    """placed: [(path, base, bytes)]. Returns [{"set", "program", "ok", "sentence", "symbols"}], one per set: the
    program it matches, else the refusal against the program it came closest to."""
    D, res = _dc(), []
    for name, f in sets:
        syms = D.read_symbols(f)
        if not syms:
            res.append({"set": name, "program": None, "ok": False, "symbols": 0,
                        "sentence": f"{name}: refused: no code symbols in a form the kit reads (GNU ld map, .sym list)"})
            continue
        tries = [(D.match(data, base, syms), path) for path, base, data in placed]
        m, path = max(tries, key=lambda t: (t[0]["ok"], t[0]["in"], t[0]["rate"]))
        res.append({"set": name, "program": path if m["ok"] else None, "ok": m["ok"], "symbols": m["in"],
                    "sentence": f"{name} against {path}: {m['sentence']}", "_syms": syms if m["ok"] else None})
    return res


def apply_symbols(ws, cfg, m, base, size):
    """A matching set's code symbols inside [base, base+size) into ws/disc/symbol_names.tsv (address, name) and cfg
    "symbol_set"; returns how many. Not seeded into the catalog: catalog_overrides "entry" is for hand-checked starts and
    TcOverride stops the whole setup at the first one Ghidra cannot make a function of (NFL 2K, 2026-12-04: MAIN.MAP's
    8c0e9140 _AUD_HandleTwoMinuteWarningEvent, a real 4-instruction function inside another's body). Soft seeding needs
    a Ghidra script change and a core/ghidra.py argument: left to the user (the branch's report says exactly which)."""
    inside = [(a, n) for a, n in m["_syms"] if base <= a < base + size and a % 2 == 0]
    (ws / "disc").mkdir(parents=True, exist_ok=True)
    (ws / "disc" / "symbol_names.tsv").write_text("".join(f"{a:08x}\t{n}\n" for a, n in inside), encoding="utf-8",
                                                   newline="\n")
    cfg["symbol_set"] = {"from": m["set"], "symbols": len(inside), "test": m["sentence"], "names": "disc/symbol_names.tsv"}
    return len(inside)


# ------------------------------------------------------------------------------------------------------ workspaces
def make_ws(ctx, main_ws, main_cfg, boot, e, data, sym):
    """<project>/decomp-NAME for one program or overlay (e: its survey entry), never over an existing project.json."""
    import game_setup
    import onboard_dc
    ws = ctx.project / ws_name(e["path"])
    if (ws / "project.json").is_file():
        return ws
    base = int(e["base"], 16)
    name = f"{main_cfg['name']} {e['path']}"
    if e.get("pe"):  # a Windows CE program: its loaded image (wince_pe.py), names from its own function table
        rel, img, fields = _pe().write_workspace(ws, _pe().PE(data, e["path"]))
        cfg = {**game_setup.common_fields("dreamcast_sh4", name, rel, img), **fields}
        sym = None
    elif e["kind"] == "program":
        (ws / "disc").mkdir(parents=True, exist_ok=True)
        (ws / "disc" / e["path"].split("/")[-1]).write_bytes(data)
        cfg = game_setup.common_fields("dreamcast_sh4", name, f"disc/{e['path'].split('/')[-1]}", data)
        cfg["game_end"] = f"{base + len(data):08x}"
    else:
        img = bytearray(boot) + bytes(base - _dc().LOAD - len(boot)) + data
        (ws / "binary").mkdir(parents=True, exist_ok=True)
        bin_name = pathlib.Path(main_cfg["binary"]).name  # matches main_ws Ghidra program name for overlay_clone
        (ws / "binary" / bin_name).write_bytes(bytes(img))
        (ws / "binary" / "overlay.bin").write_bytes(data)
        cfg = game_setup.common_fields("dreamcast_sh4", name, f"binary/{bin_name}", bytes(img))
        gap = [f"{_dc().LOAD + len(boot):08x}-{base:08x}"] if base > _dc().LOAD + len(boot) else []
        cfg.update({"image_gaps": gap, "game_ranges": [[f"{base:08x}", f"{base + len(data):08x}"]],
                    "game_end": main_cfg.get("game_end"),
                    "overlay_clone": {"base_workspace": str(main_ws), "overlay_file": "binary/overlay.bin",
                                      "load_address": e["base"]}})
    cfg["ghidra_name"] = main_cfg["ghidra_name"] + re.sub(r"[^A-Za-z0-9]", "", e["path"].rsplit(".", 1)[0])
    if main_cfg.get("ghidra_dir"):
        cfg["ghidra_dir"] = f"{main_cfg['ghidra_dir'].rstrip('/')}_{ws.name}"
    cfg["seed_functions"] = True  # P0 or P1, as the boot file (tools/game_setup)
    cfg["program"] = {"disc_path": e["path"], "load_address": e["base"], "kind": e["kind"], "form": e["form"],
                      "evidence": e.get("evidence") or f"z {e.get('z')}, {e.get('hits')} words land on function starts",
                      **{k: e[k] for k in ("packed", "header") if e.get(k)}}
    if sym:
        apply_symbols(ws, cfg, sym, base, len(data))
    cfg.update(dict.fromkeys(onboard_dc.SWITCHES, True))
    if main_cfg.get("skip_ghidra_c"):
        cfg["skip_ghidra_c"] = True
    (ws / "project.json").write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8", newline="\n")
    oracle = ws / "oracle" / "TcInputs.java"
    oracle.parent.mkdir(parents=True, exist_ok=True)
    oracle.write_bytes((ctx.tool / "targets" / "dreamcast_sh4" / "template" / "TcInputs.java").read_bytes())
    return ws


def _prep_programs(ctx, image):
    S.import_tools(ctx, "dreamcast_sh4")
    import gdrom
    disc = gdrom.Disc(str(image))
    files = disc.walk()
    where = {p: (lba, s) for p, lba, s in files}
    plist = programs(ctx)["programs"]
    boot_e = next(e for e in plist if e["kind"] == "boot")
    boot = disc.read(*where[boot_e["path"]])
    todo = [e for e in plist if e["kind"] in KINDS_SCANNED]
    datas = {e["path"]: _dc().unpack(e, disc.read(*where[e["path"]])) for e in todo}
    placed = [(e["path"], int(e["base"], 16), datas[e["path"]]) for e in todo if not e.get("pe")]
    placed = ([] if boot_e.get("pe") else [(boot_e["path"], _dc().LOAD, boot)]) + placed
    sym = match_sets(symbol_sets(ctx, disc, files), placed)
    by_prog = {m["program"]: m for m in sym if m["ok"]}
    return plist, boot_e, boot, datas, sym, by_prog


def apply_boot_symbols(ctx, image, main_ws, main_cfg):
    """Apply matching disc symbol set to main_ws before its Ghidra census runs."""
    plist, boot_e, boot, _, _, by_prog = _prep_programs(ctx, image)
    if boot_e["path"] in by_prog and not (main_ws / "state" / "catalog.json").exists():
        n = apply_symbols(main_ws, main_cfg, by_prog[boot_e["path"]], _dc().LOAD, len(boot))
        (main_ws / "project.json").write_text(json.dumps(main_cfg, indent=2) + "\n", encoding="utf-8", newline="\n")
        boot_e["symbols"] = n


def _overlay_workers():
    env = os.environ.get("DP_OVERLAY_WORKERS")
    if env:
        return max(1, int(env))
    return min(max(1, (os.cpu_count() or 2) // 4), 12)


def census_all(ctx, image, main_ws, main_cfg, t0, budget):
    """The census of every program of the game besides the boot file. Returns (rows, symbol results): a row per survey
    entry with "scanned", "functions", "decode", "workspace" or "reason". Overlays clone main_ws's analyzed Ghidra
    project and run in parallel (bounded by ghidra_broker / RAM). A StageError status partial when the time is spent."""
    plist, boot_e, boot, datas, sym, by_prog = _prep_programs(ctx, image)
    if boot_e["path"] in by_prog and not (main_ws / "state" / "catalog.json").exists():
        n = apply_symbols(main_ws, main_cfg, by_prog[boot_e["path"]], _dc().LOAD, len(boot))
        (main_ws / "project.json").write_text(json.dumps(main_cfg, indent=2) + "\n", encoding="utf-8", newline="\n")
        boot_e["symbols"] = n

    work = []
    for e in plist:
        if e["kind"] not in KINDS_SCANNED:
            e["scanned"] = e["kind"] == "boot"
        else:
            work.append(e)

    stop = threading.Event()
    first_skipped = [None]
    lock = threading.Lock()

    def _one(e):
        if stop.is_set() or time.time() - t0 > budget:
            stop.set()
            with lock:
                if first_skipped[0] is None:
                    first_skipped[0] = e["path"]
            return
        ws = make_ws(ctx, main_ws, main_cfg, boot, e, datas[e["path"]], by_prog.get(e["path"]))
        cat_f, timing_f = ws / "state" / "catalog.json", ws / "state" / "game_setup.json"
        timing = json.loads(timing_f.read_text(encoding="utf-8")) if timing_f.exists() else {}
        if not (cat_f.exists() and "passes" in timing.get("decode_check", {})):
            cfg = json.loads((ws / "project.json").read_text(encoding="utf-8"))
            gpr = S.ghidra_project(ws, cfg)
            mode = "ghidra" if not gpr.exists() else "reghidra" if not cat_f.exists() else "check"
            rc, tail = S.run_tool(ctx, f"census_{ws.name}", ["tools/game_setup.py", mode, ws], 5400,
                                  why=f"onboard census of {ctx.name} {e['path']}: Ghidra catalog and decode check",
                                  produces=cat_f)
            timing = json.loads(timing_f.read_text(encoding="utf-8")) if timing_f.exists() else {}
            if not cat_f.exists():
                e.update(scanned=False, workspace=str(ws), reason=f"game_setup.py exited {rc}: {' | '.join(tail[-2:])}")
                return
        funcs, dc = json.loads(cat_f.read_text(encoding="utf-8"))["functions"], timing.get("decode_check", {})
        rng = [(int(lo, 16), int(hi, 16)) for lo, hi in json.loads((ws / "project.json").read_text(encoding="utf-8"))
               .get("game_ranges") or [[e["base"], f"{int(e['base'], 16) + e['size']:x}"]]]
        names = ws / "disc" / "symbol_names.tsv"
        if names.is_file():
            at = {f["addr"] for f in funcs}
            syms = [ln.split(chr(9))[0] for ln in names.read_text(encoding="utf-8").splitlines()]
            e["symbols with a function"] = f"{sum(a in at for a in syms)} of {len(syms)}"
        seeds = timing.get("symbol_seeds")
        if isinstance(seeds, dict) and seeds:
            e["symbol seeds"] = f"{seeds.get('added', 0)} functions added from symbols, {seeds.get('skipped', 0)} skipped"
        e.update(scanned=True, workspace=str(ws), functions=sum(1 for f in funcs if any(lo <= int(f["addr"], 16) < hi for lo, hi in rng)),
                 decode="passes" if dc.get("passes") else f"FAILS ({dc.get('gap', '?')} gap(s), {dc.get('bytes', '?')} "
                 f"wrong byte(s), {len(dc.get('no_instruction') or [])} empty function(s) in {dc.get('functions', '?')})")

    workers = min(_overlay_workers(), max(1, len(work)))
    if workers <= 1 or len(work) <= 1:
        for e in work:
            _one(e)
            if stop.is_set():
                break
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
            futs = [ex.submit(_one, e) for e in work]
            for fut in concurrent.futures.as_completed(futs):
                fut.result()

    if first_skipped[0] is not None:
        raise S.StageError(f"census: the time of this run is spent before {first_skipped[0]}: the next run goes on",
                           ["the census of the remaining programs"], "run again (it resumes)", status="partial")
    for m in sym:
        m.pop("_syms", None)
    return plist, sym


# --------------------------------------------------------------------------------------------------------- counts
WHY = {"system": "Sega's or ACCESS's own program, not the game", "overlaps": "loads over the boot file's own bytes",
       "unplaced": "no load address the kit can trust", "program": "not catalogued yet", "overlay": "not catalogued yet"}


def summary(plist):
    """(sentence, warning or "", numbers): "N code files found, M scanned, K bytes of code not scanned" and why."""
    left = [e for e in plist if not e.get("scanned", e["kind"] == "boot")]
    game = [e for e in left if e["kind"] != "system"]
    n = {"code files": len(plist), "scanned": len(plist) - len(left),
         "bytes not scanned": sum(e["size"] for e in left),
         "bytes not scanned (game)": sum(e["size"] for e in game)}
    text = f"{n['code files']} code file(s) found, {n['scanned']} scanned, {n['bytes not scanned']:,} bytes of code not scanned"
    groups = {}
    for e in left:
        groups.setdefault(e.get("reason") or e.get("system") or WHY[e["kind"]], []).append(e)
    if groups:
        text += " (" + "; ".join(f"{len(es)} {why}: " + ", ".join(x["path"] for x in es[:4]) + (", ..." if len(es) > 4 else "")
                                 for why, es in groups.items()) + ")"
    warn = (f"WARNING: {len(game)} SH-4 code file(s) that may be the game's, {n['bytes not scanned (game)']:,} bytes, were "
            "not scanned: " + ", ".join(f"{e['path']} ({e.get('reason') or WHY[e['kind']]})" for e in game[:6])
            + (", ..." if len(game) > 6 else "")) if game else ""
    return text, warn, n


def gap_lines(ws, tabled=False):
    """GAPS.md lines on the disc's other programs (from .work/onboard/programs.json beside the workspace), or []. tabled: each
    program has its own report in the same GAPS.md (onboard_dc_multi.gaps_write), else its functions are in no table."""
    f = pathlib.Path(ws).parent / S.STATE_DIR / "programs.json"
    try:
        got = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    text, warn, _ = summary(got["programs"])
    rows = [f"- {e['path']}: {e['kind']} at {e['base']}, {e.get('functions', '?')} functions in {e['workspace']}"
            f" (decode check {e.get('decode', '?')}" + (f", {e['symbol seeds']}" if e.get("symbol seeds") else "") + "); " + ("counted in its own program report above" if tabled
                                                 else "its functions are not in the tables above")
            for e in got["programs"] if e.get("scanned") and e["kind"] != "boot"]
    return ["", "## 6. The disc's SH-4 programs", "", f"- {text}."] + ([f"- **{warn}**"] if warn else []) + rows + \
        [f"- Symbols: {m['sentence']}" for m in got.get("symbols", [])]
