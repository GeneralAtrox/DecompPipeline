"""Game Monitor: the machines, as data. The three built-in ones (Main laptop, laptop2, MAGNUS) keep their ids, ssh names, kit folders (machines.local.json
onboard_remote_dp), hold file, dpx root and BIOS notes exactly as before; a machine the user adds on the Machines page ("Add a machine", gm_hostjobs.py) is stored in
GM_DATA/machines.json: its name, ssh nickname, kit folder and games folder, and nothing secret. The key and the address stay in his own ~/.ssh/config: this app keeps
only the nickname, never reads or copies a key file, and never writes ~/.ssh. Whether an added machine is ready comes from tools/AutoOnboard/machine_setup.py
--check, cached in GM_DATA/machines/<name>.check.json (gm_hostjobs.py), never asked on a page load.

Nearest existing: gm_settings.py (machines.local.json, written by hand, never by the app) - it keeps the kit's paths of the three built-in machines, and every module
named them itself (gm_remote.HOSTS, gm_onboard.where_to_run's machine.lower(), gm_autoset.MACHINES, gm_machines.MACHINES, gm_prompt.machine); this is the one loader
they now ask. An added machine is the user's own choice from the page, so it lives in GM_DATA beside his automatic-mode ticks (gm_autoset.py), not in the kit's
settings file.
"""
import json
import os
import re
import sys
import threading
from collections.abc import Mapping
from pathlib import Path, PureWindowsPath

import gm_settings

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "AutoOnboard"))
import remote_os as R  # noqa: E402  (a machine's os: its python command, folder joins, GM_REMOTE_OS)

DATA = Path(os.environ.get("GM_DATA") or Path(__file__).resolve().parent.parent / ".data")
FILE = DATA / "machines.json"
CACHE = DATA / "machines"
LOCK = threading.RLock()
HOLD = Path(os.path.expanduser("~")) / ".claude" / "hooks" / "laptop2.hold"
# The folders an added machine starts with: this laptop's own layout, so a machine set up like this one needs no change under More
# options. The kit folder is the app's own checkout there, the one onboard_remote clones and brings to this commit (laptop2's
# onboard_remote_dp convention: <projects>\DecompPipeline\.work\gm). machine_setup.py --install writes that machine's
# config.local.json one level above it, in <projects>\DecompPipeline, where the machine stage finds it (onboard_stages.sibling_configs)
# and its VERDICT kit_dir names the same checkout.
KIT_DIR = str(PureWindowsPath(gm_settings.root("Main laptop", "projects") or "") / "DecompPipeline" / ".work" / "gm")
GAMES_DIR = str(gm_settings.path("integrations")).replace("/", "\\")
BIOS_CONSOLES = ("Saturn", "Dreamcast")  # the usual build machine is the first built-in one with a BIOS for these, else the other
BUILTIN = [  # in the order the pages list them
    {"name": "Main laptop", "host": "local", "bios": True},
    {"name": "laptop2", "host": "laptop2", "bios": True, "hold": True, "first_for": "bios"},
    {"name": "MAGNUS", "host": "magnus", "bios": False, "dpx": True, "first_for": "other"},
]
KEYS = ("name", "host", "kit", "games", "added", "cloud", "stop_when_done", "idle_stop_minutes",
        "aws_instance", "aws_region", "aws_profile", "price_per_hour", "credit_left", "credit_at", "disc_bucket", "disc_prefix",
        "games_at_once", "results_to_bucket", "results_tests", "os", "ssh_user")  # AWS: ids and numbers he typed (gm_cloud.py), never a key  # all an added machine's entry may hold (asserted on every write: nothing secret)
ALIAS = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,62}")  # an ssh nickname: never starts with '-', so it cannot be read as an ssh option
IDLE_DEFAULT, IDLE_LO, IDLE_HI = 10, 5, 120  # "Shut this machine down when idle": minutes (the user, 2026-12-03)
LINUX_KIT, LINUX_GAMES = "/home/ubuntu/dp/.work/gm", "/home/ubuntu/dp/games"  # machine_setup.sh's layout; its check names the real ones


def added():
    """The machines he added: [{name, host, kit, games, added}] (a missing or broken file: none)."""
    try:
        d = json.loads(FILE.read_text(encoding="utf-8"))
        ms = [m for m in d.get("machines", []) if isinstance(m, dict) and m.get("name") and m.get("host")]
        R.publish(ms)
        return ms
    except (OSError, ValueError, AttributeError):
        return []


def os_of(name):
    """"linux" or "windows" (every built-in machine, and an added one with no os: as before)."""
    m = get(name)
    return "linux" if m and m.get("os") == "linux" else "windows"


R.publish(added())  # GM_REMOTE_OS for this process and the tools it starts (onboard_remote, machine_setup, machine_spot)


def every():
    """Every machine: the built-in ones first, then the added ones (each with builtin True or False)."""
    return [dict(m, builtin=True) for m in BUILTIN] + [dict(m, builtin=False) for m in added()]


def names():
    return [m["name"] for m in every()]


def added_names():
    return [m["name"] for m in added()]


def get(name):
    return next((m for m in every() if m["name"] == name), None)


def is_added(name):
    m = get(name)
    return bool(m and not m["builtin"])


def remote():
    """{name: ssh nickname} of every machine but this laptop (what gm_remote.HOSTS used to spell out)."""
    return {m["name"]: m["host"] for m in every() if m["host"] != "local"}


class RemoteView(Mapping):
    """remote() read again at every use: gm_remote.HOSTS is one, so every module that looked a machine up there sees added ones too."""
    def __getitem__(self, k):
        return remote()[k]

    def __iter__(self):
        return iter(remote())

    def __len__(self):
        return len(remote())


def host_of(name):
    return remote().get(name)


def by_host(alias):
    """The machine whose ssh nickname this is (case ignored), or None. One he added comes before a built-in one with the same nickname:
    it is the entry with the folders and the queue (add())."""
    return next((m for m in sorted(every(), key=lambda m: m["builtin"]) if str(m["host"]).lower() == str(alias or "").lower() and m["host"] != "local"), None)


def dp_of(name):
    """The kit's copy the app's jobs use on that machine: a built-in one from machines.local.json onboard_remote_dp (its ssh name as the
    key), an added one its own kit folder; None when not recorded."""
    m = get(name)
    if not m or m["host"] == "local":
        return None
    if not m["builtin"]:
        return kit_of(m)
    d = gm_settings.remote_dp()
    return (d.get(m["host"]) if isinstance(d, dict) else d) or None


def _seen(m, key, default):
    """An added machine's folder: what he typed under More options, or, where he left the default (or saved the kit's project folder
    before the kit folder meant the checkout: <projects>\\DecompPipeline ->...\\.work\\gm), the folder its last check named
    (machine_setup.py's kit_dir / games_dir: that machine's own drive and layout), so no one edits a file."""
    mine, sep = (m.get({"kit_dir": "kit", "games_dir": "games"}[key]) or "").rstrip("\\/"), "/" if m.get("os") == "linux" else "\\"
    seen = str(status(m["name"]).get(key) or "").replace("\\" if sep == "/" else "/", sep).rstrip(sep)
    default = {"kit_dir": LINUX_KIT, "games_dir": LINUX_GAMES}[key] if sep == "/" else default
    if seen and (not mine or mine.lower() == default.lower() or seen.lower().startswith(mine.lower() + sep)):
        return seen
    return mine or None


def kit_of(m):
    return _seen(m, "kit_dir", KIT_DIR)


def games_of(m):
    return _seen(m, "games_dir", GAMES_DIR)


def hold_file(name):
    m = get(name)
    return HOLD if m and m.get("hold") else None


def on_hold(name):
    h = hold_file(name)
    return bool(h and h.exists())


def first_for(console):
    """The build machine a step offers first for this console (laptop2 for the BIOS consoles, MAGNUS for the rest)."""
    want = "bios" if console in BIOS_CONSOLES else "other"
    return next(m["name"] for m in BUILTIN if m.get("first_for") == want)


def game_dir_on(game, name):
    """An added machine's folder for this game: its games folder with the game's place under this laptop's Integrations folder
    (Integrations\\DreamCast\\X -> <games>\\DreamCast\\X), else <games>\\<console folder>\\<game folder>. None for a built-in machine
    (their folders come from the game's LOCATIONS.md) or a game with no folder here."""
    m = get(name)
    if not m or m["builtin"] or not game.get("dir"):
        return None
    here = Path(game["dir"])
    try:
        rel = str(here.relative_to(gm_settings.path("integrations")))
    except ValueError:
        rel = str(Path(here.parent.name) / here.name)
    return R.rjoin(games_of(m), *Path(rel).parts) if R.is_posix(games_of(m)) else str(PureWindowsPath(games_of(m)) / rel)


def new_game_dir(game, name):
    """Where a new game's Onboard makes its folder on that machine: an added machine's games folder (game_dir_on); a built-in one's
    projects root with this laptop's layout under it (the same folders below this laptop's projects root, under laptop2's projects root). None when a root is not set."""
    m = get(name)
    if not m or not game.get("dir"):
        return None
    if not m["builtin"]:
        return game_dir_on(game, name)
    here, there = gm_settings.root("Main laptop", "projects"), gm_settings.root(name, "projects")
    try:
        rel = Path(game["dir"]).relative_to(here)
    except (TypeError, ValueError):
        return None
    return str(PureWindowsPath(there) / rel) if there else None


def no_bios(name, console):
    """True for a built-in machine without the BIOS this console's games need (MAGNUS for Dreamcast and Saturn)."""
    m = get(name)
    return bool(m and m["builtin"] and console in BIOS_CONSOLES and not m.get("bios"))


def onboarded_on(game):
    """(machine name, its folder) where this game's Onboard ran over ssh, from the tool's own verdicts brought back here, or (None, None)."""
    od = Path(game.get("dir") or ".") / ".work" / "onboard"
    for s in ("census", "extract", "project"):
        try:
            v = json.loads((od / (s + ".json")).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        m = by_host(v.get("machine"))
        if m and m["name"] != "Main laptop" and v.get("remote_project"):
            return m["name"], v["remote_project"]
    return None, None


def _save(ms):
    for m in ms:
        assert set(m) <= set(KEYS), "a machine entry holds only %s, never a key or address: %s" % (KEYS, sorted(m))
    DATA.mkdir(parents=True, exist_ok=True)
    tmp = Path(str(FILE) + ".tmp")
    tmp.write_text(json.dumps({"machines": ms}, indent=1), encoding="utf-8")
    os.replace(tmp, FILE)
    R.publish(ms)


def _ro():
    if os.environ.get("GM_READONLY"):
        raise ValueError("This copy of the app only reads; it changes nothing.")


def add(name, host, kit="", games="", cloud=False, stop=None, idle=None, os_="windows", user=""):
    """His Add a machine: checked, saved, and ticked for heavy work (he added it to use it). os_: "windows" or "linux" (a Linux server;
    user: its ssh user when his ssh settings do not name one, e.g. ubuntu). ValueError: the plain reason."""
    _ro()
    name, host, os_, user = str(name or "").strip(), str(host or "").strip(), str(os_ or "windows").lower(), str(user or "").strip()
    lin = os_ == "linux"
    kit, games = str(kit or "").strip().rstrip("\\/") or (LINUX_KIT if lin else KIT_DIR), str(games or "").strip().rstrip("\\/") or (LINUX_GAMES if lin else GAMES_DIR)
    if not 2 <= len(name) <= 40 or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ._-]*", name):
        raise ValueError("Give the machine a short name of letters and numbers, for example AWS server.")
    if not ALIAS.fullmatch(host) or host.lower() == "local":
        raise ValueError("The SSH nickname is the one word after ssh that works in a terminal, for example aws.")
    if os_ not in R.OSES or (user and not ALIAS.fullmatch(user)):
        raise ValueError("The system is Windows or Linux, and the ssh user one word such as ubuntu.")
    kit, games = R.check_folder(os_, "kit", kit), R.check_folder(os_, "games", games)
    with LOCK:
        if any(m["name"].lower() == name.lower() for m in every()):
            raise ValueError("A machine called %s is already listed." % name)
        if by_host(host) and not by_host(host)["builtin"]:  # a built-in machine may be added too (MAGNUS as a queue machine, 2026-12-05):
            # its own name, kit folder and queue; that computer sizes itself across both (core/admit is machine-wide)
            raise ValueError("%s already uses the SSH nickname %s." % (by_host(host)["name"], host))
        import time
        m = {"name": name, "host": host, "kit": kit, "games": games, "added": time.strftime("%Y-%m-%d %H:%M"), **({"os": "linux"} if lin else {}),
             **({"ssh_user": user} if user else {}),
             "cloud": bool(cloud), "stop_when_done": bool(cloud if stop is None else stop),  # a rented cloud server: shut down after a run, unless he unticks it
             "idle_stop_minutes": idle_minutes(idle) if cloud else None}
        _save(added() + [m])
    import gm_autoset
    s = gm_autoset.get()
    gm_autoset.put({"machines": s["machines"] + [name]})
    return m


def stops(name):
    """True only for a machine he added and marked "Shut this machine down when a run finishes" (gm_autostop.py)."""
    m = get(name)
    return bool(m and not m["builtin"] and m.get("stop_when_done") is True)


AT_ONCE_MAX = 64  # his number is the most; the server raises its own games one at a time up to it (core/admit, gm_scale.py)


def typed_at_once(name):
    """The number he typed as 'Most games at the same time' on a machine he added, or None when he typed none."""
    m = get(name)
    try:
        n = int((m or {}).get("games_at_once") or 0) if m and not m["builtin"] else 0
    except (TypeError, ValueError):
        return None
    return max(1, min(AT_ONCE_MAX, n)) if n > 0 else None


def at_once(name):
    """The most games at the same time on this machine. A built-in machine: 1. One he added: the number he typed, and with none typed
    the machine decides (AT_ONCE_MAX: the server's own sizing is the only limit). The user, 2026-12-04: "Yes, make it default"."""
    m = get(name)
    if not m or m["builtin"]:
        return 1
    return typed_at_once(name) or AT_ONCE_MAX


def set_stop(name, on):
    """His tick or untick of the option. Only a machine he added can hold it."""
    _ro()
    with LOCK:
        if not is_added(name):
            raise ValueError("Only a machine you added can be shut down by the app.")
        _save([dict(m, stop_when_done=bool(on)) if m["name"] == name else m for m in added()])
    return get(name)


def update(name, **kv):
    """Sets (or, with None, takes off) keys of a machine he added (gm_cloudcost.settings and credit). KEYS is asserted on the write."""
    _ro()
    with LOCK:
        if not is_added(name):
            raise ValueError("Only a machine you added can be changed here.")
        _save([{k: v for k, v in dict(m, **kv).items() if v is not None} if m["name"] == name else m for m in added()])
    return get(name)


def idle_minutes(v):
    """None (stays on) or whole minutes between IDLE_LO and IDLE_HI. ValueError: the plain reason."""
    if v in (None, "", "off", False):
        return None
    try:
        n = int(str(v).strip())
    except ValueError:
        n = 0
    if not IDLE_LO <= n <= IDLE_HI:
        raise ValueError("Idle minutes must be a whole number from %d to %d." % (IDLE_LO, IDLE_HI))
    return n


def set_idle(name, minutes):
    """His "Shut this machine down when idle" tick and minutes. Saved only for a rented machine he added. Returns the minutes or None."""
    _ro()
    n = idle_minutes(minutes)
    with LOCK:
        m = get(name)
        if not m or m["builtin"] or not m.get("cloud"):
            raise ValueError("Only a rented machine you added can shut itself down when idle.")
        _save([dict(x, idle_stop_minutes=n) if x["name"] == name else x for x in added()])
    return n


def remove(name):
    """Takes the entry off the list (and off the heavy-work ticks). Nothing on that machine and nothing in ~/.ssh is touched."""
    _ro()
    with LOCK:
        if not is_added(name):
            raise ValueError("Only a machine you added can be removed here.")
        _save([m for m in added() if m["name"] != name])
        for p in CACHE.glob(safe(name) + ".check.json"):
            p.unlink()
    import gm_autoset
    gm_autoset.put({"machines": [m for m in gm_autoset.get()["machines"] if m != name]})
    return ("%s is off the list. Nothing on that machine was changed or deleted, and your ssh settings are as they were." % name)


def safe(name):
    return re.sub(r"[^A-Za-z0-9_-]", "_", name)


def status(name):
    """The last check of an added machine: {state ready / setup / unreach / unknown, plain, missing, free_gb, cores, ram_gb, kit_dir,
    games_dir, at}; a built-in one is not checked here ({state: builtin})."""
    m = get(name)
    if not m or m["builtin"]:
        return {"state": "builtin", "plain": ""}
    try:
        st = json.loads((CACHE / (safe(name) + ".check.json")).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"state": "unknown", "plain": "Not checked yet. Press Check this machine.", "missing": []}
    dn = __import__("gm_reach").down(name)  # the app's own calls to it have failed in a row since this check: not ready, whatever it said then
    return dict(st, state="unreach", was=st.get("state"), plain=dn, unanswered=True) if dn else st


def put_status(name, st):
    # A check that could not read the facts keeps the last ones: on 2026-12-04 one after an AWS restart wrote games_dir null and 8 games restarted empty
    CACHE.mkdir(parents=True, exist_ok=True)
    old = status(name)
    st = dict(st, **{k: old[k] for k in ("kit_dir", "games_dir", "cores", "ram_gb") if st.get(k) is None and old.get(k) is not None})
    tmp = CACHE / (safe(name) + ".check.json.tmp")
    tmp.write_text(json.dumps(st, indent=1), encoding="utf-8")
    os.replace(tmp, CACHE / (safe(name) + ".check.json"))


def where(game):
    """gm_place.where: the machine that holds this game's folder and working files, or None."""
    return __import__("gm_place").where(game)


def offer(game, name):
    """gm_place.offer: None when an added machine may take this game's step now, else why not."""
    return __import__("gm_place").offer(game, name)


if __name__ == "__main__":  # an agent's look at the list (read only): py -3.12 gm_hosts.py
    print(json.dumps([dict(m, status=status(m["name"])["state"]) for m in every()], indent=1))
