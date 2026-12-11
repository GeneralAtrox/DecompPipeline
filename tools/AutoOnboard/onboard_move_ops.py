"""Moving a game's working files between machines: the file operations, done on the machine that holds the folder. Standard library
only, because the same text runs two ways: imported on this laptop, and sent over ssh as one script to `py -3.12 -I -` on laptop2 or
MAGNUS (remote_source(): this file plus one line that runs PARAMS and prints MARK + the JSON answer). So each operation has exactly one
implementation. The order, the journal and the copying between machines are onboard_move.py's.

Operations (run(P), P["op"]): measure, check, pack, unpack, setaside, restore, swap, unswap, clean, delete_old. Nothing here deletes a
game file except delete_old, which removes only a folder this tool set aside (its MOVED.txt names the move) and only when he presses it.

P["lean"]: REBUILT stays behind (in the source's set-aside copy); the target's own steps make it again: build/ (core/build_prune.py:
rebuilt per judgement, junk_ram a content-keyed cache), translated_port/mirror and /build (dp_judge.mirror copies the judge's inputs in
on every run), ghidra_slots (core/ghidra._refresh_copy), state/ghidra_scripts (paths.sync_scripts), Ghidra's *.lock files. All else
travels: harnesses and packets (11 slot-hours of Ghidra on PenPen), judged C and results, state, the Ghidra project, the records.
Pack and unpack note their PID and start time in the staging folder (P["pidfile"]); clean ends that process tree (by that PID, only
while it has that start time) before removing the folder, so a stopped move leaves nothing running on the other machine.

Nearest existing: tools/AutoOnboard/onboard_move.py - it orders a move (journal, copying between machines) but these
file operations must run on the machine holding the folder, so they live here as one standard-library file sent over ssh.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import tarfile
import time
from pathlib import Path

MARK = "GM-MOVE "
STATE = "workspace.json"  # <game>/.work/workspace.json: whether this machine's copy is the live one (written by setaside and swap)
FIX_EXT = (".json", ".md")
FIX_MAX = 64 << 20  # path fix-ups read files up to this size
REBUILT = ("decomp/build", "decomp/translated_port/mirror", "decomp/translated_port/build", "decomp/ghidra_slots", "decomp/state/ghidra_scripts")
LOCKS = (".lock", ".lock~")  # Ghidra's project locks


def _files(root, parts, lean=False, dirs_too=False):
    """(relative posix path, absolute Path) of every file under the parts, sorted (dirs_too: each folder too, its name ending in "/").
    lean: REBUILT and LOCKS left out. A link is refused (it would not survive the copy)."""
    out = []
    for part in parts:
        base = Path(root) / part
        if not base.exists():
            continue
        for d, dirs, names in os.walk(base):
            rel = Path(d).relative_to(root).as_posix()
            if lean:
                dirs[:] = [x for x in dirs if (rel + "/" + x).lower() not in REBUILT]
                names = [n for n in names if not n.lower().endswith(LOCKS)]
            for n in list(dirs) + names:
                if os.path.islink(os.path.join(d, n)):
                    raise RuntimeError("a link inside the working files cannot be moved: %s" % os.path.join(d, n))
            if dirs_too:
                out.append((rel + "/", Path(d)))
            for n in names:
                out.append((rel + "/" + n, Path(d) / n))
    return sorted(out)


def _sha1(p):
    h = hashlib.sha1()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def measure(P):
    """bytes and files of what would travel; prepared: the functions with a harness (meta.json), the progress a move carries."""
    fs, h = _files(P["root"], P["parts"], P.get("lean")), Path(P["root"]) / "decomp" / "harness"
    return {"bytes": sum(p.stat().st_size for _, p in fs), "files": len(fs), "parts": [x for x in P["parts"] if (Path(P["root"]) / x).exists()],
            "free": shutil.disk_usage(_existing(P["root"])).free, "lean": bool(P.get("lean")),
            "prepared": sum(1 for e in os.scandir(h) if os.path.isfile(os.path.join(e.path, "meta.json"))) if h.is_dir() else 0}


def _existing(p):
    p = Path(p)
    while not p.exists() and p.parent != p:
        p = p.parent
    return p


def _users(root):
    """Process ids (not this one) whose command line names the folder: something that may be writing it."""
    if os.name != "nt":  # Linux: every command line in /proc that names the folder (a process that ends meanwhile reads as empty)
        rd = lambda d: Path("/proc", d, "cmdline").read_bytes() if os.access("/proc/%s/cmdline" % d, os.R_OK) else b""
        cl = {d: rd(d).replace(b"\0", b" ").decode("utf-8", "replace") for d in os.listdir("/proc") if d.isdigit() and d != str(os.getpid())}
        return ["%s %s" % (d, c.split(" ")[0]) for d, c in cl.items() if str(root).rstrip("/") in c and "onboard_move" not in c]
    ps = ("Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -and $_.CommandLine.ToLower().Replace('/', '\\').Contains($env:GM_ROOT) -and "
          "$_.ProcessId -ne %d -and $_.CommandLine -notlike '*onboard_move*' } | ForEach-Object { '' + $_.ProcessId + ' ' + $_.Name }" % os.getpid())
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True, text=True, timeout=120,
                       env=dict(os.environ, GM_ROOT=str(root).replace("/", "\\").rstrip("\\").lower()), creationflags=0x08000000)
    return [ln.strip() for ln in r.stdout.splitlines() if ln.strip()]


def check(P):
    """role source: the live workspace is here, nothing uses it, project.json keeps the Ghidra project inside it, room for the pack.
    role target: no live workspace here, room for the pack and the unpacked copy. {ok, why, bytes, files, ...}"""
    root, parts, ws = Path(P["root"]), P["parts"], Path(P["root"]) / "decomp"
    if P.get("mkdir"):  # the staging folder the copy goes into (scp cannot make folders)
        Path(P["mkdir"]).mkdir(parents=True, exist_ok=True)
    if P["role"] == "source":
        if not (ws / "project.json").is_file():
            return {"ok": False, "why": "no working files (decomp\\project.json) in %s" % root}
        try:
            gd = json.loads((ws / "project.json").read_text(encoding="utf-8")).get("ghidra_dir")
        except ValueError as e:
            return {"ok": False, "why": "decomp\\project.json does not read: %s" % e}
        if gd and Path(gd).is_absolute() and not str(Path(gd)).lower().startswith(str(root).lower()):
            return {"ok": False, "why": "project.json ghidra_dir (%s) is outside the game folder, so the move cannot carry it" % gd}
        users = [u for d in parts if (root / d).exists() for u in _users(root / d)]
        if users:
            return {"ok": False, "why": "something is using the working files (process %s)" % "; ".join(sorted(set(users))[:4])}
        m = measure(P)
        need = m["bytes"] + (1 << 30)
    else:
        if (ws / "project.json").is_file():
            return {"ok": False, "why": "%s already has working files (decomp\\project.json): two copies, an agent must say which one is current" % root}
        m = {"free": shutil.disk_usage(_existing(root)).free}
        need = 2 * P["bytes"] + (1 << 30)
    if m["free"] < need:
        return dict(m, ok=False, why="%.1f GB free, %.1f GB needed" % (m["free"] / 2**30, need / 2**30))
    return dict(m, ok=True, why="")


class _Tee:
    """A file read once for the pack and its sha1 together: the manifest's hash is of the very bytes packed."""
    def __init__(self, f):
        self.f, self.h = f, hashlib.sha1()

    def read(self, n=-1):
        b = self.f.read(n)
        self.h.update(b)
        return b


def pack(P):
    """One .tgz of the parts (P["lean"]: without REBUILT) with the manifest (every file: size, sha1, mtime) as its last member, in
    P["out"] (the source's .work/move-out/<id>). Each file is read once."""
    out, root = Path(P["out"]), Path(P["root"])
    out.mkdir(parents=True, exist_ok=True)
    man = {"id": P["id"], "root": str(root), "parts": [x for x in P["parts"] if (root / x).exists()], "lean": P.get("lean") or False, "files": {}}
    tmp = out / "pack.tgz.part"
    with tarfile.open(tmp, "w:gz", compresslevel=1) as t:
        for rel, p in _files(root, P["parts"], P.get("lean"), dirs_too=True):
            ti = t.gettarinfo(str(p), arcname=rel.rstrip("/"))
            if ti.isdir():
                t.addfile(ti)
                continue
            mt = p.stat().st_mtime_ns
            with open(p, "rb") as f:
                tee = _Tee(f)
                t.addfile(ti, tee)
            man["files"][rel] = [ti.size, tee.h.hexdigest(), mt]
        man["bytes"], man["count"] = sum(v[0] for v in man["files"].values()), len(man["files"])
        (out / "manifest.json").write_text(json.dumps(man), encoding="utf-8")
        t.add(out / "manifest.json", arcname="manifest.json")
    os.replace(tmp, out / "pack.tgz")
    return {"tar": str(out / "pack.tgz"), "tar_bytes": (out / "pack.tgz").stat().st_size, "tar_sha1": _sha1(out / "pack.tgz"),
            "bytes": man["bytes"], "count": man["count"], "parts": man["parts"]}


def _variants(path):
    """The ways a folder path is written in the records: D:\\x, D:\\\\x (inside JSON) and D:/x."""
    b = str(path).replace("/", "\\").rstrip("\\")
    return [b.replace("\\", "\\\\"), b, b.replace("\\", "/")]


def fixup(tree, old, new, rels):
    """Every record file (rels: .json and .md under the given relative folders or files) that names the old game folder is rewritten
    to name the new one, in the same slash style. Only the path text changes; the rest of each file is byte for byte the same."""
    pats = [(re.compile(re.escape(o) + r"(?=[\\/\"'`\s,)\]}:]|$)", re.I), n) for o, n in zip(_variants(old), _variants(new))]
    changed = {}
    for rel in rels:
        base = Path(tree) / rel
        files = [base] if base.is_file() else [p for p in base.rglob("*") if p.is_file()] if base.is_dir() else []
        for f in files:
            if f.suffix.lower() not in FIX_EXT or f.stat().st_size > FIX_MAX:
                continue
            raw = f.read_bytes()
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                continue
            n_all = 0
            for rx, rep in pats:
                text, n = rx.subn(lambda m, rep=rep: rep, text)
                n_all += n
            if n_all:
                f.write_bytes(text.encode("utf-8"))
                changed[f.relative_to(tree).as_posix()] = n_all
    return changed


def unpack(P):
    """On the target, inside its staging folder P["dir"]: the .tgz checked against the sha1 the source gave, unpacked to tree/, every
    file checked against the manifest (the same files, sizes and sha1s, nothing more), then the path fix-ups. Nothing outside P["dir"]."""
    d = Path(P["dir"])
    tgz = d / "pack.tgz"
    if not tgz.is_file() or tgz.stat().st_size != P["tar_bytes"] or _sha1(tgz) != P["tar_sha1"]:
        return {"ok": False, "why": "the copied pack differs from the one made on the source"}
    tree = d / "tree"
    shutil.rmtree(tree, ignore_errors=True)
    with tarfile.open(tgz, "r:gz") as t:
        t.extractall(tree, filter="data")  # refuses absolute paths, .. and links
    man = json.loads((tree / "manifest.json").read_text(encoding="utf-8"))
    (tree / "manifest.json").replace(d / "manifest.json")
    got = {rel: p for rel, p in _files(tree, man["parts"])}
    if set(got) != set(man["files"]):
        extra, gone = sorted(set(got) - set(man["files"])), sorted(set(man["files"]) - set(got))
        return {"ok": False, "why": "unpacked files differ from the manifest (%d missing, %d extra; first: %s)" % (len(gone), len(extra), (gone + extra)[0])}
    for rel, (size, sha, _) in man["files"].items():
        if got[rel].stat().st_size != size or _sha1(got[rel]) != sha:
            return {"ok": False, "why": "a file differs from the source after the copy: %s" % rel}
    fixed = fixup(tree, P["old_root"], P["new_root"], P["fix"])
    return {"ok": True, "checked": len(got), "bytes": man["bytes"], "fixed": fixed}


def _unchanged(root, man_path, parts):
    """The source's files still match the manifest (count, size, mtime): nothing wrote to them while they were being copied. A lean
    move looks only at what travelled (a build written meanwhile is not the move's)."""
    man = json.loads(Path(man_path).read_text(encoding="utf-8"))
    now = {rel: p for rel, p in _files(root, parts, man.get("lean"))}
    want = {rel: v for rel, v in man["files"].items() if rel in parts or rel.startswith(tuple(x + "/" for x in parts))}
    if set(now) != set(want):
        return "files were added or removed in the working files during the move", 0
    for rel, (size, _, mt) in want.items():
        st = now[rel].stat()
        if st.st_size != size or st.st_mtime_ns != mt:
            return "a file changed during the move: %s" % rel, 0
    return "", sum(v[0] for v in want.values())


def _write_state(root, d):
    w = Path(root) / ".work"
    w.mkdir(parents=True, exist_ok=True)
    (w / (STATE + ".tmp")).write_text(json.dumps(d, indent=1), encoding="utf-8")
    os.replace(w / (STATE + ".tmp"), w / STATE)


def setaside(P):
    """The source's moved parts are renamed into <game>/.work/<P["name"]>/ (moved-to-<machine>-<date>), with MOVED.txt, after checking
    nothing changed since the pack. Renames only: instant, and undone by restore. A part that will not rename undoes the ones before it."""
    root = Path(P["root"])
    why, size = _unchanged(root, P["manifest"], P["parts"])
    if why:
        return {"ok": False, "why": why}
    dest = root / ".work" / P["name"]
    dest.mkdir(parents=True, exist_ok=True)
    done = []
    try:
        for part in P["parts"]:
            if (root / part).exists():
                (dest / part).parent.mkdir(parents=True, exist_ok=True)
                os.rename(root / part, dest / part)
                done.append(part)
    except OSError as e:
        for part in reversed(done):
            os.rename(dest / part, root / part)
        return {"ok": False, "why": "could not set %s aside (is a file open?): %s" % (part, e)}
    (dest / "MOVED.txt").write_text("Old copy of the working files, set aside when they moved to %s on %s (move %s).\nThe live copy is "
                                    "there now. Nothing runs on this one. Delete it from the Game Monitor when you are sure.\n"
                                    % (P["to"], time.strftime("%Y-%m-%d %H:%M"), P["id"]), encoding="utf-8")
    _write_state(root, {"here": False, "moved_to": P["to"], "set_aside": str(dest), "id": P["id"], "at": time.time()})
    return {"ok": True, "path": str(dest), "parts": done, "bytes": size}


def restore(P):
    """Undo setaside: each part renamed back where it is missing; this machine's copy is the live one again."""
    root, dest = Path(P["root"]), Path(P["root"]) / ".work" / P["name"]
    back = []
    for part in P["parts"]:
        if (dest / part).exists() and not (root / part).exists():
            os.rename(dest / part, root / part)
            back.append(part)
    (dest / "MOVED.txt").unlink(missing_ok=True)
    if dest.is_dir() and not any(dest.rglob("*")):
        shutil.rmtree(dest, ignore_errors=True)
    _write_state(root, {"here": True, "id": P["id"], "restored": time.time()})
    return {"ok": True, "back": back}


def swap(P):
    """On the target: a part already there (a stale .work/onboard) goes to .work/replaced-by-move-<id>/, then tree/<part> is renamed in.
    Decided from the folders themselves (a part whose tree/<part> is gone is in place), so a swap cut off half way is finished by
    running it again and undone by unswap."""
    root, tree = Path(P["root"]), Path(P["dir"]) / "tree"
    keep = root / ".work" / ("replaced-by-move-" + P["id"])
    (Path(P["dir"]) / "swap-started").write_text(str(time.time()), encoding="utf-8")  # unswap acts only after this: the tree was whole
    for part in P["parts"]:
        if not (tree / part).exists():
            assert (root / part).exists(), "%s is neither staged nor in place" % part
            continue
        if (root / part).exists():
            (keep / part).parent.mkdir(parents=True, exist_ok=True)
            os.rename(root / part, keep / part)
        (root / part).parent.mkdir(parents=True, exist_ok=True)
        os.rename(tree / part, root / part)
    _write_state(root, {"here": True, "moved_from": P["from"], "id": P["id"], "at": time.time()})
    return {"ok": True, "parts": P["parts"], "replaced": str(keep) if keep.exists() else ""}


def unswap(P):
    """Undo swap: each part that left tree/ goes back there, and the part it replaced comes back."""
    root, tree = Path(P["root"]), Path(P["dir"]) / "tree"
    keep = root / ".work" / ("replaced-by-move-" + P["id"])
    back = []
    if (Path(P["dir"]) / "swap-started").is_file():  # else nothing was swapped in, and a half-unpacked tree must not pull a part out
        for part in P["parts"]:
            if not (tree / part).exists() and (root / part).exists():
                (tree / part).parent.mkdir(parents=True, exist_ok=True)
                os.rename(root / part, tree / part)
                back.append(part)
            if (keep / part).exists() and not (root / part).exists():
                os.rename(keep / part, root / part)
    if keep.is_dir() and not any(p.is_file() for p in keep.rglob("*")):
        shutil.rmtree(keep, ignore_errors=True)
    st = Path(root) / ".work" / STATE
    if st.is_file() and json.loads(st.read_text(encoding="utf-8")).get("id") == P["id"]:
        st.unlink()
    return {"ok": True, "back": back}


def _born(pid):
    """When process pid started (a Windows FILETIME), or 0 when it is not running or cannot be read."""
    if os.name != "nt":
        return 0
    import ctypes
    from ctypes import wintypes
    k = ctypes.windll.kernel32
    h = k.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return 0
    try:
        t, code = [wintypes.FILETIME() for _ in range(4)], wintypes.DWORD()
        ok = k.GetProcessTimes(h, *[ctypes.byref(x) for x in t]) and k.GetExitCodeProcess(h, ctypes.byref(code))
        return (t[0].dwHighDateTime << 32 | t[0].dwLowDateTime) if ok and code.value == 259 else 0  # 259: STILL_ACTIVE
    finally:
        k.CloseHandle(h)


def _note_pid(path):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps({"pid": os.getpid(), "born": _born(os.getpid())}), encoding="utf-8")


def _end_noted(d):
    """Ends each process a .pid file in d names, and its tree, only while that PID still has the start time noted (a move stopped from
    this laptop would otherwise leave its pack or unpack running on the other machine). Returns the PIDs ended."""
    ended = []
    for f in Path(d).glob("*.pid") if Path(d).is_dir() else ():
        n = json.loads(f.read_text(encoding="utf-8"))
        if n["pid"] != os.getpid() and n.get("born") and _born(n["pid"]) == n["born"]:
            subprocess.run(["taskkill", "/PID", str(n["pid"]), "/T", "/F"], capture_output=True, timeout=60, creationflags=0x08000000)
            for _ in range(50):
                if not _born(n["pid"]):
                    break
                time.sleep(0.2)
            ended.append(n["pid"])
    return ended


def clean(P):
    """Removes this move's own staging folder (.work/move-out/<id>, move-in/<id> or move-relay/<id>), nothing else, after ending the
    process its .pid files name (_end_noted)."""
    d = Path(P["dir"])
    assert re.search(r"[\\/]\.work[\\/]move-(out|in|relay)[\\/]", str(d)), "not a move staging folder: %s" % d
    ended = _end_noted(d)
    shutil.rmtree(d, ignore_errors=True)
    try:
        d.parent.rmdir()  # .work/move-in itself, once no other move uses it
    except OSError:
        pass
    return {"ok": not d.exists(), "ended": ended}


def delete_old(P):
    """Only on his press: the set-aside old copy, after checking it is one (its MOVED.txt names this move)."""
    d = Path(P["path"])
    note = d / "MOVED.txt"
    if not (re.search(r"[\\/]\.work[\\/]moved-to-", str(d)) and note.is_file() and P["id"] in note.read_text(encoding="utf-8")):
        return {"ok": False, "why": "%s is not an old copy this tool set aside" % d}
    size = sum(p.stat().st_size for p in d.rglob("*") if p.is_file())
    shutil.rmtree(d, ignore_errors=True)
    return {"ok": not d.exists(), "freed": size, "why": "" if not d.exists() else "some files could not be deleted"}


OPS = {f.__name__: f for f in (measure, check, pack, unpack, setaside, restore, swap, unswap, clean, delete_old)}


def run(P):
    try:
        if P.get("pidfile"):
            _note_pid(P["pidfile"])
        return OPS[P["op"]](P)
    except Exception as e:  # an answer, never a traceback across ssh
        return {"ok": False, "why": "%s: %s" % (type(e).__name__, str(e)[:400])}


def remote_source():
    """This file as a script for `py -3.12 -I -` (onboard_remote._ssh puts PARAMS first)."""
    return Path(__file__).read_text(encoding="utf-8") + "\nprint(MARK + json.dumps(run(json.loads(PARAMS))))\n"
