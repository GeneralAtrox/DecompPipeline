"""The window stage of tools/AutoOnboard/autoonboard.py, the Onboard step's last: the empty Phangrade game window. Start
Game.bat starts it until the game's own build exists (step 3, the boot stage, makes that), so double-clicking the bat after
Onboard opens the normal game window, black, with the title bar menu, the settings and a game log in the game's data
folder: the window, the launcher's path and the data folder proved before any of the game is translated.

The window is port/shell on the port base's native mode (port/native, base/native_game.h): no console, no disc read,
nothing emulated. It holds no game, so it is built once per kit version (kit_key: the base, the native kit, the shell and
their build script) into the DecompPipeline checkout's .work/shell/<key> with port/tools/build_native.py --x86 (32-bit,
taking the SDL3 the Dreamcast and Saturn builds already installed), and copied into each game's port/build/shell. A
headless 60-frame run of the copy, into a scratch data folder, is the stage's check.

Its own folder, not the boot build's: the game's build is a CMake folder (port/build/onboard) that a stray exe and dll
would confuse, and Start Game.bat always prefers the game's own build when it is there. When it is, the bat's lines
(shell_parts, called wherever the launcher files are written: the project, window and boot stages) remove the empty
window's folder, so nothing is left once the game is built.

The stage is ASIDE: running it again makes no later verdict stale, and a run that stops it does not stop the stages after
it (autoonboard.plan, drop_from and main read ASIDE through after, with_aside and leads), so adding it to a game that is
further on (Onboard pressed again) changes nothing else.

Nearest existing: onboard_dc_boot.Boot - builds the game's own port.exe from its translated C at step 3, minutes per game;
the empty window has no game in it, so one build serves every game and console. port/tools/build_native.py is the build it
calls (its stand-in game, removed with the tests, drew a test card: this one is black and names what comes next).
"""
import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import time

import onboard_stages as S

ASIDE = ("window",)
SHELL_REL = "port/build/shell"
CHECK_FRAMES, CHECK_S, BUILD_S = 60, 30, 900
SOURCES = ("port/base", "port/native", "port/shell")
SCRIPTS = ("port/tools/build_native.py", "port/tools/build_saturn.py")
NONE = r"""if not exist "%~dp0{exe}" if exist "%~dp0{shell}\port.exe" goto shell
if not exist "%~dp0{exe}" (
  echo {name} has no game window yet: Onboard in the Game Monitor makes an empty one, and step 3 builds the game.
  pause
  exit /b 1
)
"""
SHELL = r"""exit /b 0
:shell
rem No game is made yet: Onboard's empty Phangrade window (tools/AutoOnboard/onboard_window.py), black with the normal menu.
rem Once step 3 builds the game, the lines above start that instead and the window's folder is removed.
start "" "%~dp0{shell}\port.exe" --data-directory "%~dp0data" --shell-game "{name}" --shell-console "{console}" %*
"""


# ------------------------------------------------------------------------------------- the stage in autoonboard's plan
def after(order, name):
    """The verdicts a run starting at `name` makes stale (autoonboard.drop_from): it and every later stage, or only an
    ASIDE stage itself."""
    return [name] if name in ASIDE else order[order.index(name):]


def with_aside(names, order, verdicts, a):
    """autoonboard.plan's list plus each ASIDE stage not done yet up to --until, in its place; not with --from (its range
    is as asked)."""
    if a.from_:
        return names
    last = order.index(a.until) if a.until in order else len(order) - 1
    add = [n for n in order[:last + 1] if n in ASIDE and n not in names
           and verdicts.get(n, {}).get("status") not in ("ok", "not-applicable")]
    return [n for n in order if n in names or n in add]


def leads(names):
    """The stages whose drop_from starts a run: each ASIDE one, and the first other one unless it is machine."""
    first = next((n for n in names if n not in ASIDE), None)
    return [n for n in names if n in ASIDE or (n == first and n != "machine")]


# ---------------------------------------------------------------------------------------------- Start Game.bat lines
def drop_shell(project):
    shutil.rmtree(pathlib.Path(project) / SHELL_REL, ignore_errors=True)


def shell_parts(project, name, exe, console):
    """The {none} and {shell} lines of a console's Start Game.bat template (onboard_sat.Shape): with no game build (exe,
    relative to the project) the bat starts the empty window when it is there, else says what makes one. When the game's
    build is there the empty window's folder goes (the bat would never start it again)."""
    if (pathlib.Path(project) / exe).is_file():
        drop_shell(project)
    shell = SHELL_REL.replace("/", "\\")
    return {"none": NONE.format(exe=exe, shell=shell, name=name),
            "shell": SHELL.format(shell=shell, name=name, console=console)}


# ------------------------------------------------------------------------------------------------------- the build
def kit_key(tool):
    """16 hex digits over every file the empty window is built from, and the configured Visual Studio: a kit change
    builds it again, nothing else does."""
    h = hashlib.sha256(str(S.config_local(tool).get("vcvars", "")).encode())
    files = [p for d in SOURCES for p in sorted((tool / d).rglob("*")) if p.is_file()] + [tool / s for s in SCRIPTS]
    for p in files:
        h.update(p.relative_to(tool).as_posix().encode() + b"\0" + p.read_bytes() + b"\0")
    return h.hexdigest()[:16]


def sdl_found(tool, project):
    """An installed 32-bit SDL3 to build with as it is: the kit's shared vcpkg tree (port/tools/build_steps.vcpkg_share),
    then this game's own builds. None: build_native.py installs one with vcpkg (minutes, once)."""
    cands = [*sorted((tool / ".work" / "vcpkg_installed").glob("*/x86-windows")),
             *sorted(project.glob("port/build/*/vcpkg_installed/x86-windows")),
             project / S.STATE_DIR / "sdl3" / "vcpkg_installed" / "x86-windows"]
    return next((c for c in cands if (c / "lib" / "SDL3.lib").is_file() and (c / "bin" / "SDL3.dll").is_file()), None)


def built(ctx):
    """(the cached folder with port.exe and SDL3.dll, seconds spent building now or None when the cache had it)."""
    root, key = ctx.tool / ".work" / "shell", kit_key(ctx.tool)
    cache = root / key
    if (cache / "port.exe").is_file() and (cache / "SDL3.dll").is_file():
        return cache, None
    tmp, t0 = root / (key + ".tmp"), time.monotonic()
    shutil.rmtree(tmp, ignore_errors=True)
    sdl = sdl_found(ctx.tool, ctx.project)
    rc, tail = S.run_tool(ctx, "window", ["port/tools/build_native.py", "--game", ctx.tool / "port" / "shell", "--exe",
                                          tmp / "port.exe", "--x86", *(["--sdl", sdl] if sdl else [])], BUILD_S,
                          why=f"onboard window: the empty Phangrade game window, kit {key}", produces=tmp / "port.exe")
    if rc or not (tmp / "port.exe").is_file():
        raise S.StageError(f"the empty game window did not build (exit {rc}): {' | '.join(tail[-3:])}",
                           ["a build of port/shell (32-bit MSVC, SDL3)"], f"read {S.log_path(ctx, 'window')}")
    cache.mkdir(parents=True, exist_ok=True)
    for n in ("SDL3.dll", "port.exe"):  # port.exe last: the cache counts as there only once both are
        shutil.copy2(tmp / n, cache / (n + ".part"))
        os.replace(cache / (n + ".part"), cache / n)
    for old in root.iterdir():  # an older kit's window and this build's objects: spent
        if old != cache:
            shutil.rmtree(old, ignore_errors=True)
    return cache, round(time.monotonic() - t0, 1)


def place(cache, dest):
    """cache's port.exe and SDL3.dll into dest; a file already the same (size and time) is left. Returns the MB there."""
    dest.mkdir(parents=True, exist_ok=True)
    for n in ("SDL3.dll", "port.exe"):
        s, d = (cache / n).stat(), dest / n
        if not d.is_file() or (d.stat().st_size, int(d.stat().st_mtime)) != (s.st_size, int(s.st_mtime)):
            shutil.copy2(cache / n, d)
    return round(sum(f.stat().st_size for f in dest.iterdir() if f.is_file()) / 2**20, 1)


def check(ctx, exe, console):
    """A headless run of the copy: CHECK_FRAMES frames into a scratch data folder (never the game's data\\), bounded,
    stopped by its PID. Returns (exit code, the log's exit line, game log lines, seconds); the folder is removed after."""
    data, t0 = ctx.project / S.STATE_DIR / "window_check", time.monotonic()
    shutil.rmtree(data, ignore_errors=True)
    p = subprocess.Popen([str(exe), "--headless", "--frames", str(CHECK_FRAMES), "--seconds", "20", "--game-log", "on",
                          "--data-directory", str(data), "--shell-game", ctx.name, "--shell-console", console],
                         cwd=exe.parent, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        rc = p.wait(CHECK_S)
    except subprocess.TimeoutExpired:
        subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True, timeout=60)
        rc = None
    logs = sorted((data / "logs").glob("*")) if (data / "logs").is_dir() else []
    text = "\n".join(f.read_text(encoding="utf-8", errors="replace") for f in logs if f.is_file())
    with open(S.log_path(ctx, "window"), "a", encoding="utf-8") as f:
        f.write(f"\n$ {exe} --headless --frames {CHECK_FRAMES} (check): exit {rc}\n{text[-4000:]}\n")
    shutil.rmtree(data, ignore_errors=True)
    end = next((ln.strip() for ln in text.splitlines() if ln.startswith("exit: ")), "")
    return rc, end, sum(1 for ln in text.splitlines() if "shell: " in ln), round(time.monotonic() - t0, 1)


class Window(S.Built):
    tools = ("port/tools/build_native.py", "port/shell/shell.c", "port/native/console_native.c", "tools/bounded.py",
             "tools/jobreg.py")

    def __init__(self, shape):
        self.shape = shape  # onboard_sat.Shape: the console's launcher files and its game build's folder

    def calls(self, ctx):
        return [f"tools/jobreg.py run -- tools/bounded.py {BUILD_S} -- port/tools/build_native.py --game port/shell --exe "
                ".work/shell/<kit key>.tmp/port.exe --x86 [--sdl <an installed SDL3>] (only when .work/shell/<kit key> lacks it)",
                f"copy port.exe and SDL3.dll to <project>/{SHELL_REL}; Start Game.bat starts it until the game's own build "
                "is there", f"port.exe --headless --frames {CHECK_FRAMES} into a scratch data folder: the exit line"]

    def run(self, ctx):
        import onboard_sat as SAT
        t0 = time.monotonic()
        launch = SAT.launch_of(ctx.project, self.shape)
        game = ctx.project / launch["dir"] / self.shape.exe
        if game.is_file():
            made = SAT.launcher_files(ctx.project, ctx.name, getattr(ctx, "disc", None), self.shape)
            return {"numbers": {"game build": True}, "paths": {"game build": str(game)}, "next": [],
                    "message": f"the game's own build is there ({game}): Start Game.bat starts it, no empty window needed"
                               + (f"; made {', '.join(made)}" if made else "")}
        cache, build_s = built(ctx)
        dest = ctx.project / SHELL_REL
        try:
            mb = place(cache, dest)
        except OSError as e:
            raise S.StageError(f"could not copy the empty window into {dest}: {e} (is it open? it is in use by Windows)",
                               [f"{dest} free to write"], "close the game window, then run Onboard again")
        made = SAT.launcher_files(ctx.project, ctx.name, getattr(ctx, "disc", None), self.shape)
        rc, end, lines, check_s = check(ctx, dest / "port.exe", self.shape.platform)
        nums = {"built now": build_s is not None, "build s": build_s, "check s": check_s, "check exit": rc,
                "ended by": end or "no exit line", "game log lines": lines, "MB": mb, "kit": cache.name,
                "stage s": round(time.monotonic() - t0, 1)}
        if rc != 0 or "frame limit" not in end:
            raise S.StageError(f"the empty game window did not run cleanly: exit {rc}, {end or 'no exit line'}",
                               [f"a {CHECK_FRAMES}-frame headless run of {dest / 'port.exe'}"],
                               f"read {S.log_path(ctx, 'window')}", numbers=nums)
        return {"numbers": nums, "paths": {"exe": str(dest / "port.exe"), "start": str(ctx.project / "Start Game.bat"),
                                           "cache": str(cache)},
                "message": ("built" if build_s is not None else "reused the kit's") + " empty game window; Start Game.bat "
                           f"opens it, black with the normal menu (no game yet); a {CHECK_FRAMES}-frame headless check "
                           f"ended by {end.split('(')[0].replace('exit: ', '').strip()}" + (f"; made {', '.join(made)}" if made else ""),
                "next": []}


def stage(Stage, NotApplicable, per):
    """The window stage's row in onboard_stages' table (after symbols: Onboard is --until window)."""
    import onboard_dc_boot as DCB
    import onboard_sat as SAT
    no = "{}: no launcher path for it yet (port/README.md, Not on the base yet), so no Start Game.bat to start a window"
    return Stage("window", "the empty Phangrade game window Start Game.bat opens until the game is built: the base with no "
                 "game, built once per kit version, copied in, a headless check", ("project",), f"{SHELL_REL}/", False,
                 per(Window(DCB.DREAMCAST), NotApplicable(no.format("Xbox 360")), NotApplicable(no.format("GameCube")),
                     Window(SAT.SATURN)))
