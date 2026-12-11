"""The float registers that hold an arithmetic result (float_arith), where such a result must be made the reference's one
NaN at the operation itself (nan_mixed, arith_made), and the argument registers a body only saves on its own frame and
restores (saved_only). (translate.FunctionTranslator's; self as t.)"""

ARITH_OPS = frozenset(("fadd", "fsub", "fmul", "fdiv", "fmac", "fsqrt", "fsrra"))


def arith_made(i):
    """The float registers an arithmetic instruction leaves its result in (PR=0 forms; the .dr forms are the runtime's
    pair helpers, which make the reference's NaN themselves: sh4_double.h dr_set)."""
    from .translate import F
    if i.op in ARITH_OPS:
        return {F(i.n)}
    if i.op == "fipr":
        return {F(i.n + 3)}
    if i.op == "ftrv":
        return {F(i.n + k) for k in range(4)}
    return set()


def float_arith(t, a, may=False):
    """The float registers that hold an arithmetic result on every path (may: on some path) to the instruction at a (a
    delay slot included): a forward analysis from fadd, fsub, fmul, fdiv, fmac, fsqrt, fsrra, fipr and ftrv through
    register moves, the back bank's too (xfN: a pair moved to XDk, or every register at an frchg). A NaN such a result holds is, in the judge's reference, the one quiet NaN 0x7fc00000 (its
    emulator keeps no payload), where the PC's FPU makes 0xffc00000 or keeps an operand's (which operand's, when both
    are NaNs, is the C compiler's choice: MSVC and clang may differ). So wherever the bits of one can be seen (flds:
    to FPUL, then an integer register; any fmov store: the word may be read back as an integer, by the function, or
    by the judge as a callee's stack argument) they are taken as the reference holds them (f_bits)."""
    from .translate import F, fpu_writes, pair
    if t._arith_in is None:
        t._arith_in = {}
    if may not in t._arith_in:
        def step(f, i):
            o, fn = i.op, F(i.n)
            if o == "frchg":    # the banks change places, and what they hold with them
                return {("xf" if x.startswith("fr") else "fr") + x[2:] for x in f}
            g = f - (fpu_writes(i) or set())
            if arith_made(i):
                return g | arith_made(i)
            if o == "fmov" and F(i.m) in f:
                return g | {fn}
            if o == "fmov.d" or o.startswith("fmov.d@") and o.endswith("_ld"):
                bn, xn, yn = pair(i.n)
                g -= {f"{bn}{xn}", f"{bn}{yn}"}     # (fpu_writes names no xf register: they are the runtime's)
                if o == "fmov.d":
                    bm, xm, ym = pair(i.m)
                    return g | {f"{bn}{x}" for x, y in ((xn, xm), (yn, ym)) if f"{bm}{y}" in f}
            return g

        def node(f, a):
            i = t.insns[a]
            slot = t.insns.get(a + 2) if i.delayed else None
            if slot:
                f = step(f, slot)
            if i.op in ("bsr", "bsrf", "jsr"):
                return f - {"fr0"}      # a callee hands back fr0 only
            return step(f, i)
        fin = {t.entry: frozenset()}
        work = [t.entry]
        while work:
            x = work.pop()
            out = frozenset(node(set(fin[x]), x))
            for y in t.succ.get(x, ()):
                if y not in t.insns:
                    continue
                old = fin.get(y)
                new = out if old is None else old | out if may else old & out
                if new != old:
                    fin[y] = new
                    work.append(y)
        t._arith_in[may] = fin, step
    fin, step = t._arith_in[may]
    if a in fin:
        return set(fin[a])
    if a - 2 in fin and a - 2 in t.insns and t.insns[a - 2].delayed:
        return step(set(fin[a - 2]), t.insns[a - 2])
    return set()


def bit_sources(i):
    """The float registers whose bits an instruction hands to where they can be seen as an integer: flds (FPUL) and
    every fmov store (a word of memory; of a pair, XDk's xf registers by name)."""
    from .translate import F, pair
    o = i.op
    if o == "flds":
        return {F(i.n)}
    if o.startswith("fmov.s@") and o.endswith("_st"):
        return {F(i.m)}
    if o.startswith("fmov.d@") and o.endswith("_st"):
        b, x, y = pair(i.m)
        return {f"{b}{x}", f"{b}{y}"}
    return set()


def nan_mixed(t):
    """Whether some flds or fmov store takes a register that holds an arithmetic result on one path to it and a
    moved value (a loaded word, a parameter: its NaN keeps its payload in the reference) on another. No one choice
    at that instruction is right for both, so such a function makes the reference's NaN at each arithmetic
    operation instead (emit_insn: f_nan after it), and the instruction takes the bits as they are."""
    if getattr(t, "_nan_mixed", None) is None:
        t._nan_mixed = any(bit_sources(i) & (float_arith(t, a, True) - float_arith(t, a))
                           for a, i in t.insns.items() if bit_sources(i))
    return t._nan_mixed


def saved_only(t, reg):
    """Whether the value reg (r4..r7, fr4..fr11) holds at entry is only pushed on the own frame (`mov.l rN,@-r15`,
    `fmov.s frN,@-r15`) and popped back into it: no other instruction reads it, no call or tail jump hands it on.
    Hand-written library code saves argument registers it uses as scratch so (Dynamite Cop 8c0ad50c, a 64-bit
    divide: r2..r4; Tech Romancer 8c238184: fr10, fr11). The judge compares no word of the own frame and no r4..r7
    or fr4..fr11 at exit, so such a value is never seen: any start value gives the same compared results. A body
    with returns into it (pr_targets) is not followed: False."""
    from .translate import F, R, reads, writes
    if t.pr_targets:
        return False
    calls = ("bsr", "bsrf", "jsr", "bsrl", "jmp", "braf")

    def push(i):
        return i.op in ("mov.l@-_st", "fmov.s@-_st") and R(i.n) == "r15" and (
            R(i.m) if i.op == "mov.l@-_st" else F(i.m)) == reg

    def pop(i):
        return i.op in ("mov.l@+_ld", "fmov.s@+_ld") and R(i.m) == "r15" and (
            R(i.n) if i.op == "mov.l@+_ld" else F(i.n)) == reg

    def step(held, i):
        """(held after i, or None: the entry value is read otherwise)."""
        if held and reg in reads(i) and not push(i):
            return None
        if pop(i):
            return True     # (whatever was pushed: the entry value, or a value no read here is allowed to see)
        return held and reg not in writes(i)

    seen, work = {t.entry: True}, [t.entry]
    while work:
        x = work.pop()
        i = t.insns[x]
        held = seen[x]
        # a call that hands reg on (call_reads: the registers its emitted TcArgs take, what the judge compares) sees
        # the value; one that does not leaves reg the callee's (held no longer): only a pop brings the entry value back
        # (a library thunk saving fr0..fr15 around `jsr @r4`: every game's 8c156634-style FPU-saving call)
        passed = i.op in ("bsr", "bsrf", "jsr", "bsrl") and reg not in t.call_reads.get(x, (reg,))
        # (a jmp/braf whose decided targets are all code of the body is a jump inside it, not a hand-on: Toy
        # Commander 8c067e88's `jmp @r3` to its aligned-copy part, which saves r5, r6 and pops them before rts)
        inside = i.op in ("jmp", "braf") and t.dec_used.get(x) and all(t.local(y) for y in t._targets(t.dec_used[x]))
        if held and ((i.op in calls and not passed and not inside) or x in t.fall_out
                     or (i.op in ("bra", "bt", "bf", "bt/s", "bf/s") and not t.local(i.ea))):
            return False
        for y in [i] + ([t.insns[x + 2]] if i.delayed and x + 2 in t.insns else []):
            held = step(held, y)
            if held is None:
                return False
        if passed:
            held = False
        for y in t.succ.get(x, ()):
            if y in t.insns and held and not seen.get(y):
                seen[y] = True
                work.append(y)
            elif y in t.insns and y not in seen:
                seen[y] = held
                work.append(y)
    return True


FRAME_ST = ("mov.l@-_st", "mov.l@_st", "mov.l@disp_st")
FRAME_LD = ("mov.l@+_ld", "mov.l@_ld", "mov.l@disp_ld")


def fpscr_spill(t, i, may):
    """fpscr_free with meta fpscr_state: i stores an FPSCR copy (a register in may) to the own frame (r15), which the
    judge does not compare; it comes back by an lds fpscr_restore allows (Dynamite Cop 8c0da934, 8c0b463c)."""
    from .translate import R
    return t.sig.fpscr_state and i.op in FRAME_ST and R(i.n) == "r15" and R(i.m) in may and R(i.m) != "r15"


def fpscr_restore(t, i, c, rounds):
    """fpscr_free with meta fpscr_state: `lds Rm,FPSCR` of a value the runtime's FPSCR can take as the SH-4 does: a
    word popped from the own frame just before (the FPSCR a sts saved there), or a constant that sets neither SZ nor
    PR and, where the function rounds, has the RM and DN the oracle runs with (0x00040001, TcOracle; the runtime takes
    RM and DN from the vectors, not from an lds)."""
    from .translate import R, writes
    if not t.sig.fpscr_state:
        return False
    m = R(i.m)
    if m in c:
        return not c[m] & 0x00180000 and (not rounds or c[m] & 0x00040003 == 0x00040001)
    b = i.addr - 2
    for _ in range(4):
        x = t.insns.get(b)
        if x is None or x.delayed or x.op in ("bt", "bf") or b in t.pr_targets:
            return False
        if m in writes(x):
            return x.op in FRAME_LD and R(x.m) == "r15"
        b -= 2
    return False


def fpu_quiet_after(t, a):
    """fpscr_free with meta fpscr_state: no instruction reachable after the one at a (an lds of FPSCR) is an FPU one whose
    meaning FPSCR's modes change (fmov, arithmetic, conversions, mode swaps; flds/fsts move bits only). The runtime then takes
    any value an lds loads (sh4_lds_fpscr: compared at exit and at calls), though the translator does not know its PR or SZ
    (NFL 2K 8c0670e8 sets FPSCR from its parameter; SegaRally2 8c0ceefc restores the caller's modes before its rts)."""
    seen, work = set(), [a]
    while work:
        x = work.pop()
        i = t.insns.get(x)
        if i is None or x in seen:
            continue
        seen.add(x)
        if x != a and i.op.startswith("f") and i.op not in ("flds", "fsts"):
            return False
        work += list(t.succ.get(x, ())) + ([x + 2] if i.delayed else [])
    return True


def fpscr_pool_word(t, m, c):
    """The word an `lds.l @Rm+,FPSCR` loads where Rm is a constant address inside the binary's code (a mova of the
    function's own table: NFL 2K 8c0683f0) that the program does not write, else None."""
    from .translate import U32
    a = c.get(m)
    if a is None or any((a + k) & U32 in t.written for k in range(4)):
        return None
    try:
        return t.img.u32(a)
    except Exception:   # (outside the image)
        return None


SCRATCH_FR = frozenset(f"fr{k}" for k in range(1, 12))


def fr_after_call(t):
    """{call node: the fr1..fr11 some path from its return reads before writing} (a backward liveness over the body).
    A mocked callee may leave them changed: with the judge's mock_junk the oracle puts its junk there and the
    runtime's tc_call the same junk in sh4_fr (tc_strict.h tcs_scratch, by the callee's mask); without it, the values
    the function had. So such a register is handed to the runtime before the call and read back after it (Dynamite
    Cop 8c064d9c tests fr4 after its call when the call returned 0). A later call does not kill them: a callee that
    preserves fr4 hands the earlier call's value on, so the runtime's copy must stay live across it."""
    from .translate import reads, writes
    if getattr(t, "_fr_after", None) is not None:
        return t._fr_after
    calls = ("bsr", "bsrf", "jsr", "bsrl")
    cal = t.sig.callees or {}

    def eff(x):
        i = t.insns[x]
        rd, wr = set(reads(i)), set(writes(i))
        if i.delayed and x + 2 in t.insns:
            s = t.insns[x + 2]
            rd |= reads(s) - wr
            wr |= writes(s)
        if i.op in calls:
            # the float arguments the callee reads (meta callees "regs"): an earlier callee's output handed on (SA2
            # STG13 8c501d4c: 8c50181c leaves fr5, fr7, fr9, fr11 for 8c118ca8; read stale, the mock_junk run failed)
            d = (t.dec_used.get(x) or (None,)) if i.op in ("jsr", "bsrf") else ("const", i.ea)
            rd |= {r for r in cal.get(d[1], ()) if r.startswith("fr")} if d[0] == "const" else set()
        return rd & SCRATCH_FR, wr & SCRATCH_FR, i.op in calls

    effs = {x: eff(x) for x in t.insns}
    live = {x: frozenset() for x in t.insns}
    changed = True
    while changed:
        changed = False
        for x in sorted(t.insns, reverse=True):
            rd, wr, call = effs[x]
            out = set().union(*(live.get(y, frozenset()) for y in t.succ.get(x, ())))
            new = frozenset(rd | (out - wr))
            if new != live[x]:
                live[x], changed = new, True
    t._fr_after = {x: set().union(*(live.get(y, frozenset()) for y in t.succ.get(x, ())))
                   for x, (_, _, call) in effs.items() if call}
    return t._fr_after
