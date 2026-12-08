"""Bring back and clear: the order of it (onboard_space.py has the file operations, onboard_move.py the journal and the copy) and its command
line. usage:
  py -3.12 onboard_bring.py space --host H --roots R [R ...]
  py -3.12 onboard_bring.py bring --game-dir D --name N --locations L --machine M --host H --remote-dir RD --roots R [R ...] [--clear --pressed]
Stages (the journal in <game>/.work/moves/<id>.json, state running / done / failed): check, pack, copy, verify, unpack, swap, clear,
records. A results-only bring (--results) first takes what the Game Monitor already copied home while the game ran (seed: gm_srvhome's
copy in <game>/.work/results-home/<machine>), so only what changed since its last copy travels. --clear --pressed is the only way the machine's game folder is deleted, and only after the same plan run again finds this laptop
holding everything, nothing changed on the machine since the pack and its git HEAD here.

Nearest existing: tools/AutoOnboard/onboard_move.py - its forward() is the same order for the workspace between two machines (set aside
instead of delete, two parts only); this one carries what the machine holds and ends in the one delete, reusing its mark, copy and stage_dirs.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import onboard_move as M
import onboard_move_locs as L
import onboard_remote as R
from onboard_space import JUNK_PREFIX, JUNK_WORK, RATIO, RESULT_MAX, RESULT_PARTS, SKIP_TOP, _O, _result, dispatch, remote_source

GB = 2**30
SEED_WAIT_S, SEED_TRIES = 300, 3  # a pull of gm_srvhome's copy going on: waited for, then the seed taken again
SWAP_TRIES = 6  # the final renames, run again on a file held open: 1 + 2 + 4 + 8 + 16 s of waiting at most


def say(msg):
    print("[%s] %s" % (time.strftime("%H:%M:%S"), msg), flush=True)


def op(side, P, seconds=3000):
    """One operation on that side's machine: in this process, or one ssh call with the ops script over stdin."""
    if side["host"] == "local":
        return dispatch(P)
    got = R._ssh(side["host"], remote_source(), P, _O.MARK, seconds)
    return {"ok": False, "why": got["_fail"]} if "_fail" in got else got


def mirror_of(j):
    """gm_srvhome's copy of this game's results from that machine (gm_srvhome.mirror: the machine's name as gm_hosts.safe writes it)."""
    return Path(j["game_dir"]) / ".work" / "results-home" / re.sub(r"[^A-Za-z0-9_-]", "_", j["from"]["machine"])


def seed(j, d):
    """A results-only bring: the files gm_srvhome copied home (the files of its manifest, each the size it lists) are copied into this bring's
    staging (seed/), and {rel: [size, mtime_ns as on the machine]} of them is written to seed.json: the pack leaves out every file still the same
    there (onboard_space._HAVE), fill() puts them in the tree. A pull of its own running meanwhile (its .incoming folder, or its manifest
    rewritten during the copy) is waited for (SEED_WAIT_S at most) and the seed taken again, up to SEED_TRIES times; only then does
    everything travel, as before (external review round 2, A1: the app pulled during the bring). Returns (files, bytes)."""
    home, out = mirror_of(j), Path(d["in"]) / "seed"
    have = None
    for _ in range(SEED_TRIES):
        end = time.time() + SEED_WAIT_S
        while (home / ".incoming").exists() and time.time() < end:
            time.sleep(2)
        have = _seed_once(home, out)
        if have is not None:
            break
    have = have or {}
    out.parent.mkdir(parents=True, exist_ok=True)
    (out.parent / "seed.json").write_text(json.dumps(have), encoding="utf-8")
    return len(have), sum(v[0] for v in have.values())


def _seed_once(home, out):
    """One copy of the manifest's files into out: {rel: [size, mtime_ns]}, or None when a pull moved the copy meanwhile (out emptied)."""
    have = {}
    shutil.rmtree(out, ignore_errors=True)
    man_p = home / "manifest.json"
    try:
        m0, man = man_p.stat().st_mtime_ns, json.loads(man_p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        man = {}
    tops = tuple(p + "/" for p in RESULT_PARTS)
    for rel, (size, mt) in sorted(man.items()) if not (home / ".incoming").exists() else []:
        src = home / rel
        if not (rel.startswith(tops) or rel.startswith("decomp-")) or not _result(rel) or size > RESULT_MAX or ".." in rel.split("/"):
            continue
        try:
            if src.stat().st_size != size:
                continue
            (out / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, out / rel)
        except OSError:
            continue
        if (out / rel).stat().st_size == size:
            have[rel] = [size, mt]
    try:
        moved = (home / ".incoming").exists() or man_p.stat().st_mtime_ns != m0
    except (OSError, NameError):
        moved = True
    if moved:
        shutil.rmtree(out, ignore_errors=True)
        return None
    return have


def _have(d):
    try:
        return json.loads((Path(d["in"]) / "seed.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def fill(j, d, parts, kept=None):
    """The seed's files of the parts being brought go into the unpacked tree (only those the remote pack actually skipped in `kept`,
    so stale files from earlier pulls never leak into the unpacked tree and break clear's digest check), then the same path fix-ups."""
    seedd, tree, n = Path(d["in"]) / "seed", Path(d["in"]) / "tree", 0
    tops = tuple(p + "/" for p in parts)
    for rel in (_have(d) if kept is None else kept):
        src, dst = seedd / rel, tree / rel
        if rel.startswith(tops) and not dst.exists() and src.is_file():
            dst.parent.mkdir(parents=True, exist_ok=True)
            os.replace(src, dst)
            n += 1
    if n:
        _O.fixup(tree, j["from"]["dir"], j["to"]["dir"], M.FIX)
    return n


def plan(j, roots):
    """What a bring back would carry and what stands in its way, from the remote's folder and this laptop's: {bring, same, clash, bytes,
    files, left [(name, bytes)], free, local_free}. Every part is compared by digest when both sides have it. A results-only bring (lean
    "results") looks at RESULT_PARTS only, and a part that differs from this laptop's is brought (swap sets the old one aside), not a clash."""
    r, h, lean = j["from"], j["to"], j.get("lean", True)
    s = M.need(op(r, {"op": "space", "roots": roots, "only": r["dir"], "seconds": 900}, 1200), "reading %s on %s" % (r["dir"], r["machine"]))
    g = s["games"][0]
    cand = [(t["name"], t["file"], t) for t in g["top"] if t["name"] not in SKIP_TOP]
    cand += [(".work/" + w["name"], w["file"], w) for w in g["work"] if not (w["name"] in JUNK_WORK or w["name"].startswith(JUNK_PREFIX))]
    cand = [c for c in cand if c[0] in RESULT_PARTS or c[0].startswith("decomp-")] if lean == "results" else cand
    dirs = [n for n, f, _ in cand if not f]
    rd = M.need(op(r, {"op": "digest", "root": r["dir"], "parts": dirs, "lean": lean}), "comparing")["each"] if dirs else {}
    here = [n for n in dirs if os.path.isdir(os.path.join(h["dir"], n))]
    ld = dispatch({"op": "digest", "root": h["dir"], "parts": here, "lean": lean})["each"]
    bring, same, clash, nb, nf = [], [], [], 0, 0
    for n, isfile, t in cand:
        have = os.path.exists(os.path.join(h["dir"], n))
        if have and (isfile or ld[n]["sha256"] == rd[n]["sha256"]):
            same.append(n)
        elif have and n != ".work/onboard" and lean != "results":
            clash.append(n)
        else:
            bring.append(n)
            nb, nf = nb + (t["bytes"] if isfile else rd[n]["bytes"]), nf + (1 if isfile else rd[n]["files"])
    carried = set(bring) | set(same)
    left = [(t["name"], t["bytes"]) for t in g["top"] if t["name"] not in carried and t["name"] != ".work"]
    left += [(".work/" + w["name"], w["bytes"]) for w in g["work"] if ".work/" + w["name"] not in carried]
    return {"bring": bring, "same": same, "clash": clash, "bytes": nb, "files": nf, "left": left, "free": s["free"], "all": g["bytes"],
            "local_free": shutil.disk_usage(_O._existing(h["dir"])).free}


def record(j, parts, cleared):
    """LOCATIONS.md: this laptop's section says the working files are here (a dated block, as a move writes it); the machine's own rows
    for the deleted folder lose their backticks (so no reader takes them for a live copy) and say deleted."""
    p = Path(j["locations"])
    if not p.is_file():
        return "no LOCATIONS.md at %s: not updated" % p
    raw = p.read_bytes().decode("utf-8")
    nl = "\r\n" if "\r\n" in raw else "\n"
    lines, day, src, root = raw.split(nl), time.strftime("%Y-%m-%d"), j["from"]["machine"], j["to"]["dir"].rstrip("\\")
    if cleared:
        rd = L._norm(j["from"]["dir"])
        sec = L._section(lines, src)
        for i in range(*(sec or (0, 0))):
            lines[i] = re.sub(r"`([A-Za-z]:\\[^`]+)`", lambda m: (m.group(1) + " (deleted %s)" % day) if L._norm(m.group(1)).startswith(rd) else m.group(0), lines[i])
        if sec:
            lines[sec[0] + 1:sec[0] + 1] = ["- Cleared %s: this game's folder here was deleted after its results were brought back to the main laptop (Game Monitor, Bring back and clear)." % day]
    if parts:
        block = ["", "### Working files (brought back from %s by the Game Monitor, %s)" % (src, day), "- Project folder (holds the working files since %s): `%s\\`" % (day, root)]
        block += ["- Workspace (brought back from %s on %s): `%s\\decomp\\`" % (src, day, root)] if "decomp" in parts else []
        block += ["- Extracted data (brought back from %s on %s): `%s\\game-data\\`" % (src, day, root)] if "game-data" in parts else []
        sec = L._section(lines, "Main laptop")
        if sec is None:
            lines += ["", L.HEAD["Main laptop"]] + block
        else:
            lines[sec[0] + 1:sec[0] + 1] = block
    p.write_bytes(nl.join(lines).encode("utf-8"))
    if "decomp" in parts and not L._check(p, "Main laptop", root):
        raise M.MoveError("LOCATIONS.md was written but its rows do not read back as the new home")
    return "LOCATIONS.md updated"


def forward(j, a):
    d, r, h, done = M.stage_dirs(j), j["from"], j["to"], j["stages"]
    if "check" not in done:
        say("1/7 looking at %s on %s and on this laptop" % (r["dir"], r["machine"]))
        u = M.need(op(r, {"op": "users", "root": r["dir"]}), "checking nothing uses the folder")["users"]
        if u:
            raise M.MoveError("something is using the game's folder on %s (%s); wait until it ends" % (r["machine"], "; ".join(u[:3])))
        p = plan(j, a.roots)
        if p["clash"]:
            raise M.MoveError("%s differ%s between the two machines: an agent must say which is current, so nothing was changed" % (
                ", ".join(p["clash"]), "s" if len(p["clash"]) == 1 else ""))
        est = int(p["bytes"] * RATIO)
        if p["free"] < est + GB:
            raise M.MoveError("%s has %.1f GB free and packing needs about %.1f GB there; free some room on it first" % (r["machine"], p["free"] / GB, (est + GB) / GB))
        if p["local_free"] < est + p["bytes"] + GB:
            raise M.MoveError("this laptop has %.1f GB free and bringing the files back needs about %.1f GB" % (p["local_free"] / GB, (est + p["bytes"] + GB) / GB))
        M.mark(j, "check", **{k: p[k] for k in ("bring", "same", "bytes", "files", "left", "all")})
        say("   %d files, %.2f GB to bring%s; %.2f GB of %s's folder stays behind (rebuilt by the steps, or not needed)" % (
            p["files"], p["bytes"] / GB, "" if p["bring"] else " (nothing: this laptop already holds them)", sum(b for _, b in p["left"]) / GB, r["machine"]))
    parts, c = done["check"]["bring"], done["check"]
    if parts and j.get("lean") == "results" and "seed" not in done:
        n, b = seed(j, d)
        M.mark(j, "seed", files=n, bytes=b)
        say("   %d files (%.1f MB) are already here, copied while it ran; only what changed since travels" % (n, b / 2**20) if n else
            "   nothing copied while it ran is usable here; everything travels")
    if parts and "pack" not in done:
        say("2/7 packing on %s (one archive, about %.1f GB at most)" % (r["machine"], c["bytes"] * RATIO / GB))
        k = M.need(op(r, {"op": "pack", "root": r["dir"], "parts": parts, "out": d["out"], "id": j["id"], "lean": j.get("lean", True), "pidfile": d["out"] + "/pack.pid",
                          "have": _have(d)}, 3000), "packing")
        s = M.need(op(r, {"op": "sha256", "path": d["out"] + "/pack.tgz"}), "hashing the archive")
        M.mark(j, "pack", **{x: k[x] for x in ("tar_bytes", "tar_sha1", "bytes", "count", "parts")}, kept=k.get("kept"), sha256=s["sha256"])
    if parts and "copy" not in done:
        pk = done["pack"]
        Path(d["in"]).mkdir(parents=True, exist_ok=True)
        say("3/7 copying %.2f GB from %s" % (pk["tar_bytes"] / GB, r["machine"]))
        t0 = time.time()
        M.SSH_S = a.seconds or M.SSH_S
        M.copy(j, d)
        M.mark(j, "copy", seconds=round(time.time() - t0, 1))
    if parts and "verify" not in done:
        say("4/7 checking the copy: size and SHA-256 of the archive on both machines")
        pk, s = done["pack"], dispatch({"op": "sha256", "path": d["in"] + "/pack.tgz"})
        if s["sha256"] != pk["sha256"] or s["bytes"] != pk["tar_bytes"]:
            raise M.MoveError("the copy differs from the archive made on %s (SHA-256 %s here, %s there)" % (r["machine"], s["sha256"][:12], pk["sha256"][:12]))
        M.mark(j, "verify", sha256=s["sha256"], bytes=s["bytes"])
        say("   the same %d bytes, SHA-256 %s on both" % (s["bytes"], s["sha256"][:16]))
    if parts and "unpack" not in done:
        pk = done["pack"]
        say("5/7 unpacking and checking every file against the archive's list")
        u = M.need(dispatch({"op": "unpack", "dir": d["in"], "tar_bytes": pk["tar_bytes"], "tar_sha1": pk["tar_sha1"], "old_root": r["dir"], "new_root": h["dir"],
                             "fix": M.FIX, "pidfile": d["in"] + "/unpack.pid"}), "checking the copy")
        if u["checked"] != pk["count"]:
            raise M.MoveError("%d files unpacked but %d were packed" % (u["checked"], pk["count"]))
        f = fill(j, d, parts, pk.get("kept")) if "seed" in done else 0
        M.mark(j, "unpack", checked=u["checked"], fixed=u["fixed"], seeded=f)
        say("   %d of %d files match%s" % (u["checked"], pk["count"], "; %d more were already here" % f if f else ""))
    if parts and "swap" not in done:
        for k in range(SWAP_TRIES):  # 2026-12-05, Dynamite Cop: "[WinError 5] Access is denied" on the final rename of decomp (a file
            w = dispatch({"op": "swap", "root": h["dir"], "dir": d["in"], "parts": parts, "id": j["id"], "from": r["machine"]})  # held a moment)
            if w.get("ok") is not False or "PermissionError" not in str(w.get("why")) or k == SWAP_TRIES - 1:
                break
            say("   a file was held open while it was put in place (%s); trying again in %d s" % (str(w.get("why"))[:120], 2 ** k))
            time.sleep(2 ** k)  # swap carries on from the parts already in place (onboard_move_ops.swap)
        w = M.need(w, "putting the files in place")
        M.mark(j, "swap", replaced=w.get("replaced", ""))
    if a.clear and "clear" not in done:
        clear(j, a, d)
    if "records" not in done:
        say("6/7 " + record(j, parts, a.clear))
        M.mark(j, "records")
    for side, k in ((r, "out"), (h, "in")):
        if not (a.clear and side is r):  # the remote's staging goes with its folder
            say("   %s staging %s" % (side["machine"], "removed" if op(side, {"op": "clean", "dir": d[k]}, 600).get("ok") else "not removed"))


def clear(j, a, d):
    """Only after everything is here and equal: the same plan again must find nothing to bring and nothing in conflict, nothing wrote on
    the remote since the pack, and the remote's git HEAD is on this laptop. Then the one delete."""
    assert a.clear and a.pressed, "clearing needs --clear and --pressed (his press on the Game Monitor, or the command line's flag)"
    r, h = j["from"], j["to"]
    assert r["host"] != "local" and r["machine"] != "Main laptop", "never on this laptop"
    say("7/7 checking this laptop holds everything before clearing %s" % r["machine"])
    p = plan(j, a.roots)
    if (p["bring"] and p["bring"] != [".work/onboard"]) or p["clash"]:
        raise M.MoveError("this laptop does not hold everything yet (%s); %s was not cleared" % (", ".join(p["bring"] + p["clash"]), r["machine"]))
    pk = j["stages"].get("pack")
    if pk:
        w = M.need(op(r, {"op": "unchanged", "root": r["dir"], "manifest": d["out"] + "/manifest.json", "parts": pk["parts"], "have": _have(d)}),
                   "checking nothing changed on %s" % r["machine"])
        if not w["ok"]:
            raise M.MoveError("files changed on %s while they were copied (%s); run it again" % (r["machine"], w.get("why", "")))
    head = M.need(op(r, {"op": "githeads", "root": r["dir"]}), "reading git")["head"]
    if head and subprocess.run(["git", "-C", h["dir"], "cat-file", "-e", head + "^{commit}"], capture_output=True).returncode:
        raise M.MoveError("the game's git on %s has a commit (%s) this laptop does not have; push or fetch it first" % (r["machine"], head[:10]))
    k = M.need(op(r, {"op": "delete_game", "path": r["dir"], "roots": a.roots, "pressed": True, "remote": True}, 3600), "deleting the folder on %s" % r["machine"])
    M.mark(j, "clear", freed=k["freed"], files=k["files"])
    say("   deleted %s on %s: %.2f GB, %d files freed" % (r["dir"], r["machine"], k["freed"] / GB, k["files"]))


def cmd_bring(a):
    side = lambda m, h, x: {"machine": m, "host": h, "dir": x.rstrip("/") if x.startswith("/") else x.replace("/", "\\").rstrip("\\")}  # a Linux server's folder stays POSIX
    j = {"id": time.strftime("%Y%m%d-%H%M%S") + "b", "game_dir": a.game_dir, "name": a.name, "locations": a.locations, "started": time.time(), "bring": True,
         "from": side(a.machine, a.host, a.remote_dir), "to": side("Main laptop", "local", a.game_dir), "stages": {}, "state": "running", "now": "",
         "lean": "results" if a.results else True}
    assert j["from"]["host"] != "local", "the source is a remote machine"
    j["path"] = str(Path(a.game_dir) / ".work" / "moves" / (j["id"] + ".json"))
    M.save(j)
    say("bringing %s's results back from %s (%s)%s; journal %s" % (a.name, a.machine, j["from"]["dir"], " and clearing it" if a.clear else "", j["path"]))
    try:
        forward(j, a)
    except Exception as e:  # noqa: BLE001 - every failure ends the same way: staging removed, the machine untouched
        d, done = M.stage_dirs(j), j["stages"]
        notes = []
        for side_, k in ((j["from"], "out"), (j["to"], "in")):
            if "clear" in done and side_ is j["from"]:
                continue
            notes.append("%s staging %s" % (side_["machine"], "removed" if op(side_, {"op": "clean", "dir": d[k]}, 600).get("ok") else "NOT removed"))
        j.update(state="failed", msg=str(e)[:500], rollback=notes, ended=time.time())
        M.save(j)
        after = ("The files are on this laptop; %s is untouched. Press Clear from %s to finish." % (a.machine, a.machine)) if "swap" in done and "clear" not in done \
            else "Nothing on %s was touched or deleted. Press Bring back again to retry." % a.machine
        say("FAILED: %s" % e)
        say("%s (%s)" % (after, "; ".join(notes)))
        return 1
    j.update(state="done", ended=time.time(), msg="")
    M.save(j)
    say("DONE: %d files checked%s. The results are on this laptop." % (j["stages"].get("unpack", {}).get("checked", 0), "; %s is cleared" % a.machine if a.clear else ""))
    return 0


def cmd_space(a):
    s = op({"host": a.host}, {"op": "space", "roots": a.roots, "seconds": 600}, 900)
    print(json.dumps(s))
    return 0 if s.get("ok") else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("space")
    s.add_argument("--host", required=True)
    s.add_argument("--roots", nargs="+", required=True)
    b = sub.add_parser("bring")
    for k in ("game-dir", "name", "locations", "machine", "host", "remote-dir"):
        b.add_argument("--" + k, required=True, dest=k.replace("-", "_"))
    b.add_argument("--roots", nargs="+", required=True)
    b.add_argument("--clear", action="store_true")
    b.add_argument("--pressed", action="store_true", help="his press on the Game Monitor (or the command line's own flag): required with --clear")
    b.add_argument("--seconds", type=int, default=0, help="the copy's own time limit")
    b.add_argument("--results", action="store_true", help="only what the report and the repair need (onboard_space.RESULT_FILES): a Translator coverage game")
    a = ap.parse_args(argv)
    assert a.cmd != "bring" or not a.clear or a.pressed, "--clear needs --pressed"
    return {"space": cmd_space, "bring": cmd_bring}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
