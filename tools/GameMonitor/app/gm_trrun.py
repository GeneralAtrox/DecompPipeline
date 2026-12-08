"""Game Monitor: a game whose translation work lives on laptop2 or MAGNUS - its judge records copied back, the ticked functions
translated or judged there, and one history line per pass.

Nearest existing: gm_jobs.py (step 2's whole pass per game) and tools/AutoOnboard/onboard_remote.fetch (one scp back, reused) -
gm_jobs runs every prepared function and brought nothing back; this runs tools/translate_backlog.py --only for the ticked ones
(on the workspace the game's LOCATIONS.md "Translation workspace" row records, gm_jobs.ws_row), copies the judge records
(state/wave_game.json, wave_game_translate.tsv, ledger.json, translator_verdicts.json) into <game>/.work/remote-ws/<machine>
after a run or on a click, and never writes a workspace on this laptop. History: <game>/.work/onboard/translate_history.tsv
(tools/AutoOnboard/onboard_gaps.append_history, the same writer the onboarding translate stage and translate_backlog --history use).
"""
import hashlib
import json
import sys
import time
from pathlib import Path

import gm_jobs
import gm_kit
import gm_onboard
import gm_remote
import gm_routes
import gm_runs

NAMES = ("wave_game.json", "wave_game_translate.tsv", "ledger.json", "translator_verdicts.json")
LIMIT = 3600  # a ticked pass on this laptop (bounded.py inside it: gm_rawc.HAND_S)

LIST = r'''
import json, pathlib
P = json.loads(PARAMS)
ws, out = pathlib.Path(P["ws"]), pathlib.Path(P["out"])
d = {"exists": ws.is_dir(), "have": [n for n in P["names"] if (ws / "state" / n).is_file()], "harnessed": 0}
if ws.is_dir():
    out.mkdir(parents=True, exist_ok=True)
    h = ws / "harness"
    names = sorted(x.name for x in h.iterdir() if (x / "meta.json").is_file()) if h.is_dir() else []
    (out / "harnessed.txt").write_text("\n".join(names) + "\n", encoding="utf-8")
    d["harnessed"] = len(names)
print("GM-REMOTE " + json.dumps(d))
'''


def _fetch(host, remote_dir, names, local_dir):
    if not names:
        return None
    sys.path.insert(0, str(gm_onboard.KIT / "tools" / "AutoOnboard"))
    import onboard_remote
    return onboard_remote.fetch(host, remote_dir, list(names), str(local_dir), seconds=900)


def _gaps():
    gm_kit._stages()  # puts the kit's tool folders on sys.path
    import onboard_gaps
    return onboard_gaps


def hist_path(game):
    return Path(game["dir"]) / ".work" / "onboard" / "translate_history.tsv"


def history(game, n=8):
    """The last n passes, newest first: [{when, route, workspace, judged, pass, fail, seconds, note}]."""
    try:
        lines = hist_path(game).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    head = lines[0].split("\t") if lines else []
    return [dict(zip(head, ln.split("\t"))) for ln in lines[1:][-n:]][::-1]


def copy_dir(game, machine):
    return Path(game["dir"]) / ".work" / "remote-ws" / machine


def remotes(game):
    """[{m, ws, local, at}]: each machine whose translation workspace the game's LOCATIONS.md records, and when it was last copied."""
    out = []
    for m in gm_remote.HOSTS:
        ws = gm_jobs.ws_row(game, m) if game.get("dir") else None
        if ws:
            try:
                at = json.loads((copy_dir(game, m) / "source.json").read_text(encoding="utf-8")).get("at")
            except (OSError, ValueError):
                at = None
            out.append({"m": m, "ws": ws, "local": str(copy_dir(game, m)), "at": at})
    return out


def copy_back(game, machine, ws=None):
    """One ssh call (which judge records exist there; the list of prepared functions) and two scp calls into
    <game>/.work/remote-ws/<machine>. Returns a plain note; raises ValueError with a plain reason."""
    ws = ws or gm_jobs.ws_row(game, machine)
    if not ws:
        raise ValueError("The game's LOCATIONS.md records no translation workspace on %s." % machine)
    if machine == "laptop2" and gm_onboard.HOLD.exists():
        raise ValueError("laptop2 is on hold, so nothing is copied from there.")
    host, out = gm_remote.HOSTS[machine], gm_jobs.work_of(ws) + "\\gm-runs"
    r = gm_remote.ssh(host, LIST, {"ws": ws, "out": out, "names": list(NAMES)}, 180)
    if "_fail" in r:
        raise ValueError(r["_fail"])
    if not r.get("exists"):
        raise ValueError("The workspace the game's LOCATIONS.md records is not on %s: %s" % (machine, ws))
    local = copy_dir(game, machine)
    (local / "state").mkdir(parents=True, exist_ok=True)
    for n in NAMES:
        if n not in r["have"]:
            (local / "state" / n).unlink(missing_ok=True)  # a record gone there is not kept here
    errs = [e for e in (_fetch(host, ws + "\\state", r["have"], local / "state"), _fetch(host, out, ["harnessed.txt"], local)) if e]
    if errs:
        raise ValueError("; ".join(errs))
    (local / "source.json").write_text(json.dumps({"machine": machine, "ws": ws, "at": time.time(), "have": r["have"],
                                                   "harnessed": r["harnessed"]}, indent=1), encoding="utf-8")
    return "Copied the judge records from %s (%s; %d prepared functions)." % (machine, ", ".join(r["have"]) or "none there yet", r["harnessed"])


def log_history(game, p, route, machine):
    """One history line from a translate_backlog --json (a pass that ran on another machine)."""
    d = json.loads(Path(p).read_text(encoding="utf-8"))
    rows = d.get("rows") or []
    _gaps().append_history(hist_path(game), route, d.get("workspace", ""), len(rows), sum(1 for x in rows if x.get("verdict") == "PASS"),
                           float(d.get("wall_s") or 0), "on " + machine)
    return ""


def after_run(rec, ok):
    """A remote translate run's end (gm_remote.read): the workspace's judge records come back; a clean run's --json becomes one history line."""
    f, m = rec["fetch"], rec["machine"]
    try:
        game = gm_routes.GAME(rec["gid"])
        note = copy_back(game, m, f["ws"])
        if f.get("json") and ok:
            folder, name = f["json"].replace("/", "\\").rsplit("\\", 1)
            e = _fetch(gm_remote.HOSTS[m], folder, [name], Path(game["dir"]) / ".work" / "gm-runs")
            note += (" " + e) if e else log_history(game, Path(game["dir"]) / ".work" / "gm-runs" / name, f.get("route", "step 2"), m)
        return note
    except (ValueError, OSError) as e:
        return "The judge records were not copied back: %s" % e


def runnable(game, w):
    """(where the ticked run goes, plain reason it cannot start or '') for the workspace the page shows."""
    if not w.get("machine"):
        far = remotes(game)  # heavy work stays off this laptop when the game's records name another machine for it
        return ("this laptop", "This game's translation work runs on %s: pick the \"%s copy\" workspace (copy its judge records first)."
                % (far[0]["m"], far[0]["m"])) if far else ("this laptop", "")
    if not gm_jobs.ws_row(game, w["machine"]):
        return w["machine"], "The game's LOCATIONS.md no longer records this workspace on %s." % w["machine"]
    return w["machine"], gm_remote.off_reason(w["machine"])


@gm_routes.route("/api/translator/copyback")
def copyback_route(d):
    return {"note": copy_back(gm_routes.GAME(str(d.get("gid", ""))), str(d.get("machine", "")))}


@gm_routes.route("/api/translator/run")
def run_route(d):
    """Only on his click and confirm: translate (keep each pass, --record) or judge (verdicts only) exactly the ticked functions."""
    import gm_funcs
    game, keep = gm_routes.GAME(str(d.get("gid", ""))), bool(int(d.get("keep") or 0))
    w = next((w for w in gm_funcs.workspaces(game) if w["name"] == d.get("ws")), None)
    if not w:
        raise ValueError("That workspace is not listed for this game.")
    return {"note": start_ticked(game, w, d.get("addrs", []), keep)[1]}


def start_ticked(game, w, addrs, keep, changed="", why_extra="Game Monitor translator page", kit=None):
    """Translate (keep) or judge exactly these functions of workspace w, on the machine that holds it. (run status, plain note).
    changed: what changed since a run with the same functions (an agent's translator fix): passed to jobreg as --changed, so it is not refused.
    kit: an agent's fix worktree (gm_agentwt.py): its commit goes to the remote machine, or its tools run here, instead of the app's own."""
    import gm_autoset
    import gm_rawc
    addrs = sorted({str(a) for a in addrs})
    if not addrs:
        raise ValueError("tick at least one function first")
    where, why = runnable(game, w)
    if why:
        raise ValueError(why)
    gm_autoset.check(1, w.get("machine") or "Main laptop", game["id"])
    label = "Translate the ticked functions" if keep else "Judge the ticked functions"
    h = hashlib.sha1(("\n".join(addrs) + str(keep)).encode()).hexdigest()[:10]  # the same ticks after a failed run: jobreg refuses it
    why = "%s: %d ticked functions of %s (%s)" % (label.lower(), len(addrs), game["name"], why_extra)
    jr = ["--changed", changed] if changed else []
    if w.get("machine"):
        m, ws = w["machine"], gm_jobs.ws_row(game, w["machine"])
        out = gm_jobs.work_of(ws) + "\\gm-runs\\"
        tb = ["{py}", "tools/translate_backlog.py", "--project", ws, "--only", "@%sticked-%s.txt" % (out, h), "--json", "%sticked-%s.json" % (out, h)]
        tb += ["--record", "--rows", ws + "\\state\\wave_game_translate.tsv"] if keep else []
        j = gm_jobs._remote({"src": "LOCATIONS.md"}, m, tb, [ws + "\\project.json", ws + "\\harness"], gm_jobs.work_of(ws), why)
        if jr:
            j["argv"][5:5] = jr  # after "--why WHY", before "--"
        j.update(files={"%sticked-%s.txt" % (out, h): "\n".join(addrs) + "\n"},
                 kit=kit, fetch={"ws": ws, "json": "%sticked-%s.json" % (out, h), "route": "ticked, kept" if keep else "ticked, judged only"})
        j["shown"] = gm_remote.shown(m, j)
        r = gm_remote.start(game["id"], 1, label, m, j)
        return r, "Started on %s. It shows on the game's step 2; the judge records come back here when it ends." % m
    runs = Path(game["dir"]) / ".work" / "gm-runs"
    runs.mkdir(parents=True, exist_ok=True)
    (runs / ("ticked-%s.txt" % h)).write_text("\n".join(addrs) + "\n", encoding="utf-8")
    kit, py = Path(kit or gm_onboard.KIT), sys.executable
    tb = [py, str(kit / "tools" / "translate_backlog.py"), "--project", w["path"], "--only", "@%s" % (runs / ("ticked-%s.txt" % h)),
          "--json", str(runs / ("ticked-%s.json" % h)), "--history", str(hist_path(game))] + (["--record"] if keep else [])
    argv = [py, str(kit / "tools" / "jobreg.py"), "run", "--why", why] + jr + ["--", py, str(kit / "tools" / "bounded.py"), str(gm_rawc.HAND_S), "--"] + tb
    shown = "py -3.12 " + " ".join('"%s"' % a if " " in a else a for a in argv[1:] if a != py)
    r = gm_runs.start(game["id"], 1, label, "Main laptop", argv, kit, game["dir"], LIMIT, shown)
    return r, "Started on this laptop. It shows on the game's step 2."
