"""Structured C for any reducible control flow: the "struct" pass's second method, for the functions whose goto
shapes the pattern rewrites (structure.py) do not all fit.

The body's statements are cut into basic blocks (at the labels gotos name; a block ends at a goto, a conditional
goto, a switch over a jump table, or a return), and the graph is laid out by its dominator tree (Ramsey, "Beyond
Relooper", ICFP 2022):

  - a loop header's code is a `for (;;)` around the loop; a jump back to it is a `continue`;
  - a block reached by forward jumps from two places (a join), or one that leaves a loop, comes after the code of
    the block that dominates it (after the loop it leaves), and a jump to it is an exit to there;
  - a block with one way in is written where that jump is.

An exit to where control goes anyway disappears. The rest become, in this order of preference:
  `if (c) { A } else { rest }` for a forward skip out of nested ifs; `break` when the innermost loop or switch
  ends right where the exit goes (or `continue` to the innermost loop); a copy of the code there when it is at
  most 3 statements ending in a return; a `do { ... } while (0);` that the exit breaks out of; and as a last resort
  a flag (`fl_ = K; break;`, then `if (fl_ == K)` after the loop) for a jump out of more than one loop.
A jump-table switch becomes a C `switch` whose cases hold the code of their targets.

Every statement of the input appears exactly once (or, for a tail copy, also in the copy), in the same order along
every path. Irreducible flow, or any shape this module does not model, returns None (the caller keeps its own form).
"""
from __future__ import annotations

from .structure import GOTO_ANY
from .cfggraph import (  # noqa: F401  (re-exported: the module's names before the split)
    CASE, Fail, IFOPEN, Node, SMALL_TAIL, build_graph, code_lines, dedent, dominates, dominators, one_group, op_ends,
    parse_items, rpo_order, switch_op)
from .cfgtree import (  # noqa: F401  (re-exported: the module's names before the split)
    S, breakable, breaks_out, constructs_in, follows, generate, has_jump_to, if_push, jumps_in, landing, splice,
    splice_targets, subs, tail_at, tail_clean, walk)
from .cfglower import (  # noqa: F401  (re-exported: the module's names before the split)
    direct_brk, direct_cnt, ends, has_side_effects, is_comment, lower, render, shape_loops, single_break, tidy)
from .cfgsearch import (  # noqa: F401  (re-exported: the module's names before the split)
    DOBLOCK_COST, FLAG_COST, MERGED_COND_MAX, MOVED_COST, SEARCH_TRIES, SEARCH_WORK, attempt, duplicate, join,
    merge_conditions, search, small)


def structure_cfg(lines):
    """The body lines (4-space base indent) without gotos, or None when the flow is irreducible or not modelled."""
    import os
    from . import structure as _st
    if os.environ.get("SH2_CFG_DUMP"):
        d = os.environ["SH2_CFG_DUMP"]
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, f"{getattr(_st, 'CURRENT', 'x')}.txt"), "w") as f:
            f.write("\n".join(lines) + "\n")
    n = [0]

    def fresh():
        n[0] += 1
        return f"L_s{n[0]}"
    try:
        items = []
        parse_items(lines, "    ", items, fresh)
        nodes, succ, _ = build_graph(items)
        merge_conditions(nodes, succ)
        root = search(nodes, succ)
        tidy(root)
        shape_loops(root)
        out = render(root, "    ", [])
    except Fail as e:
        if os.environ.get("SH2_CFG_LOG"):
            with open(os.environ["SH2_CFG_LOG"], "a") as f:
                f.write(f"{getattr(_st, 'CURRENT', '?')} {e}\n")
        return None
    if any(GOTO_ANY.search(x) for x in out):
        return None
    return out
