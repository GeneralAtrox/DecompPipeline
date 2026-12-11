"""Recover PowerPC branch targets from direct control flow and executable tables."""
from .decode import Insn


GPR_D = {"lwz", "lwzu", "lbz", "lbzu", "lhz", "lhzu", "lha", "lhau", "lwzx", "lwzux", "lbzx", "lbzux", "lhzx",
         "lhzux", "lhax", "lhaux", "lwbrx", "lhbrx", "lwarx", "addi", "addis", "addic", "addic.", "subfic", "mulli",
         "add", "addc", "adde", "addme", "addze", "divw", "divwu", "mullw", "neg", "subf", "subfc", "subfe",
         "subfme", "subfze", "mulhw", "mulhwu", "mfspr", "mftb", "mfcr", "mfmsr", "mfsr", "mfsrin"}
GPR_A = {"ori", "oris", "xori", "xoris", "andi.", "andis.", "rlwimi", "rlwinm", "rlwnm", "slw", "cntlzw", "and",
         "andc", "nor", "eqv", "xor", "orc", "or", "nand", "srw", "sraw", "srawi", "extsh", "extsb"}


def gpr_writes(i: Insn):
    o = i.op
    out = set()
    if o in GPR_D:
        out.add(i.rd)
    if o in GPR_A:
        out.add(i.ra)
    if o.startswith(("l", "st", "psq_")) and (o.endswith("u") or o.endswith("ux")) and o not in ("lmw", "stmw"):
        out.add(i.ra)
    if o == "lmw":
        out |= set(range(i.rd, 32))
    return out


VOLATILE_GPR = frozenset([0, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12])   # a call may change them


def gpr_writes_any(insns):
    out = set()
    for i in insns:
        out |= gpr_writes(i)
    return out


class FlowAnalysis:
    """Recover static values used by indirect branches."""

    def trace_back(self, a, n=32):
        """The instructions before a (newest first), back to a call or a branch other than a conditional one."""
        out = []
        p = a - 4
        while len(out) < n and self.in_body(p) and self.dol.has(p, 4):
            i = self.dol.insn(p)
            if i.op in ("b", "bclr", "bcctr") or (i.op == "bc" and i.lk):
                break
            out.append(i)
            p -= 4
        return out

    def resolve(self, reg, tr, k=0):
        """The constant value of GPR reg before tr[k] (tr: trace_back), or None."""
        for j in range(k, len(tr)):
            i = tr[j]
            if reg not in gpr_writes(i):
                continue
            o = i.op
            if o == "addi":
                b = 0 if i.ra == 0 else self.resolve(i.ra, tr, j + 1)
                return None if b is None else (b + i.simm) & 0xFFFFFFFF
            if o == "addis":
                b = 0 if i.ra == 0 else self.resolve(i.ra, tr, j + 1)
                return None if b is None else (b + (i.simm << 16)) & 0xFFFFFFFF
            if o == "ori":
                b = self.resolve(i.rs, tr, j + 1)
                return None if b is None else b | i.uimm
            if o == "or" and i.rs == i.rb:
                return self.resolve(i.rs, tr, j + 1)
            return None
        return None

    def flows(self):
        """{address: [addresses of the body's instructions that can run just before it]}, without the targets of
        computed jumps (a case block is reached only through its table)."""
        if self._flows is None:
            self._flows = {}
            for lo, hi in self.body:
                for q in range(lo, hi, 4):
                    if not self.dol.has(q, 4):
                        continue
                    i = self.dol.insn(q)
                    o, out = i.op, [q + 4]
                    always = o in ("bc", "bclr", "bcctr") and (i.bo & 0x14) == 0x14
                    if o == "b" and not i.lk:
                        out = [i.target]
                    elif o == "bc" and not i.lk:
                        out = [i.target] if always else [q + 4, i.target]
                    elif (o in ("bclr", "bcctr") and always and not i.lk) or o in ("rfi", "illegal") or (
                            o in ("tw", "twi") and i.to == 31):
                        out = []
                    for t in out:
                        self._flows.setdefault(t, []).append(q)
        return self._flows

    def const_before(self, reg, a, depth=0):
        """The constant GPR reg holds before the instruction at a, when every path of direct flow from the entry
        sets it to that one constant (lis, addi, ori, mr) and no call lies between; else None. A path through a
        computed jump is not followed: the caller's switch keeps a default for any other target."""
        if depth > 4:
            return None
        vals, seen, work = set(), {a}, [a]
        while work:
            p = work.pop()
            if p == self.entry:
                return None                  # as the caller left it
            for q in self.flows().get(p, ()):
                i = self.dol.insn(q)
                o = i.op
                if o in ("b", "bc", "bclr", "bcctr") and i.lk and reg in VOLATILE_GPR:
                    return None
                if reg in gpr_writes(i):
                    if o == "addi" or o == "addis":
                        b = 0 if i.ra == 0 else self.const_before(i.ra, q, depth + 1)
                        v = None if b is None else (b + (i.simm << (16 if o == "addis" else 0))) & 0xFFFFFFFF
                    elif o == "ori":
                        b = self.const_before(i.rs, q, depth + 1)
                        v = None if b is None else b | i.uimm
                    elif o == "or" and i.rs == i.rb:
                        v = self.const_before(i.rs, q, depth + 1)
                    else:
                        v = None
                    if v is None:
                        return None
                    vals.add(v)
                elif q not in seen:
                    seen.add(q)
                    work.append(q)
        return vals.pop() if len(vals) == 1 else None

    def jump_table(self, i):
        tr = self.trace_back(i.addr)
        src = None
        for j, x in enumerate(tr):
            if x.op == "mtspr" and x.spr == 9:
                src, k = x.rd, j + 1
                break
            if 9 in gpr_writes(x):
                return None
        if src is None:
            return None
        base = None
        indices = ()
        for j in range(k, len(tr)):
            x = tr[j]
            if src not in gpr_writes(x):
                continue
            if x.op == "lwzx":
                indices = (x.ra, x.rb)
                for b, ix in ((x.ra, x.rb), (x.rb, x.ra)):
                    if b == 0:
                        continue
                    v = self.resolve(b, tr, j + 1)
                    if v is None and b not in gpr_writes_any(tr[j + 1:]):
                        v = self.const_before(b, tr[-1].addr)  # set before the straight run: outside a loop
                    if v is not None:
                        base = v
                        indices = (ix,)
                        break
            elif x.op == "lwz" and x.ra != 0:
                v = self.resolve(x.ra, tr, j + 1)
                if v is not None:
                    base = (v + x.d) & 0xFFFFFFFF
            break
        bound = None
        for x in tr:
            if x.op == "cmpli":
                bound = x.uimm + 1
                break
        if base is None:
            # A bounded table may have a base reloaded from the guest stack or computed
            # relative to LR. Use the DOL's in-body code pointers as candidate cases.
            if bound is not None and any(x.op == "rlwinm" and x.ra in indices and
                                         (x.sh, x.mb, x.me) == (2, 0, 29) for x in tr):
                return self.dol.code_pointers_in(self.body) or None
            return None
        out = []
        limit = bound if bound is not None else 4096
        for n in range(limit):
            a = base + 4 * n
            if not self.dol.has(a, 4):
                break
            t = self.dol.u32(a)
            if t & 3 or not self.in_body(t):
                break
            out.append(t)
        if not out or (bound is not None and len(out) < bound):
            return out or None
        return out
