"""Game Monitor: this computer's folders, read from the kit's git-ignored machines.local.json ("game_monitor" section).

Nearest existing: core/locations.py and tools/scorecard_runtime.py - they read the same file for "machines" and "target_machine" only;
the app needs its own folders (Phangrade, Integrations, the publish script, bw1-decomp, each machine's project root). The committed
machines.example.json at the kit root shows the shape with placeholders. GM_SETTINGS names another settings file (for checks).
Nothing here is written. A missing file or key gives one plain sentence for the page (problem()), and paths that do not exist.
"""
import json
import os
from pathlib import Path

KIT = Path(__file__).resolve().parents[3]
FILE = Path(os.environ.get("GM_SETTINGS") or KIT / "machines.local.json")
EXAMPLE = "machines.example.json"
NEED = ("phangrade", "integrations", "publish_script", "bw1", "machines")
UNSET = Path("<not set in machines.local.json>")  # never exists, so every read of it finds nothing


def load():
    """The whole settings file, or None when it is missing or not JSON."""
    try:
        d = json.loads(FILE.read_text(encoding="utf-8-sig"))
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


ALL = load()
GM = (ALL or {}).get("game_monitor") if isinstance((ALL or {}).get("game_monitor"), dict) else {}


def problem():
    """One plain sentence when the settings are missing or incomplete, else ''."""
    if ALL is None:
        return ("Game Monitor's settings file (%s) was not found or could not be read, so it cannot find your games: "
                "copy %s beside it and fill in your folders." % (FILE, EXAMPLE))
    miss = [k for k in NEED if not GM.get(k)]
    if miss:
        return ("Game Monitor's settings (%s) do not say %s in its \"game_monitor\" part; %s shows what goes there."
                % (FILE.name, " or ".join(miss), EXAMPLE))
    return ""


def path(key):
    """A folder or file from the settings, or UNSET."""
    v = GM.get(key)
    return Path(v) if isinstance(v, str) and v else UNSET


def root(machine, name):
    """A root folder on a machine ("projects", "dpx"), with backslashes, or None when it is not set."""
    v = ((GM.get("machines") or {}).get(machine) or {}).get(name)
    return str(v).replace("/", "\\").rstrip("\\") if v else None


def expand(machine, s):
    """'{projects}\\Game\\.work' on that machine, or None when a root it names is not set."""
    out = str(s)
    for name in ("projects", "dpx"):
        tok = "{%s}" % name
        if tok in out:
            r = root(machine, name)
            if not r:
                return None
            out = out.replace(tok, r if "\\" in str(s) else r.replace("\\", "/"))  # the record's own slashes
    return out


def remote_dp():
    """machines.local.json onboard_remote_dp: {"laptop2": path, "magnus": path}, or None."""
    return (ALL or {}).get("onboard_remote_dp") or None
