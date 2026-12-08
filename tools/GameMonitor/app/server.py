"""Game Monitor helper (slice 1): serves the page and a small JSON API on 127.0.0.1 only. Runs nothing; reads games, keeps the fix queue.

Nearest existing: tools/GameMonitor/mockup (screens only, no data or disk) - this is the helper that gives them real data.
Usage: py -3.12 server.py [--port 8765] [--no-browser] [--seconds N]   (--seconds stops it by itself, for checks)
"""
import argparse
import json
import os
import re
import sys
import threading
import time
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))
if __name__ == "__main__" and not os.environ.get("GM_CHILD"):  # the app folder's own copy runs under its updater (gm_upsup.py)
    import gm_upsup
    if gm_upsup.wanted():
        sys.exit(gm_upsup.supervise(sys.argv[1:]))
import gm_agents
import gm_auto
import gm_chain
import gm_autoset
import gm_autoview  # noqa: F401 (its routes register themselves)
import gm_playbook
import gm_data
import gm_boot
import gm_funcs
import gm_golive
import gm_hostjobs
import gm_spot
import gm_jobs
import gm_remote
import gm_nativiser
import gm_routes
import gm_onboard
import gm_rawc
import gm_runs
import gm_prompt
import gm_queue
import gm_release
import gm_timing
import gm_trrun  # noqa: F401 (its translator routes register themselves)
import gm_states
import gm_visible
import gm_wait  # noqa: E402
import gm_wizard

WEB = Path(__file__).resolve().parent / "web"
TYPES = {".html": "text/html", ".js": "text/javascript", ".css": "text/css"}
CACHE = {"t": 0, "d": None}


def world():
    if time.time() - CACHE["t"] > 5:  # the folders are re-read at most every 5 seconds
        CACHE["d"], CACHE["t"] = gm_data.load(), time.time()
    return CACHE["d"]


def prompt_for(it):
    w = world()
    game = next((g for g in w["games"] if g["id"] == it.get("gid")), None)
    con = next((c for c in w["consoles"] if c["name"] == it.get("con")), None)
    if not con and it.get("con"):  # a console nothing is listed for yet (waiting on console support)
        con = {"name": it["con"], "path": "not recorded yet (no folder for this console)", "locations": ""}
    if it.get("pb") and gm_playbook.load(it["pb"]):  # an item the automatic run made: its playbook is its prompt (also for his own Start an agent)
        return gm_playbook.fill(gm_playbook.load(it["pb"]), it, game, it.get("pbx") or {}, 0, [])
    return gm_prompt.build(it, game, con)


def game_of(gid):
    g = next((g for g in world()["games"] if g["id"] == gid), None)
    if not g:
        raise ValueError("no such game")
    return g


from gm_steps import LABELS, MODS, launch, run_info, start_run  # noqa: E402,F401 (the run buttons; moved out so this file stays short)


def with_log(d):
    """A report or answer about a game he started from the page (steps 3 and 6) carries that game's log path (for the agent's prompt)."""
    try:
        if d.get("gid") and str(d.get("step")) in ("2", "5", "6") and not d.get("log"):
            lg = gm_visible.log_now(game_of(str(d["gid"])))
            return dict(d, log=lg) if lg else d
    except ValueError:
        pass
    return d


def with_state(d):
    """A report's linked save state: a file NAME from the game's own save-state folder (listed by the helper), turned into its path here."""
    if not d.get("state"):
        return d
    st = next((x["path"] for x in gm_visible.states(game_of(str(d.get("gid", "")))) if x["name"] == d["state"]), None)
    if not st:
        raise ValueError("That save state is not in the game's save-state folder.")
    return dict(d, state=st)


gm_routes.GAME = game_of
gm_routes.GAMES = lambda: world()["games"]
gm_hostjobs.register(gm_routes)  # the Machines page's Add a machine, Check and Set it up
gm_spot.register(gm_routes)  # the AWS take-back watcher: its tick on the Machines page and the notes (gm_spot.py)
__import__("gm_cloudcost").register(gm_routes)  # a rented server's Start / Stop, its cost and its queue of games (gm_cloud.py, gm_srvqueue.py)


def agent_task(qid):
    """(item, its prompt, the folder its agent starts in) for gm_agents.py, or None."""
    it = gm_queue.ITEMS.get(qid)
    if not it:
        return None
    w = world()
    game = next((g for g in w["games"] if g["id"] == it.get("gid")), None)
    con = next((c for c in w["consoles"] if c["name"] == it.get("con")), None)
    return it, prompt_for(it), gm_agents.project_dir(it, game, con)


gm_agents.TASK = agent_task
gm_routes.GET["/api/agents"] = lambda q: gm_agents.info()
gm_routes.POST["/api/agents/start"] = lambda d: (gm_agents.start_window(str(d.get("q", ""))), gm_agents.info())[1]
gm_routes.POST["/api/agents/sweep"] = lambda d: (gm_agents.start_sweep([i["id"] for i in gm_queue.waiting()]), gm_agents.info())[1]
gm_routes.POST["/api/agents/stop"] = lambda d: (gm_agents.stop(), gm_agents.info())[1]


def translator_get(gid, qs):
    """The translator page's data (read only): ?ws=&f=all|p|f|j|n&q=&page=&sq=&ids=1."""
    one = lambda k, d="": (qs.get(k) or [d])[0]
    return gm_funcs.info(game_of(gid), one("ws") or None, one("f", "all"), one("q"), int(one("page", "0") or 0), 100, int(one("sq", "-1") or -1), one("ids") == "1")


def translator_queue(d):
    """Only on his click: ONE fix queue item listing exactly the functions he ticked (the prompt comes from the one template)."""
    g, addrs = game_of(str(d.get("gid", ""))), [str(a) for a in d.get("addrs", [])]
    t = gm_funcs.load(next(w["path"] for w in gm_funcs.workspaces(g) if w["name"] == d.get("ws")))
    pos = {a: i for i, a in enumerate(t["addrs"])}
    ks = sorted({pos[a] for a in addrs if a in pos})
    if not ks:
        raise ValueError("tick at least one function first")
    fns = ["%s (Function %d, %s)" % (t["addrs"][k], k + 1, gm_funcs.STATE[t["s"][k]]) for k in ks]
    args = {"type": "problem", "gid": g["id"], "step": 1, "fns": fns, "text":
            "Make the translator translate %d function%s of %s so %s the judge" % (len(ks), "" if len(ks) == 1 else "s", g["name"], "it passes" if len(ks) == 1 else "they pass")}
    if d.get("draft"):  # Copy prompt before it is on the queue: the same template, nothing is saved
        return {"text": prompt_for(dict(args, notes=[d["note"]] if str(d.get("note", "")).strip() else [], id=""))}
    it = gm_queue.create(args)
    if str(d.get("note", "")).strip():
        gm_queue.act(it["id"], "note", d["note"])
    return gm_queue.ITEMS[it["id"]]


def wizard_post(u, d):
    """The wizard's POST routes (small, so server.py stays short). Returns the JSON answer or None when u is not a wizard route."""
    if u == "/api/wizard/prompt":  # the research prompt for a console that is not supported
        return {"text": prompt_for({"type": "research", "text": gm_wizard.task_text(d.get("console", ""), d.get("form")), "con": d.get("console", ""), "notes": [], "id": ""})}
    if u == "/api/wizard/save":
        w = gm_wizard.save_waiting(d.get("console"), d.get("form"))
        if d.get("queue") and not w["task"]:
            return wizard_queue(w["id"])
        return w
    if u == "/api/wizard/queue":
        return wizard_queue(str(d.get("id", "")))
    if u == "/api/wizard/forget":
        gm_wizard.forget(str(d.get("id", "")))
        return {"ok": 1}
    if u in ("/api/wizard/preview", "/api/wizard/start"):
        g, disc = gm_wizard.game_for_start(world(), str(d.get("con", "")), d.get("folder", ""), d.get("disc", ""), d.get("name", ""))
        if u.endswith("start"):
            if d.get("wait"):  # the machine is busy with another game: it starts by itself when that machine frees (gm_wait.py)
                gm_wait.add(g, 0, str(d.get("machine", "")), disc, keep_on=bool(d.get("keep_on")))
            else:
                launch(g, str(d.get("machine", "")), disc, keep_on=bool(d.get("keep_on")))
            gm_wait.remember_new(g, disc)
            gm_wizard.forget(str(d.get("from", "")))
            CACHE["t"] = 0
            return {"gid": g["id"]}
        ok, why = gm_onboard.eligibility(g, disc)[:2]
        picks = gm_autoset.allowed(0, gm_onboard.picks(g, disc), g["id"]) if ok else []
        m = next((p["m"] for p in picks if p["ok"]), None)
        return {"ok": ok, "why": why, "picks": picks, "gid": g["id"], "hold": gm_onboard.HOLD.exists(),
                "shown": gm_onboard.command(g, m, gm_onboard.onboard_path(g, m), disc)[1] if m else ""}
    return None


def wizard_queue(wid):
    """Only on his click: the research task for a waiting game goes on the fix queue as a console task."""
    w = next((w for w in gm_wizard.waiting_list() if w["id"] == wid), None)
    if not w:
        raise ValueError("no such waiting game")
    it = gm_queue.create({"type": "research", "text": gm_wizard.task_text(w["console"], w["form"]), "con": w["console"]})
    gm_wizard.mark_task(wid, it["id"])
    return dict(w, task=it["id"])


class H(BaseHTTPRequestHandler):
    server_version = "GameMonitor"

    def log_message(self, *a):
        pass

    def send(self, code, body, ctype="application/json"):
        b = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(b)

    def host_ok(self):  # refuses a page on another site talking to this helper
        return re.fullmatch(r"(127\.0\.0\.1|localhost):\d+", self.headers.get("Host", "")) is not None

    def do_GET(self):
        if not self.host_ok():
            return self.send(403, {"error": "bad host"})
        u = urlparse(self.path).path
        if u in gm_routes.GET:
            try:
                r = gm_routes.GET[u](parse_qs(urlparse(self.path).query))
            except (ValueError, KeyError, OSError) as e:
                return self.send(404, {"error": str(e)})
            return self.send(200, *r) if isinstance(r, tuple) else self.send(200, r)  # (bytes, type): a picture (the automap's screenshots)
        if u == "/api/world":
            return self.send(200, world())
        if u == "/api/queue":
            return self.send(200, gm_queue.listing())
        if u == "/api/wizard":
            return self.send(200, gm_wizard.info(world()))
        if u == "/api/waiting":
            return self.send(200, gm_wizard.waiting_list())
        if u == "/api/states":
            return self.send(200, gm_states.merged([g["id"] for g in world()["games"]]))
        m = re.fullmatch(r"/api/translator/([\w-]+)", u)
        if m:
            try:
                return self.send(200, translator_get(m.group(1), parse_qs(urlparse(self.path).query)))
            except (ValueError, KeyError) as e:
                return self.send(404, {"error": str(e)})
        m = re.fullmatch(r"/api/run/([\w-]+)", u)
        if m:
            try:
                return self.send(200, run_info(m.group(1), int(parse_qs(urlparse(self.path).query).get("step", ["0"])[0])))
            except KeyError:
                return self.send(404, {"error": "This step has no run button."})
            except ValueError as e:
                return self.send(404, {"error": str(e)})
        m = re.fullmatch(r"/api/prompt/(Q\d+)", u)
        if m:
            it = gm_queue.ITEMS.get(m.group(1))
            return self.send(200, {"text": prompt_for(it)}) if it else self.send(404, {"error": "no such item"})
        f = WEB / ("index.html" if u == "/" else u.lstrip("/"))
        if f.is_file() and f.parent == WEB and f.suffix in TYPES:
            return self.send(200, f.read_bytes(), TYPES[f.suffix])
        self.send(404, {"error": "not found"})

    def do_POST(self):
        if not self.host_ok() or self.headers.get("X-GM") != "1":
            return self.send(403, {"error": "refused"})
        try:
            d = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0)) or 0) or b"{}")
            u = urlparse(self.path).path
            r = wizard_post(u, d) if u.startswith("/api/wizard/") else None
            if r is not None:
                return self.send(200, r)
            if u in gm_routes.POST:
                return self.send(200, gm_routes.POST[u](d))
            if u == "/api/prompt":  # a draft that is not on the queue yet
                return self.send(200, {"text": prompt_for(dict(with_log(d), notes=[], id=""))})
            if u == "/api/queue":
                return self.send(200, gm_queue.create(with_state(with_log(d))))
            if u == "/api/translator/queue":
                return self.send(200, translator_queue(d))
            if u == "/api/run/wait":  # his Start when <machine> is free, and Don't wait
                if d.get("cancel"):
                    gm_wait.cancel(str(d.get("gid", "")), int(d.get("step", 0)))
                else:
                    gm_wait.add(game_of(str(d.get("gid", ""))), int(d.get("step", 0)), str(d.get("machine", "")), keep_on=bool(d.get("keep_on")),
                                helpers=[str(m) for m in d.get("helpers") or []])
                return self.send(200, run_info(str(d["gid"]), int(d.get("step", 0))))
            if u == "/api/run/start":
                rec = start_run(str(d.get("gid", "")), str(d.get("machine", "")), int(d.get("step", 0)), str(d.get("rec") or ""), again=bool(d.get("again")), helpers=[str(m) for m in d.get("helpers") or []], keep_on=bool(d.get("keep_on")))
                gm_chain.begin(rec["gid"], rec["machine"], rec)  # his own press of Raw C: from here it carries on by itself (gm_chain.py)
                return self.send(200, run_info(str(d["gid"]), int(d.get("step", 0))))
            if u == "/api/run/stop":
                was = gm_chain.stop(str(d.get("gid", "")))  # Stop ends the chain too, not only the press that is going
                try:
                    gm_runs.stop(str(d.get("gid", "")))
                except ValueError:
                    if not was:
                        raise
                return self.send(200, run_info(str(d["gid"]), int(d.get("step", 0))))
            if u == "/api/quit":  # a newer start of the app takes over; runs are detached and carry on
                threading.Timer(0.3, self.server.shutdown).start()
                return self.send(200, {"ok": 1})
            if u == "/api/state":
                gm_states.set_state(str(d.get("gid", "")), d.get("step"), d.get("state", ""), (with_log(d).get("log") or "") if d.get("state") else "")
                return self.send(200, {"ok": 1})
            m = re.fullmatch(r"/api/queue/(Q\d+)/(\w+)", u)
            if m:
                return self.send(200, gm_queue.act(m.group(1), m.group(2), d.get("text", ""), d))
            self.send(404, {"error": "not found"})
        except (ValueError, KeyError, TypeError) as e:
            self.send(400, {"error": str(e)})


class Server(ThreadingHTTPServer):
    allow_reuse_address = False  # on Windows the default lets a second copy share the port while the old copy keeps answering

    def handle_error(self, request, client_address):
        """A page closed or refreshed mid-answer (WinError 10053/10054, broken pipe) is normal: say nothing."""
        if isinstance(sys.exc_info()[1], (ConnectionAbortedError, ConnectionResetError, BrokenPipeError)):
            return
        super().handle_error(request, client_address)


def retire_older(port):
    """Close every copy of the app already running (gm_retire), so a new start is the only one and shows the newest program."""
    import gm_retire
    for line in gm_retire.retire(port):
        print(line, flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--seconds", type=int, default=0)
    a = ap.parse_args()
    gm_queue.load()
    srv = None
    retire_older(a.port)
    for port in range(a.port, a.port + 20):
        try:
            srv = Server(("127.0.0.1", port), H)
            break
        except OSError:
            continue
    if not srv:
        sys.exit("No free port near %d." % a.port)
    url = "http://127.0.0.1:%d/" % srv.server_address[1]
    print("Game Monitor is running at", url, "(close this window to stop it); pid", os.getpid(), flush=True)
    if a.seconds:
        t = threading.Timer(a.seconds, srv.shutdown)
        t.daemon = True
        t.start()
    __import__("gm_update").start(srv, srv.server_address[1])  # the version line and self-update (gm_update.py)
    __import__("gm_selfcheck").warm()  # the kit's self-check runs once now, in the background (gm_selfcheck.py)
    if not os.environ.get("GM_READONLY"):  # a read-only second copy moves nothing on
        threading.Thread(target=gm_agents.loop, daemon=True).start()  # moves a whole-queue agent run on (it survives a restart: state on disk)
        threading.Thread(target=gm_auto.loop, daemon=True).start()  # moves each game's automatic run on (its state is on disk, so a restart resumes)
    if not a.no_browser:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    srv.server_close()  # frees the port at once for the copy taking over
    sys.exit(__import__("gm_update").EXIT[0])  # RESTART: the updater applies the update and starts the new version


if __name__ == "__main__":
    main()
