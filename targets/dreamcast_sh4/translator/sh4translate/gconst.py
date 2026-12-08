"""Constants across blocks and calls, for the computed transfers of FunctionTranslator (translate.py).

GCC's code (Vigilante 8) loads a callee's address or a range check's limit once, into a register a call keeps
(r8..r14), and uses it blocks and calls later: `mov.l @(pool),r11` before a loop, `jsr @r11` inside it, which may be
the function itself (a recursion DP's oracle runs, not a mocked callee), or `mov #3,r8` before a call and
`cmp/hi r8,r0` before a jump table after it. The block-local symexec sees neither, so the call went out through a
computed tc_call and the jump table through a computed tail call, where the original calls elsewhere or jumps inside
its own body. Here a forward must-analysis over the whole body gives each node the registers that hold one constant
on every path into it. A call that returns keeps r8..r15 (the ABI, and DP's oracle: a mocked callee leaves them, a
recursion restores them, but for those a callee TcLive lists: live_after) and loses r0..r7 (its result and the strict judge's junk); a local subroutine (bsrl) is
followed as the code it is. A body with PR return targets (lds Rm,pr, a local subroutine's return) has edges succ does not list: every way
out of the body (a return, a tail call whose mocked callee returns to PR) also goes to each of them.

Also here: the sign of a jump table's entries. `mov.b @(r0,rN),r1; extu.b r1,r1; braf r1` reads its byte offsets
unsigned (Vigilante 8 8c07ac60: offset 0xc6 is +198, not -58)."""

CALLS = ("jsr", "bsr", "bsrf")
LEAVES = ("rts", "bt", "bf", "bt/s", "bf/s", "bra", "braf", "jmp")  # the ways out of a body (some only at times)


def _step(tr, st, i):
    """st (register -> constant) after instruction i, as FunctionTranslator.symexec values constants."""
    from .translate import U32, R, writes
    o, n, m = i.op, R(i.n), R(i.m)
    v = None
    if o == "mov#":
        v = i.imm & U32
    elif o == "mov.l@pc" and not tr.pool_written(i):
        v = tr.img.u32(i.ea)
    elif o == "mov.w@pc" and not tr.pool_written(i):
        x = tr.img.u16(i.ea)
        v = (x - 0x10000 if x & 0x8000 else x) & U32
    elif o == "mova":
        n, v = "r0", i.ea
    elif o == "mov":
        v = st.get(m)
    elif o == "add#" and n in st:
        v = (st[n] + i.imm) & U32
    elif o == "add" and n in st and m in st:
        v = (st[n] + st[m]) & U32
    for w in writes(i):
        st.pop(w, None)
    if v is not None and o in ("mov#", "mov.l@pc", "mov.w@pc", "mova", "mov", "add#", "add"):
        st[n] = v
    return st


def _node(tr, st, a):
    st = dict(st)
    i = tr.insns[a]
    from .translate import R, fold_p0
    tgt = i.ea if i.op == "bsr" else st.get(R(i.m)) if i.op == "jsr" else None  # (jsr: Rm before its slot)
    tgt = None if tgt is None else fold_p0(tgt)
    if i.op != "bsrl":
        st = _step(tr, st, i)
    if i.delayed and a + 2 in tr.insns:
        st = _step(tr, st, tr.insns[a + 2])
    if i.op == "bsrl":
        # (a local subroutine is code of the body the analysis follows: its registers flow in, and come back from its
        # rts through the PR targets. Emptied here, a constant a jsr into the body uses decided it local, which lost
        # the constant, which undecided it: Crazy Taxi 8c14a280 and 8c1587e0's `jsr @r12` to a shared memcpy tail)
        return st
    if i.op in CALLS:
        for k in range(8):
            st.pop(f"r{k}", None)
        for r in live_after(tr, tgt):
            st.pop(r, None)
    return st


def live_after(tr, tgt):
    """The r8..r14 a call to tgt (None: not known) may return changed: DP's oracle advances them after a mocked call
    to a callee TcLive lists (meta "r_live"), and so does the C runner, so a constant loaded before the call is not
    the value after it (Dynamite Cop 8c06124c: `jsr @r12` after a call that moves r12 goes elsewhere)."""
    live = tr.sig.r_live or {}
    if tgt is not None:
        return live.get(tgt, frozenset())
    return frozenset().union(*live.values()) if live else frozenset()


def consts_in(tr):
    """{node: {register: constant}} on entry to each node of the body, for the traversal's current graph."""
    key = (frozenset(tr.primary), tuple(sorted((a, tuple(s)) for a, s in tr.succ.items())), frozenset(tr.pr_targets))
    if getattr(tr, "_gconst", (None,))[0] == key:
        return tr._gconst[1]
    res = {}
    pr = pr_may(tr) if tr.pr_targets else {}
    if tr.entry in tr.insns:
        res = {tr.entry: {}}
        work = [tr.entry]
        while work:
            a = work.pop()
            out = _node(tr, res[a], a)
            nxt = list(tr.succ.get(a, ()))
            if tr.insns[a].op in LEAVES or a in tr.fall_out:
                # a return, or a tail call whose callee returns to PR: to each of the body's PR targets PR may hold
                nxt += sorted(c for c in pr.get(a, ()) if c in tr.pr_targets)
            for b in nxt:
                if b not in tr.insns:
                    continue
                new = out if b not in res else {r: c for r, c in res[b].items() if out.get(r) == c}
                if b not in res or new != res[b]:
                    res[b] = new
                    work.append(b)
    tr._gconst = (key, res)
    return res


def pr_may(tr):
    """{node: the values PR may hold where the node ends}: -1 for the caller's return address (at the entry, and
    after `lds.l @Rm+,pr`, the saved PR as everywhere in this translator), a call's own return address after it, the
    constant `lds Rm,pr` sets. A way out of the body goes on at the PR targets among them (FunctionTranslator.
    call_returns' rule), so the function's own rts after its epilogue does not flow back into its local subroutines'
    return points (Crazy Taxi 8c14a280: r12 popped there is no constant at the `jsr @r12` after one)."""
    from .translate import R
    val, out, work = {tr.entry: frozenset({-1})}, {}, [tr.entry]
    while work:
        x = work.pop()
        i, v = tr.insns[x], val[x]
        for y in [i] + ([tr.insns[x + 2]] if i.delayed and x + 2 in tr.insns else []):
            if y.op == "lds.l" and y.imm == 2:
                v = frozenset({-1})
            elif y.op == "lds" and y.imm == 2:
                c = tr.reg_const(x, R(y.m))
                v = frozenset({c if c is not None else -1})
        if i.op in ("bsr", "bsrf", "jsr", "bsrl"):
            v = frozenset({x + 4})
        out[x] = v
        nxt = list(tr.succ.get(x, ()))
        if i.op in LEAVES or x in tr.fall_out:
            nxt += [c for c in v if c in tr.pr_targets]
        for y in nxt:
            if y in tr.insns and not v <= val.get(y, frozenset()):
                val[y] = v | val.get(y, frozenset())
                work.append(y)
    return out


def wide_const(tr, a, reg):
    """reg's value right before node a: the block-local one (reg_const), else the one every path brings."""
    c = tr.reg_const(a, reg)
    return c if c is not None else consts_in(tr).get(a, {}).get(reg)


def in_const(tr, start, v):
    """FunctionTranslator.const_in, and where that finds nothing for a register unchanged since the block's start,
    the constant every path brings there."""
    r = tr.const_in(start, v)
    if r[0] == "x" and r[2] == 1 and r[3] == 0:
        c = consts_in(tr).get(start, {}).get(r[1])
        if c is not None:
            return ("c", c)
    return r


def reaching_def(tr, a, reg):
    """The address of the one instruction whose write of reg reaches node a on every path; None when paths differ,
    the entry value reaches, or a call may have changed it (r0..r7, and what live_after lists)."""
    from .translate import writes
    key = (frozenset(tr.primary), tuple(sorted((x, tuple(s)) for x, s in tr.succ.items())), frozenset(tr.pr_targets))
    if getattr(tr, "_gdef", (None,))[0] != key:
        pr = pr_may(tr) if tr.pr_targets else {}
        res, work = {tr.entry: {}}, [tr.entry]
        while work:
            x = work.pop()
            i, out = tr.insns[x], dict(res[x])
            for y, at in [(i, x)] + ([(tr.insns[x + 2], x + 2)] if i.delayed and x + 2 in tr.insns else []):
                for w in writes(y):
                    out[w] = at
            if i.op in CALLS:
                for r in [f"r{k}" for k in range(8)] + sorted(live_after(tr, None)):
                    out.pop(r, None)
            nxt = list(tr.succ.get(x, ()))
            if i.op in LEAVES or x in tr.fall_out:
                nxt += sorted(c for c in pr.get(x, ()) if c in tr.pr_targets)
            for y in nxt:
                if y not in tr.insns:
                    continue
                new = out if y not in res else {r: d for r, d in res[y].items() if out.get(r) == d}
                if y not in res or new != res[y]:
                    res[y] = new
                    work.append(y)
        tr._gdef = (key, res)
    return tr._gdef[1].get(a, {}).get(reg)


def def_table(tr, a):
    """Targets of a `braf rN` / `jmp @rN` whose rN only an earlier block's table load gives, unchanged since:
    `mova @(T),r0; ... mov.b @(r0,r7),r7` with r7 bounded (and #15), then a copy loop, then `braf r7` (SegaRally2
    8c02f57c, 8c02f648: a memcpy's tail jump on the byte count). The index's bound comes from _widths, the base is a
    constant, the table is in the image and not written; a byte or word entry is sign-extended (an extu after the load
    would be the reaching write instead). None when anything else."""
    from .translate import R, U32, fold_p0
    i = tr.insns[a]
    d = reaching_def(tr, a, R(i.m))
    x = tr.insns.get(d) if d is not None else None
    if x is None or d not in tr.primary or x.op not in ("mov.b@r0_ld", "mov.w@r0_ld", "mov.l@r0_ld"):
        return None
    size = {"b": 1, "w": 2, "l": 4}[x.op[4]]
    if (i.op == "jmp") != (size == 4):
        return None
    c0, cm = wide_const(tr, d, "r0"), wide_const(tr, d, R(x.m))
    if (c0 is None) == (cm is None):
        return None
    base, idx = (c0, R(x.m)) if c0 is not None else (cm, "r0")
    st = tr._widths().get(d)
    if st is None:
        return None
    w, tz = st[int(idx[1:])]
    if tz < size.bit_length() - 1 or w - tz > 6:
        return None
    out = []
    for k in range(1 << max(w - tz, 0)):
        e = (base + (k << tz)) & U32
        if not tr.img.has(e, size) or any(e + j in tr.written for j in range(size)):
            return None
        v = tr.img.data[e - tr.img.base] if size == 1 else tr.img.u16(e) if size == 2 else tr.img.u32(e)
        if size < 4 and v >> (8 * size - 1):
            v -= 1 << (8 * size)
        out.append(fold_p0(v & U32) if size == 4 else (a + 4 + v) & U32)
    return tuple(out) if all(tr.local(y) for y in out) else None


def table_unsigned(tr, lo, a, reg):
    """Whether the table entry the jump at a takes from reg was zero-extended (extu.b/extu.w) after its load in
    [lo, a)."""
    from .translate import R
    uns = {}
    for p in range(lo, a, 2):
        i = tr.img.insn(p)
        o, n, m = i.op, R(i.n), R(i.m)
        if o in ("mov.b@r0_ld", "mov.w@r0_ld", "mov.b@_ld", "mov.w@_ld"):
            uns[n] = False
        elif o in ("extu.b", "extu.w") and m in uns:
            uns[n] = True
        elif o == "mov" and m in uns:
            uns[n] = uns[m]
        elif o not in ("add", "add#", "shll", "shll2", "nop"):
            from .translate import writes
            for w in writes(i):
                uns.pop(w, None)
    return uns.get(reg, False)
