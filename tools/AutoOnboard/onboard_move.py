"""Move a game's working files (decomp/ and game-data/, with a copy of .work/onboard) from one machine to another, so a step can run where
he wants it. Run from this laptop by the Game Monitor as an ordinary run (detached, time limit, log); this laptop also relays a move
between laptop2 and MAGNUS. The file work is onboard_move_ops.py's, on the machine that holds the folder.

One live copy, always. The order: check both machines -> pack on the source (manifest: every file's size and sha1) -> copy -> unpack into
a staging folder on the target and check every file against the manifest, then fix the records' paths -> set the source's copy aside
(renamed into <game>/.work/moved-to-<machine>-<date>/, after checking nothing changed since the pack) -> rename the staged copy into place
-> the game's LOCATIONS.md rows. Before the set-aside a failure only removes the staging folders; after it, the target is put back and the
source renamed back, so the source is the live copy again. The journal (<game>/.work/moves/<id>.json on this laptop) records each stage:
a move cut off (machine off, run killed) is finished by the next press if it had passed the set-aside, else cleaned up and started again.
The old copy is never deleted here: `delete --journal J` does that, only from his press on the Game Monitor.
Lean by default: only what the target cannot make again cheaply travels (onboard_move_ops REBUILT; --whole carries everything). --seconds
S: the move gives up and rolls back when S seconds have gone (its runner's limit is a few minutes longer, for the rollback). `abort
--game-dir DIR` (the Game Monitor runs it after he presses Stop) rolls back the move left running and ends what it started on either
machine (by the PIDs the staging folders note): its journal then says "stopped".

usage: py -3.12 onboard_move.py move --game-dir DIR --name NAME --locations LOCATIONS.md --from M --from-host H --from-dir D
                                     --to M --to-host H --to-dir D [--seconds S] [--whole]   (H: an ssh host, or "local")
       py -3.12 onboard_move.py delete --journal J
       py -3.12 onboard_move.py abort --game-dir DIR
GM_MOVE_FAIL_AT=<stage> (raise after that stage) and GM_MOVE_DIE_AT=<stage> (stop dead after it) prove the failure and resume paths.

Nearest existing: tools/AutoOnboard/onboard_remote.py - sync() sends the kit, disc files and game_src as file lists and fetch() pulls named
files; nothing moved a workspace folder or kept one live copy, and that file is at the 400-line cap. Its _ssh, _scp and fetch are used here.
"""
import argparse
import json
import os
import pathlib
import shutil
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import onboard_move_ops as OPS  # noqa: E402
import onboard_move_locs  # noqa: E402
import onboard_remote as R  # noqa: E402

MOVED = ["decomp", "game-data"]  # set aside on the source once the target holds them
COPIED = [".work/onboard"]  # the onboarding records: copied, and kept on the source (this laptop's Game Monitor reads its own copy)
FIX = [".work/onboard", "decomp/project.json", "decomp/state"]  # record files whose paths name the game folder
STAGES = ["check", "pack", "copy", "unpack", "setaside", "swap", "records", "clean"]
SAYS = {"check": "checking both machines", "pack": "packing the files", "copy": "copying them", "unpack": "unpacking and checking every file",
        "setaside": "setting the old copy aside", "swap": "putting the new copy in place", "records": "updating LOCATIONS.md", "clean": "tidying up"}
SSH_S = 2400  # one ssh operation (pack and unpack of a few GB with hashing)
DUE = [None]  # when the move gives up (--seconds); None during a rollback, which must always get its turn


def say(msg):
    print("[move %s] %s" % (time.strftime("%H:%M:%S"), msg), flush=True)


def _slash(p):
    return str(p).replace("\\", "/").rstrip("/")


def op(side, P, seconds=SSH_S):
    """One file operation on that side's machine: in this process, or one ssh call with the ops script over stdin."""
    if side["host"] == "local":
        return OPS.run(P)
    if DUE[0]:
        seconds = min(seconds, int(DUE[0] - time.time()))
        if seconds < 30:
            raise MoveError("it ran out of its time limit")
    got = R._ssh(side["host"], OPS.remote_source(), P, OPS.MARK, seconds)
    return {"ok": False, "why": got["_fail"]} if "_fail" in got else got


def stage_dirs(j):
    i = j["id"]
    return {"out": "%s/.work/move-out/%s" % (_slash(j["from"]["dir"]), i), "in": "%s/.work/move-in/%s" % (_slash(j["to"]["dir"]), i),
            "relay": "%s/.work/move-relay/%s" % (_slash(j["game_dir"]), i)}


def save(j):
    p = pathlib.Path(j["path"])
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(j, indent=1), encoding="utf-8")
    os.replace(tmp, p)


def mark(j, stage, **kw):
    j["stages"][stage] = dict(kw, at=time.time())
    j["now"] = stage
    save(j)
    if os.environ.get("GM_MOVE_DIE_AT") == stage:
        say("GM_MOVE_DIE_AT=%s: stopping dead here, as a cut-off would" % stage)
        os._exit(3)
    if os.environ.get("GM_MOVE_FAIL_AT") == stage:
        raise MoveError("GM_MOVE_FAIL_AT=%s: a failure made on purpose after this stage" % stage)


class MoveError(Exception):
    pass


def need(r, what):
    if r.get("ok") is False:
        raise MoveError("%s: %s" % (what, r.get("why") or "no reason given"))
    return r


def copy(j, d):
    """The pack from the source's staging folder to the target's: scp one way, or through this laptop's relay folder."""
    src, dst = j["from"], j["to"]
    s = min(SSH_S, int(DUE[0] - time.time())) if DUE[0] else SSH_S
    if s < 30:
        raise MoveError("it ran out of its time limit")
    if src["host"] == "local" and dst["host"] != "local":
        err = R._scp(dst["host"], [pathlib.Path(d["out"]) / "pack.tgz"], d["in"] + "/", s)
    elif src["host"] != "local" and dst["host"] == "local":
        err = R.fetch(src["host"], d["out"], ["pack.tgz"], d["in"], s)
    elif src["host"] != "local":
        err = R.fetch(src["host"], d["out"], ["pack.tgz"], d["relay"], s) or R._scp(dst["host"], [pathlib.Path(d["relay"]) / "pack.tgz"], d["in"] + "/", s)
        shutil.rmtree(d["relay"], ignore_errors=True)
    else:
        raise MoveError("the source and the target are the same machine")
    if err:
        raise MoveError("copy: " + err)


def forward(j):
    """Every stage not yet done, in order. Raises MoveError (or anything) on the first that fails."""
    d, src, dst, done = stage_dirs(j), j["from"], j["to"], j["stages"]
    parts, lean = MOVED + COPIED, j.get("lean", False)
    if "check" not in done:
        say("1/8 checking %s and %s%s" % (src["machine"], dst["machine"], " (only what cannot be made again travels)" if lean else ""))
        s = need(op(src, {"op": "check", "role": "source", "root": src["dir"], "parts": parts, "lean": lean}), "%s cannot send them" % src["machine"])
        t = need(op(dst, {"op": "check", "role": "target", "root": dst["dir"], "parts": parts, "bytes": s["bytes"], "mkdir": d["in"]}),
                 "%s cannot take them" % dst["machine"])
        if src["host"] != "local" and dst["host"] != "local" and shutil.disk_usage(j["game_dir"]).free < s["bytes"] + (1 << 30):
            raise MoveError("this laptop has too little room to pass %.1f GB between the two machines" % (s["bytes"] / 2**30))
        mark(j, "check", bytes=s["bytes"], files=s["files"], target_free=t["free"])
        say("   %d files, %.2f GB" % (s["files"], s["bytes"] / 2**30))
    if "pack" not in done:
        say("2/8 packing on %s" % src["machine"])
        p = need(op(src, {"op": "pack", "root": src["dir"], "parts": parts, "out": d["out"], "id": j["id"], "lean": lean,
                          "pidfile": d["out"] + "/pack.pid"}), "packing")
        mark(j, "pack", **{k: p[k] for k in ("tar_bytes", "tar_sha1", "bytes", "count", "parts")})
    if "copy" not in done:
        say("3/8 copying %.2f GB from %s to %s" % (done["pack"]["tar_bytes"] / 2**30, src["machine"], dst["machine"]))
        t0 = time.time()
        copy(j, d)
        mark(j, "copy", seconds=round(time.time() - t0, 1))
    if "unpack" not in done:
        say("4/8 unpacking on %s and checking every file against the manifest" % dst["machine"])
        u = need(op(dst, {"op": "unpack", "dir": d["in"], "tar_bytes": done["pack"]["tar_bytes"], "tar_sha1": done["pack"]["tar_sha1"],
                          "old_root": src["dir"], "new_root": dst["dir"], "fix": FIX, "pidfile": d["in"] + "/unpack.pid"}), "checking the copy")
        mark(j, "unpack", checked=u["checked"], fixed=u["fixed"])
        say("   %d files match; paths fixed in %d record files" % (u["checked"], len(u["fixed"])))
    moved = [x for x in MOVED if x in done["pack"]["parts"]]
    if "setaside" not in done:
        say("5/8 setting %s's copy aside" % src["machine"])
        j["aside_name"] = "moved-to-%s-%s" % (dst["machine"].replace(" ", "-"), time.strftime("%Y-%m-%d-%H%M"))
        save(j)
        a = need(op(src, {"op": "setaside", "root": src["dir"], "parts": moved, "name": j["aside_name"], "manifest": d["out"] + "/manifest.json",
                          "to": dst["machine"], "id": j["id"]}), "setting the old copy aside")
        j["set_aside"] = {"machine": src["machine"], "host": src["host"], "path": a["path"], "bytes": a["bytes"]}
        mark(j, "setaside", path=a["path"])
    if "swap" not in done:
        say("6/8 putting the copy in place on %s" % dst["machine"])
        w = need(op(dst, {"op": "swap", "root": dst["dir"], "dir": d["in"], "parts": done["pack"]["parts"], "id": j["id"], "from": src["machine"]}),
                 "putting the copy in place")
        mark(j, "swap", replaced=w.get("replaced", ""))
    if "records" not in done:
        say("7/8 updating %s" % j["locations"])
        j["locations_before"] = pathlib.Path(j["locations"]).read_bytes().decode("utf-8") if pathlib.Path(j["locations"]).is_file() else None
        save(j)
        onboard_move_locs.update(j, moved)
        mark(j, "records")
    if "clean" not in done:
        say("8/8 tidying the staging folders")
        for side, k in ((src, "out"), (dst, "in")):
            r = op(side, {"op": "clean", "dir": d[k]}, 600)
            if not r.get("ok"):
                say("   note: %s on %s was not removed (%s)" % (d[k], side["machine"], r.get("why", "")))
        mark(j, "clean")


def rollback(j, why):
    """After a failure: whatever was swapped in is undone, a set-aside source is renamed back, LOCATIONS.md restored, staging removed.
    The source is then the live copy, as before the move."""
    d, done = stage_dirs(j), j["stages"]
    DUE[0] = None
    notes = []
    if "swap" in done or "setaside" in done:
        r = op(j["to"], {"op": "unswap", "root": j["to"]["dir"], "dir": d["in"], "id": j["id"], "parts": MOVED + COPIED})
        notes.append("target put back" if r.get("ok") else "TARGET NOT PUT BACK: %s" % r.get("why"))
    if "setaside" in done or j.get("aside_name"):
        r = op(j["from"], {"op": "restore", "root": j["from"]["dir"], "parts": MOVED, "name": j.get("aside_name", "-"), "id": j["id"]})
        notes.append("source renamed back (%s)" % ", ".join(r.get("back", [])) if r.get("ok") else "SOURCE NOT RENAMED BACK: %s" % r.get("why"))
    if j.get("locations_before") is not None:
        onboard_move_locs.restore(j)
        notes.append("LOCATIONS.md restored")
    stuck = any("NOT " in n for n in notes)
    if stuck:  # a copy may live only in a staging folder now: keep every folder for an agent, delete nothing
        notes.append("staging folders kept (%s on %s, %s on %s)" % (d["out"], j["from"]["machine"], d["in"], j["to"]["machine"]))
    for side, k in () if stuck else ((j["from"], "out"), (j["to"], "in")):
        r = op(side, {"op": "clean", "dir": d[k]}, 600)
        notes.append("%s staging %s%s" % (side["machine"], "removed" if r.get("ok") else "NOT removed: %s" % r.get("why"),
                                           " (ended process %s)" % r["ended"] if r.get("ended") else ""))
    shutil.rmtree(d["relay"], ignore_errors=True)
    j.update(state="stuck" if stuck else "failed", msg=why, rollback=notes, ended=time.time())
    save(j)
    say("FAILED: %s" % why)
    say("rolled back: %s. The working files are still live on %s." % ("; ".join(notes), j["from"]["machine"]))


def earlier(game_dir):
    """The newest move of this game whose run was cut off (state still running), or None."""
    js = []
    for p in (pathlib.Path(game_dir) / ".work" / "moves").glob("*.json"):
        try:
            js.append(json.loads(p.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass
    js = [x for x in js if x.get("state") == "running"]
    return max(js, key=lambda x: x["started"]) if js else None


def run_move(j, seconds=0):
    DUE[0] = time.time() + seconds if seconds else None
    try:
        forward(j)
    except Exception as e:  # noqa: BLE001 - every failure rolls back the same way
        rollback(j, str(e)[:500])
        return 1
    j.update(state="done", ended=time.time(), msg="")
    save(j)
    say("DONE: %s's working files are now on %s (%d files checked). The old copy is set aside at %s on %s." % (
        j["name"], j["to"]["machine"], j["stages"]["unpack"]["checked"], j["set_aside"]["path"], j["from"]["machine"]))
    return 0


def cmd_move(a):
    old = earlier(a.game_dir)
    if old:
        if "setaside" in old["stages"]:
            say("An earlier move (%s, %s -> %s) was cut off after the old copy was set aside: finishing it." % (old["id"], old["from"]["machine"], old["to"]["machine"]))
            return run_move(old, a.seconds)
        say("An earlier move (%s) was cut off before anything changed: removing its staging folders, then starting again." % old["id"])
        rollback(old, "cut off at %s; cleaned up by the next press" % old.get("now", "the start"))
    side = lambda m, h, d: {"machine": m, "host": h, "dir": d.replace("/", "\\").rstrip("\\")}
    j = {"id": time.strftime("%Y%m%d-%H%M%S"), "game_dir": a.game_dir, "name": a.name, "locations": a.locations, "started": time.time(),
         "from": side(a.from_m, a.from_host, a.from_dir), "to": side(a.to_m, a.to_host, a.to_dir), "stages": {}, "state": "running", "now": "",
         "lean": not a.whole}
    j["path"] = str(pathlib.Path(a.game_dir) / ".work" / "moves" / (j["id"] + ".json"))
    assert j["from"]["machine"] != j["to"]["machine"], "the source and the target are the same machine"
    save(j)
    say("moving %s's working files from %s (%s) to %s (%s); journal %s" % (a.name, j["from"]["machine"], j["from"]["dir"], j["to"]["machine"], j["to"]["dir"], j["path"]))
    return run_move(j, a.seconds)


def cmd_abort(a):
    """After his Stop: the move left running (its runner was ended) is rolled back, its staging folders removed and what it started on
    either machine ended (clean, by the noted PIDs). A move cut off after the set-aside is rolled back too: the source is live again."""
    old = earlier(a.game_dir)
    if not old:
        say("no move of this game is left running: nothing to tidy")
        return 0
    say("tidying the move %s (%s -> %s), stopped at: %s" % (old["id"], old["from"]["machine"], old["to"]["machine"], old.get("now") or "the start"))
    rollback(old, "stopped by you at: %s" % (SAYS.get(old.get("now"), "the start")))
    if old["state"] == "failed":
        old["state"] = "stopped"
        save(old)
    return 0 if old["state"] == "stopped" else 1


def cmd_delete(a):
    j = json.loads(pathlib.Path(a.journal).read_text(encoding="utf-8"))
    sa = j.get("set_aside")
    if j.get("state") != "done" or not sa or j.get("deleted"):
        say("nothing to delete: the move is not done, or its old copy is already gone")
        return 1
    side = {"machine": sa["machine"], "host": sa["host"], "dir": ""}
    say("deleting the old copy %s on %s" % (sa["path"], sa["machine"]))
    r = op(side, {"op": "delete_old", "path": sa["path"], "id": j["id"]}, 1800)
    if not r.get("ok"):
        say("FAILED: %s" % r.get("why"))
        return 1
    j["deleted"] = {"at": time.time(), "freed": r["freed"]}
    save(j)
    say("DONE: %.2f GB freed on %s" % (r["freed"] / 2**30, sa["machine"]))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("move")
    for k in ("game-dir", "name", "locations", "from", "from-host", "from-dir", "to", "to-host", "to-dir"):
        m.add_argument("--" + k, required=True, dest={"from": "from_m", "to": "to_m"}.get(k, k.replace("-", "_")))
    m.add_argument("--seconds", type=int, default=0)
    m.add_argument("--whole", action="store_true")
    d = sub.add_parser("delete")
    d.add_argument("--journal", required=True)
    sub.add_parser("abort").add_argument("--game-dir", required=True)
    a = ap.parse_args(argv)
    return {"move": cmd_move, "delete": cmd_delete, "abort": cmd_abort}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
