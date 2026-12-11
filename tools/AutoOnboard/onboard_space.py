"""Disk space on a remote machine, and "Bring back and clear": a game's results packed into one archive on the remote, copied here,
checked (file count, SHA-256 of the archive, every file by the move's manifest), unpacked in the game's folder, and only then the game's
folder on the remote deleted. The file work is onboard_move_ops.py's (pack, unpack, swap, clean) and the journal, copy and stage lines
are onboard_move.py's; this file adds a size listing of a machine's games (space), a digest to say two copies are the same (digest) and
the one delete (delete_game). The same text runs two ways, like onboard_move_ops: imported here, and sent over ssh after the ops text.

Carried (parts): every top-level entry of the game's folder and every .work/<child> except those below, each only when this laptop does
not already hold the same (digest equal); decomp travels lean (onboard_move_ops REBUILT stays: build/, mirror, ghidra_slots, state/
ghidra_scripts, locks). Left behind: .git (the delete is refused when the remote has a commit this laptop lacks), a top-level file this
laptop also has (its copy is the master), and the .work folders of runs, temp and staging (JUNK_WORK). A part that exists in both places
and differs stops everything: two copies need a person (onboard_move_ops.check's rule).

delete_game needs --clear --pressed (the Game Monitor's button, or the command line's flag) and is refused for this laptop, for a path
that is not a game folder one or two levels under the machine's games folder, and for the folder itself. A failure before it leaves the
remote as it was (only the staging folders go). GM_MOVE_FAIL_AT=<stage> / GM_MOVE_DIE_AT=<stage> (onboard_move.mark) prove the paths.

usage: py -3.12 onboard_bring.py space --host H --roots R [R ...]   (the order and the command line are onboard_bring.py)

Nearest existing: tools/AutoOnboard/onboard_move_ops.py - the file operations of a move (this file adds to them and is sent over ssh with them); onboard_move.py moves the workspace between two machines, sets the source aside and deletes that
copy as a second press; it never sizes a machine, never deletes a whole game folder and carries only decomp, game-data and .work/onboard.
Their machinery is used here, not copied.
"""
import hashlib
import json
import os
import shutil
import time
from pathlib import Path

try:
    import onboard_move_ops as _O
    _files0, _sha1 = _O._files, _O._sha1
except ImportError:  # sent over ssh: onboard_move_ops's text is above this one
    _O = None
    _files0 = _files

JUNK_WORK = ("gm-runs", "tmp", "move-out", "move-in", "move-relay", "moves", "workspace.json")
JUNK_PREFIX = ("moved-to-", "replaced-by-move-")
KIT_TOP = ("core", "tools")  # a folder holding these is a kit checkout, never a game
GAME_MARKS = ("decomp", "game-data", ".work")
SKIP_TOP = (".work", ".git")
RATIO = 0.45  # archive bytes over file bytes when sizing a pack (measured: docs in the findings; a ceiling for the room check)
# lean == "results" (onboard_bring.py --results, a Translator coverage game): only what the report and the repair need travel, not the disc,
# game-data, Ghidra project, packets, harnesses or judged C (5 GB and 36,000 files a game in the 2026-12-04 batch). The files batch_summary.py,
# GAPS.md and the work orders read, the timing records, the state logs, and the repair pack (tools/repair_pack.py builds it at gaps from the
# harnesses it picks, so no harness travels beyond each function's meta.json, which onboard_gaps.outcome reads for a refusal's reason).
RESULT_PARTS = ("decomp", ".work/onboard", ".work/repair-pack")
RESULT_FILES = ("decomp/project.json", "decomp/state/*.json", "decomp/state/*.jsonl", "decomp/state/*.tsv", "decomp/state/*.txt", "decomp/state/*.log",
                "decomp/state/wave_game_logs/*", "decomp/harness/*/meta.json", ".work/onboard/*", ".work/repair-pack/**",
                "decomp-*/project.json", "decomp-*/state/*.json", "decomp-*/state/*.jsonl", "decomp-*/state/*.tsv", "decomp-*/state/*.txt",
                "decomp-*/harness/*/meta.json",  # decomp-NAME: a Dreamcast game's other programs (onboard_dc_multi)
                "decomp/disc/*", "decomp-*/disc/*")  # the boot file and disc.json (a few MB): a boot on these needs no disc read again
RESULT_MAX = 64 << 20  # a bigger single file (a runaway log) stays behind
_HAVE = {}  # {rel: [size, mtime_ns]}: results this laptop already holds (onboard_bring.seed, from gm_srvhome's copy); a pack leaves them out
_KEPT = []  # rels actually matched & skipped from _HAVE during this pack (returned to onboard_bring.fill so stale seed files never leak)


def _result(rel):
    """True for a file that travels in a results-only bring (RESULT_FILES: one folder level per *, ** anything below)."""
    import fnmatch
    s = rel.split("/")
    if ".before-" in s[-1] or s[-1].endswith((".bak", ".old", ".tmp")):  # a record's backups (Toy Commander's 40 ledger copies: 330 MB)
        return False
    for pat in RESULT_FILES:
        p = pat.split("/")
        if p[-1] == "**" and len(s) >= len(p) and all(fnmatch.fnmatch(a, b) for a, b in zip(s, p[:-1])):
            return True
        if len(s) == len(p) and all(fnmatch.fnmatch(a, b) for a, b in zip(s, p)):
            return True
    return False


def _result_dir(rel):
    """True for a folder a RESULT_FILES file can sit under (a walk of the results enters only these: gm_srvhome's list)."""
    import fnmatch
    s = rel.split("/")
    for pat in RESULT_FILES:
        p = pat.split("/")
        if p[-1] == "**" and all(fnmatch.fnmatch(a, b) for a, b in zip(s, p[:-1])):
            return True
        if p[-1] != "**" and len(s) < len(p) and all(fnmatch.fnmatch(a, b) for a, b in zip(s, p)):
            return True
    return False


def _held(rel, p):
    """True when this laptop already holds this very file (_HAVE: the same size and modification time as the one it copied)."""
    h = _HAVE.get(rel)
    if not h:
        return False
    st = p.stat()
    if st.st_size == h[0] and st.st_mtime_ns == h[1]:
        _KEPT.append(rel)
        return True
    return False


def _files(root, parts, lean=False, dirs_too=False):
    """onboard_move_ops._files, and a part that is a file counts as that one file (a game's top-level files travel too). lean "results":
    only RESULT_FILES up to RESULT_MAX each, less those this laptop already holds (_HAVE), and only the folders that hold one."""
    fl = [x for x in parts if os.path.isfile(os.path.join(root, x))]
    out = sorted(_files0(root, [x for x in parts if x not in fl], bool(lean), dirs_too) + [(x, Path(root) / x) for x in fl])
    if lean != "results":
        return out
    keep = [(r, p) for r, p in out if not r.endswith("/") and _result(r) and p.stat().st_size <= RESULT_MAX and not _held(r, p)]
    dirs = {"/".join(r.split("/")[:k]) + "/" for r, _ in keep for k in range(1, r.count("/") + 1)}
    return sorted(keep + [(r, p) for r, p in out if r.endswith("/") and r in dirs])


if _O:
    _O._files = _files


def _subdirs(p):
    try:
        return sorted(e.path for e in os.scandir(p) if e.is_dir(follow_symlinks=False) and not e.name.startswith("$") and e.name != "System Volume Information")
    except OSError:
        return []


def _is_game(p):
    has = lambda n: os.path.isdir(os.path.join(p, n))
    return any(has(m) for m in GAME_MARKS) and not all(has(k) for k in KIT_TOP)


def _games(root):
    """Game folders one or two levels under root (<root>\\<Console>\\<Game> or <root>\\<Game>); a game folder is not entered."""
    out = []
    for a in _subdirs(root):
        if _is_game(a):
            out.append(a)
        else:
            out += [b for b in _subdirs(a) if _is_game(b)]
    return out


def _size(p, end):
    """(bytes, files, complete) of everything under p (a file: itself), stopping at the time end."""
    if os.path.isfile(p):
        return os.path.getsize(p), 1, True
    n = b = 0
    stack = [p]
    while stack:
        if time.time() > end:
            return b, n, False
        try:
            for e in os.scandir(stack.pop()):
                if e.is_dir(follow_symlinks=False):
                    stack.append(e.path)
                else:
                    n += 1
                    b += e.stat(follow_symlinks=False).st_size
        except OSError:
            pass
    return b, n, True


def _kids(p):
    try:
        return sorted(os.listdir(p))
    except OSError:
        return []


def space(P):
    """{free, total, roots_free, games: [{path, bytes, files, top: [{name, bytes, files, file}], work: [{name, ...}]}], partial}: the games
    folder's drive and every game folder under P["roots"] (or just P["only"]), sized in one walk bounded by P["seconds"]."""
    end = time.time() + P.get("seconds", 600)
    games = [P["only"]] if P.get("only") else [g for r in P["roots"] for g in _games(r)]
    out, partial = [], False
    for g in games:
        top, work = [], []
        for n in _kids(g):
            b, f, ok = _size(os.path.join(g, n), end)
            top.append({"name": n, "bytes": b, "files": f, "file": os.path.isfile(os.path.join(g, n))})
            partial |= not ok
        for n in _kids(os.path.join(g, ".work")):
            b, f, ok = _size(os.path.join(g, ".work", n), end)
            work.append({"name": n, "bytes": b, "files": f, "file": os.path.isfile(os.path.join(g, ".work", n))})
            partial |= not ok
        out.append({"path": g, "bytes": sum(t["bytes"] for t in top), "files": sum(t["files"] for t in top), "top": top, "work": work})
    free = lambda r: shutil.disk_usage(_O._existing(r) if _O else _existing(r))
    d = free(P["roots"][0])
    return {"ok": True, "free": d.free, "total": d.total, "roots_free": {r: free(r).free for r in P["roots"]}, "games": out, "partial": partial}


def digest(P):
    """{each: {part: {files, bytes, sha256}}}: the names of the files under each part (lean) and the sizes of all but the record
    files (.json and .md: a move rewrites the paths inside them). Equal on two machines: the same files."""
    res = {}
    for part in P["parts"]:
        h, n, b = hashlib.sha256(), 0, 0
        for rel, p in _files(P["root"], [part], P.get("lean", True)):
            sz = p.stat().st_size
            h.update(("%s\t%d\n" % (rel, -1 if rel.lower().endswith((".json", ".md")) else sz)).encode("utf-8"))
            n, b = n + 1, b + sz
        res[part] = {"files": n, "bytes": b, "sha256": h.hexdigest()}
    return {"ok": True, "each": res}


def sha256(P):
    h = hashlib.sha256()
    with open(P["path"], "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return {"ok": True, "sha256": h.hexdigest(), "bytes": os.path.getsize(P["path"])}


def unchanged(P):
    why, size = (vars(_O) if _O else globals())["_unchanged"](P["root"], P["manifest"], P["parts"])
    return {"ok": not why, "why": why, "bytes": size}


def users(P):
    return {"ok": True, "users": (vars(_O) if _O else globals())["_users"](P["root"])}


def githeads(P):
    """The HEAD of the game's own git repository, if it has one (the delete needs this laptop to hold it too)."""
    import subprocess
    if not os.path.isdir(os.path.join(P["root"], ".git")):
        return {"ok": True, "head": ""}
    r = subprocess.run(["git", "-C", P["root"], "rev-parse", "HEAD"], capture_output=True, text=True, timeout=60)
    return {"ok": True, "head": r.stdout.strip() if r.returncode == 0 else ""}


def _under(p, roots):
    p = os.path.normcase(os.path.realpath(p))
    for r in roots:
        r = os.path.normcase(os.path.realpath(r))
        if p.startswith(r + os.sep) and 1 <= len(p[len(r) + 1:].split(os.sep)) <= 2:
            return True
    return False


def delete_game(P):
    """The one delete: a game folder one or two levels under one of the machine's games folders, on a remote machine, on his press."""
    assert P.get("pressed") is True and P.get("remote") is True, "the delete runs only from his press, on a remote machine"
    assert _under(P["path"], P["roots"]), "%s is not a game folder inside the machine's games folder" % P["path"]
    assert os.path.isdir(P["path"]) and _is_game(P["path"]), "%s is not a game folder" % P["path"]
    size, files, _ = _size(P["path"], time.time() + 3600)
    target = "\\\\?\\" + os.path.realpath(P["path"]) if os.name == "nt" else P["path"]

    def force(fn, path, exc):  # a read-only file (git objects) is made writable, then removed
        os.chmod(path, 0o700)
        fn(path)
    shutil.rmtree(target, onerror=force)
    return {"ok": not os.path.exists(P["path"]), "freed": size, "files": files, "why": "" if not os.path.exists(P["path"]) else "some files could not be deleted"}


MY = {f.__name__: f for f in (space, digest, sha256, unchanged, users, githeads, delete_game)}


def dispatch(P):
    global _HAVE, _KEPT
    _HAVE, _KEPT = P.get("have") or {}, []  # only for this one operation (a results-only bring's pack and its unchanged check)
    try:
        if P["op"] in MY:
            try:
                return MY[P["op"]](P)
            except Exception as e:  # an answer, never a traceback across ssh
                return {"ok": False, "why": "%s: %s" % (type(e).__name__, str(e)[:400])}
        res = (_O.run if _O else globals()["run"])(P)
        if P.get("op") == "pack" and isinstance(res, dict) and res.get("ok") is not False:
            res["kept"] = sorted(set(_KEPT))
        return res
    finally:
        _HAVE, _KEPT = {}, []


def remote_source():
    """onboard_move_ops's text, then this file's remote half, then one line that runs PARAMS (for `py -3.12 -I -`)."""
    mine = Path(__file__).read_text(encoding="utf-8")
    ops = Path(_O.__file__).read_text(encoding="utf-8")
    return ops + "\n" + mine + "\nprint(MARK + json.dumps(dispatch(json.loads(PARAMS))))\n"
