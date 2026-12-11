"""PowerPC 750CL (Gekko) machine code -> C, one function at a time, in DecompPipeline's GameCube raw-C form (tc_rt.h).

Method: walk the function's reachable instructions from its entry inside its body, cut them into blocks at branch
targets, and lift every instruction into typed statements over C locals that stand for the registers (r0..r31 u32,
f0..f31 f64 for ps0 and p0..p31 for ps1, one u32 0/1 flag per CR bit, XER's CA/SO/OV, CTR, LR, ...). The passes
(passes.py) then propagate constants and copies, drop what nothing observes and fold single-use values into their
use; emit.py prints C and lays the flow out as loops and ifs (structure.py / cfgstruct.py, from sh2-translate).

The guest model is DecompPipeline's judge model (targets/gamecube_ppc: target.json "abi", TcOracle):
- memory through rd8..rdf64 / wr8..wrf64 (big-endian guest MEM1); the stack is guest memory, r1 starts at the ABI's
  entry SP, LR at the return sentinel, r2/r13 and the GQRs at the project's fixed values; every other register is 0;
- a call (bl, bctrl, blrl, and a branch that leaves the body: a tail call) is tc_call / tc_callf with the callee's
  argument registers in TcArgs; afterwards r3 (or f1) is the result and r0, r4..r12, f0, f2..f13 and CTR are 0, as
  the oracle's mocked callee leaves them; CR, XER, r14..r31 and f14..f31 are kept;
- CodeWarrior's register save/restore helpers (_savegpr_NN, _restgpr_NN and family) run inline, as in the oracle;
  a function that is itself a helper entry is its chain to the blr, entered with r11, r14..r31 and f14..f31 from the
  vector (tc_inr, tc_inf: DP's TcVectors.frame), as the oracle enters it;
- a computed branch through a table of addresses inside the body (bctr after lwzx from a constant table) is a switch;
- single-precision results are (f64)(f32)(double operation); stfs stores with the 750CL's conversion (wrf32d);
  fctiw/fctiwz leave the 750CL's upper word; fmadds and family use DP's helpers (the oracle's two roundings).

Nothing here is specific to one game or address: everything comes from the machine code, the signature and the
target facts.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import expr as X
from .decode import Insn, disasm
from .expr import Call, Const, Var, ZERO, FZERO, u, s, load
from .ir import Assign, Block, CallS, Comment, Goto, If, Ret, Store, Switch
from .frames import HAS_LAST2, attach_exit_regs, exit_f1, exit_f2, generic_ret, reads_r12_on_entry, recursive_state
from .regs import CA, CR, CRB, F, OV, P, R, RA0, SO, U64, crname, vtype  # noqa: F401
from .flow import FlowAnalysis, gpr_writes, gpr_writes_any  # noqa: F401
from .instructions import InstructionOps, TranslateError, bitsf, fbits, mask32, rotmask, single  # noqa: F401
from .system import MSR_ENTRY


@dataclass
class Facts:
    entry_sp: int = 0x817FE000
    sentinel: int = 0x817FF000
    stack_lo: int = 0x817F0000
    ram: tuple = (0x80000000, 0x81800000)
    fixed: dict = field(default_factory=dict)       # "r2" -> value, "gqr0" -> value

    @classmethod
    def from_target(cls, tj, fixed):
        a = tj.get("abi", {})
        m = tj.get("memory", {})
        st = m.get("stack", ["0x817f0000"])
        ram = m.get("ram", ["0x80000000", "0x81800000"])
        return cls(int(a.get("entry_sp", "0x817fe000"), 16), int(a.get("return_sentinel", "0x817ff000"), 16),
                   int(st[0], 16), (int(ram[0], 16), int(ram[1], 16)),
                   {k.lower(): int(v, 16) for k, v in (fixed or {}).items()})


@dataclass
class Signature:
    """The C signature and where each parameter lives (DP meta.json: params[].storage r3..r10 / f1..f8 / stack)."""
    name: str
    text: str
    params: list                    # [(name, kind, storage, stack_offset)]
    ret: str = "u32"                # void / u32 / s32 / u64 / f32 / f64
    callees: dict | None = None     # {callee address: [the registers DP compares at a call to it]}
    generic: bool = False
    returns: dict | None = None     # {callee address: 'r' / 'f' / 'v'}: where its result is (meta, then returns.py)

    @classmethod
    def from_meta(cls, meta):
        callees = None
        rets = {}
        if "callees" in meta:
            callees = {int(c["addr"], 16): list(c.get("regs", [])) for c in meta["callees"]}
            for c in meta["callees"]:
                r = (c.get("signature") or "").split(" ", 1)[0]
                if r:
                    rets[int(c["addr"], 16)] = "v" if r == "void" else "f" if r in ("f32", "f64") else "r"
        return cls(meta["name"], meta["signature"],
                   [(p["name"], p["kind"], p["storage"], p.get("stack_offset", -1)) for p in meta["params"]],
                   meta["ret"], callees, returns=rets)

    @classmethod
    def generic_for(cls, addr):
        """No meta: every argument register is a candidate parameter (the passes keep those the code reads)."""
        name = f"fn_{addr:08x}"
        params = [(f"arg_r{k}", "u32", f"r{k}", -1) for k in range(3, 11)]
        params += [(f"arg_f{k}", "f64", f"f{k}", -1) for k in range(1, 9)]
        return cls(name, "", params, "u32", None, True)


class FunctionTranslator(FlowAnalysis, InstructionOps):
    def __init__(self, dol, entry, sig: Signature, facts: Facts, body, entries=None, comments=False):
        self.dol, self.entry, self.sig, self.facts = dol, entry, sig, facts
        self.body = sorted(body)              # [(lo, hi_exclusive)]
        self.entries = entries or set()
        self.comments = comments
        self.blocks: list[Block] = []
        self.ntemp = 0
        self.temps = {}                       # temp name -> type
        self.helpers = set()                  # px_ helpers the C needs
        self.notes = []                       # what the translation could not do exactly
        self.gqr_written = set()
        self.extra = []                       # synthetic blocks, laid out after the real ones
        self.nsyn = 0
        self.recursive = False
        self.indirect_self = set()
        self._flows = None                    # flows(): direct predecessors, built on first use

    # ------------------------------------------------------------------------------------------------- body
    def in_body(self, a):
        return any(lo <= a < hi for lo, hi in self.body)

    def insn(self, a):
        if not self.dol.has(a, 4):
            raise TranslateError(f"code outside the image at {a:08x}")
        return self.dol.insn(a)

    def is_helper(self, t):
        """CodeWarrior's register save/restore helpers (DP TcFlow.isSaveHelper's rule): only (r11)-based GPR/FPR/
        paired-single moves, mtlr r0 and mr r1,r11, ending in blr."""
        if self.in_body(t):
            return None
        return helper_walk(self.dol, t)

    def explore(self):
        seen, leaders, work = set(), {self.entry}, [self.entry]
        self.tables = {}
        while work:
            a = work.pop()
            while a not in seen:
                if not self.in_body(a):
                    break
                seen.add(a)
                i = self.insn(a)
                if i.op == "illegal":
                    raise TranslateError(f"invalid instruction word {i.word:08x} at {a:08x}")
                nxt, ends = self.successors(i)
                for t in nxt:
                    if self.in_body(t) and t not in seen:
                        work.append(t)
                    if self.in_body(t) and (ends or t != a + 4):
                        leaders.add(t)
                if ends:
                    if self.in_body(a + 4):
                        leaders.add(a + 4)
                    if a + 4 not in nxt:
                        break
                a += 4
        self.reach = seen
        self.leaders = leaders

    def successors(self, i: Insn):
        """(in-body successors, ends_block)."""
        a, o = i.addr, i.op
        if o == "b":
            if i.lk:
                h = self.is_helper(i.target)
                if h is not None and any(x.op == "mtspr" for x in h):
                    return [], True          # the restore helper's blr returns from this function
                return [a + 4], False
            return ([i.target] if self.in_body(i.target) else []), True
        if o == "bc":
            always = (i.bo & 0x14) == 0x14
            if i.lk:
                return [a + 4], True
            out = [] if always else [a + 4]
            if self.in_body(i.target):
                out.append(i.target)
            return out, True
        if o == "bclr":
            always = (i.bo & 0x14) == 0x14
            if i.lk:
                return [a + 4], True
            return ([] if always else [a + 4]), True
        if o == "bcctr":
            always = (i.bo & 0x14) == 0x14
            if i.lk:
                return [a + 4], True
            if always:
                tab = self.jump_table(i)
                if tab is not None:
                    self.tables[a] = tab
                    return sorted(set(tab)), True
                return [], True
            return [a + 4], True
        if o == "rfi" or (o in ("tw", "twi") and i.to == 31):
            return [], True
        return [a + 4], False

    # -------------------------------------------------------------------------------------------- helpers
    def temp(self, ty):
        n = f"t{self.ntemp}"
        self.ntemp += 1
        self.temps[n] = ty
        return n

    def label(self, a):
        return f"L_{a:08x}"

    def synth(self, stmts, term, hint):
        self.nsyn += 1
        b = Block(f"L_{hint}_{self.nsyn}")
        b.stmts, b.term = stmts, term
        self.extra.append(b)
        return b.label

    def ret_expr(self):
        r = self.sig.ret
        if r == "void":
            return None
        if r == "u32":
            return R(3)
        if r == "s32":
            return X.to_s32(R(3))
        if r == "f64":
            return F(1)
        if r == "f32":
            return X.cast("f32", F(1))
        if r == "u64":
            return X.binop("|", X.shl(X.cast(U64, R(3)), Const(32, U64)), X.cast(U64, R(4)), U64)
        raise TranslateError(f"return type {r}")

    def call(self, target, addr, tail=False):
        """The statements of a call: TcArgs, tc_call/tc_callf, then the mocked callee's clobbers."""
        auto = True
        args = []
        if isinstance(target, Const) and self.sig.callees is not None:
            regs = self.sig.callees.get(target.v & 0xFFFFFFFF)
            if regs is not None:
                auto = False
                for rg in regs:
                    if not re.fullmatch(r"r([3-9]|10)|f[1-8]|s[0-7]", rg):   # was dropped, or indexed past TcArgs
                        raise TranslateError(f"call at {addr:08x}: argument register {rg} is not one TcArgs holds")
                    k = int(rg[1:])
                    args.append(("r", k - 3, R(k)) if rg[0] == "r" else ("f", k - 1, F(k)) if rg[0] == "f" else
                                ("s", k, load("rd32", X.add(R(1), u(8 + 4 * k)))))
        if isinstance(target, Const) and reads_r12_on_entry(self.dol, target.v & 0xFFFFFFFF):
            args.append(("r12", 0, R(12)))  # TcArgs.r12: the callee reads it on entry (MWCC's __ptmf_scall)
        out = [CallS(target, args, addr, auto=auto)]
        out.append(Clobber("r0", ZERO))
        out.append(Clobber("r4", Call("tc_lastr4", [], "u32")))  # r3:r4, a 64-bit result's low word
        for k in range(5, 13):
            out.append(Clobber(f"r{k}", ZERO))
        out.append(Clobber("f0", FZERO))
        out.append(Clobber("f2", Call("tc_lastf2", [], "f64") if HAS_LAST2 else FZERO))  # a second float result
        for k in range(3, 14):
            out.append(Clobber(f"f{k}", FZERO))
        out.append(Clobber("ctr", ZERO))
        if not tail:
            out.append(Assign("lr", u(addr + 4)))
        return out

    def self_call(self, addr):
        """A linked branch to the entry uses the live guest state and runs the body again."""
        c = CallS(u(self.entry), [], addr)
        c.selfc = True
        return [Assign("lr", u(addr + 4)), c]

    def tail(self, target, addr):
        return self.call(target, addr, tail=True), Ret(self.ret_expr())

    # ------------------------------------------------------------------------------------------------ build
    def build(self):
        self.explore()
        addrs = sorted(self.reach)
        insns = [self.dol.insn(a) for a in addrs]
        self.recursive = bool(self.indirect_self) or any(
            i.op in ("b", "bc") and i.lk and i.target == self.entry for i in insns)
        for a in addrs:
            i = self.dol.insn(a)
            if i.op == "mtspr" and 912 <= i.spr <= 919:
                self.gqr_written.add(i.spr - 912)
        entry = Block("L_entry")
        st = entry.stmts
        st.append(Assign("r1", u(self.facts.entry_sp)))
        for r in ("r2", "r13"):
            if r in self.facts.fixed:
                st.append(Assign(r, u(self.facts.fixed[r])))
        st.append(Assign("lr", u(self.facts.sentinel)))
        for k in range(8):
            if f"gqr{k}" in self.facts.fixed:
                st.append(Assign(f"gqr{k}", u(self.facts.fixed[f"gqr{k}"])))
        if any(self.dol.insn(a).op in ("mfmsr", "mtmsr") for a in addrs):
            st.append(Assign("msr", u(MSR_ENTRY)))
        for name, kind, stg, off in self.sig.params:
            pv = Var(name, kind)
            if re.fullmatch(r"r([3-9]|10)", stg):
                if kind == "f32":             # Ghidra typed an integer register float: it holds the float's bits
                    st.append(Assign(stg, Call("px_s2w", [pv], "u32")))
                elif kind == "f64":
                    raise TranslateError(f"f64 parameter {name} in {stg}")
                else:
                    st.append(Assign(stg, X.to_u32(pv)))
            elif re.fullmatch(r"f[1-8]", stg):
                st.append(Assign(stg, X.cast("f64", pv)))
            elif stg == "stack":
                pass                          # read from the caller's frame like the original does
            else:
                raise TranslateError(f"parameter storage {stg}")
        entry.term = Goto(self.label(self.entry))
        self.blocks = [entry]
        cur = None
        last = None
        for a in addrs:
            if cur is None or a in self.leaders or a - 4 not in self.reach:
                if cur is not None and cur.term is None:
                    self.fall_out(cur, last)
                cur = Block(self.label(a), a)
                self.blocks.append(cur)
            last = a
            i = self.insn(a)
            if self.comments:
                cur.stmts.append(Comment(f"{a:08x}  {disasm(i)}"))
            term = self.lift_control(i, cur)
            if term is not None:
                cur.term = term
                cur = None
                continue
        if cur is not None and cur.term is None:
            self.fall_out(cur, last)
        for b in self.blocks:
            if b.term is None:
                raise TranslateError(f"block {b.label} without terminator")
        self.blocks += self.extra
        return self.blocks

    def fall_out(self, cur, last):
        """cur ends without a branch after the instruction at last: it goes on at last + 4."""
        a = last + 4
        if a in self.reach:
            cur.term = Goto(self.label(a))
        else:
            st2, t = self.tail(u(a), a)
            cur.stmts += st2
            cur.term = t

    def fall(self, i):
        a = i.addr + 4
        if self.in_body(a):
            return self.label(a)
        st, t = self.tail(u(a), a)
        return self.synth(st, t, f"{a:08x}_fall")

    def bc_cond(self, i, stmts, ctr_ok=True):
        bo, bi = i.bo, i.bi
        c = Const(1, "bool")
        if not bo & 4:
            stmts.append(Assign("ctr", X.sub(Var("ctr", "u32"), X.ONE)))
            z = X.compare("==" if bo & 2 else "!=", Var("ctr", "u32"), ZERO)
            c = z
        if not bo & 0x10:
            b = CR(bi) if bo & 8 else X.lnot(CR(bi))
            c = X.logic("&&", c, X.truthy(b)) if not isinstance(c, Const) else X.truthy(b)
        return c

    def indirect_call(self, i, cur, condition, target):
        nxt = self.fall(i)
        calls = self.call(target, i.addr)
        always = (i.bo & 0x14) == 0x14
        if i.addr not in self.indirect_self:
            if always:
                cur.stmts += calls
                return Goto(nxt)
            return If(condition, self.synth(calls, Goto(nxt), f"{i.addr:08x}_call"), nxt)

        direct = self.synth(self.self_call(i.addr), Goto(nxt), "recurse")
        external = self.synth(calls, Goto(nxt), "call")
        dispatch = If(X.compare("==", target, u(self.entry)), direct, external)
        if always:
            return dispatch
        return If(condition, self.synth([], dispatch, "dispatch"), nxt)

    def lift_control(self, i: Insn, cur: Block):
        """Lift i into cur; a terminator when i ends the block."""
        o, a = i.op, i.addr
        st = cur.stmts
        if o == "b":
            if i.lk:
                h = self.is_helper(i.target)
                if h is not None:
                    returns = False
                    for x in h:
                        st += self.lift(x)
                        if x.op == "mtspr":
                            returns = True
                    if returns:
                        return Ret(self.ret_expr())
                    return None
                if i.target == a + 4:
                    st.append(Assign("lr", u(a + 4)))
                    return None
                if self.in_body(i.target) and i.target != self.entry:     # (to the entry: recursion, a call)
                    raise TranslateError(f"bl into its own body at {a:08x}")
                if self.recursive and i.target == self.entry:
                    st += self.self_call(a)
                    return None
                st += self.call(u(i.target), a)
                return None
            if self.in_body(i.target):
                return Goto(self.label(i.target))
            s2, t = self.tail(u(i.target), a)
            st += s2
            return t
        if o == "bc":
            always = (i.bo & 0x14) == 0x14
            if i.lk:
                c = self.bc_cond(i, st)
                st.append(Assign("lr", u(a + 4)))
                calls = self.self_call(a) if i.target == self.entry else self.call(u(i.target), a)
                if always:
                    st += calls
                    return Goto(self.fall(i))
                nxt = self.fall(i)
                lab = self.synth(calls, Goto(nxt), f"{a:08x}_call")
                return If(c, lab, nxt)
            c = self.bc_cond(i, st)
            if self.in_body(i.target):
                yes = self.label(i.target)
            else:
                s2, t = self.tail(u(i.target), a)
                if always:
                    st += s2
                    return t
                yes = self.synth(s2, t, f"{a:08x}_tail")
            if always:
                return Goto(yes)
            return If(c, yes, self.fall(i))
        if o == "bclr":
            always = (i.bo & 0x14) == 0x14
            if i.lk:
                tgt = self.temp("u32")
                st.append(Assign(tgt, Var("lr", "u32")))
                c = self.bc_cond(i, st)
                st.append(Assign("lr", u(a + 4)))
                return self.indirect_call(i, cur, c, Var(tgt, "u32"))
            c = self.bc_cond(i, st)
            if always:
                return Ret(self.ret_expr())
            return If(c, self.synth([], Ret(self.ret_expr()), f"{a:08x}_ret"), self.fall(i))
        if o == "bcctr":
            always = (i.bo & 0x14) == 0x14
            if not i.bo & 4:
                raise TranslateError(f"bcctr decrementing CTR at {a:08x} (invalid form)")
            c = self.bc_cond(i, st)
            ctr = Var("ctr", "u32")
            if i.lk:
                tgt = self.temp("u32")
                st.append(Assign(tgt, ctr))
                st.append(Assign("lr", u(a + 4)))
                return self.indirect_call(i, cur, c, Var(tgt, "u32"))
            if always and a in self.tables:
                cases = []
                for t in dict.fromkeys(self.tables[a]):
                    cases.append((t, self.label(t)))
                s2, t = self.tail(Var("g_", "u32"), a)
                return Switch(ctr, cases, s2 + [t])
            s2, t = self.tail(ctr, a)
            if always:
                st += s2
                return t
            return If(c, self.synth(s2, t, f"{a:08x}_tail"), self.fall(i))
        if o == "rfi":
            self.notes.append(f"rfi at {a:08x}: returns")
            return Ret(self.ret_expr())
        if o in ("tw", "twi") and i.to == 31:
            self.notes.append(f"trap at {a:08x}: ends the function")
            return Ret(self.ret_expr())
        st += self.lift(i)
        return None

    def fp_op(self, i):
        o = i.op
        d = i.f.get("frd")
        a = F(i.fra) if "fra" in i.f else None
        b = F(i.frb) if "frb" in i.f else None
        c = F(i.frc) if "frc" in i.f else None
        out = []
        sgl = False
        if o in ("fadd", "fadds", "fsub", "fsubs", "fmul", "fmuls"):  # px_fadd..: an invalid op gives the 750CL's NaN
            e, sgl = Call("px_" + o[:4], [a, c if o[1:4] == "mul" else b], "f64"), o.endswith("s")
        elif o in ("fdiv", "fdivs"):
            e, sgl = Call("px_fdiv", [a, b], "f64"), o.endswith("s")
            self.helpers.add("fdiv")
        elif o in ("fmadd", "fmsub", "fnmadd", "fnmsub"):
            e = Call("px_f" + o[-4:], [a, c, b], "f64")
            e = Call("px_fnm", [e], "f64") if o[1] == "n" else e
        elif o in ("fmadds", "fmsubs", "fnmadds", "fnmsubs"):
            e = Call("ppc_" + o, [a, c, b], "f64")
            sgl = None              # already single: ps1 takes it too
        elif o == "fres":
            e, sgl = Call("ppc_fres", [b], "f64"), True
        elif o == "frsqrte":
            e = Call("ppc_frsqrte", [b], "f64")
        elif o == "fsel":
            e = Call("ppc_fsel", [a, c, b], "f64")
        elif o == "frsp":
            e, sgl = b, True
        elif o in ("fctiw", "fctiwz"):
            e = Call("px_ctiw", [b, Call("ppc_" + o, [b], "s32")], "f64")
            self.helpers.add("ctiw")
        elif o == "fmr":
            e = b
        elif o == "fneg":
            e = X.fneg(b)
        elif o == "fabs":
            e = Call("ppc_fabs", [b], "f64")
        elif o == "fnabs":
            e = Call("ppc_fnabs", [b], "f64")
        elif o in ("fcmpu", "fcmpo"):
            un = X.flag_or(X.compare("!=", a, a), X.compare("!=", b, b))
            return self.setcmp(i.crfd, X.compare("<", a, b), X.compare(">", a, b), X.compare("==", a, b), un)
        elif o == "mffs":
            self.helpers.add("bits")
            e = bitsf(X.binop("|", Const(0xFFF8000000000000, U64), X.cast(U64, Var("fpscr", "u32")), U64))
        elif o == "mtfsf":
            self.helpers.add("bits")
            mk = 0
            for k in range(8):
                if i.fm & (0x80 >> k):
                    mk |= 0xF << (28 - 4 * k)
            fp = Var("fpscr", "u32")
            out = [Assign("fpscr", X.bor(X.band(fp, u(~mk & 0xFFFFFFFF)),
                                         X.band(X.cast("u32", fbits(b)), u(mk))))]
            self.notes.append(f"mtfsf at {i.addr:08x}: FPSCR kept, rounding mode not modelled")
            return out + (self.cr1_fp() if i.rc else [])
        elif o == "mtfsfi":
            sh = 28 - 4 * i.crfd
            fp = Var("fpscr", "u32")
            return [Assign("fpscr", X.bor(X.band(fp, u(~(0xF << sh) & 0xFFFFFFFF)), u(i.imm << sh)))] + (
                self.cr1_fp() if i.rc else [])
        elif o in ("mtfsb0", "mtfsb1"):
            fp = Var("fpscr", "u32")
            bit = 1 << (31 - i.crbd)
            e2 = X.bor(fp, u(bit)) if o == "mtfsb1" else X.band(fp, u(~bit & 0xFFFFFFFF))
            return [Assign("fpscr", e2)] + (self.cr1_fp() if i.rc else [])
        elif o == "mcrfs":
            fp = Var("fpscr", "u32")
            return [Assign(f"c{i.crfd}{CRB[j]}", X.band(X.shr(fp, 31 - (4 * i.crfs + j)), X.ONE)) for j in range(4)]
        elif o == "fsqrt" or o == "fsqrts":
            raise TranslateError(f"{o} at {i.addr:08x}: not a 750CL instruction")
        else:
            raise TranslateError(f"unsupported instruction {o} at {i.addr:08x}")
        if sgl:
            e = X.fround(e)
        out.append(Assign(f"f{d}", e))
        if sgl or sgl is None:
            out.append(Assign(f"p{d}", F(d)))       # single-precision results fill ps1 too (750CL paired-single mode)
        if i.rc:
            out += self.cr1_fp()
        return out

    def ps_op(self, i):
        o = i.op
        d = i.f.get("frd")
        a0 = F(i.fra) if "fra" in i.f else None
        a1 = P(i.fra) if "fra" in i.f else None
        b0 = F(i.frb) if "frb" in i.f else None
        b1 = P(i.frb) if "frb" in i.f else None
        c0 = F(i.frc) if "frc" in i.f else None
        c1 = P(i.frc) if "frc" in i.f else None
        rnd = X.fround

        def ar(op, x, y):
            return rnd(Call({"+": "px_fadd", "-": "px_fsub", "*": "px_fmul"}[op], [x, y], "f64"))

        def div(x, y):
            self.helpers.add("fdiv")
            return rnd(Call("px_fdiv", [x, y], "f64"))

        def fma(fn, x, y, z):
            return Call("ppc_" + fn, [x, y, z], "f64")

        if o.startswith("ps_cmp"):
            x, y = (a0, b0) if o.endswith("0") else (a1, b1)
            un = X.flag_or(X.compare("!=", x, x), X.compare("!=", y, y))
            return self.setcmp(i.crfd, X.compare("<", x, y), X.compare(">", x, y), X.compare("==", x, y), un)
        e0 = e1 = None
        if o == "ps_add":
            e0, e1 = ar("+", a0, b0), ar("+", a1, b1)
        elif o == "ps_sub":
            e0, e1 = ar("-", a0, b0), ar("-", a1, b1)
        elif o == "ps_mul":
            e0, e1 = ar("*", a0, c0), ar("*", a1, c1)
        elif o == "ps_div":
            e0, e1 = div(a0, b0), div(a1, b1)
        elif o == "ps_muls0":
            e0, e1 = ar("*", a0, c0), ar("*", a1, c0)
        elif o == "ps_muls1":
            e0, e1 = ar("*", a0, c1), ar("*", a1, c1)
        elif o in ("ps_madd", "ps_msub", "ps_nmadd", "ps_nmsub"):
            fn = "f" + o[3:] + "s"
            e0, e1 = fma(fn, a0, c0, b0), fma(fn, a1, c1, b1)
        elif o == "ps_madds0":
            e0, e1 = fma("fmadds", a0, c0, b0), fma("fmadds", a1, c0, b1)
        elif o == "ps_madds1":
            e0, e1 = fma("fmadds", a0, c1, b0), fma("fmadds", a1, c1, b1)
        elif o == "ps_sum0":
            e0, e1 = ar("+", a0, b1), c1
        elif o == "ps_sum1":
            e0, e1 = c0, ar("+", a0, b1)
        elif o == "ps_sel":
            e0, e1 = Call("ppc_fsel", [a0, c0, b0], "f64"), Call("ppc_fsel", [a1, c1, b1], "f64")
        elif o == "ps_res":  # fres's table estimate on each slot (TcPaired)
            e0, e1 = Call("ppc_fres", [b0], "f64"), Call("ppc_fres", [b1], "f64")
        elif o == "ps_rsqrte":  # frsqrte's table estimate, rounded to single
            e0, e1 = rnd(Call("ppc_frsqrte", [b0], "f64")), rnd(Call("ppc_frsqrte", [b1], "f64"))
        elif o == "ps_neg":
            e0, e1 = X.fneg(b0), X.fneg(b1)
        elif o == "ps_abs":
            e0, e1 = Call("ppc_fabs", [b0], "f64"), Call("ppc_fabs", [b1], "f64")
        elif o == "ps_nabs":
            e0, e1 = Call("ppc_fnabs", [b0], "f64"), Call("ppc_fnabs", [b1], "f64")
        elif o == "ps_mr":
            e0, e1 = b0, b1
        elif o.startswith("ps_merge"):
            e0 = a0 if o[-2] == "0" else a1
            e1 = b0 if o[-1] == "0" else b1
        else:
            raise TranslateError(f"unsupported instruction {o} at {i.addr:08x}")
        t0, t1 = self.temp("f64"), self.temp("f64")
        out = [Assign(t0, e0), Assign(t1, e1), Assign(f"f{d}", Var(t0, "f64")), Assign(f"p{d}", Var(t1, "f64"))]
        if i.rc:
            out += self.cr1_fp()
        return out


class Clobber(Assign):
    """A register a mocked callee leaves 0 (not a value of this function's own)."""
    __slots__ = ()


# ------------------------------------------------------------------------------------------------------- driver
ARG_REGS = [f"r{k}" for k in range(3, 11)] + [f"f{k}" for k in range(1, 9)]


def all_stmts(blocks):
    for b in blocks:
        yield from b.stmts
        if isinstance(b.term, Switch):
            yield from b.term.default


def fill_auto_args(ft, blocks):
    """A call DP's meta does not list passes every argument register the function set (own writes, parameters)."""
    defined = {stg for _, _, stg, _ in ft.sig.params}
    for s in all_stmts(blocks[1:]):
        if not isinstance(s, (Clobber, CallS)):
            defined |= s.writes()
    defined |= {"r3", "r4", "f1"} if any(isinstance(s, CallS) for s in all_stmts(blocks)) else set()  # call results, r3:r4 too
    regs = [r for r in ARG_REGS if r in defined]
    for s in all_stmts(blocks):
        if isinstance(s, CallS) and s.auto:
            s.args = [("r", int(r[1:]) - 3, R(int(r[1:]))) if r[0] == "r" else ("f", int(r[1:]) - 1, F(int(r[1:])))
                      for r in regs] + [x for x in s.args if x[0] == "r12"]


def var_types(ft, blocks):
    from .passes import children
    types = {n: k for n, k, _, _ in ft.sig.params}
    types.update(ft.temps)

    def walk(e):
        if isinstance(e, Var):
            types.setdefault(e.name, e.ty)
        for c in children(e):
            walk(c)
    for b in blocks:
        sts = list(b.stmts) + (list(b.term.default) if isinstance(b.term, Switch) else [])
        for s in sts:
            for w in s.writes():
                types.setdefault(w, ft.temps.get(w) or vtype(w))
            for e in s.exprs():
                walk(e)
        for e in b.term.exprs():
            walk(e)
    types["g_"] = "u32"
    return types


def helper_walk(dol, t):
    """The instructions of the save/restore helper chain entered at t up to its blr (FunctionTranslator.is_helper's
    rule), or None when t is not a helper entry."""
    if not dol.has(t, 4):
        return None
    out = []
    a = t
    for n in range(40):
        if not dol.has(a, 4):
            return None
        i = dol.insn(a)
        if i.op == "bclr" and (i.bo & 0x14) == 0x14 and not i.lk:
            return out if n > 0 else None
        if i.op in ("stw", "stfd", "lwz", "lfd", "psq_st", "psq_l") and i.ra == 11:
            out.append(i)
        elif i.op == "mtspr" and i.spr == 8 and i.rd == 0:
            out.append(i)
        elif i.op == "or" and i.ra == 1 and i.rs == 11 and i.rb == 11:
            out.append(i)
        else:
            return None
        a += 4
    return None


FRAME_REG = re.compile(r"([rf])(11|1[4-9]|2\d|3[01])")


def frame_entry(entry_vals):
    """A helper entry's registers at entry: r11 and r14..r31 from tc_inr, f14..f31 from tc_inf (DP's TcVectors.frame,
    vectors.txt X), in place of the 0 every other function starts them at (f11 is no frame register)."""
    for n in entry_vals:
        m = FRAME_REG.fullmatch(n)
        if m and n != "f11":
            k = int(m.group(2))
            entry_vals[n] = Call("tc_inr", [u(k)], "u32") if m.group(1) == "r" else Call("tc_inf", [u(k)], "f64")


def indirect_self_sites(ft, blocks):
    """Find where an indirect linked branch can call this body using the default callee memory effects."""
    from .passes import Fn, Propagator
    if not any(isinstance(s, CallS) and isinstance(s.target, Var) and ft.insn(s.addr).lk for s in all_stmts(blocks)):
        return set()
    probe = Propagator(Fn(blocks, var_types(ft, blocks), (ft.facts.stack_lo, ft.facts.ram[1])),
                       {}, track_stack=True, call_effects=False)
    probe.run(probe=True)
    return {a for a, target in probe.targets.items() if ft.insn(a).lk and target == ft.entry}


def translate_function(dol, entry, sig, facts, body, comments=False, structured=True, optimise=True, returns=None):
    """(C text, FunctionTranslator) for the function at entry whose body is [(lo, hi_exclusive)]. returns: the
    whole executable's return kinds (returns.analyse), for callees DP's meta does not describe. A helper entry
    (helper_walk) is its whole chain to the blr, whatever body Ghidra gave it (it splits the chains), with its frame."""
    from . import emit, passes
    walk = helper_walk(dol, entry)
    if walk is not None:
        body = [(entry, entry + 4 * len(walk) + 4)]
    if returns:
        sig.returns = {**returns, **(sig.returns or {})}
    ft = FunctionTranslator(dol, entry, sig, facts, body, comments=comments)
    blocks = ft.build()
    if sig.generic:
        r = {"r": "u32", "f": "f64", "v": "void"}.get((returns or {}).get(entry)) or generic_ret(blocks)
        if r != sig.ret:
            sig.ret = r
            ft = FunctionTranslator(dol, entry, sig, facts, body, comments=comments)
            blocks = ft.build()
    if sites := indirect_self_sites(ft, blocks):
        ft = FunctionTranslator(dol, entry, sig, facts, body, comments=comments)
        ft.indirect_self = sites
        blocks = ft.build()
    fill_auto_args(ft, blocks)
    types = var_types(ft, blocks)
    attach_exit_regs(blocks, types)
    if HAS_LAST2:
        exit_f2(blocks, types)
    if sig.generic:
        exit_f1(blocks, types, (returns or {}).get(entry), sig.ret)
    fn = passes.Fn(blocks, types, (facts.stack_lo, facts.ram[1]))
    if ft.recursive:
        recursive_state(ft, fn)
    params = {n for n, _, _, _ in sig.params}
    entry_vals = {n: passes.zero(t) for n, t in types.items()
                  if n not in params and n not in ft.temps and n not in ("g_", "sp_")}
    if walk is not None:
        frame_entry(entry_vals)
    if "r12" in entry_vals and reads_r12_on_entry(dol, entry):
        entry_vals["r12"] = Call("tc_inr", [u(12)], "u32")
    if ft.recursive:
        entry_vals = {n: v for n, v in entry_vals.items() if n not in ft.rec_regs}
    if optimise:
        passes.optimise(fn, entry_vals, ft.notes, returns=sig.returns)
    else:
        passes.remove_unreachable(fn)
        passes.choose_calls(fn, ft.notes, sig.returns)
    src = emit.function_text(ft, fn, structured)
    if len(src) > 58000:                # DP's work.c cap is 60 KB: the lean call form, then compact
        src = emit.function_text(ft, fn, structured, lean=True)
        if len(src) > 58000:
            src = emit.compact(src)
        if len(src) > 58000:
            src = emit.compact(emit.function_text(ft, fn, structured, dense=True))
    return src, ft
