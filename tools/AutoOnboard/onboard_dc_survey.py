"""The Dreamcast boot survey: one bounded headless boot that lists every missing piece on the way to the menu, instead of
the boot stage's one stop at a time. Bring-up only, never in a play path; off by default.

Switch: DP_BOOT_SURVEY=1 makes the boot stage (onboard_dc_boot.Boot) run port.exe with --survey 1 for the whole 20 s
(no DP_BOOT_SPLIT stop at the pass line) and write SURVEY.json and SURVEY.md beside GAPS.md (<project>/.work/onboard).
The runtime side is port/runtime/survey.c: a function with no C returns r0 = 0 and the run goes on (as before), a stub
or register polled with no vertical blank is forced once, register-block accesses are logged, a stall on guest RAM is
sampled for the polled addresses. Its "SURVEY " lines in port.log are read here with port.map (callers by guest address).

Each piece is ranked in first-hit order and grouped by kind (disc, drawing, sound, controller, timers, other: a named
library function by its name, else by the hardware its code's literals and registers reach). Pieces up to the first
forced continue (or stall sample) are "reliable"; after it, "guide only": the run then goes on values made up.

    py -3.12 tools/AutoOnboard/onboard_dc_survey.py run --project P [--seconds 20] [--build-dir onboard] [--off]
    py -3.12 tools/AutoOnboard/onboard_dc_survey.py report --project P [--log port.log]
    py -3.12 tools/AutoOnboard/onboard_dc_survey.py merge SURVEY.json... --out DIR [--source DIR]
    py -3.12 tools/AutoOnboard/onboard_dc_survey.py runall --project P1 --project P2 ... --out DIR
run: port/tools/build.py --run (through tools/jobreg.py and tools/bounded.py), then report; --off runs without --survey
(the stage's normal boot, for a side-by-side). merge: one ranking by how many games need each piece (by library name
where libmatch named it, else by kind; registers by address).

Nearest existing: onboard_dc_boot.boot_section and onboard_dc_bootsplit.port_log_facts - they read the STUB lines of a
run that stops at its first stall, in order, with no callers, kinds, forcing or cross-game ranking; onboard_dc_boot is at
its 400-line cap. onboard_missing_callees.py is the static (no run) list.
"""
import argparse
import bisect
import collections
import json
import os
import pathlib
import re
import subprocess
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent
TOOL = HERE.parents[1]
sys.path[:0] = [p for p in (str(HERE), str(TOOL / "port" / "tools")) if p not in sys.path]

SWITCH = "DP_BOOT_SURVEY"
STATE_DIR = pathlib.Path(".work") / "onboard"  # onboard_stages.STATE_DIR: where GAPS.md is
KINDS = ("disc", "drawing", "sound", "controller", "timers", "other")
LINE = re.compile(r"^SURVEY (?:#(\d+) )?(\S+) (.*)$", re.M)
HOST = re.compile(r"port\.exe\+([0-9a-f]{8})")
TX_OBJ = re.compile(r"tx_([0-9a-f]{8})")
# Library name prefixes (Katana SDK, Shinobi, Kamui, Ninja, middleware) by kind.
NAMES = [("disc", r"^(gd|Gd|GD|gdFs|GdFs|gdfs|adxf|ADXF|cd)"), ("sound", r"^(ac|Ac|sd|Sd|snd|Snd|adx|ADX|mw|Mw|aica|AM|am)"),
         ("drawing", r"^(km|Km|KM|nj|Nj|NJ|pv|Pv|ta|Ta|kamui|vid|Vid|sbInitSystem)"),
         ("controller", r"^(per|Per|pd|Pd|pdx|maple|Maple|mpl|bu|Bu|vmu|Vmu)"),
         ("timers", r"^(sy[A-Z]|tmr|Tmr|syTmr|syChain|vbl|Vbl|int|Int|sync|Sync|rtc|Rtc)")]
# Physical address ranges (addr & 0x1fffffff) by kind; P4 (0xff......) and the BIOS vectors by their full address.
HW = [(0x005F7000, 0x005F7100, "disc"), (0x005F7400, 0x005F7500, "disc"), (0x005F6C00, 0x005F6D00, "controller"),
      (0x005F6900, 0x005F6A00, "timers"), (0x005F7800, 0x005F7A00, "sound"), (0x005F8000, 0x005FA000, "drawing"),
      (0x00700000, 0x00710000, "sound"), (0x00710000, 0x00710010, "timers"), (0x00800000, 0x00A00000, "sound"),
      (0x04000000, 0x06000000, "drawing"), (0x10000000, 0x12000000, "drawing")]
P4 = [(0xFFD80000, 0xFFD80030, "timers"), (0xFFD00000, 0xFFD00010, "timers"), (0x8C0000BC, 0x8C0000C0, "disc")]
SKIP = {"_port_stub", "_survey_stub", "_call_target", "_call", "_tc_call", "_tc_callf", "_first_call"}


def on():
    return os.environ.get(SWITCH) == "1"


def port_args():
    """port.exe arguments the survey adds ([] when the switch is off)."""
    return ["--survey", "1"] if on() else []


def kind_of_addr(a):
    for lo, hi, k in P4:
        if lo <= a < hi:
            return k
    p = a & 0x1FFFFFFF
    for lo, hi, k in HW:
        if lo <= p < hi:
            return k
    return None


def kind_of_name(name):
    for k, rx in NAMES:
        if name and re.match(rx, name):
            return k
    return None


class Game:
    """What the report needs of one project: its workspace, translator C, boot file and catalog."""

    def __init__(self, project):
        self.project = pathlib.Path(project)
        g = json.loads((self.project / "port" / "game.json").read_text(encoding="utf-8"))
        self.g, self.port = g, self.project / "port"
        self.ws = (self.port / (g.get("decomp") or "../decomp")).resolve()
        self.txd = (self.port / ((g.get("translator_c") or {}).get("dir") or "../decomp/translated_port")).resolve()
        self.base = int(g.get("image_base") or "8c010000", 16)
        boot = self.ws / "disc" / "1ST_READ.BIN"
        self.code = boot.read_bytes() if boot.is_file() else b""
        try:
            cat = json.loads((self.ws / "state" / "catalog.json").read_text(encoding="utf-8"))["functions"]
            self.size = {f["addr"]: int(f.get("bytes") or f.get("size") or 0) for f in cat}
        except (OSError, ValueError, KeyError, TypeError):
            self.size = {}

    def literals(self, addr):
        """The 32-bit literals a function loads (mov.l @(disp,PC),Rn) in its body (catalog size, else 256 bytes)."""
        start = (int(addr, 16) & 0x1FFFFFFF | 0x80000000) - self.base
        if not self.code or not 0 <= start < len(self.code):
            return []
        end, out = min(len(self.code), start + (self.size.get(addr) or 0x100)), []
        for pc in range(start, end - 1, 2):
            op = self.code[pc] | self.code[pc + 1] << 8
            if op >> 12 == 0xD:
                at = (pc & ~3) + 4 + (op & 0xFF) * 4
                if at + 4 <= len(self.code):
                    out.append(int.from_bytes(self.code[at:at + 4], "little"))
        return out

    def kind_of_function(self, addr, name):
        k = kind_of_name(name)
        if k:
            return k, "name"
        got, seen, todo = collections.Counter(), set(), [(addr, 0)]
        while todo:  # its own literals, then those of the functions it names (two levels down)
            a, depth = todo.pop()
            if a in seen:
                continue
            seen.add(a)
            for x in self.literals(a):
                k = kind_of_addr(x)
                got[k] += 3 - depth if k else 0
                c = f"{x & 0x1FFFFFFF | 0x80000000:08x}"
                if not k and depth < 2 and c in self.size:
                    todo.append((c, depth + 1))
        got = +got
        return (got.most_common(1)[0][0], "hardware its code reaches") if got else ("other", "nothing it reaches")


def symbols(mapf):
    import symbolize
    syms = symbolize.load_map(str(mapf), objects=True) if mapf.is_file() else []
    keys = [s[0] for s in syms]

    def at(off):
        i = bisect.bisect_right(keys, off) - 1
        return syms[i] if i >= 0 else (0, "?", "?")
    return at


def guest_caller(at, text, own=None):
    """The first host address in text that lies in a translated function's object (tx_ADDR): its guest address."""
    for h in HOST.findall(text):
        _, sym, obj = at(int(h, 16))
        m = TX_OBJ.search(obj)
        if sym not in SKIP and m and m.group(1) != own:
            return m.group(1)
    return None


def parse(game, log):
    """The survey's pieces from one port.log, in first-hit order, and the run's facts."""
    sys.path.insert(0, str(HERE))
    import onboard_dc_entry as E
    text = log.read_text(encoding="utf-8", errors="replace") if log.is_file() else ""
    at = symbols(log.parent / "port.map")
    pieces, calls, regs, end = [], {}, {}, {}
    forced = {}
    for order, what, rest in LINE.findall(text):
        f = rest.split()
        if what == "count" and f[0] == "stub":
            calls[f[1]] = int(f[2])
        elif what == "count" and f[0] == "reg":
            regs[f[1]] = {"reads": int(f[3]), "writes": int(f[5])}
        elif what == "end":
            end = {f[i]: f[i + 1] for i in range(0, len(f) - 1, 2)}
        elif what == "force":
            forced[f[1].rstrip(":")] = rest
        elif what == "stub":
            pieces.append({"order": int(order), "type": "stub", "addr": f[0], "name": f[1], "vb": int(f[3]),
                           "caller": guest_caller(at, rest, f[0])})
        elif what == "poll" and f[0] == "stub":
            pieces.append({"order": int(order), "type": "poll stub", "addr": f[1], "name": f[2], "vb": int(f[4]),
                           "caller": guest_caller(at, rest, f[1]), "forced": True})
        elif what in ("reg", "poll"):
            reg = f[1] if what == "poll" else f[0]
            h = HOST.search(rest)
            caller = guest_caller(at, rest)
            pieces.append({"order": int(order), "type": "poll reg" if what == "poll" else "reg", "addr": reg,
                           "dir": "read" if what == "poll" else f[1], "vb": int(f[3] if what == "poll" else f[3]),
                           "caller": caller, "host": h.group(0) if h else None, "forced": what == "poll"})
        elif what == "mem":
            pieces.append({"order": int(order), "type": "memory", "addr": f[0], "dir": "access", "vb": int(f[2].rstrip(":")),
                           "caller": None, "forced": False})
        elif what == "stall":
            pieces.append({"order": int(order), "type": "stall", "addr": None, "vb": int(f[1]),
                           "caller": guest_caller(at, rest), "reads": [], "forced": True})
        elif what == "stall-read" and pieces and pieces[-1]["type"] == "stall":
            pieces[-1]["reads"].append({"addr": f[0], "value": f[2], "reads": int(f[4]), "changed": f[6] == "1",
                                        "in": guest_caller(at, rest)})
    stubs = [p["addr"] for p in pieces if p["type"] == "stub"]
    why = E.missing_why(game.ws, game.txd, stubs) if stubs else {}
    first = min((p["order"] for p in pieces if p.get("forced")), default=None)
    for p in pieces:
        p["reliable"] = first is None or p["order"] <= first
        if p["type"] in ("stub", "poll stub"):
            p["calls"] = calls.get(p["addr"])
            p["why"] = why.get(p["addr"])
            p["kind"], p["kind_by"] = game.kind_of_function(p["addr"], p["name"])
            p["library"] = p["name"] if not re.match(r"^(fn_[0-9a-f]{8}|Onboard_\w+)$", p["name"]) else None
            p["result"] = forced.get(p["addr"]) if p["type"] == "poll stub" else None
        elif p["type"] in ("reg", "poll reg", "memory"):
            p["kind"], p["kind_by"] = kind_of_addr(int(p["addr"], 16)) or "other", "register address"
            p.update(regs.get(p["addr"], {}))
            p["result"] = forced.get(p["addr"]) if p["type"] == "poll reg" else None
        else:
            ks = [kind_of_addr(int(r["addr"], 16)) for r in p["reads"]]
            p["kind"], p["kind_by"] = next((k for k in ks if k), "other"), "the addresses it polls"
    ex = re.findall(r"^EXIT: (.+?) after (\d+) vertical blanks", text, re.M)
    return {"log": str(log), "exit": ex[-1][0] if ex else None, "vb": int(ex[-1][1]) if ex else 0,
            "pieces": pieces, "first_forced": first, "end": end, "survey": "SURVEY on:" in text}


def md(name, rep):
    p = rep["pieces"]
    out = [f"## Boot survey: {name}", "",
           f"Run: {rep['log']}; ended by {rep['exit'] or 'no EXIT line'} after {rep['vb']} vertical blanks; "
           f"{len(p)} piece(s); first forced continue: "
           + (f"#{rep['first_forced']}" if rep["first_forced"] else "none (the whole list is reliable)"), "",
           "Reliable: up to and including the first forced continue. Guide only: after it (the run went on made-up "
           "values).", ""]
    for k in KINDS:
        rows = [x for x in p if x["kind"] == k]
        if not rows:
            continue
        out += [f"### {k} ({len(rows)})", "", "| # | what | address | name / dir | caller | calls | vb | reliable | why |",
                "|---|---|---|---|---|---|---|---|---|"]
        for x in rows:
            what = x.get("name") or x.get("dir") or ""
            why = (x.get("result") or "forced; no result line") if x["type"].startswith("poll") else x.get("why") or ""
            if x["type"] == "stall":
                why = "polls " + ", ".join(f"{r['addr']}={r['value']}" for r in x["reads"][:4])
            n = (x.get("calls") or x.get("reads")) if x["type"] not in ("stall", "memory") else ""
            out.append(f"| {x['order']} | {x['type']} | {x['addr'] or ''} | {what} | {x.get('caller') or ''} | "
                       f"{n if n is not None else ''} | {x['vb']} | "
                       f"{'yes' if x['reliable'] else 'guide only'} | {why} |")
        out.append("")
    return out


def write(project, log=None):
    """SURVEY.json and SURVEY.md in <project>/.work/onboard from the run's port.log; returns the verdict numbers."""
    game = Game(project)
    log = pathlib.Path(log) if log else game.port / "build" / "onboard_run" / "port.log"
    rep = parse(game, log)
    rep["game"] = game.g.get("name") or game.project.name
    d = game.project / STATE_DIR
    d.mkdir(parents=True, exist_ok=True)
    (d / "SURVEY.json").write_text(json.dumps(rep, indent=1) + "\n", encoding="utf-8", newline="\n")
    (d / "SURVEY.md").write_text("\n".join(md(rep["game"], rep)) + "\n", encoding="utf-8", newline="\n")
    p = rep["pieces"]
    return {"survey pieces": len(p), "survey reliable": sum(x["reliable"] for x in p),
            "survey first forced": rep["first_forced"], "survey report": str(d / "SURVEY.md")}


def piece_key(x):
    if x["type"] in ("reg", "poll reg"):
        return f"register {x['addr']} ({x['kind']})"
    if x["type"] == "memory":
        return f"memory {int(x['addr'], 16) & 0x1FFFFFFF:08x} with no storage ({x['kind']})"
    if x.get("library"):
        return f"{x['library']} ({x['kind']})"
    if x["type"] == "stall":
        return f"a stall polling RAM ({x['kind']})"
    return f"{x['kind']}: a function with no C"


DEF = re.compile(r"^(?!static\b)[A-Za-z_][\w \t*]*?\b([A-Za-z_]\w*)\s*\([^;]*$", re.M)  # a definition's first line


def source_index(folder):
    """{function name: first .c file defining it} in a read-only source folder (names only, no code is read beyond)."""
    out = {}
    for f in sorted(pathlib.Path(folder).rglob("*.c")) if folder else ():
        for name in DEF.findall(f.read_text(encoding="utf-8", errors="replace")):
            out.setdefault(name, str(f))
    return out


def merge(files, out, source=None):
    """One ranking across games: each piece key with the games that need it, most games first. source: a folder of
    reconstructed library source; a libmatch-named piece gets the file defining a function of that name (by name only)."""
    src = source_index(source)
    games, seen, lib = {}, collections.defaultdict(dict), {}
    for f in files:
        rep = json.loads(pathlib.Path(f).read_text(encoding="utf-8"))
        games[rep["game"]] = {"vb": rep["vb"], "pieces": len(rep["pieces"]), "first_forced": rep["first_forced"]}
        for x in rep["pieces"]:
            k = piece_key(x)
            got = seen[k].setdefault(rep["game"], {"count": 0, "first": x["order"], "reliable": x["reliable"]})
            got["count"] += 1
            if x.get("library"):
                lib[k] = x["library"]
    rank = sorted(({"piece": k, "kind": k.rsplit("(", 1)[-1].rstrip(")") if "(" in k else k.split(":")[0],
                    "games": len(v), "by_game": v, "source": src.get(lib.get(k)) if k in lib else None}
                   for k, v in seen.items()),
                  key=lambda r: (-r["games"], min(g["first"] for g in r["by_game"].values())))
    out = pathlib.Path(out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "SURVEY_MERGED.json").write_text(json.dumps({"games": games, "ranking": rank}, indent=1) + "\n",
                                            encoding="utf-8", newline="\n")
    lines = ["## Boot survey across games", "", "| rank | piece | kind | games | which (count, reliable) | source |",
             "|---|---|---|---|---|---|"]
    for i, r in enumerate(rank, 1):
        which = "; ".join(f"{g} ({v['count']}, {'yes' if v['reliable'] else 'guide'})" for g, v in r["by_game"].items())
        has = f"yes: {r['source']}" if r["source"] else "no" if r["piece"] in lib else ""
        lines.append(f"| {i} | {r['piece']} | {r['kind']} | {r['games']} | {which} | {has} |")
    (out / "SURVEY_MERGED.md").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return rank


def run(project, seconds=20, build_dir="onboard", off=False, cap=1500):
    """The kit build and one bounded headless run (with --survey 1 unless off); returns (rc, seconds, log)."""
    port = pathlib.Path(project) / "port"
    args = ["--fixed-clock", "1"] + ([] if off else ["--survey", "1"])
    cmd = [sys.executable, str(TOOL / "tools" / "jobreg.py"), "run", "--changed", f"survey run {time.strftime('%Y-%m-%d %H:%M:%S')}",
           "--why", f"boot survey of {port.parent.name}: build and a {seconds} s headless run"
           + (" without --survey" if off else ""), "--", sys.executable, str(TOOL / "tools" / "bounded.py"), str(cap), "--",
           sys.executable, str(TOOL / "port" / "tools" / "build.py"), "--game", str(port), "--build-dir", build_dir,
           "--no-build-gc", "--run", "--seconds", str(seconds), "--", *args]
    t0, rdir = time.monotonic(), port / "build" / f"{build_dir}_run"
    for _ in range(2):  # once more when no run started: gen_inputs deletes a stamp it found stale and stops that once
        p = subprocess.run(cmd, cwd=TOOL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace",
                           timeout=cap + 120)
        if p.returncode == 0 or "the stamp is deleted" not in p.stdout:
            break
        cmd[cmd.index("--changed") + 1] += " (again: a stale gen stamp)"
    (rdir.parent / f"{build_dir}_survey_job.log").write_text(p.stdout, encoding="utf-8")
    return p.returncode, round(time.monotonic() - t0, 1), rdir / "port.log"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for c in ("run", "report", "runall"):
        s = sub.add_parser(c)
        s.add_argument("--project", action="append", required=True)
        s.add_argument("--seconds", type=int, default=20)
        s.add_argument("--build-dir", default="onboard")
        s.add_argument("--off", action="store_true")
        s.add_argument("--log")
        s.add_argument("--out")
    m = sub.add_parser("merge")
    m.add_argument("files", nargs="+")
    m.add_argument("--out", required=True)
    m.add_argument("--source", help="a folder of reconstructed library C: the ranking says which named pieces it defines")
    a = ap.parse_args(argv)
    if a.cmd == "merge":
        rank = merge(a.files, a.out, a.source)
        print(f"SURVEY_MERGED: {len(rank)} piece(s) in {a.out}")
        return 0
    got = []
    for proj in a.project:
        rc, secs, log = (0, 0, a.log) if a.cmd == "report" else run(proj, a.seconds, a.build_dir, a.off)
        nums = write(proj, log) if not a.off else {}
        print(json.dumps({"project": proj, "rc": rc, "seconds": secs, "log": str(log), **nums}))
        got.append(pathlib.Path(proj) / STATE_DIR / "SURVEY.json")
    if a.cmd == "runall" and a.out:
        rank = merge([g for g in got if g.is_file()], a.out)
        print(f"SURVEY_MERGED: {len(rank)} piece(s) in {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
