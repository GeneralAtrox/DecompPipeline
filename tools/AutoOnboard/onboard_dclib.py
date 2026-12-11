"""The Dreamcast route of tools/AutoOnboard/autoonboard.py's symbols stage: the Sega library functions of a game named from
the library functions the other Dreamcast workspaces on this machine already name (targets/dreamcast_sh4/tools/libmatch.py:
byte signatures with relocations masked, a name only on a unique full-length match whose callees agree).

Where the signatures come from, first found:
  config.local.json "dreamcast_library_signatures": a signature file built elsewhere (libmatch.py build), for a build box
      that holds no named workspace (MAGNUS, a rented server);
  config.local.json "dreamcast_named_workspaces": a list of workspaces;
  else every dreamcast_sh4 workspace with registry names beside this game, in the console folder (libmatch.py build
      --scan), this game's own workspace left out (with the reference maps), unless the kit's signatures name a game
      not found here (fewer: a build box holding copies of only some);
  else the kit's own targets/dreamcast_sh4/data/library_signatures.json (KIT_SIGS: libmatch.py build over the user's named
      games and reference maps, committed by his choice on 2026-12-07), so a lone new game on any machine is named too;
  else the reference maps alone.
Reference link maps join them (librefs.py): every map under the console folder's PDBs, and the maps or folders
config.local.json "dreamcast_library_references" lists; a map with its binary beside it gives code, one without names and
order only. A signature file (the kit's, or a config one) is used without the source that is this game itself
(libmatch.own_game: the same code at the same addresses), so a disc already named elsewhere is named as a brand-new one
would be (the route test, 2026-12-07). The signatures go to .work/onboard/symbols/dc_signatures.json (git-ignored: masked code of our own discs).
With none, the stage says so and names nothing. Names come at libmatch's default level (liborder.DEFAULT_LEVEL).

What it writes (libmatch.py apply --write): <workspace>/state/library_functions.json (tools/libclass.py) and
<workspace>/readable/names/library.json (registry rows, "machine": "dclib"), plus libmatch's dclib_functions.tsv and
dclib_report.json in .work/onboard/symbols/. Nothing leaves the translate scope: every named function is still
translated and judged; the port reads the names as for any game (the host C runtime takes the SHC C library names, and a
game.json "sdk" module, when a person turns it on, replaces the names it defines).

Nearest existing: onboard_xdklib.py - the Xbox consoles' library part of this stage, from Microsoft's .lib files and their
kits folders; onboard_symbols.Symbols - symbol sets (PDB, MAP) matched against the game, which the Dreamcast sets in
Integrations\\DreamCast\\PDBs are not (other games' builds).
"""
import json
import pathlib
import time

import onboard_stages as S

TOOL = "targets/dreamcast_sh4/tools/libmatch.py"
KIT_SIGS = S.TOOL / "targets" / "dreamcast_sh4" / "data" / "library_signatures.json"  # committed (the user, 2026-12-07)
MAKE_SIGS = ('py -3.12 targets/dreamcast_sh4/tools/libmatch.py build --scan "<your Integrations/DreamCast folder>" '
             '--out targets/dreamcast_sh4/data/library_signatures.json  (in the kit, on a machine with named Dreamcast games)')
SHAPE = ("targets/dreamcast_sh4/tools/libshape.py", "targets/dreamcast_sh4/translator/sh4translate/jmpshape.py")  # by code


def sources(ctx, ws):
    """("file", path) | ("workspaces", [ws]) | (None, why)."""
    cfg = S.config_local(ctx.tool)
    f = cfg.get("dreamcast_library_signatures")
    if f and pathlib.Path(f).is_file():
        return "file", pathlib.Path(f)
    listed = [pathlib.Path(w) for w in cfg.get("dreamcast_named_workspaces") or []]
    if listed:
        return "workspaces", [w for w in listed if (w / "project.json").is_file() and w.resolve() != ws.resolve()]
    S.import_tools(ctx, "dreamcast_sh4")
    import libmatch
    found = [w for w in libmatch.scan(ctx.project.resolve().parent) if w.resolve() != ws.resolve()]
    if found and not fewer(found, ctx, ws):
        return "workspaces", found
    if KIT_SIGS.is_file():  # a lone new game, or one beside only some of the named games (a copy, a build box): the
        return "file", KIT_SIGS  # kit's own signatures, which hold every named game and map (Dynamite Cop's copy beside
    if references(ctx) or found:  # Power Stone alone named 473 of 561 and hung at 47 vblanks; the kit's name 558)
        return "workspaces", found
    return None, (f"no Dreamcast workspace with registry names or reference map beside this game ({ctx.project.resolve().parent}) "
                  f"and no kit signatures at {KIT_SIGS}. Make them with: {MAKE_SIGS}")


def fewer(found, ctx, ws):
    """True when the kit's signatures were made from a named workspace (one that gave signatures) not found here (keys are
    paths under the console folder, as libmatch.build writes them), this game's own left out: the found set is then only
    part of what the kit names. A found workspace the kit lacks does not outweigh them: laptop2's PenPen beside Crazy
    Taxi and Power Stone won over the kit's nine, Dynamite Cop kept 117 of its 563 names and faulted at vblank 0
    (2026-12-09), when this asked for found to be a strict subset of the kit's."""
    try:
        kit = {k for k, n in json.loads(KIT_SIGS.read_text(encoding="utf-8"))["sources"].items()
               if n and not k.startswith("ref:")}
    except (OSError, ValueError, KeyError, AttributeError):
        return False
    top = ctx.project.resolve().parent

    def rel(w):
        w = pathlib.Path(w).absolute()  # as libmatch.scan joins it: a game folder may be a junction
        return w.relative_to(top).as_posix() if w.is_relative_to(top) else None
    have = {rel(w) for w in found}
    return bool(kit - {rel(ws)} - have)


def references(ctx):
    """[(map, binary or None)]: the console folder's PDBs and config.local.json "dreamcast_library_references"."""
    S.import_tools(ctx, "dreamcast_sh4")
    import librefs
    roots = [ctx.project.resolve().parent / "PDBs", *(S.config_local(ctx.tool).get("dreamcast_library_references") or [])]
    return [r for x in roots if pathlib.Path(x).exists() for r in librefs.find(x)]


def stale(ctx, ws):
    """Why the library names must be made (again) before a boot, or None: readable/names/library.json is missing, or
    older than the census's catalog, the signature file, a source workspace's registry, a reference map or a kit SDK
    module (port/sdk/*.c: a matched name takes the kit's prototype, libwrite.kit_protos) or a naming tool (Symbols.tools)."""
    lib = ws / "readable" / "names" / "library.json"
    if not lib.is_file():
        return f"no {lib}"
    t = lib.stat().st_mtime
    kind, src = sources(ctx, ws)
    files = [ws / "state" / "catalog.json", *sorted((ctx.tool / "port" / "sdk").glob("*.c")),
             *(ctx.tool / s for s in Symbols.tools)]  # the naming tools too: a fix to libwrite.py renames (2026-12-07)
    files += [src] if kind == "file" else []
    files += [f for w in (src if kind == "workspaces" else []) for f in (w / "readable" / "names").glob("*.json")]
    files += [pathlib.Path(m) for m, _ in references(ctx)] if kind else []
    newer = [f for f in files if f.is_file() and f.stat().st_mtime > t]
    return f"{len(newer)} input(s) newer than {lib.name}, first {newer[0]}" if newer else None


def ensure(ctx):
    """The boot stage's first step (onboard_dc_boot.Boot): the library naming runs when its output is missing or older
    than its inputs, so a boot started alone (the Game Monitor's --only boot) still has matched library functions
    replaced by kit modules (DP's Dynamite Cop run, 2026-12-06: 8 functions with no C, no library.json). Returns
    what was done, or None."""
    why = stale(ctx, S.ws_of(ctx))
    if not why:
        return None
    got = Symbols().run(ctx)
    out = ctx.project / S.STATE_DIR / "symbols" / "boot_named.json"  # what the boot's own naming run found
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"at": S.stamp(), "why": why, **got}, indent=1) + "\n", encoding="utf-8")
    return f"library names first ({why}): {got['message']}"


class Symbols(S.Built):
    after = ("census",)  # the names go onto the census's catalog functions
    tools = (TOOL, "targets/dreamcast_sh4/tools/liborder.py", "targets/dreamcast_sh4/tools/librefs.py",
             "targets/dreamcast_sh4/tools/libwrite.py", "core/xmatch.py", "tools/libclass.py", *SHAPE,
             "tools/AutoOnboard/onboard_dclib.py")  # its choice of signatures too (fewer, 2026-12-09)

    def calls(self, ctx):
        return ["signatures: config.local.json dreamcast_library_signatures, else libmatch.py build over "
                "dreamcast_named_workspaces or the named workspaces in the console folder, and the reference maps "
                "(console folder PDBs, config.local.json dreamcast_library_references)",
                f"{TOOL} apply --ws WS --sigs SIGS --out .work/onboard/symbols --write: unique full-length matches "
                "with agreeing callees, then by calls, then by library order with one more signal (liborder.py); "
                "state/library_functions.json, readable/names/library.json"]

    def run(self, ctx):
        S.import_tools(ctx, "dreamcast_sh4")
        import libmatch
        import libwrite
        from core import xmatch
        ws, out = S.ws_of(ctx), ctx.project / S.STATE_DIR / "symbols"
        out.mkdir(parents=True, exist_ok=True)
        kind, src = sources(ctx, ws)
        if kind is None:
            return {"numbers": {"named": 0}, "paths": {}, "message": f"Dreamcast library names: none ({src})",
                    "next": ["Name another Dreamcast game's library functions (its readable/names), or set "
                             "\"dreamcast_library_signatures\" in config.local.json to a libmatch.py build file"]}
        t0 = time.monotonic()
        sig_f = out / "dc_signatures.json"
        if kind == "file":
            sig_f = src
        else:
            sig_f.write_text(json.dumps(libmatch.build(src, references(ctx))) + "\n", encoding="utf-8")
        sigs = json.loads(sig_f.read_text(encoding="utf-8"))
        got = libmatch.match(xmatch.Image(ws), sigs, leave_own=kind == "file")  # a built file may hold this game
        libwrite.report(out, got)
        rows, kept = libwrite.write(ws, got, sig_f, sigs)
        n, used = got["numbers"], sum(1 for v in (sigs.get("sources") or {}).values() if v)
        return {"numbers": {**n, "registry rows written": rows, "kept (already named)": kept,
                            "sources": used, "seconds": round(time.monotonic() - t0, 1)},
                "paths": {"signatures": str(sig_f), "report": str(out / "dclib_functions.tsv"),
                          "registry": str(ws / "readable" / "names" / "library.json"),
                          "library record": str(ws / "state" / "library_functions.json")},
                "message": f"Dreamcast library names from {used} named workspace(s) and reference map(s): "
                           f"{n['named']} named ({n['named unique']} unique, {n['named by calls']} by calls, "
                           f"{n['named by order']} by order, {n.get('named by shape', 0)} by shape), "
                           f"{n['ambiguous (not named)']} ambiguous and {n['refused']} refused (not named), of "
                           f"{n['places with a signature']} places with a signature"
                           + (f"; this game's own signatures ({got['own game']}) left out" if got["own game"] else ""),
                "next": [f"Read {out / 'dclib_functions.tsv'}: the ambiguous and refused places are library code no "
                         "name could be proven for"]}
