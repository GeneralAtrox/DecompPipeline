"""Game Monitor: "Add several games" on a server's card. Lists every disc of the consoles a queue takes (gm_srvcons.QUEUE: Dreamcast, Xbox 360) found under the Integrations folder (loose discs, packed
.7z/.zip files, and games already listed), leaves out prototypes and demo discs, and puts the ticked ones on a server's queue in one press.
A disc with no project yet gets one the way the new-game wizard makes it (gm_wizard.game_for_start, then gm_wait.remember_new: the game's
folder is the project, its display name comes from the disc's file name). A packed disc headed to a machine with a disc bucket is queued as
it is: the server fetches it from the bucket, checks it against this laptop's archive (size and SHA-256) and unpacks it (gm_bucket.py,
gm_bucketrun.py). Only for a machine with no bucket is it unpacked here first, one at a time, by the wizard's own unpacking
(gm_unpack.begin), and joins the queue when it is out. Games added here are Translator coverage only unless he unticks it
(tools/AutoOnboard/onboard_coverage.py). "Share across these servers" deals the ticked games out evenly by disc size.
Nothing here starts a server or a queue: Start the queue (gm_srvqueue.start_route, his press) stays the only way. No AWS call is made.

State: GM_DATA/srvbatch.json (the packed discs waiting to be unpacked, and the ones that failed), read by tick() from gm_srvqueue.tick.
Nearest existing: gm_srvqueue.add / choices (one game already in the list, one at a time) and gm_wizard.candidates (one disc, one name typed);
this lists all discs at once, derives the names, and calls those same functions per game instead of making a second project path.
"""
import json
import os
import re
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gm_hosts  # noqa: E402

SKIP = re.compile(r"prototype|dream[ _-]?on|\bdemo\b|demo ?disc", re.I)
OWN = ("port", "decomp", "game-data", "Start Game.bat", "progress.json")  # marks of a project that was not set up by this queue
REGION = ("europe", "usa", "world", "japan")  # the copy ticked first when a game has several
RETAIL = re.compile(r"\((usa|europe|japan|world|france|germany|spain|italy)\b[^)]*\)", re.I)
LOCK = threading.RLock()
FILE = gm_hosts.DATA / "srvbatch.json"


def _read():
    try:
        return json.loads(FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"items": []}


def _write(d):
    gm_hosts._ro()
    FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(str(FILE) + ".tmp")
    tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
    os.replace(tmp, FILE)


def _human(b):
    return "%.1f GB" % (b / 1e9) if b >= 1e9 else "%d MB" % (b // 1e6)


def _size(path):
    """A disc's size: its folder's files one level down (the .cue and its tracks), or the packed file itself."""
    p = Path(path)
    try:
        if p.suffix.lower() in (".7z", ".zip", ".rar"):
            return p.stat().st_size
        return sum(e.stat().st_size for e in os.scandir(p.parent) if e.is_file())
    except OSError:
        return 0


def _title(stem):
    return re.sub(r"\s+", " ", re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", stem)).strip(" -.")


def _region(stem):
    t = " ".join(re.findall(r"\(([^)]*)\)", stem)).lower()
    return next((i for i, r in enumerate(REGION) if r in t), len(REGION))


def _first_tag(stem):
    m = re.search(r"\(([^)]*)\)", stem)
    return m.group(1) if m else ""


def consoles():
    """The consoles a queue takes, in gm_srvcons.QUEUE's order, as the wizard describes them ({name, key, folder, ...})."""
    import gm_srvcons
    import gm_wizard
    by = {c["folder"]: c for c in gm_wizard.consoles() if c["level"] != "no"}
    return [by[f] for f in gm_srvcons.QUEUE if f in by]


def _con_of(r):
    """A row's console name (a record kept from before rows carried one: the first console)."""
    return r.get("con") or consoles()[0]["name"]


def _queued():
    """{gid: (machine, state, plain line)} over every machine's queue (gm_srvqueue.view)."""
    import gm_srvqueue
    out = {}
    for m in gm_hosts.added_names():
        for i in gm_srvqueue.load(m)["items"]:
            out[i["gid"]] = (m, i["state"], gm_srvqueue.SAY.get(i["state"], i["state"]))
    return out


def _fresh(path, suffixes):
    """The first disc image or packed file in a listed game's own folder (a game whose LOCATIONS.md names no disc), else None."""
    import gm_unpack
    found = []
    try:
        for root, dirs, files in os.walk(path):
            dirs[:] = [d for d in dirs if d.lower() not in (".work", ".git", "decomp", "port", "game-data", "data", "artifacts", "extracted") and root[len(path):].count(os.sep) < 3]
            found += [os.path.join(root, f) for f in files if f.lower().endswith(tuple(suffixes) + gm_unpack.EXTS)]
    except OSError:
        return None
    found.sort(key=lambda p: (p.lower().endswith(gm_unpack.EXTS), p.lower()))
    return found[0] if found else None


def _aside(con, suf):
    """{title lower: (title, disc path)}: the retail discs kept in the console's folder of symbol sets (gm_srvcons "aside": Integrations\\DreamCast\\PDBs;
    a region tag, not a prototype, not a symbol set in [brackets]). gm_data.NOT_GAMES hides that folder from every other list; on 2026-12-04 six bucket games never showed here."""
    import gm_data
    import gm_srvcons
    import gm_unpack
    out, name = {}, gm_srvcons.QUEUE[con["folder"]].get("aside")
    if not name:
        return out
    top = gm_data.INTEG / con["folder"] / name
    try:
        kids = sorted((e for e in os.scandir(top) if e.is_dir() and RETAIL.search(e.name) and not SKIP.search(e.name) and not e.name.startswith("[")), key=lambda e: e.name.lower())
    except OSError:
        return out
    for k in kids:
        found = []
        for root, dirs, files in os.walk(k.path):
            dirs[:] = [] if root[len(k.path):].count(os.sep) >= 1 else dirs
            found += [os.path.join(root, f) for f in files if f.lower().endswith(tuple(suf) + gm_unpack.EXTS)]
        found.sort(key=lambda f: (f.lower().endswith(gm_unpack.EXTS), f.lower()))
        if found:
            t = _title(k.name)
            out[t.lower()] = (t, found[0])
    return out


def _tx_status(d):
    """(done_zero_fail, short status): a game is Done only when translate finished with 0 non-PASS functions."""
    root = Path(d)
    tsvs = [p for p in [root / "decomp" / "state" / "wave_game_translate.tsv"] + sorted(root.glob("decomp-*/state/wave_game_translate.tsv")) if p.is_file()]
    if not tsvs:
        return False, ""
    tot = ok = 0
    for tsv in tsvs:
        try:
            for ln in tsv.read_text(encoding="utf-8", errors="replace").splitlines()[1:]:
                parts = ln.split("\t")
                if len(parts) >= 2 and parts[1]:
                    tot += 1
                    if parts[1] == "PASS":
                        ok += 1
        except OSError:
            continue
    if not tot:
        return False, ""
    fail = tot - ok
    verdict_ok = False
    try:
        v = json.loads((root / ".work" / "onboard" / "translate.json").read_text(encoding="utf-8"))
        verdict_ok = v.get("status") == "ok"
    except (OSError, ValueError):
        pass
    if fail == 0 and verdict_ok:
        return True, "Done (0 failures)"
    return False, "%d failures (%d/%d PASS)" % (fail, ok, tot) if fail else "%d PASS (in progress)" % ok


def scan(machine=None):
    """[{key, name, con, size, size_h, state, done, can, tick, why, group, packed, dir, path, in_bucket}] and a count of listed games with no disc found."""
    import gm_bucket
    rows, nodisc = [], 0
    for con in consoles():
        nodisc += _scan(con, rows)
    has_list = bool(machine and gm_bucket.listed(machine))
    for r in rows:
        r["in_bucket"] = bool(gm_bucket.in_bucket(machine, r["path"])) if has_list else None
    best = {}
    for r in sorted(rows, key=lambda r: (not r["in_bucket"] if has_list else False, r["packed"], _region(Path(r["path"]).stem), r["path"].lower())):
        best.setdefault(r["group"], r["key"])
    rows = [r for r in rows if best[r["group"]] == r["key"]]  # one copy per game: no duplicate rows
    import gm_reference
    gm_reference.mark(rows)
    for r in rows:
        ready = (r["in_bucket"] is not False)
        r["tick"] = bool(r["can"] and ready and not r.get("done"))
    rows.sort(key=lambda r: (bool(r.get("done")), not r["can"], r["name"].lower()))
    return {"rows": rows, "nodisc": nodisc, "has_bucket": has_list}


def _scan(con, rows):
    """One console's rows, added to rows. Returns its count of listed games with no disc found."""
    import gm_data
    import gm_onboard
    import gm_routes
    import gm_srvcons
    import gm_unpack
    import gm_wizard
    sys.path.insert(0, str(gm_onboard.KIT / "tools" / "AutoOnboard"))  # the kit's safe folder-name rule
    import onboard_safename
    games = gm_routes.GAMES()
    suf, q = gm_onboard.SUFFIX[con["key"]], _queued()
    pend = {p["key"]: p for p in _read()["items"]}
    taken, nodisc = {g["name"].lower() for g in games if g["console"] == con["name"]}, 0
    listed = {g["dir"].lower() for g in games if g.get("dir")}
    aside = _aside(con, suf)

    def row(key, name, path, d, gid=None, group=None):
        packed = path.lower().endswith(gm_unpack.EXTS)
        r = {"key": key, "name": name, "con": con["name"], "path": path, "dir": d, "gid": gid, "packed": packed, "size": _size(path), "group": group or d.lower(),
             "state": "", "done": False, "can": True, "why": ""}
        r["size_h"] = _human(r["size"])
        bad = onboard_safename.problem(d)
        if bad:
            r.update(can=False, why=bad[0])
        elif key in pend:
            r.update(can=False, state=pend[key]["line"])
        elif gid in q and q[gid][1] in ("waiting", "onboard", "rawc", "bring"):
            r.update(can=False, state="In %s's queue: %s" % (q[gid][0], q[gid][2]))
        else:
            done_zero, tx_line = _tx_status(d)
            r["done"] = done_zero
            if tx_line:
                r["state"] = tx_line
        rows.append(r)

    for g in games:
        if g["console"] != con["name"] or not g.get("dir") or SKIP.search(g["name"] + " " + Path(g["dir"]).name):
            continue
        disc = gm_onboard.disc_of(g) or _fresh(g["dir"], suf)
        if disc:
            row("g:" + g["id"], g["name"], disc, g["dir"], g["id"], g["dir"].lower())
        a = aside.pop(g["name"].lower(), None) or aside.pop(_title(Path(g["dir"]).name).lower(), None)
        if a:  # the same game's copy in PDBs: another copy of this game (an unpacked one is ticked before a packed one)
            row("a:" + a[1].lower(), g["name"], a[1], g["dir"], g["id"], g["dir"].lower())
        elif not disc:
            nodisc += 1
    for t, path in aside.values():  # a game of its own: its project folder is Integrations\DreamCast\<title>, the disc stays where it is
        d = str(gm_data.INTEG / con["folder"] / re.sub(r"\s+", " ", re.sub(r"[^A-Za-z0-9 _-]", "", t)).strip())
        if d.lower() not in listed and t.lower() not in taken:
            row("a:" + path.lower(), t, path, d)
            rows[-1]["aside"] = True
    for d in gm_wizard.candidates(con, listed):
        for im in d["images"]:
            if not SKIP.search(Path(im["path"]).stem + " " + d["name"]):
                nm = (d["name"] if Path(im["path"]).stem.lower() == "default" else _title(Path(im["path"]).stem)) or d["name"]  # default.xbe/.xex: the folder names the game
                if nm.lower() in taken:
                    nm += " (%s)" % (_first_tag(Path(im["path"]).stem) or d["name"])
                row("d:" + im["path"].lower(), nm, im["path"], d["dir"])
    root = str(gm_data.INTEG / con["folder"]).lower()
    for a in gm_unpack.archives(con, listed):
        d = os.path.dirname(a["path"])
        if d.lower() == root or SKIP.search(a["name"] + " " + Path(d).name) or any(r["group"] == d.lower() and not r["packed"] for r in rows):
            continue
        row("p:" + a["path"].lower(), _title(Path(a["name"]).stem), a["path"], d)
        if not a["ok"]:
            rows[-1].update(can=False, why=a["why"])
    mine = [g for g in games if g["console"] == con["name"] and g.get("dir")]
    gm_srvcons.loose_rows(con, rows, row, mine, taken)
    gm_srvcons.bucket_rows(con, rows, row, mine, taken)
    return nodisc


def _deal(rows, machines, share):
    """{key: machine}: all to the first machine, or (share) each game, biggest first, to the machine holding the least so far."""
    if not share or len(machines) < 2:
        return {r["key"]: machines[0] for r in rows}
    load, out = {m: 0 for m in machines}, {}
    for r in sorted(rows, key=lambda r: -r["size"]):
        m = min(machines, key=lambda x: load[x])
        out[r["key"]], load[m] = m, load[m] + max(r["size"], 1)
    return out


def _make(r):
    """The game's project, as the wizard makes it. Returns (game, disc)."""
    import gm_routes
    import gm_wait
    import gm_wizard
    g, disc = gm_wizard.game_for_start({"games": gm_routes.GAMES()}, _con_of(r), r["dir"], r["path"], r["name"])
    gm_wait.remember_new(g, disc)
    return g, disc


def _refresh():
    """The app lists its games from a copy read at most every 5 seconds: read again now, so the queue finds the new game at once."""
    for m in ("server", "__main__"):
        c = getattr(sys.modules.get(m), "CACHE", None)
        if isinstance(c, dict) and "t" in c:
            c["t"] = 0


def _make_packed(r):
    """The game's project for a packed disc the server unpacks, or for a disc kept in PDBs (the wizard lists neither): the same game dict it makes, the
    path being the archive the scan listed (never a typed one)."""
    import gm_data
    import gm_routes
    import gm_wait
    con = _con_of(r)
    if any(g["console"] == con and g["name"].lower() == r["name"].lower() for g in gm_routes.GAMES()):
        raise ValueError("A %s game with this name is already listed." % con)
    g = {"id": "f-" + gm_data.norm(r["name"]), "name": r["name"], "console": con, "dir": r["dir"], "locations": "", "loc": None}
    gm_wait.remember_new(g, r["path"])
    return g, r["path"]


def server_unpacks(m):
    """True when machine m fetches discs from his bucket: a packed disc goes as it is and the server unpacks it (gm_bucketrun FETCH)."""
    return bool((gm_hosts.get(m) or {}).get("disc_bucket"))


def _queue_it(m, r, coverage=True):
    import gm_srvqueue
    if r.get("mkdir"):  # a catalogue game with no folder here (gm_srvcons.bucket_rows): its folder makes it a listed game under its own id
        Path(r["dir"]).mkdir(parents=True, exist_ok=True)
        _refresh()
    if r["gid"]:
        return gm_srvqueue.add(m, r["gid"], disc=r["path"], coverage=coverage)
    if r.get("aside"):
        Path(r["dir"]).mkdir(parents=True, exist_ok=True)
    g, disc = _make_packed(r) if r.get("packed") or r.get("aside") else _make(r)
    _refresh()
    return gm_srvqueue.add(m, g["id"], g=g, disc=disc, coverage=coverage)


def add_many(keys, machines, share, coverage=True):
    """His press of 'Add ticked games to the queue'. The rows are read again here: only a key the scan lists is used, no typed paths.
    coverage: Translator coverage only (the box's tick, on unless he unticks it). A packed disc for a machine with a disc bucket is
    queued as it is (the server fetches and unpacks it); only for a machine with none is it unpacked here first."""
    machines = [m for m in machines if gm_hosts.is_added(m)]
    if not machines:
        raise ValueError("Pick a server to add them to.")
    if not keys:
        raise ValueError("Tick at least one game.")
    with LOCK:
        by = {r["key"]: r for r in scan()["rows"]}
        sel, seen, notes = [], set(), []
        for k in keys:
            r = by.get(k)
            if not r or not r["can"]:
                notes.append("%s cannot be added%s" % (r["name"] if r else "A game", ": " + r["why"] if r and r["why"] else " now"))
            elif r["group"] in seen:
                notes.append("%s left out: another copy of the same game is ticked" % r["name"])
            else:
                seen.add(r["group"])
                sel.append(r)
        plan, added, packed, there = _deal(sel, machines, share), [], 0, 0
        for r in sel:
            m = plan[r["key"]] if not r.get("bucket") else r["bucket"]  # only that server's bucket holds it
            if m not in machines:
                notes.append("%s left out: only %s's disc bucket has it" % (r["name"], m))
                continue
            try:
                if r["packed"] and not server_unpacks(m) and not __import__("gm_srvcons").opens(r["con"], r["path"]):  # a packed disc the tool opens itself goes as it is
                    d = _read()
                    d["items"] = [p for p in d["items"] if p["key"] != r["key"]] + [{"key": r["key"], "path": r["path"], "dir": r["dir"], "name": r["name"], "gid": r["gid"], "machine": m,
                                                                                    "state": "waiting", "line": "Waiting to be unpacked, then it joins %s's queue." % m, "rid": "", "con": r["con"],
                                                                                    "coverage": bool(coverage)}]
                    _write(d)
                    packed += 1
                else:
                    _queue_it(m, r, coverage)
                    added.append((r["name"], m))
                    there += bool(r["packed"])
            except ValueError as e:
                notes.append("%s: %s" % (r["name"], e))
    per = {m: sum(1 for _, x in added if x == m) + sum(1 for p in _read()["items"] if p["machine"] == m and p["state"] != "failed") for m in machines}
    said = "%d game%s added to the queue%s." % (len(added), "" if len(added) == 1 else "s", " (" + ", ".join("%s: %d" % (m, n) for m, n in per.items()) + ")" if len(machines) > 1 else "")
    if there:
        said += " %d of them %s packed: the server unpacks %s." % (there, "is" if there == 1 else "are", "it" if there == 1 else "them")
    if packed:
        said += " %d packed disc%s will be unpacked here one after another and then join the queue." % (packed, "" if packed == 1 else "s")
    if coverage and (added or packed):
        said += " Translator coverage only: no game window, boot test or launcher entry."
    return said + (" " + "; ".join(notes) + "." if notes else "") + " Nothing has started: press Start the queue when you are ready."


def pending():
    return _read()["items"]


def forget(key):
    with LOCK:
        d = _read()
        d["items"] = [p for p in d["items"] if p["key"] != key or p["state"] == "unpacking"]
        _write(d)
    return "Taken off the list."


def tick():
    """Unpacks the waiting packed discs one at a time; an unpacked one is made a project and put on its server's queue."""
    import gm_onboard
    import gm_unpack
    if not FILE.exists():
        return
    with LOCK:
        d = _read()
        for p in d["items"]:
            if p["state"] == "unpacking":
                try:
                    st = gm_unpack._status(p["rid"])
                except ValueError:
                    p.update(state="failed", line="The unpacking record is gone.")
                    continue
                res = st["result"]
                if res is None:
                    p["line"] = st["line"]
                elif res["state"] != "ok":
                    p.update(state="failed", line="Not added: " + res["why"])
                else:
                    try:
                        _queue_it(p["machine"], {"gid": None, "dir": p["dir"], "name": p["name"], "path": res["discs"][0], "con": _con_of(p)}, p.get("coverage", True))
                        p["state"] = "done"
                    except ValueError as e:
                        p.update(state="failed", line="Unpacked, but not added: %s" % e)
        d["items"] = [p for p in d["items"] if p["state"] != "done"]
        nxt = next((p for p in d["items"] if p["state"] == "waiting"), None)
        if nxt and not any(p["state"] == "unpacking" for p in d["items"]):
            try:
                nxt.update(state="unpacking", rid=gm_unpack.begin(nxt["path"], gm_onboard.SUFFIX[gm_onboard.CONS[_con_of(nxt)]])["id"], line="Unpacking.")
            except ValueError:
                pass  # another unpacking is running (the wizard's): this one waits its turn
        _write(d)


def register(gm_routes, all_):
    gm_routes.GET["/api/srvq/discs"] = lambda q: dict(scan((q.get("name") or [""])[0] or None), machines=gm_hosts.added_names(), pending=pending(), consoles=[c["name"] for c in consoles()],
                                                      unpacks={m: server_unpacks(m) for m in gm_hosts.added_names()})
    gm_routes.POST["/api/srvq/addmany"] = lambda d: dict(all_(), said=add_many([str(k) for k in d.get("keys") or []], [str(m) for m in d.get("machines") or []], bool(d.get("share")),
                                                                               d.get("coverage") is not False))
    gm_routes.POST["/api/srvq/pendrm"] = lambda d: dict(all_(), said=forget(str(d.get("key", ""))))
