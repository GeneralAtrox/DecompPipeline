"""Game Monitor: the unit pack for a Black & White 1 unit - everything an agent reads before it starts, gathered into one file.

Nearest existing: gm_bw1_units.py (the prompt: it names the unit and its build-list line) - it gathers nothing, so an agent opened the
source, the header, the split and symbol lists of five versions and the Mac symbols a few lines at a time (hundreds of small reads per
unit). This writes <project>/.work/pack/<Unit>.md once: the build-list line, the source and its own header, its includes, each version's
split block and the symbols inside it, the Mac symbols of its classes, each version's function table from the project's own checker, and
the focus version's diff of every function that does not match yet. Read only in the project; nothing is built unless --round is given.
Run with the project's Python:  py -3.12 gm_bw1_pack.py DeadTree [--round]
"""
import re
import sys
import time
from pathlib import Path

import gm_bw1_fast as F

FOCUS = "BW1W120"
MAC = "BW1M119"
MAX_DIFFS, MAX_DIFF_LINES = 15, 160
SPLIT = re.compile(r"^\s+(\.\S+)\s+start:0x([0-9A-Fa-f]+)\s+end:0x([0-9A-Fa-f]+)")
SYM = re.compile(r"^(\S+) = (\.[^:]+):0x([0-9A-Fa-f]+);")


def read(p):
    try:
        return Path(p).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def split_block(v, src):
    """(the unit's lines in this version's split list, [(section, start, end)]). src is its path as the list writes it (Black/DeadTree.cpp)."""
    lines, on = [], False
    for line in read(F.ROOT / "config" / v / "splits.txt").splitlines():
        if not line.startswith(("\t", " ")):
            on = line.strip().rstrip(":") == src
        if on and line.strip():
            lines.append(line)
    return lines, [(m.group(1), int(m.group(2), 16), int(m.group(3), 16)) for m in map(SPLIT.match, lines) if m]


def symbols_in(v, ranges):
    out = []
    for line in read(F.ROOT / "config" / v / "symbols.txt").splitlines():
        m = SYM.match(line)
        if m and any(s == m.group(2) and a <= int(m.group(3), 16) < b for s, a, b in ranges):
            out.append(line)
    return out


def classes_of(symbols):
    """Class names in the unit's own code symbols (?Method@Class@@...), most used first."""
    count = {}
    for line in symbols:
        m = re.match(r"^\?\??\w+@(\w+)@@\S* = \.text:", line)
        if m:
            count[m.group(1)] = count.get(m.group(1), 0) + 1
    return sorted(count, key=lambda c: -count[c])


def mac_symbols(classes):
    """The Mac build's code symbols of these classes (CodeWarrior names: Method__<n><Class>F...), per class."""
    files = [F.ROOT / "config" / MAC / "symbols.txt"] + sorted((F.ROOT / "config" / MAC).glob("*/symbols.txt"))
    want = {c: re.compile(r"^\.\w+__%d%s[FC]" % (len(c), re.escape(c))) for c in classes}
    out = {c: [] for c in classes}
    for f in files:
        tag = "" if f.parent.name == MAC else "  (%s)" % f.parent.name
        for line in read(f).splitlines():
            for c, rx in want.items():
                if rx.match(line):
                    out[c].append(line.split(";")[0] + tag)
    return out


def tables(name, build):
    """Per version: the checker's function table for this unit, from the version mirrors (rebuilt first when build is set)."""
    def one(v):
        d = F.WORK / "v" / v
        if build:
            return F.round_one(v, name)
        u = F.find_unit(d, name)
        return dict(F.diff(d, u["name"]), unit=u["name"]) if u else {"absent": True}
    return F.each(one)


def focus_diffs(res):
    r = res.get(FOCUS) or {}
    bad = [f for f in r.get("funcs", []) if f[0] == "nonmatching"][:MAX_DIFFS]
    out = []
    for st, pct, fn in bad:
        text = F.run([F.PY, "tools/decomp-diff.py", "--unit", r["unit"], "-d", fn, "--exact"], F.WORK / "v" / FOCUS, 120)[1].splitlines()
        more = ["... %d more lines: run decomp-diff for this function" % (len(text) - MAX_DIFF_LINES)] if len(text) > MAX_DIFF_LINES else []
        out += ["### %s  (%s)" % (fn, pct), "```"] + text[:MAX_DIFF_LINES] + more + ["```", ""]
    return out


def pack(name, build=False):
    t0 = time.time()
    line = next((l for l in read(F.ROOT / "configure.py").splitlines() if re.search(r'"[^"]*\b%s\.(cpp|c)"' % re.escape(Path(name).stem), l)), "")
    m = re.search(r'"([^"]+\.(?:cpp|c))"', line)
    if not m:
        print("no unit named %s on the project's build list" % name)
        return 1
    src = m.group(1)
    cpp = F.ROOT / "src" / src
    hdr = next((p for p in (cpp.with_suffix(".h"), F.ROOT / "include" / Path(src).with_suffix(".h")) if p.is_file()), None)
    code = read(cpp)
    res = tables(name, build)
    out = ["# Unit pack: %s" % src, "", "Made %s from the project's folder as it stood then. Remake it after a rebase or a header change."
           % time.strftime("%Y-%m-%d %H:%M"), "", "## Build list (configure.py)", "```", line.strip(), "```", ""]
    out += ["## Where each version stands (the project's own checker)", ""]
    for v in F.VERSIONS:
        r = res[v]
        if r.get("absent") or r.get("error"):
            out.append("- %s: %s" % (F.VNAME[v], "not in this version (or not split yet)" if r.get("absent") else "FAILED: " + r["error"]))
            continue
        mine = [f for f in r["funcs"] if f[0] != "extra" and not f[2].startswith("gap_")]
        out.append("- %s: %d of %d functions match; sections: %s" % (F.VNAME[v], sum(f[0] == "match" for f in mine), len(mine),
                                                                   ", ".join("%s %.1f%%" % kv for kv in r["secs"].items())))
        out += ["  - %s %s %s" % f for f in mine if f[0] != "match"]
    focus_syms = []
    out += ["", "## Split blocks and symbols, per version", ""]
    for v in F.VERSIONS:
        block, ranges = split_block(v, src)
        syms = symbols_in(v, ranges)
        focus_syms = syms if v == FOCUS else focus_syms
        out += ["### %s (config/%s)" % (F.VNAME[v], v), "```"] + (block or ["not in this version's split list"]) + ["", "%d symbols:" % len(syms)] + syms + ["```", ""]
    classes = classes_of(focus_syms)[:6]
    out += ["## Mac symbols (config/%s) of %s" % (MAC, ", ".join(classes) or "no class found"), "```"]
    for c, lines in mac_symbols(classes).items():
        out += ["# %s: %d" % (c, len(lines))] + lines
    out += ["```", "", "## Includes of the source", "```"] + [l for l in code.splitlines() if l.startswith("#include")] + ["```", ""]
    out += ["## Functions that do not match yet in %s (target left, ours right)" % F.VNAME[FOCUS], ""] + (focus_diffs(res) or ["None.", ""])
    for p in (hdr, cpp):
        if p and p.is_file():
            out += ["## %s" % p.relative_to(F.ROOT).as_posix(), "```cpp", read(p).rstrip(), "```", ""]
    dst = F.WORK / "pack" / (Path(name).stem + ".md")
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text("\n".join(out), encoding="utf-8")
    print("%s: %d lines, %d KB, %.0f s" % (dst, len(out) + code.count("\n"), dst.stat().st_size // 1024, time.time() - t0))
    return 0


if __name__ == "__main__":
    a = [x for x in sys.argv[1:] if x != "--round"]
    if len(a) != 1:
        print(__doc__)
        sys.exit(2)
    sys.exit(pack(a[0], "--round" in sys.argv))
