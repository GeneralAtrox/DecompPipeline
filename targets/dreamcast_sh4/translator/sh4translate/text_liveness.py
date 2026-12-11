"""Find register reads in lines of C emitted by the SH-4 translator.

Nearest existing: simplify.py - applies the rewrites that consume this analysis.
"""
from __future__ import annotations

import re

VAR = r"(?:r1[0-5]|r[0-9]|fr1[0-5]|fr[0-9]|fpul|t|mach|macl|pr)"
VARS = re.compile(rf"\b{VAR}\b")


def text_reads(lines):
    """Variables a node's C reads: every variable token except the target of a plain assignment."""
    out = set()
    for ln in lines:
        for piece in ln.split(";"):
            p = piece.strip().lstrip("{").strip()
            if p.startswith(("u32 ", "f32 ")):
                p = p[4:]
            m = re.match(rf"^({VAR}) = ", p)
            if m:
                p = p[m.end():]
            out |= set(VARS.findall(p))
    return out


def exposed_reads(lines):
    """Variables a node's C reads before it writes them: text_reads, less what an earlier unconditional plain
    assignment in the node set (a call node's delay slot `r4 = r14;` before `sq_mark(&sq, r4, ...)`). A write inside
    braces may not run, so it hides nothing."""
    out, written, depth = set(), set(), 0
    for ln in lines:
        for piece in ln.split(";"):
            p = piece.strip().lstrip("{").strip()
            if p.startswith(("u32 ", "f32 ")):
                p = p[4:]
            m = re.match(rf"^({VAR}) = ", p)
            out |= set(VARS.findall(p[m.end():] if m else p)) - written
            if m and depth == 0 and not piece.strip().startswith("{"):
                written.add(m.group(1))
            depth += piece.count("{") - piece.count("}")
    return out
