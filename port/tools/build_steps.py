"""Step seconds of one port/tools/build.py run: every child command build.py starts (the generator, the Visual Studio
environment, CMake's configure and build, the packs, the run, symbolize.py) is timed with its exit code. When build.py
ends, by SystemExit too, it prints one line (not under --progress, the launcher's view)

    steps: gen 29.3 s, build 0.2 s (1 command), run 20.2 s; total 51.0 s

and appends one row to build/<dir>.steps.jsonl: the time, build.py's arguments, its exit, the total, the steps
[name, seconds, exit] and the number of commands Ninja ran (the build's "[n/N]" lines). The Dreamcast boot stage reads the
last row into its verdict (tools/AutoOnboard/onboard_dc_boot.py, "gen s", "compile s", "run s").

Nearest existing: tools/jobreg.py records a whole job's seconds, not its steps; the boot-build review's tb.py (a wrapper
in .work, not kit code) did this from outside. build.py itself recorded no seconds.

vcpkg_share: a fresh build folder's configure reuses one vcpkg installed tree (DecompPipeline/.work/vcpkg_installed/<key>)
instead of a manifest install of its own (5-6 s and 36 MB a folder, laptop2 2026-11-29).
"""
import hashlib
import json
import os
import pathlib
import shutil
import re
import sys
import time

STEPS = []
WHERE = {}  # file: the steps.jsonl; quiet: --progress
NAMES = {"gen_port": "gen", "gen_inputs": "gen", "gen_overlays": "overlays", "symbolize": "symbolize"}
NINJA_LINE = re.compile(r"^\[\d+/\d+\] ", re.M)


def name_of(cmd):
    cmd = [str(c) for c in cmd]
    if pathlib.Path(cmd[0]).stem.lower() == "cmake":
        return "build" if "--build" in cmd else "configure"
    if any(".bat" in c.lower() for c in cmd):
        return "vcvars"
    script = next((pathlib.Path(c).stem for c in cmd[1:] if c.endswith(".py")), None)
    if script:
        return NAMES.get(script, script)
    if "--pack-mips" in cmd:
        return "pack-mips"
    stem = pathlib.Path(cmd[0]).stem
    return "run" if stem.lower() == "port" else stem


def timed(f):
    """f (build.run or build.run_live: (exit, output) = f(cmd, ...)), with each call's name, seconds and exit noted."""
    def g(cmd, *a, **k):
        t = time.monotonic()
        r = f(cmd, *a, **k)
        step = [name_of(cmd), round(time.monotonic() - t, 2), r[0]]
        if step[0] == "build":
            step.append(len(NINJA_LINE.findall(r[1] or "")))
        STEPS.append(step)
        return r
    g.__wrapped__ = f
    return g


def where(path, quiet):
    WHERE.update(file=pathlib.Path(path), quiet=quiet)


def line(total):
    parts = []
    for s in STEPS:
        text = f"{s[0]} {s[1]:.1f} s"
        if len(s) > 3:
            text += f" ({s[3]} command{'s' * (s[3] != 1)})"
        parts.append(text + (f" exit {s[2]}" if s[2] else ""))
    return f"steps: {', '.join(parts) or 'none'}; total {total:.1f} s"


def finish(code, t0):
    total = round(time.monotonic() - t0, 2)
    if not WHERE.get("file"):  # stopped before main knew its build folder (an argument error)
        return
    if not WHERE.get("quiet"):
        print(line(total), flush=True)
    row = {"time": time.strftime("%Y-%m-%dT%H:%M:%S"), "args": sys.argv[1:], "exit": code, "total_s": total,
           "steps": STEPS, "ninja_commands": sum(s[3] for s in STEPS if len(s) > 3)}
    try:
        with open(WHERE["file"], "a", encoding="utf-8") as h:
            h.write(json.dumps(row) + "\n")
    except OSError as e:  # the record never fails a build
        print(f"steps: not recorded in {WHERE['file']}: {e}", file=sys.stderr)


def around(main):
    """main, with the step line and row written when it returns or stops (SystemExit included)."""
    def g():
        t0, code = time.monotonic(), 1
        try:
            r = main()
            code = 0
            return r
        except SystemExit as e:
            code = e.code if isinstance(e.code, int) else (1 if e.code else 0)
            raise
        finally:
            finish(code, t0)
    return g


def last_row(path):
    """The last row of a steps.jsonl, or None."""
    try:
        lines = pathlib.Path(path).read_text(encoding="utf-8").splitlines()
        return json.loads(lines[-1]) if lines else None
    except (OSError, ValueError):
        return None


def slow_objects(ninja_log, over_ms=30000):
    """The translated sources (txc's objects) whose last compile in .ninja_log took over 30 s, slowest first: the file
    CMakeLists.txt's PORT_TX_SLOW_FIRST reads (build.py --tx-slow-first)."""
    last = {}
    if ninja_log.is_file():
        for ln in ninja_log.read_text(encoding="utf-8", errors="replace").splitlines():
            f = ln.split("\t")
            if len(f) == 5 and "txc.dir" in f[3] and f[3].endswith(".obj"):
                last[f[3]] = int(f[1]) - int(f[0])  # the log is appended: the latest row per object wins
    slow = sorted(((ms, o) for o, ms in last.items() if ms > over_ms), reverse=True)
    return [pathlib.PurePosixPath(o.replace("\\", "/")).name[:-4] for _, o in slow]


def write_slow(ninja_log, out):
    """The list slow_objects gives, written to out when it has a name and differs (a log with none keeps the list)."""
    names = slow_objects(ninja_log)
    text = "".join(n + "\n" for n in names)
    if names and (not out.is_file() or out.read_text(encoding="utf-8") != text):
        out.write_text(text, encoding="utf-8")


def order_check(ninja_file, listed):
    """--tx-slow-first, after configure: the listed objects that are txc sources must be txc's first compile statements
    in build.ninja, in list order (Ninja takes ties in file order). Says once when not, and the build carries on."""
    if not listed.is_file() or not ninja_file.is_file():
        return None
    want = [n for n in listed.read_text(encoding="utf-8").split() if n]
    got = []
    for ln in ninja_file.read_text(encoding="utf-8", errors="replace").splitlines():
        if ln.startswith("build ") and "txc.dir" in ln and ".obj:" in ln and "C_COMPILER" in ln:
            got.append(pathlib.PurePosixPath(ln[6:ln.index(".obj:")].replace("\\", "/").replace("$:", ":")).name)
    want = [n for n in want if n in got]
    ok = got[:len(want)] == want
    if not ok:
        print(f"tx-slow-first: build.ninja does not start txc with the {len(want)} listed objects ({listed}); first "
              f"there: {got[:3]}; building unordered", flush=True)
    else:
        print(f"tx-slow-first: build.ninja starts txc with the {len(want)} listed objects", flush=True)
    return ok


def vcpkg_key(kit, vcpkg, triplet, env):
    """What decides the installed tree: the manifest (vcpkg.json with its builtin-baseline, vcpkg-configuration.json),
    the triplet, the vcpkg checkout (git HEAD, vcpkg.exe size and time) and the MSVC toolset."""
    h = hashlib.sha256()
    for f in (kit / "vcpkg.json", kit / "vcpkg-configuration.json"):
        h.update(f.read_bytes() if f.is_file() else b"-")
    git, head = vcpkg / ".git", ""
    if (git / "HEAD").is_file():
        head = (git / "HEAD").read_text(encoding="utf-8").strip()
        ref = head[5:] if head.startswith("ref: ") else None
        if ref and (git / ref).is_file():
            head = (git / ref).read_text(encoding="utf-8").strip()
        elif ref and (git / "packed-refs").is_file():
            head += (git / "packed-refs").read_text(encoding="utf-8")
    exe = vcpkg / "vcpkg.exe"
    st = exe.stat() if exe.is_file() else None
    tools = next((v for k, v in env.items() if k.upper() == "VCTOOLSVERSION"), "")
    h.update(f"{triplet}|{head}|{st and (st.st_size, st.st_mtime_ns)}|{tools}".encode())
    return f"{triplet}-{h.hexdigest()[:16]}"


def vcpkg_share(kit, vcpkg, triplet, bdir, env, on, quiet):
    """DP_VCPKG_SHARE (default on; --no-vcpkg-share or DP_VCPKG_SHARE=0 is the manifest install per folder, as before).
    Returns (cmake arguments, a function to call after a configure that succeeded). A complete tree for this key: the
    configure skips vcpkg's install and reads it. None yet: the folder installs as before, then publishes its tree,
    copied to a folder of its own with the key file inside and renamed into place, so another build never sees half a
    tree; of two builds publishing at once one rename wins and the other's copy is removed. A published tree is never
    written again. A folder set up on a tree that is not this key's (vcpkg.json, vcpkg or the toolset changed, or the
    switch turned off) loses its CMake cache and is set up again."""
    root = kit.parent / ".work" / "vcpkg_installed"
    key = vcpkg_key(kit, vcpkg, triplet, env) if on else None
    tree = root / key if key else None
    cache = bdir / "CMakeCache.txt"
    if cache.is_file():
        m = re.search(r"^VCPKG_INSTALLED_DIR:\w+=(.*)$", cache.read_text(encoding="utf-8", errors="replace"), re.M)
        used = pathlib.Path(m.group(1)).resolve() if m else None
        if used and used.parent == root.resolve() and (not tree or used != tree.resolve()):
            cache.unlink()
            shutil.rmtree(bdir / "CMakeFiles", ignore_errors=True)
    quiet = quiet or cache.is_file()  # the lines below only for a folder about to be set up
    if not on:
        return [], lambda: None
    marker = tree / ".vcpkg_key"
    if marker.is_file() and marker.read_text(encoding="utf-8").strip() == key:  # the built-in check: the key matches
        if not quiet:
            print(f"vcpkg: shared installed tree {tree} (key matches; no manifest install)")
        return ["-DVCPKG_MANIFEST_INSTALL=OFF", f"-DVCPKG_INSTALLED_DIR={tree.as_posix()}"], lambda: None
    if not quiet:
        print(f"vcpkg: no complete shared tree for {key}: manifest install into the build folder, then shared")

    def publish():
        src = bdir / "vcpkg_installed"
        if tree.exists() or not (src / triplet).is_dir():
            return
        tmp = root / f".{key}.{os.getpid()}.tmp"
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.copytree(src, tmp)
        (tmp / ".vcpkg_key").write_text(key, encoding="utf-8")
        try:
            tmp.rename(tree)
        except OSError:  # another build published it first
            shutil.rmtree(tmp, ignore_errors=True)
    return [], publish


def cache_value(bdir, name):
    """A variable's value in bdir's CMakeCache.txt, or None (no cache, or not set there)."""
    cache = pathlib.Path(bdir) / "CMakeCache.txt"
    if not cache.is_file():
        return None
    m = re.search(rf"^{re.escape(name)}:\w+=(.*)$", cache.read_text(encoding="utf-8", errors="replace"), re.M)
    return m.group(1) if m else None


def cached_on(bdir, name):
    """Whether this build folder was set up with option name on (PORT_GAME_O2: the launcher's folder outlives a game.json
    change; PORT_ASAN: --asan given to a folder set up without it, or the other way)."""
    return cache_value(bdir, name) == "ON"



def dreamcast_frontend(bdir, assets):
    """CMake options for the optional native Dreamcast menu and whether this build needs reconfiguration."""
    changed = cached_on(bdir, "PORT_DREAMCAST_FRONTEND") != bool(assets)
    args = [f"-DPORT_DREAMCAST_FRONTEND={'ON' if assets else 'OFF'}"]
    if assets:
        for key, folder in (("DC_MENU_ASSETS", "menu"), ("DC_STARTUP_ASSETS", "startup")):
            path = (assets / folder).resolve().as_posix()
            args.append(f"-D{key}:PATH={path}")
            changed |= cache_value(bdir, key) != path
    return args, changed
