"""Job registry: every heavy job (a Ghidra prepare run, a rejudge, a mutation audit, a re-check, a
wave, a regress gate) goes through one wrapper that refuses the redundant ones (CLAUDE.md "No redundant work").

Nearest existing: core/verdict_memo.py - it keys one function's judge PASS within a wave; nothing keys a whole job.
core/oplog.py records a driver's start per workspace but nothing reads it back, and core/fn_claim.py claims one
function. The registry is machine-wide and is read back before a job starts. It lives in tools/, not core/, because
core/verdict_memo.judge_stamp hashes every core/*.py: a core module would change the judge's stamp.

usage:
  py -3.12 tools/jobreg.py run   --why "WHAT IT COMPUTES" [--cross-check "WHAT IT CROSS-CHECKS"] [--changed "WHAT"]
                                 [--commit SHA] [--stamp S] [--fn-list FILE] [--input FILE ...] [--result PATH]
                                 [--timeout S] -- CMD [ARG ...]
  py -3.12 tools/jobreg.py check [the same options] -- CMD [ARG ...]     dry run: would the job run? exit 0 yes, 3 no
  py -3.12 tools/jobreg.py list  [--days N] [--all] [--json]
  py -3.12 tools/jobreg.py hook  [--mode warn|block]                     Claude Code PreToolUse hook (stdin JSON)

The key: a sha256 over labelled lines, the way core/verdict_memo keys a judge: the DP commit (plus a hash of the
uncommitted changes) or --commit/--stamp, the workspace (a local one's matched/, harness/, ledger and project.json, by
name, size and mtime), the function list (@FILE, --list FILE, --fn-list: by content), the checkout's config.local.json
(by content; it is never printed), --input files, the command and the limits. Two keys are kept:
  inputs  everything but the limits (bounded.py N, timeout N, --timeout, --time-cap, --slots, --workers, --jobs,
          --brake, --slot-wait, the wrapper's --timeout): what decides the result; a benchmark (tools/bench_*.py)
          keeps --slots, --jobs and --workers in its inputs, as the width is what it measures;
  key     inputs plus the limits.
Before a job starts, under a lock on the registry (core/filelock), the wrapper
  refuses     (exit 3) a job whose inputs are running now (an OS claim the running wrapper holds: core/filelock.claim);
  refuses     (exit 3) a job whose key failed or timed out before: the same job with the same limits;
  points      (exit 0) to a job whose inputs finished (done): its result, log and run time; nothing runs;
  allows      everything else. --cross-check "REASON" is the named exception (CLAUDE.md): it runs whatever was done or
              failed before (never beside a running one) and the reason is logged. --changed "WHAT" names an input
              the key cannot see (a build box's workspace changed, a network fault fixed): it joins the key, so the
              job is a new one, and it is logged.
A job that ends 0 is done; 124 (tools/bounded.py, GNU timeout) or the wrapper's own --timeout is timeout; ssh's 255
(the connection, not the job) and Ctrl+C are lost (never refused); anything else failed. A wrapper that died leaves a
start with no end: list shows it as lost.
A command run on a build box (`ssh HOST "..."`) is keyed here too: every heavy job starts from this laptop. Its DP
commit is asked from the remote checkout the command names (`cd /d DIR`, `Set-Location DIR`, a DIR\\tools\\X.py),
else --commit is required. The registry: config "job_registry" "dir", else DP_JOBS_DIR, else
%LOCALAPPDATA%/DecompPipeline/job_registry (jobs.jsonl, running/*.lock, logs/), shared by every clone and worktree.
Config "job_registry" ({"dir", "hook_mode", "hook_exempt"}) has its defaults here (DEFAULTS), not in config.json:
core/verdict_memo.judge_stamp hashes the whole config, so a key there would change the judge's stamp. Set it in
config.local.json.
Records are JSON lines: {"event": start | end | reuse | refuse | outside, ...} (outside: a heavy job the hook saw
start outside the wrapper); tools/scorecard.py reads them (per-day waste).

The hook (Bash and PowerShell; .claude/settings.json) finds a heavy job in a command (also inside `ssh HOST "..."`,
`powershell -Command`, `cmd /c`, `bash -c`, tools/bounded.py and timeout, and in a local .sh/.ps1/.bat script the
command runs, at most 256 KB) that does not go through `jobreg.py run`.
warn (config "job_registry" "hook_mode", the default): the command runs, the agent is told to use the wrapper. block:
it is refused, except the commands config "hook_exempt" names (the Dreamcast re-check and the Saturn driver). Any
error in the hook lets the command run: the hook never stops or slows a job.
"""
import datetime
import hashlib
import json
import os
import pathlib
import socket
import posixpath
import re
import shlex
import subprocess
import sys
import time

TOOL = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOL))
sys.path.insert(0, str(TOOL / "tools"))  # ws_fingerprint, also under py -I
from ws_fingerprint import file_digest as _file_digest, ws_fingerprint as _ws_fingerprint  # noqa: E402
from jobreg_classify import LIMIT_FLAGS, _base, _ssh_remote, classify, read_script  # noqa: E402,F401  (the command reader; classify is jobreg's API too)

DIR_ENV = "DP_JOBS_DIR"
DEFAULTS = {"dir": "", "hook_mode": "warn", "hook_exempt": [r"recheck_driver\.py", r"saturn_driver\.sh"]}
REFUSED = 3

# ------------------------------------------------------------------------------------------------------ the registry
def settings(cfg=None):
    """(job_registry config with defaults, folder)."""
    if cfg is None:
        from core import toolcfg
        cfg = toolcfg.load(TOOL)
    s = dict(DEFAULTS, **(cfg.get("job_registry") or {}))
    import tempfile
    base = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
    if os.name != "nt":  # Linux: a state folder that survives a reboot (the temp dir does not)
        base = os.environ.get("XDG_STATE_HOME") or os.path.join(os.path.expanduser("~"), ".local", "state")
    folder = pathlib.Path(s["dir"] or os.environ.get(DIR_ENV) or pathlib.Path(base) / "DecompPipeline" / "job_registry")
    return s, folder


def records(folder):
    """Every record of the registry, in order (a line cut short by a kill is skipped)."""
    out = []
    try:
        lines = (pathlib.Path(folder) / "jobs.jsonl").read_text(encoding="utf-8").splitlines()
    except OSError:
        return out
    for line in lines:
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def _append(folder, rec, wait=60):
    from core import filelock
    path = pathlib.Path(folder) / "jobs.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with filelock.locked(path, wait=wait):
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")


def jobs(recs):
    """{job id: the start record with "end" (its end record, or None)} in start order."""
    out = {}
    for r in recs:
        if r.get("event") == "start":
            out[r["id"]] = dict(r, end=None)
        elif r.get("event") == "end" and r.get("id") in out:
            out[r["id"]]["end"] = r
    return out


def status_of(job):
    """done | failed | timeout | lost | running (no end yet: the caller decides running or lost by the claim)."""
    return job["end"]["status"] if job.get("end") else "running"


def _now():
    return datetime.datetime.now().isoformat(timespec="seconds")


# ------------------------------------------------------------------------------------------------------------ the key
def _split_limits(argv):
    """(the command without its limits, the limits) of an argv list; a limit inside a remote string is found too."""
    text = " ".join(argv)
    limits = []
    pats = [r"bounded\.py\s+([\d.]+)", r"(?:^|\s)timeout(?:\.exe)?\s+(?:-\S+\s+)*([\d.]+[smhd]?)"] + \
           [re.escape(f) + r"[=\s]+(\S+)" for f in LIMIT_FLAGS]
    for p in pats:
        for m in re.finditer(p, text):
            limits.append(m.group(0).strip())
        text = re.sub(p, lambda m: m.group(0)[:m.start(1) - m.start(0)] + "N", text)
    return re.sub(r"\s+", " ", text).strip(), sorted(limits)


def _git(args, cwd, timeout=30):
    try:
        r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout if r.returncode == 0 else None


def local_commit(folder):
    """'SHA' or 'SHA+dirty:HASH' of the git checkout holding folder, or None."""
    top = _git(["rev-parse", "--show-toplevel"], folder)
    if not top:
        return None
    top = top.decode().strip()
    head = (_git(["rev-parse", "HEAD"], top) or b"").decode().strip()
    diff = _git(["diff", "HEAD", "--binary"], top, 120) or b""
    others = (_git(["ls-files", "--others", "--exclude-standard", "--", "core", "tools", "targets", "decomp.py",
                    "refine.py"], top) or b"").decode().split("\n")
    h = hashlib.sha256(diff)
    for name in sorted(o for o in others if o):
        h.update(f"untracked {name} {_file_digest(pathlib.Path(top) / name)}\n".encode())
    return head + (f"+dirty:{h.hexdigest()[:16]}" if diff or any(others) else "")


def _remote_dirs(text):
    dirs = []
    for p in (r"cd\s+(?:/d\s+)?(\"[^\"]+\"|\S+)", r"Set-Location\s+(?:-Path\s+)?(\"[^\"]+\"|'[^']+'|[^;\s]+)",
              r"(\S+?)[\\/]tools[\\/]\w+\.py"):
        dirs += [m.group(1).strip("\"'") for m in re.finditer(p, text)]
    return dirs


def remote_commit(host, text):
    """The DP commit of the checkout the remote command runs in ('SHA' or 'SHA+dirty'), or None."""
    for d in _remote_dirs(text):
        try:
            r = subprocess.run(["ssh", "-o", "BatchMode=yes", host, f'git -C "{d}" rev-parse HEAD && git -C "{d}" '
                                f'status --porcelain --untracked-files=no'], capture_output=True, timeout=45)
        except (OSError, subprocess.TimeoutExpired):
            return None
        lines = [ln for ln in r.stdout.decode(errors="replace").splitlines() if ln.strip()]
        if r.returncode == 0 and lines and re.fullmatch(r"[0-9a-f]{40}", lines[0].strip()):
            return lines[0].strip() + ("+dirty" if len(lines) > 1 else "")
    return None


def _argv_host(argv):
    """The ssh host the command runs on, or None (this machine)."""
    toks = list(argv)
    while toks and (_base(toks[0]).lower() in ("timeout", "timeout.exe") or re.fullmatch(r"[\d.]+[smhd]?", toks[0])
                    or toks[0].startswith("-")):
        toks = toks[1:]
    if toks and _base(toks[0]).lower() == "ssh":
        return _ssh_remote(toks)
    return None, None


def _arg_values(argv, flags):
    out = []
    for i, a in enumerate(argv):
        for f in flags:
            if a == f and i + 1 < len(argv):
                out.append(argv[i + 1])
            elif a.startswith(f + "="):
                out.append(a[len(f) + 1:])
    return out


def job_key(argv, a, cwd=None):
    """{"inputs", "key", "host", "commit", "lines"} of a job, or raises ValueError (what is missing)."""
    cwd = pathlib.Path(cwd or os.getcwd())
    host, remote = _argv_host(argv)
    text, limits = _split_limits(argv)
    if any(re.search(r"(^|[/\\])bench_\w+\.py$", t) for t in argv):  # a benchmark measures its widths: they decide its
        text += " widths " + " ".join(x for x in limits if x.startswith(("--slots", "--jobs", "--workers")))  # result
    if a.timeout:
        limits.append(f"wrapper timeout {a.timeout:g}")
    lines = [f"command {text}"]
    commit = a.commit or a.stamp
    if not commit:
        if host:
            commit = remote_commit(host, remote)
            if not commit:
                raise ValueError(f"the DP commit on {host} could not be read from the command (no cd /d DIR, "
                                 "Set-Location DIR or DIR\\tools\\X.py): give --commit SHA (or --stamp)")
        else:
            script = next((t for t in argv if re.search(r"(^|[/\\])(tools[/\\]\w+\.py|decomp\.py|refine\.py)$", t)),
                          None)
            where = (cwd / script).resolve().parent if script else cwd
            commit = local_commit(where if where.is_dir() else cwd) or "no git checkout"
    lines.append(f"dp {commit}")
    if a.stamp:
        lines.append(f"stamp {a.stamp}")
    if not host:
        for ws in _arg_values(argv, ("--project", "--ws")):
            ws = ws.split("=", 1)[-1] if "=" in ws and not pathlib.Path(ws).exists() else ws
            if (cwd / ws).is_dir():
                lines.append(f"workspace {(cwd / ws).resolve()} {_ws_fingerprint(cwd / ws)}")
        conf = TOOL / "config.local.json"
        lines.append(f"config.local {_file_digest(conf)}")
    lists = [t[1:] for t in argv if t.startswith("@")] + _arg_values(argv, ("--list",)) + (a.fn_list or [])
    for f in lists:
        p = cwd / f
        lines.append(f"functions {f} {_file_digest(p) if p.is_file() else '(remote or missing)'}")
    for f in a.input or []:
        lines.append(f"input {f} {_file_digest(cwd / f)}")
    if a.changed:
        lines.append(f"changed {a.changed}")
    inputs = hashlib.sha256(("\n".join(lines) + "\n").encode()).hexdigest()
    key = hashlib.sha256(f"inputs {inputs}\nlimits {' | '.join(limits)}\n".encode()).hexdigest()
    return {"inputs": inputs, "key": key, "host": host or socket.gethostname(), "commit": commit, "limits": limits,
            "lines": lines}


# ----------------------------------------------------------------------------------------------------------- decide
def _claim_path(folder, inputs):
    return pathlib.Path(folder) / "running" / f"{inputs[:24]}.lock"


def held(folder, inputs):
    """The owner record of a running job with these inputs (its wrapper holds the claim), else None."""
    from core import filelock
    try:
        with filelock.claim(_claim_path(folder, inputs), wait=0):
            return None
    except filelock.Busy:
        return filelock.owner_of(_claim_path(folder, inputs)) or {"pid": "?"}


def decide(recs, k, cross_check=None):
    """(verdict, the record it rests on): run | done (reuse) | failed (refuse). A running job is the claim's to say."""
    js = list(jobs(recs).values())
    if not cross_check:
        done = [j for j in js if j["inputs"] == k["inputs"] and status_of(j) == "done"]
        if done:
            return "done", done[-1]
        bad = [j for j in js if j["key"] == k["key"] and status_of(j) in ("failed", "timeout")]
        if bad:
            return "failed", bad[-1]
    return "run", None


def _describe(j):
    end = j.get("end") or {}
    out = (f"job {j['id']} on {j['host']}, started {j['started']}: {status_of(j)}"
           + (f" (exit {end.get('exit')}, {end.get('seconds', 0) / 3600:.2f} h)" if end else "")
           + f"\n  why: {j.get('why')}\n  command: {j.get('command')}")
    if j.get("result"):
        out += f"\n  result: {j['result']}"
    if j.get("log"):
        out += f"\n  log: {j['log']}"
    return out


# --------------------------------------------------------------------------------------------------------- commands
def _run_cmd(argv, log, timeout):
    """Run argv, its output to the console and to log; (exit code, status)."""
    from tools.bounded import kill_tree
    log.parent.mkdir(parents=True, exist_ok=True)
    with open(log, "wb") as f:
        p = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=os.name != "nt")
        deadline = time.monotonic() + timeout if timeout else None
        try:
            import threading

            def pump():
                for chunk in iter(lambda: p.stdout.read1(65536) if hasattr(p.stdout, "read1") else p.stdout.read(4096),
                                  b""):
                    f.write(chunk)
                    f.flush()
                    sys.stdout.buffer.write(chunk)
                    sys.stdout.flush()
            t = threading.Thread(target=pump, daemon=True)
            t.start()
            while p.poll() is None:
                if deadline and time.monotonic() > deadline:
                    kill_tree(p.pid)
                    p.wait(timeout=60)
                    t.join(5)
                    return 124, "timeout"
                time.sleep(0.5)
            t.join(30)
        except KeyboardInterrupt:
            kill_tree(p.pid)
            return 130, "lost"
    rc = p.returncode
    host, _ = _argv_host(argv)
    if rc == 0:
        return rc, "done"
    if rc == 124:
        return rc, "timeout"
    if rc == 255 and host:
        return rc, "lost"
    return rc, "failed"


def cmd_run(a, dry=False):
    s, folder = settings()
    argv = a.cmd[1:] if a.cmd and a.cmd[0] == "--" else a.cmd
    if not argv:
        print("jobreg: no command after --", file=sys.stderr)
        return 2
    try:
        k = job_key(argv, a)
    except ValueError as e:
        print(f"jobreg: REFUSED (no key): {e}", file=sys.stderr)
        return REFUSED
    base = {"key": k["key"], "inputs": k["inputs"], "host": k["host"], "command": " ".join(argv), "why": a.why,
            "commit": k["commit"], "limits": k["limits"], "pid": os.getpid()}
    from core import filelock
    owner = held(folder, k["inputs"])
    if owner:
        msg = (f"REFUSED: the same job is running now ({filelock.describe(owner)}). Wait for it and use its "
               "result; run `jobreg.py list` to see it")
        if not dry:
            _append(folder, dict(base, event="refuse", reason="running", at=_now(), cross_check=a.cross_check))
        print(f"jobreg: {msg}", file=sys.stderr)
        return REFUSED
    verdict, j = decide(records(folder), k, a.cross_check)
    if verdict == "done":
        print(f"jobreg: NOT RUN: this job already finished; its result is reused.\n{_describe(j)}\n"
              "If an input the key cannot see changed, say what with --changed \"...\"; a deliberate cross-check "
              "runs with --cross-check \"...\".")
        if not dry:
            _append(folder, dict(base, event="reuse", of=j["id"], saved_s=(j["end"] or {}).get("seconds", 0),
                                 at=_now()))
        return 0
    if verdict == "failed":
        print(f"jobreg: REFUSED: this job {status_of(j)} before with the same limits; it would {status_of(j)} "
              f"again.\n{_describe(j)}\nChange the limits or the inputs (a fix: a new commit), name an outside "
              "change with --changed \"...\", or run a named cross-check with --cross-check \"...\".",
              file=sys.stderr)
        if not dry:
            _append(folder, dict(base, event="refuse", reason=status_of(j), of=j["id"], at=_now()))
        return REFUSED
    if dry:
        print(f"jobreg: would run ({'cross-check: ' + a.cross_check if a.cross_check else 'no earlier result'})"
              f"\n  key {k['key'][:16]}  inputs {k['inputs'][:16]}  host {k['host']}  dp {k['commit']}"
              + "".join(f"\n  {ln}" for ln in k["lines"][1:]))
        return 0
    if not a.why:
        print("jobreg: --why \"what it computes\" is required", file=sys.stderr)
        return 2
    try:
        with filelock.claim(_claim_path(folder, k["inputs"]), wait=2,  # past a list or check probing the claim
                            owner={"purpose": "job " + (a.why or "")[:80], "command": base["command"][:300]}):
            jid = f"{time.strftime('%Y%m%d-%H%M%S')}-{k['key'][:8]}-{os.urandom(2).hex()}"  # a cross-check: same key
            log = folder / "logs" / f"{jid}.log"
            _append(folder, dict(base, event="start", id=jid, started=_now(), cross_check=a.cross_check,
                                 changed=a.changed, result=a.result, log=str(log)))
            t0 = time.time()
            rc, status = _run_cmd(argv, log, a.timeout)
            _append(folder, {"event": "end", "id": jid, "at": _now(), "exit": rc, "status": status,
                             "seconds": round(time.time() - t0, 1)})
            print(f"jobreg: job {jid} {status} (exit {rc}); log {log}", file=sys.stderr)
            return rc
    except filelock.Busy as e:  # a rival started the same job between the check and the claim
        print(f"jobreg: REFUSED: {e}", file=sys.stderr)
        return REFUSED


def cmd_list(a):
    _, folder = settings()
    recs = records(folder)
    js = list(jobs(recs).values())
    cut = (datetime.datetime.now() - datetime.timedelta(days=a.days)).isoformat() if not a.all else ""
    js = [j for j in js if j["started"] >= cut]
    for j in js:
        st = status_of(j)
        if st == "running" and not held(folder, j["inputs"]):
            j["status"] = "lost"
        else:
            j["status"] = st
    if a.json:
        print(json.dumps(js, indent=1))
        return 0
    print(f"job registry {folder}: {len(js)} job(s)" + ("" if a.all else f" in {a.days:g} day(s)"))
    for j in js:
        end = j.get("end") or {}
        print(f"  {j['id']}  {j['status']:8} {j['host']:>12}  {end.get('seconds', 0) / 3600:6.2f} h  "
              f"{'[cross-check] ' if j.get('cross_check') else ''}{(j.get('why') or '')[:70]}")
    return 0


def hook_reply(payload, mode, exempt, folder=None, record=False):
    """The hook's stdout (a JSON string) for one PreToolUse payload, or "" to say nothing. record: also log the heavy
    job seen outside the wrapper ({"event": "outside"}: tools/scorecard.py counts them and their repeats); a busy
    registry is skipped after 2 s, never waited on."""
    if payload.get("tool_name") not in ("Bash", "PowerShell"):
        return ""
    cmd = (payload.get("tool_input") or {}).get("command") or ""
    hits = classify(cmd, read_script, payload.get("cwd"))
    if not hits:
        return ""
    kinds = ", ".join(sorted({h[0] + (f" on {h[1]}" if h[1] else "") for h in hits}))
    seen = ""
    if folder is not None:
        same = [j for j in jobs(records(folder)).values() if j.get("command") and j["command"] in cmd]
        if same:
            seen = f" The registry already has this command: {same[-1]['id']} ({status_of(same[-1])})."
    msg = (f"Heavy job ({kinds}) started outside the job registry. CLAUDE.md 'No redundant work': run it through "
           f"`py -3.12 {TOOL.as_posix()}/tools/jobreg.py run --why \"<what it computes>\" -- <command>`; it refuses "
           "a duplicate of a running job or of one that failed with the same limits, and points to a finished "
           "one's result. Check first with `jobreg.py check -- <command>`; a deliberate cross-check is "
           "--cross-check \"<what>\"." + seen)
    out = {"hookEventName": "PreToolUse"}
    deny = mode == "block" and not any(re.search(x, cmd) for x in exempt)
    if deny:
        out.update(permissionDecision="deny", permissionDecisionReason=msg)
    else:
        out["additionalContext"] = msg
    if record and folder is not None:
        try:
            _append(folder, {"event": "outside", "at": _now(), "kinds": sorted({h[0] for h in hits}),
                             "hosts": sorted({h[1] or socket.gethostname() for h in hits}), "denied": deny,
                             "session": payload.get("session_id"), "cwd": payload.get("cwd"),
                             "jobs": [h[2][:300] for h in hits]}, wait=2)
        except Exception:  # the registry busy or unwritable: the reply still goes out
            pass
    return json.dumps({"hookSpecificOutput": out})


def cmd_hook(a):
    try:
        payload = json.loads(sys.stdin.read() or "{}")
        if not classify((payload.get("tool_input") or {}).get("command") or "", read_script, payload.get("cwd")):
            return 0  # a light command: no config read, no registry
        s, folder = settings()
        reply = hook_reply(payload, a.mode or s["hook_mode"], s["hook_exempt"], folder, record=True)
        if reply:
            print(reply)
    except Exception:  # never stop a command because the hook failed
        pass
    return 0


def main(argv=None):
    import argparse  # here, not at the top: the hook runs before every command and needs none of it
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="action", required=True)
    for name in ("run", "check"):
        p = sub.add_parser(name)
        p.add_argument("--why")
        p.add_argument("--cross-check")
        p.add_argument("--changed")
        p.add_argument("--commit")
        p.add_argument("--stamp")
        p.add_argument("--fn-list", action="append")
        p.add_argument("--input", action="append")
        p.add_argument("--result")
        p.add_argument("--timeout", type=float)
        p.add_argument("cmd", nargs=argparse.REMAINDER)
    p = sub.add_parser("list")
    p.add_argument("--days", type=float, default=3)
    p.add_argument("--all", action="store_true")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("hook")
    p.add_argument("--mode", choices=("warn", "block"))
    a = ap.parse_args(argv)
    if a.action == "hook":
        return cmd_hook(a)
    return cmd_list(a) if a.action == "list" else cmd_run(a, dry=a.action == "check")


if __name__ == "__main__":
    if sys.argv[1:2] == ["hook"]:  # the hook's fast path: no argument parser
        sys.exit(cmd_hook(type("A", (), {"mode": next((m for m in ("warn", "block") if m in sys.argv[2:]), None)})))
    for _s in (sys.stdout, sys.stderr):  # a cp1252 console or log must not stop on a Japanese disc path in the command it prints
        _s.reconfigure(errors="replace")
    sys.exit(main())
