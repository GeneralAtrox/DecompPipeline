"""Puts a card's newest state where the main laptop's "Start Game.bat" fetches it (the live line).

    py -3.12 live_push.py GAME --game GAME_REPO --dp DP_REPO --port PORT_COPY [--note TEXT]

Runs on the remote machine (installed as C:/Users/user/dpwork/live/live_push.py). GAME is Spawn, PowerStone2 or ToyCommander.
After each fix a card commits (tracked files only: what is not committed is not pushed) and runs this. It
  1. pushes GAME_REPO's HEAD to dpwork/live/GAME.git branch `live`, and DP_REPO's HEAD to dpwork/live/DecompPipeline.git
     branch `live-GAME` (the kit this game builds with). Fast-forward only: when the push is refused, another clone
     pushed since: merge dpwork/live's branch into yours, then run this again.
  2. packs what the build reads and git does not carry (gitignored) into dpwork/live/GAME/rows.tar. PORT_COPY is the
     folder the card builds: its game.json and overlays.json name, with machine paths, each unit's workspace and
     translator C folder (the repo's own files name the same places relative). Per unit: the judged translator C
     (translated_port/: results_translated_sp_*.json, translated_sp/**) and the workspace state the build reads
     (state/: catalog, code ranges, function bodies, fsca table, known runs...; harness/*/meta.json).
  3. writes dpwork/live/GAME/live.json last (commit, DP commit, rows hash, time, note): the launcher reads it first.
Nothing here touches the card's clones except reading them.
Nearest existing: dpwork/play/publish.sh (publishes a built exe); this publishes source, which the main laptop builds.
"""
import argparse
import datetime
import hashlib
import json
import os
import pathlib
import subprocess
import sys
import tarfile

LIVE = pathlib.Path(os.environ.get("LIVE_ROOT", r"C:\Users\user\dpwork\live"))
GAMES = ("Spawn", "PowerStone2", "ToyCommander")


def git(repo, *args, check=True):
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    if check and r.returncode:
        sys.exit(f"live_push: git {' '.join(args)} in {repo}: {(r.stderr or r.stdout).strip()}")
    return r.stdout.strip()


def push(repo, bare, branch):
    """FF-only push of repo's HEAD to the bare repo's branch; returns the commit."""
    dirty = git(repo, "status", "--porcelain", "--untracked-files=no")
    if dirty:
        sys.exit(f"live_push: {repo} has uncommitted changes to tracked files; commit them first (only commits are "
                 f"pushed):\n{dirty}")
    if not bare.is_dir():
        bare.mkdir(parents=True)
        git(bare, "init", "--bare", "-q")
    r = subprocess.run(["git", "-C", str(repo), "push", "-q", str(bare), f"HEAD:refs/heads/{branch}"],
                       capture_output=True, text=True)
    if r.returncode:
        sys.exit(f"live_push: the push of {repo} to {bare.name} {branch} was refused (not a fast-forward: another clone "
                 f"pushed there). Merge it into yours (git fetch {bare} {branch}; git merge FETCH_HEAD), then run "
                 f"this again.\n{r.stderr.strip()}")
    return git(repo, "rev-parse", "HEAD")


# readable.json is the ledger of which readable files count (core/lookalike.readable_sources): a build without it takes
# the translator's C for every function (tx_port.pick: "readable C: 9, translator C: 2721"), a different program.
STATE_FILES = ("catalog.json", "catalog_overrides.txt", "code_ranges.txt", "function_bodies.txt", "switch_tables.tsv",
               "dead_functions.tsv", "known_runs.tsv", "graph.tsv", "systems.json", "fsca_table.bin", "readable.json")


def mappings(repo_port, card_port):
    """[(destination relative to the repo, the card's absolute path, kind)] from the repo's game.json and
    overlays.json against the card's copies: kind "tx" (a translated_port folder), "ws" (a workspace) or "file"."""
    out = []

    def add(rel, src, kind):
        rel = os.path.normpath(os.path.join("port", rel)).replace("\\", "/")
        dest = os.path.normpath(rel).replace("\\", "/")
        if os.path.isabs(src) and (dest, src, kind) not in out:
            out.append((dest, src, kind))

    def one(repo, card):
        for key, kind in (("decomp", "ws"), ("fsca_table", "file")):
            if isinstance(repo.get(key), str) and isinstance(card.get(key), str):
                add(repo[key], card[key], kind)
        tc, cc = repo.get("translator_c"), card.get("translator_c")
        if isinstance(tc, dict) and isinstance(cc, dict):
            tc, cc = tc.get("dir"), cc.get("dir")
        if isinstance(tc, str) and isinstance(cc, str):
            add(tc, cc, "tx")

    g = lambda f: json.loads((pathlib.Path(f)).read_text(encoding="utf-8"))
    one(g(repo_port / "game.json"), g(card_port / "game.json"))
    if (repo_port / "overlays.json").is_file() and (card_port / "overlays.json").is_file():
        ro, co = g(repo_port / "overlays.json")["overlays"], g(card_port / "overlays.json")["overlays"]
        for r, c in zip(ro, co):
            one(r, c)
    return out


def rows_files(maps):
    """([(archive name, path)] of what the build reads under each mapped place, the same for the disc-derived
    binaries, which change rarely)."""
    out, static = {}, {}
    for dest, src, kind in maps:
        src = pathlib.Path(src)
        if kind == "file":
            if src.is_file():
                out[dest] = src
        elif kind == "tx":
            for f in sorted(src.glob("results_translated_sp_*.json")):
                out[f"{dest}/{f.name}"] = f
            sp = src / "translated_sp"
            for f in sorted(sp.rglob("*")) if sp.is_dir() else []:
                if f.is_file():
                    out[f"{dest}/translated_sp/{f.relative_to(sp).as_posix()}"] = f
        else:
            for n in STATE_FILES:
                if (src / "state" / n).is_file():
                    out[f"{dest}/state/{n}"] = src / "state" / n
            for f in sorted(src.glob("harness/*/meta.json")):
                out[f"{dest}/harness/{f.parent.name}/meta.json"] = f
            for f in sorted((src / "binary").glob("*")) if (src / "binary").is_dir() else []:
                if f.is_file():  # the unit's binary, cut from the disc: static, so it goes in its own archive
                    static[f"{dest}/binary/{f.name}"] = f
    return sorted(out.items()), sorted(static.items())


def pack(files, dest, mode="w:gz"):
    tmp = dest.with_suffix(".tmp")
    with tarfile.open(tmp, mode, **({"compresslevel": 3} if mode.endswith("gz") else {})) as t:
        for name, f in files:
            ti = t.gettarinfo(str(f), name)
            ti.uid = ti.gid = 0
            ti.uname = ti.gname = ""
            ti.mtime = int(f.stat().st_mtime)
            with open(f, "rb") as fh:
                t.addfile(ti, fh)
    h = hashlib.sha256()
    with open(tmp, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    os.replace(tmp, dest)
    return h.hexdigest()[:16]


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("game", choices=GAMES)
    ap.add_argument("--game", dest="repo", required=True, help="the card's clone of the game repo")
    ap.add_argument("--dp", required=True, help="the card's DecompPipeline clone (the kit this game builds with)")
    ap.add_argument("--port", required=True, help="the folder the card builds (its game.json/overlays.json)")
    ap.add_argument("--note", default="")
    a = ap.parse_args()
    maps = mappings(pathlib.Path(a.repo) / "port", pathlib.Path(a.port))
    if not maps:
        sys.exit(f"live_push: {a.port} names no workspace or translator C folder different from the repo's own")
    gdir = LIVE / a.game
    gdir.mkdir(parents=True, exist_ok=True)
    commit = push(pathlib.Path(a.repo), LIVE / f"{a.game}.git", "live")
    dp_commit = push(pathlib.Path(a.dp), LIVE / "DecompPipeline.git", f"live-{a.game}")
    files, static = rows_files(maps)
    rows = pack(files, gdir / "rows.tar") if files else ""
    listing = [f"{n}|{f.stat().st_size}|{f.stat().st_mtime_ns}" for n, f in static]
    sig = hashlib.sha256(chr(10).join(listing).encode()).hexdigest()[:16]  # repack only when a binary changed
    sig_file = gdir / "static.sig"
    if static and not (sig_file.is_file() and sig_file.read_text().strip() == sig and (gdir / "static.tar").is_file()):
        pack(static, gdir / "static.tar", "w")
        sig_file.write_text(sig + chr(10))
    info = {"commit": commit, "dp_commit": dp_commit, "dp_branch": f"live-{a.game}", "rows": rows,
            "static": sig if static else "", "static_bytes": (gdir / "static.tar").stat().st_size if static else 0,
            "rows_files": len(files), "places": len(maps),
            "pushed": datetime.datetime.now().isoformat(timespec="seconds"), "note": a.note,
            "subject": git(a.repo, "log", "-1", "--format=%s")}
    tmp = gdir / "live.tmp"
    tmp.write_text(json.dumps(info, indent=1), encoding="utf-8")
    os.replace(tmp, gdir / "live.json")
    print(f"live_push: {a.game} {commit[:8]} (DP {dp_commit[:8]}), {len(files)} files from {len(maps)} "
          f"places, rows {rows or 'none'}")


if __name__ == "__main__":
    main()
