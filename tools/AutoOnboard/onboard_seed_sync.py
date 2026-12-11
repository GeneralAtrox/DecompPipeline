"""The seed of a remote boot: a game whose working files came back to this laptop from an AWS coverage run (onboard_bring
--results: decomp/ holds project.json, state/, readable/names/ and each harness's meta.json, with no Ghidra project) has no
folder on laptop2 yet, so a Boot pressed there (autoonboard.py --host ... --only boot) found no decomp/project.json and
stopped on "boot needs census done first". onboard_remote.sync sends that lean decomp/ once, in one .tgz beside the disc,
with the stage verdicts the boot stage needs (.work/onboard/*.json, less the ones a coverage run wrote for the stages it left
out) and port/game.json when there is one (its entry: a start the census never made a function needs Ghidra to choose; its
"disc" made the synced one's); the remote boot then reads the boot file again from the disc (onboard_dc_hydrate) and
translates the coverage rows. Sent only when the remote has no decomp/project.json; no file there is ever overwritten.

Nearest existing: onboard_move.py / onboard_move_ops.pack - a journaled move of a whole workspace that sets the source aside
and deletes it at a second press; here this laptop's copy stays the master and only the lean files go, once.
onboard_space._result - which files a results-only bring carries back; used here to pick what goes out.
"""
import io
import json
import os
import pathlib
import tarfile
import time

MARK = "decomp/project.json"  # its size in onboard_remote's CHECK: None there means nothing to overwrite
NAMES = "decomp/readable/names/"
GAME = "port/game.json"

UNPACK = r"""
import json, os, pathlib, tarfile
P = json.loads(PARAMS)
proj, res = pathlib.Path(P["project"]), {}
tgz = proj / P["tgz"]
try:
    if (proj / "decomp" / "project.json").is_file():
        res["kept"] = "decomp/project.json is there already: nothing unpacked"
    else:
        with tarfile.open(tgz, "r:gz") as t:
            ms = t.getmembers()
            bad = [m.name for m in ms if m.name.startswith(("/", "\\")) or ".." in m.name.split("/") or not m.isfile()]
            if bad:
                raise ValueError("unsafe member(s): " + ", ".join(bad[:3]))
            new = [m for m in ms if not (proj / m.name).exists()]
            t.extractall(proj, members=new, **({"filter": "data"} if hasattr(tarfile, "data_filter") else {}))
            res["files"], res["kept"] = len(new), len(ms) - len(new)
except Exception as e:
    res["error"] = str(e)
finally:
    try:
        os.remove(tgz)
    except OSError:
        pass
print("ONBOARD-SEED " + json.dumps(res))
"""


def is_lean(ws):
    """True for a workspace with project.json and no Ghidra project (an AWS coverage run's, brought back here)."""
    ws = pathlib.Path(ws)
    try:
        cfg = json.loads((ws / "project.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    gdir = pathlib.Path(cfg["ghidra_dir"]) if cfg.get("ghidra_dir") else ws
    return not (gdir / "ghidra" / f"{cfg.get('ghidra_name')}.gpr").exists()


def disc_of(project):
    """The disc a lean workspace's boot reads its boot file from, for a sync given no --disc (the Game Monitor's Boot names none,
    and a disc in a subfolder is not the project root's one disc_files finds): port/game.json "disc", else the disc verdict's
    image, when it exists. None for a workspace that is not lean."""
    project = pathlib.Path(project)
    if not is_lean(project / "decomp"):
        return None
    for f, key in ((project / "port" / "game.json", ("disc",)), (project / ".work" / "onboard" / "disc.json", ("paths", "image"))):
        try:
            v = json.loads(f.read_text(encoding="utf-8"))
            for k in key:
                v = v.get(k) or {}
        except (OSError, ValueError, AttributeError):
            continue
        if v and isinstance(v, str) and (project / "port" / v).is_file():
            return str((project / "port" / v).resolve())
    return None


def _verdict(p):
    try:
        v = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(v, dict) and v.get("coverage") is not True


def members(project):
    """[(rel, path)] of the seed: the lean decomp/ (onboard_space._result's decomp files and readable/names/*) and the stage
    verdicts the boot needs."""
    import onboard_space
    project, out = pathlib.Path(project), []
    for d, _, fs in os.walk(project / "decomp"):
        for f in fs:
            rel = (pathlib.Path(d) / f).relative_to(project).as_posix()
            if onboard_space._result(rel) or (rel.startswith(NAMES) and rel.count("/") == 3):
                out.append((rel, pathlib.Path(d) / f))
    out += [(p.relative_to(project).as_posix(), p) for p in sorted((project / ".work" / "onboard").glob("*.json")) if _verdict(p)]
    out += [(GAME, project / GAME)] if (project / GAME).is_file() else []
    return sorted(out)


def pack(project, out, disc_name=None):
    """The seed's .tgz at out, port/game.json's "disc" made ../disc_name (the disc synced to the remote project root);
    (file count, bytes)."""
    got = members(project)
    with tarfile.open(out, "w:gz", compresslevel=1) as t:
        for rel, p in got:
            if rel == GAME and disc_name:
                g = dict(json.loads(p.read_text(encoding="utf-8")), disc="../" + disc_name)
                data = (json.dumps(g, indent=1) + "\n").encode("utf-8")
                ti = tarfile.TarInfo(rel)
                ti.size, ti.mtime = len(data), int(time.time())
                t.addfile(ti, io.BytesIO(data))
            else:
                t.add(str(p), arcname=rel, recursive=False)
    return len(got), pathlib.Path(out).stat().st_size


def send(host, project, rproj, sizes, seconds, notes, disc_name=None):
    """The seed sent and unpacked in the remote project rproj when the remote has no decomp/project.json (sizes: onboard_remote
    CHECK's) and this laptop's decomp/ is lean; a note added. disc_name: the disc image sync put in rproj (pack). None, or
    (error, missing, supply) for onboard_remote's fail."""
    if sizes.get(MARK) is not None or not is_lean(pathlib.Path(project) / "decomp"):
        return None
    import onboard_remote as R
    t0, name = time.monotonic(), f"onboard-seed-{int(time.time())}.tgz"
    local = pathlib.Path(project) / ".work" / "onboard" / name
    try:
        n, size = pack(project, local, disc_name)
        err = R._scp(host, [local], rproj + "/", seconds)
    finally:
        local.unlink(missing_ok=True)
    if err:
        return f"the lean workspace to {host}: {err}", [f"decomp/ in {rproj}"], "scp working"
    got = R._ssh(host, UNPACK, {"project": rproj, "tgz": name}, "ONBOARD-SEED ", seconds)
    if "_fail" in got or "error" in got:
        return (f"unpacking the lean workspace on {host}: {got.get('_fail') or got['error']}", [f"decomp/ in {rproj}"],
                "unpack it by hand once, or Bring back and Onboard there")
    notes.append(got.get("kept") if isinstance(got.get("kept"), str) else f"lean workspace sent: {got.get('files')} of {n} files "
                 f"unpacked ({got.get('kept')} there already), {size / 2**20:.1f} MB ({time.monotonic() - t0:.0f} s)")
    return None
