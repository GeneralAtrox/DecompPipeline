"""The job registry's command reader (tools/jobreg.py): which heavy jobs a command line starts outside the wrapper.
HEAVY names each heavy script and the test of its arguments; classify() walks a command (also inside `ssh HOST "..."`,
`powershell -Command`, `cmd /c`, `bash -c`, tools/bounded.py and timeout, and a local .sh/.ps1/.bat script it runs) and
returns every heavy job in it. jobreg.py's hook and its keys use it; its docstring says the rules.

Nearest existing: tools/jobreg.py - this is its command reader, moved out whole (2026-12-11) so the registry stays
under the 800-line cap; nothing else reads a command line for heavy jobs.
"""
import os
import pathlib
import posixpath
import re
import shlex

# ---------------------------------------------------------------------------------------------------------- heavy jobs
# script basename -> (kind, a test of its arguments: True = heavy). Arguments that only print, plan or report are light.
_DRY = {"--dry", "--dry-run", "-h", "--help", "--version", "dry", "status", "--report-only"}


def _not_dry(args):
    return not _DRY.intersection(args)


def _sub(*subs):
    return lambda args: _not_dry(args) and any(a in subs for a in args)


def _few(args):
    """Heavy unless it names at most 3 functions (--only A,B,C or addresses; dp_judge's --all only widens the set
    --only narrows), from no list file."""
    if not _not_dry(args):
        return False
    if any(a.startswith("@") for a in args):
        return True
    named = []
    for i, a in enumerate(args):
        if a == "--only" and i + 1 < len(args):
            named += args[i + 1].split(",") if not re.search(r"[$@]", args[i + 1]) else ["?"] * 9
        elif re.fullmatch(r"(0x)?[0-9a-fA-F]{8}", a):
            named.append(a)
    return not named or len(named) > 3



HEAVY = {
    "decomp.py": ("prepare", _sub("prepare", "serve", "setup", "catalog", "investigate")),  # divergence (below)
    "refine.py": ("rejudge", lambda a: "verify" in a and _few(a)),  # "run" and "library": agent run, build (below)
    "prepare_list.py": ("prepare", _not_dry),
    "reprepare_stale.py": ("prepare", _not_dry),
    "idle_prepare.py": ("prepare", _not_dry),
    "oracle_probe.py": ("prepare", _not_dry),
    "selective_restamp.py": ("prepare", _not_dry),
    "land_smoke.py": ("prepare", _not_dry),
    "call_coverage.py": ("prepare", _sub("reach")),
    "fresh_oracle.py": ("rejudge", _sub("--recount")),
    "final_audit.py": ("rejudge", _not_dry),
    "dp_judge.py": ("rejudge", _few),
    "translate_backlog.py": ("rejudge", _few),
    "readable_tx.py": ("rejudge", _few),
    "readable_parity.py": ("rejudge", _few),
    "pcode_parity.py": ("rejudge", _few),
    "coverage.py": ("mutation audit", _not_dry),  # a translator's coverage tool (vectors and mutants)
    "compile_all.py": ("build", _not_dry),
    "mutation_check.py": ("mutation audit", _not_dry),
    "mutation_audit.py": ("mutation audit", _sub("run")),
    "regress.py": ("regress gate", _not_dry),
    "regress_project.py": ("regress gate", _not_dry),
    "wave.py": ("wave", _sub("run")),
    "recheck_driver.py": ("re-check", _not_dry),
    "saturn_driver.sh": ("re-check", lambda a: True),
    "analyzeHeadless": ("ghidra run", lambda a: True),
    "analyzeHeadless.bat": ("ghidra run", lambda a: True),
}
PYTHONS = {"python", "python3", "py", "pythonw", "python3.12"}
SHELL_KEYWORDS = {"do", "then", "else", "elif", "if", "while", "until", "time", "exec", "nohup", "env", "command",
                  "builtin", "!", "{", "(", "call", "start", "&", ".", "xargs", "sudo", "-"}
LIMIT_FLAGS = ("--timeout", "--time-cap", "--slots", "--workers", "--jobs", "--brake", "--slot-wait")


def _base(tok):
    b = re.split(r"[/\\]", tok.strip("\"'"))[-1]
    return b[:-4] if b.lower().endswith(".exe") else b


def _strip_heredocs(text, written=None):
    """The text without here-document bodies (a file being written, not a command run). A body written to a file
    (`cat > FILE <<EOF`) goes in written[FILE's base name]: the hook runs before the file exists. Any other body is
    its command's stdin (`ssh HOST "powershell -Command -" <<EOF`): it goes in written["heredoc-N"] and the line reads
    `< heredoc-N`, so the command that runs its stdin scans it."""
    out, end, body, target = [], None, [], None
    for line in text.splitlines():
        if end is not None:
            if line.strip() == end:
                if written is not None:
                    written[_base(target).lower()] = "\n".join(body)
                end = None
            else:
                body.append(line)
            continue
        m = re.search(r"<<-?\s*(['\"]?)([A-Za-z_]\w*)\1", line)
        if m:
            end, body = m.group(2), []
            t = re.search(r"(?:cat|tee)\s*(?:-a\s*)?>?>?\s*(\"[^\"]+\"|'[^']+'|[^\s<>|&;]+)", line[:m.start()])
            target = t.group(1) if t else f"heredoc-{len(written or ())}"
            if not t:
                line = line[:m.start()] + f"< {target}" + line[m.end():]
        out.append(line)
    return "\n".join(out)


def _path(path, cx):
    """A script path with the command's own variables (S=... earlier in it), the environment's and its `cd` applied;
    None if a variable is still unknown."""
    p = re.sub(r"\$\{?([A-Za-z_]\w*)\}?", lambda m: cx["vars"].get(m.group(1), os.environ.get(m.group(1), m.group(0))),
               path.strip("\"'"))
    if "$" in p or "%" in p:
        return None
    p = re.sub(r"^/([a-zA-Z])/", r"\1:/", p)  # Git Bash's /c/... on Windows
    if cx["cwd"] and not re.match(r"([a-zA-Z]:)?[/\\]", p):
        p = cx["cwd"].rstrip("/\\") + "/" + p
    return posixpath.normpath(p.replace("\\", "/"))


def _segments(text):
    """Split a command line into simple commands on unquoted ; && || | & and newlines."""
    segs, cur, q, i = [], [], None, 0
    while i < len(text):
        c = text[i]
        if q:
            cur.append(c)
            if c == "\\" and q == '"' and i + 1 < len(text):
                cur.append(text[i + 1])
                i += 2
                continue
            if c == q:
                q = None
        elif c in "'\"":
            q = c
            cur.append(c)
        elif c in ";|&\n()":
            segs.append("".join(cur))
            cur = []
        else:
            cur.append(c)
        i += 1
    segs.append("".join(cur))
    return [s.strip() for s in segs if s.strip()]


def _tokens(seg):
    seg = re.sub(r"\\(?=[\w.%-])", "/", seg)  # Windows path separators; \" and \$ stay escapes
    try:
        toks = shlex.split(seg, posix=True)
    except ValueError:
        toks = seg.split()
    out, skip = [], False
    for t in toks:  # redirections and their targets are not arguments
        if skip:
            skip = False
        elif re.fullmatch(r"\d*>>?|<|\d*>&\d*", t):
            skip = not t.endswith("&")
        elif not re.match(r"\d*>>?\S|<\S", t):
            out.append(t)
    return out


def _ssh_remote(toks):
    """(host, remote command) of an ssh token list, or (None, None)."""
    i, opts_arg = 1, set("bcDEeFIiJLlmOopQRSWw")
    while i < len(toks) and (toks[i].startswith("-") or toks[i].startswith("$")):  # $Q: a variable of options
        i += 2 if toks[i][0] == "-" and toks[i][-1] in opts_arg and len(toks[i]) == 2 else 1
    if i >= len(toks):
        return None, None
    return toks[i].split("@")[-1], " ".join(toks[i + 1:])


def _script(path, depth, host, cx):
    """Scan a shell or PowerShell script file the command runs: one a here-document in the command wrote, else
    cx["read"](path) (path -> text or None)."""
    if re.search(r"\.(sh|bash|ps1|bat|cmd)$", _path(path, cx) or path, re.I) and not host:
        text = _read(path, cx)
        if text:
            _scan(text, depth + 1, host, cx)


def _read(path, cx):
    p = _path(path, cx)
    text = cx["written"].get(_base(p or path).lower())
    if text is None and p:
        text = cx["read"](p)
    return text


def _find(toks, depth, host, cx, stdin=None):
    """Append (kind, host, text) to cx["found"] for each heavy invocation in one simple command's tokens."""
    found = cx["found"]
    while toks and (re.fullmatch(r"[A-Za-z_]\w*=.*", toks[0]) or toks[0] in SHELL_KEYWORDS
                    or toks[0].startswith("$env:")):
        if re.fullmatch(r"DRY=[1-9a-zA-Z]\S*", toks[0]):
            return  # a driver's dry run
        m = re.fullmatch(r"(?:\$env:)?([A-Za-z_]\w*)=(.*)", toks[0])
        if m:
            cx["vars"][m.group(1)] = m.group(2)
        toks = toks[1:]
    if not toks:
        return
    b = _base(toks[0]).lower()
    if b in ("cd", "set-location", "pushd") and len(toks) == 2 and not host:
        cx["cwd"] = _path(toks[1], cx)
        return
    if b in ("timeout", "timeout.exe"):
        i = 1
        while i < len(toks) and toks[i].startswith("-"):
            i += 1
        return _find(toks[i + 1:], depth, host, cx, stdin)
    if b == "ssh":
        h, rest = _ssh_remote(toks)
        if rest:
            _scan(rest, depth + 1, h, cx, stdin)
        return
    if b in ("bash", "sh"):
        if toks[1:2] == ["-n"]:
            return  # a syntax check
        if toks[1:2] == ["-c"] and len(toks) > 2:
            return _scan(toks[2], depth + 1, host, cx)
        args = [t for t in toks[1:] if not t.startswith("-")]
        if args and not _hit(_base(args[0]), toks[2:], toks, host, found):
            _script(args[0], depth, host, cx)
        elif not args and stdin:  # the script comes on stdin: `bash -s < FILE`, `ssh HOST bash <<EOF`
            text = _read(stdin, cx)
            if text:
                _scan(text, depth + 1, host, cx)
        return
    if b in ("powershell", "pwsh"):
        for j, t in enumerate(toks[1:], 1):
            if t.lower() in ("-command", "-c") and j + 1 < len(toks):
                if toks[j + 1] == "-" and stdin:  # the script comes on stdin: `... -Command - < FILE`
                    text = _read(stdin, cx)
                    return _scan(text, depth + 1, host, cx) if text else None
                return _scan(" ".join(toks[j + 1:]), depth + 1, host, cx)
            if t.lower() == "-file" and j + 1 < len(toks):
                if not _hit(_base(toks[j + 1]), toks[j + 2:], toks, host, found):
                    _script(toks[j + 1], depth, host, cx)
                return
        return
    if b == "cmd" and len(toks) > 2 and toks[1].lower() in ("/c", "/k"):
        return _scan(" ".join(toks[2:]), depth + 1, host, cx)
    if b in PYTHONS or re.fullmatch(r"python3?(\.\d+)?", b):
        i = 1
        while i < len(toks) and toks[i].startswith("-") and toks[i] not in ("-m", "-c", "-"):
            i += 2 if toks[i] in ("-W", "-X") else 1
        if i >= len(toks) or toks[i] in ("-c", "-"):
            return
        if toks[i] == "-m":
            mod, rest = (toks[i + 1] if i + 1 < len(toks) else ""), toks[i + 2:]
            if mod in ("cProfile", "profile", "trace") and rest:  # a profiled run: the script after the options
                j = 0
                while j < len(rest) and rest[j].startswith("-"):
                    j += 2 if rest[j] in ("-o", "-s", "--outfile", "--sort") else 1
                return _find([toks[0]] + rest[j:], depth, host, cx, stdin)
            return
        script, args = _base(toks[i]), toks[i + 1:]
        if script == "jobreg.py":
            return  # wrapped: the registry decides
        if script == "bounded.py":
            j = 1 if args and re.fullmatch(r"[\d.]+", args[0]) else 0
            if j < len(args) and args[j] == "--":
                j += 1
            return _find(args[j:], depth, host, cx, stdin)
        if _hit(script, args, toks, host, found):
            return
        for j, t in enumerate(args):  # a wrapper script (a RAM guard, a pass setter) running a command
            if _base(t).lower() in PYTHONS or _base(t).lower() in ("timeout", "bash", "ssh"):
                return _find(args[j:], depth, host, cx, stdin)
        return
    if not _hit(_base(toks[0]), toks[1:], toks, host, found):
        _script(toks[0], depth, host, cx)  # for example ./run.sh, & C:\x\l2_prep.ps1


def _hit(script, args, toks, host, found):
    rule = HEAVY.get(script)
    if script == "refine.py" and _not_dry(args) and {"run", "library"}.intersection(args):
        rule = ("agent run" if "run" in args else "build", None)
    elif script == "decomp.py" and _not_dry(args) and "divergence" in args:
        rule = ("divergence run", None)  # a headless emulator run against the port
    elif rule and not rule[1](args):
        rule = None
    if rule:
        kind = rule[0]
        if script == "regress.py" and {"--games", "--ws"}.intersection(a.split("=")[0] for a in args):
            kind = "translator regress"  # a translator's own regress (targets/*/translator/tools), not DP's gate
        found.append((kind, host, " ".join(toks)))
        return True
    return False


def _scan(text, depth, host, cx, stdin=None):
    if depth > 4:
        return
    text = re.sub(r"\\\r?\n", " ", _strip_heredocs(text, cx["written"]))  # line continuations
    for seg in _segments(text):
        m = re.search(r"(?:^|\s)<\s*(\"[^\"]+\"|'[^']+'|[^\s<>|&;]+)", seg)
        _find(_tokens(seg), depth, host, cx, m.group(1).strip("\"'") if m else stdin)


def read_script(path, limit=262144):
    """classify's default reader: a local script file's text (at most `limit` bytes), or None."""
    try:
        p = pathlib.Path(path)
        if p.is_file() and p.stat().st_size <= limit:
            return p.read_text(encoding="utf-8", errors="replace")
    except (OSError, ValueError):
        pass
    return None


def classify(command, read=None, cwd=None):
    """[(kind, host or None, the simple command)] of every heavy job the command line starts outside the wrapper.
    read: path -> text of a script file the command runs (read_script), or None to look at the command alone; cwd:
    where the command starts (a relative script path)."""
    cx = {"found": [], "read": read or (lambda path: None), "vars": {}, "cwd": cwd, "written": {}}
    try:
        _scan(command or "", 0, None, cx)
    except RecursionError:
        pass
    return cx["found"]
