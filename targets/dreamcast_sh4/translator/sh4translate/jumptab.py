"""The targets of a computed jump (`braf rN`, `jmp @rN`) that the code itself or the census gives, for
FunctionTranslator._decide (translate.py; the bounded tables of resolve_table and gconst.def_table come first there).

- sled_table: an unbounded branch sled the census recorded (DP's TcSled, state/branch_sleds.tsv): `shll2 rN; braf rN`
  into 4-byte slots with no mask and no compare (Dynamite Cop's clipping routines, 8c0ae760: the index is a clip code
  a helper leaves in r9). Nothing in the code bounds the index, so no table came out of it and the jump went out as a
  computed tail call to the slot's address, where the original runs on inside its own body. The record gives the
  extent: the jump is a switch over the slots, and an index outside them stops the run (sled_stop) instead of
  running whatever follows.
- loaded_table, width_table, bra_run: the tables the code bounds by itself (moved here from translate.py).
- call_widths: what a call does to the bounds width_table works from.
"""
import pathlib


def sleds_of(state):
    """{function entry: {braf address: slots}} of the census's branch_sleds.tsv in the workspace's state folder
    (function, braf, first slot, slots, bytes added); empty without the file (a census from before TcSled)."""
    out = {}
    f = pathlib.Path(state) / "branch_sleds.tsv" if state else None
    for ln in f.read_text(encoding="utf-8").splitlines() if f and f.is_file() else ():
        p = ln.split("\t")
        if len(p) >= 4:
            fn, braf, first, n = int(p[0], 16), int(p[1], 16), int(p[2], 16), int(p[3])
            if first != braf + 4:
                raise ValueError(f"branch_sleds.tsv: the sled of the braf at {braf:08x} starts at {first:08x}")
            out.setdefault(fn, {})[braf] = n
    return out


def sled_table(tr, a):
    """The slots of the census's sled at the braf a (FunctionTranslator.sleds), or None when it recorded none there.
    Every slot is code of the body (TcSled took them into it): anything else is a census fault, reported."""
    from .translate import U32, TranslateError
    n = tr.sleds.get(a)
    if not n:
        return None
    out = tuple((a + 4 + 4 * k) & U32 for k in range(n))
    bad = [t for t in out if not (tr.local(t) and tr.img.has(t, 4))]
    if bad or tr.img.insn(a).op != "braf":
        raise TranslateError(f"the census's branch sled at {a:08x} ({n} slots) is not a braf into this body"
                             + (f": slot {bad[0]:08x} is outside it" if bad else ""))
    return out


def sled_stop(tr, a):
    """The lines for an index outside the census's sled at a, when the sled is what decided the jump (a table the
    code bounds by itself keeps its own form): the original has no such run (the oracle draws none: TcSledRun), so
    the C stops there, loudly, rather than calling the address the index would give. Else no lines."""
    if a not in tr.sleds or tr.resolve_table(a) or width_table(tr, a):
        return []
    return [f"@SYNC_OUT:{a}@", "tc_halt();"]


def call_widths(tr, x, s):
    """The widths (FunctionTranslator._widths) after the call at x returns, from the widths s at it: r0 is the
    callee's result, and so is every register DP's records say the callee leaves changed: the r8..r14 its mocked
    call moves (meta "r_live", TcLive; gconst.live_after) and the r4..r7 a callee hands back (meta "r_out", TcOut).
    Kept as they were, a `mov #0,r9` before the clip-code helper made the sled index after it a constant 0, and the
    sled a table of its first slot alone (Dynamite Cop 8c0ae760)."""
    from .gconst import live_after
    i = tr.img.insn(x)
    d = tr.dec_used.get(x)
    tgt = i.ea if i.op == "bsr" else d[1] if d and d[0] == "const" else None
    lost = {0} | {int(r[1:]) for r in set(live_after(tr, tgt)) | set(tr.sig.r_out)}
    return tuple((32, 0) if k in lost else w for k, w in enumerate(s))

def loaded_table(tr, a):
    """Targets of a `jmp @rN` whose rN its own block loads with `mov.l @(r0,rB),rN` from a table at a constant rB
    that the program does not write, r0 bounded by _widths to at most 16 words (an SDK dispatcher in every game:
    `mov #0/#1,r14; shll2 r0; mov.l @(r0,r1),r0; jmp @r0` into its own body: ESPN 8c1a7e48, GigaWing 8c12fe0c,
    NFL 2K 8c03b6ec). None when anything else."""
    from .translate import R, U32, fold_p0, writes
    reg = R(tr.img.insn(a).m)
    b = a - 2
    for _ in range(8):
        x = tr.insns.get(b)
        if x is None or x.delayed or x.op in ("bt", "bf") or b in tr.pr_targets:
            return None
        if reg in writes(x):
            break
        b -= 2
    else:
        return None
    if x.op != "mov.l@r0_ld" or R(x.n) != reg:
        return None
    base, st = tr.reg_const(b, R(x.m)), tr._widths().get(b)
    if base is None or st is None:
        return None
    w, tz = st[0]
    if tz < 2 or w - tz > 4:
        return None
    words = [(base + (k << tz)) & U32 for k in range(1 << max(w - tz, 0))]
    if any(not tr.img.has(t, 4) or any(t + j in tr.written for j in range(4)) for t in words):
        return None
    return tuple(fold_p0(tr.img.u32(t)) for t in words)

def width_table(tr, a):
    """Targets of a braf into the code after it whose offset the code before it bounds (hand-written asm: `and #7,r0; shll2 r0; braf
    r0` jumps into a run of bra's; PS2 8c189000 shifts flag bits into r9 by rotcl in a local subroutine, then `shll2 r9; braf r9`). A
    forward pass from the entry values each register by its bit width and its known-zero low bits (a local subroutine's rts returns to
    its own call; a mocked callee changes r0 and what call_widths lists); the targets are a + 4 + (k << tz) below 1 << w. None when that is more than 64 targets
    or one is no code of the body."""
    from .translate import R, U32
    reg = int(R(tr.img.insn(a).m)[1:])
    st = tr._widths().get(a)
    if st is None:
        return None
    w, tz = st[reg]
    n = 1 << max(w - tz, 0)
    if n > 64:
        return None
    out = tuple((a + 4 + (k << min(tz, 31))) & U32 for k in range(n))
    if tz == 2 and not all(tr.local(t) for t in out):
        bra_run(tr, out)
    return out if all(tr.local(t) and tr.img.has(t, 2) for t in out) else None


def bra_run(tr, slots):
    """The case slots of a `shll2 rN; braf rN` table that the body misses (Ghidra cannot see where a braf on a flag word goes, so the
    slots and the cases they `bra` to are code in no function: Spawn 8c0703ba's clip table at 8c070d3a, `nop nop`, then `bra X; nop`
    six times, the cases up to 8c070e5f). When every missing slot is two nops, or a `bra` with a nop in its slot to code of the body or
    to code below the next body address after the run, and no other function's entry lies in what is missing, that code is body too
    (tr.ranges, as the catalog's own ranges are)."""
    miss = [t for t in slots if not tr.local(t)]
    if not miss or not tr.local(slots[-1] + 4) or miss != list(slots[len(slots) - len(miss):]):
        return
    lo, tops = miss[0], []
    for t in miss:
        if not tr.img.has(t, 4):
            return
        i, j = tr.img.insn(t), tr.img.insn(t + 2)
        if i.op == "nop" and j.op == "nop":
            continue
        if i.op != "bra" or j.op != "nop" or not tr.img.has(i.ea, 2):
            return
        if not tr.local(i.ea):
            tops.append(i.ea)
    hi = max(tops + [slots[-1] + 4])
    while not tr.local(hi) and hi - lo < 0x800:
        hi += 2
    if not tr.local(hi) or any(lo <= e < hi for e in tr.entries if e != tr.entry):
        return
    if any(not tr.local(i.ea) and not lo <= i.ea < hi for i in (tr.img.insn(t) for t in miss if tr.img.insn(t).op == "bra")):
        return
    a = lo
    while a < hi:
        if tr.local(a):
            a += 2
            continue
        e = a
        while e < hi and not tr.local(e):
            e += 2
        if not tr.img.has(a, e - a):
            return
        tr.ranges.append((a, e))
        a = e
