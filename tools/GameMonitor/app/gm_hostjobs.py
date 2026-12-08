"""Game Monitor: "Check this machine" and "Set it up" for a machine he added (gm_hosts.py), the routes of the Machines page's
Add a machine card, and the same functions as a command line for agents (the route his buttons take, nothing else):
  py -3.12 tools/GameMonitor/app/gm_hostjobs.py list
  py -3.12 tools/GameMonitor/app/gm_hostjobs.py add --name aws --host aws [--kit DIR] [--games DIR]
  py -3.12 tools/GameMonitor/app/gm_hostjobs.py check aws        (read only on that machine; under CHECK_S seconds)
  py -3.12 tools/GameMonitor/app/gm_hostjobs.py setup aws        (starts the tracked set-up, or shows the one already going)
  py -3.12 tools/GameMonitor/app/gm_hostjobs.py remove aws       (the entry only)
  py -3.12 tools/GameMonitor/app/gm_hostjobs.py autostop aws on|off   (shut it down when a run finishes)
  py -3.12 tools/GameMonitor/app/gm_hostjobs.py space aws        (free GB and the size of each game folder there, read now over ssh)
  py -3.12 tools/GameMonitor/app/gm_hostjobs.py bring-back GAME --from aws [--clear]   (the results back here as a tracked run; --clear then deletes the game's folder there)
  py -3.12 tools/GameMonitor/app/gm_hostjobs.py idle aws 10|off       (a rented machine shuts itself down after that many idle minutes)
  (add --cloud: a rented cloud server, so both start on; --idle N|off sets its idle minutes, 10 unless given)
Both buttons run tools/AutoOnboard/machine_setup.py --host <ssh nickname> --check / --install (GM_MACHINE_SETUP names a stand-in
for checks). The check runs in a background thread and its answer is cached (gm_hosts.status); the set-up is a detached run under
gm_runner.py (heartbeat, time limit, end record), its state and log in GM_DATA/machines, so a page reload or a restart of the app
finds it again and a second press shows it instead of starting another. Each prints "step N of M: ..." lines and a last line
VERDICT {json} with ready, missing, free_gb, cores, ram_gb, kit_dir, games_dir and plain (one sentence for a novice).

Nearest existing: gm_runs.py start (a step's detached run under gm_runner.py) - its records are keyed by game and step, write their log
into a game's .work and hold a machine under the one-game-per-machine lock; a machine's own set-up has no game, so it keeps its own
two files beside the machine's entry and reuses gm_runner.py unchanged. gm_remote.ssh is one bounded ssh call with a script; here the
set-up tool makes its own calls, so this only starts it and reads its lines.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gm_hosts  # noqa: E402

HERE = Path(__file__).resolve().parent
KIT = HERE.parents[2]
CHECK_S = 270  # a check is read only; machine_setup.py allows its first ssh call 120 s and tries a timed-out one once more
SETUP_S = 2800  # each --install invocation ends within 45 minutes (machine_setup.py's own bound); this is the backstop
STEP = re.compile(r"step (\d+) of (\d+): (.*)")
CHECKING = {}  # machine name -> when its check started (this process only: a check is short)
OFF = "Can't reach this machine: it may be switched off, or its address changed."
AGAIN = " If it is off, start it; otherwise check that ssh %s works in a terminal. Then press Check this machine again."
WARM = ("The machine is on, but it is still warming up after its start, so the check ran out of time. "
        "Wait a minute, then press Check this machine again.")
SLOW = "check-timeout"  # check(): machine_setup.py gave no answer within CHECK_S (its ssh calls fail in seconds when the machine is off)
UNREACH = ("could not resolve", "timed out", "connection refused", "no route", "connection closed", "permission denied", "host key")


def tool():
    return Path(os.environ.get("GM_MACHINE_SETUP") or KIT / "tools" / "AutoOnboard" / "machine_setup.py")


def _need(name):
    m = gm_hosts.get(name)
    if not m or m["builtin"]:
        raise ValueError("Only a machine you added is checked or set up here.")
    if not tool().is_file():
        raise ValueError("The set-up tool (tools/AutoOnboard/machine_setup.py) is not in this copy of the kit yet.")
    return m


def _rec(m):
    """The machine record's own folders for the set-up tool (a Windows machine: its tools are looked for around the kit folder he gave it,
    not under a fixed layout). Nothing while he left the defaults: the check then names that machine's own layout (gm_hosts._seen)."""
    typed = [(k, m.get(k)) for k, d in (("kit", gm_hosts.KIT_DIR), ("games", gm_hosts.GAMES_DIR)) if m.get(k) and m[k].lower() != d.lower()]
    return [x for k, v in typed for x in ("--" + k, v)] if m.get("os") != "linux" else []


def verdict(lines):
    """The VERDICT json of a run's output lines, or None."""
    for ln in reversed(lines):
        if ln.startswith("VERDICT "):
            try:
                return json.loads(ln[8:])
            except ValueError:
                return None
    return None


def state_of(v, name, raw=""):
    """The cached status from a VERDICT (or from what ssh said when there was none)."""
    if v is None:
        if raw == SLOW:
            return {"state": "warming", "plain": WARM, "missing": [], "detail": "no answer within %d s" % CHECK_S, "at": time.time()}
        low = raw.lower()
        plain = (OFF if any(k in low for k in UNREACH) else "The check gave no answer.") + AGAIN % gm_hosts.host_of(name)
        return {"state": "unreach", "plain": plain, "missing": [], "detail": raw.strip()[-400:], "at": time.time()}
    plain = str(v.get("plain") or "")
    if v.get("unreachable") == "warming" or v.get("warming"):  # ssh answered: on, only slow after its start
        keep = ("missing", "optional", "free_gb", "cores", "ram_gb", "kit_dir", "games_dir", "idle_stop_minutes")
        return dict({k: v.get(k) for k in keep}, state="warming", plain=WARM, at=time.time())
    st = "ready" if v.get("ready") else "unreach" if v.get("unreachable") or "reach" in plain.lower() else "setup"
    if st == "unreach" and v.get("unreachable") in (None, "timeout", "refused"):  # switched off is the usual case: not an error
        plain = OFF + AGAIN % gm_hosts.host_of(name)
    elif st == "unreach":  # an unknown name or a refused key: machine_setup.py's own sentence says which
        plain += AGAIN % gm_hosts.host_of(name)
    elif v.get("installing"):  # machine_setup.py's sentence is for its command line
        plain = "Setting it up is still going on the machine. Press Set it up to follow it."
    elif st == "setup":
        plain = plain.replace("Run it again to retry", "Press Set it up to try again")
        plain += "" if "Set it up" in plain else " Press Set it up."
    if v.get("reboot_needed"):
        plain += " One installer asks for a restart of that machine: restart it, then press Check this machine."
    keep = ("missing", "optional", "free_gb", "cores", "ram_gb", "kit_dir", "games_dir", "idle_stop_minutes")
    return dict({k: v.get(k) for k in keep}, state=st, plain=plain, at=time.time())


def check(name):
    """Runs --check now (read only on that machine) and caches its answer. Returns the status."""
    m = _need(name)
    try:
        r = subprocess.run([sys.executable, "-I", str(tool()), "--host", m["host"], *_rec(m), "--check"] + (["--aws-cli"] if m.get("disc_bucket") else []), capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=CHECK_S, cwd=str(KIT), creationflags=0x08000000 if os.name == "nt" else 0)
        out, raw = r.stdout.splitlines(), (r.stderr or "") + (r.stdout or "")
    except subprocess.TimeoutExpired:
        out, raw = [], SLOW
    st = state_of(verdict(out), name, raw)
    st["timing"] = _timing(out)  # each ssh call's and each probe's seconds (machine_setup.py's TIMING line)
    gm_hosts.put_status(name, st)
    _idle_follow(m, st)
    if st.get("state") in ("ready", "setup", "warming"):  # it answered his check: the app's count of unanswered calls ends (gm_reach.py)
        __import__("gm_reach").answered(m["host"])
    if st.get("state") == "ready" and m.get("disc_bucket"):  # the bucket's discs, listed by the server (gm_srvbatch, gm_bucket.in_bucket)
        try:
            __import__("gm_bucket").listing(name)
        except Exception:  # noqa: BLE001 - the last list stays
            pass
    return st


IDLE_FIX = set()  # machines whose idle shutdown is being set again now (one at a time each)


def _idle_follow(m, st):
    """A rented machine he added whose check reports another idle shutdown than its record asks for gets it set again, in the
    background. Before this the setting was sent once, at Add, and lost when that call failed: LinuxProof, 2026-12-05, was added
    with 15 minutes before its address was known (Server settings came after) and ran all night with idle_stop_minutes null."""
    want = m.get("idle_stop_minutes") or None
    if not m.get("cloud") or st.get("state") not in ("ready", "setup", "warming") or st.get("idle_stop_minutes") == want or m["name"] in IDLE_FIX:
        return
    IDLE_FIX.add(m["name"])

    def go():
        try:
            _quiet(idle_stop, m["name"], want)
        finally:
            IDLE_FIX.discard(m["name"])
    threading.Thread(target=go, daemon=True).start()


def _timing(lines):
    for ln in reversed(lines):
        if ln.startswith("TIMING "):
            try:
                return json.loads(ln[7:])
            except ValueError:
                return None
    return None


def check_start(name):
    """The page's Check this machine: in the background (the page asks again until it ends)."""
    _need(name)
    gm_hosts._ro()
    if name not in CHECKING:
        CHECKING[name] = time.time()

        def go():
            try:
                check(name)
                _quiet(__import__("gm_space").check, name)  # the games on it and the free space come with the check
            except (OSError, ValueError) as e:
                gm_hosts.put_status(name, {"state": "unreach", "plain": "The check could not run: %s" % e, "missing": [], "at": time.time()})
            finally:
                CHECKING.pop(name, None)
        threading.Thread(target=go, daemon=True).start()
    return info()


def _files(name):
    base = gm_hosts.CACHE / gm_hosts.safe(name)
    return Path(str(base) + ".setup.state.json"), Path(str(base) + ".setup.log"), Path(str(base) + ".setup.json")


def setup_view(name):
    """{running, steps [lines], now (the last step line), verdict, started, ended} of the newest set-up, or None."""
    sp, lp, rp = _files(name)
    try:
        rec = json.loads(rp.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    try:
        st = json.loads(sp.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        st = {}
    try:
        lines = lp.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        lines = []
    ended = st.get("ended")
    running = not ended and time.time() - (st.get("beat") or rec["started"]) < 60
    steps = [ln.strip() for ln in lines if STEP.search(ln)]
    v = verdict(lines)
    if ended and not rec.get("applied"):  # its end decides the machine's status once
        gm_hosts.put_status(name, state_of(v, name, "\n".join(lines[-20:])))
        rec["applied"] = True
        rp.write_text(json.dumps(rec), encoding="utf-8")
    return {"running": running, "steps": steps[-40:], "now": steps[-1] if steps else "", "verdict": v, "started": rec["started"], "ended": ended,
            "lost": not ended and not running, "rc": st.get("rc"), "log": str(lp)}


def setup_start(name):
    """His Set it up: a detached, bounded run of --install. Pressed again while it runs: the same run is shown, nothing new starts.
    The tool attaches to an install already going on that machine, so a press after a restart is safe too."""
    __import__("gm_update").gate()  # an update being applied: nothing new starts until the app is back (gm_update.py)
    m = _need(name)
    gm_hosts._ro()
    with gm_hosts.LOCK:
        cur = setup_view(name)
        if cur and cur["running"]:
            return cur
        sp, lp, rp = _files(name)
        gm_hosts.CACHE.mkdir(parents=True, exist_ok=True)
        tmp = gm_hosts.DATA / "tmp" / "machine-setup"
        tmp.mkdir(parents=True, exist_ok=True)
        for p in (sp, lp):
            p.unlink(missing_ok=True)
        argv = [sys.executable, str(HERE / "gm_runner.py"), str(sp), str(lp), str(SETUP_S), "TEMP=%s" % tmp, "TMP=%s" % tmp, "PYTHONUNBUFFERED=1",
                "--", sys.executable, "-I", str(tool()), "--host", m["host"], *_rec(m), "--install"] + (["--aws-cli"] if m.get("disc_bucket") else [])
        p = subprocess.Popen(argv, cwd=str(KIT), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             creationflags=(0x00000008 | 0x00000200 | 0x00004000) if os.name == "nt" else 0)  # detached, no window, below normal
        rp.write_text(json.dumps({"pid": p.pid, "started": time.time(), "host": m["host"], "applied": False}), encoding="utf-8")
    return setup_view(name)


def info():
    """The Machines page's list: every machine with its status (cached; nothing is asked of a machine here)."""
    out = []
    for m in gm_hosts.every():
        row = {k: m.get(k) for k in ("name", "host", "kit", "games", "builtin", "added", "cloud", "stop_when_done", "idle_stop_minutes")}
        if not m["builtin"]:  # the folders the route uses there (gm_hosts.kit_of / games_of: a default left as it was follows the machine)
            row.update(kit=gm_hosts.kit_of(m), games=gm_hosts.games_of(m), status=gm_hosts.status(m["name"]), setup=setup_view(m["name"]), checking=m["name"] in CHECKING, idle=_read(m["name"], "idle"),
                       stopped=_read(m["name"], "autostop").get("line", ""))
        out.append(row)
    return {"machines": out, "tool": tool().is_file(), "defaults": {"kit": gm_hosts.KIT_DIR, "games": gm_hosts.GAMES_DIR}}


def idle_line(minutes):
    return "Shuts down after %d idle minutes." % minutes if minutes else "Stays on until you stop it."


def idle_stop(name, minutes):
    """machine_setup.py --host <alias> --idle-stop <minutes>|off (minutes None: off), then a check so the card shows what the machine says."""
    m = _need(name)
    try:
        r = subprocess.run([sys.executable, "-I", str(tool()), "--host", m["host"], *_rec(m), "--idle-stop", str(minutes) if minutes else "off"], capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=2 * CHECK_S, cwd=str(KIT), creationflags=0x08000000 if os.name == "nt" else 0)
        raw, v = ((r.stdout or "") + (r.stderr or "")).strip(), verdict((r.stdout or "").splitlines())
        ok = bool(v) and v.get("idle_stop_minutes") == (minutes or None)  # what the machine reports, not the exit code (1 while not set up)
    except subprocess.TimeoutExpired:
        ok, raw = False, "no answer within %d s" % (2 * CHECK_S)
    plain = idle_line(minutes) if ok else "This could not be %s on the machine: %s" % ("set" if minutes else "turned off", raw[-300:] or "no answer")
    st = {"minutes": minutes, "ok": ok, "plain": plain, "at": time.time()}
    (gm_hosts.CACHE / (gm_hosts.safe(name) + ".idle.json")).write_text(json.dumps(st), encoding="utf-8")
    if ok:
        _quiet(check, name)
    return st


def idle_route(d):
    """His "Shut this machine down when idle" tick or minutes: saved, then applied on the machine in the background."""
    name = str(d.get("name", ""))
    n = gm_hosts.set_idle(name, d.get("minutes"))
    (gm_hosts.CACHE / (gm_hosts.safe(name) + ".idle.json")).unlink(missing_ok=True)
    threading.Thread(target=lambda: _quiet(idle_stop, name, n), daemon=True).start()
    return dict(info(), said="%s: %s It is being set on the machine now." % (name, idle_line(n)))


def autostop_route(d):
    """His tick of "Shut this machine down when a run finishes": saved. (Shutting down when idle is its own tick: idle_route.)"""
    import gm_autostop
    name, on = str(d.get("name", "")), bool(d.get("on"))
    gm_hosts.set_stop(name, on)
    gm_autostop.turned(name, on)
    return dict(info(), said=("%s will be shut down when a run there finishes." if on else "%s stays on after a run.") % name)


def _quiet(f, *a):
    try:
        f(*a)
    except (OSError, ValueError) as e:
        print("Game Monitor: %s" % e, flush=True)


def add_route(d):
    """His Add a machine: saved, then checked at once (a check that cannot run says why on the machine's card, the entry stays)."""
    m = gm_hosts.add(d.get("name"), d.get("host"), d.get("kit"), d.get("games"), bool(d.get("cloud")), bool(d.get("stop", d.get("cloud"))),
                     d.get("idle", gm_hosts.IDLE_DEFAULT), d.get("os") or "windows", d.get("user") or "")
    if m.get("stop_when_done"):
        __import__("gm_autostop").turned(m["name"], True)
    if m.get("idle_stop_minutes"):
        threading.Thread(target=lambda: _quiet(idle_stop, m["name"], m["idle_stop_minutes"]), daemon=True).start()
    try:
        return dict(check_start(m["name"]), said="Added %s. Checking it now." % m["name"])
    except ValueError as e:
        return dict(info(), said="Added %s. %s" % (m["name"], e))


def _read(name, kind):
    try:
        return json.loads((gm_hosts.CACHE / ("%s.%s.json" % (gm_hosts.safe(name), kind))).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def register(gm_routes):
    __import__("gm_space").register(gm_routes)
    gm_routes.GET["/api/hosts"] = lambda q: info()
    gm_routes.POST["/api/hosts/add"] = add_route
    gm_routes.POST["/api/hosts/check"] = lambda d: check_start(str(d.get("name", "")))
    gm_routes.POST["/api/hosts/setup"] = lambda d: (setup_start(str(d.get("name", ""))), info())[1]
    gm_routes.POST["/api/hosts/autostop"] = autostop_route
    gm_routes.POST["/api/hosts/idle"] = idle_route
    gm_routes.POST["/api/hosts/remove"] = lambda d: dict(info(), said=gm_hosts.remove(str(d.get("name", ""))))


def main():
    ap = argparse.ArgumentParser(description="The Game Monitor's machines, by the same functions as the Machines page.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    a = sub.add_parser("add")
    a.add_argument("--name", required=True)
    a.add_argument("--host", required=True)
    a.add_argument("--kit", default="")
    a.add_argument("--games", default="")
    a.add_argument("--cloud", action="store_true", help="a rented cloud server: shut it down when a run finishes and when idle")
    a.add_argument("--idle", default=str(gm_hosts.IDLE_DEFAULT), help="with --cloud: idle minutes before it shuts itself down (5 to 120), or off")
    a.add_argument("--os", default="windows", choices=("windows", "linux"), help="its system: linux for an Ubuntu server (machine_setup.sh)")
    a.add_argument("--user", default="", help="its ssh user when your ssh settings name another (an Ubuntu server: ubuntu)")
    a.add_argument("--no-stop", action="store_true", help="with --cloud: do not shut it down when a run finishes")
    a = sub.add_parser("idle")
    a.add_argument("name")
    a.add_argument("minutes", help="5 to 120, or off")
    a = sub.add_parser("autostop")
    a.add_argument("name")
    a.add_argument("on", choices=("on", "off"))
    sub.add_parser("space").add_argument("name")
    a = sub.add_parser("bring-back")
    a.add_argument("game")
    a.add_argument("--from", dest="machine", required=True)
    a.add_argument("--clear", action="store_true", help="after the checks, delete the game's folder on that machine (your explicit request)")
    for c in ("check", "setup", "remove"):
        sub.add_parser(c).add_argument("name")
    a = ap.parse_args()
    try:
        if a.cmd == "list":
            for m in info()["machines"]:
                s = m.get("status") or {}
                print("%-12s ssh %-10s %s%s" % (m["name"], m["host"], s.get("plain", "built in") if not m["builtin"] else "built in",
                                                ("  [set-up: %s]" % ((m.get("setup") or {}).get("now") or "starting")) if (m.get("setup") or {}).get("running") else ""))
        elif a.cmd == "add":
            m = gm_hosts.add(a.name, a.host, a.kit, a.games, a.cloud, False if a.no_stop else None, a.idle, a.os, a.user)
            print("Added %s. %s" % (m["name"], check(m["name"])["plain"]))
            if m["stop_when_done"]:
                __import__("gm_autostop").turned(m["name"], True)
            if m["idle_stop_minutes"]:
                print(idle_stop(m["name"], m["idle_stop_minutes"])["plain"])
        elif a.cmd == "autostop":
            print(autostop_route({"name": a.name, "on": a.on == "on"})["said"])
        elif a.cmd == "idle":
            print(idle_stop(a.name, gm_hosts.set_idle(a.name, a.minutes))["plain"])
        elif a.cmd == "space":
            sp = __import__("gm_space")
            c = sp.check(a.name)
            print(c["error"] if c.get("error") else "%s: %s GB free of %s GB%s" % (a.name, c["free_gb"], c["total_gb"], " (some sizes cut short)" if c["partial"] else ""))
            for r in sp.info(a.name)["games"]:
                print("  %-28s %6.1f GB  %s" % (r["name"], r["gb"], r["where"]))
        elif a.cmd == "bring-back":
            sp = __import__("gm_space")
            if not sp.get(a.machine):
                sp.check(a.machine)
            r = sp.bring(a.game, a.machine, a.clear, a.clear)  # the flag is the explicit request
            print("Started (%s): %s" % (r["id"], r["shown"]))
        elif a.cmd == "check":
            print(check(a.name)["plain"])
        elif a.cmd == "setup":
            v = setup_start(a.name)
            print("Set-up running since %s: %s (log %s)" % (time.strftime("%H:%M", time.localtime(v["started"])), v["now"] or "starting", v["log"]))
        else:
            print(gm_hosts.remove(a.name))
    except ValueError as e:
        sys.exit(str(e))


if __name__ == "__main__":
    main()
