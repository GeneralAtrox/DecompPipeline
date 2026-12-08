"""Game Monitor: a game's results come home while it runs on a server, not only at its end. The user, 2026-12-04: "report should be streamed
back to us at runtime. A small report file as we go so we dont lose anything". On that day AWS took the server back at 08:20 and eight games'
results existed only on its disk.

Every read of a running remote run (gm_remote.read, its STATUS call every 30 s) also carries what changed since the last read, in the same ssh
call: the rows the translate and prepare passes appended (wave_game_translate.tsv, wave_game_prepare.tsv: from the byte offset held here),
the small state records whose time changed (wave_game.json, wave_game_summary.json, run_timing.json, translator_verdicts.json, game_setup.json,
decomp/project.json, every .work/onboard/*.json), and ledger.json at most every BIG_S. Each file is gzip'd; no file over CAP travels.
They land in <game>/.work/live/ with the server's own layout (decomp/state/..., .work/onboard/...), so `py -3.12 tools/batch_summary.py
<game>/.work/live` runs on it (and batch_summary.resolve falls back to it for a game with no decomp/ here). The queue line shows its counts.

A game whose machine's queue copies its results home (gm_srvhome.py: its copy <game>/.work/results-home/<machine>/ pulled within MIRROR_S)
streams only the appended rows: every whole file above is in that copy too, so it is copied from there into .work/live on this laptop
(take: no bytes over the wire twice). The rows stay on the stream, for the queue line every 30 s.

Not in it (the end-of-run Bring back carries them): the repair pack, the per-function harness meta.json (so a function the stream shows with no
row reads as "never prepared" rather than its prepare's own reason), packets, judged C and logs.

Nearest existing: gm_probe.py (a running pass's row count, its own ssh call) - a count, not the rows; gm_srvjob.after_run (verdicts and timing
at a pass's end) and onboard_bring.py (everything at the game's end) - both need the server to be there at the end.
"""
import base64
import fnmatch
import gzip
import json
import os
import time
from pathlib import Path

import gm_runs

TAILS = ("decomp/state/wave_game_translate.tsv", "decomp/state/wave_game_prepare.tsv")
WHOLE = ("decomp/project.json", "decomp/state/wave_game.json", "decomp/state/wave_game_summary.json", "decomp/state/run_timing.json",
         "decomp/state/translator_verdicts.json", "decomp/state/game_setup.json")
BIG = ("decomp/state/ledger.json",)
GLOBS = (".work/onboard/*.json",)
BIG_S = 300
CAP = 16 << 20
MIRROR_S = 900  # gm_srvhome pulls every 300 s (PULL_S): a copy pulled within three of them is current enough for .work/live
SNIPPET = r'''
S = P.get("stream")
if S:
    import base64, glob, gzip
    def _z(b):
        return base64.b64encode(gzip.compress(b, 6)).decode("ascii")
    out, root = {"files": {}, "tails": {}}, S["root"]
    progs = sorted(os.path.basename(x) for x in glob.glob(os.path.join(root, "decomp-*")) if os.path.isdir(x))  # other programs (onboard_dc_multi)
    whole = list(S["whole"]) + [q + w[6:] for q in progs for w in S["whole"] if w.startswith("decomp/")]
    tails = dict(S["tails"])
    for q in progs:
        for rel in S["tails"]:
            tails[q + rel[6:]] = S["held"].get(q + rel[6:], 0)
    names = whole + [os.path.relpath(f, root).replace("\\", "/") for g in S["globs"] for f in glob.glob(os.path.join(root, g))]
    for rel in names:
        f = os.path.join(root, rel)
        try:
            m = os.path.getmtime(f)
            if m != S["seen"].get(rel) and os.path.getsize(f) <= S["cap"]:
                with open(f, "rb") as h:
                    out["files"][rel] = [m, _z(h.read())]
        except OSError:
            pass
    for rel, at in tails.items():
        f = os.path.join(root, rel)
        try:
            n = os.path.getsize(f)
            at = 0 if n < at else at
            if n > at:
                with open(f, "rb") as h:
                    h.seek(at)
                    b = h.read(S["cap"])
                b = b[:b.rfind(b"\n") + 1]
                if b:
                    out["tails"][rel] = [at, _z(b)]
        except OSError:
            pass
    d["stream"] = out
'''
PRINT = 'print("GM-REMOTE " + json.dumps(d))'


def with_stream(status_script):
    """gm_remote.STATUS with the stream read in it (no extra ssh call)."""
    assert PRINT in status_script
    return status_script.replace(PRINT, SNIPPET + PRINT)


def _live(rec):
    import gm_routes
    try:
        g = gm_routes.GAME(rec["gid"])
    except (ValueError, KeyError, TypeError):
        return None
    return Path(g["dir"]) / ".work" / "live" if g and g.get("dir") else None


def _held(live):
    try:
        return json.loads((live / "held.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"seen": {}, "tails": {}, "big_at": 0}


def _mirror(rec, live):
    """gm_srvhome's copy of this game's results from the run's machine, when a pull wrote it within MIRROR_S; else None."""
    import gm_hosts
    if not rec.get("machine"):
        return None
    home = live.parent / "results-home" / gm_hosts.safe(rec["machine"])
    try:
        return home if time.time() - (home / "manifest.json").stat().st_mtime < MIRROR_S else None
    except OSError:
        return None


def _whole(rel):
    """True for a file the stream carries whole (WHOLE, BIG, GLOBS; a decomp-NAME program's own as decomp's)."""
    q = "decomp/" + rel.split("/", 1)[1] if rel.startswith("decomp-") and "/" in rel else rel
    return q in WHOLE or q in BIG or any(fnmatch.fnmatch(rel, g) and rel.count("/") == g.count("/") for g in GLOBS)


def _from_mirror(live, home):
    """The whole files from gm_srvhome's copy into .work/live (each when its size or time differs from the one there; atomic)."""
    try:
        rels = json.loads((home / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    import shutil
    for rel in rels:
        src, dst = home / rel, live / rel
        if not _whole(rel) or ".." in rel.split("/"):
            continue
        try:
            a = src.stat()
            b = dst.stat() if dst.exists() else None
            if b and (a.st_size, a.st_mtime_ns) == (b.st_size, b.st_mtime_ns):
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            tmp = Path(str(dst) + ".tmp")
            shutil.copy2(src, tmp)
            os.replace(tmp, dst)
        except OSError:
            pass  # a pull replacing it right now: the next read takes it


def params(rec):
    """The stream part of a read's params, or None (no folder there, or not a server step's run)."""
    proj, live = (rec.get("remote") or {}).get("proj"), _live(rec)
    if not proj or not live or (rec.get("fetch") or {}).get("kind") != "server":
        return None
    h = _held(live)
    whole = list(WHOLE) + (list(BIG) if time.time() - h.get("big_at", 0) >= BIG_S else [])
    if _mirror(rec, live):  # gm_srvhome brings these whole files home already: only the rows travel here
        return {"root": proj, "whole": [], "globs": [], "seen": h["seen"], "tails": {t: h["tails"].get(t, 0) for t in TAILS}, "held": h["tails"], "cap": CAP}
    return {"root": proj, "whole": whole, "globs": list(GLOBS), "seen": h["seen"], "tails": {t: h["tails"].get(t, 0) for t in TAILS}, "held": h["tails"], "cap": CAP}


def take(rec, s):
    """Writes what one read carried into <game>/.work/live (each file whole and atomic, each tail appended at the offset it came from)."""
    live = _live(rec)
    if not s or not live:
        return
    h = _held(live)
    for rel, (m, z) in s.get("files", {}).items():
        assert not rel.startswith(("/", "..")) and ":" not in rel, rel  # a path inside the game's folder only
        p = live / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = Path(str(p) + ".tmp")
        tmp.write_bytes(gzip.decompress(base64.b64decode(z)))
        os.replace(tmp, p)
        h["seen"][rel] = m
        if rel in BIG:
            h["big_at"] = time.time()
    for rel, (at, z) in s.get("tails", {}).items():
        p = live / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        b = gzip.decompress(base64.b64decode(z))
        with open(p, "r+b" if p.exists() else "wb") as f:
            f.seek(at)
            f.truncate()
            f.write(b)
        h["tails"][rel] = at + len(b)
    home = _mirror(rec, live)
    if home:
        _from_mirror(live, home)
    h["at"] = time.time()
    h["counts"] = counts(live)
    live.mkdir(parents=True, exist_ok=True)
    tmp = live / "held.json.tmp"
    tmp.write_text(json.dumps(h), encoding="utf-8")
    os.replace(tmp, live / "held.json")


def _workspaces(live):
    """[live/decomp, live/decomp-NAME ...]: the streamed workspaces of a game (the same glob gm_funcs.workspaces uses for its programs)."""
    return [live / "decomp"] + sorted(p for p in live.glob("decomp-*") if p.is_dir())


def counts(live):
    """{judged, PASS, FAIL, untested}: the newest translate row of each function (FAIL counts the translator's NOTRANSLATE too)."""
    rows = {}
    for w in _workspaces(live):
        f = w / "state" / "wave_game_translate.tsv"
        for line in f.read_text(encoding="utf-8", errors="replace").splitlines() if f.is_file() else []:
            p = line.split("\t")
            if len(p) >= 2:
                rows[(w.name, p[0])] = p[1]  # one program's address is not another's
    v = list(rows.values())
    return {"judged": len(v), "PASS": v.count("PASS"), "FAIL": v.count("FAIL") + v.count("NOTRANSLATE"),
            "untested": len(v) - v.count("PASS") - v.count("FAIL") - v.count("NOTRANSLATE")}


def tail(gid):
    """True when this game's pass is in its tail: its streamed rows cover 90% of its scope (the slow "loop" class, 300 s each, is last,
    and runs on one or two Ghidra JVMs while the game holds its whole share; 2026-12-04 batch)."""
    import gm_routes
    try:
        live = Path(gm_routes.GAME(gid)["dir"]) / ".work" / "live"
        scope = sum(len(json.loads((w / "state" / "wave_game.json").read_text(encoding="utf-8")).get("scope") or []) for w in _workspaces(live)
                    if (w / "state" / "wave_game.json").is_file())
    except (ValueError, KeyError, TypeError, OSError):
        return False
    c = _held(live).get("counts") or {}
    return scope > 0 and c.get("judged", 0) >= 0.9 * scope


def line(gid):
    """' Judged N: PASS a, FAIL b, could not test c (home at HH:MM).' from the last stream, or ''."""
    import gm_routes
    try:
        g = gm_routes.GAME(gid)
    except (ValueError, KeyError, TypeError):
        return ""
    h = _held(Path(g["dir"]) / ".work" / "live") if g and g.get("dir") else {}
    c = h.get("counts")
    if not c or not c["judged"]:
        return ""
    return " Judged %s: PASS %s, FAIL %s, could not test %s (home at %s)." % (
        format(c["judged"], ","), format(c["PASS"], ","), format(c["FAIL"], ","), format(c["untested"], ","), time.strftime("%H:%M", time.localtime(h["at"])))
