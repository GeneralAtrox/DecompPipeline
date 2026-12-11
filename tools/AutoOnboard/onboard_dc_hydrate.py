"""The Dreamcast boot stage's first step on a workspace brought back from an AWS coverage run (autoonboard.py --coverage,
onboard_bring --results): that workspace has project.json, state/, readable/names/ and each harness's meta.json, but no
boot file (RESULT_FILES left decomp/disc/ behind until onboard_space added it), so the library naming (onboard_dclib.ensure),
the entry (set_entry: the start chain is read from the boot file's bytes) and the port-form translation of the coverage
rows (onboard_dc_rejudge.translate_from_tsv) had nothing to read, and restore_ghidra stopped on "no boot file".

hydrate: the workspace's binary (project.json "binary") read again from the disc (gdrom.py, as tools/game_setup.dreamcast
extracts it) when it is absent, refused unless its sha256 is project.json "binary_sha256". The disc: --disc, port/game.json
"disc", the disc verdict's image, else the project's own (onboard_dc.pick_image).

edge: the stops the kit cannot get past on the Dreamcast yet, raised before any Ghidra rebuild or judge as a StageError whose
numbers {"edge": ID} match tools/AutoOnboard/support.json, so the Game Monitor shows them as kit work with no Fix prompt:
  dc-wince         a Windows CE game (project.json "pe", a program workspace with "pe", or the disc's IP.BIN: gdrom.wince):
                   the boot file is Microsoft's kernel and the kit has no Windows CE layer to run its PE programs under.
  dc-multiprogram  a loader-only game: another program of the disc (a decomp-NAME workspace of kind program, as NFL 2K's
                   MAIN.BIN or Sonic Adventure's 2_DP.BIN) loads at 0x8c010000 over the boot file, and no port/overlays.json
                   joins it, so a port of the boot file alone runs the loader and nothing after it.

Nearest existing: onboard_dc_rejudge.restore_ghidra - checks the boot file's sha256 but only stops when it is missing;
tools/game_setup.dreamcast - extracts it into a new workspace only (never into one that exists); onboard_dc.Disc's
wince_disc - stops a Windows CE disc at the disc stage, which a coverage workspace passed with --coverage on another machine.
"""
import hashlib
import json
import pathlib

import onboard_stages as S

LOAD = 0x0C010000  # the boot file's load address, mirrors folded (onboard_dc_entry.MIRROR)
GAPS = {"dc-wince": "a Windows CE game: its boot file is Microsoft's kernel and its code runs as PE programs the kit has no "
                    "Windows CE layer for",
        "dc-multiprogram": "a loader-only game: another program of the disc loads over the boot file at 0x8c010000 and "
                           "the port does not join it yet"}


def _cfg(p):
    try:
        return json.loads(pathlib.Path(p).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def programs(project):
    """[(workspace folder name, its project.json)] of the game's other programs (onboard_dc_programs.make_ws)."""
    return [(p.parent.name, _cfg(p)) for p in sorted(pathlib.Path(project).glob("decomp-*/project.json"))]


def replacing(project):
    """The decomp-NAME workspaces of non-PE programs loaded at 0x8c010000 (any mirror) that port/overlays.json does not join."""
    joined = json.dumps(_cfg(pathlib.Path(project) / "port" / "overlays.json"))
    out = []
    for name, cfg in programs(project):
        pr = cfg.get("program") or {}
        try:
            at = int(str(pr.get("load_address") or "0"), 16) & 0x1FFFFFFF
        except ValueError:
            continue
        if pr.get("kind") == "program" and at == LOAD and not cfg.get("pe") and f"../{name}" not in joined:
            out.append(name)
    return out


def stop(edge, why):
    raise S.StageError(f"Not supported yet on the Dreamcast ({edge}): {why}", [GAPS[edge]],
                       f"kit work (tools/AutoOnboard/support.json {edge}); nothing in this game's project fixes it",
                       numbers={"edge": edge})


def edge(project, cfg, ip=None):
    """Raises the dc-wince or dc-multiprogram StageError when the game is one; None otherwise."""
    pe = [n for n, c in programs(project) if c.get("pe")]
    if cfg.get("pe") or pe or (ip and _gdrom().wince(ip)):
        said = "project.json's pe" if cfg.get("pe") else f"{len(pe)} PE program workspace(s)" if pe else "IP.BIN"
        stop("dc-wince", f"{said} says Windows CE ({(ip or {}).get('boot_file') or cfg.get('binary')})")
    rep = replacing(project)
    if rep:
        stop("dc-multiprogram", f"{', '.join(rep)} load(s) at 8c010000 over {cfg.get('binary')}, and no port/overlays.json "
                                "joins it")


def overlays(ctx):
    """Each overlay workspace's judged C and port/overlays.json joining them (onboard_dc_overlays.join), or None."""
    import onboard_dc_overlays
    return "; ".join(onboard_dc_overlays.join(ctx)) or None


def _gdrom():
    import gdrom
    return gdrom


def image(ctx):
    """The disc image (see the module's docstring), or None."""
    gj = _cfg(ctx.project / "port" / "game.json")
    for c in (getattr(ctx, "disc", None), gj.get("disc") and ctx.project / "port" / gj["disc"],
              ((getattr(ctx, "verdicts", None) or {}).get("disc") or {}).get("paths", {}).get("image")):
        if c and pathlib.Path(c).is_file():
            return pathlib.Path(c).resolve()
    try:
        import game_setup
        import onboard_dc
        return onboard_dc.pick_image(ctx, game_setup, _gdrom())[0]
    except (S.StageError, ImportError, OSError):
        return None


def disc_here(ctx, gj):
    """port/game.json "disc" moved to this machine's image (image) when it names no file here: a workspace carried to a
    build box keeps the main laptop's absolute path, and the run stopped on "disc: cannot open <that path>" after a 20-minute
    prepare, judge and build (Dynamite Cop on laptop2, 2026-12-09). Relative to port/ when the image is in the project."""
    g = _cfg(gj)
    if not g or (g.get("disc") and (pathlib.Path(gj).parent / g["disc"]).is_file()):
        return None
    img = image(ctx)
    if not img:
        return None
    try:
        new = "../" + img.relative_to(ctx.project.resolve()).as_posix()
    except ValueError:
        new = img.as_posix()
    g["disc"], was = new, g.get("disc")
    pathlib.Path(gj).write_text(json.dumps(g, indent=1) + "\n", encoding="utf-8", newline="\n")
    return f"game.json's disc {was or 'none'} is not on this machine: {new}"


def hydrate(ctx, ws):
    """edge(), then the boot file put back when it is absent. Returns what was done, or None."""
    S.import_tools(ctx, "dreamcast_sh4")
    ws, cfg = pathlib.Path(ws), _cfg(pathlib.Path(ws) / "project.json")
    binf = ws / cfg["binary"]
    have = binf.is_file() or bool(cfg.get("overlay_clone"))  # an overlay's image is the boot file's workspace's to make
    img = None if have and cfg.get("pe") else image(ctx)
    disc = _gdrom().Disc(str(img)) if img else None
    try:
        ip = disc.ip() if disc else None
        edge(ctx.project, cfg, ip)
        if have:
            return None
        if disc is None:
            raise S.StageError(f"no boot file {binf} and no disc image to read it from", [f"the boot file {cfg['binary']}"],
                               "the disc image in the game's folder (or --disc), then press Boot again")
        want = (cfg.get("program") or {}).get("disc_path") or ip["boot_file"]
        found = [(lba, n) for p, lba, n in disc.walk() if p == want or p.split("/")[-1] == want]
        data = disc.read(*found[0]) if found else b""
    finally:
        for f in (disc.files.values() if disc else ()):
            f.close()
    sha = hashlib.sha256(data).hexdigest()
    if not found or (cfg.get("binary_sha256") and sha != cfg["binary_sha256"]):
        raise S.StageError(f"{img.name}'s {want} is not this workspace's boot file (sha256 {sha[:12]}, project.json says "
                           f"{str(cfg.get('binary_sha256'))[:12]})" if found else f"{want} is not on {img.name}",
                           [f"the boot file of sha256 {cfg.get('binary_sha256')}"], "the disc this workspace was made from")
    binf.parent.mkdir(parents=True, exist_ok=True)
    binf.write_bytes(data)
    return f"the boot file {cfg['binary']} read again from {img.name} (sha256 {sha[:12]} as project.json)"
