"""regout_low.py: the SH-4 functions whose harness TcOut's r1..r3 (targets/dreamcast_sh4/ghidra_scripts/TcOut.java,
k 4..6) would write something into, found without Ghidra: the stamp scope "tcout_low" (targets/dreamcast_sh4/hooks.py).

Hand-written leaves hand a pointer back in a scratch register too: Dynamite Cop's 8c0af200 leaves r2 at the vertex
it read, and 8c0aef80 calls 8c0af2e0 next, which reads through that r2. TcOut writes into a harness F when
  (a) F calls g (not a tail jump: after one F's own callers read, (b)), g leaves some r1..r3 changed (core/regout
      Code.kept), and F reads it after the call before writing it (Code.walk, F's own exports live at its exits):
      meta "r_out_left" (never modelled; the mocks keep the register, the C hands it over through sh4_r), or
  (b) F leaves some r1..r3 changed and a caller reads it after calling F, through tail jumps up to the callers that
      return (TcOut.readAfter, target.json "tcout_tail_exports"): meta "r_exports", "O mask" bits 4..6, RO's three
      more words.
A superset where core/regout guesses (an unresolved call target is every callee meta.json lists).

Nearest existing: core/regout.py - its scan() is r4..r7's and walks past a tail jump (all read), which for r1..r3
would name every tail-jumping function; it is at the 400-line limit, so the tail chains live here and reuse its Code.
"""
import json
import pathlib
import sys
from collections import defaultdict

from .regout import CALLS, MAX_VISITS, R1_3, R1_7, Code, load, regs, reads, writes
from sh4translate.jumptab import sleds_of  # noqa: E402 (core/regout put the translator on the path)


class LowCode(Code):
    """Code whose walk also reads, at a call, the r1..r3 its callee reads (TcOut.lowWalk, TcSum's reads: 8c0aef80 never
    reads the r2 8c0af200 leaves; its next callee 8c0af2e0 does, param_r2). params: {entry: r1..r3 bits}, from the
    harness meta.json "params" (DP's signature, from those reads); a function without a harness, those its own walk
    from its entry reads (its callees' included, as TcSum's).
    A braf goes on into its census sled's slots (state/branch_sleds.tsv: Ghidra's flows there); any other braf (a
    compiled switch) ends the path, as regout's: counting it as reading all of r1..r7 named 47 more Dynamite Cop
    functions, and the 7 of them re-prepared made the same bytes as before."""

    def __init__(self, image, base, bodies, callees=None, params=None, sleds=None):
        super().__init__(image, base, bodies, callees)
        self.params = params or {}
        self.sleds = {b: [first + k * step for k in range(n)] for s in (sleds or {}).values()
                      for b, (first, n, step) in s.items()}

    def entry_reads(self, t):
        if t in self.params or t not in self.bodies:
            return self.params.get(t, 0)
        self.params[t] = 0                      # a cycle reads nothing more
        self.params[t] = self.walk(t, t) & R1_3
        return self.params[t]

    def succ(self, f, a, ext):
        if self.insn(a).op == "braf" and a in self.sleds:
            return [x for x in self.sleds[a] if x in ext], False
        return super().succ(f, a, ext)

    def walk(self, f, start, exit_live=0):
        ext = self.extent(f)
        if start not in ext and not self.covered(start):
            return R1_7
        seen, visits, live = {}, defaultdict(int), 0
        work = [(start, 0)]
        while work:
            a, w = work.pop()
            if a in seen and seen[a] & w == seen[a]:
                continue
            seen[a] = w & seen[a] if a in seen else w
            visits[a] += 1
            i = self.insn(a)
            if i is None or visits[a] > MAX_VISITS:
                return R1_7
            seq = [i] + ([self.insn(a + 2)] if i.delayed and self.insn(a + 2) else [])
            w = seen[a]
            for j in seq:
                live |= sum(1 << r for r in regs(reads(j)) if 1 <= r <= 7) & ~w
            for j in seq:
                if j.op not in CALLS:
                    w |= sum(1 << r for r in regs(writes(j)) if 1 <= r <= 7)
            if i.op in CALLS:
                live |= self.entry_reads(self.target(a) if i.op != "bsrf" else None) & ~w
            nx, ends = self.succ(f, a, ext)
            if ends:
                live |= exit_live & ~w
            if a in ext or start == a:
                for x in nx:
                    work.append((x, w))
        return live


def low_params(ws):
    """{entry: bits of the r1..r3 its harness meta.json "params" name} for every harness."""
    out = {}
    for m in pathlib.Path(ws).glob("harness/*/meta.json"):
        try:
            ps = json.loads(m.read_text(encoding="utf-8")).get("params") or []
        except ValueError:
            continue
        out[int(m.parent.name, 16)] = sum(1 << int(p["storage"][1]) for p in ps if p.get("storage") in ("r1", "r2", "r3"))
    return out


def scan(image, base, bodies, callees=None, params=None, sleds=None):
    """(a, b): the callers (a) and the exporters (b) of r1..r3, as addresses."""
    c = LowCode(image, base, bodies, callees, params, sleds)
    sites = {f: c.sites(f) for f in bodies}
    ret = lambda a: a + (4 if c.insn(a).delayed else 2)  # noqa: E731
    targets = lambda f, t: [g for g in ([t] if t is not None else c.callees.get(f, [])) if g in bodies]  # noqa: E731
    reads, tails = {}, []        # reads[g]: r1..r7 read after a call to g; tails: (jumper, g)
    for f, ss in sites.items():
        for a, t, tail in ss:
            for g in targets(f, t):
                if tail:
                    tails.append((f, g))
                else:
                    reads[g] = reads.get(g, 0) | c.walk(f, ret(a))
    changed = True
    while changed:              # a tail jump into g: g returns where its jumper returns (readAfter, cycles add nothing)
        changed = False
        for f, g in tails:
            if reads.get(f, 0) & ~reads.get(g, 0):
                reads[g] = reads.get(g, 0) | reads[f]
                changed = True
    exports = {g: x & ~c.kept(g) & R1_7 for g, x in reads.items() if x & ~c.kept(g) & R1_7}
    a_set = set()
    for f, ss in sites.items():
        for a, t, tail in ss:
            gs = [g for g in targets(f, t) if ~c.kept(g) & R1_3]
            read = c.walk(f, ret(a), exports.get(f, 0)) & R1_3 if gs and not tail else 0
            if any(read & ~c.kept(g) for g in gs):
                a_set.add(f)
    return a_set, {g for g, x in exports.items() if x & R1_3}


def scope(ws):
    """The addresses (8 hex digits) of the workspace's functions TcOut's r1..r3 would write into."""
    a, b = scan(*load(ws), low_params(ws), sleds_of(pathlib.Path(ws) / "state"))
    return {f"{x:08x}" for x in a | b}


if __name__ == "__main__":
    for w in sys.argv[1:]:
        a, b = scan(*load(w), low_params(w), sleds_of(pathlib.Path(w) / "state"))
        print(f"{w}: {len(a)} callers (a), {len(b)} exporters (b), {len(a | b)} in all")
