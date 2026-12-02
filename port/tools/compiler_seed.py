"""Compiler detection kept between build folders: a fresh build folder's configure includes the files CMake wrote
the last time it detected this same toolset (through CMAKE_PROJECT_INCLUDE_BEFORE), instead of detecting again (about 2 s of compiler-id
builds and ABI try_compiles for C and CXX a fresh folder).

What is kept: CMakeFiles/<cmake version>/CMakeCCompiler.cmake, CMakeCXXCompiler.cmake and
CMakeRCCompiler.cmake (the detected id, version, standard-library paths, ABI and "works" results), stored under
DecompPipeline/.work/compiler_detect/<key>. Never CompilerId*/ (build products). The key is a hash of everything the
detection reads: cmake's version and file, the generator and make program, the toolchain file, the compiler, linker,
resource-compiler and manifest-tool files (path, size, time), and the whole captured Visual Studio environment (PATH,
INCLUDE, LIB, the toolset and SDK versions, CL/LINK options) except the temp folders and processor facts. Any change
there is a different key, so it detects afresh and keeps that result too. A cached set is written once, after a configure
that succeeded and detected itself, by copying to a private folder and renaming, and is never written again.
ON BY DEFAULT (proven 2026-11-30 on a real game build: fresh configure 3.0 -> 1.5 s, exes differ only in two PE timestamps, replay 0 differing frames): DP_COMPILER_SEED=0 turns it off.

Nearest existing: build_steps.vcpkg_share keeps the vcpkg tree between build folders by the same publish-by-rename; it
holds libraries, not CMake's compiler-detection files, so its key and copy do not fit.
"""
import hashlib
import os
import pathlib
import re
import shutil
import subprocess

KEPT = ("CMakeCCompiler.cmake", "CMakeCXXCompiler.cmake", "CMakeRCCompiler.cmake")
SKIP_ENV = {"TEMP", "TMP", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "PROCESSOR_IDENTIFIER", "PROCESSOR_LEVEL",
            "PROCESSOR_REVISION"}
TOOLS = ("cl.exe", "link.exe", "rc.exe", "mt.exe", "lib.exe")


def _stat(p):
    try:
        s = pathlib.Path(p).stat()
        return f"{p}|{s.st_size}|{s.st_mtime_ns}"
    except OSError:
        return f"{p}|-"


def _which(name, env):
    path = next((v for k, v in env.items() if k.upper() == "PATH"), os.environ.get("PATH", ""))
    return shutil.which(name, path=path) or name


def cmake_version(env):
    try:
        out = subprocess.run([_which("cmake", env), "--version"], capture_output=True, text=True, timeout=60, env=env).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.search(r"version (\S+)", out)
    return m.group(1) if m else None


def key(env, ver, *extra):
    """Everything the detection depends on; extra: the configure's own words (generator, make program, toolchain file,
    flags), each a string, a file path to stat is given as 'file:<path>'."""
    h = hashlib.sha256()
    h.update(f"cmake {ver}|{_stat(_which('cmake', env))}\n".encode())
    for t in TOOLS:
        h.update((_stat(_which(t, env)) + "\n").encode())
    for k in sorted(env, key=str.upper):
        if k.upper() not in SKIP_ENV:
            h.update(f"{k.upper()}={env[k]}\n".encode())
    for e in extra:
        h.update(((_stat(e[5:]) if e.startswith("file:") else e) + "\n").encode())
    return h.hexdigest()[:20]


def seed(kit, bdir, env, *extra):
    """Returns (cmake arguments, the state: 'seeded', 'detect' or 'off', a function to call after a configure that
    succeeded). A key with a kept set: -DCMAKE_PROJECT_INCLUDE_BEFORE=<set>/preload.cmake, which includes the kept
    compiler files before project() enables the languages, so CMake takes the result instead of detecting (a seed in
    the build folder's own CMakeFiles/<version> is not read by a fresh folder: measured 2026-11-30)."""
    ver = cmake_version(env) if os.environ.get("DP_COMPILER_SEED") != "0" else None
    if not ver:
        return [], "off", lambda: None
    k = key(env, ver, *extra)
    root = kit.parent / ".work" / "compiler_detect"
    tree, made = root / k, pathlib.Path(bdir) / "CMakeFiles" / ver
    if (tree / ".complete").is_file():
        own = pathlib.Path(bdir) / "CMakeFiles" / "compiler_seed"  # a copy in the folder: a re-run never needs the store
        shutil.copytree(tree, own, dirs_exist_ok=True)
        return [f"-DCMAKE_PROJECT_INCLUDE_BEFORE={(own / 'preload.cmake').as_posix()}"], "seeded", lambda: None

    def publish():
        if tree.exists() or not all((made / n).is_file() for n in KEPT):
            return
        tmp = root / f".{k}.{os.getpid()}.tmp"
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir(parents=True)
        for n in KEPT:
            shutil.copy2(made / n, tmp / n)
        lines = [f'include("${{CMAKE_CURRENT_LIST_DIR}}/{n}")' for n in KEPT]
        (tmp / "preload.cmake").write_text("\n".join(lines) + "\n", encoding="utf-8")
        (tmp / ".complete").write_text(k, encoding="utf-8")
        try:
            tmp.rename(tree)
        except OSError:  # another build published it first
            shutil.rmtree(tmp, ignore_errors=True)
    return [], "detect", publish
