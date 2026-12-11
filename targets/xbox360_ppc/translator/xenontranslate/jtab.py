"""Jump tables the function's own body holds: the translated C switches on the index and never reads the table.

MSVC for the Xbox 360 puts a switch's table of target addresses right after the `bctr` (lwzx r0,r12,r0; mtctr r0; bctr;
then the words), inside the function's code range. Reading it is a read of machine code to the judge (rule R8:
runtime tc_rt.c fails the vector). The translator already knows every entry (translate.jump_table runs the
straight-line code for each index the bounding compare allows), so the C need not read the table: the switch is on the
index register, and each case sets what the table load and the code after it would have left (the loaded registers and
CTR, constants per index) before going to its target. The table load itself becomes a placeholder the cases overwrite.
First: Too Human's 82e0a108, 82c6f098, 82ccf058, 82d89388 and 82dcde50 (R8 at the table's first word: the oracle,
TcBank.getChunk, takes a read within 16 bytes of the pc for an instruction fetch, so index 0 was a valid vector there and
a code read in the C; every other index faults R8 in the oracle too and is dropped).

Only when it is exact: every instruction from the first table load to the bctr is one mini_eval models (no store, no
compare, no record form), every load there reads inside the body for every index, every register they write comes out
a constant per index (the same with the index's upper word set), and the index register is not written after the
compare. Otherwise the old form stays (a switch on the loaded target). A table outside the body is data and still read.

Nearest existing: translate.jump_table / joined_table - they find the targets but leave the load in the C.
"""
from __future__ import annotations

from . import translate as T
from .expr import q
from .ir import Assign, Goto, Switch

PURE = {"addi", "addis", "ori", "oris", "xori", "or", "add", "rlwinm", "rldicl", "extsw", "mtspr"}
LOADS = {"lwzx", "lbzx", "lhzx", "lhax", "lwz", "lbz", "lhz", "lha"}
HIGH = 0xA5A5A5A5 << 32          # an index whose upper word is set: what the cases set must not depend on it


def plan(ft, code, at, reg, targets):
    """{reg, writes, cases: [(target, values of writes)], loads} for the table, or None (keep the old form)."""
    runs = []
    for idx, t in enumerate(targets):
        tr, hi = {"loads": []}, {"loads": []}
        if ft.mini_eval(code, at, reg, idx, tr) != t or ft.mini_eval(code, at, reg, idx | HIGH, hi) != t:
            return None
        runs.append((tr, hi))
    pos = {x.addr: j for j, x in enumerate(code)}
    inside = [pos[p] for tr, _ in runs for p, ea in tr["loads"] if _inside(ft, ea)]
    if not inside or min(inside) < at:
        return None
    first = min(inside)
    tail = code[first:]
    loads = {x.addr for x in tail if x.op in LOADS}
    for x in tail:
        if x.rc or not (x.op in LOADS or x.op in PURE) or (x.op == "mtspr" and x.spr != 9) \
                or (x.op == "or" and x.rs != x.rb):
            return None
    for run in runs:
        for tr in run:                   # each load from the first on, for every index: known, and inside the body
            late = [(p, ea) for p, ea in tr["loads"] if pos[p] >= first]
            if {p for p, _ in late} != loads or not all(_inside(ft, ea) for _, ea in late):
                return None
    if any(reg in T.gpr_writes(x) for x in code[at:]):
        return None
    writes = sorted({r for x in tail for r in T.gpr_writes(x)})
    cases = []
    for (tr, hi), t in zip(runs, targets):
        vals = tuple(tr["rv"].get(r) for r in writes)
        if None in vals or vals != tuple(hi["rv"].get(r) for r in writes):
            return None
        cases.append((t, vals))
    return {"reg": reg, "writes": writes, "cases": cases, "loads": loads}


def _inside(ft, ea):
    return ea is not None and ft.in_body(ea)


def keep(ft, i, code, at, reg, targets):
    """targets, after recording the plan for the bctr at i (translate.jump_table / joined_table)."""
    if code[at].op == "cmpli":
        # Another predecessor can enter the dispatch after this compare and
        # replace the index. Recover the table at the join, from its live index.
        preds = ft.preds_in_body()
        if any(preds.get(cur.addr, set()) - {prev.addr} for prev, cur in zip(code[at:], code[at + 1:])):
            return ft.joined_table(i) or targets
    p = plan(ft, code, at, reg, targets)
    if p is not None:
        ft.jt_plans[i.addr] = p
        ft.jt_loads |= p["loads"]
    return targets


def lift_load(ft, i):
    """A table load's statements: a placeholder every case overwrites (the table is not read), or None."""
    if i.addr not in ft.jt_loads:
        return None
    return [Assign(f"r{i.rd}", q(0))]


def switch(ft, a, default):
    """The Switch for the planned bctr at a: on the index, each case setting the registers and CTR, then its target."""
    p = ft.jt_plans[a]
    labels, cases = {}, []
    for idx, (t, vals) in enumerate(p["cases"]):
        if (t, vals) not in labels:
            st = [Assign(f"r{r}", q(v)) for r, v in zip(p["writes"], vals)] + [Assign("ctr", q(t))]
            labels[(t, vals)] = ft.synth(st, Goto(ft.label(t)), f"{a:08x}_case")
        cases.append((idx, labels[(t, vals)]))
    return Switch(T.lo32(T.R(p["reg"])), cases, default)

def bound_on_paths(ft, start, r, preds):
    """N + 1 when every way back from start meets the same cmplwi r,N before anything writes r (direct calls may preserve volatile registers); None otherwise, or when a way reaches the entry."""
    bounds, seen, work = set(), set(), sorted(preds.get(start, ()))
    if not work:
        return None
    while work:
        q = work.pop()
        if q in seen:
            continue
        seen.add(q)
        if len(seen) > 4000 or not ft.in_body(q):
            return None
        x = ft.dol.insn(q)
        if x.op == "cmpli" and x.l == 0 and x.ra == r:
            bounds.add(x.uimm + 1)
            continue
        if r in T.gpr_writes(x):
            return None
        if getattr(x, "lk", 0) and (r == 0 or 3 <= r <= 12):
            keeps = (ft.sig.keeps or {}).get(x.target, ()) if x.op in ("b", "bc") else ()
            if f"r{r}" not in keeps:
                return None
        back = preds.get(q)
        if not back or q == ft.entry:
            return None
        work.extend(back)
    return bounds.pop() if len(bounds) == 1 else None

def inline_count(ft, i, code, reg):
    """The entries of a table with no bounding compare that sits right after its bctr (the index a byte, so no compare: Full
    Auto's 8230d518, `lbz r28,0xd(r31)` then 8 words to 8230d53c): the words up to the lowest target, when the table ends
    exactly there and code with reg = k loads word k for each of them. None otherwise (the old tail call stays). Unsplit,
    a case ran as a function of its own with the registers it read before setting (r31, the object) taken as 0"""
    a, lo, words = i.addr + 4, None, []
    while ft.in_body(a) and ft.dol.has(a, 4) and (lo is None or a < lo):
        t = ft.dol.u32(a)
        if t & 3 or not ft.in_body(t) or i.addr < t <= a:   # a target may lie before the bctr (822cb0a4's early return at 822cb06c)
            break
        words.append(t)
        if t > i.addr:
            lo = t if lo is None else min(lo, t)
        a += 4
    if len(words) < 2 or (a != lo and not code_starts(ft, a, lo)):
        return None
    return len(words) if all(ft.mini_eval(code, 0, reg, k) == w for k, w in enumerate(words)) else None


def code_starts(ft, a, first_case):
    """An inline table can end at a branch target or a constant return arm before its first indexed case."""
    if any(p != a - 4 for p in ft.preds_in_body().get(a, ())):
        return True
    if first_case is None or first_case - a != 8 or not ft.dol.has(a, 8):
        return False
    load, ret = ft.dol.insn(a), ft.dol.insn(a + 4)
    return load.op == "addi" and load.ra == 0 and load.rd == 3 and ret.op == "bclr" and ret.bo & 0x14 == 0x14 and not ret.lk


def outline_count(ft, i, code, reg):
    """Count the in-body targets after bctr in an out-of-line byte or halfword offset table.

    A caller can bound the index before calling a leaf that contains the table. The leaf then has no local
    comparison. As with an inline table, the translated switch keeps a CTR tail call for unrecognised targets.
    """
    tr = {"loads": []}
    if ft.mini_eval(code, 0, reg, 0, tr) is None or not any(
            ft.dol.insn(p).op in ("lbzx", "lhzx", "lhax") and not _inside(ft, ea) for p, ea in tr["loads"]):
        return None
    n = 0
    while n < 4096:
        t = ft.mini_eval(code, 0, reg, n)
        if t is None or t & 3 or not ft.in_body(t) or t <= i.addr:
            break
        n += 1
    return n if n >= 2 else None

def inline_table(ft, i):
    """The last way to a table right after its bctr: the straight-line instructions just before it (the last 2 to 8, none a
    branch) and the register among them that indexes the table (inline_count), when the longer walks found no bound and no
    index (Full Auto's 822fe180, whose index arithmetic is mixed with float code, and 822ca744). jtab.keep's plan or None"""
    code = []
    for k in range(1, 9):
        if not ft.in_body(i.addr - 4 * k) or not ft.dol.has(i.addr - 4 * k, 4):
            return None
        x = ft.dol.insn(i.addr - 4 * k)
        if x.op in ("b", "bc", "bcctr", "bclr"):
            return None
        code.insert(0, x)
        if k < 2:
            continue
        for r in range(3, 32):
            if r in (12, 13):
                continue
            n = inline_count(ft, i, code, r)
            if n:
                return keep(ft, i, code, 0, r, [ft.mini_eval(code, 0, r, j) for j in range(n)])
    return None
