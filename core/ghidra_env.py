"""The served and fresh Ghidra JVMs' environment switches (core/ghidra.py _env through core/ghidra_server.jvm_env).

Nearest existing: core/ghidra_server.py - it held these until it reached 400 lines; they are imported back from there.
"""
import os
import re
import shutil
import sys
import tempfile
SOFT = "DP_SERVE_SOFT"  # core/ghidra_soft.py: TcServe takes CANCEL and PING (core/ghidra_serve/TcSoft.java)
CTX_CAP = "DP_GHIDRA_CTX_CAP"
STEP_MEMO = "DP_ORACLE_STEP_MEMO"
TAIL_MEMO = "DP_ORACLE_TAIL_MEMO"
SMALL_MEMO = "DP_ORACLE_SMALL_MEMO"
DECODE_MEMO = "DP_ORACLE_DECODE_MEMO"
CE_WINDOW = "DP_CE_USER_WINDOW"
SKIP_GHIDRA_C = "DP_SKIP_GHIDRA_C"
SERVE_HOLD, SERVE_PROTO = "DP_SERVE_HOLD", "DP_SERVE_PROTO"
JVM_OPTS = "GHIDRA_HEADLESS_JAVA_OPTIONS"


HEAP, GHIDRA_HEAP_MB = "GHIDRA_HEADLESS_MAXMEM", 2048  # Ghidra's own default heap (support/analyzeHeadless: MAXMEM_DEFAULT=2G)
RETRY_HEAP_MB = 2048  # a prepare that ran out of heap is tried once alone at this heap (tools/prepare_halt.heap_retry)


class HeapError(RuntimeError):
    """A Ghidra worker ran out of Java heap at mb (-Xmx): that function's prepare is tried once alone at RETRY_HEAP_MB and the pass
    carries on (tools/prepare_halt.heap_retry). PenPen, 2026-12-05: when this stopped the whole pass, 672 functions were never prepared."""

    def __init__(self, msg, mb=0):
        super().__init__(msg)
        self.mb = mb


def heap_mb(cfg, env=None):
    """The Java heap (-Xmx, MB) a Ghidra started under cfg gets: the caller's own GHIDRA_HEADLESS_MAXMEM, else config
    "ghidra_heap_mb" (per target, target.json; core/admit reserves each worker at it), else Ghidra's default."""
    m = re.fullmatch(r"(\d+)([mMgG])", (os.environ if env is None else env).get(HEAP) or "")
    if m:
        return int(m.group(1)) * (1024 if m.group(2) in "gG" else 1)
    return int(cfg.get("ghidra_heap_mb") or 0) or GHIDRA_HEAP_MB


def heap_check(text, cfg):
    """Built-in check on a Ghidra's output: an OutOfMemoryError stops the run, naming the heap setting."""
    if "java.lang.OutOfMemoryError" in text:
        raise HeapError("a Ghidra worker ran out of Java heap at -Xmx%dM (config \"ghidra_heap_mb\", per target in "
                        "target.json; core/ghidra_env.heap_mb)" % heap_mb(cfg), heap_mb(cfg))


def jvm_env(cfg, env):
    """The Ghidra JVMs' environment (ghidra._env). Config "ghidra_ctx_cap" true sets DP_GHIDRA_CTX_CAP=1; set by hand
    in the caller's environment it passes through as is. With it, the oracle scripts' TcCtxCap puts one inert entry
    at the top of the code space into each emulator's disassembler context map, so the decode on every step no longer
    builds and catches an AddressOverflowException (SH-1/2/4: no context register). The config key moves every stamp
    (target.json stamp_scopes "ghidra_ctx_cap"); the variable alone is the trial hook and moves none. Off: env as is.
    Config "oracle_step_memo" sets DP_ORACLE_STEP_MEMO=1 the same way (scope "oracle_step_memo"): the oracle scripts'
    TcMemo keeps each step's lookups (stepInstructions, written, halts, hex) instead of asking them again. Config
    "oracle_tail_memo" sets DP_ORACLE_TAIL_MEMO=1 (scope "oracle_tail_memo"): TcMemo keeps TcTail.extent per entry.
    Config "oracle_small_memo" sets DP_ORACLE_SMALL_MEMO=1 (scope "oracle_small_memo"): small per-step costs kept
    (TcKeep: register names, compiled patterns, TcFpu's per-step lists; TcTrack's argument lists; TcCount's parses).
    Config "oracle_decode_memo" sets DP_ORACLE_DECODE_MEMO=1 (scope "oracle_decode_memo"): TcDecode keeps each code
    address's decoded block and p-code with its bytes, so the emulator no longer decodes the pc's instruction again on
    every step of every run (guarded on each block's first hit; core/ghidra_shared/decode/TcDecode.java).
    Project "ce_user_window" (a Windows CE EXE at its image base, targets/dreamcast_sh4/tools/wince_pe.py) sets
    DP_CE_USER_WINDOW=1: TcBase.fold maps 0x00010000..0x00ffffff onto RAM and TcPrepare writes vectors.txt line w (scope
    "ce_user_window": no byte of any other workspace's harness changes).
    Config "serve_hold_prepare" sets DP_SERVE_HOLD=1: TcServe holds TcPrepare's class instead of asking Ghidra for it
    twice per request (each ask has Ghidra re-check every script file's date; core/ghidra_serve/TcHold.java). Same
    class, same bytes: in no stamp. config.json: on (2026-11-29, laptop2, 8 slots, 60 functions: harnesses 58 of 58
    equal, runs and steps equal, sampled script load 29.5 s to 0.9 s; an edited script reloads within 2.5 s).
    Config "serve_hold_proto" sets DP_SERVE_PROTO=1: Ghidra's prototypes kept JVM-wide (TcProto.java); in no stamp.
    Config "serve_soft_timeout" sets DP_SERVE_SOFT=1: a timed-out served request is cancelled, not its JVM killed,
    when the JVM then answers (core/ghidra_soft.py); in no stamp. config.json: on (default on by the coordinator's
    decision 2026-11-29 — the one differing refusal in the proof (8c0f0930) was a function at the 60 s limit that
    finished at 57.6 s on a kept warm JVM and prepares fine in production; no output byte differed). false: off.
    Config "ghidra_jvm_options" (a string, null: none) goes to GHIDRA_HEADLESS_JAVA_OPTIONS, which analyzeHeadless puts
    after its own -XX flags, unless the caller's environment sets that variable already. config.json: -XX:+UseParallelGC
    (2026-11-29, laptop2, 8 slots, 60 functions: script time 1,095 s mean of 3 against 1,164 s for G1, every run below
    every G1 run; harnesses 58 of 58 equal); it changes no harness byte, so it is in no stamp."""
    on = {k: "1" for c, k in (("ghidra_ctx_cap", CTX_CAP), ("oracle_step_memo", STEP_MEMO),
                              ("oracle_tail_memo", TAIL_MEMO), ("oracle_small_memo", SMALL_MEMO),
                              ("oracle_decode_memo", DECODE_MEMO), ("ce_user_window", CE_WINDOW),
                              ("skip_ghidra_c", SKIP_GHIDRA_C),
                              ("serve_hold_prepare", SERVE_HOLD), ("serve_hold_proto", SERVE_PROTO),
                              ("serve_soft_timeout", SOFT)) if cfg.get(c)}
    if cfg.get("ghidra_jvm_options") and JVM_OPTS not in env:
        on[JVM_OPTS] = str(cfg["ghidra_jvm_options"])
    if cfg.get("ghidra_heap_mb") and HEAP not in env:  # a fixed heap, so a worker's size is known (core/admit)
        on[HEAP] = "%dM" % int(cfg["ghidra_heap_mb"])
    return {**env, **on} if on else env


TEMP_PROP = "application.tempdir"  # Ghidra's own temp folder setting (utility.application.ApplicationUtilities.PROPERTY_TEMP_DIR)


SETTINGS_OFF = "DP_GHIDRA_SHARED_SETTINGS"  # "1": Linux JVMs share the one settings folder again (join4's behaviour)
OWN_LOGS = ("application.log", "script.log")  # each JVM writes its own; nothing in the kit reads them


def tmp_env(env, cfg=None):
    """(env, folder): on Linux each Ghidra JVM gets a temp folder of its own (-Dapplication.tempdir, in GHIDRA_HEADLESS_JAVA_OPTIONS),
    removed by drop_tmp once it has exited; on Windows (env, None), as before. Every Ghidra start makes its user temp folder
    (/tmp/<user>-ghidra) owner-only with FileUtilities.setOwnerOnlyPermissions, which first takes write (and read) away from everyone,
    the owner too, then gives the owner's back: a JVM making a temp file there in between gets "Permission denied". On the Linux server,
    2026-12-06, four games' JVMs started several times a second (each served 1 to 2 requests); Crazy Taxi slot 15's start died in its
    temporary data type database (DataTypeManagerDB: RuntimeIOException: IOException: Permission denied) and the pass stopped. Windows
    ignores those calls on a folder. In no stamp: where Ghidra keeps its scratch files changes nothing it makes.
    With cfg (its ghidra_home), on Linux the JVM also gets a user settings folder of its own (own_settings)."""
    if os.name == "nt":
        return env, None
    d = tempfile.mkdtemp(prefix="dp-ghidra-")
    if any(c.isspace() for c in d):  # launch.sh splits the options at spaces
        shutil.rmtree(d, ignore_errors=True)
        d = tempfile.mkdtemp(prefix="dp-ghidra-", dir="/tmp")
    env = {**env, JVM_OPTS: (env.get(JVM_OPTS, "") + " -D%s=%s" % (TEMP_PROP, d)).strip()}
    xdg = own_settings(d, (cfg or {}).get("ghidra_home")) if env.get(SETTINGS_OFF) != "1" else None
    return ({**env, "XDG_CONFIG_HOME": xdg} if xdg else env), d


def own_settings(d, ghidra_home):
    """Linux: an XDG_CONFIG_HOME of one JVM's own, under its temp folder d, or None (shared folder as before). Every Ghidra start
    wipes its OSGi framework cache (<settings>/osgi/felixcache, Felix's storage clean on first init) and makes the settings folder
    owner-only (setOwnerOnlyPermissions takes access away, then gives the owner's back). With one shared settings folder, a JVM
    starting while others load their scripts pulls the cache from under them: Linux server, 2026-12-06, two prepare workers
    "failed to load the prepare script" (Ghidra 12.1.2's BundleHost and ApplicationUtilities). Here <d>/cfg/ghidra/<layout> links
    every entry of the shared settings folder but osgi and the logs (Ghidra names the folder <user>-ghidra when
    XDG_CONFIG_HOME is set: ApplicationUtilities), and its osgi links only compiled-bundles: the compiled script
    bundles stay shared (built once, core/ghidra_bundle.first_build), the framework cache and the folder Ghidra locks down are the
    JVM's own, removed with d (rmtree unlinks the links, never what they point at). In no stamp: nothing Ghidra makes changes."""
    import pwd
    from . import ghidra_bundle
    try:
        shared = ghidra_bundle.settings_dir(ghidra_home) if ghidra_home else None
        if shared is None:
            return None
        bundles = shared / "osgi" / "compiled-bundles"
        bundles.mkdir(parents=True, exist_ok=True)
        top = os.path.join(d, "cfg")
        # Ghidra under XDG_CONFIG_HOME takes <XDG>/ghidra, or <XDG>/<user>-ghidra when the folder is under the temp folder (seen on
        # the server: /tmp gave the second, a game's own temp folder the first): the same links in both
        for name in ("ghidra", "%s-ghidra" % pwd.getpwuid(os.getuid()).pw_name):
            mine = os.path.join(top, name, shared.name)
            os.makedirs(os.path.join(mine, "osgi"))
            os.symlink(bundles, os.path.join(mine, "osgi", "compiled-bundles"))
            for e in os.scandir(shared):
                if e.name != "osgi" and not e.name.startswith(OWN_LOGS):
                    os.symlink(e.path, os.path.join(mine, e.name))
        return top if not any(c.isspace() for c in top) else None
    except OSError as e:
        print("ghidra_env: no settings folder of its own for this Ghidra (%s); it shares the user's" % e, file=sys.stderr, flush=True)
        return None


def drop_tmp(d):
    if d:
        shutil.rmtree(d, ignore_errors=True)


def safe_project_dir(project):
    """Path Ghidra's ProjectLocator accepts: if any path component holds a character Ghidra's NamingUtilities rejects
    (e.g. apostrophe in "Spawn In the Demon's Hand", commas, &, accented chars), return a deterministic symlink/junction
    in temp pointing to it."""
    import re
    s = str(project)
    tail = s[3:] if len(s) > 2 and s[1] == ":" else s
    if not re.search(r"[^A-Za-z0-9 _.\-/\\]", tail):
        return s
    import hashlib
    import pathlib
    import subprocess
    p = pathlib.Path(s).resolve()
    p.mkdir(parents=True, exist_ok=True)
    link = pathlib.Path(tempfile.gettempdir()) / ("dp-gproj-" + hashlib.sha1(str(p).encode("utf-8")).hexdigest()[:12])
    if link.exists() or link.is_symlink():
        return str(link)
    try:
        if os.name == "nt":
            subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(p)], capture_output=True, check=True)
        else:
            os.symlink(str(p), str(link))
        return str(link)
    except OSError:
        return s
