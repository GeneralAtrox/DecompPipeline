"""Locations, config and small shared helpers.

Two roots: TOOL is this reusable pipeline (code, UI, per-CPU targets); ROOT is one game's workspace (a folder
with project.json, chosen by decomp.py --project or $DECOMP_PROJECT), which holds every input and result.
"""
import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import threading
import time

from . import filelock, fsca, kill_limit
from . import scope as scope_mod
from . import toolcfg

TOOL =pathlib.Path(__file__).resolve().parents[1]  # DecompPipeline/
TOOLS = TOOL / "tools"
UI = TOOL / "ui"
TARGETS = TOOL / "targets"


def _project():
    for c in (os.environ.get("DECOMP_PROJECT"), os.getcwd()):
        if c and (pathlib.Path(c) / "project.json").exists():
            return pathlib.Path(c).resolve()
    raise RuntimeError("no project: pass --project <folder with project.json>, or set DECOMP_PROJECT")


ROOT = _project()  # the game workspace
os.environ["DECOMP_PROJECT"] = str(ROOT)  # inherited by every child process (agents' check.py, wtool.py, fakes)
PROJECT = json.loads((ROOT / "project.json").read_text(encoding="utf-8"))
TARGET = TARGETS / PROJECT["target"]  # the CPU/platform: locked oracle scripts, Ghidra language, C runtime
TARGET_SCRIPTS = TARGET / "ghidra_scripts"
SHARED_SCRIPTS = TOOL / "core" / "ghidra_shared"  # oracle scripts several targets use (target.json "shared_scripts")
RUNTIME = TARGET / "runtime"

STATE = ROOT / "state"
# Ghidra refuses project paths with some characters (e.g. an apostrophe): "ghidra_dir" moves both elsewhere.
_GHIDRA_OK = re.compile(r"[A-Za-z0-9 _~-][A-Za-z0-9 ._~-]*")  # Ghidra 12.1.2 on MAGNUS, 2026-12-04 (tools/AutoOnboard/onboard_safename)


def _ghidra_ok(p):
    parts = pathlib.PureWindowsPath(p).parts[1:] if os.name == "nt" else pathlib.PurePosixPath(p).parts[1:]
    return all(_GHIDRA_OK.fullmatch(e) for e in parts)


def ghidra_base_for(root, cfg):
    """Base directory holding ghidra/ and ghidra_slots/ for workspace root: ghidra_dir when set; else root when Ghidra
    accepts its path; else on Windows a junction (so files stay in root), and on Linux a real non-symlink folder under
    ~/dp_ghidra_projects/ (Ghidra's ProjectLocator canonicalizes symlinks on Linux, re-exposing refused chars like ')."""
    root = pathlib.Path(root)
    if cfg.get("ghidra_dir"):
        return pathlib.Path(cfg["ghidra_dir"])
    if _ghidra_ok(root):
        return root
    if os.name == "nt":
        link = ghidra_link(root, cfg["ghidra_name"])
        assert (link / "project.json").is_file(), f"the junction {link} does not reach {root}"
        return link
    safe = "%s-%s" % (re.sub(r"[^A-Za-z0-9_-]", "_", cfg["ghidra_name"]), hashlib.sha1(str(root).encode("utf-8")).hexdigest()[:8])
    base = pathlib.Path.home() / "dp_ghidra_projects" / safe
    base.mkdir(parents=True, exist_ok=True)
    return base


def _ghidra_base():
    return ghidra_base_for(ROOT, PROJECT)


def ghidra_link(target, name):
    """target itself when Ghidra takes its path, else a junction to it (the files stay in target):
    <kit>/ghidra_links/<name>-<sha1 of target, 8>, or under %LOCALAPPDATA% when the kit's own path is refused.
    tools/regress_project also reaches a probe's Ghidra work dir under tests/.work this way."""
    target = pathlib.Path(target)
    if os.name != "nt" or _ghidra_ok(target):
        return target
    name = "%s-%s" % (re.sub(r"[^A-Za-z0-9_-]", "_", name), hashlib.sha1(str(target).lower().encode()).hexdigest()[:8])
    tops = [TOOL / "ghidra_links", pathlib.Path(os.environ.get("LOCALAPPDATA", "")) / "DecompPipeline" / "ghidra_links"]
    link = next((t / name for t in tops if _ghidra_ok(t)), None)
    assert link, f"Ghidra refuses {target} and every place for a junction to it: set project.json ghidra_dir"
    if not link.exists():
        target.mkdir(parents=True, exist_ok=True)
        link.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True, timeout=30)
    return link


_GHIDRA_BASE = _ghidra_base()
GHIDRA_PROJECT = _GHIDRA_BASE / "ghidra"
GHIDRA_NAME = PROJECT["ghidra_name"]
INPUTS = ROOT / "oracle" / "TcInputs.java"  # this game's input generator (evolved only through the watcher gate)
HINTS = ROOT / "oracle" / "hints"  # per-function input hints (written only through the watcher gate)
AGENT_NOTES = ROOT / "agent_notes"  # ADDR.md: a reviewer's note on a known fault, added to every agent's TASK.md
SCRIPTS = STATE / "ghidra_scripts"  # what Ghidra compiles: the target's scripts plus INPUTS (sync_scripts)
GHIDRA_SLOTS = _GHIDRA_BASE / "ghidra_slots"  # read-only copies of the project for parallel preparation
PACKETS = ROOT / "packets"
HARNESS = ROOT / "harness"
WORK = ROOT / "work"
MATCHED = ROOT / "matched"
RUNS = ROOT / "runs"
SANDBOX = ROOT / "sandbox"
BUILD = ROOT / "build"
REFERENCE = ROOT / "reference"
IMPORTS = ROOT / "import"  # relocated C from an earlier project (xproject.py), judged before any agent run

CATALOG = STATE / "catalog.json"
CODE_RANGES = STATE / "code_ranges.txt"
FUNCTION_BODIES = STATE / "function_bodies.txt"  # "entry lo hi" per body range (TcCatalog; tools/completeness.py)
FSCA_TABLE = STATE / "fsca" / f"{fsca.FILE_SHA256[:16]}.bin"  # content-named, written once: fsca_table()
LEDGER = STATE / "ledger.json"
MARKS = STATE / "ghidra_marks.tsv"
MSVC_ENV = STATE / "msvc_env.json"

def game_ranges(cfg):
    """[(lo, hi)] of the game's code: "game_ranges" ([["8c558000", "8c5f9dd0"], ...], for a combined image of
    overlays), else the main binary from its load address to "game_end". The functions to decompile are scope():
    these ranges plus project.json "extra_functions". One definition: core/scope."""
    return scope_mod.game_ranges(cfg)


def scope():
    """The project's decompile scope (core/scope.Scope): `addr in scope()`, .in_ranges(addr), .extras."""
    return scope_mod.Scope(PROJECT, ROOT)


def config():
    """Tool defaults (config.json, with this machine's config.local.json over it: core/toolcfg), then the target's
    facts (target.json), then the project's own settings."""
    cfg = toolcfg.load(TOOL)
    cfg.update(json.loads((TARGET / "target.json").read_text(encoding="utf-8")))
    cfg.update(PROJECT)
    cfg["binary_path"] = (ROOT / cfg["binary"]).resolve()
    return cfg

def show(p):
    """A path for logs and briefs: relative to the folder holding the workspace (decomp/work/...), else absolute."""
    p = pathlib.Path(p)
    try:
        return p.resolve().relative_to(ROOT.parent).as_posix()
    except ValueError:
        return p.as_posix()

def copy_if_changed(src, dst):
    if not dst.exists() or dst.read_bytes() != src.read_bytes():
        shutil.copyfile(src, dst)  # a fresh mtime, so Ghidra recompiles the bundle

_SYNC = threading.Lock()
UNUSED_S = 7 * 86400  # a content folder or file no checkout used for this long is removed

def content_name(parts):
    """16 hex digits naming content: sha256 over (name, bytes) pairs in name order."""
    h = hashlib.sha256()
    for name, data in sorted(parts.items()):
        h.update(f"{name} {len(data)}\n".encode() + data)
    return h.hexdigest()[:16]

def prune_unused(folder, keep):
    """Remove the content entries (16-hex names, and .tmp- leftovers) in folder that nobody used for UNUSED_S,
    except keep."""
    cut = time.time() - UNUSED_S
    for p in folder.iterdir() if folder.is_dir() else ():
        ours = p.name.startswith(".tmp-") or (len(p.stem) == 16 and all(c in "0123456789abcdef" for c in p.stem))
        if ours and p.name != keep and p.stat().st_mtime < cut:
            shutil.rmtree(p, ignore_errors=True) if p.is_dir() else p.unlink(missing_ok=True)

def target_scripts():
    """{file name: path} of the target's oracle scripts: its ghidra_scripts/*.java and the *.java of each
    SHARED_SCRIPTS folder its target.json "shared_scripts" names (one implementation of a rule that holds on more
    than one CPU: ppc/TcSingle.java for the PowerPC targets). A missing folder or a name in two places is an error."""
    out = {p.name: p for p in TARGET_SCRIPTS.glob("*.java")}
    for d in json.loads((TARGET / "target.json").read_text(encoding="utf-8")).get("shared_scripts") or []:
        if not (SHARED_SCRIPTS / d).is_dir():
            raise RuntimeError(f"target.json shared_scripts: no folder {SHARED_SCRIPTS / d}")
        for p in (SHARED_SCRIPTS / d).glob("*.java"):
            if p.name in out:
                raise RuntimeError(f"oracle script {p.name} is in both {out[p.name].parent} and {p.parent}")
            out[p.name] = p
    return out

TOUCH_S = 600  # a held content folder or file has its mtime refreshed (and its folder pruned) at most this often
_HELD = {}  # sync_scripts: the sources' stats -> (folder, last touch); write_facts: text -> (path, last touch)

def touch_held(memo, key, out):
    """out (a content folder or file) still there and refreshed within TOUCH_S: True, nothing to do. Else False:
    the caller makes it again. Refreshing every use (a utime and a prune scan per function: 2026-12-07, about 4 ms of
    each prepare's Python) is what UNUSED_S does not need; once in TOUCH_S keeps it far from the 7-day cut."""
    held = memo.get(key)
    now = time.monotonic()
    if held and held[0] == out and now - held[1] < TOUCH_S and os.path.exists(out):
        return True
    memo[key] = (out, now)
    return False

def _sources_key():
    """The stats (name, size, mtime) of every source sync_scripts copies, from directory listings (one call per
    folder, no stat per file on Windows), and target.json's, which names the shared folders."""
    tj = TARGET / "target.json"
    dirs = [TARGET_SCRIPTS] + [SHARED_SCRIPTS / d for d in _shared_dirs(tj)]
    key = [tuple(os.stat(tj))[6:9], tuple(os.stat(INPUTS))[6:9] if INPUTS.exists() else None]
    for d in dirs:
        with os.scandir(d) as it:
            key.append((str(d), tuple(sorted((e.name, e.stat().st_size, e.stat().st_mtime_ns)
                                             for e in it if e.name.endswith(".java")))))
    return tuple(key)

def _shared_dirs(tj, _memo={}):
    st = os.stat(tj)
    k = (str(tj), st.st_size, st.st_mtime_ns)
    if k not in _memo:
        _memo.clear()
        _memo[k] = json.loads(tj.read_text(encoding="utf-8")).get("shared_scripts") or []
    return _memo[k]

def sync_scripts():
    """Assemble the target's scripts (target_scripts) and this project's TcInputs.java into SCRIPTS/<content_name>/;
    returns that folder. Written once, never changed: a checkout with other scripts gets another folder, so no
    checkout rewrites the scripts another checkout's Ghidra compiles and runs (one shared folder did: any checkout's
    sync changed every other's prepares). Each use refreshes the folder's mtime (at most once in TOUCH_S); prune_unused
    drops old ones. Held per process while the sources' stats stay the same (2026-12-07: reading and hashing every
    script was 7 to 13 ms of every prepare's Python); any edit of a source makes the folder anew."""
    key = ("scripts", _sources_key())
    held = _HELD.get(key)
    if held and touch_held(_HELD, key, held[0]):
        return held[0]
    out = _sync_scripts()
    _HELD[key] = (out, time.monotonic())
    return out

def _sync_scripts():
    want = target_scripts()
    want["TcInputs.java"] = INPUTS
    data = {name: src.read_bytes() for name, src in want.items()}
    name = content_name(data)
    out = SCRIPTS / name
    with _SYNC:
        if not out.is_dir():
            tmp = SCRIPTS / f".tmp-{name}-{os.getpid()}-{threading.get_ident()}"
            shutil.rmtree(tmp, ignore_errors=True)
            tmp.mkdir(parents=True)
            for n, b in data.items():
                (tmp / n).write_bytes(b)
            try:
                os.replace(tmp, out)
            except OSError:  # another process made it meanwhile: the same content
                shutil.rmtree(tmp, ignore_errors=True)
        os.utime(out)
        prune_unused(SCRIPTS, name)
    return out

def fsca_table():
    """_fsca_table(), held per run while the file is there (core/run_consts, config "judge_run_consts")."""
    from . import run_consts
    return run_consts.held("fsca_table", str(FSCA_TABLE), _fsca_table, valid=lambda p: p.is_file())

def _fsca_table():
    """FSCA_TABLE made the current table (core/fsca.ensure) and returned. Named by its content (state/fsca/<the first
    16 hex of its SHA-256>.bin) and written once, so no checkout rewrites the table another checkout's prepares and
    judges read: one state/fsca_table.bin did (a checkout of another table format rewrote it and every other
    checkout's readers refused it). An older checkout's state/fsca_table.bin is left as it is. Each use refreshes
    the mtime; prune_unused drops tables of other contents nobody used for UNUSED_S."""
    fsca.ensure(FSCA_TABLE)
    try:
        os.utime(FSCA_TABLE)
    except OSError:
        pass  # a reader holds it: the next use refreshes it
    prune_unused(FSCA_TABLE.parent, FSCA_TABLE.name)
    return FSCA_TABLE

LIST_RESET_RC = 5  # a runner's exit code when its reset check failed (targets/*/runtime/tc_reset.h TCRT_RESET_RC)

def runner_env(cfg, env=None):
    """A judge runner's environment: config "judge_list_reset" (default off) sets DP_JUDGE_LIST_RESET=1, the reset by
    list (targets/*/runtime/tc_reset.h). The key moves the judge stamp; the variable set by hand is the trial hook and
    moves none. Off: env as it is (None: the caller's environment)."""
    return dict(os.environ if env is None else env, DP_JUDGE_LIST_RESET="1") if cfg.get("judge_list_reset") else env

def judge_crt():
    """DP_JUDGE_CRT_DLL (on by default; "0" turns it off): the judge's runner and its runtime objects build with the DLL C runtime
    (/MD), so each runner's link takes no static CRT: 135 to 107 ms a build, runner output byte for byte the same (MAGNUS,
    Toy Commander, 2026-12-01). check._flags, runtime_objs (its own sources) and the /Od rebuild add it. Off: ()."""
    return () if os.environ.get("DP_JUDGE_CRT_DLL") == "0" else ("/MD",)

def norm_addr(addr):
    a = addr.lower().removeprefix("0x")
    int(a, 16)
    return a.rjust(8, "0")

def sha256_file(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()

def write_json(path, data):
    """Atomic (core/filelock.write_atomic). A read-modify-write of a file other processes also write holds
    filelock.locked(path) around the read and this write, or uses filelock.update_json."""
    filelock.write_json(path, data)

def read_json(path, default=None):
    path = pathlib.Path(path)
    if not path.exists():
        return default
    return json.loads(filelock.read_text(path))  # an open refused during another process's replace is retried

def kill_tree(proc):
    """Kill a process and all of its children."""
    if proc.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, timeout=30)
    else:
        os.killpg(os.getpgid(proc.pid), 9)
    try:  # reap it (batch 24: an unreaped killed runner raised ResourceWarning under -W error)
        proc.wait(timeout=30)
    except subprocess.TimeoutExpired:
        pass

def resolve_exe(name):
    """Full path of a command on PATH. On Windows `claude` is a .cmd shim, which CreateProcess only runs by full path."""
    found = shutil.which(name)
    if not found:
        raise RuntimeError(f"{name!r} not found on PATH (the agent program config 'agent_runner' names; set it to "
                           f"\"none\" to work from job folders)")
    return found

_FN = threading.local()  # the judge's per-function limit of the calling thread (dp_judge --fn-timeout)


def fn_limit(secs):
    """Starts the calling thread's wall limit of secs seconds (0 or None: none) for every run_bounded it makes."""
    _FN.deadline = time.monotonic() + secs if secs else None


def fn_expired():
    d = getattr(_FN, "deadline", None)
    return d is not None and time.monotonic() > d


def fn_left(timeout):
    """timeout, cut to what is left of the calling thread's function limit (unchanged when it has none)."""
    d = getattr(_FN, "deadline", None)
    return timeout if d is None else max(0.0, min(timeout, d - time.monotonic()))


def run_bounded(cmd, timeout, cwd=None, env=None, stdin_text=None, on_line=None, stop_flag=None, cpu_limit=False):
    """Run a command with a hard timeout; the whole process tree is killed when it expires. cpu_limit (one
    function's Ghidra prepare): past the timeout it runs on until its tree has also used that much quiet-machine CPU
    time, at most kill_limit.WALL_X timeouts of wall time (core/kill_limit.py).

    Returns (returncode or None when killed, combined output, reason).
    """
    if fn_expired():  # the function's own limit is spent: start nothing more for it
        return None, "", "timeout"
    timeout = fn_left(timeout)
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
    proc = subprocess.Popen(
        cmd, cwd=cwd, env=env, stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
        creationflags=flags, start_new_session=os.name != "nt")
    if stdin_text is not None:
        proc.stdin.write(stdin_text)
        proc.stdin.close()
    lines = []
    reason = None
    deadline = time.monotonic() + timeout
    lim = kill_limit.Limit(proc.pid, timeout, fresh=True) if cpu_limit else None
    def pump():
        for line in proc.stdout:
            lines.append(line)
            if on_line:
                on_line(line)

    t = threading.Thread(target=pump, daemon=True)
    t.start()
    while proc.poll() is None:
        if time.monotonic() > deadline and (lim is None or lim.spent()):
            reason = "timeout"
            kill_tree(proc)
            break
        if stop_flag is not None and stop_flag.is_set():
            reason = "stopped"
            kill_tree(proc)
            break
        try:  # the same 0.2 s checks, but back as soon as the process ends (a sleep cost 0.1 s per command)
            proc.wait(timeout=0.2)
        except subprocess.TimeoutExpired:
            pass
    t.join(timeout=10)
    if not t.is_alive():  # the pipe is drained: close it (a descendant still holding it keeps it open instead)
        proc.stdout.close()
    rc = proc.poll() if reason is None else None
    return rc, "".join(lines), reason


def agent_note(addr):
    """agent_notes/ADDR.md as a TASK.md section ("" when there is none): what a reviewer found wrong in an earlier
    version that the judge cannot see (e.g. a host local read past its end), for the raw and the readable agents."""
    f = AGENT_NOTES / f"{addr}.md"
    if not f.is_file():
        return ""
    return "\n## Reviewer's note (a fault the check cannot see; follow it)\n\n" + f.read_text(encoding="utf-8").strip() + "\n"
