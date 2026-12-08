"""onboard_share.py: one game's translate step on two or three machines at once (the user, 2026-12-03: "If we can use
all 3 laptops on one game. We should enable that feature."). autoonboard.py --helper NAME=DIR, once per extra machine
(NAME laptop2, magnus or local; DIR that machine's own folder for its share), turns it on; without it nothing here runs.

Each press, from the main laptop (where autoonboard.py was started):
1. the kit (local HEAD, bundled: onboard_remote.sync with an empty folder, so no disc goes) to every remote machine;
2. each helper packs what it recorded since the home machine last took a pack (tx_share_pack.py pack), copied to the
   home machine (onboard_move.copy, through this laptop when both are remote);
3. the home machine (the one the press names: --here or --host) merges the packs into its one workspace, reopens what a
   merged callee's signature made stale, and deals its open functions into contiguous runs in proportion to each
   machine's measured pace (tx_share_pack.py merge --deal); under MIN_EACH a machine it keeps them all;
4. a helper without the home machine's current setup gets it (tx_share_pack.py seed, copied, plant);
5. each machine's share is written (tx_share.py share), and all run their press at once: the home machine its usual
   one, a helper autoonboard.py --from translate --until translate in its own folder (dedicated, as every run the user
   starts); wave_game's translate step then covers only that machine's share (tx_share.scoped);
6. the translate verdict here gets one line a machine (its "share" key) and the press's totals.
A machine that stops or is slow loses nothing: its functions stay open on the home machine until its rows arrive, and
the next press deals what is open again. Only a helper that drops out holding results not yet copied leaves work that
is done again.

Nearest existing: tools/AutoOnboard/autoonboard.py remote_batch - one machine's press over ssh, run here unchanged as
the home machine's part; the deal, the merge and the helpers beside it are new, and autoonboard.py is over its line cap
(tools/dp_judge.py --part k/n splits a judge run, not a translate pass with its own prepares).
"""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import threading
import time

import onboard_move as M
import onboard_remote as R
import onboard_stages as S

MIN_EACH = 40  # fewer open functions a machine than this: the home machine keeps them all (the last presses)
OP_S = 2400
MARK = "SHARE-OP "
SAY = {"local": "Main laptop", "laptop2": "laptop2", "magnus": "MAGNUS"}
PLAIN = (("NotOwnerException", "could not open the game's Ghidra project"),  # what went wrong, said plainly (the page)
         ("starts with '.'", "could not open the game's Ghidra project: its folder name starts with a dot"),
         ("machines.local.json", "is not set up for this: where DecompPipeline lives there is not recorded"),
         ("GB free", "is short of disk space"), ("no answer", "could not be reached"), ("ssh", "could not be reached"),
         ("scp", "could not be reached"), ("sits out", "sits out this press after its error in the last one"))
OP = r'''
import json, os, pathlib, shutil, subprocess, sys
P = json.loads(PARAMS)
try:
    for d in P["rm"]:
        shutil.rmtree(d, ignore_errors=True)
    for d in P["mkdir"]:
        pathlib.Path(d).mkdir(parents=True, exist_ok=True)
    for f, text in P["files"].items():
        pathlib.Path(f).parent.mkdir(parents=True, exist_ok=True)
        pathlib.Path(f).write_text(text, encoding="utf-8")
    out = {"ok": True}
    if P["args"]:
        pathlib.Path(P["tmp"]).mkdir(parents=True, exist_ok=True)
        env = dict(os.environ, TEMP=P["tmp"], TMP=P["tmp"])
        r = subprocess.run([sys.executable, "-B", P["dp"] + "/tools/" + P["tool"]] + P["args"], capture_output=True,
                           text=True, timeout=P["seconds"], env=env, cwd=P["dp"])
        last = [ln for ln in r.stdout.splitlines() if ln.startswith("{")]
        out = json.loads(last[-1]) if r.returncode == 0 and last else {
            "ok": False, "why": "exit %d: %s" % (r.returncode, (r.stderr or r.stdout).strip()[-400:])}
except Exception as e:
    out = {"ok": False, "why": "%s: %s" % (type(e).__name__, e)}
print("SHARE-OP " + json.dumps(out))
'''


def op(side, tool="", args=(), files=None, mkdir=(), rm=(), seconds=OP_S):
    """One file operation on that side's machine (the OP script: here in a child, there over one ssh call)."""
    P = {"dp": side["dp"], "tool": tool, "args": [str(x) for x in args], "files": files or {}, "mkdir": list(mkdir),
         "rm": list(rm), "seconds": seconds, "tmp": side["project"] + "/.work/tmp/rawc-share"}
    if side["host"] != "local":
        got = R._ssh(side["host"], OP, P, MARK, seconds + 120)
        return {"ok": False, "why": got["_fail"]} if "_fail" in got else got
    try:
        r = subprocess.run([sys.executable, "-I", "-"], input=f"PARAMS = {json.dumps(json.dumps(P))}\n" + OP,
                           capture_output=True, text=True, timeout=seconds + 120)
    except subprocess.TimeoutExpired:
        return {"ok": False, "why": f"no answer within {seconds + 120} s"}
    lines = [ln for ln in r.stdout.splitlines() if ln.startswith(MARK)]
    return json.loads(lines[-1][len(MARK):]) if lines else {"ok": False, "why": (r.stderr or r.stdout).strip()[-400:]}


def ws(s):
    return s["project"] + "/decomp"


def plain(s, why):
    return f"{s['name']} " + next((say for k, say in PLAIN if k in why), "stopped with an error") + "."


def _dp(host, given=None):
    """Where DecompPipeline is on host; a LookupError that names a missing machines.local.json plainly."""
    try:
        return R.remote_dp(host, given, S.TOOL)
    except LookupError as e:
        f = S.TOOL / "machines.local.json"
        raise LookupError(f"{e}" + ("" if f.is_file() else f" ({f} is missing: it is git-ignored, so a new checkout or "
                                                         "worktree needs a copy of the main checkout's)")) from None


def sides(ctx, a):
    """(home, [helpers], [(helper, why) that cannot run]): {"host" (local or an ssh alias), "name", "dp", "project"}."""
    home = {"host": "local", "dp": str(S.TOOL), "project": str(ctx.project)} if not a.host else \
        {"host": a.host, "dp": _dp(a.host, a.remote_dp), "project": a.remote_project}
    out, bad = [], []
    for spec in a.helper:
        host, _, d = spec.partition("=")
        assert host.strip() and d.strip(), f"--helper {spec}: NAME=DIR"
        h = {"host": host.strip().lower(), "project": d}
        try:
            h["dp"] = str(S.TOOL) if h["host"] == "local" else _dp(h["host"])
            out.append(h)
        except LookupError as e:
            bad.append((h, str(e)))
    names = [s["host"] for s in [home] + out + [b[0] for b in bad]]
    assert len(names) == len(set(names)), f"a machine named twice: {names}"
    for s in [home] + out + [b[0] for b in bad]:
        s.update(project=str(s["project"]).replace("\\", "/").rstrip("/"), name=SAY.get(s["host"], s["host"]))
    return home, out, bad


def kit(ctx, s):
    """The local HEAD to that machine (no disc: an empty folder stands in for the game's). None, or what went wrong."""
    stage = ctx.project / ".work" / "share" / "sync"
    stage.mkdir(parents=True, exist_ok=True)
    try:
        got = R.sync(s["host"], S.TOOL, s["dp"], stage, s["project"], None, S.CONSOLES[ctx.console][2], seconds=900)
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    return got.get("error")


def carry(ctx, src, sdir, dst, ddir, tag):
    """sdir/pack.tgz on src to ddir on dst (made already). None, or what went wrong."""
    if src["host"] == dst["host"] == "local":
        pathlib.Path(ddir).mkdir(parents=True, exist_ok=True)
        shutil.copyfile(pathlib.Path(sdir) / "pack.tgz", pathlib.Path(ddir) / "pack.tgz")
        return None
    try:
        M.copy({"from": {"host": src["host"]}, "to": {"host": dst["host"]}},
               {"out": str(sdir), "in": ddir, "relay": str(ctx.project / ".work" / "share" / "relay" / tag)})
    except M.MoveError as e:
        return str(e)
    return None


def _state_file(ctx):
    return ctx.project / ".work" / "share" / "state.json"


def helper_press(ctx, a, h):
    """A helper's own press over its share: {"verdicts": {...}} or {"error": ...} (onboard_remote.run's answer)."""
    args = ["--console", ctx.console, "--name", ctx.name, "--from", "translate", "--until", "translate",
            "--partial-again", "0", "--seconds", str(a.seconds), "--late-seconds", "0"]  # no last tries there: home's
    if h["host"] != "local":
        return R.run(h["host"], h["dp"], h["project"], args, a.seconds)
    cmd = [sys.executable, "-B", str(S.TOOL / "tools" / "bounded.py"), str(a.seconds + 300), "--", sys.executable, "-B",
           str(S.TOOL / "tools" / "AutoOnboard" / "autoonboard.py"), "--project", h["project"], *args, "--here",
           "--user-started"]
    try:
        subprocess.run(cmd, capture_output=True, text=True, timeout=a.seconds + 900, cwd=S.TOOL,  # dedicated (--user-started),
                       creationflags=0x08000000 | 0x00004000 if os.name == "nt" else 0)  # no window, below-normal priority
    except subprocess.TimeoutExpired:
        return {"error": f"no end within {a.seconds + 900} s"}
    f = pathlib.Path(h["project"]) / S.STATE_DIR / "translate.json"
    return {"verdicts": {"translate": json.loads(f.read_text(encoding="utf-8"))}} if f.is_file() else \
        {"error": "it left no translate verdict"}


def press(ctx, a, home_run):
    """Steps 1 to 5 of the module doc around home_run (the home machine's own press). The record finish() needs."""
    try:
        home, hs, bad = sides(ctx, a)
    except LookupError:  # the home machine's own: its press says so plainly (remote_batch)
        return {"ok": home_run(), "home": a.host, "lines": {}, "state": {}, "res": {}, "t": {}}
    sf = _state_file(ctx)
    try:
        state = json.loads(sf.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    ms = state.setdefault("machines", {})
    rec = {"home": home["host"], "state": state, "res": {}, "t": {},
           "lines": {s["host"]: {"name": s["name"], "share": 0, "error": "", "detail": ""}
                     for s in [home] + hs + [b[0] for b in bad]}}
    t0 = time.time()

    def fail(s, why):
        rec["lines"][s["host"]].update(error=plain(s, why), detail=why[:400])
        print(f"onboard: share: {s['name']}: {why[:400]}", flush=True)

    def lap(name):
        nonlocal t0
        rec["t"][name] = round(rec["t"].get(name, 0) + time.time() - t0, 1)
        t0 = time.time()

    for h, why in bad:
        fail(h, why)
    live = []
    for s in [home] + hs:
        err = kit(ctx, s) if s["host"] != "local" else None
        if err:
            fail(s, err)
        elif s is not home and ms.get(s["host"], {}).pop("rest", None):  # it failed last press: its part goes elsewhere
            fail(s, "sits out")
        elif s is not home:
            live.append(s)
    lap("kit")
    inbox, packs, got = home["project"] + "/.work/share/in", [], []
    for h in live:
        m = ms.setdefault(h["host"], {})
        if m.get("key"):
            r = op(h, "tx_share_pack.py", ["pack", ws(h), h["project"] + "/.work/share/out", h["host"], m.get("acked", "")])
            if r.get("ok") is False:
                fail(h, "its results could not be packed (" + r["why"] + ")")
            elif r.get("n"):
                got.append((h, r))
    if got:
        op(home, mkdir=[f"{inbox}/{r['id']}" for _, r in got])
    for h, r in got:
        err = carry(ctx, h, r["dir"], home, f"{inbox}/{r['id']}", r["id"])
        if err:
            fail(h, "its results could not be copied (" + err + ")")
        else:
            packs.append(f"{inbox}/{r['id']}={r['sha1']}")
    lap("packs")
    weights = {s["host"]: max(0.05, float(ms.get(s["host"], {}).get("rate") or 1.0)) for s in [home] + live}
    shf = lambda s: s["project"] + "/.work/tmp/rawc-share/share.json"  # noqa: E731
    r = op(home, "tx_share_pack.py", ["merge", ws(home), *packs, "--deal", json.dumps(weights), "--min-each", MIN_EACH,
                                      "--home", home["host"]])
    lap("merge")
    until = time.time() + a.seconds + 300
    if r.get("ok") is False:
        fail(home, "the machines' results could not be put together (" + r["why"] + ")")
        op(home, "tx_share.py", ["share", ws(home), shf(home)],
           files={shf(home): json.dumps({"role": "home", "mine": [], "others": 0, "until": until})})
        rec["ok"] = home_run()
        return rec
    for aid in r["acked"]:
        host, _, t = aid.rpartition("-")
        if int(t) >= int(str(ms.setdefault(host, {}).get("acked") or "x-0").rpartition("-")[2]):
            ms[host]["acked"] = aid
    shares = r.get("shares") or {}
    rec["merge"] = {k: r[k] for k in ("open", "scope", "recorded", "reopened")} | {"merged": sum(r["merged"].values())}
    seed = None
    for h in [h for h in live if shares.get(h["host"])]:
        k = op(h, "tx_share_pack.py", ["key", h["project"]])
        if k.get("key") == r["key"]:
            continue
        if seed is None:
            seed = op(home, "tx_share_pack.py", ["seed", home["project"], home["project"] + "/.work/share/seed"])
        dst = h["project"] + "/.work/share/seed-in"
        err = seed.get("why") if seed.get("ok") is False else (op(h, mkdir=[dst]).get("why") or
                                                             carry(ctx, home, home["project"] + "/.work/share/seed", h, dst, "seed-" + h["host"]))
        p = {"ok": False, "why": err} if err else op(h, "tx_share_pack.py", ["plant", h["project"], dst, seed["sha1"]])
        if p.get("ok") is False:
            fail(h, "the game's setup could not be copied there (" + p["why"] + ")")
            shares.pop(h["host"])
        else:
            ms[h["host"]] = {"key": r["key"]}  # a fresh plant: no pack of it was taken yet
    if seed:
        op(home, rm=[home["project"] + "/.work/share/seed"])
    lap("seed")
    run = []
    for h in [h for h in live if shares.get(h["host"])]:
        w = op(h, "tx_share.py", ["share", ws(h), shf(h)], files={shf(h): json.dumps(
            {"role": "helper", "machine": h["name"], "mine": shares[h["host"]], "until": until})})
        if w.get("ok") is False:
            fail(h, "its share could not be written (" + w["why"] + ")")
        else:
            run.append(h)
    others = sum(len(shares[h["host"]]) for h in run)
    op(home, "tx_share.py", ["share", ws(home), shf(home)], files={shf(home): json.dumps(
        {"role": "home", "machine": home["name"], "mine": shares.get(home["host"], []) if others else [],
         "others": others, "until": until})})
    lap("shares")
    print("onboard: share: overhead s " + json.dumps(rec["t"]) + f"; open {r['open']}, merged {rec['merge']['merged']}, "
          f"reopened {len(r['reopened'])}, home only {r.get('home_only', 0)}", flush=True)
    for s in [home] + run:
        rec["lines"][s["host"]]["share"] = len(shares.get(s["host"], [])) if others else r["open"]
    threads = [threading.Thread(target=lambda h=h: rec["res"].__setitem__(h["host"], helper_press(ctx, a, h)), daemon=True)
               for h in run]
    for t in threads:
        t.start()
    try:
        rec["ok"] = home_run()
    finally:
        for t in threads:
            t.join(a.seconds + 1000)
    for h in run:
        res = rec["res"].get(h["host"]) or {"error": "it gave no answer"}
        v = (res.get("verdicts") or {}).get("translate") or {}
        if "error" in res or v.get("status") == "error":
            fail(h, res.get("error") or v.get("message", "")[:300])
    return rec


def finish(ctx, rec, v):
    """Step 6 on the home machine's translate verdict v (changed in place): each machine's line, the totals; the pace
    each machine showed is kept for the next deal."""
    n, out, pending, pace = v.setdefault("numbers", {}), {}, 0, 0.0
    ms = rec["state"].setdefault("machines", {})
    for host, line in rec["lines"].items():
        tv = v if host == rec["home"] else ((rec["res"].get(host) or {}).get("verdicts") or {}).get("translate") or {}
        tn = tv.get("numbers") or {}
        got, rate = int(tn.get("recorded this run") or 0), float(tn.get("per minute") or 0)
        if line["error"]:  # nothing of a failed machine counts until its rows arrive
            got, rate = 0, 0.0
            if line["share"]:
                ms.setdefault(host, {})["rest"] = True
        if host != rec["home"]:
            pending += got
        pace += rate
        if line["share"] and rate > 0:
            ms.setdefault(host, {})["rate"] = rate
        out[line["name"]] = {"share": line["share"], "recorded": got, "per minute": rate, "error": line["error"],
                             "detail": line["detail"]}
    if rec["home"] in rec["lines"] and pending:
        n["recorded this run"] = int(n.get("recorded this run") or 0) + pending
        if n.get("rows recorded") is not None and n.get("scope"):
            n["rows recorded"] = min(n["scope"], n["rows recorded"] + pending)  # in the home workspace at the next press
    if pace:
        n["per minute"] = round(pace, 2)
    v["share"] = out
    bad = [x["error"] for x in out.values() if x["error"]]
    v["share_overhead_s"] = rec["t"]
    v["message"] = ("Shared over " + ", ".join(out) + ": " + "; ".join(f"{k} {x['recorded']} of {x['share']}" for k, x in out.items())
                    + ". " + " ".join(bad) + (" Its functions stay open and go to the other machines at the next press. " if bad else " ")
                    + v.get("message", ""))
    sf = _state_file(ctx)
    sf.parent.mkdir(parents=True, exist_ok=True)
    sf.write_text(json.dumps(rec["state"], indent=1), encoding="utf-8")
    return v


def batch(ctx, a, names, verdicts, remote_batch):
    """autoonboard.main's remote batch, shared when --helper is given and the batch holds translate."""
    if not getattr(a, "helper", None) or "translate" not in names:
        return remote_batch(ctx, a, names, verdicts)
    rec = press(ctx, a, lambda: remote_batch(ctx, a, names, verdicts))
    f = ctx.project / S.STATE_DIR / "translate.json"
    try:
        v = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return rec.get("ok", False)
    f.write_text(json.dumps(finish(ctx, rec, v), indent=1) + "\n", encoding="utf-8", newline="\n")
    return rec.get("ok", False)


def local(ctx, a, st, execute):
    """autoonboard.main's stage run here, shared when --helper is given and the stage is translate."""
    if not getattr(a, "helper", None) or st.name != "translate":
        return execute(ctx, st)
    box = {}
    rec = press(ctx, a, lambda: box.__setitem__("v", execute(ctx, st)) or True)
    return finish(ctx, rec, box["v"])
