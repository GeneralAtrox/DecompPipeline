"""The Game Monitor driven from outside, as his page drives it: a private copy of the app from this kit, its HTTP routes, and each
step's answer said as pass / fault (first error) / edge (a named kit gap). Shared by tools/gm.py (the agents' CLI) and
tools/route_check.py (the route from a fresh disc).

The copy runs tools/GameMonitor/app/server.py with no browser, under its own data folder (GM_DATA), so it never touches his app's
folder (.work/gm-save/wt) or closes his copy (gm_retire closes only copies on the same data folder). The steps write what they always
write: the tool's verdicts and logs in the game's own .work, which his app reads too. The copy stays up between commands (its pid and
port in <data>/cli_server.json, bounded by --seconds) and is reused; `gm stop` ends it.

Nearest existing: gm_auto.py - the app's own whole-route runner; it calls gm_steps inside the app, so it can't prove the HTTP routes,
the wizard or the settings his clicks go through, and it can't be scripted from an agent's shell.
"""
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

KIT = Path(__file__).resolve().parents[1]
APP = KIT / "tools" / "GameMonitor" / "app"
_KIT = Path(__file__).resolve().parents[1]
_DP = Path(*_KIT.parts[:_KIT.parts.index(".work")]) if ".work" in _KIT.parts else _KIT  # the main checkout
HIS_APP = Path(os.environ.get("ROUTE_CHECK_APP") or _DP / ".work" / "gm-save" / "wt")  # read only, never written
STEPS = {0: "Onboard", 1: "Raw C (translate and judge)", 2: "Boot to main menu", 3: "Nativiser report", 5: "Go-live checks", 6: "60 fps check", 7: "Release"}
NAMES = {"onboard": 0, "rawc": 1, "raw-c": 1, "translate": 1, "boot": 2, "nativiser": 3, "golive": 5, "go-live": 5, "timing": 6, "release": 7}
POLL = 20
sys.path[:0] = [str(KIT / "tools" / "AutoOnboard"), str(KIT / "tools")]
import onboard_support  # noqa: E402


class Fault(Exception):
    def __init__(self, step, first):
        super().__init__(first)
        self.step, self.first = step, first


class Unfinished(Fault):
    """A step still running at its press limit: not a fault (no fixer); the route presses it again, which resumes it, until its
    total limit (Dynamite Cop's Raw C on laptop2, 2026-12-07: 5,790 functions take about 5 to 7 hours)."""


class Spent(Fault):
    """The route's total limit is reached: the check's own state, so no fixer starts and clean() still runs."""


def his_settings():
    return json.loads((HIS_APP / "machines.local.json").read_text(encoding="utf-8"))


def same_settings():
    """The kit's own machines.local.json must be his app's, byte for byte (git-ignored; copied in when absent)."""
    kit_cfg, his_cfg = KIT / "machines.local.json", HIS_APP / "machines.local.json"
    if not kit_cfg.exists():
        kit_cfg.write_bytes(his_cfg.read_bytes())
    elif kit_cfg.read_bytes() != his_cfg.read_bytes():
        raise Fault("setup", "this kit's machines.local.json differs from his app's (%s), so the run would not be his" % his_cfg)


class App:
    def __init__(self, data, settings):
        self.data, self.settings, self.port, self.pid = Path(data), Path(settings), None, None

    def start(self, seconds=6 * 3600):
        same_settings()
        self.data.mkdir(parents=True, exist_ok=True)
        f = self.data / "cli_server.json"
        try:
            s = json.loads(f.read_text(encoding="utf-8"))
            self.port, self.pid = s["port"], s["pid"]
            self.call("/api/world")
            return self
        except (OSError, ValueError, KeyError, Fault):
            self.port = None
        env = dict(os.environ, GM_DATA=str(self.data), GM_SETTINGS=str(self.settings), PYTHONUNBUFFERED="1")
        env.pop("GM_READONLY", None)
        log = self.data / "server.log"
        with open(log, "w", encoding="utf-8") as out:
            p = subprocess.Popen([sys.executable, "server.py", "--port", "8790", "--no-browser", "--seconds", str(seconds)], cwd=str(APP), env=env,
                                 stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, creationflags=0x08000000 | 0x00000200)
        end = time.time() + 120
        while time.time() < end:
            m = re.search(r"running at http://127\.0\.0\.1:(\d+)/", log.read_text(encoding="utf-8", errors="replace"))
            if m:
                self.port, self.pid = int(m.group(1)), p.pid
                f.write_text(json.dumps({"port": self.port, "pid": p.pid}), encoding="utf-8")
                return self
            if p.poll() is not None:
                break
            time.sleep(1)
        raise Fault("setup", "the Game Monitor did not start: " + " | ".join(log.read_text(errors="replace").splitlines()[-3:]))

    def stop(self):
        if self.pid:
            subprocess.run(["taskkill", "/PID", str(self.pid), "/T", "/F"], capture_output=True)  # the copy this tool started, by its PID
        try:
            (self.data / "cli_server.json").unlink()
        except OSError:
            pass

    def call(self, path, body=None):
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (self.port, path), data=None if body is None else json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json", "X-GM": "1"}, method="GET" if body is None else "POST")  # the page's own header
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raise Fault("app", "%s answered %s: %s" % (path, e.code, e.read().decode("utf-8", "replace")[:300]))
        except urllib.error.URLError as e:
            raise Fault("app", "%s: the app did not answer (%s)" % (path, e.reason))

    def game(self, key):
        """A game of his list by id, name or folder name (case ignored)."""
        k = str(key).lower()
        gs = self.call("/api/world")["games"]
        g = next((g for g in gs if k in (g["id"].lower(), g["name"].lower(), Path(g.get("dir") or "-").name.lower())), None)
        if not g:
            raise Fault("setup", "no game called %s in his list" % key)
        return g

    def info(self, gid, step):
        return self.call("/api/run/%s?step=%d" % (gid, step))

    def wait(self, gid, step, deadline):
        """Until the step's run (and for Raw C its chain) has ended; then the step's answer as his page has it."""
        while True:
            i = self.info(gid, step)
            going = i.get("active") or (step == 1 and (i.get("chain") or {}).get("on")) or (i.get("wait") or {}).get("line")
            if not going and i.get("last"):
                return i
            if time.time() > deadline:
                self.call("/api/run/stop", {"gid": gid, "step": step})
                chain = (i.get("chain") or {}).get("line") or (i.get("wait") or {}).get("line") or ""
                raise Unfinished(STEPS[step], ("still running at the press limit; stopped, to resume " + str(chain)[:160]).strip())
            time.sleep(POLL)

    def press(self, gid, step, machine, con, deadline):
        """His press of the step's button on that machine (empty: the first machine the step offers), then its verdict."""
        i = self.info(gid, step)
        if not i.get("ok"):
            e = edge_of_off(con, step, i)
            if e:
                return e
            raise Fault(STEPS[step], "the button is off: " + i.get("why", ""))
        m = machine or next((p["m"] for p in i["picks"] if p.get("ok")), "")
        p = next((p for p in i["picks"] if p["m"] == m), None)
        if not p or not p.get("ok"):
            raise Fault(STEPS[step], "%s is not offered: %s" % (m or "no machine", (p or {}).get("why") or "not listed"))
        self.call("/api/run/start", {"gid": gid, "machine": m, "step": step, "helpers": [], "keep_on": 0})
        return judge(step, self.wait(gid, step, deadline))

    def prompt(self, gid, step, text):
        """The copyable note his Get an agent to fix it button makes for this problem."""
        return self.call("/api/prompt", {"type": "problem", "text": text, "gid": gid, "step": step, "notes": []}).get("text", "")


def first_error(i):
    last = i.get("last") or {}
    bad = next((x for x in last.get("stages") or [] if x["status"] in ("error", "partial")), None)
    tail = [ln for ln in last.get("tail") or [] if ln.strip()]
    msg = "%s: %s" % (bad["stage"], bad["message"]) if bad else "run %s" % last.get("state")
    return (msg + ("" if bad else " | " + (tail[-1] if tail else "no log line")))[:400]


def judge(step, i):
    """(verdict, text) from the step's answer as his page has it."""
    last = i.get("last") or {}
    sts = [x for x in last.get("stages") or [] if not x.get("extra")]
    done = last.get("state") == "finished" and bool(sts) and all(x["status"] in ("ok", "not-applicable") for x in sts)
    if step == 1:
        ch = i.get("chain") or {}
        if ch.get("why") == "done":
            return "pass", i.get("result") or "the conversion finished"
        return "fault", ("chain ended: %s %s" % (ch.get("why"), ch.get("say") or "")).strip() + " | " + first_error(i)
    pf = i.get("plain_fail") if step == 2 else None
    if pf:
        return ("edge" if pf.get("edge") else "fault"), pf["say"] + ("" if pf.get("edge") else " | " + pf["tech"][:300])
    if done:
        return "pass", {0: "all six onboarding stages done", 2: "it built and booted headless (the main menu itself is his to see)"}.get(step, "done")
    return "fault", first_error(i)


def edge_of_off(con, step, i):
    """A step whose button is off because the kit has not built it for this console is an edge, not a fault."""
    e = onboard_support.not_built(con, {1: "translate", 2: "boot"}.get(step, ""))
    return ("edge", onboard_support.plain(con, e)) if e and i.get("job") in ("console", "edge") else None


def con_key(console):
    return {"dreamcast": "dreamcast", "saturn": "saturn", "segasaturn": "saturn", "gamecube": "gamecube", "xbox 360": "xbox360",
            "xbox360": "xbox360", "xbox": "xbox"}.get(str(console).lower(), str(console).lower())


def edge_id(con, step, text):
    """The support.json row id an edge verdict names (for the Route: line)."""
    rows = onboard_support.console(con).get("edges", [])
    return next((e["id"] for e in rows if e.get("gap") and e["gap"] in text), "%s-%s-not-built" % (con, {1: "translate", 2: "boot"}.get(step, step)))


def git(*args):
    try:
        return subprocess.run(["git", "-C", str(KIT), *args], capture_output=True, text=True, timeout=60).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return "?"
