"""Game Monitor: Onboard and Raw C on a machine he added run there by themselves (detached) and are polled, so a dropped connection from
this laptop (sleep, Wi-Fi) only delays the page, Stop reaches the job by its PID there, and the job's end is recorded there whatever
happens here. Before this, the press ran autoonboard.py --host on this laptop, which held one ssh call for the whole batch: when it
dropped, the job there died with no end record.

The press is the same three parts autoonboard.py's --host route has (remote_batch), split so only the short ones need this laptop:
  1. prepare() (on this laptop, in the background, gm_remote.start's sending phase): the local project stage and the launcher files
     (Onboard of a new game), the stale-marking of this run's stages, then onboard_remote.sync (the kit to this commit, the disc, the
     symbol sets and game_src), exactly as remote_batch sends them.
  2. the run of consecutive remote stages (autoonboard.py --here --from X --until Y in the game's folder there), started by
     gm_remote.start under that machine's own gm_runner.py: detached, below normal, no window, a time limit and an end record there.
  3. after_run() (gm_remote.read, at the end): the stages' verdicts come back here with machine and remote_project, and a proven
     boot's build is brought into the game's folder here (autoonboard.bring_build), as remote_batch does.
A press that starts at a stage that runs on this laptop (register, window) keeps the --host route unchanged: job() returns None.

Nearest existing: gm_remote.py (detached job on laptop2 / MAGNUS, read, stop) - reused, not copied; it brought the kit only, so the
disc, symbol sets and the verdicts' way back are added here from autoonboard.py's own functions (remote_batch, bring_build).
"""
import json
import os
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import gm_hosts
import gm_onboard
import gm_remote

AO = gm_onboard.KIT / "tools" / "AutoOnboard"
SECONDS = 2900  # autoonboard.py's own bound for a Raw C press (its --seconds); gm_chain auto-chains passes
ONBOARD_SECONDS = 7200  # Onboard's --seconds on a dedicated server: 2 hours so multi-overlay games (e.g. MvC2) finish census in one run
LIMITS = {0: 9000, 1: 9600}  # the supervisor's limit there: Onboard (7200s + headroom); Raw C press one pass, whose bound
CAP = 9600  # follows its progress past this (onboard_translate: no cap, its stall rule), and so does the supervisor's (job())

VERDICTS = r'''
import json, os
P = json.loads(PARAMS)
out = {}
for n in P["names"]:
    f = os.path.join(P["dir"], n + ".json")
    try:
        out[n] = json.load(open(f, encoding="utf-8"))
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as e:
        out[n] = {"stage": n, "status": "error", "message": "unreadable verdict file there: %s" % e}
extra = {}
if P.get("timing"):  # the pass's timing record (tools/run_timing.py writes it in a finally: a failed pass has one too)
    try:
        extra["timing"] = json.load(open(P["timing"], encoding="utf-8"))
    except (OSError, ValueError):
        pass
if P.get("tsv"):  # the functions recorded so far, whatever the pass's end
    try:
        with open(P["tsv"], "rb") as f:
            extra["rows"] = max(0, sum(1 for _ in f) - 1)
    except OSError:
        pass
print("GM-REMOTE " + json.dumps(dict(extra, verdicts=out)))
'''

MKDIR = 'import json, os\nos.makedirs(json.loads(PARAMS)["dir"], exist_ok=True)\nprint("GM-REMOTE {}")\n'


def ao():
    if str(AO) not in sys.path:
        sys.path.insert(0, str(AO))
    import autoonboard
    return autoonboard


def _ctx(g, machine, rproj, disc=None):
    A = ao()
    con = gm_onboard.CONS[g["console"]]
    a = SimpleNamespace(disc=disc, here=False, host=gm_hosts.host_of(machine), dry_run=False, remote_project=rproj, from_=None, only=None, until=None)
    return A.Ctx(a, Path(g["dir"]).resolve(), con, g["name"]), a


def _cov():
    import onboard_coverage
    return onboard_coverage


def run_names(g, step, cov=False):
    """(the consecutive remote stages this press runs (autoonboard.plan on this laptop's verdicts, which mirror the machine's), or []
    when the press starts at a stage that runs here; the stages a coverage-only run leaves out of that range)."""
    A = ao()
    con = gm_onboard.CONS[g["console"]]
    import gm_rawc
    a = SimpleNamespace(only=None, from_=None if step == 0 else gm_rawc.resume_at(g), until=("symbols" if cov else "window") if step == 0 else "gaps")
    if cov and step == 1 and a.from_ in _cov().SKIP:
        a.from_ = "gaps"  # a press after a finished translate: the boot and launcher entry are left out, so gaps is next
    names = A.plan(A.load(Path(g["dir"]).resolve()), a, con)
    skipped = _cov().left_out(names) if cov else []
    names = _cov().keep(names) if cov else names
    if step == 0 and names[:1] == ["project"]:
        names = names[1:]  # the scaffold here is prepare()'s; the run there makes its own first
    run = []
    for n in names:
        if not A.S.BY_NAME[n].remote:
            break
        run.append(n)
    return run, skipped


def coverage(machine, g):
    """True when this game is on this machine's queue as Translator coverage only (gm_srvqueue)."""
    return bool(__import__("gm_srvqueue").coverage(machine, g["id"]))


def job(g, step, machine, disc=None):
    """The gm_remote job for Onboard (0) or Raw C (1) of this game on a machine he added, or None (the --host route applies)."""
    if step not in (0, 1) or not gm_hosts.is_added(machine) or not g.get("dir") or g.get("console") not in gm_onboard.CONS:
        return None
    if step == 1:
        import gm_rawc
        if not gm_rawc.onboarded(g):
            return None
    rproj, kit = (gm_onboard.onboard_path if step == 0 else gm_onboard.remote_path)(g, machine), gm_hosts.dp_of(machine)
    cov = coverage(machine, g)
    names, skipped = run_names(g, step, cov)
    if not (rproj and kit and names):
        return None
    a = SimpleNamespace(only=None)
    ao_py = gm_hosts.R.rjoin(kit, "tools", "AutoOnboard", "autoonboard.py")
    argv = ["{py}", ao_py, "--project", rproj, "--here", "--dedicated", "--console", gm_onboard.CONS[g["console"]], "--name", g["name"],
            "--seconds", str(ONBOARD_SECONDS if step == 0 else SECONDS)] + ao().remote_args(a, names) + (["--coverage"] if cov else [])
    argv += ["--partial-again", "0"] if step == 1 else []  # one slice a press; gm_chain.py starts the next
    s3 = __import__("gm_srvresults").dest(machine, g) if step == 1 else None  # "Put results in the bucket" (off by default)
    if s3:
        argv = ["{py}", gm_hosts.R.rjoin(kit, "tools", "AutoOnboard", "onboard_s3results.py"), "--project", rproj, "--dest", s3["url"]] + \
            (["--region", s3["region"]] if s3["region"] else []) + (["--tests"] if s3["tests"] else []) + ["--"] + argv
    env = {"PYTHONUTF8": "1"}
    env.update(__import__("gm_srvcons").job_env(machine, g))  # what this console's stages may fetch from his bucket on the server (the XDK kits)
    import onboard_translate
    if os.environ.get(onboard_translate.SAMPLE_ENV):  # a short proof's sample of N functions a program (set for this app) goes with the job
        env[onboard_translate.SAMPLE_ENV] = os.environ[onboard_translate.SAMPLE_ENV]
    if step == 1:  # past its limit the supervisor follows the pass's rows (gm_runner GM_FOLLOW), each workspace's: a stall ends it
        env.update(GM_FOLLOW="|".join(gm_hosts.R.rjoin(rproj, "*", "state", r) for r in onboard_translate.ROWS), GM_STALL=str(onboard_translate.STALL_S + 600))
        env[onboard_translate.FOLLOWED_ENV] = "1"  # the pass may follow its rows past its bound too (onboard_translate)
    disc = disc or (gm_onboard.disc_of(g) if step == 0 else None)
    return {"argv": argv, "cwd": kit, "work": gm_hosts.R.rjoin(rproj, ".work"), "need": [], "env": env, "limit": LIMITS[step], "cap": CAP,
            "fetch": {"kind": "server", "rproj": rproj, "names": names, "step": step, "skipped": skipped, "s3": bool(s3)},
            "prepare": lambda j: prepare(g, step, machine, j, names, disc, cov), "precheck": step == 0}  # Raw C sends no disc: START's own check is enough


def _say(g, text):
    """The run's line while it is being sent."""
    import gm_runs
    r = gm_runs.active(g["id"])
    if r:
        gm_remote._line(r["id"], text)


SYNC_LOCKS = {}  # machine -> lock: two games starting at once on one server never bring its kit checkout up to date together (git)


def _sync_lock(machine):
    return SYNC_LOCKS.setdefault(machine, threading.Lock())


SYNCED = {}  # machine -> (kit commit this app last brought its checkout to, the server's start then); (machine, gid) -> (what was sent, the disc there)


def _sent(disc, refs):
    return [[str(f), os.path.getsize(f) if os.path.isfile(f) else -1] for f in [disc or ""] + sorted(map(str, refs))]


def _synced(machine, gid, step, pin, src, disc, refs):
    """The last sync's answer when a Raw C press would send nothing: the queue's pinned kit is the commit this app last put there since the
    server started, the game's own code is unchanged and its disc and symbol sets are the ones sent before. Else None: sync runs (its CHECK
    call came at every Raw C press, review round 2, A8)."""
    if step != 1 or not pin or src is not None or SYNCED.get(machine) != (pin[0], __import__("gm_cloud").state(machine).get("up_at")):
        return None
    was = SYNCED.get((machine, gid))
    return {"disc": was[1], "notes": ["The server's kit is already at %s and the game's files are there: nothing sent." % pin[0][:10]]} if was and was[0] == _sent(disc, refs) else None


def _note_sync(machine, gid, pin, disc, refs, got):
    if "error" in got:
        SYNCED.pop(machine, None)
        return
    SYNCED[machine] = (pin[0] if pin else None, __import__("gm_cloud").state(machine).get("up_at"))
    SYNCED[(machine, gid)] = (_sent(disc, refs), got.get("disc"))


def prepare(g, step, machine, j, names, disc, cov=False):
    """Part 1, in gm_remote's sending thread. Adds --disc (its path there) and --seeds to the job's command. Returns the sync notes.
    cov (Translator coverage only): no launcher files here and no boot seeds. A packed disc (.7z) is fetched and unpacked by the server
    from his disc bucket; without one it cannot go (the laptop keeps no unpacked copy to send)."""
    import gm_bucket
    A = ao()
    rproj, host, kit = j["fetch"]["rproj"], gm_hosts.host_of(machine), gm_hosts.dp_of(machine)
    proj = Path(g["dir"]).resolve()
    con = gm_onboard.CONS[g["console"]]
    v = A.load(proj)
    packed = step == 0 and gm_bucket.packed(disc)
    away = bool(disc) and not Path(disc).exists()  # only in his bucket (gm_srvbatch lists it from the server's last listing)
    if step == 0 and v.get("project", {}).get("status") != "ok":  # the scaffold here, as the --host route makes it (a local stage)
        argv = [sys.executable, str(AO / "autoonboard.py"), "--project", str(proj), "--console", con, "--name", g["name"], "--only", "project",
                "--host", host, "--remote-project", rproj, "--remote-dp", kit, "--no-sync"] + (["--disc", disc] if disc and not packed and not away else [])
        r = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600, cwd=str(gm_onboard.KIT),
                           creationflags=0x08000000)
        if A.load(proj).get("project", {}).get("status") != "ok":
            raise ValueError("the game's folder here could not be set up: " + ((r.stdout or "") + (r.stderr or "")).strip()[-300:])
        v = A.load(proj)
    ctx, _ = _ctx(g, machine, rproj, disc)
    ctx.verdicts = v
    import onboard_window
    for lead in onboard_window.leads(names):  # the --host route makes this run's stages out of date here first
        A.drop_from(proj, v, lead, con)
    hook = getattr(A.S.BY_NAME["project"].adapters.get(con), "local", None)
    if hook and not cov:
        hook(ctx)  # the launcher files belong in the game's folder here (not for a coverage-only game: it is never played)
    try:
        refs = A.symbol_files(ctx)
    except Exception:  # noqa: BLE001 - no symbol sets here: the symbols stage there says what it lacks
        refs = []
    src = sorted(f for p in ("*.c", "*.h") + tuple(A.S.GAME_FONTS) for f in (proj / "game_src").glob(p)) if (proj / "game_src").is_dir() else None
    src, src_mark = _src_changed(proj, machine, src, step)
    way = gm_bucket.fetch(machine, disc, proj, rproj, lambda t: _say(g, t)) if step == 0 and disc else None  # the server downloads it from his bucket when it can
    fetched = bool(way and way["way"] == "bucket" and way.get("disc"))
    if packed and not away and not fetched and __import__("gm_srvcons").opens(g["console"], disc):
        packed = False  # a packed disc this console's own disc stage unpacks (gm_srvcons.QUEUE "opens"): it goes from this laptop as it is
    if (packed or away) and not fetched:
        raise ValueError("the packed disc was not fetched from the disc bucket (%s). A packed disc is unpacked on the server, from the bucket only: "
                         "put it in the bucket, or add it to a machine with no disc bucket (it is then unpacked on this laptop first)." % ((way or {}).get("why") or "no disc bucket"))
    import onboard_remote
    pin = __import__("gm_srvpin").pin_for(machine, g["id"])  # the kit commit his queue was started with (gm_srvpin.py), else this checkout's
    sd = None if packed or away else disc
    with _sync_lock(machine):  # git on the server's kit checkout: one game at a time
        got = _synced(machine, g["id"], step, pin, src, sd, refs)
        if got is None:
            got = onboard_remote.sync(host, A.S.TOOL, kit, proj, rproj, sd, A.S.CONSOLES[con][2], refs=refs, game_src=src, pin=pin)
            _note_sync(machine, g["id"], pin, sd, refs, got)
    j["kit"] = pin[0] if pin else None
    if "error" in got:
        raise ValueError(got["error"])
    src_mark()
    import onboard_machinecfg  # what only this laptop holds and the console's stages need there (the Xbox 360 key, its kits folder)
    cfg = onboard_machinecfg.send(host, con, A.S.TOOL, kit) if step == 0 else {}
    import onboard_xdksend  # no disc bucket: the one XDK kit the game's library table needs goes from this laptop's kits folder
    kitline = onboard_xdksend.send(host, con, A.S.TOOL, kit, rproj, cfg.get("folders"), got.get("disc"), g["name"], lambda t: _say(g, t))         if step == 0 and not __import__("gm_srvcons").job_env(machine, g) else ""
    __import__("gm_qlog").note(g["id"], kitline) if kitline else None
    maker = getattr(A.S.BY_NAME["disc"].adapters.get(con), "local_inputs", None) if step == 0 and disc and not (packed or away) and not cfg.get("sent") else None
    ws = maker(ctx) if maker else None  # the key did not get there (or this laptop sends none): the catalog inputs are made here, where the key is
    if ws:
        rin = gm_hosts.R.rjoin(rproj, ".work", "onboard", "inputs")
        made = gm_remote.ssh(host, MKDIR, {"dir": rin}, 90)
        err = made.get("_fail") or onboard_remote._scp(host, ws, rin.replace("\\", "/") + "/", 900)
        if err:
            raise ValueError("the game's catalog inputs could not be sent to %s: %s" % (machine, err))
        j["argv"] += ["--inputs", rin]
    way = gm_bucket.finish(way, got)
    if way:
        j["disc_way"] = way
        j["files"] = {gm_hosts.R.rjoin(rproj, ".work", "gm-runs", "disc_way.json"): json.dumps(way)}  # gm_remote's START writes it beside the run's logs; tools/run_timing.py reads it
    if packed or away or got.get("disc"):
        j["argv"] += ["--disc", way["disc"] if packed or away else got["disc"]]
    seeder = getattr(A.S.BY_NAME["boot"].adapters.get(con), "local_seeds", None)
    seeds = seeder(ctx) if seeder and "boot" in names and not cov else []
    j["argv"] += ["--seeds", ",".join(seeds)] if seeds else []
    said = ["%s now has this laptop's %s settings." % (machine, g["console"])] if cfg.get("sent") else ["%s settings not sent: %s." % (g["console"], cfg["error"])] if cfg.get("error") else []
    return got.get("notes", []) + ([gm_bucket.sentence(way)] if way else []) + said + ([kitline] if kitline else [])


def _src_changed(proj, machine, src, step):
    """(game_src to send, a function that records it as sent): the game's C sources go when Onboard starts or when they changed since
    they last went to this machine, not on every Raw C press (.work/onboard/game_src_sent.json: machine -> name, size, time of each)."""
    f = proj / ".work" / "onboard" / "game_src_sent.json"
    now = sorted([p.name, p.stat().st_size, p.stat().st_mtime_ns] for p in src) if src else []
    try:
        sent = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        sent = {}

    def mark():
        if src:
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(json.dumps(dict(sent, **{machine: now})), encoding="utf-8")
    return (None if step == 1 and src and sent.get(machine) == now else src), mark


def after_run(rec):
    """Part 3: the verdicts of this run's stages come back (with machine and remote_project, so the game's steps know where its files are),
    and a proven boot's build. A plain note. ValueError when the machine does not answer (gm_remote.read tries again at its next read)."""
    import gm_routes
    A = ao()
    f, host = rec["fetch"], rec["remote"]["host"]
    g = gm_routes.GAME(rec["gid"])
    st = gm_hosts.R.rjoin(f["rproj"], "decomp", "state")
    d = gm_remote.ssh(host, VERDICTS, {"dir": gm_hosts.R.rjoin(f["rproj"], ".work", "onboard"), "names": ["project", "machine"] + f["names"] + f.get("skipped", []),
                                       "timing": gm_hosts.R.rjoin(st, "run_timing.json"), "tsv": gm_hosts.R.rjoin(st, "wave_game_translate.tsv")}, 120)
    if "_fail" in d:
        raise ValueError(d["_fail"])
    rv, proj = d["verdicts"], Path(g["dir"]).resolve()
    kept = _keep_partial(proj, rec, d)
    if "translate" in f["names"]:  # this pass's rates, finished or partial (core/run_rates.pass_rates): the next Start's estimate
        __import__("gm_estimate").learn_pass(rec["machine"], g, d.get("timing"), (d["verdicts"].get("translate") or {}).get("status"))
    ctx, a = _ctx(g, rec["machine"], f["rproj"])
    lead = next((n for n in f["names"] if n != "machine"), f["names"][0])
    if rv.get("project", {}).get("status") != "ok":
        p = rv.get("project", {})
        A.save(proj, A.verdict(ctx, lead, "error", "the remote scaffold on %s: %s" % (host, p.get("message") or "no verdict there"),
                               missing=p.get("missing", []), supply=p.get("supply", ""), machine=host))
        return "The game's folder on %s was not set up; its verdict is here." % rec["machine"]
    got = []
    for n in ["machine"] + f["names"] + f.get("skipped", []):  # skipped: a coverage run's left-out stages (not-applicable, coverage)
        if n in rv:
            A.save(proj, dict(rv[n], machine=host, remote_project=f["rproj"], remote_log=rec["remote"]["log"]))
            got.append(n)
    if "census" in got and (rv.get("census") or {}).get("status") == "ok":  # the listing rate now, not at the game's end
        __import__("gm_estimate").learn_listing(rec["machine"], g)
    b = rv.get("boot")
    if "boot" in f["names"] and b and b.get("status") == "ok":
        err = A.bring_build(ctx, a, b)
        b = dict(b, machine=host, remote_project=f["rproj"])
        if err:
            b.update(status="error", message="proven on %s but not brought here: %s. %s" % (host, err, b.get("message", "")),
                     missing=["the proven build in the local project"], supply="press Raw C again: the boot is checked and brought again")
        else:
            b["here"] = "%s copied to %s" % (", ".join(b["launch"]["files"]), proj / b["launch"]["dir"])
        A.save(proj, b)
    s3 = __import__("gm_srvresults").read_back(rec, VERDICTS) if f.get("s3") else ""
    return ("The results of %s came back to this laptop." % ", ".join(got) if got else "No verdict came back from %s." % rec["machine"]) + (" " + kept if kept else "") + (" " + s3 if s3 else "")


def _keep_partial(proj, rec, d):
    """The pass's timing record and its count of recorded functions, kept here at every end (a failed or lost pass too), so the numbers are
    not lost when Bring back cannot run: <game>/.work/onboard/timing.json (tools/batch_summary.py reads it) and server_counts.json."""
    od = proj / ".work" / "onboard"
    out = []
    try:
        od.mkdir(parents=True, exist_ok=True)
        if isinstance(d.get("timing"), dict):
            (od / "timing.json").write_text(json.dumps(d["timing"]), encoding="utf-8")
            out.append("its timing record")
        if d.get("rows") is not None:
            (od / "server_counts.json").write_text(json.dumps({"rows recorded": d["rows"], "run": rec["id"], "machine": rec["machine"], "at": __import__("time").time()}), encoding="utf-8")
            out.append("%s function(s) recorded so far" % format(d["rows"], ","))
    except OSError:
        return ""
    return ("Also kept here: %s." % " and ".join(out)) if out else ""


def local_verdicts(rec):
    """True for a run whose verdicts are copied here (the step reads them from the game's own files, as for a run on this laptop)."""
    return (rec.get("fetch") or {}).get("kind") == "server" and bool((rec.get("remote") or {}).get("pid"))


def dump(job_):
    return json.dumps({k: v for k, v in job_.items() if k != "prepare"})
