"""The Dreamcast boot stage's entry: the game's start, followed from the boot file's load address through what the code
there does before any C runs (onboard_dc_boot.set_entry), and why a function the boot run called has no C (said in
plain words in the stage's verdict and GAPS.md).

follow() walks the start chain: a start that touches hardware (the translate stage never gives it C) is read for where it
jumps (hand_off: literals, mova, mov, add, or and add #imm tracked in one pass), with the address mirrors folded
(0x0c../0x8c../0xac.. are one RAM). A loader that first copies itself elsewhere (a word copy loop: mov.l @Rs,Rt; mov.l
Rt,@Rd; cmp/eq Rs,Rend) and jumps into the copy is followed back into the boot file. A loader that never jumps out (its
own main loop hands over through a stored address) is passed by its hand-off literal: the one code address in the
copied loader bytes that lies in the boot file after the loader. Dynamite Cop, 2026-12-06: 8c010000 copies
8c010100..8c014000 to 8c004000 and jumps there; that code sets the cache and runs a loader loop that stores 0x0c020000
for the hand-over; 8c020000 is the game's C start (it clears its BSS, sets its stack, calls 8c0c4df8 then main
8c026d82). The census had not made 8c020000 a function (only a stored literal reaches it): follow() says so (gap), and
the boot stage adds it (project.json catalog_overrides "entry", decomp.py catalog) and prepares it.

Nearest existing: onboard_dc_boot.pick_entry and tail_jump - moved here and extended (that file is at the 400-line cap);
core/data_funcs.py finds code addresses used as values inside function code, not in a loader no function holds.
"""
import hashlib
import json
import pathlib
import re
import sys

MIRROR = 0x1FFFFFFF
STEPS = 6


def p1(a):
    """An address in its P1 form, as the catalog writes it: 0x0c010000, 0xac010000 -> '8c010000'."""
    return f"{(a & MIRROR) | 0x80000000:08x}"


def hardware(f):
    """A catalog function the translate stage leaves out (core/orch.tier "excluded": hardware registers or system
    instructions, before project.json "hw_ops" lists any)."""
    return bool(f.get("hw_refs") or f.get("sys_ops"))


def _imm(op):
    return (op & 0xFF) - (0x100 if op & 0x80 else 0)


def hand_off(code, base, addr, size):
    """(where the code at addr ends by jumping or None, [[dst, src, srcreg, end]] word copies it makes). The jump is
    its last jmp or jsr @Rn with Rn known; any other instruction naming Rn in bits 8-11 forgets it, except nop, the
    stores (mov.b/w/l Rm,@Rn) and cmp/eq."""
    regs, loaded, copies, to, off = {}, {}, [], None, addr - base
    for i in range(max(off, 0), min(off + size, len(code) - 1) & ~1, 2):
        pc, op = base + i, code[i] | code[i + 1] << 8
        n, m, top, lo = op >> 8 & 15, op >> 4 & 15, op >> 12, op & 15
        if top == 0xD:  # mov.l @(disp,PC),Rn
            lit = ((pc & ~3) + 4 + (op & 0xFF) * 4) - base
            regs[n] = int.from_bytes(code[lit:lit + 4], "little") if 0 <= lit <= len(code) - 4 else None
        elif op & 0xFF00 == 0xC700:  # mova @(disp,PC),r0
            regs[0] = (pc & ~3) + 4 + (op & 0xFF) * 4
        elif top == 0xE:  # mov #imm,Rn
            regs[n] = _imm(op) & 0xFFFFFFFF
        elif top == 7:  # add #imm,Rn
            regs[n] = (regs[n] + _imm(op)) & 0xFFFFFFFF if regs.get(n) is not None else None
        elif top == 6 and lo == 3:  # mov Rm,Rn
            regs[n] = regs.get(m)
        elif top == 3 and lo == 0xC or top == 2 and lo == 0xB:  # add Rm,Rn; or Rm,Rn
            a, b = regs.get(n), regs.get(m)
            regs[n] = None if a is None or b is None else (a + b if lo == 0xC else a | b) & 0xFFFFFFFF
        elif top == 6 and lo == 2:  # mov.l @Rm,Rn: a word read, kept for a store of it
            loaded[n], regs[n] = (m, regs.get(m)), None
        elif top == 2 and lo == 2:  # mov.l Rm,@Rn: a store of a word read through Rs is a copy
            if m in loaded and loaded[m][1] is not None and regs.get(n) is not None:
                copies.append([regs[n], loaded[m][1], loaded[m][0], None])
        elif top == 3 and lo == 0:  # cmp/eq Rm,Rn: a copy's source register against its end
            for c in copies:
                other = n if c[2] == m else m if c[2] == n else None
                if c[3] is None and other is not None and regs.get(other) is not None:
                    c[3] = regs[other]
        elif op & 0xF0FF in (0x402B, 0x400B):
            to = regs.get(n)
        elif op != 0x0009 and not (top == 2 and lo in (0, 1, 2)):
            regs.pop(n, None)
    return to, [c for c in copies if c[3] is not None and (c[3] & MIRROR) > (c[1] & MIRROR)]


def tail_jump(code, base, addr, size):
    """Where the function at addr ends by jumping ('8c..' form), or None (hand_off's jump)."""
    to = hand_off(code, base, addr, size)[0]
    return p1(to) if to is not None else None


def _into_copy(t, copies):
    """A jump target inside a copy's destination, as the boot-file address it was copied from."""
    for dst, src, _, end in copies:
        if (dst & MIRROR) <= (t & MIRROR) < (dst & MIRROR) + (end & MIRROR) - (src & MIRROR):
            return (src & MIRROR) + (t & MIRROR) - (dst & MIRROR)
    return t


def _hand_over(code, base, copies):
    """The loader's hand-off: the one code address (any mirror) inside the copied loader bytes that lies in the boot
    file after the loader; None when there is none or more than one."""
    lo, hi = base & MIRROR, (base & MIRROR) + len(code)
    top = max((end & MIRROR) for _, _, _, end in copies)
    got = set()
    for _, src, _, end in copies:
        for o in range((src & MIRROR) - lo, min((end & MIRROR) - lo, len(code) - 3), 4):
            v = int.from_bytes(code[o:o + 4], "little")
            if v >> 29 in (0, 4, 5) and top <= (v & MIRROR) < hi and not v & 1:
                got.add(v & MIRROR)
    return p1(got.pop()) if len(got) == 1 else None


def follow(cat, code, load):
    """{"addr", "chain", "gap", "how"}: the start the boot calls. cat: {addr: catalog row}; code: the boot file loaded at
    load ('8c010000'). addr is a catalog function with C to come (not hardware), else the furthest start found; gap:
    addr is not a catalog function (the census never made it one); how: the chain in words."""
    addr = load if load in cat else (min(cat) if cat else None)
    base, chain, copies, how = int(load, 16), [addr] if addr else [], [], []
    for _ in range(STEPS):
        if not addr or not code or (addr in cat and not hardware(cat[addr])):
            break
        size = int(cat[addr].get("bytes") or 0) if addr in cat else 0
        to, made = hand_off(code, base, int(addr, 16), size) if size else (None, [])
        copies += made
        how += [f"{addr} copies {p1(s)}..{p1(e)} to {p1(d)}" for d, s, _, e in made]
        nxt = p1(_into_copy(to, copies)) if to is not None else None
        if nxt and nxt != addr and (nxt in cat or not copies):
            how.append(f"{addr} jumps to {p1(to)}" + (f" (the copy of {nxt})" if p1(to) != nxt else ""))
        elif copies:  # a loader that does not jump out to a function: its hand-off literal
            nxt = _hand_over(code, base, copies)
            how.append(f"{addr} hands over to {nxt} (the one code address its loader stores)" if nxt else
                       f"{addr}: no jump out and no single hand-off address in its loader")
            copies = []
        if not nxt or nxt in chain:
            break
        addr = nxt
        chain.append(addr)
    return {"addr": addr, "chain": chain, "gap": bool(addr) and addr not in cat, "how": "; ".join(how)}


def pick_entry(ws, cfg):
    """The machine's entry (follow's addr) for the workspace ws with project.json cfg; None when the catalog is empty."""
    return start_of(ws, cfg)["addr"]


def start_of(ws, cfg):
    cat = {f["addr"]: f for f in json.loads((ws / "state" / "catalog.json").read_text(encoding="utf-8"))["functions"]}
    load = str(cfg.get("load_address") or "8c010000").lower().removeprefix("0x").zfill(8)
    binf = ws / cfg["binary"] if cfg.get("binary") else None
    return follow(cat, binf.read_bytes() if binf and binf.is_file() else b"", load)


def missing_why(ws, txd, addrs):
    """{addr: why it has no C in the build, in plain words} for functions a boot run called as logging stubs."""
    rows = {}
    for f in sorted(txd.glob("results_translated_sp_*.json"), key=lambda p: (p.stat().st_mtime_ns, "_all" in p.name)):
        try:
            rows.update({r["addr"]: r for r in json.loads(f.read_text(encoding="utf-8"))})
        except (ValueError, KeyError, TypeError):
            continue
    try:
        cat = {f["addr"]: f for f in json.loads((ws / "state" / "catalog.json").read_text(encoding="utf-8"))["functions"]}
    except (OSError, ValueError, KeyError):
        cat = {}
    out = {}
    for a in addrs:
        r, f = rows.get(a), cat.get(a)
        if r and r.get("verdict") == "FAIL":
            n, t = r.get("failing") or 0, r.get("total") or 0
            out[a] = ("the judge could not test it (no test input ran it to the end), so the build left it out"
                      if r.get("stage") == "compare" and not n else
                      f"the judge found its translated C wrong ({n} of {t} tests differ), so the build left it out"
                      if r.get("stage") == "compare" else f"its translated C failed the judge's {r.get('stage')} step")
        elif r and r.get("verdict") == "PASS":
            out[a] = "its C passed the judge but the build could not join it in (gen_report.txt: tx lines)"
        elif r:
            out[a] = f"the translator cannot translate it ({r.get('why') or r.get('verdict')})"
        elif f and hardware(f):
            out[a] = ("it sets up hardware (registers or system instructions), which the translate stage leaves out "
                      "and nothing in the kit supplies yet")
        elif f:
            out[a] = "it has not been prepared yet (the Raw C step has not reached it)"
        else:
            out[a] = "it is not a function the census found (no catalog row)"
    return out


def unproven_on(ws, gj, registry):
    """game.json translator_c "unproven": true (tools/tx_unproven.py) on a game.json whose entry is the machine's (its
    registry row in readable/names/onboard.json): a play build compiles could-not-test C, logged at its first call."""
    g = json.loads(gj.read_text(encoding="utf-8"))
    f, tc = ws / "readable" / "names" / registry, g.get("translator_c")
    mine = json.loads(f.read_text(encoding="utf-8")).get("functions", {}) if f.is_file() else {}
    if not isinstance(tc, dict) or "unproven" in tc or (mine.get((g.get("entry") or {}).get("addr")) or {}).get(
            "machine") != "autoonboard":
        return None
    tc["unproven"] = True
    gj.write_text(json.dumps(g, indent=1) + "\n", encoding="utf-8", newline="\n")
    return "translator C the judge could not test is built too (game.json translator_c unproven)"


# The console the four Europe games we port report (their game.json "console", as the games compare it): Europe,
# English, PAL. Used for a disc whose IP.BIN area symbols say Europe only; any other area stays a person's choice.
EUROPE = {"country": "0x32", "language": 1, "broadcast": "0x31"}


def console_on(gj):
    """game.json "console" (sdk/sy_sys.c) from the disc's IP.BIN area symbols when a person has set none: "E" alone is
    Europe (EUROPE); "J", "U" or several areas say nothing about the console's own setting. Returns what was done."""
    g = json.loads(pathlib.Path(gj).read_text(encoding="utf-8"))
    if g.get("console") or not g.get("disc"):
        return None
    tools = str(pathlib.Path(__file__).resolve().parents[2] / "targets" / "dreamcast_sh4" / "tools")
    if tools not in sys.path:  # the boot stage alone never calls onboard_stages.import_tools
        sys.path.insert(0, tools)
    import gdrom
    disc = gdrom.Disc(str((pathlib.Path(gj).parent / g["disc"]).resolve()))
    try:
        area = disc.ip()["area"].replace(" ", "")
    except (OSError, ValueError):
        return None
    finally:
        for f in disc.files.values():
            f.close()
    if area != "E":
        return None
    g["console"] = dict(EUROPE)
    pathlib.Path(gj).write_text(json.dumps(g, indent=1) + "\n", encoding="utf-8", newline="\n")
    return "game.json console: Europe, English, PAL (the disc's IP.BIN area is Europe only)"


def missing_text(ws, txd, stubs, entry, most=3):
    """The boot verdict's words on the functions called with no C: how many, then each of the first few by address and
    name with why (onboard_dc_entry.missing_why); the entry is named as the game's start."""
    if not stubs:
        return "no missing function called"
    why = missing_why(ws, txd, [a for _, a, _ in stubs[:most]])
    one = [f"{a} {n}{' (the entry: the first function the port calls)' if a == entry.get('addr') else ''}: {why[a]}"
           for _, a, n in stubs[:most]]
    return (f"{len(stubs)} function(s) with no C called (GAPS.md lists them); " + "; ".join(one)
            + ("; ..." if len(stubs) > most else ""))


NO_HOST = re.compile(r"(?:tx: call|CALL) ([0-9a-f]{8})\b[^\n]*no host function")
AUTO_S, CATALOG_S = 1800, 1800
AUTO_MEMO = "auto_entries.json"  # in the workspace's state/: every address checked, with its verdict, and what was added


def auto_entries(ctx, ws):
    """Functions held only in data tables of functions, or called by the last boot run with no host function (its
    port.log): tools/data_funcs.py --auto checks the new ones with Ghidra and adds each that disassembles as a
    subroutine to project.json catalog_overrides "entry"; then decomp.py catalog makes them functions and the boot's
    prepare_new prepares them. Dynamite Cop 8c080f78 (table 8c170960, called 6 times returning 0). Returns what was
    done, or None."""
    import onboard_dc_bootsplit as BS
    import onboard_stages as S
    log, _ = BS.boot_log(ctx.project)
    text = log.read_text(encoding="utf-8", errors="replace") if log and log.is_file() else ""
    called = sorted({p1(int(x, 16)) for x in NO_HOST.findall(text)})
    lst = ctx.project / S.STATE_DIR / "called_no_host.txt"
    lst.parent.mkdir(parents=True, exist_ok=True)
    lst.write_text("".join(f"{a}\n" for a in called), encoding="utf-8")
    memo, cat = ws / "state" / AUTO_MEMO, ws / "state" / "catalog.json"
    was = set(json.loads(memo.read_text(encoding="utf-8")).get("added", [])) if memo.is_file() else set()
    key = hashlib.sha256(lst.read_bytes() + cat.read_bytes()).hexdigest()[:12]
    rc, tail = S.run_tool(ctx, "boot", ["tools/data_funcs.py", "--project", ws, "--auto", memo, "--called", f"@{lst}"],
                          AUTO_S, why=f"onboard boot of {ctx.name}: functions held in tables or called with no host "
                                      "function", changed=f"called list and catalog {key}")
    now = set(json.loads(memo.read_text(encoding="utf-8")).get("added", [])) if memo.is_file() else set()
    have = {f["addr"] for f in json.loads(cat.read_text(encoding="utf-8"))["functions"]}
    new = sorted(now - was) or sorted(now - have)  # added before, but the catalog run then failed: run it again
    if rc or not new:
        return f"table and called entries: data_funcs exit {rc} ({' | '.join(tail[-2:])})" if rc else None
    S.run_tool(ctx, "boot", ["decomp.py", "--project", ws, "catalog"], CATALOG_S,
               why=f"onboard boot of {ctx.name}: catalog with {len(new)} table or called entr(ies)",
               changed=f"catalog_overrides entry {' '.join(new)}")
    have = {f["addr"] for f in json.loads(cat.read_text(encoding="utf-8"))["functions"]}  # after the catalog run
    return (f"{len(new)} function(s) found in tables of code addresses or called with no host function made catalog "
            f"functions ({sum(a in have for a in new)} in the catalog now): {' '.join(new[:8])}"
            + (" ..." if len(new) > 8 else ""))
