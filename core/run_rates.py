"""A queue's time estimate before it starts, from rates measured on earlier runs, kept per console and machine.

The user's readiness question E3: "Was the time and cost predicted before the start, within 2x?" The hand estimate for
Too Human on MAGNUS (2026-12-05) was 107 minutes against 42 actual: its census line was scaled from another console and
its translate line guessed. This keeps what each finished run measured and estimates from that, and says so when a
console has no measured rate.

Rates, per console and per machine (rates[console][machine]):
  census    functions per core-minute (the census is one core for one game)
  prepare   functions per Ghidra-worker-minute (the run's own timing record: prepares done over worker-minutes busy)
  judge     functions per judge-job-minute (verdicts over job-minutes busy)
  use       the share of the usable cores the translate stage kept busy with those workers and jobs over its whole
            wall time (waits between passes and the slow tail included), so the estimate is wall time, not ideal time
  fixed_s   everything else for one game: send, disc, extract, symbols, gaps, bring back
  functions the sizes of the games seen (the median stands in for a game whose census has not run yet, and says so)
  scope     the share of a game's functions its translate stage takes
measure() reads them from a finished run's own files (.work/onboard/census.json, translate.json, timing.json); pass_rates() reads
prepare, judge and use from each Raw C pass's own timing record as the pass ends, finished or partial (a pass cut at its bound
included: Linux server, 2026-12-06, every pass of four games ended partial, the last one of each was short, so none was learned
and the next Start had no estimate); learn()
folds them in (the mean of the last RUNS_KEPT runs on that machine). A run_rates.json beside this file, when one is committed, is the
start for a Game Monitor that has measured nothing (none yet: no run on a quiet machine has finished); a machine with no rate of its own borrows another machine's for the
same console and the estimate names it.

The estimate, for C cores (usable U = C: core/admit keeps no cores back):
  one game alone   fixed + functions / census + (N / prepare + N / judge) / (U x use)
  a queue          the larger of its longest game alone and all games' core-minutes packed onto U cores (a census is
                   one core, so several games' censuses run side by side)
  machine-hours    the queue's wall time on the one machine, shared out by each game's core-minutes: times the
                   machine's hourly price is the cost
Scheduling and reporting only: no verdict, harness or stamp reads any of this.

Nearest existing: tools/AutoOnboard/onboard_estimate.py - projects one onboarded game's hours from a sample it prepares
and judges itself (20-45 minutes of work, after the census); this answers before anything of the game has run, from
other games' measured rates, for a whole queue.
"""
import json
import pathlib
import time

SEED = pathlib.Path(__file__).with_name("run_rates.json")
RUNS_KEPT, SIZES_KEPT, MIN_FUNCS = 4, 12, 20
KEYS = ("census", "prepare", "judge", "use", "fixed_s", "scope")
SIZE_KEYS = ("catalog inputs", "functions", "catalog", "scope")
CONSOLES = {"xbox360": "Xbox 360", "dreamcast": "Dreamcast", "saturn": "Saturn", "gamecube": "GameCube"}


def keep_cores(cores):
    return 0.0  # no cores are kept back (core/admit: the CPU is left to the operating system)


def load(learned=None):
    """{console: {machine: entry}}: the committed start, then the learned file's entries over it."""
    out = {}
    for f in (SEED, learned):
        try:
            got = json.loads(pathlib.Path(f).read_text(encoding="utf-8")) if f else {}
        except (OSError, ValueError):
            got = {}
        for con, ms in got.items():
            if isinstance(ms, dict):
                out.setdefault(con, {}).update({m: e for m, e in ms.items() if isinstance(e, dict)})
    return out


def pick(rates, console, machine):
    """(entry, the machine it was measured on) for this console: this machine's, else the newest other; (None, None)."""
    ms = rates.get(console) or {}
    if machine in ms:
        return ms[machine], machine
    best = max(ms, key=lambda m: str(ms[m].get("at") or ""), default=None)
    return (ms[best], best) if best else (None, None)


def _read(p):
    try:
        return json.loads(pathlib.Path(p).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def size(onboard):
    """The game's function count from its own census or extract verdict in folder onboard, or None."""
    for name in ("census", "extract"):
        v = _read(pathlib.Path(onboard) / (name + ".json"))
        if v.get("status") == "ok":
            for k in SIZE_KEYS:
                n = (v.get("numbers") or {}).get(k)
                if isinstance(n, (int, float)) and n > 0:
                    return int(n)
    return None


def pass_rates(tim, status, cores):
    """{prepare, judge, use} from one pass's timing record (tools/run_timing.py) whose translate verdict has status: an "ok" or
    "partial" pass with at least MIN_FUNCS prepares or verdicts. A pass stopped on an error teaches none (MAGNUS 2026-12-05: a
    starved run that broke on a Ghidra start after 19 prepares gave 0.26 prepares a worker-minute, a tenth of a whole run's)."""
    out = {}
    if status not in ("ok", "partial") or not isinstance(tim, dict):
        return out
    mins = [m for m in tim.get("minutes") or [] if isinstance(m, dict)]
    done = sum((m.get("prepared") or 0) + (m.get("prepare_failed") or 0) for m in mins)
    slot_min = sum(m.get("slots_busy") or 0 for m in mins)
    judged = sum(m.get("judged") or 0 for m in mins)
    job_min = sum(min(m.get("judge_procs") or 0, cores) for m in mins)
    if done >= MIN_FUNCS and slot_min > 0:
        out["prepare"] = done / slot_min
    if judged >= MIN_FUNCS and job_min > 0:
        out["judge"] = judged / job_min
    wall, usable = float(tim.get("seconds") or 0) / 60, cores - keep_cores(cores)
    if "prepare" in out and "judge" in out and wall > 0:
        out["use"] = max(0.05, min(1.0, (done / out["prepare"] + judged / out["judge"]) / (usable * wall)))
    return out


def measure(onboard, cores, total_s=None, before_s=None, after_s=0.0, passes=True):
    """What one finished run measured, from its verdict folder: {key: value} of the rates it can give (module docstring).
    before_s: seconds from the game's start to its first conversion press, and after_s: bringing it back; fixed_s is then
    those less the census, whatever happened in between. Without them it is total_s less the census and the last pass's
    translate hours, which counted a pause, a wait behind another game and a pass that ended on an error as "sending and
    unpacking": 1,967 s learned from PenPen on MAGNUS, 2026-12-05, for about a minute of sending. passes=False: no prepare, judge
    or use (the Game Monitor learns those from every pass as it ends: pass_rates), so the last pass is not counted twice."""
    onboard, out = pathlib.Path(onboard), {}
    cen, tr, tim = (_read(onboard / n) for n in ("census.json", "translate.json", "timing.json"))
    funcs = size(onboard)
    cen_s = float(cen.get("seconds") or 0) if cen.get("status") == "ok" else 0.0
    if funcs and cen_s > 5:
        out["census"], out["functions"] = funcs / (cen_s / 60), funcs
    tr_ok = tr.get("status") == "ok"
    if passes:
        out.update(pass_rates(tim, tr.get("status"), cores))
    scope = (tr.get("numbers") or {}).get("scope")
    if funcs and scope and not tr.get("sampled"):
        out["scope"] = min(1.0, scope / funcs)
    tx_s = float(((tr.get("numbers") or {}).get("hours") or {}).get("translate") or 0) * 3600
    if before_s is not None and cen_s:
        out["fixed_s"] = max(1.0, before_s - cen_s) + max(0.0, after_s)
    elif tr_ok and total_s and cen_s and tx_s and total_s > cen_s + tx_s:
        out["fixed_s"] = total_s - cen_s - tx_s
    return out


def learn(rates, console, machine, cores, got, sampled=False, day=None):
    """rates with one run's measurements (measure()) folded into rates[console][machine]; a sampled run keeps no scope share."""
    e = dict((rates.get(console) or {}).get(machine) or {})
    n = min(int(e.get("runs") or 0), RUNS_KEPT - 1)
    for k in KEYS:
        if k in got and not (k == "scope" and sampled):
            e[k] = round((e[k] * n + got[k]) / (n + 1), 3) if k in e and n else round(got[k], 3)
    if got.get("functions"):
        e["functions"] = ([int(got["functions"])] + list(e.get("functions") or []))[:SIZES_KEPT]
    if any(k in got for k in KEYS):
        e.update(runs=int(e.get("runs") or 0) + 1, cores=cores, at=day or time.strftime("%Y-%m-%d"))
        rates.setdefault(console, {})[machine] = e
    return rates


def game(entry, cores, functions=None, translate=None):
    """One game alone on cores: {"minutes", "census", "translate", "fixed", "core_min", "guessed"}, or None when the
    entry lacks a rate it needs or the game's size is not known and no earlier game gives one."""
    if not entry or any(not entry.get(k) for k in ("census", "prepare", "judge")):
        return None
    sizes = sorted(entry.get("functions") or [])
    guessed = functions is None
    functions = sizes[len(sizes) // 2] if guessed and sizes else functions
    if not functions:
        return None
    n = functions * float(entry.get("scope") or 1.0) if translate is None else min(translate, functions)
    usable = max(0.5, cores - keep_cores(cores))
    census = functions / entry["census"]
    work = (n / entry["prepare"] + n / entry["judge"]) / float(entry.get("use") or 1.0)
    fixed = float(entry.get("fixed_s") or 0) / 60
    return {"minutes": fixed + census + work / usable, "census": census, "translate": work / usable, "fixed": fixed,
            "core_min": census + work, "guessed": guessed, "functions": int(functions), "to_translate": int(n)}


def queue(rates, games, cores, machine):
    """The estimate for games ([{"name", "console", "functions" or None, "translate" or None}]) on machine with cores:
    {"games": [each with its estimate or "why"], "minutes", "machine_hours", "known", "cores", "from", "line"}."""
    rows, src = [], set()
    for g in games:
        entry, frm = pick(rates, g["console"], machine)
        est = game(entry, cores, g.get("functions"), g.get("translate"))
        con = CONSOLES.get(g["console"], g["console"])
        if est:
            src.add(("this machine" if frm == machine else "%s, %s cores" % (frm, entry.get("cores", "?")), entry.get("at", "")))
            rows.append(dict(g, **est))
        else:
            rows.append(dict(g, why="no measured rate for %s yet" % con if not entry else
                             "the listing rate for %s is not measured yet: it is once a game's Onboard ends here" % con
                             if not entry.get("census") else
                             "only the listing rate is measured for %s so far: no conversion has finished here yet" % con
                             if not (entry.get("prepare") and entry.get("judge")) else
                             "its size is not known until its census has run, and no earlier %s game gives one" % con))
    known = [r for r in rows if "minutes" in r]
    usable = max(0.5, cores - keep_cores(cores))
    packed = sum(r["core_min"] for r in known) / usable + sum(r["fixed"] for r in known) / max(1, min(len(known), int(usable)))
    total = max([packed] + [r["minutes"] for r in known]) if known else 0.0
    work = sum(r["core_min"] for r in known) or 1.0
    for r in known:
        r["machine_hours"] = total / 60 * r["core_min"] / work
    est = {"games": rows, "minutes": total, "machine_hours": total / 60, "known": len(known), "cores": cores,
           "from": sorted(src), "at": time.time()}
    est["line"] = say(est)
    assert all(r["minutes"] > 0 for r in known) and total >= max([r["minutes"] for r in known], default=0), "estimate below a game's own time"
    return est


def _t(minutes):
    return "%d min" % round(minutes) if minutes < 90 else "%.1f hours" % (minutes / 60)


def say(est):
    """The estimate in plain words, one paragraph: each game, the total, machine-hours, where the rates came from."""
    if not est["games"]:
        return ""
    parts = []
    for r in est["games"]:
        if "minutes" in r:
            parts.append("%s about %s (listing its %s%d functions %s, converting and checking %d of them %s, sending and unpacking %s)" % (
                r["name"], _t(r["minutes"]), "guessed " if r["guessed"] else "", r["functions"], _t(r["census"]), r["to_translate"],
                _t(r["translate"]), _t(r["fixed"])))
        else:
            parts.append("%s: no estimate (%s)" % (r["name"], r["why"]))
    if not est["known"]:
        return ("Time estimate: none yet. " + "; ".join(parts) + ". It will have one after a pass of that console's conversion, finished "
                "or partly finished, converts at least %d functions here." % MIN_FUNCS)
    frm = "; ".join("%s%s" % (m, ", " + at if at else "") for m, at in est["from"])
    rest = len(est["games"]) - est["known"]
    return ("Time estimate on %d cores: %s. In all about %s, %.1f machine-hours (times the machine's hourly price for the cost)%s. "
            "From rates measured on %s." % (est["cores"], "; ".join(parts), _t(est["minutes"]), est["machine_hours"],
                                           ", not counting the %d game(s) with no estimate" % rest if rest else "", frm))


def against(est, actual_min):
    """How the estimate did, in plain words ('' without one)."""
    if not est or not est.get("known") or not actual_min:
        return ""
    ratio = max(est["minutes"], actual_min) / max(0.1, min(est["minutes"], actual_min))
    return "Estimated %s, took %s (%.1fx %s)." % (_t(est["minutes"]), _t(actual_min), ratio, "over" if est["minutes"] > actual_min else "under")
