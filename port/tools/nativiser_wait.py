"""The nativiser's wait_loops transform (docs/NATIVISER.md, "Wait loops"): find the loops in translated C that only wait,
and let the kit pass their spins at once with the same result.

Detection reads the C only (any console's translator form: rd8/16/32 reads, wr8/16/32 stores, tc_call-style calls); no
address list. A candidate is a loop (`do { } while (c);`, or a label and a backward `if (c) goto label;`) whose body reads
guest memory and neither stores nor calls: the poll shape the report counts (nativiser_report._is_poll). A candidate is
taken when all of these hold, else refused with the first that fails:
  - the body is one straight pass: no branch, label, return or inner loop;
  - each statement is a register or T assignment, or a time count (tc_steps), of registers, constants, casts and reads;
  - no register is carried from one pass to the next (read before the pass writes it, and written in it: a counter, a
    timeout or a running sum), so a pass leaves the same registers as the one before whenever its reads are the same;
  - every read's address uses constants and registers the loop never writes (the same address every pass), and a
    constant one is plain work RAM (console memory map): a hardware register's emulation may act on a read, and a
    Saturn cache-through read is a hand-over point between the CPUs (sat_poll_hint);
  - the exit test depends on a read (else the loop never ends or never repeats) and has no read of its own.
Then each pass reads the same value and changes nothing until an event of the machine changes memory, so the passes
between events can be counted instead of run.

Transform (Saturn: the kit's sat_wait_pass, port/saturn/sat_wait.c): after a pass that goes round again, the loop
hands the kit its steps per pass and its read addresses; the kit adds the counts of every further pass that cannot reach
an event (a quantum of sat_steps, a busy poll every 65,536 plain reads) and the next real pass reaches it at the same
count from the same code point. game.json "native": ["wait_loops"] turns it on (tools/gen_saturn.py); without it the
generated C is the same bytes as before. Dreamcast and Xbox 360 (nativiser_wait_flow.py): their kits wait for the event
instead of counting passes (dc_wait_pass: the next vertical blank after 64 unchanged passes; xb_wait_pass: a growing
pause while the values stay the same), so their loops may also have exits and side paths; game.json "native":
["wait_loops"] turns it on (gen_port.py through tx_edits.passes; gen_xbox.py build).

  py port/tools/nativiser_wait.py scan --c-dir DIR [--c-dir ...] [--console saturn|dreamcast|xbox360] [--json OUT]

Nearest existing: nativiser_report._is_poll - the poll shape only, for classing time; it cannot say whether skipping a
pass is exact. gen_saturn.vblank_waits - a loop named in game.json that spins the machine at once, which changes the time
the game sees. tc_spin / spin_waits (Dreamcast, translate.py) - named by hand per game.
"""
import argparse
import collections
import json
import pathlib
import re
import sys

TRANSFORM = "wait_loops"
READ = re.compile(r"\b(rd8|rd16|rd32|sx8|sx16)\s*\(")
STORE = re.compile(r"\bwr(?:8|16|32)\s*\(")
CALL = re.compile(r"\b(tc_call\w*|tx_call|tc_tail\w*|sat_ovl_call|sat_ovl_tail)\s*\(")
REG = re.compile(r"^(r\d+|t)$")
TYPES = {"u8", "u16", "u32", "s8", "s16", "s32"}
STEPS = re.compile(r"^tc_steps\(\s*(\d+)\s*,\s*\d+\s*\)$")
ASSIGN = re.compile(r"^(r\d+|t)\s*(=|\+=|-=|&=|\|=|\^=|<<=|>>=)\s*(.+)$", re.S)
HEX = re.compile(r"^0x([0-9a-fA-F]+)[uU]?$")
COMMENT = re.compile(r"/\*.*?\*/", re.S)
LABEL = re.compile(r"(?:^|[;{}])\s*([A-Za-z_]\w*)\s*:(?!:)", re.M)
FN = re.compile(r"\bu(?:32|64) fn_([0-9a-f]{8})\w*\s*\(")
RAM = {"saturn": ((0x06000000, 0x08000000), (0x00200000, 0x00300000)),
       "dreamcast": ((0x0c000000, 0x0d000000), (0x8c000000, 0x8d000000), (0xac000000, 0xad000000)),
       # Xbox 360: the heaps, the image and the physical views; 7f000000..7fffffff is the chips' register space
       "xbox360": ((0x40000000, 0x7f000000), (0x80000000, 0x100000000))}
TRANSFORM_CONSOLES = ("saturn", "dreamcast", "xbox360")
SKIP_WORD = {"saturn": "skipped", "dreamcast": "waited for a blank", "xbox360": "paused"}  # the kit's second count


def saturn_native(raw):
    """game.json "native" for a Saturn build: the set of its transforms (only wait_loops is built for SH-2)."""
    if raw is None:
        return set()
    if not isinstance(raw, list) or any(t != TRANSFORM for t in raw):
        sys.exit(f"game.json native: a Saturn build takes only [\"{TRANSFORM}\"] (port/tools/nativiser_wait.py), not {raw!r}")
    return set(raw)


def console_native(raw):
    """game.json "native" for a build whose kit applies wait_loops itself (gen_xbox.py): True when it is listed."""
    if raw is None:
        return False
    if not isinstance(raw, list) or any(not isinstance(t, str) for t in raw):
        sys.exit(f"game.json native: a list of the nativiser's transforms, not {raw!r}")
    return TRANSFORM in raw


def _close(text, i, op, cl):
    """The index after the bracket that closes the one opened just before i."""
    depth = 1
    while i < len(text) and depth:
        depth += (text[i] == op) - (text[i] == cl)
        i += 1
    return i


def find_loops(text):
    """[{kind, start, body, cond, at}] in text order: `at` is where a statement inside the loop's end goes."""
    out = []
    for m in re.finditer(r"\bdo\s*\{", text):
        end = _close(text, m.end(), "{", "}")
        w = re.match(r"\s*while\s*\(", text[end:])
        if not w:
            continue
        ce = _close(text, end + w.end(), "(", ")")
        out.append({"kind": "do", "start": m.start(), "body": text[m.end():end - 1], "cond": text[end + w.end():ce - 1],
                    "at": end - 1})
    for g in re.finditer(r"\bgoto\s+(\w+)\s*;", text):
        labs = list(re.finditer(r"(?<![\w?:])" + re.escape(g.group(1)) + r"\s*:(?!:)", text[:g.start()]))
        if not labs:
            continue
        lab, cond, at = labs[-1], None, g.start()
        for i in re.finditer(r"\bif\s*\(", text[lab.end():g.start()]):
            s = lab.end() + i.end()
            ce = _close(text, s, "(", ")")
            if re.fullmatch(r"\s*", text[ce:g.start()]):
                cond, at = text[s:ce - 1], lab.end() + i.start()
        out.append({"kind": "goto", "start": lab.start(), "body": text[lab.end():at], "cond": cond, "at": at})
    return sorted(out, key=lambda x: x["start"])


def _args(stmt, m):
    """The argument text of the call whose name m matched."""
    e = _close(stmt, m.end(), "(", ")")
    return stmt[m.end():e - 1]


def _idents(s):
    return re.findall(r"(?<![\w.])([A-Za-z_]\w*)\b", s)


def classify(arg, console):
    """None when a read at this address may be skipped, else why not (a constant address; a register one is checked
    by the kit at run time)."""
    m = HEX.match(arg.strip())
    if not m:
        return None
    a = int(m.group(1), 16)
    if console == "saturn" and a & 0x20000000:
        return f"a cache-through read of {a:08x}: a hand-over point between the CPUs (sat_poll_hint), not a plain read"
    if not any(lo <= a < hi for lo, hi in RAM.get(console, ())):
        return f"reads hardware {a:08x}: its emulation may act on a read (work order: the chip's model, not a skip)"
    return None


def analyse(loop, console="saturn"):
    """None when the loop is not a candidate (no read, or it stores or calls), else {taken, why, steps, reads, cond}."""
    body, cond = COMMENT.sub(" ", loop["body"]), loop["cond"]
    if not READ.search(body) or STORE.search(body) or CALL.search(body):
        return None
    out = {"taken": False, "steps": 0, "reads": [], "cond": cond and " ".join(cond.split())}

    def no(why):
        out["why"] = why
        return out
    if cond is None:
        return no("no exit test: the loop never ends by itself")
    if re.search(r"[{}]|\b(if|else|goto|return|do|while|for|switch)\b", body) or LABEL.search(body):
        return no("its body is not one straight pass (a branch, label or inner loop)")
    stmts = [s.strip() for s in body.split(";") if s.strip()]
    parsed = []
    for s in stmts:
        k = STEPS.match(s)
        if k:
            out["steps"] += int(k.group(1))
            continue
        a = ASSIGN.match(s)
        if not a:
            return no(f"a statement that is not a register assignment: `{s[:60]}`")
        bad = [i for i in _idents(a.group(3)) if not (REG.match(i) or i in TYPES or READ.match(i + "("))]
        if bad:
            return no(f"uses {bad[0]} (only registers, constants, casts and reads are known to change nothing)")
        parsed.append((a.group(1), a.group(2), a.group(3)))
    assigned = {lhs for lhs, _, _ in parsed}
    defined, tainted = set(), set()
    for lhs, op, rhs in parsed:
        uses = {i for i in _idents(rhs) if REG.match(i)} | ({lhs} if op != "=" else set())
        carried = sorted(u for u in uses if u in assigned and u not in defined)
        if carried:
            return no(f"{carried[0]} is carried from one pass to the next (a counter, timeout or running value)")
        for m in READ.finditer(rhs):
            arg = _args(rhs, m)
            if READ.search(arg) or {i for i in _idents(arg) if REG.match(i)} & assigned:
                return no(f"a read's address is computed in the loop (`{arg.strip()[:40]}`)")
            why = classify(arg, console)
            if why:
                return no(why)
            out["reads"].append(arg.strip())
        if READ.search(rhs) or uses & tainted:
            tainted.add(lhs)
        else:
            tainted.discard(lhs)
        defined.add(lhs)
    if READ.search(cond) or any(not (REG.match(i) or i in TYPES) for i in _idents(cond)):
        return no("its exit test reads memory or calls something itself")
    if not {i for i in _idents(cond) if REG.match(i)} & tainted:
        return no("its exit test does not depend on a read: it never ends, or never repeats")
    out["taken"], out["why"] = True, "waits on " + ", ".join(out["reads"]) + f" ({out['steps']} steps a pass)"
    return out


def scan_text(text, console="saturn"):
    """[candidate] of one function's C: each with its loop number (1-based, all loops in text order)."""
    if console != "saturn":
        import nativiser_wait_flow as flow
        return flow.scan_text(text, console)
    res = []
    for n, lp in enumerate(find_loops(text), 1):
        r = analyse(lp, console)
        if r is not None:
            res.append(dict(r, loop=n, kind=lp["kind"]))
    return res


def transform(text, fn=None, console="saturn"):
    """(text with each taken loop handing its passes to the kit, [candidate]). Unchanged when nothing is taken."""
    if fn is None:
        m = FN.search(text)
        fn = int(m.group(1), 16) if m else 0
    if console != "saturn":
        import nativiser_wait_flow as flow
        return flow.transform(text, fn, console)
    loops, edits, res = find_loops(text), [], []
    for n, lp in enumerate(loops, 1):
        r = analyse(lp, console)
        if r is None:
            continue
        res.append(dict(r, loop=n, kind=lp["kind"]))
        if r["taken"]:
            k = len(r["reads"])
            fill = "".join(f"wl_a[{i}] = {a}; " for i, a in enumerate(r["reads"]))
            edits.append((lp["at"], f" if ({lp['cond']}) {{ u32 wl_a[{k}]; {fill}sat_wait_pass(0x{fn:08x}u, {n}u, "
                                    f"{r['steps']}u, wl_a, {k}u); }}\n"))
    for at, ins in sorted(edits, reverse=True):
        text = text[:at] + ins + text[at:]
    return text, res


def scan_dirs(dirs, console="saturn"):
    """{"functions": files read, "candidates": [{fn, file, loop, taken, why, ...}], "taken", "refused", "reasons"}."""
    cands, files = [], 0
    for d in dirs:
        for p in sorted(pathlib.Path(d).rglob("*.c")):
            m = re.search(r"([0-9a-fA-F]{8})$", p.stem)
            if not m:
                continue
            files += 1
            for c in scan_text(p.read_text(encoding="utf-8", errors="replace"), console):
                cands.append(dict(c, fn=m.group(1).lower(), file=str(p)))
    reasons = collections.Counter(re.sub(r"\b[0-9a-f]{8}\b|`[^`]*`", "X", c["why"]) for c in cands if not c["taken"])
    return {"functions": files, "candidates": cands, "taken": sum(c["taken"] for c in cands),
            "refused": sum(not c["taken"] for c in cands), "reasons": dict(reasons.most_common())}


def run_counts(seg):
    """{(fn, loop): (passes that went round, passes skipped)} and the blanks, from a run's log ("wait loop" lines)."""
    out, blanks = {}, 0
    log = pathlib.Path(seg) / "run.log"
    for ln in (log.read_text(encoding="utf-8", errors="replace").splitlines() if log.is_file() else ()):
        m = re.search(r"wait loops: \d+ loop\(s\) over (\d+) blanks", ln)
        if m:
            blanks = int(m.group(1))
        m = re.search(r"wait loop ([0-9a-f]{8})#(\d+): (\d+) passes went round, (\d+) passes (?:skipped|paused|waited)", ln)
        if m:
            out[(m.group(1), int(m.group(2)))] = (int(m.group(3)), int(m.group(4)))
    return out, blanks


def _part(sc, k):
    v = (sc.get("parts") or {}).get(k)
    return f"{v[0]:.2f} / {v[1]:.2f}" if v else "-"


def render(scenes, before=None, native_on=(), row_ms=0.05, k0=0, console="saturn"):
    """(markdown lines, json, work orders) for the report: per scene the before/after figures (before: an earlier
    report.json, e.g. the build without wait_loops), every candidate in the scene's functions that wait, taken or
    refused with why, the kit's counts, and a work order per refused candidate in a function that waits row_ms or more."""
    md, js, orders, k = ["## Wait loops", "", f"Transform wait_loops is {'on' if TRANSFORM in native_on else 'off'} in game.json native "
                         "(docs/NATIVISER.md, \"Wait loops\"). Passes per tick are the kit's counts over the segment (on only).", ""], {}, [], k0
    bs = (before or {}).get("scenes", {})
    for name, sc in scenes.items():
        if "threads" in sc:
            continue
        b = bs.get(name)
        poll = lambda s, a=None: sum(f["ms"].get("wait_poll", 0) for f in s["functions"] if a is None or f["addr"] == a)
        md += [f"### {name}", ""]
        if b:
            md += ["| figure | before | after |", "|---|---|---|"]
            md += [f"| {k2} mean / p99 ms | {_part(b, k2)} | {_part(sc, k2)} |" for k2 in ("work", "game", "wait_poll")]
            md += [f"| polling class ms per tick | {poll(b):.2f} | {poll(sc):.2f} |", ""]
        counts, blanks = run_counts(sc["segment"])
        rows, gone = [], 0
        for f in sc["functions"]:
            if f["ms"].get("wait_poll", 0) <= 0 or not f.get("c"):
                continue
            if not pathlib.Path(f["c"]).is_file():  # a report re-rendered from its JSON away from the machine that made it
                gone += 1
                continue
            text = pathlib.Path(f["c"]).read_text(encoding="utf-8", errors="replace")
            for c in scan_text(text, console):
                went, skipped = counts.get((f["addr"], c["loop"]), (None, None))
                was = poll(b, f["addr"]) if b else None
                rows.append(dict(c, fn=f["addr"], ms=f["ms"]["wait_poll"], before_ms=was, went=went, skipped=skipped))
                if not c["taken"] and f["ms"]["wait_poll"] >= row_ms:
                    k += 1
                    orders.append(f"### WO-W{k}: wait loop {f['addr']}#{c['loop']}, {name}\n\n- At stake: {f['ms']['wait_poll']:.2f} ms "
                                  f"per tick of waiting in the function (a ranking figure).\n- Refused: {c['why']}.\n- Source: `{f['c']}`.\n"
                                  "- Fix: make the wait an event the kit can count (the chip's model, or a rewrite whose passes are "
                                  "exact), proven by one replay with 0 differing frames and the same sound and work RAM.\n")
        per = max(1, blanks)
        md += [f"| loop | taken | why | wait_poll ms before | after | passes went round per tick | {SKIP_WORD.get(console, 'skipped')} per tick |",
               "|---|---|---|---|---|---|---|"]
        def cell(v, f="{:.2f}"):
            return "-" if v is None else f.format(v)
        md += [f"| {r['fn']}#{r['loop']} | {'yes' if r['taken'] else 'no'} | {r['why']} | {cell(r['before_ms'])} | {r['ms']:.2f} | "
               f"{cell(r['went'] and r['went'] / per, '{:.0f}')} | {cell(r['skipped'] and r['skipped'] / per, '{:.0f}')} |"
               for r in rows] or ["| - | - | no function with wait time has a candidate loop | - | - | - | - |"]
        md += ["", f"{gone} function(s) with wait time have no C on this machine: rerun where the C is."] if gone else []
        md.append("")
        js[name] = {"loops": rows, "blanks": blanks, "polling_ms": poll(sc), "polling_ms_before": poll(b) if b else None}
    return md, js, orders


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan")
    s.add_argument("--c-dir", action="append", required=True)
    s.add_argument("--console", default="saturn", choices=sorted(RAM))
    s.add_argument("--json")
    a = ap.parse_args(argv)
    r = scan_dirs(a.c_dir, a.console)
    if a.json:
        pathlib.Path(a.json).write_text(json.dumps(r, indent=1), encoding="utf-8")
    print(f"wait loops: {r['functions']} functions, {len(r['candidates'])} candidates, {r['taken']} taken, {r['refused']} refused")
    for why, n in list(r["reasons"].items())[:8]:
        print(f"  refused {n}: {why}")


if __name__ == "__main__":
    main()
