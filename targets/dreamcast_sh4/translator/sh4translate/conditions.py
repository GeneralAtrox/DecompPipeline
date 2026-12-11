"""Group and negate C conditions when structuring translated branches.

Nearest existing: structure.py - rewrites statement regions using these conditions.
"""
from __future__ import annotations

import re

IDENT = re.compile(r"^!?[A-Za-z_]\w*$")


INVERT = {"==": "!=", "!=": "==", "<": ">=", ">=": "<", ">": "<=", "<=": ">"}


def top_ops(c):
    """[(index, operator)] of the comparison and logical operators outside any parentheses in c."""
    out, depth, k = [], 0, 0
    while k < len(c):
        ch = c[k]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif depth == 0:
            two = c[k:k + 2]
            if two in ("&&", "||", "==", "!=", "<=", ">=", "<<", ">>"):
                if two not in ("<<", ">>"):
                    out.append((k, two))
                k += 2
                continue
            if ch in "<>?":
                out.append((k, ch))
        k += 1
    return out


def wrapped(c):
    """c is one parenthesised group."""
    if not (c.startswith("(") and c.endswith(")")):
        return False
    depth = 0
    for k, ch in enumerate(c):
        depth += {"(": 1, ")": -1}.get(ch, 0)
        if depth == 0 and k < len(c) - 1:
            return False
    return True


# a condition that may compare floats: an ordered float comparison is false for NaN both ways round, so its negation
# stays !(...) (== and != are each other's negation for floats too)
FLOATY = re.compile(r"\bfr\d+\b|\b(?:rdf32|u2f|f_abs|f_dn|sh4_\w+)\s*\(|\(f32\)|\d\.\d*f\b")


def neg(c):
    """The negation of condition c (an integer comparison turns around; an ordered float one does not)."""
    c = c.strip()
    if IDENT.match(c):
        return c[1:] if c.startswith("!") else "!" + c
    if c.startswith("!") and wrapped(c[1:]):
        return c[2:-1]
    if wrapped(c):
        return neg(c[1:-1])
    ops = top_ops(c)
    logic = [(k, op) for k, op in ops if op in ("&&", "||", "?")]
    if logic and len({op for _, op in logic}) == 1 and logic[0][1] != "?":
        # De Morgan: !(A && B) = !A || !B
        parts, last = [], 0
        for k, op in logic:
            parts.append(c[last:k].strip())
            last = k + 2
        parts.append(c[last:].strip())
        other = "||" if logic[0][1] == "&&" else "&&"
        return f" {other} ".join(paren(neg(x)) for x in parts)
    if len(ops) == 1 and ops[0][1] in INVERT and not (ops[0][1] in ("<", ">", "<=", ">=") and FLOATY.search(c)):
        k, op = ops[0]
        return f"{c[:k].rstrip()} {INVERT[op]} {c[k + len(op):].lstrip()}"
    return f"!({c})"


def paren(c):
    """c as an operand of && or ||."""
    return f"({c})" if any(op in ("&&", "||", "?") for _, op in top_ops(c)) else c
