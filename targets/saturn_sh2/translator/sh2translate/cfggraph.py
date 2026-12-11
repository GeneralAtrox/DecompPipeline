"""cfgstruct's first half: the body cut into items and basic blocks, the graph, its order and dominators."""
from __future__ import annotations

import re

from .structure import GOTO, GOTO_ANY, IFGOTO, LABEL, LABEL_ANY, neg

IFOPEN = re.compile(r"^if \((.+)\) \{$")
CASE = re.compile(r"^case (0x[0-9a-f]+u): goto (L_\w+);$")
SMALL_TAIL = 3


class Fail(Exception):
    pass


# --------------------------------------------------------------------------------------------------------- parse

def code_lines(lines):
    return [x.strip() for x in lines if x.strip() and not x.strip().startswith("/*")]


def op_ends(lines):
    c = code_lines(lines)
    if len(c) >= 2 and c[-1] == "}":
        # a plain scope `{ u32 g_ = ...; ... return r0; }` at the end ends as its last statement does
        depth = 0
        for k in range(len(c) - 1, -1, -1):
            depth += c[k].count("}") - c[k].count("{")
            if depth == 0:
                break
        if depth != 0 or not c[k].startswith("{") or not one_group(c[k:]):
            return False
        c = c[:-1]
    return bool(c) and (c[-1].startswith("return") or c[-1] == "tc_halt();")


def dedent(x, base):
    return x[len(base):] if x.startswith(base) else x.lstrip()


def one_group(group):
    """The lines form one brace group that closes on its last line (no `} else {` in between)."""
    depth = 0
    for k, x in enumerate(group):
        for ch in x:
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0 and k != len(group) - 1:
                    return False
    return depth == 0


def switch_op(group, base):
    """(prefix, [(value, label)], suffix) of the translator's jump-table form:
    `{ u32 g_ = E;` slot lines `switch (g_) {` `case V: goto L;`... `default: break;` `}` tail call lines `}`."""
    ys = [x.strip() for x in group]
    if not ys[0].startswith("{ u32 g_ = ") or ys[-1] != "}" or "switch (g_) {" not in ys:
        return None
    s = ys.index("switch (g_) {")
    cases, k = [], s + 1
    while k < len(ys) and CASE.match(ys[k]):
        m = CASE.match(ys[k])
        cases.append((m.group(1), m.group(2)))
        k += 1
    if not cases or k + 1 >= len(ys) or ys[k] != "default: break;" or ys[k + 1] != "}":
        return None
    prefix = [dedent(x, base) for x in group[:s]]
    suffix = [dedent(x, base) for x in group[k + 2:-1]]
    text = "\n".join(prefix + suffix)
    if GOTO_ANY.search(text) or LABEL_ANY.search(text) or not op_ends(suffix):
        return None
    if any("{" in x or "}" in x for x in prefix[1:] + suffix):
        return None
    return prefix, cases, suffix


def parse_items(lines, base, items, fresh):
    i = 0
    while i < len(lines):
        x = lines[i]
        y = x.strip()
        if not y:
            i += 1
            continue
        m = LABEL.match(y)
        if m:
            items.append(("label", m.group(1)))
            i += 1
            continue
        m = GOTO.match(y)
        if m:
            items.append(("goto", m.group(1), None))
            i += 1
            continue
        m = IFGOTO.match(y)
        if m and "{" not in y:
            items.append(("goto", m.group(2), m.group(1)))
            i += 1
            continue
        group = [x]
        depth = y.count("{") - y.count("}")
        while depth > 0 and i + 1 < len(lines):
            i += 1
            group.append(lines[i])
            depth += lines[i].count("{") - lines[i].count("}")
        if depth != 0:
            raise Fail("unbalanced braces")
        i += 1
        text = "\n".join(group)
        if not (GOTO_ANY.search(text) or LABEL_ANY.search(text)):
            items.append(("op", [dedent(g, base) for g in group]))
            continue
        if y == "{ u32 c_ = t;" and group[-1].strip() == "}" and one_group(group):
            # a delayed branch whose slot writes T: `{ u32 c_ = t; <slot> if (c_) goto L; }`. The jump leaves the
            # scope, so the saved T goes in a function-level ct_ instead.
            inner = group[1:-1]
            uses = [g for g in inner if re.search(r"\bc_\b", g)]
            if len(uses) != 1 or not re.match(r"^if \(!?c_\) goto L_\w+;$", uses[0].strip()):
                raise Fail("a T-saving delayed branch of another form")
            items.append(("op", ["ct_ = t;"]))
            parse_items([re.sub(r"\bc_\b", "ct_", g) for g in inner], base, items, fresh)
            continue
        m = IFOPEN.match(y)
        if m and len(group) >= 2 and group[-1].strip() == "}" and one_group(group):
            # an if block with a goto inside: `if (!c) goto skip; <its lines> skip:`
            skip = fresh()
            items.append(("goto", skip, neg(m.group(1))))
            inner = group[1:-1]
            ind = min((len(g) - len(g.lstrip()) for g in inner if g.strip()), default=len(base))
            parse_items(inner, " " * ind, items, fresh)
            items.append(("label", skip))
            continue
        sw = switch_op(group, base)
        if sw is not None:
            items.append(("switch", sw))
            continue
        m = re.match(r"^\{ u32 g_ = ([^;{}]+);$", y)
        if m and len(group) >= 2 and group[-1].strip() == "}" and one_group(group):
            # a computed call whose return may come back here: `{ u32 g_ = x; ... if (pr == R) goto L; return r0; }`.
            # The jump leaves the scope, so the target goes in a function-level jt_ instead.
            items.append(("op", [dedent(re.sub(r"\bg_\b", "jt_", y[2:].replace("u32 ", "", 1)), base)]))
            parse_items([re.sub(r"\bg_\b", "jt_", g) for g in group[1:-1]], base, items, fresh)
            continue
        raise Fail("a brace group with a jump inside")


# ---------------------------------------------------------------------------------------------------- the graph

class Node:
    __slots__ = ("id", "labels", "stmts", "term")

    def __init__(self, i):
        self.id, self.labels, self.stmts, self.term = i, [], [], None


def build_graph(items):
    refs = set()
    for it in items:
        if it[0] == "goto":
            refs.add(it[1])
        elif it[0] == "switch":
            refs |= {lab for _, lab in it[1][1]}
    nodes = [Node(0)]
    cur, dead, nfall = nodes[0], False, [0]

    def new():
        n = Node(len(nodes))
        nodes.append(n)
        return n

    def fall_label():
        nfall[0] += 1
        return f"L_f{nfall[0]}"

    for it in items:
        kind = it[0]
        if kind == "label":
            if it[1] not in refs:
                continue
            if not dead and cur.term is None and not cur.stmts:
                cur.labels.append(it[1])
                continue
            if not dead and cur.term is None:
                cur.term = ("goto", it[1])
            cur = new()
            cur.labels.append(it[1])
            dead = False
            continue
        if dead:
            continue
        if kind == "op":
            cur.stmts += it[1]
            if op_ends(it[1]):
                cur.term = ("end",)
                dead = True
        elif kind == "goto":
            if it[2] is None:
                cur.term = ("goto", it[1])
                dead = True
            else:
                f = fall_label()
                cur.term = ("cond", it[2], it[1], f)
                cur = new()
                cur.labels.append(f)
        elif kind == "switch":
            cur.term = ("switch", it[1])
            dead = True
    if not dead and cur.term is None:
        cur.term = ("off",)       # runs off the end of the body
    where = {lab: n.id for n in nodes for lab in n.labels}
    succ = {}
    for n in nodes:
        t = n.term
        if t[0] == "goto":
            s = [t[1]]
        elif t[0] == "cond":
            s = [t[2], t[3]]
        elif t[0] == "switch":
            s = []
            for _, lab in t[1][1]:
                if lab not in s:
                    s.append(lab)
        else:
            s = []
        if any(x not in where for x in s):
            raise Fail("a goto to a label that is not in the body")
        succ[n.id] = [where[x] for x in s]
    return nodes, succ, where


def rpo_order(succ):
    seen, post = {0}, []
    stack = [(0, iter(reversed(succ[0])))]
    while stack:
        n, it = stack[-1]
        for s in it:
            if s not in seen:
                seen.add(s)
                stack.append((s, iter(reversed(succ[s]))))
                break
        else:
            post.append(n)
            stack.pop()
    order = post[::-1]
    return order, {n: k for k, n in enumerate(order)}


def dominators(order, rpo, preds):
    idom = {order[0]: order[0]}

    def inter(a, b):
        while a != b:
            while rpo[a] > rpo[b]:
                a = idom[a]
            while rpo[b] > rpo[a]:
                b = idom[b]
        return a
    changed = True
    while changed:
        changed = False
        for n in order[1:]:
            ps = [p for p in preds[n] if p in idom]
            if not ps:
                continue
            d = ps[0]
            for p in ps[1:]:
                d = inter(p, d)
            if idom.get(n) != d:
                idom[n] = d
                changed = True
    return idom


def dominates(idom, a, b):
    while True:
        if a == b:
            return True
        if idom[b] == b:
            return False
        b = idom[b]
