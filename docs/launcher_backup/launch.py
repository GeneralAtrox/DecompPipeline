"""Starts a game: the shared script behind every game's "Start Game.bat" and "Play Published Build.bat".

    python play/launch.py GAME DISC [--live | --sync-only] [port.exe arguments...]

--live for Robopit (a Saturn game) builds this laptop's game folder with its own build.py: see saturn_local.py.
--live (Spawn, PowerStone2, ToyCommander; laptop2's newest source, built on this laptop (see live() below).
Without it (every "Play Published Build.bat"), the published build at once:
GAME is a folder of play/ (Spawn, PowerStone2, ToyCommander). First it asks laptop2, for 3 s at most, which build is
newest (dpwork/play/GAME/latest.txt, written by dpwork/play/publish.sh at each round's end). When that differs from
play/GAME/build.txt it copies the new build over (port.exe, port.map, the DLLs, shaders), keeping the one before in
play/GAME/previous. Saves and settings (play/GAME/data) are never touched. With laptop2 off or unreachable it plays
the build it has. Then it starts port.exe on DISC, nothing rebuilt. --sync-only copies and stops.
Exit: port.exe's own code; 90 when there is no play build yet (the launcher then builds this laptop's copy).
"""
import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tarfile
import tempfile

PLAY = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(PLAY))
import saturn_local  # noqa: E402
REMOTE = "dpwork/play"  # under the remote machine's home folder, C:/Users/user
SSH = ["-o", "ConnectTimeout=3", "-o", "BatchMode=yes", "-o", "LogLevel=ERROR"]
NO_BUILD = 90


def remote_latest(game):
    """laptop2's latest.txt (first line: the build's folder), "" when it has published none for GAME, or None when
    laptop2 can't be asked. laptop2's ssh shell is cmd."""
    f = f"C:\\Users\\user\\dpwork\\play\\{game}\\latest.txt"
    try:
        r = subprocess.run(["ssh", *SSH, "laptop2", f"if exist {f} (type {f}) else (echo none)"],
                           capture_output=True, text=True, timeout=6)
    except (OSError, subprocess.TimeoutExpired):
        return None
    text = r.stdout.strip()
    if r.returncode or not text:
        return None
    return "" if text == "none" else text


def install(game, latest):
    """Copies laptop2's build into play/GAME; True when it is in place."""
    stamp = latest.splitlines()[0].strip()
    dest, incoming = PLAY / game, PLAY / ".incoming"
    incoming.mkdir(exist_ok=True)
    print(f"New build on laptop2: {latest.splitlines()[-1].strip()}. Copying it...", flush=True)
    try:
        r = subprocess.run(["scp", "-q", "-r", *SSH, f"laptop2:{REMOTE}/{game}/{stamp}", str(incoming)],
                           capture_output=True, text=True, timeout=300)
    except (OSError, subprocess.TimeoutExpired):
        r = None
    new = incoming / stamp
    if not r or r.returncode or not (new / "port.exe").is_file():
        print("  the copy did not finish; playing the build you have.")
        return False
    old = dest / "previous"
    try:
        # port.exe first (an open game stops the swap before anything moved), build.txt last
        for f in sorted(new.rglob("*"), key=lambda p: (p.name != "port.exe", p.name == "build.txt")):
            if f.is_dir():
                continue
            rel = f.relative_to(new)
            if (dest / rel).is_file():  # the build before goes to previous/, replacing the one before that
                (old / rel).parent.mkdir(parents=True, exist_ok=True)
                os.replace(dest / rel, old / rel)
            (dest / rel).parent.mkdir(parents=True, exist_ok=True)
            os.replace(f, dest / rel)
    except PermissionError:
        print("  the game is still open: close it and start again.")
        return False
    for d in sorted(new.rglob("*"), key=lambda p: len(p.parts), reverse=True) + [new]:
        if d.is_dir() and not any(d.iterdir()):
            d.rmdir()
    print("  done.", flush=True)
    return True


# ---- --live: laptop2's newest source, built on this laptop ---------------------------------------------------------
# laptop2 is the origin. Each card runs dpwork/live/live_push.py after a fix (live/live_push.py here is its source):
# that puts the game's committed HEAD on dpwork/live/GAME.git (branch live), the DecompPipeline kit it builds with on
# dpwork/live/DecompPipeline.git (branch live-GAME), and the gitignored files the build reads (judged translator C,
# workspace state: git does not carry them) in dpwork/live/GAME/rows.tar; dpwork/live/GAME/live.json names them.
# Here that is fetched into mirrors of our own, never into the repositories you work in:
#   play/src/GAME                  a clone of the live branch (fast-forwarded only; the rows laid over it)
#   play/src/DecompPipeline-GAME   a worktree of the DecompPipeline checkout at the live kit commit (its objects are
#                                  shared; its master, working tree and untracked files are never touched)
# then the kit's build.py builds the mirror (what changed only) and port.exe starts on DISC with the same data folder
# as the published build (play/GAME/data). A build that fails stops here: no older exe is started in its place.
LIVE_URL = "laptop2:C:/Users/user/dpwork/live"
SRC = PLAY / "src"
KIT_REPO = pathlib.Path(os.environ.get("DECOMP_PIPELINE") or PLAY.parent.parent / "DecompPipeline")
BUILD_FLAGS = {"Spawn": ["--engine", "--progress"], "PowerStone2": ["--engine", "--progress"],
               "ToyCommander": ["--engine", "--progress"]}
BUILD_FAILED, NO_SOURCE = 91, 92
GEN_FILES = ("include/game.h", "include/port_config.h", "port_files.cmake", "port_entry.c", "fsca_table.c")  # gen_port's
GIT_SSH = f'"{sys.executable}" "{PLAY / "live" / "gitssh.py"}"'


def run_git(repo, *args, timeout=60, remote=False):
    env = dict(os.environ, GIT_SSH_COMMAND=GIT_SSH) if remote else None
    try:
        r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, timeout=timeout, env=env)
    except subprocess.TimeoutExpired:
        return 124, "timed out"
    return r.returncode, (r.stdout + r.stderr).strip()


def remote_live(game):
    """laptop2's live.json as a dict, "" when it has none for GAME, None when it can't be asked."""
    f = f"C:\\Users\\user\\dpwork\\live\\{game}\\live.json"
    try:
        r = subprocess.run(["ssh", *SSH, "laptop2", f"if exist {f} (type {f}) else (echo none)"],
                           capture_output=True, text=True, timeout=6)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode or not r.stdout.strip():
        return None
    try:
        return "" if r.stdout.strip() == "none" else json.loads(r.stdout)
    except ValueError:
        return None


def sync_game(game, info, mirror):
    """Brings the game mirror to info["commit"], fast-forward only. An error text, or None when it is there."""
    if not (mirror / ".git").is_dir():
        SRC.mkdir(exist_ok=True)
        print(f"  first time: cloning {game}'s live source from laptop2...", flush=True)
        rc, out = run_git(SRC, "clone", "-q", "--branch", "live", f"{LIVE_URL}/{game}.git", game, timeout=600, remote=True)
        return None if rc == 0 else f"the clone from laptop2 failed: {out}"
    if run_git(mirror, "rev-parse", "HEAD")[1] == info["commit"]:
        return None
    print(f"  fetching {game}'s source from laptop2...", flush=True)
    rc, out = run_git(mirror, "fetch", "-q", f"{LIVE_URL}/{game}.git", "live", timeout=300, remote=True)
    if rc:
        return f"the fetch from laptop2 failed: {out}"
    run_git(mirror, "checkout", "-q", "--", ".")  # the mirror holds no work of yours: undo the rows laid over tracked files
    # rows laid over the mirror (sync_rows) are untracked files; when the new commit starts tracking one of them git refuses to merge
    for n in run_git(mirror, "diff", "--name-only", "--diff-filter=A", "HEAD", info["commit"])[1].splitlines():
        p = mirror / n
        if p.is_file() and run_git(mirror, "ls-files", "--error-unmatch", n)[0]:
            p.unlink()
    rc, out = run_git(mirror, "merge", "-q", "--ff-only", info["commit"])
    if rc:
        return f"laptop2's newest source does not continue from the one built here (its history was rewritten): {out}"
    return None


def sync_kit(game, info):
    """The kit worktree at info["dp_commit"], with this checkout's config.local.json. An error text, or None."""
    kit = SRC / f"DecompPipeline-{game}"
    if not (KIT_REPO / ".git").exists():
        return f"no DecompPipeline checkout at {KIT_REPO}: set DECOMP_PIPELINE"
    want = info["dp_commit"]
    if not kit.is_dir() or run_git(kit, "rev-parse", "HEAD")[1] != want:
        if run_git(KIT_REPO, "cat-file", "-e", f"{want}^{{commit}}")[0]:
            print("  fetching the build kit from laptop2...", flush=True)
            rc, out = run_git(KIT_REPO, "fetch", "-q", f"{LIVE_URL}/DecompPipeline.git",
                              f"+{info['dp_branch']}:refs/live/{game}", timeout=300, remote=True)
            if rc:
                return f"the kit fetch from laptop2 failed: {out}"
        if not kit.is_dir():
            run_git(KIT_REPO, "worktree", "prune")  # a folder that was deleted leaves its registration behind
            rc, out = run_git(KIT_REPO, "worktree", "add", "-q", "--detach", str(kit), want, timeout=300)
        else:
            run_git(kit, "checkout", "-q", "--", ".")
            rc, out = run_git(kit, "checkout", "-q", "--detach", want, timeout=300)
        if rc:
            return f"the kit checkout failed: {out}"
    cfg = KIT_REPO / "config.local.json"  # this laptop's tool paths (Visual Studio, vcpkg): git-ignored
    if cfg.is_file() and (not (kit / cfg.name).is_file() or (kit / cfg.name).read_bytes() != cfg.read_bytes()):
        shutil.copy2(cfg, kit / cfg.name)
    return None


def sync_rows(game, info, mirror):
    """Lays laptop2's rows.tar (the translated C and workspace state) and static.tar (the binaries cut from the disc,
    which change rarely) over the mirror when they differ from the ones laid before. An error text, or None."""
    for key, name, mode in (("static", "static.tar", "static"), ("rows", "rows.tar", "rows")):
        stamp = mirror / f".live_{key}"
        if not info.get(key) or (stamp.is_file() and stamp.read_text(encoding="utf-8").strip() == info[key]):
            continue
        print(f"  copying {name} from laptop2 ({info.get('rows_files', '?') if key == 'rows' else 'disc binaries'})...",
              flush=True)
        with tempfile.TemporaryDirectory(dir=SRC) as tmp:
            tar = pathlib.Path(tmp) / name
            try:
                r = subprocess.run(["scp", "-q", *SSH, f"laptop2:dpwork/live/{game}/{name}", str(tar)],
                                   capture_output=True, text=True, timeout=900)
            except (OSError, subprocess.TimeoutExpired):
                return f"the copy of {name} from laptop2 did not finish"
            if r.returncode:
                return f"the copy of {name} from laptop2 failed: {r.stderr.strip()}"
            if key == "rows" and hashlib.sha256(tar.read_bytes()).hexdigest()[:16] != info["rows"]:
                return "the rows changed on laptop2 while copying (a card was pushing): start again"
            if key == "static" and tar.stat().st_size != info.get("static_bytes"):
                return "static.tar changed on laptop2 while copying (a card was pushing): start again"
            with tarfile.open(tar) as t:
                names = t.getnames()
                for n in names:
                    if n.startswith(("/", "..")) or ".." in n.split("/") or ":" in n:
                        return f"{name} holds an unsafe path ({n})"
                if key == "rows":
                    for d in {n.split("/translated_port/")[0] + "/translated_port" for n in names if "/translated_port/" in n}:
                        shutil.rmtree(mirror / d, ignore_errors=True)  # a function laptop2 dropped must not stay behind
                t.extractall(mirror, filter="data")
        stamp.write_text(info[key] + chr(10), encoding="utf-8")
    return None


def gen_stamp(game, mirror, head, kit_head):
    """What the generated files (build/gen) are made from: the game commit and the rows laid over it, the kit commit,
    the build flags, and the generated files being there. The same stamp as the last successful build means gen_port
    would write the same files, so build.py runs with --no-gen (CMake and Ninja still check the compile)."""
    gen = mirror / "port" / "build" / "gen"
    parts = [head, kit_head, " ".join(BUILD_FLAGS[game]), str(all((gen / n).is_file() for n in GEN_FILES))]
    for key in ("rows", "static"):
        f = mirror / f".live_{key}"
        parts.append(f.read_text(encoding="utf-8").strip() if f.is_file() else "")
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()[:16]


def live(game, disc, rest):
    """The --live path. Exit: port.exe's own code; 91 the build failed; 92 there is no source to build."""
    if game not in BUILD_FLAGS:
        raise SystemExit(f"--live is for {', '.join(BUILD_FLAGS)}")
    mirror, kit = SRC / game, SRC / f"DecompPipeline-{game}"
    print("Asking laptop2 for the newest source...", end=" ", flush=True)
    info = remote_live(game)
    if info:
        print(f"{info['commit'][:8]}  {info.get('subject', '')}")
        err = sync_game(game, info, mirror) or sync_kit(game, info) or sync_rows(game, info, mirror)
        if err:
            print(f"\n  {err}")
            info = None
            if not (mirror / "port" / "game.json").is_file() or not kit.is_dir():
                return NO_SOURCE
            if input("Build what is here instead? [y/N] ").strip().lower() != "y":
                return NO_SOURCE
    elif info == "":
        print("laptop2 has no live source for this game yet.")
    else:
        print("laptop2 can't be reached.")
    if not info:
        if not ((mirror / "port" / "game.json").is_file() and kit.is_dir()):
            print("There is no source here to build, and laptop2 can't give it now: start again when laptop2 is on.")
            return NO_SOURCE
        print("Building the source already here (it may be older than laptop2's).")
    head, subject = run_git(mirror, "rev-parse", "HEAD")[1], run_git(mirror, "log", "-1", "--format=%s")[1]
    kit_head = run_git(kit, "rev-parse", "HEAD")[1]
    what = f"{game} {head[:8]} ({subject[:90]}) with kit {kit_head[:8]}"
    stamp_file, stamp = mirror / "port" / "build" / ".gen_stamp", gen_stamp(game, mirror, head, kit_head)
    unchanged = stamp_file.is_file() and stamp_file.read_text(encoding="utf-8").strip() == stamp
    stamp_file.unlink(missing_ok=True)  # written again only by a build that succeeds: a failed or stopped one regenerates
    print(f"Building {what}")
    print("  Nothing changed since the last build: the game's files are kept." if unchanged else
          "  The source changed since the last build: the game's files are made again (about a minute; only after an "
          "update).", flush=True)
    rc = subprocess.run([sys.executable, str(kit / "port" / "tools" / "build.py"), "--game", str(mirror / "port"),
                         *BUILD_FLAGS[game], *(["--no-gen"] if unchanged else [])]).returncode
    if rc:
        print(f"\nThe build failed (code {rc}); the messages above say why. Nothing was started.")
        return BUILD_FAILED
    stamp_file.write_text(stamp + "\n", encoding="utf-8")
    exe, data = mirror / "port" / "build" / "x86" / "port.exe", PLAY / game / "data"
    data.mkdir(parents=True, exist_ok=True)
    print(f"\nBuilt {what}. Starting it.", flush=True)
    return subprocess.run([str(exe), "--disc", disc, "--seconds", "86400", "--data-directory", str(data), *rest],
                          cwd=exe.parent).returncode


def main():
    if len(sys.argv) < 3:
        raise SystemExit(__doc__)
    game, disc, rest = sys.argv[1], sys.argv[2], sys.argv[3:]
    if "--live" in rest:
        rest = [a for a in rest if a != "--live"]
        if game in saturn_local.SATURN:  # Saturn games build with their own port/build.py (saturn_local.py)
            return saturn_local.live(game, disc, rest)
        return live(game, disc, rest)
    sync_only = "--sync-only" in rest
    rest = [a for a in rest if a != "--sync-only"]
    dest = PLAY / game
    mine = (dest / "build.txt").read_text(encoding="utf-8").strip() if (dest / "build.txt").is_file() else ""
    print("Checking laptop2 for a newer build...", end=" ", flush=True)
    latest = remote_latest(game)
    if latest is None:
        print("laptop2 not reachable; playing the build you have.")
    elif latest == "":
        print("none published there yet.")
    elif latest == mine:
        print("you have the newest.")
    else:
        print()
        dest.mkdir(exist_ok=True)
        install(game, latest)
    if sync_only:
        return 0
    exe = dest / "port.exe"
    if not exe.is_file():
        print(f"No play build of {game} yet.")
        return NO_BUILD
    note = (dest / "build.txt").read_text(encoding="utf-8").strip().splitlines()[-1] if (dest / "build.txt").is_file() else ""
    if note:
        print(f"Build: {note}")
    return subprocess.run([str(exe), "--disc", disc, "--seconds", "86400", *rest], cwd=dest).returncode


if __name__ == "__main__":
    sys.exit(main())
