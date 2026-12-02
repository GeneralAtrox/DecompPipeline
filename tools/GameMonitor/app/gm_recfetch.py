"""Game Monitor: his recordings on laptop2 and MAGNUS, copied into the game's play data folder (<data>/scene_dumps) on this laptop, so the
recording pick list of steps 6 and 7 (gm_recs.recordings) shows them.

Nearest existing: gm_recs.folders (reads the folders the game's LOCATIONS.md names for recordings on this laptop; this reads the same
section words for laptop2 and MAGNUS) and gm_remote.ssh (one ssh call, the script over stdin; reused, not copied). Only on his click.
One read-only ssh call per machine: it looks under those paths for files the port base wrote (PORTREC1) and sends back, newest first, the
ones not here yet, base64, at most CAP a click. Nothing on the remote machine is changed. A copy is named <machine>-<name>-<6 hex of its
remote path>.ptrec, keeps the remote time, and is replaced only when the remote file changed (autosave.ptrec grows while he plays).
"""
import base64
import hashlib
import os
from pathlib import Path

import gm_onboard
import gm_remote

CAP = 64 << 20  # bytes a machine sends per click; the rest comes on the next click
WORDS = ("record", "replay", "ptrec")
TAG = {"laptop2": "laptop2", "MAGNUS": "magnus"}

BODY = r'''
import base64, glob, hashlib, json, os
P = json.loads(PARAMS)
def name(p):
    b = os.path.basename(p)
    return "%s-%s-%s.ptrec" % (P["tag"], b[:-6] if b.lower().endswith(".ptrec") else b, hashlib.sha1(p.lower().encode()).hexdigest()[:6])
seen = {}
for p in P["paths"]:
    p = p.rstrip("\\/")
    if "*" in p:
        fs = glob.glob(p)
    elif p.lower().endswith(".ptrec"):
        fs = [p]
    else:
        fs = glob.glob(os.path.join(p, "*.ptrec")) if os.path.isdir(p) else []
    for f in fs:
        try:
            st = os.stat(f)
            with open(f, "rb") as h:
                ok = h.read(8) == b"PORTREC1"
        except OSError:
            continue
        if ok:
            seen[os.path.normcase(f)] = (f, st.st_size, int(st.st_mtime))
have, sent, left, size = P["have"], [], 0, 0
for f, n, t in sorted(seen.values(), key=lambda x: -x[2]):
    if have.get(name(f)) == [n, t]:
        continue
    if size + n > P["cap"]:
        left += 1
        continue
    with open(f, "rb") as h:
        sent.append({"path": f, "t": t, "data": base64.b64encode(h.read()).decode()})
    size += n
print("GM-REMOTE " + json.dumps({"found": len(seen), "sent": sent, "left": left}))
'''


def _name(tag, p):
    b = os.path.basename(p)
    return "%s-%s-%s.ptrec" % (tag, b[:-6] if b.lower().endswith(".ptrec") else b, hashlib.sha1(p.lower().encode()).hexdigest()[:6])


def target(game, b):
    """The game's play data folder's scene_dumps: --data-directory in Start Game.bat, else data beside the build, else the game's own."""
    args = b.get("args") or []
    for i, a in enumerate(args[:-1]):
        if a == "--data-directory":
            return Path(args[i + 1]) / "scene_dumps"
    if b.get("exe"):
        return Path(b["exe"]).parent / "data" / "scene_dumps"
    return Path(game["dir"]) / "data" / "scene_dumps" if game.get("dir") else None


def named(game, machine):
    """The paths that machine's section of LOCATIONS.md names for recordings or replays."""
    return [e["path"] for e in ((game.get("loc") or {}).get(machine) or [])
            if any(w in (e["what"] + " " + e["path"]).lower() for w in WORDS) and "..." not in e["path"]]


def offered(game):
    """True when LOCATIONS.md names recordings on laptop2 or MAGNUS for this game (the page shows the button only then)."""
    return any(named(game, m) for m in TAG)


def fetch(game, b):
    """Copy his recordings from laptop2 and MAGNUS: {say, new, to}. b: gm_recs.build(game). ValueError when nothing can be asked."""
    to = target(game, b)
    if not to:
        raise ValueError("This game has no play data folder yet, so there is nowhere to put the recordings.")
    says, new = [], 0
    for m, tag in TAG.items():
        paths = named(game, m)
        if not paths:
            continue
        if m == "laptop2" and gm_onboard.HOLD.exists():
            says.append("laptop2 is on hold, so it was not asked.")
            continue
        have = {}
        if to.is_dir():
            for p in to.glob(tag + "-*.ptrec"):
                st = p.stat()
                have[p.name] = [st.st_size, int(st.st_mtime)]
        r = gm_remote.ssh(gm_remote.HOSTS[m], BODY, {"tag": tag, "paths": paths, "have": have, "cap": CAP}, seconds=300)
        if "_fail" in r:
            says.append("%s could not be asked: %s" % (m, r["_fail"]))
            continue
        to.mkdir(parents=True, exist_ok=True)
        for x in r["sent"]:
            dst = to / _name(tag, x["path"])
            tmp = dst.with_suffix(".part")
            tmp.write_bytes(base64.b64decode(x["data"]))
            os.replace(tmp, dst)
            os.utime(dst, (x["t"], x["t"]))
        new += len(r["sent"])
        says.append("%s: %d recording%s found, %d copied%s." % (m, r["found"], "" if r["found"] == 1 else "s", len(r["sent"]),
                    ", %d more on the next click" % r["left"] if r["left"] else ""))
    if not says:
        raise ValueError("This game's LOCATIONS.md names no recordings on laptop2 or MAGNUS.")
    return {"say": " ".join(says), "new": new, "to": str(to)}
