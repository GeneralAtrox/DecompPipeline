"""gm_share.py: Raw C on more than one machine at once (tools/AutoOnboard/onboard_share.py). The machines the page may
tick beside the one picked, the --helper arguments for them, and each machine's line from the translate verdict.

Every machine in machines.local.json is offered, not only the ones the step itself may run on: a helper needs no set-up of the
game there, because the first press plants a seed in its folder. A machine that cannot take a part comes back greyed with one
plain reason (no folder can be worked out, laptop2 on hold, not ticked for heavy work, busy with another game).
A helper's folder is its own, never the game's workspace there, and holds a Ghidra project, which refuses any path with a
folder starting with '.' (so not .work): rawc-share in the game's folder on the Main laptop and laptop2 (gm_move.game_dir_on:
its LOCATIONS.md rows, else the machine's projects root), and on MAGNUS {dpx}/<game folder>/rawc-share, where its builds and
runs belong. The first real use writes that folder into the game's LOCATIONS.md (paths only; never under GM_READONLY).
Nearest existing: gm_onboard.picks / remote_path - they choose the one machine a run goes to; a share adds others to it.
"""
import json
import os
import sys
import time
from pathlib import Path, PureWindowsPath

import gm_autoset
import gm_onboard
import gm_settings

LABEL = "Raw C share folder"


def machines():
    import gm_hosts
    return list(dict.fromkeys(list((gm_settings.ALL or {}).get("machines") or ["Main laptop", "laptop2", "MAGNUS"]) + gm_hosts.added_names()))


def helper_dir(g, m):
    """(the helper's folder on m, "") or (None, one plain reason)."""
    if m == "Main laptop":
        d = str(Path(g["dir"]) / "rawc-share")
    elif __import__("gm_hosts").is_added(m):  # a machine he added: beside the game's folder there (gm_hosts.game_dir_on)
        base = __import__("gm_hosts").game_dir_on(g, m)
        if not base:
            return None, "the game has no folder on this laptop to place it by"
        d = base.rstrip("\\/") + "\\rawc-share"
    elif m == "MAGNUS" and gm_settings.root(m, "dpx"):
        d = "%s\\%s\\rawc-share" % (gm_settings.root(m, "dpx"), Path(g["dir"]).name)
    else:
        base = __import__("gm_move").game_dir_on(g, m)
        if not base:
            return None, "no folder for it there is set in machines.local.json"
        d = base.rstrip("\\/") + "\\rawc-share"
    if any(p.startswith(".") for p in PureWindowsPath(d).parts[1:]):
        return None, "its only folder there is inside a hidden folder, which the tool cannot use"
    return d, ""


def offers(g):
    """[{m, ok, why}] for every machine; the page leaves out the one picked."""
    out, dp = [], gm_settings.remote_dp() or {}
    for m in machines():
        d, why = helper_dir(g, m)
        import gm_hosts
        if d and m == "laptop2" and gm_onboard.HOLD.exists():
            why = "on hold"
        elif d and gm_hosts.is_added(m):  # a rented server that is off says so, with its one action
            why = __import__("gm_cloud").pick_reason(m) or ("" if gm_hosts.status(m).get("state") == "ready" else "not ready: press Check this machine on the Machines page")
        elif d and m != "Main laptop" and not (dp.get(m.lower()) if isinstance(dp, dict) else dp):
            why = "the tool's copy there is not set in machines.local.json"
        out.append({"m": m, "ok": not why, "why": why})
    return gm_autoset.allowed(1, out, g["id"])


def args(g, machine, helpers):
    """The autoonboard.py arguments for the ticked machines other than the one picked (ValueError: the plain reason)."""
    offer, out = {o["m"]: o for o in offers(g)}, []
    for m in [m for m in dict.fromkeys(helpers) if m != machine]:
        o = offer.get(m) or {"ok": False, "why": "it is not one of the machines in machines.local.json"}
        if not o["ok"]:
            raise ValueError("%s cannot take a part: %s" % (m, o["why"].rstrip(".")))
        d = helper_dir(g, m)[0]
        record(g, m, d)
        host = "local" if m == "Main laptop" else __import__("gm_hosts").host_of(m) if __import__("gm_hosts").is_added(m) else m.lower()
        out += ["--helper", "%s=%s" % (host, d)]
    return out


def record(g, m, d):
    """The helper folder's row in the game's LOCATIONS.md, under that machine's heading, the first time (paths only)."""
    p = Path(g.get("locations") or Path(g["dir"]) / "LOCATIONS.md")
    if os.environ.get("GM_READONLY") or not p.is_file():
        return
    raw = p.read_bytes().decode("utf-8")
    key = d.replace("/", "\\").rstrip("\\").lower()
    if key in raw.replace("/", "\\").lower():
        return
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "AutoOnboard"))
    import onboard_move_locs as L
    nl = "\r\n" if "\r\n" in raw else "\n"
    lines = raw.split(nl)
    row = "- %s (a helper's own copy for Raw C on more machines, first used %s; delete it when no run uses it): `%s\\`" % (
        LABEL, time.strftime("%Y-%m-%d"), d.replace("/", "\\").rstrip("\\"))
    sec = L._section(lines, m)
    if sec is None:
        lines += ["", L.HEAD.get(m, "## " + m), row]
    else:
        lines[sec[0] + 1:sec[0] + 1] = [row]
    p.write_bytes(nl.join(lines).encode("utf-8"))


def lines(g):
    """{machine: {share, recorded, per minute, error}} from the last press, or {} when it ran on one machine."""
    try:
        v = json.loads((Path(g["dir"]) / ".work" / "onboard" / "translate.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, KeyError, TypeError):
        return {}
    return v.get("share") or {}
