"""Game Monitor: the build he plays and the session recordings on this laptop, worked out from the game's own files.

Nearest existing: gm_visible.read_bat (follows Start Game.bat to the exe and its arguments; reused here) and port/tools/replay_compare.py
last_vblank (reads a recording's length; the same layout is read here without importing the tool). Neither lists the recordings a play
left behind. Where the port base writes them (read from the code): <data>/scene_dumps/<stamp>.ptrec when he presses F9 / Copy agent prompt
(port/base/scene_dump.h), <log folder>/crash-<time>.ptrec after a crash and killed-<time>.ptrec after a run killed from outside
(base/game_log.h, base/host_data.cpp), and autosave.ptrec beside the log while a run is going (base/game_log.h --game-log-save).
Recording is on in every play run unless --record off is given (base/session.c g_record = 1).
"""
import hashlib
import struct
import time
from pathlib import Path

import gm_recfetch
import gm_visible

KEEP_HOW = "Recording is always on while you play. Press F9 in the game (Copy agent prompt) to keep the session so far as a recording."
KIND = {"scene": "kept with F9", "crash": "saved when the game crashed", "killed": "saved when the game was closed from outside",
        "autosave": "saved while playing", "laptop2": "copied from laptop2", "magnus": "copied from MAGNUS"}
_HASH = {}


def _day(t):
    return time.strftime("%d %b %Y, %H:%M", time.localtime(t))


def build(game):
    """The build Start Game.bat runs: {ok, why, exe, dir, name, map, when, hash, args, env, how, log, bat}. ok False with a plain reason."""
    bat = gm_visible.bat_of(game) if game.get("dir") else None
    if not bat:
        return {"ok": False, "why": "This game has no Start Game.bat in its folder yet, so there is no build you play."}
    try:
        b = gm_visible.read_bat(bat)
    except OSError:
        return {"ok": False, "why": "The game's Start Game.bat could not be read."}
    exe = Path(b["build"]) if b.get("build") else None
    out = dict(b, bat=str(bat), exe=str(exe or ""), ok=False)
    if not exe:
        return dict(out, why="Start Game.bat does not say which build it starts.")
    if not exe.is_file():
        return dict(out, why="The build you play is not on this laptop yet: Start Game.bat has not made it.")
    st = exe.stat()
    key = (str(exe), st.st_mtime, st.st_size)
    if key not in _HASH:
        h = hashlib.sha256()
        with open(exe, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        _HASH[key] = h.hexdigest()[:16]
    mp = exe.with_suffix(".map")
    return dict(out, ok=True, why="", dir=str(exe.parent), name=exe.name, map=str(mp) if mp.is_file() else "", when=_day(st.st_mtime),
                hash=_HASH[key], size=st.st_size)


def blanks(path):
    """(vertical blanks the recording ends at, header text) from the PORTREC1 layout (base/session.c), or (0, '') if unreadable."""
    try:
        with open(path, "rb") as f:
            data = f.read()
        if data[:8] != b"PORTREC1":
            return 0, ""
        n = struct.unpack_from("<I", data, 8)[0]
        head, at = data[12:12 + n].decode("utf-8", "replace"), 12 + n
        for _ in range(4):
            at += 4 + struct.unpack_from("<I", data, at)[0]
        return struct.unpack_from("<II", data, at)[1], head
    except (OSError, struct.error):
        return 0, ""


def rate(game, b):
    """Vertical blanks a second: 50 for a European disc, else 60 (only for the length shown in plain words)."""
    return 50 if "(Europe)" in " ".join(b.get("args") or []) + str(game.get("disc") or "") else 60


def folders(game, b=None):
    """Where this game's recordings can be on this laptop: [(folder, kind)]."""
    b = b or build(game)
    data = []
    if b.get("log"):
        lg = Path(b["log"]).parent
        data.append(lg.parent if lg.name.lower() == "logs" else lg)
    args = b.get("args") or []
    for i, a in enumerate(args[:-1]):
        if a == "--data-directory":
            data.append(Path(args[i + 1]))
    if b.get("exe"):
        data.append(Path(b["exe"]).parent / "data")
    if game.get("dir"):
        data.append(Path(game["dir"]) / "data")
    out = []
    for d in data:
        out += [(d / "scene_dumps", "scene"), (d / "logs", "log"), (d, "log")]
    if b.get("log"):
        out.append((Path(b["log"]).parent, "log"))
    for e in ((game.get("loc") or {}).get("Main laptop") or []):  # a folder LOCATIONS.md names for recordings or replays
        if "record" in e["what"].lower() or "replay" in e["what"].lower():
            out.append((Path(e["path"]), "named"))
    seen, uniq = set(), []
    for f, k in out:
        key = str(f).lower().rstrip("\\/")
        if key not in seen and f.is_dir():
            seen.add(key)
            uniq.append((f, k))
    return uniq


def recordings(game, limit=8):
    """The recordings found, newest first: [{path, name, when, t, minutes, blanks, say}]. Only files the port base wrote (PORTREC1)."""
    b = build(game)
    rate_, found = rate(game, b), {}
    for f, kind in folders(game, b):
        for p in f.glob("*.ptrec"):
            n = p.name.lower()
            k = (n.split("-")[0] if n.startswith(("laptop2-", "magnus-")) else "crash" if n.startswith("crash-") else "killed" if n.startswith("killed-") else "autosave" if n == "autosave.ptrec"
                 else "scene" if kind in ("scene", "named") else None)
            if k and str(p).lower() not in found and p.is_file():
                found[str(p).lower()] = (p, k)
    rows = []
    for p, k in sorted(found.values(), key=lambda x: -x[0].stat().st_mtime)[:limit * 3]:
        vb, _ = blanks(p)
        if not vb:
            continue
        mins = vb / rate_ / 60
        rows.append({"path": str(p), "name": p.name, "t": p.stat().st_mtime, "when": _day(p.stat().st_mtime), "blanks": vb, "minutes": round(mins, 1),
                     "say": "%s, about %s (%s)" % (_day(p.stat().st_mtime), "%d minute%s" % (round(mins), "" if round(mins) == 1 else "s") if mins >= 1
                                                   else "%d seconds" % round(mins * 60), KIND[k])})
    return rows[:limit]


def pick(game, path=None):
    """The recording he picked from the list (never a typed path), else the newest; None when the game has none."""
    rs = recordings(game)
    if path:
        r = next((x for x in rs if x["path"].lower() == str(path).lower()), None)
        if not r:
            raise ValueError("That recording is no longer in the game's folders.")
        return r
    return rs[0] if rs else None


def game_args(b, data_dir=None):
    """The .bat's game arguments for a run that is not his play: --log and --seconds are left to the tool, and his data folder (saves,
    settings) is swapped for the run's own (the recording carries the saves and options the game read, base/session.c)."""
    args, out, i = list(b.get("args") or []), [], 0
    while i < len(args):
        a = args[i]
        if a in ("--log", "--seconds", "--data-directory") and i + 1 < len(args):
            if a == "--data-directory" and data_dir:
                out += [a, str(data_dir)]
            i += 2
            continue
        out.append(a)
        i += 1
    return out


def info(game):
    """What the pages show about the build and the recordings: one plain line each; paths and hash for Details."""
    b = build(game)
    rs = recordings(game) if b.get("ok") or b.get("log") else []
    return {"build": {k: b.get(k, "") for k in ("ok", "why", "exe", "when", "hash", "map", "how", "bat")},
            "build_say": "the build you play, from %s" % b["when"] if b.get("ok") else b["why"],
            "recs": [{k: r[k] for k in ("path", "name", "say", "blanks")} for r in rs],
            "rec_folders": [str(f) for f, _ in folders(game, b)] if b.get("exe") or b.get("log") else [],
            "no_rec": "" if rs else "This game has no recording yet. Play it with recording on, then come back.", "keep_how": KEEP_HOW,
            "fetch": gm_recfetch.offered(game)}
