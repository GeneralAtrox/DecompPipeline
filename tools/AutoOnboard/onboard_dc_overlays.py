"""A Dreamcast game's overlays in its port: the boot stage judges each overlay workspace's translator C in port form and
writes port/overlays.json, so port/tools/build.py compiles every overlay beside the boot file (gen_overlays.py) and a
call into overlay RAM runs the overlay the game has loaded there now (runtime/overlay.c).

The census gives each overlay on the disc (onboard_dc_programs: placed by its words or its name header, decompressed
when the disc keeps it packed) a workspace <project>/decomp-NAME whose image is the boot file, the gap, then the overlay
at its load address. Overlays that share a slot (Sonic Adventure 2's 60 files at 0x8c500000) overlap and so share one
group: each call checks the active one's identity windows, and a header-named overlay's first window is its name header
(port/tools/overlay_slots.with_header), so a different overlay in the slot is told by its first 16 bytes.

join(ctx) is the boot stage's step (onboard_dc_hydrate.overlays): for every scanned overlay workspace with harnesses,
its judged C in <ws>/translated_port (onboard_dc_boot.judge_port_form, run again only when some are not judged or
were prepared again since: prepared_since),
then port/overlays.json with one unit per workspace that has judged C. A port/overlays.json a person wrote (no
"written_by" of this module's) is kept as it is.

Nearest existing: onboard_dc_hydrate.py - it refuses a boot when a program loads over the boot file and no
port/overlays.json joins it, but writes none; port/tools/gen_overlays.py compiles what overlays.json lists and never
decides what that is.
"""
import json
import pathlib
import re

import onboard_dc_programs as P
import onboard_stages as S

TX_DIR = "translated_port"
WRITER = "tools/AutoOnboard/onboard_dc_overlays.py"


def overlays(project):
    """[(survey entry, workspace)] of the scanned overlays, in disc order."""
    f = pathlib.Path(project) / S.STATE_DIR / "programs.json"
    try:
        plist = json.loads(f.read_text(encoding="utf-8"))["programs"]
    except (OSError, ValueError, KeyError):
        return []
    out = []
    for e in plist:
        ws = pathlib.Path(project) / P.ws_name(e["path"])
        if e.get("kind") == "overlay" and (ws / "project.json").is_file() and (ws / "state" / "catalog.json").is_file():
            out.append((e, ws))
    return out


def units(project):
    """overlays.json's units for the overlays whose judged C is there."""
    import onboard_dc as DC
    out = []
    for e, ws in overlays(project):
        txd = ws / TX_DIR
        if not DC.tx_count(txd):
            continue
        cfg = json.loads((ws / "project.json").read_text(encoding="utf-8"))
        uid = re.sub(r"\W", "_", ws.name.removeprefix("decomp-"))
        out.append({"id": uid, "decomp": f"../{ws.name}", "ranges": cfg["game_ranges"],
                    "translator_c": f"../{ws.name}/{TX_DIR}"})
    return out


def write(project):
    """port/overlays.json from units(); returns what was done, or None (nothing to join, or a person's file)."""
    f = pathlib.Path(project) / "port" / "overlays.json"
    old = json.loads(f.read_text(encoding="utf-8")) if f.is_file() else None
    if old is not None and old.get("written_by") != WRITER:
        return None
    us = units(project)
    if not us:
        return None
    new = {"written_by": WRITER, "overlays": us, "translator_c": {"mode": "only"}}
    if new == old:
        return None
    f.write_text(json.dumps(new, indent=1) + "\n", encoding="utf-8", newline="\n")
    return f"port/overlays.json: {len(us)} overlay(s) joined ({', '.join(u['id'] for u in us[:6])})"


def prepared_since(ws, txd):
    """Harnesses prepared again after the last port-form judge: their rows are the old harness's verdict. Sonic
    Adventure 2, 2026-12-10: two overlay functions re-prepared (a repair limit, a census that joined a dispatcher's
    cases) kept their FAIL rows and stayed stubs, as unjudged() sees only harnesses with no row; the judge's
    --keep-pass (judge_port_form) leaves every unchanged PASS alone."""
    res = [r.stat().st_mtime for r in txd.glob("results_translated_sp_*.json")] if txd.is_dir() else []
    t = max(res) if res else None
    return [] if t is None else sorted(p.parent.name for p in (ws / "harness").glob("*/meta.json") if p.stat().st_mtime > t)


def join(ctx):
    """The boot stage's step (module notes); returns [what was done]."""
    import onboard_dc as DC
    import onboard_dc_boot as B
    made = []
    for e, ws in overlays(ctx.project):
        txd = ws / TX_DIR
        if B.harnesses(ws) and (not DC.tx_count(txd) or B.unjudged(ws, txd) or prepared_since(ws, txd)):
            made.append(f"{e['path']}: {B.judge_port_form(ctx, ws, txd)} function(s) of translator C judged in port form")
    got = write(ctx.project)
    return made + ([got] if got else [])
