"""cfgstruct's search for the cheapest layout: merged conditions, block copies and inline loop exits."""
from __future__ import annotations

from .structure import neg, top_ops
from .cfggraph import Fail, Node, SMALL_TAIL, code_lines, dominators, rpo_order
from .cfgtree import generate
from .cfglower import lower


MERGED_COND_MAX = 240


def join(a, op, b):
    """a op b (op && or ||), parenthesising an operand only when it has the other logical operator at its top."""
    def part(x):
        ops = {o for _, o in top_ops(x) if o in ("&&", "||", "?")}
        return x if not ops or ops == {op} else f"({x})"
    return f"{part(a)} {op} {part(b)}"


def merge_conditions(nodes, succ):
    """Two tests in a row with nothing between them become one test with && or || (C evaluates the second only
    when the first does not decide, as the branches did): u `if (c1) -> A else v`, v (no statements, reached from
    u alone) `if (c2) -> C else D`: when C is A, u tests c1 || c2 (to A, else D); when D is A, c1 || !c2 (to A,
    else C). Likewise through u's taken side with &&."""
    changed = True
    while changed:
        changed = False
        order, _ = rpo_order(succ)
        preds = {n: [] for n in succ}
        for u in order:
            for v in succ[u]:
                preds[v].append(u)
        for u in order:
            nu = nodes[u]
            if nu.term[0] != "cond":
                continue
            for side in (1, 0):        # 1: through u's fall-through side, 0: through its taken side
                v = succ[u][side]
                nv = nodes[v]
                if v == u or nv.term[0] != "cond" or preds[v] != [u] or code_lines(nv.stmts) or v == 0:
                    continue
                c1, c2 = nu.term[1], nv.term[1]
                other = succ[u][1 - side]
                C, D = succ[v]
                if side == 1 and C == other:
                    c, t, f = join(c1, "||", c2), other, D
                elif side == 1 and D == other:
                    c, t, f = join(c1, "||", neg(c2)), other, C
                elif side == 0 and D == other:
                    c, t, f = join(c1, "&&", c2), C, other
                elif side == 0 and C == other:
                    c, t, f = join(c1, "&&", neg(c2)), D, other
                else:
                    continue
                if len(c) > MERGED_COND_MAX:
                    continue
                nu.stmts = nu.stmts + nv.stmts
                nu.term = ("cond", c, None, None)
                succ[u] = [t, f]
                succ[v] = []
                nv.term = ("end",)
                changed = True
                break
            if changed:
                break


SEARCH_TRIES = 60
# The search's work budget, in statements read by lower()'s rounds over every attempt (deterministic, unlike a clock).
# A layout costs about the tree's size times its jumps, so a giant switch costs far more per attempt: Dragon Force
# II's 06036af8 (383 blocks, 8 KB) read 63 million in 120 s a search, and the boot stage's whole-image translate ran
# out of its time on MAGNUS (2026-12-10). Every other search measured read at most 3.3 million (Robo Pit, Saturn
# Bomberman, Dragon Force with its 17 overlays, the rest of Dragon Force II), so those layouts are unchanged; past
# the budget the cheapest layout found so far is kept.
SEARCH_WORK = 5_000_000
FLAG_COST, DOBLOCK_COST, MOVED_COST = 8, 4, 0.5


def small(n):
    """A block short enough to copy into each jump to it (at most SMALL_TAIL statements)."""
    c = code_lines(n.stmts)
    return n.id != 0 and sum(x.count(";") for x in c) <= SMALL_TAIL and not any("{" in x for x in c) and \
        n.term[0] in ("goto", "end", "cond")


def duplicate(nodes, succ, dups):
    """The graph with each block in dups copied once per jump into it (the first jump keeps the block). A loop
    header is never copied. Returns (nodes, succ, original id of each node, statements added)."""
    order, rpo = rpo_order(succ)
    reach = set(order)
    nodes, succ = list(nodes), {k: list(v) for k, v in succ.items()}
    orig = {n.id: n.id for n in nodes}
    added = 0
    for y in sorted(dups):
        edges = [(p, i) for p in order for i, v in enumerate(succ[p]) if v == y]
        if y not in reach or any(rpo[p] >= rpo[y] for p, _ in edges):
            continue
        for p, i in edges[1:]:
            c = Node(len(nodes))
            c.stmts, c.term = nodes[y].stmts, nodes[y].term
            nodes.append(c)
            succ[c.id] = list(succ[y])
            orig[c.id] = y
            succ[p][i] = c.id
            added += sum(x.count(";") for x in code_lines(c.stmts))
    return nodes, succ, orig, added


def attempt(nodes, succ, dups, inline, meter=None):
    """(cost, tree, lowering stats with targets as original block ids) of the graph with dups copied and the loop
    exits in inline written inside their loops; meter as lower() takes it."""
    nodes, succ, orig, added = duplicate(nodes, succ, dups)
    order, rpo = rpo_order(succ)
    preds = {x: [] for x in succ}
    for u in order:
        for v in succ[u]:
            preds[v].append(u)
    idom = dominators(order, rpo, preds)
    root, moved = generate(nodes, succ, order, rpo, idom, preds, orig, inline)
    st = lower(root, meter)
    st["targets"] = {orig[t] for t in st["targets"]}
    cost = FLAG_COST * st["flags"] + DOBLOCK_COST * st["doblocks"] + added + MOVED_COST * moved
    return cost, root, st


def search(nodes, succ):
    """The cheapest layout found: start with no copies and every loop exit after its loop, then add the changes
    (copy a small block / write a loop exit inside the loop) that the jumps needing a flag or a do-while(0) point
    at, one at a time, or two at a time when no single one helps, while that lowers the cost, within SEARCH_TRIES
    attempts and SEARCH_WORK."""
    dups, inl = frozenset(), frozenset()
    meter = [0]
    best = attempt(nodes, succ, dups, inl, meter)
    order, rpo = rpo_order(succ)
    preds = {n: [] for n in succ}
    for u in order:
        for v in succ[u]:
            if rpo[v] > rpo[u]:
                preds[v].append(u)
    joins = [n for n in order if len(preds[n]) >= 2 and small(nodes[n])]
    tries = 0
    seen = set()
    while tries < SEARCH_TRIES and best[0] > 0 and meter[0] <= SEARCH_WORK:
        acts = []
        tg = sorted(best[2]["targets"])
        for y in tg:
            if small(nodes[y]):
                acts += [(frozenset([y]), frozenset()), (frozenset([y]), frozenset([y]))]
            acts.append((frozenset(), frozenset([y])))
        near = [p for y in tg for p in preds[y] if p in joins]
        acts += [(frozenset([p]), frozenset()) for p in near + joins]
        acts = list(dict.fromkeys(a for a in acts if not (a[0] <= dups and a[1] <= inl)))
        combos = acts + [(a[0] | b[0], a[1] | b[1]) for k, a in enumerate(acts[:5]) for b in acts[k + 1:5]]
        improved = None
        for k, (d, i) in enumerate(combos):
            if meter[0] > SEARCH_WORK:
                break
            key = (dups | d, inl | i)
            if key in seen:
                continue
            if k == len(acts) and improved is not None:
                break               # pairs only when no single change helps
            seen.add(key)
            tries += 1
            if tries > SEARCH_TRIES:
                break
            try:
                r = attempt(nodes, succ, *key, meter)
            except Fail:
                continue
            if r[0] < best[0] and (improved is None or r[0] < improved[0][0]):
                improved = (r, key)
        if improved is None:
            break
        best, (dups, inl) = improved
    return best[1]
