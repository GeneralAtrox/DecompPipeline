"""The slice judge's vectors: the starting mix, pointer repair, and edge-value vectors, chosen by running the
ORIGINAL code in xbref. The idea is the Dreamcast judge's (TcRepair, TcBoundPass); the x86 side is written fresh.

Starting mix: 12 vectors per function, seeded by its address: each register, stack word and scripted result is a
pointer into the scratch region, a small number, a random word, an edge value or a float; four corner vectors.
Repair: a vector that faults on memory outside the regions is changed, not dropped. The faulting operand's base (or
index) is traced to the input it came from (Machine provenance) and that input becomes a scratch pointer (or a small
index): a register, a stack word, a scripted result, or a memory word, which is written as a poke (P line), so a
global the function reads a pointer from is set the same way (the "global hint"). Up to MAX_REPAIRS rounds.
Edges: every kept vector proposes inputs that would reach an edge no kept vector has reached (edges.py); a proposal
is kept when its run is valid and does reach a new edge. While instructions stay unreached, up to EXTRA_ROUNDS more
starting mixes are tried and kept on the same rule. Every executor (the C runner, Ghidra, xbref) then runs the
same written vectors: choosing them decides nothing about a verdict.
"""
import collections
import random
import re
import struct

from . import fpu, ops_bits, ops_int, ops_mmx, ops_more, ops_sse, x87  # noqa: F401  (register the handlers)
from .machine import ENTRY_ESP, M32, SCR_BASE, SCR_SIZE, STK_SIZE, Fault, Vec

PTR_LO, PTR_N = SCR_BASE + 0x1000, 0x1000  # pointers are PTR_LO + 4k: 4 KB below and 44 KB above stay in the region
EDGES = (0, 1, 0x7FFFFFFF, 0x80000000, 0xFFFFFFFF, 0xFF, 0x100, 0xFFFF, 0x10000, 0x7F, 0x80, 0x8000)
FLOATS = struct.unpack("<24I", struct.pack("<24f", 0.0, -0.0, 1.0, -1.0, 0.5, 2.0, 3.0, 100.0, 1e-3, 1e10, -7.25,
                                           65536.0, 2147483648.0, 4294967296.0, -2147483904.0, 0.1, 255.5, 1e-40,
                                           -0.75, 1.5, 16777216.0, 16777217.0, 3.4e38, -1e-20))
NVEC, FBITS = 12, (0, 2, 4, 6, 7, 11)
MAX_REPAIRS, GEN_STEPS, MAX_RUNS, MAX_KEEP, STEP_BUDGET, MAX_DEPTH, EXTRA_ROUNDS = 12, 4000, 260, 48, 500000, 4, 3


def _value(r, kind):
    if kind == "P":
        return PTR_LO + 4 * r.randrange(PTR_N)
    if kind == "S":
        return r.randrange(16)
    if kind == "F":
        return r.choice(FLOATS)
    return r.choice(EDGES) if kind == "E" else r.getrandbits(32)


def mem_image():
    r = random.Random(0x5842)
    words = [_value(r, r.choice("PPPPPPPSSSSSRRRRRREFFF")) for _ in range(SCR_SIZE // 4)]
    stack = [0xA5000000 | 4 * i for i in range(STK_SIZE // 4)]  # painted: a stale stack word is recognisable
    return struct.pack("<%dI" % (len(words) + len(stack)), *words, *stack)


def base_vectors(seed, n=NVEC, xmm=False, fp=False):
    r = random.Random(seed)
    out = []
    for i in range(n):
        reg_k = {0: "P", 1: "S", 2: "P", 3: "S"}.get(i)
        stk_k = {0: "P", 1: "S", 2: "S", 3: "P"}.get(i)
        regs = [_value(r, reg_k or r.choice("PPPPSSSRRE")) for _ in range(7)]
        flags = sum((r.getrandbits(1)) << b for b in FBITS)
        stack = [_value(r, stk_k or r.choice("PPPPSSSRREF")) for _ in range(16)]
        rets = [_value(r, r.choice("PPSRE")) for _ in range(8)]
        out.append(Vec(regs, flags, stack, rets))
    if xmm:
        rx = random.Random(seed ^ 0x584D4D)
        for v in out:
            v.xmm = [_value(rx, rx.choice("FFFFFFFR")) for _ in range(32)]
    for i, v in enumerate(out if fp else ()):  # an x87 function: a control word per vector, an empty stack
        v.fpu = [fpu.CWS[i % len(fpu.CWS)], []]
    return out


def apply(v, mut):
    slot, value = mut
    if slot[0] == "r":
        v.regs[slot[1]] = value
    elif slot[0] == "k":
        v.rets[slot[1]] = value
    elif slot[0] == "x":
        v.xmm[slot[1]] = value
    else:
        for i in range(slot[2] if len(slot) > 2 else 4):
            v.pokes[slot[1] + i] = value >> (8 * i) & 0xFF


def mem_operands(ins):
    if ins.mn in ("movs", "cmps"):
        return [("m", 6, None, 1, 0, 32), ("m", 7, None, 1, 0, 32)]
    if ins.mn in ("stos", "scas"):
        return [("m", 7, None, 1, 0, 32)]
    if ins.mn == "lods":
        return [("m", 6, None, 1, 0, 32)]
    return [o for o in ins.ops if isinstance(o, tuple) and o[0] == "m"]


def repair(m, f, r, seen):
    """The input change that moves the faulting access into the scratch region, or None."""
    if f.kind is None or f.addr is None:
        return None
    for o in mem_operands(m.ins):
        base, index = o[1], o[2]
        ea = m.ea(o)
        if (f.addr - ea) & M32 >= 64:
            continue
        rest = (ea - (m.r[base] if base is not None else 0)) & M32
        rest -= (rest >> 31) << 32
        g = m.org[base] if base is not None and base != 4 else None
        gi = m.org[index] if index is not None else None
        if g and -0x1000 <= rest <= 0x8000 and seen[g[0]] < 3:
            seen[g[0]] += 1
            return g[0], (PTR_LO + 4 * r.randrange(PTR_N) - g[1]) & M32
        if gi and seen[gi[0]] < 2:
            seen[gi[0]] += 1
            return gi[0], (r.randrange(4) - gi[1]) & M32
    return None


def norm(why):
    return re.sub(r" at [0-9a-f]{8}", "", why)


def attempt(m, fn, v, r, stats):
    """Run v, repairing it in place; True when the run is valid (m then holds its goals and proposals)."""
    seen = collections.Counter()
    for _ in range(MAX_REPAIRS + 1):
        try:
            m.run(fn, v, GEN_STEPS)
            return True
        except Fault as f:
            if f.kind == "fstack" and v.fpu is not None:  # an x87 value the function expects: from a callee, or at entry
                if m.fcall is not None:
                    fn.fdelta[m.fcall], fn.fguess = 1, True
                    stats["float results guessed"] += 1
                    continue
                if not m.calls and len(v.fpu[1]) < 8:
                    v.fpu[1].append(x87.from_ieee(r.choice(FLOATS), x87.F32)[0])
                    stats["x87 entry values added"] += 1
                    continue
            mut = repair(m, f, r, seen)
            if f.kind == "fcw" and seen["fcw"] < 3:  # a control word read from an input: give it a usable one
                seen["fcw"] += 1
                mut = m.mutation(m.ins.ops[0], r.choice(fpu.CWS))
            if mut is None:
                stats["why: " + norm(f.why)] += 1
                return False
            apply(v, mut)
            stats["repairs"] += 1
    stats["why: repair rounds used up"] += 1
    return False


def generate(m, fn, seed, pool=False, xmm=False, fp=False):
    """(vectors, stats) for one function. pool: keep every valid candidate and try more (the planted-fault check's
    "could any vector see it" measure), instead of only those that reach a new edge."""
    r = random.Random(seed ^ 0x9E3779B9)
    covered, kept, tried, stats = set(), [], collections.Counter(), collections.Counter()
    queue, reached = collections.deque(), set()
    max_runs, max_keep = (600, 240) if pool else (MAX_RUNS, MAX_KEEP)
    m.probe, m.covered, m.spent, fn.guess = True, covered, 0, True

    def consider(v, depth):
        stats["runs"] += 1
        if not attempt(m, fn, v, r, stats):
            return
        new = m.goals - covered
        if depth and not new and not pool:
            return
        covered.update(m.goals)
        reached.update(m.hit)
        kept.append(v)
        stats["base" if not depth else "edge"] += 1
        for key, mut in m.sugg:
            queue.append((v, key, mut, depth + 1))

    base = base_vectors(seed, NVEC + (48 if pool else 0), xmm, fp)
    for v in base:
        consider(v, 0)
    for extra in range(EXTRA_ROUNDS + 1):
        while queue and stats["runs"] < max_runs and len(kept) < max_keep and m.spent < STEP_BUDGET:
            v, key, mut, depth = queue.popleft()
            if (key in covered and not pool) or tried[key] >= 6 or depth > MAX_DEPTH:
                continue
            tried[key] += 1
            w = v.copy()
            apply(w, mut)
            consider(w, depth)
        if len(reached) == len(fn.insns) or extra == EXTRA_ROUNDS or stats["runs"] >= max_runs or pool:
            break
        for v in base_vectors(seed + 0x51ED0000 * (extra + 1), NVEC, xmm, fp):
            consider(v, 1)
    m.probe, fn.guess = False, False
    if fn.fguess:  # a float result was guessed after some vectors were kept: keep those still valid with it
        ok = []
        for v in kept:
            try:
                m.run(fn, v, GEN_STEPS)
                ok.append(v)
            except Fault:
                stats["dropped after a float-result guess"] += 1
        kept = ok
    stats["goals"] = len(covered)
    if not kept:  # nothing valid: the starting vectors go to the answer key anyway, which says why
        kept = base[:NVEC]
    for v in kept:
        assert all(not ENTRY_ESP <= a < ENTRY_ESP + 4 for a in v.pokes), "a poke on the return address"
    return kept, stats
