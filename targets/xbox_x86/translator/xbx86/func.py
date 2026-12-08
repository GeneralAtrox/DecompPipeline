"""One function: its body by recursive descent from the entry, the blockers that stop a translation, and the C.

The body is the set of instructions reached from the entry through direct jumps inside [entry, limit): limit is the
next function start the catalog knows (the map's truth where there is one), so a body is never guessed from where
bytes happen to end, and never runs into its neighbour. A jump that leaves the range is a tail call when it lands on
a function start and a blocker otherwise. Anything the lifter cannot translate exactly is a blocker, named by its
mnemonic or feature: the function is then "not translated", never approximated.

C form (runtime/xb_rt.h): void xb_fn_ADDR(XbCpu *c). Registers and flags are locals between XB_ENTER and XB_SAVE.
A call stores them, writes the return address word the original pushes, and goes through xb_call(c, target); the
callee finds [esp] = return address, as on the console, and leaves with esp past it and its own arguments.
"""
import collections
import struct

from . import decode_x87, kernel_exports, lift, lift_ext, lift_sse, lift_x87
from .decode import Undecodable, decode


def lift_one(ins):
    h = lift_ext.HANDLERS.get(ins.mn) or lift_sse.HANDLERS.get(ins.mn)
    if h is None and ins.mn in decode_x87.MNEMONICS:
        h = lift_x87.lift
    return h(ins) if h else lift.lift(ins)


class Walk:
    def __init__(self):
        self.insns, self.blockers = {}, collections.Counter()
        self.labels, self.calls, self.tails, self.rets = set(), set(), set(), set()
        self.kernel, self.itail = {}, False  # kernel call sites -> their export; an indirect tail jump was seen


def _indirect(ws, ins):
    op = ins.ops[0]
    what = "call" if ins.mn == "call" else "jmp"
    if op[0] == "r":
        return what + " reg"
    absolute = op[1] is None and op[2] is None
    if absolute and ws.is_kernel_slot(op[4]):
        return what + " [kernel import]"
    if what == "jmp" and op[1] is None and op[2] is not None and op[3] == 4:
        return "jmp [jump table]"
    return what + (" [absolute slot]" if absolute else " [reg+disp]")


def _prev(w, a):
    """The walked instruction that ends where a starts."""
    for k in range(1, 16):
        p = w.insns.get(a - k)
        if p is not None and p.addr + p.size == a:
            return p
    return None


def _table(ws, w, ins, start, limit):
    """Targets of jmp [reg*4 + table] when its bounds are proven by the code just before it: cmp reg, N; ja default
    (N + 1 entries), optionally through movzx reg, byte [reg2 + bytes] (N + 1 bytes choose among max + 1 entries).
    Every target must lie in the body. None: not proven, the function stays untranslated."""
    o = ins.ops[0]
    reg, bytes_at = o[2], None
    p = _prev(w, ins.addr)
    if (p is not None and p.mn == "movzx" and p.ops[0] == ("r", reg, 32) and p.ops[1][0] == "m" and p.ops[1][5] == 8
            and p.ops[1][1] is not None and p.ops[1][2] is None):
        bytes_at, reg = p.ops[1][4], p.ops[1][1]
        p = _prev(w, p.addr)
    q = _prev(w, p.addr) if p is not None and p.mn == "ja" else None
    if q is None or q.mn != "cmp" or q.ops[0] != ("r", reg, 32) or q.ops[1][0] != "i" or q.ops[1][1] >= 1024:
        return None
    n = q.ops[1][1] + 1
    if bytes_at is not None:
        off = bytes_at - ws.base
        if not 0 <= off <= len(ws.buf) - n:
            return None
        n = max(ws.buf[off:off + n]) + 1
    off = o[4] - ws.base
    if not 0 <= off <= len(ws.buf) - 4 * n:
        return None
    targets = sorted(set(struct.unpack_from("<%dI" % n, ws.buf, off)))
    return targets if all(start <= t < limit for t in targets) else None


def walk(ws, start, limit):
    w = Walk()
    work = [start]
    while work:
        a = work.pop()
        while a not in w.insns:
            if not start <= a < limit:
                w.blockers["runs out of its body"] += 1
                break
            try:
                ins = decode(ws.buf, a - ws.base, a)
            except (Undecodable, IndexError):
                w.blockers["undecodable bytes"] += 1
                break
            w.insns[a] = ins
            mn = ins.mn
            if mn is None:
                w.blockers[ins.why] += 1
                if ins.stop:
                    break
            elif mn == "ret":
                w.rets.add(ins.ops[0][1])
                break
            elif mn in ("jmp", "call") and ins.ops[0][0] != "j":
                kind = _indirect(ws, ins)
                if kind == "jmp [jump table]":
                    ins.table = _table(ws, w, ins, start, limit)
                    if ins.table is None:
                        w.blockers["jmp [jump table]: bounds not proven"] += 1
                    else:
                        w.labels.update(ins.table)
                        work.extend(ins.table)
                    break
                if kind.endswith("[kernel import]"):
                    e = kernel_exports.EXPORTS.get(ws.kernel_ordinal(ins.ops[0][4]))
                    if e is None or e[1] != "code":
                        w.blockers[kind + ": not a kernel function"] += 1
                    else:
                        w.kernel[a] = e
                if mn == "jmp":
                    w.itail = True
                    break
            elif mn == "jmp":
                t = ins.ops[0][1]
                if start <= t < limit:
                    w.labels.add(t)
                    a = t
                    continue
                if t in ws.functions:
                    w.tails.add(t)
                else:
                    w.blockers["jmp out of body, not to a function start"] += 1
                break
            elif mn == "call":
                w.calls.add(ins.ops[0][1])
            elif mn[0] == "j":
                t = ins.ops[0][1]
                if start <= t < limit:
                    w.labels.add(t)
                    work.append(t)
                else:
                    w.blockers["jcc out of body"] += 1
            elif mn in ("push", "pop") or mn.startswith(("set", "cmov")) or True:
                try:
                    lift_one(ins)
                except lift.Unsupported as e:
                    w.blockers[str(e)] += 1
            a += ins.size
    order = sorted(w.insns)
    for x, y in zip(order, order[1:]):
        if x + w.insns[x].size > y:
            w.blockers["overlapping instructions"] += 1
    if not w.rets and not w.tails and not w.blockers:
        w.blockers["no return reached"] += 1
    return w


_PURGE = {}


def purge(ws, target, depth=0):
    """Bytes of arguments the function at target removes at return (its `ret N`), None when it cannot be told: the
    judge's mocked callee needs it. Every return reached must agree; a tail jump takes its target's."""
    key = (id(ws), target)
    if key in _PURGE:
        return _PURGE[key]
    _PURGE[key] = None  # a cycle of tail jumps: unknown
    if ws.section(target) is not None and depth < 8:
        w = walk(ws, target, ws.limit(target))
        vals = set(w.rets) | {purge(ws, t, depth + 1) for t in w.tails} | ({None} if w.itail else set())
        if len(vals) == 1 and None not in vals:
            _PURGE[key] = vals.pop()
    return _PURGE[key]


_FDELTA = {}
_FATAL = ("runs out of its body", "undecodable bytes", "overlapping instructions")


def fdelta(ws, target, depth=0):
    """What a call to the function at target does to the caller's x87 stack depth, read from its own body (+1: it
    returns a float in st0; -1: it takes its argument there, like the CRT's float-to-integer helper), or None when
    it cannot be told. The judge's mocked callee needs it, as it needs the stack purge."""
    key = (id(ws), target)
    if key in _FDELTA:
        return _FDELTA[key]
    _FDELTA[key] = None
    if ws.section(target) is None or depth > 6:
        return None
    w = walk(ws, target, ws.limit(target))
    if any(k in w.blockers for k in _FATAL):
        return None
    seen, work, out = {}, [(target, 0)], set()
    while work:
        a, d = work.pop()
        while True:
            ins = w.insns.get(a)
            if a in seen or ins is None:
                if seen.get(a) != d:
                    return None
                break
            seen[a] = d
            if ins.fx is not None:
                if ins.fx[1] is None:
                    return None
                d += ins.fx[1]
            mn = ins.mn
            if mn is None:
                if ins.stop:
                    break
            elif mn == "ret":
                out.add(d)
                break
            elif mn in ("jmp", "call"):
                o = ins.ops[0]
                if o[0] != "j":
                    if ins.table is not None:
                        work.extend((t, d) for t in ins.table)
                        break
                    if a not in w.kernel:
                        return None
                    if mn == "jmp":
                        out.add(d)
                        break
                elif mn == "jmp" and o[1] in w.insns:
                    a = o[1]
                    continue
                else:
                    sub = fdelta(ws, o[1], depth + 1)
                    if sub is None:
                        return None
                    d += sub
                    if mn == "jmp":
                        out.add(d)
                        break
            elif mn[0] == "j":
                work.append((ins.ops[0][1], d))
            a += ins.size
    _FDELTA[key] = out.pop() if len(out) == 1 else None
    return _FDELTA[key]


class Result:
    def __init__(self, addr, w):
        self.addr, self.walk, self.c = addr, w, None
        self.blockers = dict(w.blockers)
        self.flags = {}    # addr -> (kind, defined, undefined, read)
        self.purges = {}   # callee -> bytes or None
        self.sites = {}    # indirect call site -> bytes or None
        self.uses_xmm = self.uses_x87 = False
        self.fdeltas = {}  # ("T", callee) or ("S", site) -> x87 stack depth change, where known

    @property
    def why(self):
        """The contract's one-line reason: the most frequent blocker."""
        return "not translated: " + max(self.blockers, key=lambda k: (self.blockers[k], k))


def translate(ws, addr):
    """Result for the function at addr: .c holds the C when there is no blocker."""
    assert addr in ws.functions, "%08x is not a function of the catalog" % addr
    w = walk(ws, addr, ws.limit(addr))
    res = Result(addr, w)
    if res.blockers:
        return res
    name = ws.functions[addr]["names"][0] if ws.functions[addr].get("names") else ""
    res.uses_xmm = any(isinstance(o, tuple) and o[0] == "x" for i in w.insns.values() for o in i.ops)
    out = ['#include "xb_rt.h"'] + (['#include "xb_sse.h"'] if any(i.mn in lift_sse.HANDLERS for i in w.insns.values()) else []) + ["", "/* %08x %s */" % (addr, name.replace("*/", "* /")),
           "void xb_fn_%08x(XbCpu *c)" % addr, "{", "    XB_ENTER(c);"]
    for a in sorted(w.insns):
        ins = w.insns[a]
        if a in w.labels:
            out.append("L_%08x:" % a)
        mn, fl = ins.mn, lift.NONE
        if mn == "ret":
            text = "esp += %du; goto xb_out;" % (4 + ins.ops[0][1])
        elif mn in ("call", "jmp") and ins.ops[0][0] == "j" and (mn == "call" or (
                mn == "jmp" and ins.ops[0][1] in w.tails and ins.ops[0][1] not in w.labels)):
            t = ins.ops[0][1]
            res.purges[t] = purge(ws, t)
            fd = fdelta(ws, t)
            if fd is not None:
                res.fdeltas["T", t] = fd
            if mn == "call":
                text = ("{ wr32(esp - 4u, 0x%xu); esp -= 4u; XB_SAVE(c); xb_call(c, 0x%xu); XB_LOAD(c); }"
                        % (a + ins.size, t))
            else:
                text = "XB_SAVE(c); xb_call(c, 0x%xu); return;" % t
        elif mn in ("call", "jmp") and ins.ops[0][0] != "j":
            push = "wr32(esp - 4u, 0x%xu); esp -= 4u; " % (a + ins.size) if mn == "call" else ""
            tail = "XB_LOAD(c); }" if mn == "call" else "return; }"
            if ins.table is not None:  # the value read decides, as on the console; a value not in the table stops
                cases = " ".join("case 0x%xu: goto L_%08x;" % (t, t) for t in ins.table)
                text = ("{ u32 t = %s; XB_TICK(); switch (t) { %s default: XB_SAVE(c); xb_calli(c, t, 0x%xu); return; } }"
                        % (lift.rd(ins.ops[0]), cases, a))
            elif a in w.kernel:
                res.sites[a] = w.kernel[a][2]
                res.fdeltas["S", a] = 0
                text = "{ %sXB_SAVE(c); xb_k_%s(c); %s" % (push, w.kernel[a][0], tail)
            else:
                res.sites[a] = None
                text = "{ u32 t = %s; %sXB_SAVE(c); xb_calli(c, t, 0x%xu); %s" % (lift.rd(ins.ops[0]), push, a, tail)
        elif mn == "jmp":
            text = "%sgoto L_%08x;" % ("XB_TICK(); " if ins.ops[0][1] <= a else "", ins.ops[0][1])
        elif mn[0] == "j":
            t = ins.ops[0][1]
            e, reads = lift.cond(mn[1:])
            text = "if (%s) { %sgoto L_%08x; }" % (e, "XB_TICK(); " if t <= a else "", t)
            fl = (0, 0, 0, reads)
        else:
            text, fl = lift_one(ins)
        res.flags[a] = fl
        out.append("    /* %08x %s */ %s" % (a, mn, text))
    out += (["xb_out:", "    XB_SAVE(c);"] if w.rets else []) + ["}", ""]
    res.uses_x87 = any(i.fx is not None for i in w.insns.values()) or any(res.fdeltas.values())
    res.c = "\n".join(out)
    return res
