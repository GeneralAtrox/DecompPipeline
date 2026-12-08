"""The Saturn games' "--live" route of play/launch.py: this laptop's newest game folder, built here, then started.

    launch.py GAME DISC --live [exe arguments...]

A Saturn game has no laptop2 live line yet (no bare repo, no live.json): its source is the game's own folder on this
laptop (SATURN below; not a git repository), and the build kit is DecompPipeline's master. Neither is built in place:
  play/src/GAME                  a copy of the game's port inputs (port/*.txt, game.json, build.py, hand/*.c) and its
                                 code image (research/ws-main/binary/image.bin), copied only when they differ
  play/src/DecompPipeline-GAME   a worktree of the DecompPipeline checkout at its master commit (objects shared; its
                                 own working tree is never touched)
The game's port/build.py builds the copy (DP_ROOT = the kit worktree). Translating the code is the slow step, so it is
kept (--reuse) while what it reads (the body lists, build.py, the image, the kit's Saturn translator) is the same;
the generator and compiler run when anything else changed, and not at all when nothing did. A failed build stops here:
no older exe is started in its place. The exe starts on DISC from the build folder.
Exit: the game's own code; 91 the build failed; 92 there is no source to build.

Nearest existing: launch.py's live() for the Dreamcast-kit games - it fetches laptop2's committed source and builds with
port/tools/build.py; a Saturn game builds with its own port/build.py and has nothing on laptop2 to fetch.
"""
import hashlib
import os
import pathlib
import shutil
import subprocess
import sys

PLAY = pathlib.Path(__file__).resolve().parent
SRC = PLAY / "src"
KIT_REPO = pathlib.Path(os.environ.get("DECOMP_PIPELINE") or PLAY.parent.parent / "DecompPipeline")
SATURN = {"Robopit": pathlib.Path(r"C:\Projects\SegaSaturn\Robopit")}
BUILD_FAILED, NO_SOURCE = 91, 92
IMAGE = pathlib.PurePosixPath("research/ws-main/binary/image.bin")
TRANSLATION_INPUTS = ("port/bodies_catalogue.txt", "port/bodies_extra.txt", "port/build.py", IMAGE.as_posix())


def git(repo, *args, timeout=120):
    try:
        r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return 124, "timed out"
    return r.returncode, (r.stdout + r.stderr).strip()


def inputs(root):
    """{relative path: file} of what a build reads from a game folder."""
    out = {n: root / n for n in ("port/game.json", *TRANSLATION_INPUTS)}
    out.update({f"port/hand/{p.name}": p for p in sorted((root / "port" / "hand").glob("*.c"))})
    return out


def digest(files, extra=""):
    h = hashlib.sha256(extra.encode())
    for name in sorted(files):
        h.update(f"{name} {hashlib.sha256(files[name].read_bytes()).hexdigest()}\n".encode())
    return h.hexdigest()


def sync_game(game, folder, mirror):
    """Copies the inputs that differ into the mirror; drops hand/ bodies the folder no longer has. Error text or None."""
    files = inputs(folder)
    missing = [n for n, p in files.items() if not p.is_file()]
    if missing:
        return f"{folder} has no {', '.join(missing)}"
    for n, p in files.items():
        dest = mirror / n
        if not dest.is_file() or dest.stat().st_size != p.stat().st_size or dest.read_bytes() != p.read_bytes():
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, dest)
    keep = {pathlib.Path(n).name for n in files if n.startswith("port/hand/")}
    for p in (mirror / "port" / "hand").glob("*.c"):
        if p.name not in keep:
            p.unlink()
    return None


def sync_kit(game, kit):
    """The kit worktree at the checkout's master (or DECOMP_PIPELINE_REF). Error text or None."""
    if not (KIT_REPO / ".git").exists():
        return f"no DecompPipeline checkout at {KIT_REPO}: set DECOMP_PIPELINE"
    rc, want = git(KIT_REPO, "rev-parse", os.environ.get("DECOMP_PIPELINE_REF", "master"))
    if rc:
        return f"the kit's commit is unknown: {want}"
    if not kit.is_dir():
        git(KIT_REPO, "worktree", "prune")
        rc, out = git(KIT_REPO, "worktree", "add", "-q", "--detach", str(kit), want, timeout=300)
    elif git(kit, "rev-parse", "HEAD")[1] != want:
        git(kit, "checkout", "-q", "--", ".")
        rc, out = git(kit, "checkout", "-q", "--detach", want, timeout=300)
    else:
        rc, out = 0, ""
    if rc:
        return f"the kit checkout failed: {out}"
    cfg = KIT_REPO / "config.local.json"  # this laptop's tool paths (Visual Studio): git-ignored
    if cfg.is_file() and (not (kit / cfg.name).is_file() or (kit / cfg.name).read_bytes() != cfg.read_bytes()):
        shutil.copy2(cfg, kit / cfg.name)
    return None


def live(game, disc, rest):
    folder = SATURN.get(game)
    if not folder:
        raise SystemExit(f"no Saturn route for {game}")
    mirror, kit = SRC / game, SRC / f"DecompPipeline-{game}"
    build = mirror / "port" / "build"
    exe = build / "robopit.exe"
    print(f"Taking {game}'s newest source from {folder} and the kit from {KIT_REPO.name} master...", flush=True)
    err = sync_game(game, folder, mirror) or sync_kit(game, kit)
    if err:
        print(f"\n  {err}\nNothing was started.")
        return NO_SOURCE
    kit_commit, subject = git(kit, "rev-parse", "HEAD")[1], git(kit, "log", "-1", "--format=%s")[1]
    tx_tree = git(kit, "rev-parse", "HEAD:targets/saturn_sh2/translator")[1]
    files = inputs(mirror)
    tx_stamp = digest({n: p for n, p in files.items() if n in TRANSLATION_INPUTS}, tx_tree)
    all_stamp = digest(files, kit_commit)
    what = f"{game} inputs {all_stamp[:8]} with kit {kit_commit[:8]} ({subject[:70]})"
    flag, done = build / ".translated", build / ".built"
    if exe.is_file() and done.is_file() and done.read_text(encoding="utf-8").strip() == all_stamp:
        print(f"Already built: {what}.")
    else:
        reuse = (build / "txA" / "c").is_dir() and (build / "txB" / "c").is_dir() and flag.is_file() \
            and flag.read_text(encoding="utf-8").strip() == tx_stamp
        done.unlink(missing_ok=True)  # a failed build below must not leave an exe that looks current
        print(f"Building {what}" + ("" if reuse else "\n  (the code is translated first: this takes several minutes)"),
              flush=True)
        env = dict(os.environ, DP_ROOT=str(kit))
        rc = subprocess.run([sys.executable, str(mirror / "port" / "build.py"), *(["--reuse"] if reuse else [])],
                            cwd=mirror / "port", env=env).returncode
        if rc or not exe.is_file():
            print(f"\nThe build failed (code {rc}); the messages above say why. Nothing was started.")
            return BUILD_FAILED
        flag.write_text(tx_stamp + "\n", encoding="utf-8")
        done.write_text(all_stamp + "\n", encoding="utf-8")
    print(f"\nBuilt {what}. Starting it.", flush=True)
    return subprocess.run([str(exe), "--disc", disc, *rest], cwd=build).returncode
