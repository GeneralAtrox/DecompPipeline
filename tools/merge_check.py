"""merge_check.py: the checks a merge to master must pass, run on the tree being merged. Pure Python, seconds, no compiler.

The user (2026-11-25): "Shouldnt a fault be a assert instead of a test case, then its always guarded, not tested for?"
These are the rules nothing else enforces, each a scan of the tracked files:
  size    no file of the kinds read whole (.py .java .c .h .html .md) over 800 lines (soft target 400; tools/sizes.py)
  game    the port kit (port/) holds no game material: a guest code address (P1 8c..., P0 0c...; the bases allowed),
          a game's name or entry, or a runtime file including game.h
  drift   no console kit does what the port base owns: a window, pad read, log, menu, audio device, presenter, clock
          wait or program entry of its own (port/tools/base_drift.py; CLAUDE.md "Ports share one base")
  x360hw  the Xbox 360 kit grows no hardware model: Xenos registers, PM4, eDRAM, microcode, hardware threads, XMA, kernel
          objects (docs/RUNTIME_TARGET.md "New console kits start with no hardware model"); .md is not scanned
  path    no machine path (C:/Projects, C:/Users, ...) in a tracked file outside docs/proofs, and config.json's machine
          keys null (core/toolcfg: config.local.json, git-ignored, holds them)
  kill    no kill by image name (taskkill /IM, pkill, killall, Stop-Process -Name): stop only a PID you started
  index   every tools/, tools/AutoOnboard/ and core/ .py says what it does in a docstring; one new since the rule
          names "Nearest existing: <tool> - <why it doesn't fit>"; docs/TOOLS.md's tool list is the generated one
  selfcheck  every step of every console resolves the kit's own imports and scripts, imports written inside functions too
          (tools/AutoOnboard/onboard_selfcheck.py); a third-party package this machine lacks is only printed, not refused
  landing the commits being merged (merge base..HEAD) keep AGENTS.md's proof rules: a kit host-C change carries an
          ASan: line (tools/asan_landing.py), and a change to the user's onboarding route a Route: line from a
          fresh-disc route check (tools/route_landing.py, tools/route_check.py); not allow-listed. (The Fails-before: trailer went with the test-first
          rule the user dropped, 2026-11-25.)
Known hits are listed in tools/merge_allow.txt (check, count, path, what). A hit past its allowance is refused, and the
allow-list may only shrink: a merge that adds a line to it or raises a count over the base's copy is refused too.

usage: py -3.12 tools/merge_check.py [--root DIR] [--base REF] [--fast]   exit 0 pass, 1 refused
       --fast  skips the landing rule: the fast tier of tools/landing_gate.py runs ASan itself and has no Route: line; the
               full tier (and any merge to public/master) runs without it
       py -3.12 tools/merge_check.py --write-index                regenerate docs/TOOLS.md's tool list
       py -3.12 tools/merge_check.py --ratchet                    rewrite the allow-list to what is left (shrinks only)
Run it before merging a branch to master, on the merged tree (docs/TOOLS.md "Merge check").

Nearest existing: tools/sizes.py and port/tools/base_drift.py - each one rule, run by nobody since the test suite
went (2026-11-25); this runs them with the other rules the suite held, as one refusal.
"""
import argparse
import ast
import collections
import json
import pathlib
import re
import subprocess
import sys
import time

TOOL = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOL / "tools"))
sys.path.insert(0, str(TOOL / "port" / "tools"))
import sizes  # noqa: E402

ALLOW = "tools/merge_allow.txt"
SELF = "tools/merge_check.py"  # holds the patterns themselves
INDEX_BASE = "a1b7372cc8e92e129e6a952fd712c5c86a9e3d8e"  # master when the index rule landed: its files are exempt
NEAREST = "Nearest existing:"
DOC = "docs/TOOLS.md"
BEGIN = "<!-- tools-index:begin (generated from each tool's docstring by tools/merge_check.py --write-index; do not edit by hand) -->"
END = "<!-- tools-index:end -->"

GUEST_CODE = re.compile(r"(?<![0-9a-fA-F])[08]c[0-9a-f]{6}(?![0-9a-fA-F])", re.I)
ALLOWED_ADDRS = {"8c000000", "0c000000"}  # guest RAM and its P0 mirror
GAME_WORDS = ("Toy Commander", "ToyCommander", "1GUTH", "Spawn", "Game_Main")
KIT_CODE = {".c", ".h", ".cpp", ".hpp", ".hlsl", ".py", ".txt"}
X360_FORBIDDEN = {
    "Xenos register file": r"xenos[_ ]?reg|gpu[_ ]?reg(ister)?s?\b|register[_ ]?file|reg[_ ]?file",
    "PM4 parser": r"\bpm4\b|pm4_|type3[_ ]?packet|cp[_ ]?packet|ringbuffer[_ ]?parse|parse[_ ]?ring",
    "eDRAM model": r"edram",
    "shader microcode interpreter": r"ucode[_ ]?interp|microcode[_ ]?interp|interp\w*[_ ]?(ucode|microcode)|shader[_ ]?interp|run[_ ]?ucode",
    "Xenon hardware-thread scheduler": r"hw[_ ]?thread|hardware[_ ]?thread|xenon[_ ]?sched|ppc[_ ]?thread[_ ]?sched|thread[_ ]?affinity[_ ]?map",
    "XMA hardware model": r"xma[_ ]?context|xma[_ ]?hw|xma[_ ]?ring|xma[_ ]?decoder[_ ]?state|xma[_ ]?packet",
    "kernel object emulation": r"kernel[_ ]?object|\bk[_ ]?object\b|object[_ ]?table|handle[_ ]?table|\bxobject\b|ob[_ ]?type[_ ]?",
}
RULES = {name: re.compile(rx, re.I) for name, rx in X360_FORBIDDEN.items()}  # also read by export_names.py
X360_SUFFIXES = {".c", ".h", ".py", ".json", ".ps1"}
MACHINE = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/]+(?:Projects|Users|Tools|Program Files)\b|[C]:\\", re.I)
TEXT = {".py", ".md", ".json", ".java", ".c", ".h", ".txt", ".html", ".js", ".css", ".bat", ".sh", ".slaspec", ".sinc",
        ".pspec", ".cspec", ".ldefs", ".opinion", ".tsv", ".cfg", ".cpp", ".hpp", ".ps1", ".lua", ".hlsl"}
KILL = re.compile(r"taskkill\b[^\n]*[/-]IM\b|\bpkill\b|\bkillall\b|Stop-Process\b[^\n]*-(?:Name|ProcessName)\b", re.I)
KILL_FILES = {".py", ".ps1", ".bat", ".sh", ".c", ".cpp", ".h", ".lua", ".js"}


def read(p):
    return p.read_text(encoding="utf-8", errors="replace")


def rel(root, p):
    return p.relative_to(root).as_posix()


def git(root, *args):
    try:
        r = subprocess.run(["git", *args], cwd=root, capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout.decode("utf-8", "replace") if r.returncode == 0 else None


def check_size(root, files):
    return [("size", rel(root, p), "", n) for n, p in sizes.over_cap(files)]


def check_game(root, files):
    out = []
    for p in files:
        r = rel(root, p)
        if not r.startswith("port/") or "third_party" in p.parts or not (p.suffix in KIT_CODE or p.name == "CMakeLists.txt"):
            continue
        for line in read(p).splitlines():
            out += [("game", r, m.group(0).lower(), 1) for m in GUEST_CODE.finditer(line)
                    if m.group(0).lower() not in ALLOWED_ADDRS]
            out += [("game", r, w, 1) for w in GAME_WORDS if w in line]
            if r.startswith("port/runtime/") and re.match(r'\s*#\s*include\s+"game\.h"', line):
                out.append(("game", r, "game.h", 1))
    return out


def check_drift(root, files):
    import base_drift
    out = []
    for hit in base_drift.scan(root):
        path, _, what = hit.split(":", 2)
        out.append(("drift", path, what.strip().split(":")[0], 1))
    return out


def check_x360(root, files):
    out = []
    for p in files:
        r = rel(root, p)
        if r.startswith("targets/xbox360_ppc/port/") and p.suffix.lower() in X360_SUFFIXES:
            for line in read(p).splitlines():
                out += [("x360hw", r, name, 1) for name, rx in RULES.items() if rx.search(line)]
    return out


def check_path(root, files):
    out = []
    for p in files:
        r = rel(root, p)
        if r.startswith("docs/proofs/") or r == SELF or p.suffix.lower() not in TEXT and p.name != ".gitignore":
            continue
        out += [("path", r, "machine path", 1) for line in read(p).splitlines()
                if MACHINE.search(line) and "example" not in line.lower()]
    sys.path.insert(0, str(root))
    from core import toolcfg
    cfg = json.loads(read(root / "config.json"))
    out += [("path", "config.json", f"machine key {k} set", 1) for k in toolcfg.MACHINE_KEYS if cfg.get(k) is not None]
    return out


def check_kill(root, files):
    out = []
    for p in files:
        if p.suffix.lower() in KILL_FILES and not rel(root, p).startswith("docs/proofs/") and rel(root, p) != SELF:
            out += [("kill", rel(root, p), "kill by image name", 1) for line in read(p).splitlines() if KILL.search(line)]
    return out


def head(p):
    """The module docstring, else the leading # comment block (a file that predates the rule)."""
    text = read(p)
    doc = ast.get_docstring(ast.parse(text))
    if doc:
        return doc, True
    lines = []
    for ln in text.splitlines():
        if not ln.startswith("#"):
            break
        lines.append(ln.lstrip("#").strip())
    return "\n".join(lines), False


def summary(p):
    """A tool's line in docs/TOOLS.md: its docstring's first sentence, less a leading "name.py:"."""
    try:
        text, is_doc = head(p)
    except (SyntaxError, ValueError):
        return "*(no docstring: the file does not parse)*"
    para = []
    for ln in (ln.strip() for ln in text.splitlines() if not ln.startswith("!")):
        if para and not ln:
            break
        para += [ln] if ln else []
    m = re.match(r"(.+?[^.][.!?])(\s|$)", " ".join(para))
    first = m.group(1) if m else " ".join(para)
    if len(first) > 160:
        first = first[:160].rsplit(" ", 1)[0] + " ..."
    if not is_doc:
        return "*(no docstring)*" + (f" {first}" if first else "")
    return re.sub(rf"^(tools/)?{re.escape(p.name)}\s*[:-]\s+", "", first) or first


def index_lines(root):
    ps = sorted((root / "tools").glob("*.py"), key=lambda p: p.name) + sorted((root / "tools" / "AutoOnboard").glob("*.py"))
    return [f"- `{p.relative_to(root / 'tools').as_posix()}`: {summary(p)}" for p in ps]


def split_doc(text):
    start, end = text.find(BEGIN), text.find(END)
    if start < 0 or end < start:
        return None
    body = text[start + len(BEGIN):end].strip("\n")
    return text[:start + len(BEGIN)], body.split("\n") if body else [], text[end:]


def write_index(root):
    doc = root / DOC
    raw = doc.read_bytes().decode("utf-8")
    nl = "\r\n" if "\r\n" in raw else "\n"
    parts = split_doc(raw.replace("\r\n", "\n"))
    if parts is None:
        raise SystemExit(f"{DOC}: no generated tool list; put the lines\n{BEGIN}\n{END}\nwhere it goes, then run again")
    lines = index_lines(root)
    doc.write_bytes("\n".join([parts[0], *lines, parts[2]]).replace("\n", nl).encode("utf-8"))
    print(f"{DOC}: {len(lines)} tools listed")


def check_index(root, files):
    out = []
    base = git(root, "ls-tree", "-r", "--name-only", INDEX_BASE)
    base = set(base.split("\n")) if base is not None else None
    for p in sorted(q for d in ("tools", "tools/AutoOnboard", "core") for q in (root / d).glob("*.py")):
        r = rel(root, p)
        if r == "core/__init__.py":
            continue
        try:
            text, is_doc = head(p)
        except (SyntaxError, ValueError):
            out.append(("index", r, "does not parse", 1))
            continue
        old = base is None or r in base
        if not text.strip() or (not is_doc and not old):
            out.append(("index", r, "no module docstring", 1))
        elif base is not None and not old and NEAREST not in text:
            out.append(("index", r, f"no '{NEAREST}' line", 1))
    parts = split_doc(read(root / DOC))
    if parts is None or parts[1] != index_lines(root):
        out.append(("index", DOC, "tool list out of date: run tools/merge_check.py --write-index", 1))
    return out


def check_selfcheck(root, files):
    """The tree's own `autoonboard.py --console all --selfcheck`: a kit module, kit script or stage file a step needs that is missing or
    does not parse is a finding (2026-12-07: the boot stage alone failed minutes in on `import gdrom`)."""
    script = root / "tools" / "AutoOnboard" / "autoonboard.py"
    try:
        r = subprocess.run([sys.executable, str(script), "--console", "all", "--selfcheck"], capture_output=True, timeout=300, cwd=root)
    except (OSError, subprocess.TimeoutExpired) as e:
        return [("selfcheck", "tools/AutoOnboard/onboard_selfcheck.py", f"the self-check did not run ({type(e).__name__})", 1)]
    line = next((ln for ln in reversed(r.stdout.decode("utf-8", "replace").splitlines()) if ln.startswith("SELFCHECK ")), None)
    if line is None:
        return [("selfcheck", "tools/AutoOnboard/onboard_selfcheck.py", "no result: " + (r.stderr.decode("utf-8", "replace").strip().splitlines() or ["?"])[-1][:120], 1)]
    out = []
    for con, res in json.loads(line[10:])["consoles"].items():
        out += [("selfcheck", h["file"], f"{con}: kit module {h['module']} {h['why']} (step {h['steps'][0]})", 1) for h in res["kit"]]
        out += [("selfcheck", "tools/AutoOnboard", f"{con}: kit script {h['path']} missing (step {h['steps'][0]})", 1) for h in res["tools"]]
        for h in res["packages"]:
            print(f"merge_check: note: {con}: Python package {h['package']} is not installed on this machine (step {h['steps'][0]})")
    return out


CHECKS = (check_size, check_game, check_drift, check_x360, check_path, check_kill, check_index, check_selfcheck)


def landing(root, ref):
    """The proof-rule problems of the commits ref does not have yet (both tools' own problems())."""
    mb = (git(root, "merge-base", ref, "HEAD") or "").strip()
    if not mb:
        return []
    import asan_landing
    import route_landing
    return [f"landing: {b}" for b in asan_landing.problems(f"{mb}..HEAD", cwd=root) + route_landing.problems(f"{mb}..HEAD", cwd=root)]


def parse_allow(text):
    allow = {}
    for ln in (text or "").splitlines():
        if ln.strip() and not ln.startswith("#"):
            check, n, path, *what = ln.split("\t")
            allow[(check, path, what[0] if what else "")] = int(n)
    return allow


def write_allow(path, counts):
    head_ = ("# tools/merge_check.py: the known hits a merge may keep (check, count, path, what), tab-separated. This list\n"
             "# may only shrink: fix a hit, then  py -3.12 tools/merge_check.py --ratchet\n")
    body = "".join(f"{c}\t{n}\t{p}\t{w}\n" for (c, p, w), n in sorted(counts.items()))
    path.write_text(head_ + body, encoding="utf-8", newline="\n")


def hits(root):
    files = sizes.tracked(root)
    if files is None:
        raise SystemExit("merge_check: git is needed (it checks the files git tracks)")
    counts = collections.Counter()
    for fn in CHECKS:
        for check, path, what, n in fn(root, files):
            counts[(check, path, what)] += n
    return counts


def refusals(counts, allow, base_allow):
    bad = []
    for k, n in sorted(counts.items()):
        if n > allow.get(k, 0):
            c, p, w = k
            was = allow.get(k, 0)
            bad.append(f"{c}: {p}" + (f" ({w})" if w else "") + (f": {n} lines, over the {sizes.CAP}-line cap" if c == "size" else
                       f": {n} hit(s)") + (f", {was} allowed" if was else ""))
    if base_allow is not None:
        for k, n in sorted(allow.items()):
            if n > base_allow.get(k, 0):
                bad.append(f"allow-list grew: {'/'.join(x for x in k if x)} {base_allow.get(k, 0)} -> {n} "
                           f"({ALLOW} may only shrink)")
    return bad


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root", default=str(TOOL))
    ap.add_argument("--base", default="", help="the ref whose allow-list this one may not exceed (default master)")
    ap.add_argument("--write-index", action="store_true")
    ap.add_argument("--ratchet", action="store_true")
    ap.add_argument("--fast", action="store_true", help="skip the landing (ASan:/Route: trailer) rule, for the gate's fast tier")
    a = ap.parse_args(argv)
    root = pathlib.Path(a.root).resolve()
    if a.write_index:
        write_index(root)
        return 0
    t0 = time.time()
    counts = hits(root)
    allow_file = root / ALLOW
    allow = parse_allow(read(allow_file) if allow_file.exists() else "")
    base_text, base_ref = None, None
    for ref in ([a.base] if a.base else ["master", "private/master"]):
        if git(root, "rev-parse", "--verify", "-q", ref) is not None:
            base_ref, base_text = ref, git(root, "show", f"{ref}:{ALLOW}")
            break
    bad = refusals(counts, allow, parse_allow(base_text) if base_text is not None else None)
    bad += landing(root, base_ref) if base_ref and not a.fast else []
    for b in bad[:40]:
        print("REFUSED", b)
    if len(bad) > 40:
        print(f"... and {len(bad) - 40} more")
    if a.ratchet and not bad:
        left = {k: counts[k] for k in allow if counts.get(k)}
        write_allow(allow_file, left)
        print(f"{ALLOW}: {len(allow) - len(left)} line(s) dropped, {sum(allow.values()) - sum(left.values())} fewer")
    print(f"merge_check: {'REFUSED, ' + str(len(bad)) + ' finding(s)' if bad else 'pass'}; {len(counts)} known "
          f"hit(s) allowed by {ALLOW}; {time.time() - t0:.1f}s")
    try:
        soft = sizes.over_soft(sizes.tracked(root) or [])
        if soft:
            print(f"NOTE size: {len(soft)} file(s) between {sizes.SOFT_CAP} and {sizes.CAP} lines (soft target {sizes.SOFT_CAP}, advisory only)")
    except Exception:
        pass
    try:
        import wt_tidy
        note = wt_tidy.summary(root)
        if note:
            print("NOTE", note)
    except Exception:
        pass
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
