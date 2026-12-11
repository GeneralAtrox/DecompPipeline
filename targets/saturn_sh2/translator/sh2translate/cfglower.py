"""cfgstruct's lowering of the tree's jumps (break, continue, copies, do-while(0), flag hops), its loop
shapes and the rendering to C."""
from __future__ import annotations

import re

from .structure import neg, paren
from .cfggraph import Fail, code_lines, op_ends
from .cfgtree import (S, breakable, breaks_out, follows, if_push, jumps_in, landing, splice, subs, tail_at,
                      tail_clean, walk)


# ------------------------------------------------------------------------------------------------------- lower

def lower(root, meter=None):
    """Turn every jump into break / continue / a copy / a do-while(0) block / a flag hop. meter: a one-item list the
    rounds' work (the statements of the tree each round reads) is added to, for search's budget."""
    flag, flag_of = [0], {}
    stats = {"flags": 0, "targets": set()}
    entries = {}            # block target -> the paths that still reach the code after it (jumps there and
    for j in jumps_in(root, []):    # fall-throughs left by dropped jumps count alike; a copy takes one away)
        entries[j.x] = entries.get(j.x, 0) + 1
    for _ in range(2000):
        while tail_clean(root, None) | splice(root) | if_push(root, None):
            pass
        fol = follows(root)
        if meter is not None:
            meter[0] += len(fol)
        jumps = []
        walk(root, [], lambda seq, i, s, stack: jumps.append((seq, s, stack)) if s.k == "jump" else None)
        plan, mutated = [], False
        for seq, j, stack in jumps:
            kind, tgt = j.x
            if kind == "after":
                at = next((k for k, s in enumerate(stack) if s is tgt), None)
            else:
                at = next((k for k, s in enumerate(stack)
                           if s.k == ("block" if kind == "exit" else "loop") and s.x == tgt), None)
            if at is None:
                raise Fail("a jump outside its target")
            inner = stack[at + 1:]
            brks = [s for s in inner if breakable(s)]
            if kind == "after":
                if not brks:
                    plan.append((j, "brk"))
                    continue
            elif kind == "cont":
                if not [s for s in inner if s.k == "loop" or (s.k == "block" and s.c)]:
                    plan.append((j, "cnt"))
                    continue
                if brks and landing(brks[-1], fol) == j.x:
                    plan.append((j, "brk"))
                    continue
            else:
                if brks and landing(brks[-1], fol) == j.x:
                    plan.append((j, "brk"))
                    continue
                if not brks and stack[at].c:
                    plan.append((j, "brk"))
                    continue
                single = entries.get(j.x, 0) == 1
                got = tail_at(root, tgt, single)
                if got is not None:
                    stmts, bseq, bi = got
                    if single:
                        del bseq[bi + 1:]          # the code moves to the only exit that reaches it
                    entries[j.x] -= 1
                    k = seq.index(j)
                    seq[k:k + 1] = stmts
                    mutated = True
                    break
                if not brks:
                    stack[at].c = True      # the block becomes do { } while (0)
                    stats["targets"].add(tgt)
                    mutated = True
                    break
                stats["targets"].add(tgt)
            # a flag hop out of the innermost breakable, and a test of the flag right after it (one value and one
            # test for every jump out of the same breakable to the same place)
            b = brks[-1]
            i = seq.index(j)
            # a jump that ends a flag hop (j.a: the value the hop set) and now has a breakable inside it: it hops on
            # with the same value and no reset on the way, as a new value would overwrite the one its landing tests
            carried = j.a if kind == "after" else None
            key = (id(b), j.x) if carried is None else (id(b), j.x, carried)
            if key in flag_of:
                k = flag_of[key]
                seq[i:i + 1] = ([S("ops", a=[f"fl_ = {k}u;"])] if carried is None else []) + \
                    [S("jump", x=("after", b), a=k)]
                mutated = True
                break
            stats["flags"] += 1
            if carried is None:
                flag[0] += 1
            k = flag_of[key] = flag[0] if carried is None else carried
            seq[i:i + 1] = ([S("ops", a=[f"fl_ = {k}u;"])] if carried is None else []) + \
                [S("jump", x=("after", b), a=k)]
            parent = None

            def find(sq, i, s, st):
                nonlocal parent
                if s is b:
                    parent = sq
            walk(root, [], find)
            land = [S("jump", x=j.x, a=j.a)] if carried is not None else [S("ops", a=["fl_ = 0u;"]),
                                                                           S("jump", x=j.x)]
            parent.insert(parent.index(b) + 1, S("if", c=f"fl_ == {k}u", a=land, b=[]))
            mutated = True
            break
        if mutated:
            continue
        for j, how in plan:
            j.k = how
        blocks = []
        walk(root, [], lambda seq, i, s, stack: blocks.append((seq, s)) if s.k == "block" and s.c else None)
        for seq, d in reversed(blocks):     # innermost first: do { starts at the first statement that breaks it
            k = next((k for k, s in enumerate(d.a) if breaks_out(s)), len(d.a))
            if k:
                at = seq.index(d)
                seq[at:at] = d.a[:k]
                del d.a[:k]
                if not d.a:
                    seq.remove(d)
        stats["doblocks"] = len(blocks)
        return stats
    raise Fail("lowering did not settle")


# ------------------------------------------------------------------------------------------------------- shape

def ends(seq):
    """Control never runs off the end of seq."""
    if not seq:
        return False
    s = seq[-1]
    if s.k in ("brk", "cnt"):
        return True
    if s.k == "ops":
        return op_ends(s.a) or (not code_lines(s.a) and len(seq) > 1 and ends(seq[:-1]))
    if s.k == "if":
        return ends(s.a) and ends(s.b)
    if s.k == "loop":
        return not s.c and not direct_brk(s.a)
    return False


def direct_brk(seq):
    """A break in seq that ends the loop or block seq is the body of."""
    for s in seq:
        if s.k == "brk":
            return True
        if s.k == "if" and (direct_brk(s.a) or direct_brk(s.b)):
            return True
        if s.k == "block" and not s.c and direct_brk(s.a):
            return True
    return False


def is_comment(s):
    return s.k == "ops" and not code_lines(s.a)


def has_side_effects(c):
    return bool(re.search(r"\b(?!u32|s32|u16|s16|u8|s8)[A-Za-z_]\w*\s*\(", c))


def tidy(seq):
    k = 0
    while k < len(seq):
        s = seq[k]
        for sub in subs(s):
            tidy(sub)
        if s.k == "if":
            if not s.a and not s.b:
                seq[k:k + 1] = [S("ops", a=[f"(void)({s.c});"])] if has_side_effects(s.c) else []
                continue
            if not s.a:
                s.c, s.a, s.b = neg(s.c), s.b, []
            if s.b and ends(s.a):
                seq[k + 1:k + 1] = s.b
                s.b = []
            elif s.b and ends(s.b) and not ends(s.a):
                rest = s.a
                s.c, s.a, s.b = neg(s.c), s.b, []
                seq[k + 1:k + 1] = rest
            inner = [v for v in s.a if not is_comment(v)]
            if not s.b and len(inner) == 1 and inner[0].k == "if" and not inner[0].b:
                v = inner[0]
                s.c = f"{paren(s.c)} && {paren(v.c)}"
                s.a = [w for w in s.a if is_comment(w)] + v.a
        k += 1


def direct_cnt(seq):
    """A continue in seq that belongs to the loop seq is the body of."""
    for s in seq:
        if s.k == "cnt":
            return True
        if s.k == "if" and (direct_cnt(s.a) or direct_cnt(s.b)):
            return True
        if s.k == "switch" and any(direct_cnt(b) for _, b in s.a):
            return True
        if s.k == "block" and not s.c and direct_cnt(s.a):
            return True
    return False


def single_break(s):
    return s.k == "if" and not s.b and [v.k for v in s.a if not is_comment(v)] == ["brk"]


def shape_loops(seq):
    for s in seq:
        for sub in subs(s):
            shape_loops(sub)
        if s.k != "loop":
            continue
        body = s.a
        first = next((k for k, v in enumerate(body) if not is_comment(v)), None)
        if first is not None and single_break(body[first]):
            s.c = ("while", neg(body[first].c))
            s.a = body[:first] + body[first + 1:]
            continue
        last = len(body) - 1
        if last >= 0 and single_break(body[last]) and not direct_cnt(body[:last]):
            s.c = ("do", neg(body[last].c))
            s.a = body[:last] + [v for v in body[last].a if is_comment(v)]


# ------------------------------------------------------------------------------------------------------ render

def render(seq, ind, out):
    for s in seq:
        if s.k == "ops":
            out += [ind + x for x in s.a]
        elif s.k == "brk":
            out.append(ind + "break;")
        elif s.k == "cnt":
            out.append(ind + "continue;")
        elif s.k == "if":
            if not s.b and len(s.a) == 1 and s.a[0].k in ("brk", "cnt"):
                out.append(f"{ind}if ({s.c}) {'break' if s.a[0].k == 'brk' else 'continue'};")
                continue
            out.append(f"{ind}if ({s.c}) {{")
            render(s.a, ind + "    ", out)
            b = s.b
            while b:
                if len(b) == 1 and b[0].k == "if":
                    out.append(f"{ind}}} else if ({b[0].c}) {{")
                    render(b[0].a, ind + "    ", out)
                    b = b[0].b
                    continue
                out.append(f"{ind}}} else {{")
                render(b, ind + "    ", out)
                break
            out.append(f"{ind}}}")
        elif s.k == "loop":
            shape = s.c[0] if s.c else None
            if shape == "while":
                out.append(f"{ind}while ({s.c[1]}) {{")
            else:
                out.append(f"{ind}{'do' if shape == 'do' else 'for (;;)'} {{")
            render(s.a, ind + "    ", out)
            out.append(f"{ind}}} while ({s.c[1]});" if shape == "do" else f"{ind}}}")
        elif s.k == "block":
            if s.c:
                out.append(f"{ind}do {{")
                render(s.a, ind + "    ", out)
                out.append(f"{ind}}} while (0);")
            else:
                render(s.a, ind, out)
        elif s.k == "switch":
            # the computed target goes in a function-level sw_ (no scope around the cases: a case's own computed
            # jump declares g_ again, and a hidden declaration is warning C4456)
            prefix, suffix = s.x
            sw = [re.sub(r"\bg_\b", "sw_", x) for x in prefix + suffix]
            first = sw[0].lstrip("{ ").replace("u32 ", "", 1)
            out.append(ind + first)
            out += [ind + x for x in sw[1:len(prefix)]]
            out.append(f"{ind}switch (sw_) {{")
            for vals, body in s.a:
                out += [f"{ind}case {v}:" for v in vals]
                if body and body[-1].k == "fall":
                    body = body[:-1]        # runs on into the next case (C's fall-through)
                elif not ends(body):
                    raise Fail("a case runs into the next")
                render(body, ind + "    ", out)
            out.append(f"{ind}default:")
            out += [ind + "    " + x for x in sw[len(prefix):]]
            out.append(f"{ind}}}")
        else:
            raise Fail(f"unlowered {s.k}")
    return out
