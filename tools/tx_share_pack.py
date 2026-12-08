"""tx_share_pack.py: results moving between the machines of a shared translate pass (tools/tx_share.py), each operation
run on the machine that holds the folder (locally, or by tools/AutoOnboard/onboard_share.py over ssh), answering one
JSON line. Nothing here starts Ghidra or a judge.

- seed PROJECT OUT: on the home machine, one .tgz of what a helper needs to prepare and judge exactly as home would:
  decomp/ without the per-function results (SKIP), every harness's meta.json (its signature: a helper's callers adopt it,
  core/callee_drift), and the onboarding verdicts (.work/onboard/*.json). A manifest holds each file's size and sha1.
- plant PROJECT DIR SHA1: on a helper, DIR/pack.tgz checked, unpacked, checked against its manifest, the home folder's
  paths rewritten to this one (onboard_move_ops.fixup), the Ghidra project's owner made this machine's user (Ghidra
  opens a project only for the user in its .rep/project.prp OWNER: "NotOwnerException: Project is owned by alice" on
  MAGNUS, whose user is another; the project itself is unchanged, so no import or analysis again), then put in place as PROJECT/decomp and PROJECT/.work/onboard
  (a helper's folder is its own, .work/rawc-share in the game's folder there; an older plant is replaced).
- pack WS OUT MACHINE ACKED: on a helper, what it recorded since the last pack the home machine took (ACKED: that
  pack's id): the rows written since (wave_game_prepare/translate/aside.tsv), and for each function in them its
  harness, packet, runs and matched C, ledger row, vectors.json entry, and its "translated" / "novectors_tried" marks.
  A pack is cumulative until acked, so a lost copy is never a lost result.
- merge WS DIR=SHA1...: on the home machine, each pack checked and put in: folders replaced, rows appended (the latest
  row per function wins, as for any pass), ledger rows (filelock.update_json) and vectors.json entries taken. Then
  every merged function and each home caller of one is checked with core/callee_drift.scan: one whose callee
  records now disagree with a callee's own harness signature (a callee that landed from another share with another
  signature), and did not before the merge, loses its rows, so this machine's next slice prepares and judges it again. The answer
  holds the packs taken (acked), what was sent back that way (reopened), and tx_share.open_work after it all.

Nearest existing: tools/AutoOnboard/onboard_move_ops.py - packs a whole workspace for a move (one live copy, the
source set aside); a share keeps two live workspaces and moves only per-function results and rows, so its pack, unpack
and manifest check are reused (_sha1, fixup) but the selection and the merge are new.
"""
import hashlib
import json
import os
import pathlib
import shutil
import sys
import tarfile
import time

TOOL = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(TOOL), str(TOOL / "tools"), str(TOOL / "tools" / "AutoOnboard")]
import onboard_move_ops as OPS  # noqa: E402
import tx_share  # noqa: E402

ROWS = ("wave_game_prepare.tsv", "wave_game_translate.tsv", "wave_game_aside.tsv")
PER_FN = ("harness", "packets", "runs")  # folders named by the function's address
SKIP = {"harness", "packets", "runs", "matched", "translated_port", "work", "build", "readable", "sandbox", "ghidra_slots"}
SKIP_STATE = {"wave_game_logs", "fnlocks", "worker_busy", "ghidra_scripts", tx_share.SHARE, "wave_game_share_base.json",
              "wave_game_share_home.json"}
BASE = "wave_game_share_base.json"
HOME_ONLY = "wave_game_share_home.json"  # on the home machine: functions a helper ran out of time on or set aside


def key(project):
    """What a helper's plant must match: the catalog's and the project file's bytes (a new census or binary: plant again)."""
    ws = pathlib.Path(project) / "decomp"
    h = hashlib.sha256()
    for f in (ws / "state" / "catalog.json", ws / "project.json"):
        h.update(f.read_bytes() if f.is_file() else b"-")
    return h.hexdigest()[:16]


def _tar(out, entries, man):
    """entries: [(arcname, path)] into out/pack.tgz with man (+ each file's size and sha1) as manifest.json, then
    {"tgz", "sha1", "bytes"}."""
    out = pathlib.Path(out)
    out.mkdir(parents=True, exist_ok=True)
    tmp, files = out / "pack.tgz.part", {}
    with tarfile.open(tmp, "w:gz", compresslevel=1) as t:
        for arc, p in entries:
            t.add(str(p), arcname=arc, recursive=False)
            if p.is_file():
                files[arc] = [p.stat().st_size, OPS._sha1(p)]
        (out / "manifest.json").write_text(json.dumps(dict(man, files=files)), encoding="utf-8")
        t.add(str(out / "manifest.json"), arcname="manifest.json")
    os.replace(tmp, out / "pack.tgz")
    (out / "manifest.json").unlink()
    return {"tgz": str(out / "pack.tgz"), "sha1": OPS._sha1(out / "pack.tgz"), "bytes": (out / "pack.tgz").stat().st_size,
            "files": len(files)}


def _walk(root, rel):
    """[(arcname, path)] of rel (a folder or file under root) and everything in it, no Ghidra lock, no link."""
    base = pathlib.Path(root) / rel
    if base.is_file():
        return [(rel, base)]
    out = []
    for d, dirs, names in os.walk(base):
        dirs.sort()
        for n in sorted(names):
            p = pathlib.Path(d) / n
            assert not p.is_symlink(), f"a link in the working files: {p}"
            if not n.lower().endswith(OPS.LOCKS):
                out.append((p.relative_to(root).as_posix(), p))
    return out


def _untar(d, sha1):
    """d/pack.tgz checked against sha1, unpacked into d/tree and checked against its manifest: (tree, manifest)."""
    d = pathlib.Path(d)
    tgz = d / "pack.tgz"
    if not tgz.is_file() or OPS._sha1(tgz) != sha1:
        raise SystemExit(f"{tgz}: missing or not the pack that was made (sha1 differs)")
    tree = d / "tree"
    shutil.rmtree(tree, ignore_errors=True)
    with tarfile.open(tgz, "r:gz") as t:
        t.extractall(tree, filter="data")  # refuses absolute paths, .. and links
    man = json.loads((tree / "manifest.json").read_text(encoding="utf-8"))
    for arc, (size, sha) in man["files"].items():
        p = tree / arc
        if not p.is_file() or p.stat().st_size != size or OPS._sha1(p) != sha:
            raise SystemExit(f"{arc}: differs from the pack's manifest after the copy")
    return tree, man


def seed(project, out):
    project = pathlib.Path(project)
    ws = project / "decomp"
    cfg = json.loads((ws / "project.json").read_text(encoding="utf-8"))
    gd = cfg.get("ghidra_dir")
    if gd and pathlib.Path(gd).is_absolute() and not str(pathlib.Path(gd)).lower().startswith(str(project).lower()):
        raise SystemExit(f"project.json ghidra_dir ({gd}) is outside the game folder: a helper cannot be planted from it")
    entries = []
    for p in sorted(ws.iterdir()):
        if p.name in SKIP:
            continue
        if p.name == "state":
            entries += [e for q in sorted(p.iterdir()) if q.name not in SKIP_STATE and not q.name.startswith("msvc_env")
                        and not q.name.endswith((".log", ".lock")) for e in _walk(project, f"decomp/state/{q.name}")]  # its compiler set-up is its own
        else:
            entries += _walk(project, f"decomp/{p.name}")
    h = ws / "harness"
    entries += [(f"decomp/harness/{d.name}/meta.json", d / "meta.json") for d in sorted(h.iterdir()) if (d / "meta.json").is_file()] \
        if h.is_dir() else []
    ob = project / ".work" / "onboard"
    entries += [(f".work/onboard/{f.name}", f) for f in sorted(ob.glob("*.json"))]
    return dict(_tar(out, entries, {"root": str(project), "key": key(project), "made": time.time()}), key=key(project))


def plant(project, d, sha1):
    import getpass
    import re
    project = pathlib.Path(project)
    dotted = [x for x in project.parts if x.startswith(".")]
    if dotted:
        raise SystemExit(f"{project}: Ghidra refuses a project under a folder whose name starts with '.' ({dotted[0]}): "
                         "a helper's folder needs a path without one")
    tree, man = _untar(d, sha1)
    user, owned = getpass.getuser(), 0
    for prp in tree.glob("decomp/**/*.rep/project.prp"):
        text = prp.read_text(encoding="utf-8")
        new = re.sub(r'(<STATE NAME="OWNER" TYPE="string" VALUE=")[^"]*(")', lambda m: m.group(1) + user + m.group(2), text)
        if new != text:
            prp.write_text(new, encoding="utf-8")
            owned += 1
    fixed = OPS.fixup(tree, man["root"], str(project), ["decomp/project.json", "decomp/state", ".work/onboard"])
    for rel in [r for r in ("decomp", ".work/onboard") if (tree / r).is_dir()]:
        dst = project / rel
        shutil.rmtree(dst, ignore_errors=True)
        assert not dst.exists(), f"{dst} could not be removed (in use?)"
        dst.parent.mkdir(parents=True, exist_ok=True)
        os.replace(tree / rel, dst)
    st = project / "decomp" / "state"
    offs = {n: (st / n).stat().st_size if (st / n).is_file() else 0 for n in ROWS}
    (st / BASE).write_text(json.dumps({"offsets": offs, "packs": {}}), encoding="utf-8")
    shutil.rmtree(d, ignore_errors=True)
    return {"ok": True, "key": key(project), "fixed": len(fixed), "files": len(man["files"]), "owner": user, "owned": owned}


def _since(path, off):
    """(complete lines of path from byte off, the offset after them)."""
    try:
        with open(path, "rb") as f:
            f.seek(off)
            data = f.read()
    except OSError:
        return [], off
    data = data[:data.rfind(b"\n") + 1]
    return data.decode("utf-8", "replace").splitlines(), off + len(data)


def pack(ws, out, machine, acked):
    ws = pathlib.Path(ws)
    st = ws / "state"
    base = json.loads((st / BASE).read_text(encoding="utf-8"))
    if acked in base["packs"]:  # home has it: the next pack starts after it
        base["offsets"] = base["packs"][acked]
        base["packs"] = {}
    rows, ends = {}, {}
    for n in ROWS:
        rows[n], ends[n] = _since(st / n, base["offsets"].get(n, 0))
    addrs = list(dict.fromkeys(ln.split("\t", 1)[0] for v in rows.values() for ln in v if "\t" in ln))
    if not addrs:
        return {"n": 0}
    pid = f"{machine}-{int(time.time())}"
    for old in pathlib.Path(out).glob("*-*"):  # an earlier pack: this one holds all of it (cumulative until acked)
        shutil.rmtree(old, ignore_errors=True)
    out = pathlib.Path(out) / pid
    out.mkdir(parents=True, exist_ok=True)
    for n, lines in rows.items():
        (out / n).write_text("".join(ln + "\n" for ln in lines), encoding="utf-8", newline="\n")
    led = (json.loads((st / "ledger.json").read_text(encoding="utf-8")).get("functions") or {}) if (st / "ledger.json").is_file() else {}
    vec = json.loads((st / "vectors.json").read_text(encoding="utf-8")) if (st / "vectors.json").is_file() else {}
    wg = json.loads((st / "wave_game.json").read_text(encoding="utf-8")) if (st / "wave_game.json").is_file() else {}
    keep = set(addrs)
    extra = {"ledger": {a: led[a] for a in addrs if a in led}, "vectors": {a: vec[a] for a in addrs if a in vec},
             "translated": sorted(keep & set(wg.get("translated") or [])),
             "novectors_tried": sorted(keep & set(wg.get("novectors_tried") or []))}
    (out / "extra.json").write_text(json.dumps(extra), encoding="utf-8")
    entries = [(n, out / n) for n in ROWS] + [("extra.json", out / "extra.json")]
    for a in addrs:
        for sub in PER_FN:
            if (ws / sub / a).is_dir():
                entries += [(f"{sub}/{a}/" + p.relative_to(ws / sub / a).as_posix(), p) for _, p in _walk(ws, f"{sub}/{a}")]
        if (ws / "matched" / f"{a}.c").is_file():
            entries.append((f"matched/{a}.c", ws / "matched" / f"{a}.c"))
    got = _tar(out, entries, {"id": pid, "machine": machine, "addrs": addrs})
    for n in ROWS + ("extra.json",):
        (out / n).unlink()
    base["packs"][pid] = ends
    (st / BASE).write_text(json.dumps(base), encoding="utf-8")
    return dict(got, id=pid, n=len(addrs), dir=str(out))


def _last_rows(ws):
    """{addr: the columns of its latest wave_game_translate.tsv line}."""
    f, out = pathlib.Path(ws) / "state" / ROWS[1], {}
    for ln in f.read_text(encoding="utf-8", errors="replace").splitlines() if f.is_file() else []:
        p = ln.split("\t")
        if len(p) >= 4:
            out[p[0]] = p
    return out


def _drop_rows(st, addrs):
    """The lines of addrs out of the three row files (rewritten whole, atomically)."""
    for n in ROWS:
        f = st / n
        if f.is_file():
            lines = f.read_text(encoding="utf-8", errors="replace").splitlines()
            tmp = f.with_suffix(".tmp")
            tmp.write_text("".join(ln + "\n" for ln in lines if ln.split("\t", 1)[0] not in addrs), encoding="utf-8", newline="\n")
            os.replace(tmp, f)


def _reopen(ws, addrs):
    """addrs not recorded any more: their rows and their translated / novectors_tried marks go (wave_game.recorded
    counts all three), so the next pass prepares and judges them again."""
    from core import filelock
    st, addrs = pathlib.Path(ws) / "state", set(addrs)
    _drop_rows(st, addrs)
    wg = json.loads((st / "wave_game.json").read_text(encoding="utf-8"))
    for k in ("translated", "novectors_tried"):
        wg[k] = [a for a in wg.get(k) or [] if a not in addrs]
    filelock.write_json(st / "wave_game.json", wg, indent=1)


def merge(ws, packs, fn_s, late, weights=None, min_each=0, home=None):
    from core import callee_drift, filelock, paths
    ws = pathlib.Path(ws)
    st = ws / "state"
    wg_f = st / "wave_game.json"
    acked, merged, came, todo, slow = [], {}, [], [], set()
    for spec in packs:
        d, sha1 = spec.rsplit("=", 1)
        d = pathlib.Path(d)
        if (d / "merged.json").is_file() and not (d / "pack.tgz").is_file():  # put in by an earlier merge whose answer was lost
            acked.append(json.loads((d / "merged.json").read_text(encoding="utf-8"))["id"])
            continue
        todo.append((d,) + _untar(d, sha1))  # every pack checked before any is put in
    cs = {a for _, _, man in todo for a in man["addrs"]}
    callers = {d.name for d in (ws / "harness").iterdir() if d.name not in cs and any(
        isinstance(c, dict) and c.get("addr") in cs for c in (json.loads((d / "meta.json").read_text(encoding="utf-8"))
                                                                  .get("callees") or []))
        if (d / "meta.json").is_file()} if cs and (ws / "harness").is_dir() else set()
    before = set(callee_drift.scan(ws / "harness", callers)) if callers else set()
    for d, tree, man in todo:
        addrs = man["addrs"]
        text = {n: ((tree / n).read_text(encoding="utf-8") if (tree / n).is_file() else "").splitlines(True) for n in ROWS}
        col = lambda ln: ln.split("\t")[1:2]  # noqa: E731
        new = {ln.split("\t", 1)[0] for ln in text[ROWS[2]]} | {ln.split("\t", 1)[0] for ln in text[ROWS[1]] if col(ln) == ["STUCK"]} \
            | {ln.split("\t", 1)[0] for ln in text[ROWS[0]] if col(ln) == ["timeout"]}
        slow |= new  # a helper's timeout, set-aside or STUCK is not final: only its prepare rows come; home starts it there
        for a in [a for a in addrs if a not in new]:
            for sub in PER_FN:
                if (tree / sub / a).is_dir():
                    shutil.rmtree(ws / sub / a, ignore_errors=True)
                    (ws / sub).mkdir(exist_ok=True)
                    os.replace(tree / sub / a, ws / sub / a)
            if (tree / "matched" / f"{a}.c").is_file():
                (ws / "matched").mkdir(exist_ok=True)
                os.replace(tree / "matched" / f"{a}.c", ws / "matched" / f"{a}.c")
        for n in ROWS[:2]:
            keep = [ln for ln in text[n] if n == ROWS[0] or ln.split("\t", 1)[0] not in new]
            if keep:
                with open(st / n, "a", encoding="utf-8", newline="\n") as f:
                    f.write("".join(keep))
        ex = json.loads((tree / "extra.json").read_text(encoding="utf-8"))
        ex.update({k: {a: v for a, v in ex[k].items() if a not in new} for k in ("ledger", "vectors")},
                  **{k: [a for a in ex[k] if a not in new] for k in ("translated", "novectors_tried")})
        if ex["ledger"]:
            filelock.update_json(paths.LEDGER, lambda data: data.setdefault("functions", {}).update(ex["ledger"]),
                                 {"loop": False, "functions": {}}, dump=filelock.dumps_rows)
        if ex["vectors"]:
            filelock.update_json(st / "vectors.json", lambda data: data.update(ex["vectors"]), {})
        wg = json.loads(wg_f.read_text(encoding="utf-8")) if wg_f.is_file() else {"steps": {}, "hours": {}}
        for k in ("translated", "novectors_tried"):
            wg[k] = list(dict.fromkeys((wg.get(k) or []) + ex[k]))
        filelock.write_json(wg_f, wg, indent=1)
        shutil.rmtree(tree, ignore_errors=True)
        (d / "pack.tgz").unlink()
        (d / "merged.json").write_text(json.dumps({"id": man["id"], "n": len(addrs), "at": time.time()}), encoding="utf-8")
        acked.append(man["id"])
        merged[man["id"]] = len(addrs)
        came += addrs
    reopened = []
    if came:  # what the merge itself made stale: a callee's signature here other than the one it was judged against
        last = _last_rows(ws)
        after = callee_drift.scan(ws / "harness", cs | callers)
        reopened = sorted(a for a in after if a in last and (a in cs or a not in before))
        if reopened:
            _reopen(ws, reopened)
    hf = st / HOME_ONLY
    ho = set(json.loads(hf.read_text(encoding="utf-8"))) if hf.is_file() else set()
    if slow - ho:
        ho |= slow
        filelock.write_json(hf, sorted(ho))
    out = tx_share.open_work(ws, fn_s, late)
    shares = {}
    if weights and len(out["open"]) >= min_each * len(weights):  # else the home machine keeps the last ones
        assert home in weights, f"the home machine {home} is not in the deal {sorted(weights)}"
        cat, rest = tx_share.catalog(ws), [a for a in out["open"] if a not in ho]
        shares = tx_share.deal(rest, weights, {a: tx_share.cost(cat.get(a, {})) for a in rest})
        mine = set(shares[home]) | (set(out["open"]) & ho)  # home's last tries stay home
        shares[home] = [a for a in out["open"] if a in mine]
    return dict(out, open=len(out["open"]), shares=shares, home_only=len(set(out["open"]) & ho), acked=acked, merged=merged, reopened=reopened,
                key=key(ws.parent))


def main(argv):
    cmd = argv[0] if argv else ""
    if cmd == "seed":
        res = seed(argv[1], argv[2])
    elif cmd == "plant":
        res = plant(argv[1], argv[2], argv[3])
    elif cmd == "key":
        res = {"key": key(argv[1]) if (pathlib.Path(argv[1]) / "decomp" / "project.json").is_file() else None}
    elif cmd == "pack":
        res = pack(argv[1], argv[2], argv[3], argv[4] if len(argv) > 4 else "")
    elif cmd == "merge":
        os.environ["DECOMP_PROJECT"] = str(pathlib.Path(argv[1]).resolve())  # core.paths reads it at import
        opts = {"--fn-s": tx_share.FN_S, "--late": tx_share.LATE_S, "--deal": "{}", "--min-each": 0, "--home": ""}
        rest, packs = argv[2:], []
        while rest:
            k = rest.pop(0)
            if k in opts:
                opts[k] = rest.pop(0) if k in ("--deal", "--home") else int(rest.pop(0))
            else:
                packs.append(k)
        res = merge(argv[1], packs, opts["--fn-s"], opts["--late"], json.loads(opts["--deal"]), opts["--min-each"],
                    opts["--home"])
    elif cmd == "reopen":  # reopen WS FILE: the functions FILE lists (one a line) are open again
        addrs = pathlib.Path(argv[2]).read_text(encoding="utf-8").split()
        _reopen(argv[1], addrs)
        res = {"ok": True, "reopened": len(addrs)}
    else:
        raise SystemExit("usage: tx_share_pack.py seed|plant|key|pack|merge|reopen ... (see the module doc)")
    print(json.dumps(res))


if __name__ == "__main__":
    main(sys.argv[1:])
