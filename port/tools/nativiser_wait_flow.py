"""wait_loops on the consoles whose kit waits for the event instead of counting passes: Dreamcast (dc_wait_pass,
port/runtime/dc_wait.c) and Xbox 360 (xb_wait_pass, targets/xbox360_ppc/port/runtime/xb_wait.c). docs/NATIVISER.md,
"Wait loops".

Saturn's kit counts the passes it skips, so a Saturn loop must be one pure straight pass (nativiser_wait.analyse). These
kits skip nothing: after a pass that goes round again the loop hands the kit the values its exit tests read, and the
kit waits only while those values stay the same. The Dreamcast kit runs the game on one thread and delivers the
vertical blank only when the game waits for it, so 64 unchanged passes within one blank wait for the next one: the
rule tx_spin.c already keeps for a spin word a game names (spin_read), found here from the C instead of a list. The
Xbox 360 kit runs each guest thread on a host thread, so the value changes when another thread writes it, at any pass;
an unchanged pass is followed by a growing run of the CPU's pause hint (never giving the core away), which
changes only the host time the waiting thread takes. A loop whose read values change each pass never waits, so a loop
that works is not slowed.

A candidate is a loop (do/while, label and backward goto, and here also `for (;;)`, `while (1)` and `while (c)`)
whose body reads guest memory. It is taken when all of these hold, else refused with the first that fails:
  - its top level is register assignments of registers, constants, casts and reads; stores to the stack (the stack
    register, never written in the loop: a spill the pass reads back); exits (`if (c) { ...; return/break/goto out; }`);
    and side paths (`if (c) { ... }` that fall through: they may call, as a loop that sleeps when a flag says so);
  - no else, label, continue, inner loop or unconditional call or store on the pass;
  - no register is carried from one pass to the next on the pass itself, and nothing on it reads a register a side
    path wrote;
  - every read's address is a constant in plain RAM (the console's memory map) or uses registers the loop never writes;
  - an exit test (or the loop's own test) depends on a read, and no test reads memory itself;
  - the values watched are integer registers (a float wait is refused).

Nearest existing: nativiser_wait.analyse - Saturn's exact skip, which needs one straight pure pass (it refuses the
`for (;;)` with a side path that is Full Auto's wait on 826f8db0); tx_spin.c spin_read - the same Dreamcast rule for a
word a game names by hand (port_spin_word).
"""
import pathlib
import re

import nativiser_wait as nw

SP = {"dreamcast": "r15", "xbox360": "r1"}
PRIM = {"dreamcast": ("dc_wait_pass", "u32", "unsigned int"), "xbox360": ("xb_wait_pass", "u64", "unsigned long long")}
READ = re.compile(r"\b(rd8|rd16|rd32|rd64|rdf32|rdf64|rd16r|rd32r|sx8|sx16)\s*\(")
STORE = re.compile(r"^(wr8|wr16|wr32|wr64|wrf32|wrf32d|wrf64|wr16r|wr32r)\s*\((.*)\)$", re.S)
REG = re.compile(r"^(r\d+|f\d+|fr\d+|t|ctr|xer|cr\d*|ca|so|pr|macl|mach|fpul|gbr)$")
INT_REG = re.compile(r"^(r\d+|t|ctr|xer|cr\d*|ca|so|pr|macl|mach|gbr)$")
TYPES = nw.TYPES | {"u64", "s64", "f32", "f64"}
ASSIGN = re.compile(r"^([A-Za-z_]\w*)\s*(=|\+=|-=|&=|\|=|\^=|<<=|>>=)(?!=)\s*(.+)$", re.S)
SET = re.compile(r"\b([A-Za-z_]\w*)\s*(?:=|\+=|-=|&=|\|=|\^=|<<=|>>=)(?!=)")
KEYWORD = re.compile(r"^(do|while|for|switch|goto|return|break|continue|else)\b")
LEAVE = re.compile(r"^(return\b.*|break|goto\s+(\w+))$", re.S)


def find_loops(text):
    """nativiser_wait.find_loops' loops and the `for (;;)` / `while (c) { }` forms, in text order."""
    out = nw.find_loops(text)
    for m in re.finditer(r"\b(?:for\s*\(\s*;\s*;\s*\)|while\s*\()", text):
        if m.group(0).startswith("for"):
            cond, after = None, m.end()
        else:
            ce = nw._close(text, m.end(), "(", ")")
            cond, after = text[m.end():ce - 1], ce
            if re.fullmatch(r"\s*(1|true)\s*", cond):
                cond = None
        b = re.match(r"\s*\{", text[after:])
        if not b:
            continue  # a do's tail `} while (c);`, or a body of one statement
        end = nw._close(text, after + b.end(), "{", "}")
        out.append({"kind": "while" if cond else "for", "start": m.start(), "body": text[after + b.end():end - 1],
                    "cond": cond, "at": end - 1})
    return sorted(out, key=lambda x: x["start"])


def _items(body):
    """[("stmt", text) | ("if", cond, block)] at the body's top level, or a reason it has another shape."""
    i, n, out = 0, len(body), []
    while True:
        while i < n and body[i] in " \t\r\n;":
            i += 1
        if i >= n:
            return out
        if body[i] == "{":
            return "a block of its own"
        m = re.match(r"if\s*\(", body[i:])
        if not m:
            j = body.find(";", i)
            j = n if j < 0 else j
            out.append(("stmt", body[i:j].strip()))
            i = j + 1
            continue
        ce = nw._close(body, i + m.end(), "(", ")")
        cond, j = body[i + m.end():ce - 1], ce
        while j < n and body[j].isspace():
            j += 1
        if j < n and body[j] == "{":
            be = nw._close(body, j + 1, "{", "}")
            block, i = body[j + 1:be - 1], be
        else:
            k = body.find(";", j)
            if k < 0:
                return "an if with no statement"
            block, i = body[j:k + 1], k + 1
        if re.match(r"\s*else\b", body[i:]):
            return "an if/else on the pass"
        out.append(("if", cond, block))


def _split_args(s):
    depth, parts, cur = 0, [], ""
    for ch in s:
        depth += (ch == "(") - (ch == ")")
        if ch == "," and depth == 0:
            parts.append(cur)
            cur = ""
        else:
            cur += ch
    return parts + [cur]


def _regs(s):
    return {i for i in nw._idents(s) if REG.match(i)}


def _assigned(text):
    return {m.group(1) for m in SET.finditer(text) if REG.match(m.group(1))}


def analyse(loop, console):
    """None when the loop is not a candidate (no read), else {taken, why, reads, watch, cond}."""
    body = nw.COMMENT.sub(" ", loop["body"])
    if not READ.search(body):
        return None
    out = {"taken": False, "steps": 0, "reads": [], "watch": [], "cond": loop["cond"] and " ".join(loop["cond"].split())}

    def no(why):
        out["why"] = why
        return out
    if loop["kind"] in ("do", "goto") and loop["cond"] is None:
        return no("no exit test: the loop never ends by itself")
    items = _items(body)
    if isinstance(items, str):
        return no(f"its pass is not one path with exits and side paths ({items})")
    if re.search(r"\bcontinue\b", body) or nw.LABEL.search(body):
        return no("a label or continue in its body")
    sp, labels_out = SP[console], True
    every = set()
    for it in items:
        every |= _assigned(it[1] if it[0] == "stmt" else it[2])
    if sp in every:
        return no(f"the stack register {sp} changes in the loop")
    defined, tainted, dirty, slots, conds = set(), set(), set(), {}, []

    def read_ok(rhs):
        """None, or why a read in rhs may not be watched; taints by the reads' (or a stack slot's) source."""
        hit = False
        for m in READ.finditer(rhs):
            arg = nw._args(rhs, m).strip()
            if READ.search(arg) or _regs(arg) & every:
                return f"a read's address is computed in the loop (`{arg[:40]}`)", False
            why = nw.classify(arg, console)
            if why:
                return why, False
            key = " ".join(arg.split())
            hit = hit or slots.get(key, True)
            if key not in slots:
                out["reads"].append(arg)
        return None, hit

    def uses_ok(text, lhs=None, op="="):
        used = _regs(text) | ({lhs} if lhs and op != "=" else set())
        carried = sorted(u for u in used if u in every and u not in defined)
        if carried:
            return f"{carried[0]} is carried from one pass to the next (a counter, timeout or running value)"
        late = sorted(used & dirty)
        if late:
            return f"{late[0]} comes from a side path (a call's result) on the pass"
        return None

    def cond_ok(c):
        if READ.search(c) or any(not (REG.match(i) or i in TYPES) for i in nw._idents(c)):
            return "a test reads memory or calls something itself"
        return uses_ok(c)
    for it in items:
        if it[0] == "if":
            c, block = it[1], nw.COMMENT.sub(" ", it[2])
            w = cond_ok(c)
            if w:
                return no(w)
            stmts = [s.strip() for s in re.split(r";", block) if s.strip()]
            last = LEAVE.match(stmts[-1]) if stmts else None
            if last and not (last.group(2) and re.search(r"(?<![\w?:])" + last.group(2) + r"\s*:(?!:)", body)):
                conds.append(c)  # an exit: what it runs, it runs once, leaving
                continue
            if re.search(r"\b(return|break|goto)\b", block) or re.search(r"\b(do|while|for|switch)\b", block):
                return no("a side path that may leave the loop or loop itself")
            conds.append(c)
            dirty |= _assigned(block)
            continue
        s = it[1]
        if KEYWORD.match(s):
            return no(f"`{s[:40]}` on the pass")
        st = STORE.match(s)
        if st:
            args = _split_args(st.group(2))
            if len(args) != 2 or any(i != sp and not (i in TYPES) for i in nw._idents(args[0])) or sp not in nw._idents(args[0]):
                return no(f"a store that is not to the stack: `{s[:50]}`")
            bad = [i for i in nw._idents(args[1]) if not (REG.match(i) or i in TYPES or READ.match(i + "("))]
            if bad:
                return no(f"uses {bad[0]} (only registers, constants, casts and reads are known to change nothing)")
            w = uses_ok(args[1])
            if w:
                return no(w)
            w, hit = read_ok(args[1])
            if w:
                return no(w)
            slots[" ".join(args[0].split())] = hit or bool(_regs(args[1]) & tainted)
            continue
        a = ASSIGN.match(s)
        if not a or not REG.match(a.group(1)):
            return no(f"a statement that is not a register assignment or a stack store: `{s[:60]}`")
        lhs, op, rhs = a.groups()
        bad = [i for i in nw._idents(rhs) if not (REG.match(i) or i in TYPES or READ.match(i + "("))]
        if bad:
            return no(f"uses {bad[0]} (only registers, constants, casts and reads are known to change nothing)")
        w = uses_ok(rhs, lhs, op)
        if w:
            return no(w)
        w, hit = read_ok(rhs)
        if w:
            return no(w)
        if hit or _regs(rhs) & tainted:
            tainted.add(lhs)
        else:
            tainted.discard(lhs)
        defined.add(lhs)
        dirty.discard(lhs)
    if loop["cond"] is not None:
        w = cond_ok(loop["cond"])
        if w:
            return no(w)
        conds.append(loop["cond"])
    watch = sorted({r for c in conds for r in _regs(c)} & tainted, key=lambda r: (len(r), r))
    if not watch:
        return no("no exit test depends on a read: it never ends, or never repeats")
    if any(not INT_REG.match(r) for r in watch):
        return no(f"it waits on a float ({', '.join(r for r in watch if not INT_REG.match(r))})")
    out["watch"], out["taken"] = watch, True
    out["why"] = "waits on " + ", ".join(out["reads"]) + f" (watches {', '.join(watch)})"
    return out


def scan_text(text, console):
    res = []
    for n, lp in enumerate(find_loops(text), 1):
        r = analyse(lp, console)
        if r is not None:
            res.append(dict(r, loop=n, kind=lp["kind"]))
    return res


def transform(text, fn, console):
    """(text with each taken loop calling the kit's primitive after a pass that goes round, [candidate])."""
    prim, vt, ct = PRIM[console]
    edits, res = [], []
    for n, lp in enumerate(find_loops(text), 1):
        r = analyse(lp, console)
        if r is None:
            continue
        res.append(dict(r, loop=n, kind=lp["kind"]))
        if not r["taken"]:
            continue
        k = len(r["watch"])
        call = (f"{{ {vt} wl_v[{k}]; " + "".join(f"wl_v[{i}] = ({vt}){w}; " for i, w in enumerate(r["watch"]))
                + f"{prim}(0x{fn:08x}u, {n}u, wl_v, {k}u); }}")
        at, pad = lp["at"], " "
        ls = text.rfind("\n", 0, at) + 1
        if not text[ls:at].strip():  # the closing brace on a line of its own: the call on the line before it
            at, pad = ls, text[ls:at] + "    "
        test = " ".join(lp["cond"].split()) if lp["cond"] is not None else None
        edits.append((at, f"{pad}if ({test}) {call}\n" if test is not None else f"{pad}{call}\n"))
    if not edits:
        return text, res
    for at, ins in sorted(edits, reverse=True):
        text = text[:at] + ins + text[at:]
    decl = f"void {prim}(unsigned int fn, unsigned int loop, const {ct} *v, unsigned int n); /* nativiser wait_loops */\n"
    m = re.search(r'^#include "tc_rt\.h"[^\n]*\n', text, re.M)
    at = m.end() if m else 0
    return text[:at] + decl + text[at:], res


def tx_apply(tx_texts, out, write_if_changed, console="dreamcast"):
    """gen_port's pass (tx_edits.passes, game.json native wait_loops): each wrapper whose included C has a taken loop
    includes its rewritten copy in out/tx_wait/ADDR.c. Returns (functions rewritten, loops taken, candidates)."""
    from tx_sqfast import INCLUDE
    nfn = taken = cands = 0
    for addr, wrapper in sorted(tx_texts.items()):
        m = INCLUDE.search(wrapper)
        if not m or not re.fullmatch(r"[0-9a-f]{8}", addr):
            continue
        src = pathlib.Path(m.group(1))
        text = src.read_text(encoding="utf-8", errors="replace")
        new, res = transform(text, int(addr, 16), console)
        cands += len(res)
        if new == text:
            continue
        copy = pathlib.Path(out) / "tx_wait" / f"{addr}.c"
        copy.parent.mkdir(parents=True, exist_ok=True)
        write_if_changed(copy, new)
        tx_texts[addr] = wrapper[:m.start(1)] + copy.as_posix() + wrapper[m.end(1):]
        nfn += 1
        taken += sum(r["taken"] for r in res)
    return nfn, taken, cands


def gen_apply(files, out, skip=(), console="xbox360"):
    """gen_xbox's pass (game.json native wait_loops): the gen/ files to compile, each one with a taken loop replaced by
    its rewritten copy out/wait/fn_ADDR_w.c (its own object, so turning the switch off links gen/'s objects again).
    The scan is cached per file by size, time and this tool's text (out/wait/scan.json): 18,000 files read once.
    Returns (files, functions rewritten, loops taken, candidates)."""
    import hashlib
    import json
    d = pathlib.Path(out) / "wait"
    d.mkdir(parents=True, exist_ok=True)
    tool = hashlib.sha256(pathlib.Path(__file__).read_bytes() + pathlib.Path(nw.__file__).read_bytes()).hexdigest()[:16]
    cache_p = d / "scan.json"
    try:
        cache = json.loads(cache_p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cache = {}
    res, rows, nfn, taken, cands = [], {}, 0, 0, 0
    for s in files:
        m = re.fullmatch(r"fn_([0-9a-f]{8})", s.stem)
        if s in skip or not m:
            res.append(s)
            continue
        st = s.stat()
        key = f"{tool}:{st.st_size}:{st.st_mtime_ns}"
        copy = d / f"{s.stem}_w.c"
        row = cache.get(s.name)
        if not row or row[0] != key or (row[1] and not copy.is_file()):
            text = s.read_text(encoding="utf-8", errors="replace")
            new, found = transform(text, int(m.group(1), 16), console) if READ.search(text) else (text, [])
            row = [key, sum(r["taken"] for r in found), len(found)]
            if row[1] and (not copy.is_file() or copy.read_text(encoding="utf-8") != new):
                tmp = copy.with_suffix(".tmp")
                tmp.write_text(new, encoding="utf-8")
                tmp.replace(copy)
        rows[s.name] = row
        cands += row[2]
        if row[1]:
            res.append(copy)
            nfn += 1
            taken += row[1]
        else:
            res.append(s)
    cache_p.write_text(json.dumps(rows), encoding="utf-8")
    return res, nfn, taken, cands
