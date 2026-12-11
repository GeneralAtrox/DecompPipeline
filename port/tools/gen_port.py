"""Generate a game's port files from its decomp workspace and game.json: game.h, logging stubs, the guest-address
dispatch table and the kit's per-game files.

    python port/tools/gen_port.py [--game DIR] [--out DIR] [--engine]
--game: the folder with game.json (default: the current folder). Reads (never writes) the decomp workspace
(game.json "decomp") and imports the DecompPipeline core read-only. Writes into --out (default <game>/build/gen):
  include/game.h   every registry function and every unnamed function a readable file needs, as a prototype;
                   every named global as a fixed-address lvalue on its guest address (the image holds its data);
                   the guest C library's heap names (GUEST_CRT) mapped onto the kit's; include/fn_values.h last
  fnv/ADDR.c       a readable file that uses a function name as a value, that use its guest address (fn_values.py)
  include/port_config.h, port_entry.c, port_files.cmake, port_media.c   from game.json (game_config.py, media_table.py)
  stubs_NN.c       a logging stub for every declared function that no readable file, game source, chosen kit SDK
                   module or the host C library defines
  dispatch_NN.c    {guest address, host function, name} for every catalog function and every declared function,
                   sorted, in chunks; dispatch_index.c lists the chunks (runtime/dispatch.c searches them)
  scene_map.c      the scene dump's map from the game's scene_dump.json (tools/scene_map.py)
  fsca_table.c     FSCA's hardware sines, both FPSCR.RM tables, for runtime/sh4_rt.c (core/fsca.py, tools/fsca_rom.py)
  tx/tx_ADDR.c, txcall_NN.c   with translator C (game.json "translator_c", or --tx DIR [--tx-mode mix|only]): each
                   judged translator function the port compiles, and tc_call's glue (tools/tx_port.py)
  gen_report.txt   counts
"""
import argparse
import json
import os
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import fn_values  # noqa: E402
import game_config  # noqa: E402
import gen_gate  # noqa: E402
import gen_inputs  # noqa: E402
import gen_whole  # noqa: E402
import scene_map  # noqa: E402
import sdk_auto  # noqa: E402
import sha_stat  # noqa: E402
import src_keep  # noqa: E402  (DP_GEN_SRC_KEEP: what the region reads of each readable file)
import tx_port  # noqa: E402
import tx_unproven  # noqa: E402
import tx_sqfast  # noqa: E402  (DP_TX_HUGE_FN: port_files.cmake's per-file flag)
import tx_edits  # noqa: E402  (the translated C's rewrites: sq_fast, tx_edits, move_tables)
import wide_cull  # noqa: E402
from gen_wrap import OWN_CRT, no_pch, own_float_maths, pointer_adapter, wrap_defines, wrapper_proto  # noqa: E402,F401  (gen_port.wrap_defines etc.: callers and tests)
from gen_hw import hw_forwarders  # noqa: E402,F401  (tests reach it as gen_port.hw_forwarders)

CHUNK_STUBS, CHUNK_ROWS = 36, 180
# Registry names the host C runtime provides (the SHC C library functions a game links; runtime/port_libm.c has the
# float ones the 32-bit CRT only has inline).
CRT = {"acosf", "atoi", "ceilf", "floorf", "memcmp", "memmove", "memset", "memcpy", "rand", "srand", "sinf", "cosf", "tanf",
       "atan2f", "log10f", "powf", "sqrtf", "sprintf", "vsprintf", "strcat", "strchr", "strlen", "strncmp", "strncpy",
       "strcpy", "strcmp", "abs", "fabsf", "qsort", "ldexpf", "sscanf", "strstr"}
# Registry names the guest's own library defines over guest RAM (Shinobi's syMalloc_ object replaces the SHC heap
# functions with entries on the syMalloc allocator): never the host CRT's. game.h maps each onto the kit's name
# (sdk/sy_heap.c), so readable calls, dispatch rows and any logging stub use it and the host CRT keeps its own.
GUEST_CRT = {"malloc": "sy_guest_malloc", "free": "sy_guest_free", "calloc": "sy_guest_calloc",
             "realloc": "sy_guest_realloc"}
# Platform layer (the chosen sdk/ modules and the game's own sources): a non-static definition at column 0 whose
# name is a registry function replaces that function's logging stub.
DEF = re.compile(r"^(?!static\b)[A-Za-z_][\w \t*]*?\b([A-Za-z_]\w*)\s*\([^;{]*\)\s*(\{.*)?$")
# sy_sys's no-op is for native ports with no guest init. The Shinobi wrapper sets up the guest's G2 DMA driver.
GUEST_INIT = {"syHwInit2"}


def defined_names(files):
    """Names defined (non-static, at column 0) in the given C files; a parameter list may run over several lines. A
    recorder that keys these reads by the names alone (gen_whole, DP_WHOLE_NAMES) is told so."""
    out, rec = set(), sha_stat.DirStat.recorder
    rec = rec if getattr(rec, "by_names", False) else None
    for f in files:
        if rec:
            rec.quiet += 1
        try:
            lines = pathlib.Path(f).read_text(encoding="utf-8").splitlines()
        finally:
            if rec:
                rec.quiet -= 1
        for i, ln in enumerate(lines):
            j = i
            while ln[:1].isalpha() and ln.count("(") > ln.count(")") and j + 1 < len(lines):
                j += 1
                ln += " " + lines[j].strip()
            m = DEF.match(ln)
            if m and m.group(1) not in ("if", "while", "for", "switch", "return"):
                out.add(m.group(1))
    return out


def args_parse():
    p = argparse.ArgumentParser()
    p.add_argument("--game", default=None, help="the folder with game.json (default: the current folder)")
    p.add_argument("--out", default=None, help="default: <game>/build/gen")
    p.add_argument("--engine", action="store_true", help="also compile the engine's readable files (default: stubs)")
    p.add_argument("--tx", default=None, help="translator C: tools/dp_judge.py --sp-input's --out folder")
    p.add_argument("--tx-mode", default=None, choices=tx_port.MODES, help="mix (default): readable C first; only")
    p.add_argument("--sq-fast", action="store_true", help="the store-queue helpers a block at a time (game.json sq_fast; tx_sqfast.py)")
    return p.parse_args()


def load_core(decomp, pipeline):
    os.environ["DECOMP_PROJECT"] = str(pathlib.Path(decomp).resolve())
    sys.path.insert(0, str(pathlib.Path(pipeline).resolve()))
    from core import library, paths, readable  # noqa: E402  (the pipeline's own modules, read-only use)
    paths.read_json = gen_inputs.memo_json(paths.read_json)  # each harness meta.json parsed once (this run writes none)
    return library, paths, readable


def global_lines(readable, reg, spin=(), moves=None):
    """{"extern DECL;": [typedef, #define]}: each named global an lvalue on its guest address (spin_words: port_rd_spin; move_tables: where it went)."""
    out = {}
    for a, e in reg.globals.items():
        a = tx_edits.global_address(a, moves)
        name = readable.global_name(decl := e["decl"].rstrip(";"))
        td = re.sub(rf"\b{name}\b", f"rdg_{name}_t", decl, count=1)
        at = f"(volatile rdg_{name}_t *)port_rd_spin(0x{a}u)" if a in spin else f"(rdg_{name}_t *)0x{a}u"
        out[f"extern {e['decl']};"] = [f"typedef {td};", f"#define {name} (*{at})"]
    return out


def guest_crt_lines(names):
    """#defines mapping the guest C library names the registry declares onto the kit's (GUEST_CRT)."""
    used = sorted(n for n in set(names) if n in GUEST_CRT)
    if not used:
        return []
    return ["/* The guest's C library heap (GUEST_CRT): guest RAM through the kit, never the host CRT. */"] + [
        f"#define {n} {GUEST_CRT[n]}" for n in used]


def port_game_h(readable, reg, sigs, names=(), spin=(), moves=None, added=()):
    text = readable.game_h(reg, addrs=sorted(sigs), raw_sigs=sigs)
    repl, lines, done = global_lines(readable, reg, spin, moves), [], 0
    for ln in text.splitlines():
        if ln in repl:
            lines += repl[ln]
            done += 1
        else:
            lines.append(ln)
        if ln == '#include "rd_rt.h"':  # before types.h: a struct field of the same name is renamed everywhere alike
            lines += guest_crt_lines(names) + ["volatile void *port_rd_spin(unsigned int addr);  /* tx/tx_spin.c */"] * bool(spin)
            lines += sdk_auto.type_lines(text, readable.INCLUDE, added)  # library types a matcher-named registry keeps
    if done != len(reg.globals):
        raise SystemExit(f"game.h: {done} of {len(reg.globals)} globals rewritten")
    lines[0] = "/* Generated by port/tools/gen_port.py: do not edit. Globals live at their guest addresses. */"
    return fn_values.tail("\n".join(lines) + "\n"), done


def stub_c(readable, addr, proto):
    ret, name, params = readable.parse_proto(proto)
    body = [f"{proto.strip().rstrip(';')}", "{"] + [f"    (void){n};" for _, n in params]
    call = f'port_stub(0x{addr}u, "{name}")'  # r0: 0, or what --survey 1 forces (runtime/survey.c)
    body.append(f"    {call};" if ret.strip() == "void" else f"    return ({ret.strip()}){call};")
    body.append("}")
    return body


def write_if_changed(path, text):
    if not path.exists() or path.read_text(encoding="utf-8") != text:  # unchanged: no CMake re-configure or rebuild
        path.write_text(text, encoding="utf-8")
        sha_stat.DirStat.forget(path)  # a keep file's listing entry is older than this write


def write_chunks(out, prefix, chunks, head):
    for i, chunk in enumerate(chunks):
        write_if_changed(out / f"{prefix}_{i:02d}.c", "\n".join(head + chunk) + "\n")


def check_names(cfg, names, protos):
    """The entry and the hardware functions game.json names must be the registry's names at those addresses (a
    hardware function at an address the registry does not name, unnamed library code, is checked with the catalog)."""
    entry = cfg["entry"]
    if names.get(entry["addr"]) != entry["name"]:
        raise SystemExit(f"game.json entry {entry['addr']}: the registry names it {names.get(entry['addr'])!r}, "
                         f"not {entry['name']}")
    if not re.search(r"^\s*void\s+\w+\s*\(\s*(void)?\s*\)", protos[entry["addr"]]):
        raise SystemExit(f"game.json entry {entry['name']}: port_entry.c calls it as void(void), the registry "
                         f"has {protos[entry['addr']]}")
    for x, n in cfg["hardware"].items():
        if x in names and names[x] != n and names[x] != f"fn_{x}":  # fn_ADDR: hw_forwarders calls n
            raise SystemExit(f"game.json hardware {x}: registry name {names.get(x)!r}, the game's sources define {n}")


def sdk_definitions(cfg):
    names = defined_names(cfg["sdk"])
    return {n for n in names if not n.startswith("ADXT_")} if cfg.get("guest_adxt") else names


def translator_c(cfg, tx, reg, readable, files, paths, engine, glue_keep=None):
    """(readable files, translator functions, {addr: tx_ADDR.c}, {addr: why not}) for a build with translator C
    (tools/tx_port.py): platform functions first, then readable or translator C as the mode says."""
    from core import lookalike, readable_abi  # noqa: E402
    ok, why = tx_port.judged(tx[0])
    tx_unproven.CHOSEN.clear()  # a run with the key off marks no glue
    unproven = tx_unproven.choose(tx[0], why) if (cfg.get("translator_c") or {}).get("unproven") else {}
    ok.update(unproven)
    for x in unproven:  # game.json translator_c "unproven": could-not-test C compiled, logged at its first call
        why.pop(x, None)  # tx_unproven.no_inputs: no judge row, so no why either
    if not engine:  # the skeleton, as for readable C: game code only, the engine stays logging stubs
        game_end = int(paths.config()["game_end"], 16)
        ok = {x: p for x, p in ok.items() if int(x, 16) < game_end}
    game_names = defined_names(cfg["sources"])
    pnames = sdk_definitions(cfg) | game_names
    names = {x: readable.parse_proto(e["proto"])[1] for x, e in reg.functions.items()}
    platform = set(cfg["hardware"]) | {x for x, n in names.items() if n in CRT or GUEST_CRT.get(n, n) in pnames}
    platform -= own_float_maths(names, set(ok) | set(files), lambda x: paths.read_json(paths.HARNESS / x / "meta.json"))
    platform -= {x for x, n in names.items() if n in GUEST_INIT - game_names and x not in cfg["hardware"]}
    texts, glue_why, sq = gen_inputs.glue(glue_keep, tx_port, reg, readable_abi, paths, ok, platform)  # DP_GLUE_KEEP
    why.update(glue_why)
    if lookalike.ledger_warning(paths.ROOT):
        print(lookalike.ledger_warning(paths.ROOT), file=sys.stderr)
    passing = lookalike.readable_sources(paths.ROOT) - set(cfg.get("tx_first") or [])  # game.json tx_first
    rd, txs = tx_port.pick(tx[1], files, passing, texts, platform, sq)
    return rd, txs, texts, why


def readable_include(readable, log=None):
    """The workspace's readable include folder, with a types.h: a workspace whose readable pass has not run (translator C
    only, AutoOnboard's first boot) gets the readable stage's own fresh one (core/readable.fresh_registry), since game.h
    includes types.h (C1083 otherwise)."""
    readable.fresh_registry(log=log or (lambda m: print(f"gen_port: {m}", flush=True)))
    return readable.INCLUDE


def main():
    a = args_parse()
    cfg = game_config.load(game_config.find_game(a.game))
    if not cfg["decomp"] or not (cfg["decomp"] / "project.json").is_file():
        raise SystemExit(f"game.json decomp: no project.json in {cfg['decomp']}")
    out = pathlib.Path(a.out) if a.out else cfg["dir"] / "build" / "gen"
    meta_cache = gen_gate.MetaCache(out) if gen_gate.MetaCache.on() else None
    if meta_cache:
        meta_cache.prefetch()  # the stats run beside the imports below (DP_STAT_THREADS)
    library, paths, readable = load_core(cfg["decomp"], game_config.PIPELINE)
    readable_include(readable)
    (out / "include").mkdir(parents=True, exist_ok=True)
    paths.read_json.cache = meta_cache  # parsed meta.json kept between runs (DP_META_CACHE)
    stale = list(out.glob("stubs_*.c")) + list(out.glob("dispatch_*.c")) + list(out.glob("txcall_*.c"))
    reg, meta_of = readable.Registry(), lambda x: paths.read_json(paths.HARNESS / x / "meta.json")
    for t, target in readable.parse_typedefs(sdk_auto.kit_features.KIT / "sdk" / sdk_auto.TYPES_H).items():  # SdkProc, GDFS .. for the tc_call
        reg.typedefs.setdefault(t, target)  # glue when the game's headers lack them (game.h gets them: sdk_auto.type_lines)
    sdk_names = {readable.parse_proto(e["proto"])[1] for e in reg.functions.values()}
    sdk_auto.bind_rf_jump(cfg, reg, sdk_names)
    game_names = defined_names(cfg["sources"])
    sdk_added = sdk_auto.extend(cfg, sdk_names, game_names)
    sdk_auto.bind_disc_ranges(cfg, reg)
    if sdk_auto.guest_adxt(cfg, sdk_names, game_names):
        cfg["guest_adxt"] = True
    files = sorted(p.stem for p in readable.SRC.glob("*.c") if re.fullmatch(r"[0-9a-f]{8}", p.stem))
    game_end = int(paths.config()["game_end"], 16)
    if not a.engine:  # the skeleton: game code only; engine (extra_functions) and SDK stay logging stubs
        files = [x for x in files if int(x, 16) < game_end]
    for name, text in (("port_entry.c", game_config.port_entry_c(cfg)), ("port_media.c", game_config.media_table.port_media_c(cfg["media"]))): write_if_changed(out / name, text)  # noqa: E701
    from core import fsca  # noqa: E402  (load_core put the pipeline on the path)
    write_if_changed(out / "fsca_table.c", fsca.table_c(table_file=paths.fsca_table()))  # read, not rebuilt
    tx = tx_port.settings(cfg, a.tx, a.tx_mode)
    txs, tx_texts, tx_why, huge = [], {}, {}, []
    glue_keep = gen_inputs.GlueKeep(out, reg) if tx and gen_inputs.GlueKeep.on() else None
    if tx:
        files, txs, tx_texts, tx_why = translator_c(cfg, tx, reg, readable, files, paths, a.engine, glue_keep)
        huge = tx_edits.passes(cfg, tx_texts, out, write_if_changed, a.sq_fast)  # DP_TX_HUGE_FN (tx_sqfast.py)
    tx_files = tx_port.write(out, {x: tx_texts[x] for x in txs}, glue_keep.writer(write_if_changed) if glue_keep else write_if_changed) if tx else []
    whole = gen_whole.Whole(out, paths.HARNESS, glue_keep, meta_cache, reg, cfg, a, files, txs, tx_why, tx_texts, tx) if tx and glue_keep and meta_cache and gen_whole.on() else None  # DP_WHOLE_KEEP
    wic = whole.track(write_if_changed) if whole else write_if_changed
    gen_whole.NAMES = defined_names  # DP_WHOLE_NAMES: the game's own C counts by the names it defines
    src_kept = []  # the region's src_keep.SrcKeep, saved after it

    def region():  # the whole-game outputs: kept between runs when none of their inputs moved (gen_whole.py)
        raw_keep = src_keep.RawKeep(out) if src_keep.raw_on() else None  # DP_GEN_RAWDECL_KEEP
        src_kept.extend([raw_keep] if raw_keep else [])
        sigs, notes = library.raw_declarations(reg, files, raw_keep)
        for x in [*txs, *tx_why]:  # a translated (or left-out) function no readable file names: its raw signature
            if x not in reg.functions and x not in sigs and meta_of(x) is not None:
                sigs[x] = meta_of(x)["signature"]
        declared = sorted(set(reg.functions) | set(sigs))
        protos = {x: reg.proto(x, raw_sig=sigs.get(x)) for x in declared}
        names = {x: readable.parse_proto(p)[1] for x, p in protos.items()}
        game_h, nglob = port_game_h(readable, reg, sigs, names.values(), cfg.get("spin_words") or (), cfg.get("move_tables"), sdk_added)
        wic(out / "include" / "game.h", game_h)
        wic(out / "scene_map.c", scene_map.scene_map_c(cfg, game_h, readable.INCLUDE))
        check_names(cfg, names, protos)
        hw = cfg["hardware"]
        defined = set(files) | set(txs)
        own_crt = {x for x in declared if names[x] in OWN_CRT and x in defined}  # the game's own C defines it
        crt = {x for x in declared if names[x] in CRT} - own_crt
        guest_init = {names[x] for x in defined if names.get(x) in GUEST_INIT}
        wrap, sources = wide_cull.write(out, readable, cfg, protos, wrapper_proto, wic)  # game.json wide_cull
        gdfs_server = next((x for name in tx_port.GDFS_SERVERS for x in txs if names[x] == name and x not in wrap
                            and not readable.parse_proto(protos[x])[2]), None)
        if any(p.stem == "gdfs" for p in cfg["sdk"]):
            gdfs_server = None
        wic(out / "include" / "port_config.h", game_config.port_config_h(cfg, {names[x] for x in own_crt},
                                                                        "BUS_BACKUPFILEHEADER" in game_h, guest_init,
                                                                        gdfs_server))
        pnames = sdk_definitions(cfg) | defined_names(sources)
        keep = src_keep.SrcKeep(out, readable.SRC, {names[x] for x in wrap if x in names}) if src_keep.on() else None
        src_kept.extend([keep] if keep else [])
        src = fn_values.write(out, readable, files, protos, names, wic, notes, keep)  # function names as values
        defines = wrap_defines(src, files, wrap, names, pnames, txs, keep)
        tx_calls = []
        if tx:
            from core import readable_abi  # noqa: E402
            metas = {x: meta_of(x) for x in declared if meta_of(x) is not None}
            chunks, index, call_why = tx_port.outbound_chunks(reg, readable_abi, protos, names, metas, wrap, wrapper_proto,
                                                                 {x: tx_texts[x] for x in txs})
            write_chunks(out, "txcall", [[c] for c in chunks], [])
            wic(out / "txcall_index.c", index)
            tx_calls = [out / f"txcall_{i:02d}.c" for i in range(len(chunks))] + [out / "txcall_index.c"]
            tx_why.update({x: f"tc_call glue: {w}" for x, w in call_why.items()})
        wic(out / "port_files.cmake", game_config.port_files_cmake(
            {**cfg, "sources": sources}, src, files, readable.INCLUDE, paths.TARGET / "runtime_rd", defines,
            no_pch(src, files, defines, keep), (tx_files, tx_calls, paths.TARGET / "runtime") if tx else None)
            + tx_sqfast.huge_cmake([out / "tx" / f"tx_{x}.c" for x in huge if x in txs]))
        plat = {x for x in declared if GUEST_CRT.get(names[x], names[x]) in pnames and x not in defined and x not in hw}
        guest = sorted(names[x] for x in declared if names[x] in GUEST_CRT)
        stubs = [x for x in declared if x not in defined and x not in hw and x not in crt and x not in plat]
        blocks = [stub_c(readable, x, protos[x]) for x in stubs] + hw_forwarders(readable, hw, names, protos)
        chunks = [sum(blocks[i:i + CHUNK_STUBS], []) for i in range(0, len(blocks), CHUNK_STUBS)]
        write_chunks(out, "stubs", chunks, ["/* Generated by port/tools/gen_port.py: logging stubs. */",
                                            '#include "game.h"', '#include "port_stub.h"', ""])

        cat_rows = json.loads(paths.CATALOG.read_text(encoding="utf-8"))["functions"]
        catalog, body_bytes = [f["addr"] for f in cat_rows], {f["addr"]: int(f.get("bytes") or 0) for f in cat_rows}
        named = sorted(x for x in cfg["not_code"] if x in names)
        if named:
            raise game_config.ConfigError(f"game.json not_code lists named functions: {', '.join(named)}")
        every = sorted((set(catalog) | set(declared)) - set(cfg["not_code"]))
        parts = [every[i:i + CHUNK_ROWS] for i in range(0, len(every), CHUNK_ROWS)]
        rows, bare = [], [x for x in every if x not in names]
        unknown = sorted(x for x in hw if x not in names and x not in catalog)
        if unknown:
            raise game_config.ConfigError(f"game.json hardware {', '.join(unknown)}: neither a registry function nor a "
                                          "catalog function")
        from core import readable_abi  # noqa: E402
        adapted = 0
        for i, part in enumerate(parts):
            # A catalog function with no prototype (unnamed library code) gets a bare stub `u32 fn_ADDR(void)`: the
            # caller (cdecl) pops its own arguments, so any call through a guest pointer returns 0 safely.
            own = [x for x in part if x not in names and x not in hw]
            text = ["/* Generated by port/tools/gen_port.py: guest address -> host function. */", '#include "game.h"',
                    '#include "port_dispatch.h"', '#include "port_stub.h"', ""]
            text += [f'static u32 fn_{x}(void) {{ return port_stub(0x{x}u, "fn_{x}"); }}' for x in own]
            # a hardware function at an unnamed address: the game's sources define it (called by argument words)
            text += [f"u32 {hw[x]}(void);" for x in part if x not in names and x in hw]
            text += [wrapper_proto(protos[x], names[x], wrap[x]) for x in part if x in wrap]
            adapters = {}
            for x in part:
                meta = meta_of(x) if x in names else None
                ad = meta and pointer_adapter(reg, readable, readable_abi, x, protos[x], meta, wrap.get(x) or names[x])
                if ad:
                    adapters[x] = ad[0]
                    text.append(ad[1])
            adapted += len(adapters)
            text += ["", f"const PortDispatch port_dispatch_{i:02d}[] = {{"]
            for x in part:
                fn = wrap.get(x) or names.get(x) or hw.get(x) or f"fn_{x}"
                text.append(f'    {{0x{x}u, (PortFn){adapters.get(x, fn)}, "{fn}", {body_bytes.get(x, 0)}u}},')
                rows.append(x)
            text += ["};", f"const int port_dispatch_{i:02d}_n = {len(part)};"]
            wic(out / f"dispatch_{i:02d}.c", "\n".join(text) + "\n")
        idx = ["/* Generated by port/tools/gen_port.py: the dispatch chunks, in address order. */",
               '#include "port_dispatch.h"', ""]
        idx += [f"extern const PortDispatch port_dispatch_{i:02d}[];\nextern const int port_dispatch_{i:02d}_n;"
                for i in range(len(parts))]
        idx += ["", "const PortDispatchChunk port_dispatch_chunks[] = {"]
        idx += [f"    {{port_dispatch_{i:02d}, &port_dispatch_{i:02d}_n}}," for i in range(len(parts))]
        idx += ["};", f"const int port_dispatch_nchunks = {len(parts)};"]
        wic(out / "dispatch_index.c", "\n".join(idx) + "\n")
        keep = {f"stubs_{i:02d}.c" for i in range(len(chunks))} | {f"dispatch_{i:02d}.c" for i in range(len(parts))}
        keep |= {p.name for p in tx_calls}
        for old in stale:  # only chunks this run did not write: the rest keep their times, so nothing rebuilds
            if old.name not in keep | {"dispatch_index.c"}:
                old.unlink()

        report = [f"readable files: {len(files)}", f"registry functions: {len(reg.functions)}; unnamed functions declared "
                  f"from raw signatures: {len(sigs)}", f"globals at fixed guest addresses: {nglob}",
                  f"logging stubs: {len(stubs)} in {len(chunks)} file(s); port hardware functions: {len(hw)}; wrapped: {len(wrap)}; host C "
                  f"runtime: {len(crt)} ({', '.join(sorted(names[x] for x in crt))}); the game's own C of host C "
                  f"runtime names: {len(own_crt)} ({', '.join(sorted(names[x] for x in own_crt))}); platform layer: "
                  f"{len(plat)}; guest C "
                  f"library: {len(guest)} ({', '.join(f'{n}={GUEST_CRT[n]}' for n in guest)})",
                  f"dispatch rows: {len(rows)} in {len(parts)} chunk(s); catalog functions with no declaration "
                  f"(bare logging stub): {len(bare)}; pointer-call adapters (parameters that skip or reorder r4..r7): "
                  f"{adapted}", *[f"note: {n}" for n in notes[:20]]]
        if tx:
            report += [f"translator C ({tx[1]}, {tx[0]}): {len(txs)} functions; readable C: {len(files)}; "
                       f"not used: {len(tx_why)}; unproven (could not test, game.json translator_c \"unproven\"): "
                       f"{len(tx_unproven.CHOSEN)}", *[f"  tx {x}: {w}" for x, w in sorted(tx_why.items())]]
        from core import lookalike  # noqa: E402
        report += [w for w in [lookalike.ledger_warning(paths.ROOT)] if tx and w]
        wic(out / "gen_report.txt", "\n".join(report) + "\n")  # a no-change run rewrites nothing
        return report
    report = whole.run(region) if whole else region()
    kept = [glue_keep.save()] if glue_keep else []
    kept += [whole.save()] if whole else []
    kept += [k.save() for k in src_kept]  # DP_GEN_SRC_KEEP: readable files' answers between runs
    kept += [sha_stat.DirStat.report()]  # DP_DIR_SCAN: keep files' size and time from one folder scan each
    kept += [k for k in [meta_cache and meta_cache.save()] if k]  # DP_META_CACHE: parsed meta.json between runs
    kept += [k for k in [gen_gate.PassKeep.save(out)] if k]  # DP_PASS_KEEP: tx_sqfast and move_tables rows
    print("\n".join(report + kept))  # not in gen_report.txt: its counts vary a run


if __name__ == "__main__":
    main()
