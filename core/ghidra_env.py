"""The served and fresh Ghidra JVMs' environment switches (core/ghidra.py _env through core/ghidra_server.jvm_env).

Nearest existing: core/ghidra_server.py - it held these until it reached 400 lines; they are imported back from there.
"""
SOFT = "DP_SERVE_SOFT"  # core/ghidra_soft.py: TcServe takes CANCEL and PING (core/ghidra_serve/TcSoft.java)
CTX_CAP = "DP_GHIDRA_CTX_CAP"
STEP_MEMO = "DP_ORACLE_STEP_MEMO"
TAIL_MEMO = "DP_ORACLE_TAIL_MEMO"
SMALL_MEMO = "DP_ORACLE_SMALL_MEMO"
DECODE_MEMO = "DP_ORACLE_DECODE_MEMO"
SKIP_GHIDRA_C = "DP_SKIP_GHIDRA_C"
SERVE_HOLD, SERVE_PROTO = "DP_SERVE_HOLD", "DP_SERVE_PROTO"
JVM_OPTS = "GHIDRA_HEADLESS_JAVA_OPTIONS"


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
                              ("oracle_decode_memo", DECODE_MEMO), ("skip_ghidra_c", SKIP_GHIDRA_C),
                              ("serve_hold_prepare", SERVE_HOLD), ("serve_hold_proto", SERVE_PROTO),
                              ("serve_soft_timeout", SOFT)) if cfg.get(c)}
    if cfg.get("ghidra_jvm_options") and JVM_OPTS not in env:
        on[JVM_OPTS] = str(cfg["ghidra_jvm_options"])
    return {**env, **on} if on else env


def safe_project_dir(project):
    """Path Ghidra's ProjectLocator accepts: if any path component holds a character Ghidra's NamingUtilities rejects
    (e.g. apostrophe, commas, &, accented chars), return a deterministic symlink/junction in temp pointing to it."""
    import hashlib
    import os
    import pathlib
    import re
    import subprocess
    import tempfile
    s = str(project)
    tail = s[3:] if len(s) > 2 and s[1] == ":" else s
    if not re.search(r"[^A-Za-z0-9 _.\-/\\]", tail):
        return s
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
