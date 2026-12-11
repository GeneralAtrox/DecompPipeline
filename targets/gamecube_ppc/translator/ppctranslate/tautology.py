"""Integer tests whose value never changes: the game's own, translated faithfully, that clang -Wall -Werror (the judge's
clang, core/ccdriver.Clang.FLAGS) rejects and MSVC /W4 does not. The batch-20261210 GameCube judge pass:
- -Wtautological-compare, self-comparison: CodeWarrior's __div2u / __div2i / __mod2u clear XER[CA] with
  `addic r7,r7,0` (the carry of r7 + 0 is r7 + 0 < r7, always 0); Wind Waker 802bff48 has `cmplw r3,r3`.
- -Wtautological-overlap-compare: a dead second test, `cmpwi r0,4; bne L; cmpwi r0,5; beq M` (Wind Waker 80102398)
  merged by cfgstruct.merge_conditions into `r0 != 4u || r0 != 5u`.
- -Wtautological-negation-compare: `c && !c` from the same merge.
The IR folds such a test to its constant (expr.compare / expr.logic: the same value, and the branch it decides becomes
a plain jump, passes.fold_branches); the text merge keeps the two tests apart instead (the original's two branches).
Neither changes a value: only operands with no guest-memory load are folded (a load is a guest access).
"""
from __future__ import annotations

import re

OPS = {"<": lambda x, y: x < y, "<=": lambda x, y: x <= y, ">": lambda x, y: x > y, ">=": lambda x, y: x >= y,
       "==": lambda x, y: x == y, "!=": lambda x, y: x != y}


def _wrap(v, bits, signed):
    v &= (1 << bits) - 1
    return v - (1 << bits) if signed and v >> (bits - 1) else v


def pair_value(op1, c1, logic, op2, c2, bits=32, signed=False):
    """(x op1 c1) logic (x op2 c2) over every x of the comparison's type: 0 or 1 when it never changes, else None.
    Each test changes value only at its constant, so x at the type's ends and at each constant +-1 sees every piece."""
    lo, hi = (-(1 << (bits - 1)), (1 << (bits - 1)) - 1) if signed else (0, (1 << bits) - 1)
    c1, c2 = _wrap(c1, bits, signed), _wrap(c2, bits, signed)
    pts = {lo, hi} | {_wrap(c + d, bits, signed) for c in (c1, c2) for d in (-1, 0, 1)}
    f1, f2 = OPS[op1], OPS[op2]
    seen = {(f1(x, c1) and f2(x, c2)) if logic == "&&" else (f1(x, c1) or f2(x, c2)) for x in pts}
    return int(seen.pop()) if len(seen) == 1 else None


# a rendered single test: an operand (a name, optionally cast) against an integer literal (expr.lit's forms)
_TEST = re.compile(r"^(?P<x>(?:\([su](?:8|16|32)\))?[A-Za-z_]\w*) (?P<op>==|!=|<=|>=|<|>) "
                   r"(?P<c>-?\d+u?|0x[0-9a-f]+u|\(-2147483647 - 1\))$")


def _test(c):
    m = _TEST.match(c.strip())
    if not m:
        return None
    t = m.group("c")
    unsigned = t.endswith("u")
    v = -0x80000000 if t.startswith("(") else int(t.rstrip("u"), 0)
    return m.group("x"), m.group("op"), v, unsigned


def text_constant(a, logic, b, neg):
    """True when C text `a logic b` (two rendered tests) always gives the same value: one test and its negation
    (neg: structure.neg), or two literal tests of one operand whose pair never changes. Keeping the tests apart is
    always exact, so a doubtful case answers False only when the pair can change."""
    if b.strip() == neg(a).strip() or a.strip() == neg(b).strip():
        return True
    ta, tb = _test(a), _test(b)
    if not ta or not tb or ta[0] != tb[0] or ta[3] != tb[3]:
        return False
    return pair_value(ta[1], ta[2], logic, tb[1], tb[2], 32, not ta[3]) is not None
