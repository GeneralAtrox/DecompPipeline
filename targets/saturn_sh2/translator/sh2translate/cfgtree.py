"""cfgstruct's tree: the structured statements generated from the graph, and the helpers that walk them."""
from __future__ import annotations

from .cfggraph import Fail, SMALL_TAIL, code_lines, dominates, op_ends


# ----------------------------------------------------------------------------------------------------- the tree

class S:
    """A statement of the structured tree. k: ops (a = lines), if (c, a, b), loop (x = header, a; c = shape),
    block (x = node it is followed by, a; c = True when written as do { } while (0)), switch (x = (prefix, suffix),
    a = [(values, body)]), jump (x = target: ("exit", node) | ("cont", header) | ("after", S)), brk, cnt."""
    __slots__ = ("k", "a", "b", "c", "x")

    def __init__(self, k, a=None, b=None, c=None, x=None):
        self.k, self.a, self.b, self.c, self.x = k, a, b, c, x


def generate(nodes, succ, order, rpo, idom, preds, orig=None, inline=frozenset()):
    """The tree for the graph. inline: original ids of loop exits (one way in) to write where the jump to them is,
    inside the loop, instead of after the loop. Returns (tree, statements of the code so moved into loops)."""
    orig = orig or {n: n for n in succ}
    reach = set(order)
    back = [(u, v) for u in reach for v in succ[u] if rpo[v] <= rpo[u]]
    for u, v in back:
        if not dominates(idom, v, u):
            raise Fail("irreducible")
    loops = {}
    for u, v in back:
        body = loops.setdefault(v, {v})
        work = [u]
        while work:
            n = work.pop()
            if n not in body:
                body.add(n)
                work += [p for p in preds[n] if p in reach]
    fwd_in = {n: 0 for n in reach}
    for u in reach:
        for v in succ[u]:
            if rpo[v] > rpo[u]:
                fwd_in[v] += 1
    # a switch case whose block is also reached by running off the end of the previous case's block (a chain of
    # cases each doing one more step) is written as that case, and the previous case falls through into it
    case_next = {}
    for x in reach:
        if nodes[x].term[0] != "switch":
            continue
        ts = succ[x]
        for prev, y in zip(ts, ts[1:]):
            fp = [u for u in preds[y] if u in reach and rpo[u] < rpo[y]]
            if (sorted(fp) == sorted([x, prev]) and nodes[prev].term[0] == "goto" and succ[prev] == [y]
                    and idom[y] == x and not any(y in b for b in loops.values())):
                case_next[y] = prev
    hoisted, merge, placed, moved = {}, {}, set(), []
    for z in order[1:]:
        d = idom[z]
        owners = [h for h, b in loops.items() if d in b and z not in b]
        if z in case_next:
            continue
        if owners and fwd_in[z] == 1 and orig[z] in inline:
            moved.append(z)
        elif owners:
            h = max(owners, key=lambda h: len(loops[h]))
            hoisted.setdefault(h, []).append(z)
            placed.add(z)
        elif fwd_in[z] >= 2:
            merge.setdefault(d, []).append(z)
            placed.add(z)
    emitted = set()

    def branch(x, y):
        if y in case_next and x == case_next[y]:
            return [S("fall")]
        if rpo[y] <= rpo[x]:
            return [S("jump", x=("cont", y))]
        if y in placed:
            return [S("jump", x=("exit", y))]
        return code_for(y)

    def own(x):
        n = nodes[x]
        out = [S("ops", a=list(n.stmts))] if n.stmts else []
        t = n.term
        if t[0] == "goto":
            out += branch(x, succ[x][0])
        elif t[0] == "cond":
            out.append(S("if", c=t[1], a=branch(x, succ[x][0]), b=branch(x, succ[x][1])))
        elif t[0] == "switch":
            prefix, cases, suffix = t[1]
            by = {}
            for v, lab in cases:
                by.setdefault(lab, []).append(v)
            arms = []
            for lab, y in zip(dict.fromkeys(lab for _, lab in cases), succ[x]):
                arms.append((by[lab], branch(x, y)))
            out.append(S("switch", a=arms, x=(prefix, suffix)))
        elif t[0] == "off":
            raise Fail("control runs off the end of the body")
        return out

    def code_for(x):
        if x in emitted:
            raise Fail("a block placed twice")
        emitted.add(x)

        def within(ys):
            if not ys:
                return own(x)
            return [S("block", x=ys[0], a=within(ys[1:]))] + code_for(ys[0])
        core = within(sorted(merge.get(x, []), key=lambda n: -rpo[n]))
        if x in loops:
            core = [S("loop", x=x, a=core)]

        def wrap(fs):
            if not fs:
                return core
            return [S("block", x=fs[0], a=wrap(fs[1:]))] + code_for(fs[0])
        return wrap(sorted(hoisted.get(x, []), key=lambda n: -rpo[n]))
    root = code_for(order[0])
    if emitted != reach:
        raise Fail("a block was not placed")
    size = 0
    for z in moved:
        size += sum(sum(x.count(";") for x in code_lines(nodes[n].stmts)) + 1
                    for n in reach if dominates(idom, z, n))
    return root, size


# ------------------------------------------------------------------------------------------------ tree helpers

def subs(s):
    if s.k == "if":
        return [s.a, s.b]
    if s.k in ("loop", "block"):
        return [s.a]
    if s.k == "switch":
        return [body for _, body in s.a]
    return []


def walk(seq, stack, fn):
    """fn(seq, index, stmt, stack) for every statement, outermost first (stack: the enclosing statements)."""
    for i, s in enumerate(list(seq)):
        fn(seq, i, s, stack)
        for sub in subs(s):
            walk(sub, stack + [s], fn)


def breakable(s):
    return s.k in ("loop", "switch") or (s.k == "block" and s.c)


def breaks_out(s):
    """s holds a break of the breakable around it (one not inside a breakable of its own)."""
    if s.k == "brk":
        return True
    return not breakable(s) and any(breaks_out(x) for sub in subs(s) for x in sub)


def follows(root):
    """{id(stmt): where control goes when it falls off the end of stmt}: ("exit", node), ("cont", header) or None
    (the next statement)."""
    out = {}

    def ann(seq, follow):
        for i, s in enumerate(seq):
            f = follow if i == len(seq) - 1 else None
            out[id(s)] = f
            if s.k == "if":
                ann(s.a, f)
                ann(s.b, f)
            elif s.k == "block":
                ann(s.a, ("exit", s.x))
            elif s.k == "loop":
                ann(s.a, ("cont", s.x))
            elif s.k == "switch":
                for _, body in s.a:
                    ann(body, None)
    ann(root, None)
    return out


def landing(s, fol):
    """Where a break out of breakable s goes."""
    if s.k == "block":
        return ("exit", s.x)
    return fol.get(id(s))


def tail_clean(seq, follow):
    """Drop jumps to where control goes anyway; returns whether anything changed."""
    changed = False
    for s in seq:
        if s.k == "block":
            changed |= tail_clean(s.a, ("exit", s.x))
        elif s.k == "loop":
            changed |= tail_clean(s.a, ("cont", s.x))
        elif s.k == "switch":
            for _, body in s.a:
                changed |= tail_clean(body, None)
    if seq:
        last = seq[-1]
        if last.k == "jump" and follow is not None and last.x == follow:
            seq.pop()
            return True
        if last.k == "if":
            changed |= tail_clean(last.a, follow)
            changed |= tail_clean(last.b, follow)
    for s in seq[:-1]:
        if s.k == "if":
            changed |= tail_clean(s.a, None)
            changed |= tail_clean(s.b, None)
    return changed


def has_jump_to(seq, target):
    for s in seq:
        if s.k == "jump" and s.x == target:
            return True
        if any(has_jump_to(sub, target) for sub in subs(s)):
            return True
    return False


def splice(seq):
    """A block nothing exits any more is just its statements (and a loop's body likewise loses them)."""
    return splice_targets(seq)[0]


def splice_targets(seq):
    """splice, also returning the targets of the jumps left in seq. Each subtree's targets are gathered once, bottom
    up (has_jump_to per block was quadratic in the nesting): splicing a block moves no jump, so they stay valid."""
    changed, tg = False, set()
    k = 0
    while k < len(seq):
        s = seq[k]
        inner = {s.x} if s.k == "jump" else set()
        for sub in subs(s):
            c, t = splice_targets(sub)
            changed |= c
            inner |= t
        tg |= inner
        if s.k == "block" and ("exit", s.x) not in inner and ("after", s) not in inner:
            seq[k:k + 1] = s.a
            changed = True
            k += len(s.a)       # its statements were spliced already, as s.a
            continue
        k += 1
    return changed, tg


def if_push(seq, follow):
    """`if (c) { A; exit } rest` falling to that exit's target -> `if (c) { A } else { rest }`."""
    changed = False
    for s in seq:
        if s.k == "block":
            changed |= if_push(s.a, ("exit", s.x))
        elif s.k == "loop":
            changed |= if_push(s.a, ("cont", s.x))
        elif s.k == "switch":
            for _, body in s.a:
                changed |= if_push(body, None)
    if follow is not None and follow[0] == "exit":
        for i, s in enumerate(seq[:-1]):
            if s.k != "if":
                continue
            ta = bool(s.a) and s.a[-1].k == "jump" and s.a[-1].x == follow
            tb = bool(s.b) and s.b[-1].k == "jump" and s.b[-1].x == follow
            if ta == tb:
                continue
            rest = seq[i + 1:]
            del seq[i + 1:]
            if ta:
                s.a.pop()
                s.b += rest
            else:
                s.b.pop()
                s.a += rest
            changed = True
            break
    for s in seq:
        if s.k == "if":
            f = follow if s is seq[-1] else None
            changed |= if_push(s.a, f)
            changed |= if_push(s.b, f)
    return changed


def jumps_in(seq, out):
    for s in seq:
        if s.k == "jump":
            out.append(s)
        for sub in subs(s):
            jumps_in(sub, out)
    return out


def constructs_in(seq, out):
    for s in seq:
        if s.k in ("block", "loop"):
            out.append((("exit" if s.k == "block" else "cont"), s.x))
        for sub in subs(s):
            constructs_in(sub, out)
    return out


def tail_at(root, y, single):
    """(statements, the list holding block y, its index) when the code after block y can stand in for the exit
    to y: the only exit to y may take that code itself when it ends in a return (and jumps only within itself);
    one of several exits gets a copy of it when it is at most SMALL_TAIL statements ending in a return."""
    found = []

    def fn(seq, i, s, stack):
        if s.k == "block" and s.x == y:
            found.append((seq, i))
    walk(root, [], fn)
    if len(found) != 1:
        return None
    seq, i = found[0]
    rest = seq[i + 1:]
    if not rest or rest[-1].k != "ops" or not op_ends(rest[-1].a):
        return None
    if single:
        own = set(constructs_in(rest, []))
        if all(j.x in own for j in jumps_in(rest, [])):
            return rest, seq, i
    if any(s.k != "ops" for s in rest):
        return None
    lines = [x for s in rest for x in s.a if x.strip() and not x.strip().startswith("/*")]
    if sum(x.count(";") for x in lines) > SMALL_TAIL or any("{" in x for x in lines):
        return None
    return [S("ops", a=lines)], seq, i
