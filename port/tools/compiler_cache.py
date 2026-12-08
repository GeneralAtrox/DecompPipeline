"""A compiler cache for the port build (sccache, github.com/mozilla/sccache): a fresh build folder takes the objects an
earlier build of the same sources and flags made, instead of compiling them again (a fresh PenPen folder compiles about
4,800 files; Power Stone 2's one slow file alone takes about 500 s).

DP_COMPILER_CACHE: unset or auto, on when an sccache.exe is found (.work/sccache/bin here or above the kit, or
C:/dpx/DecompPipeline/sccache/bin on MAGNUS), else off; 0, off (the build as before); 1, that sccache.exe or a stop
if none; else the path of an sccache.exe. Nothing is installed system-wide and PATH is not changed: CMake runs the compiler through it
(CMAKE_C_COMPILER_LAUNCHER, CMAKE_CXX_COMPILER_LAUNCHER), and only the build's own environment gets the SCCACHE_*
variables below. A folder set up the other way is set up again (build.py's switched list).

- The cache: SCCACHE_DIR if set, else DecompPipeline/.work/sccache/cache capped at SCCACHE_CACHE_SIZE (default 5G).
- SCCACHE_BASEDIRS: the build folder, its generated folder, the game's folder, its workspace and the kit, so the same
  file compiled in another build folder (build/A_gen against build/B_gen) has the same key. The kit's compiled C uses no
  __FILE__, so no object holds the path (proven: two folders' exes are identical but for the PE time stamp).
- The key is the file after preprocessing (SCCACHE_DIRECT=false, always): every header's content, every define and
  every flag is in it, so an object is reused only when all of them are the same. sccache's other mode (direct: the
  key is the source file and the command line, checked against a list of the headers the first compile read) is wrong
  with SCCACHE_BASEDIRS: the folder names are taken out of the command line, so one game's -I<gen>/include and
  another's read the same, and the list names the first build's headers by their full path, which have
  not changed: the second game got the first game's object. Found 2026-12-02 (one Dreamcast game's ASan build took another's
  port_libm.c.obj and bu_vmu.c.obj and failed to link on _acosf and _buMakeBackupFileImage: docs/LESSONS.md); two
  generated folders of one game were open to the same.
- The built-in check (foreign, below): ninja's deps log holds the headers each object's compile read, and a cache hit
  replays them. An object whose headers lie in another build's folder (another gen or build folder) was not made from
  this build's inputs: before the build such objects are deleted, so they are compiled again; after it any that remain
  REFUSE the build (exit 1, "compiler cache: error"). It runs with the cache on or off, so a folder filled before
  2026-12-02 is put right by its next build.
- One server per build folder (SCCACHE_SERVER_PORT from the folder's path), started before the build and stopped after
  it, so two builds at once never share a server's settings and none is left running (SCCACHE_IDLE_TIMEOUT 120 s if
  build.py is killed). Its counts (hits, misses, not cacheable and why) are the build log's last line.
- Not cacheable by sccache (it compiles them as before): files built with a precompiled header (/Yc, /Yu: the readable
  library's PORT_PCH) and /Zi. /GL, /Z7, /FI, /showIncludes and the kit's other flags are cached.

Measured 2026-12-01 (MAGNUS, PenPen, clean build into a fresh folder, 12 jobs, compile seconds): without it 268; with
it and an empty cache 436 (each file preprocessed for its key, then compiled: the first build pays); with it and the
cache from another folder's build 147, 4,775 hits of 4,775 (the one /Yc PCH object not cacheable). port.exe identical to
the uncached build's but for the PE time stamp (4 bytes). Measured again 2026-12-01 (MAGNUS, a Dreamcast game with --engine, sccache 0.20.1, whole build.py run: gen is in every run):
off 162 s, cold 175 s, warm 110 s (32% less); port.exe differs from the uncached one by 2 and 4 bytes (PE time stamp).
Those were measured in direct mode; keyed on the preprocessed file a hit costs one preprocess. Measured so 2026-12-02 (MAGNUS, a Dreamcast
game with --engine, 5,124 files, whole build.py run): off 304 s, cold 409 s, a fresh folder on the warm cache 185 s
(5,124 hits of 5,124); every object's code and relocations the same as the uncached build's, port.exe 4 bytes apart.
ON BY DEFAULT where the binary is found (the cache pays from the second fresh folder of the same sources).

Nearest existing: compiler_seed.py keeps CMake's compiler detection between build folders; it caches no objects, so a
fresh folder still compiled every file. build_steps.vcpkg_share keeps libraries, not objects.
"""
import hashlib
import json
import os
import pathlib
import re

import build_steps

MARKS = ("port_files.cmake", "CMakeCache.txt")  # a gen_port.py output folder, a build folder
ON = os.environ.get("DP_COMPILER_CACHE", "auto").strip()
BIN = pathlib.Path("sccache") / "bin" / "sccache.exe"
DROPPED = re.compile(r"^sccache: error: .*$", re.M)
DIAG = re.compile(r": (fatal )?error|\bLNK\d{4}\b|CMake Error", re.I)


def client_fault(rc, out):
    """True when a build failed only because a compile's sccache client lost its server: an 'sccache: error' line and no
    compiler, linker or CMake error. On Windows a client that cannot reach the busy server starts one of its own on the
    same port and fails ('Only one usage of each socket address', os error 10048), though the code is fine: the Game
    Monitor's Dynamite Cop boot, 2026-12-07, lost 1 of 5,684 compiles that way and the build stopped."""
    return bool(rc) and bool(DROPPED.search(out)) and not DIAG.search(DROPPED.sub("", out))


def _found(kit):
    """The sccache.exe the default uses: .work/sccache/bin (or sccache.exe) in the kit's folder or any folder above it,
    or C:/dpx/DecompPipeline/sccache/bin (MAGNUS); None when there is none (then the build is as before)."""
    for d in [kit.parent, *kit.parent.parents]:
        for f in (d / ".work" / BIN, d / ".work" / "sccache" / "sccache.exe"):
            if f.is_file():
                return f
    f = pathlib.Path("C:/dpx/DecompPipeline") / BIN
    return f if f.is_file() else None


def _exe(kit):
    if ON in ("", "0"):
        return None
    if ON == "auto":
        return _found(kit)
    exe = _found(kit) or kit.parent / ".work" / BIN if ON == "1" else pathlib.Path(ON)
    if not exe.is_file():
        raise SystemExit(f"DP_COMPILER_CACHE={ON}: no sccache.exe at {exe} (github.com/mozilla/sccache releases, "
                         "x86_64-pc-windows-msvc; or DP_COMPILER_CACHE=0)")
    return exe.resolve()


def foreign(bdir, own, deps):
    """{object: header} for the objects in deps (the text of ninja -t deps) with a recorded header in another build's
    folder: going up from the header, a folder with one of MARKS comes before any folder of own (this build's gen,
    build, game and kit folders). Compiler, SDK and library headers have neither above them."""
    own = {os.path.normcase(os.path.abspath(d)) for d in own if d}
    seen, raw, bad, obj = {}, {}, {}, None

    def other(d):
        if d not in seen:
            seen[d] = False
            for q in (d, *d.parents):
                if os.path.normcase(str(q)) in own:
                    break
                if any((q / m).is_file() for m in MARKS):
                    seen[d] = True
                    break
        return seen[d]

    for ln in deps.splitlines():
        if ln[:1] not in (" ", "\t"):
            obj = ln.split(": #deps")[0] if ": #deps" in ln else None
        elif obj and obj not in bad and ln.strip():
            h = ln.strip()
            k = h[:max(h.rfind("/"), h.rfind("\\"), 0)]  # the folder as ninja wrote it
            if k not in raw:
                raw[k] = other(pathlib.Path(os.path.abspath(os.path.join(bdir, k))))
            if raw[k]:
                bad[obj] = h
    return bad


class Cache:
    """args: the configure's -D words (none when off and never on in this folder: the play build's configure as before);
    switched: the folder was set up the other way; env: the build's environment (env itself when off)."""

    def __init__(self, kit, bdir, dirs, env):
        self.exe = _exe(kit)
        self.bdir, self.own, self.refused = pathlib.Path(bdir), [*dirs, kit.parent], 0
        want = self.exe.as_posix() if self.exe else ""
        have = build_steps.cache_value(bdir, "CMAKE_C_COMPILER_LAUNCHER") or ""
        self.switched = have != want
        self.args = [f"-DCMAKE_{lang}_COMPILER_LAUNCHER={want}" for lang in ("C", "CXX")] if want or have else []
        self.env = env
        if self.exe:
            base = sorted({str(pathlib.Path(d).resolve()) for d in dirs if d}, key=len, reverse=True)
            port = 4300 + int(hashlib.sha256(str(pathlib.Path(bdir).resolve()).lower().encode()).hexdigest(), 16) % 600
            self.env = dict(env, SCCACHE_DIR=os.environ.get("SCCACHE_DIR") or str(kit.parent / ".work" / "sccache" / "cache"),
                            SCCACHE_BASEDIRS=";".join(base), SCCACHE_SERVER_PORT=str(port), SCCACHE_DIRECT="false",
                            SCCACHE_IDLE_TIMEOUT=os.environ.get("SCCACHE_IDLE_TIMEOUT", "120"),
                            SCCACHE_CACHE_SIZE=os.environ.get("SCCACHE_CACHE_SIZE", "5G"))

    def _foreign(self, run):
        """This folder's objects made from another build's headers (foreign); {} before its first build."""
        ninja = build_steps.cache_value(self.bdir, "CMAKE_MAKE_PROGRAM")
        if not ninja or not (self.bdir / ".ninja_deps").is_file() or not (self.bdir / "build.ninja").is_file():
            return {}
        rc, out = run([ninja, "-C", str(self.bdir), "-t", "deps"], 300, env=self.env)
        if rc:
            raise SystemExit(f"compiler cache: error: ninja -t deps failed ({rc}) in {self.bdir}: {out[-300:]}")
        return foreign(self.bdir, self.own, out)

    def start(self, run):
        bad = self._foreign(run)
        for obj in bad:
            (self.bdir / obj).unlink(missing_ok=True)
        if bad:
            obj, h = next(iter(bad.items()))
            print(f"compiler cache: {len(bad)} object(s) here were made from another build's headers ({obj}: {h}); "
                  "compiling them again", flush=True)
        if self.exe:
            run([str(self.exe), "--stop-server"], 60, env=self.env)  # a server left by a killed build: this build's settings
            rc, out = run([str(self.exe), "--start-server"], 120, env=self.env)
            if rc:
                raise SystemExit(f"sccache --start-server failed ({rc}): {out[-500:]}")

    def again(self, go):
        """go() is the build (rc, out); built once more when only the cache's client failed (client_fault): Ninja
        compiles again just the objects that failed."""
        rc, out = go()
        if self.exe and client_fault(rc, out):
            print("compiler cache: a compile failed only in sccache's client (no compiler error); building again once",
                  flush=True)
            rc, more = go()
            out += "\ncompiler cache: built again once (sccache client fault)\n" + more
        return rc, out

    def stop(self, run):
        """Stops this folder's server; returns its counts as one line for the build log ('' when off), and the refusal
        (self.refused 1) when an object here is still one made from another build's headers."""
        bad = self._foreign(run)
        self.refused = 1 if bad else 0
        no = "".join(f"\ncompiler cache: error: {obj} was made from another build's header {h}"
                     for obj, h in list(bad.items())[:20])
        if bad:
            no += (f"\ncompiler cache: error: REFUSED, {len(bad)} object(s) in {self.bdir} are not from this build's "
                   "inputs; build again (they are deleted first), or DP_COMPILER_CACHE=0\n")
            print(no, flush=True)
        if not self.exe:
            return no
        rc, out = run([str(self.exe), "--show-stats", "--stats-format=json"], 60, env=self.env)
        run([str(self.exe), "--stop-server"], 60, env=self.env)
        try:
            s = json.loads(out[out.index("{"):])["stats"]
        except (ValueError, KeyError):
            return f"\ncompiler cache: no counts (sccache --show-stats exit {rc})\n" + no
        hits = sum(s.get("cache_hits", {}).get("counts", {}).values())
        miss = sum(s.get("cache_misses", {}).get("counts", {}).values())
        why = s.get("not_cached", {})
        line = (f"compiler cache: {hits} hits, {miss} misses, {s.get('non_cacheable_compilations', 0)} not cacheable"
                f" {json.dumps(why)}, {s.get('compile_fails', 0)} failed compiles")
        print(line, flush=True)
        return "\n" + line + "\n" + no
