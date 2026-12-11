"""Lift Gekko data instructions into the translator's register and memory IR."""
from . import expr as X
from .decode import Insn, disasm
from .expr import Call, Const, Var, ZERO, u, s, load
from .ir import Assign, Comment, Store
from .regs import CA, CR, CRB, F, OV, P, R, RA0, SO, U64, crname
from .system import SystemOps


class TranslateError(Exception):
    pass


def mask32(mb, me):
    a = 0xFFFFFFFF >> mb
    b = (0xFFFFFFFF << (31 - me)) & 0xFFFFFFFF
    return (a & b) if mb <= me else (a | b)


def rotmask(x, sh, m):
    """((x rotl sh) & m) written with plain shifts where the mask allows."""
    sh &= 31
    if sh == 0:
        return X.band(x, u(m))
    low = (1 << sh) - 1
    if m & low == 0:
        return X.band(X.shl(x, sh), u(m))
    if m & ~low & 0xFFFFFFFF == 0:
        return X.band(X.shr(x, 32 - sh), u(m))
    return X.band(X.bor(X.shl(x, sh), X.shr(x, 32 - sh)), u(m))


def fbits(e):
    return Call("px_f2b", [e], U64)


def bitsf(e):
    return Call("px_b2f", [e], "f64")


def single(e):
    return X.fround(e)


class _QStore(Store):
    """A quantized store through a GQR only known at run time: px_q(gqr, ea, value)."""
    __slots__ = ("g",)

    def __init__(self, g, addr, val):
        super().__init__("px_q", addr, val)
        self.g = g

    def reads(self):
        return super().reads() | self.g.vars()

    def exprs(self):
        return [self.addr, self.val, self.g]

    def set_exprs(self, es):
        self.addr, self.val, self.g = es

    def size(self):
        return 4


ARITH_XO = {"add", "addc", "adde", "addme", "addze", "divw", "divwu", "mullw", "neg", "subf", "subfc", "subfe",
            "subfme", "subfze", "mulhw", "mulhwu"}
LOGIC = {"ori", "oris", "xori", "xoris", "andi.", "andis.", "slw", "srw", "sraw", "srawi", "cntlzw", "extsb", "extsh",
         "and", "or", "xor", "nand", "nor", "eqv", "andc", "orc"}
INT_LOADS = {"lwz", "lwzu", "lwzx", "lwzux", "lbz", "lbzu", "lbzx", "lbzux", "lhz", "lhzu", "lhzx", "lhzux", "lha",
             "lhau", "lhax", "lhaux", "lwbrx", "lhbrx", "lwarx"}
INT_STORES = {"stw", "stwu", "stwx", "stwux", "stb", "stbu", "stbx", "stbux", "sth", "sthu", "sthx", "sthux",
              "stwbrx", "sthbrx", "stwcx."}
FP_LOADS = {"lfs", "lfsu", "lfsx", "lfsux", "lfd", "lfdu", "lfdx", "lfdux"}
FP_STORES = {"stfs", "stfsu", "stfsx", "stfsux", "stfd", "stfdu", "stfdx", "stfdux", "stfiwx"}
FP_A = {"fadd", "fadds", "fsub", "fsubs", "fmul", "fmuls", "fdiv", "fdivs", "fmadd", "fmadds", "fmsub", "fmsubs",
        "fnmadd", "fnmadds", "fnmsub", "fnmsubs", "fres", "frsqrte", "fsel", "fsqrt", "fsqrts"}
FP_X = {"fcmpu", "fcmpo", "frsp", "fctiw", "fctiwz", "fneg", "fmr", "fnabs", "fabs", "mffs", "mtfsf", "mtfsfi",
        "mtfsb0", "mtfsb1", "mcrfs"}
NOPS = {"sync", "isync", "eieio", "dcbf", "dcbi", "dcbst", "dcbt", "dcbtst", "icbi", "tlbie", "tlbsync"}


class InstructionOps(SystemOps):
    """Lift arithmetic, register and memory instructions into statements."""
    def cr0(self, x):
        return [Assign("c0lt", X.compare("<", X.to_s32(x), s(0))), Assign("c0gt", X.compare(">", X.to_s32(x), s(0))),
                Assign("c0eq", X.compare("==", x, ZERO)), Assign("c0so", SO())]

    def cr1_fp(self):
        fp = Var("fpscr", "u32")
        return [Assign(f"c1{CRB[k]}", X.band(X.shr(fp, 31 - k), X.ONE)) for k in range(4)]

    def setcmp(self, crf, lt, gt, eq, so=None):
        return [Assign(f"c{crf}lt", lt), Assign(f"c{crf}gt", gt), Assign(f"c{crf}eq", eq),
                Assign(f"c{crf}so", so if so is not None else SO())]

    def ea_d(self, i):
        return X.add(RA0(i.ra), u(i.d))

    def ea_x(self, i):
        return X.add(RA0(i.ra), R(i.rb))

    def lift(self, i: Insn):
        o = i.op
        m = getattr(self, "op_" + o.replace(".", "_dot"), None)
        if m is not None:
            return m(i)
        if o in ARITH_XO:
            return self.xo_arith(i)
        if o in LOGIC:
            return self.logic(i)
        if o in INT_LOADS:
            return self.int_load(i)
        if o in INT_STORES:
            return self.int_store(i)
        if o in FP_LOADS:
            return self.fp_load(i)
        if o in FP_STORES:
            return self.fp_store(i)
        if o in FP_A or o in FP_X:
            return self.fp_op(i)
        if o.startswith("ps_"):
            return self.ps_op(i)
        if o.startswith("psq_"):
            return self.psq(i)
        if o in NOPS:
            return [Comment(o)] if self.comments else []
        raise TranslateError(f"unsupported instruction {o} at {i.addr:08x} ({disasm(i)})")

    # integer --------------------------------------------------------------------------------------------
    def op_addi(self, i):
        return [Assign(f"r{i.rd}", X.add(RA0(i.ra), u(i.simm)))]

    def op_addis(self, i):
        return [Assign(f"r{i.rd}", X.add(RA0(i.ra), u(i.simm << 16)))]

    def op_addic(self, i):
        a = R(i.ra)
        return [Assign("ca", X.compare("<", X.add(a, u(i.simm)), a)), Assign(f"r{i.rd}", X.add(a, u(i.simm)))]

    def op_addic_dot(self, i):
        return self.op_addic(i) + self.cr0(R(i.rd))

    def op_subfic(self, i):
        a = R(i.ra)
        return [Assign("ca", X.compare("<=", a, u(i.simm))), Assign(f"r{i.rd}", X.sub(u(i.simm), a))]

    def op_mulli(self, i):
        return [Assign(f"r{i.rd}", X.binop("*", R(i.ra), u(i.simm), "u32"))]

    def carry_chain(self, d, x, y, cin):
        """rD = x + y + cin with CA = the carry out (x, y, cin: u32 / flag expressions)."""
        t = self.temp(U64)
        tv = Var(t, U64)
        tot = X.binop("+", X.binop("+", X.cast(U64, x), X.cast(U64, y), U64), X.cast(U64, cin), U64)
        return t, [Assign(t, tot), Assign("ca", X.cast("u32", X.shr(tv, Const(32, U64)))),
                   Assign(f"r{d}", X.cast("u32", tv))]

    def xo_arith(self, i):
        o, d = i.op, i.rd
        a, b = R(i.ra), R(i.rb)
        out = []
        ov = None
        dv = R(d)
        if o == "add":
            r = X.add(a, b)
            ov = (a, b, r)
            out.append(Assign(f"r{d}", r))
        elif o == "addc":
            r = X.add(a, b)
            ov = (a, b, r)
            out += [Assign("ca", X.compare("<", r, a)), Assign(f"r{d}", r)]
        elif o in ("adde", "addme", "addze", "subfe", "subfme", "subfze"):
            x = X.bnot(a) if o.startswith("subf") else a
            y = b if o in ("adde", "subfe") else u(0xFFFFFFFF) if o.endswith("me") else ZERO
            r = X.add(X.add(x, y), CA())
            ov = (x, y, r)
            ovp = self.ov_expr(*ov) if i.oe else None
            _, st = self.carry_chain(d, x, y, CA())
            out += ([Assign("ov", ovp)] if ovp is not None else []) + st
            ov = None
            if i.oe:
                out.append(Assign("so", X.flag_or(SO(), OV())))
        elif o == "subf":
            r = X.sub(b, a)
            ov = (X.bnot(a), b, r)
            out.append(Assign(f"r{d}", r))
        elif o == "subfc":
            r = X.sub(b, a)
            ov = (X.bnot(a), b, r)
            out += [Assign("ca", X.compare("<=", a, b)), Assign(f"r{d}", r)]
        elif o == "neg":
            if i.oe:
                out += [Assign("ov", X.compare("==", a, u(0x80000000))), Assign("so", X.flag_or(SO(), OV()))]
            out.append(Assign(f"r{d}", X.neg(a)))
        elif o == "mullw":
            if i.oe:
                p = X.binop("*", X.cast("s64", X.to_s32(a)), X.cast("s64", X.to_s32(b)), "s64")
                out += [Assign("ov", X.compare("!=", p, X.cast("s64", X.to_s32(X.binop("*", a, b, "u32"))))),
                        Assign("so", X.flag_or(SO(), OV()))]
            out.append(Assign(f"r{d}", X.binop("*", a, b, "u32")))
        elif o == "mulhw":
            out.append(Assign(f"r{d}", Call("ppc_mulhw", [X.to_s32(a), X.to_s32(b)], "u32")))
        elif o == "mulhwu":
            out.append(Assign(f"r{d}", Call("ppc_mulhwu", [a, b], "u32")))
        elif o == "divw":
            if i.oe:
                bad = X.flag_or(X.compare("==", b, ZERO),
                                X.flag_and(X.compare("==", a, u(0x80000000)), X.compare("==", b, u(0xFFFFFFFF))))
                out += [Assign("ov", bad), Assign("so", X.flag_or(SO(), OV()))]
            out.append(Assign(f"r{d}", X.to_u32(Call("ppc_divw", [X.to_s32(a), X.to_s32(b)], "s32"))))
        elif o == "divwu":
            if i.oe:
                out += [Assign("ov", X.compare("==", b, ZERO)), Assign("so", X.flag_or(SO(), OV()))]
            out.append(Assign(f"r{d}", Call("ppc_divwu", [a, b], "u32")))
        else:
            raise TranslateError(o)
        if ov is not None and i.oe:
            out = [Assign("ov", self.ov_expr(*ov)), Assign("so", X.flag_or(SO(), OV()))] + out
        if i.rc:
            out += self.cr0(dv)
        return out

    def ov_expr(self, x, y, r):
        """Signed overflow of r = x + y (+ carry): x and y have one sign and r the other."""
        return X.cast("u32", X.shr(X.band(X.bxor(x, r), X.bxor(y, r)), 31))

    def logic(self, i):
        o = i.op
        rs, d = R(i.rs), i.ra
        out = []
        if o in ("ori", "oris", "xori", "xoris", "andi.", "andis."):
            imm = i.uimm << 16 if o in ("oris", "xoris", "andis.") else i.uimm
            fn = {"o": X.bor, "x": X.bxor, "a": X.band}[o[0]]
            out.append(Assign(f"r{d}", fn(rs, u(imm))))
        elif o == "srawi":
            n = i.sh
            if n == 0:
                out += [Assign("ca", ZERO), Assign(f"r{d}", rs)]
            else:
                out += [Assign("ca", X.flag_and(X.compare("<", X.to_s32(rs), s(0)),
                                                 X.compare("!=", X.band(rs, u((1 << n) - 1)), ZERO))),
                        Assign(f"r{d}", X.to_u32(X.binop(">>", X.to_s32(rs), s(n), "s32")))]
        elif o in ("cntlzw", "extsb", "extsh"):
            e = {"cntlzw": lambda: Call("ppc_cntlzw", [rs], "u32"),
                 "extsb": lambda: X.to_u32(X.cast("s8", rs)),
                 "extsh": lambda: X.to_u32(X.cast("s16", rs))}[o]()
            out.append(Assign(f"r{d}", e))
        else:
            rb = R(i.rb)
            if o == "slw":
                e = X.cond(X.compare("!=", X.band(rb, u(0x20)), ZERO), ZERO, X.shl(rs, X.band(rb, u(31))))
            elif o == "srw":
                e = X.cond(X.compare("!=", X.band(rb, u(0x20)), ZERO), ZERO, X.shr(rs, X.band(rb, u(31))))
            elif o == "sraw":
                big = X.compare("!=", X.band(rb, u(0x20)), ZERO)
                sign = X.to_u32(X.binop(">>", X.to_s32(rs), s(31), "s32"))
                sh = X.to_u32(X.binop(">>", X.to_s32(rs), X.to_s32(X.band(rb, u(31))), "s32"))
                lost = X.cond(big, rs, X.band(rs, X.sub(X.shl(X.ONE, X.band(rb, u(31))), X.ONE)))
                out.append(Assign("ca", X.flag_and(X.compare("<", X.to_s32(rs), s(0)),
                                                    X.compare("!=", lost, ZERO))))
                e = X.cond(big, sign, sh)
            else:
                e = {"and": lambda: X.band(rs, rb), "or": lambda: X.bor(rs, rb) if i.rs != i.rb else rs,
                     "xor": lambda: X.bxor(rs, rb), "nand": lambda: X.bnot(X.band(rs, rb)),
                     "nor": lambda: X.bnot(X.bor(rs, rb)), "eqv": lambda: X.bnot(X.bxor(rs, rb)),
                     "andc": lambda: X.band(rs, X.bnot(rb)), "orc": lambda: X.bor(rs, X.bnot(rb))}[o]()
            out.append(Assign(f"r{d}", e))
        if i.rc:
            out += self.cr0(R(d))
        return out

    def op_rlwinm(self, i):
        out = [Assign(f"r{i.ra}", rotmask(R(i.rs), i.sh, mask32(i.mb, i.me)))]
        return out + (self.cr0(R(i.ra)) if i.rc else [])

    def op_rlwnm(self, i):
        e = Call("ppc_rlwinm", [R(i.rs), X.to_s32(X.band(R(i.rb), u(31))), s(i.mb), s(i.me)], "u32")
        return [Assign(f"r{i.ra}", e)] + (self.cr0(R(i.ra)) if i.rc else [])

    def op_rlwimi(self, i):
        m = mask32(i.mb, i.me)
        e = X.bor(X.band(R(i.ra), u(~m & 0xFFFFFFFF)), rotmask(R(i.rs), i.sh, m))
        return [Assign(f"r{i.ra}", e)] + (self.cr0(R(i.ra)) if i.rc else [])

    def op_cmp(self, i):
        a, b = X.to_s32(R(i.ra)), X.to_s32(R(i.rb))
        return self.setcmp(i.crfd, X.compare("<", a, b), X.compare(">", a, b), X.compare("==", R(i.ra), R(i.rb)))

    def op_cmpi(self, i):
        a, b = X.to_s32(R(i.ra)), s(i.simm)
        return self.setcmp(i.crfd, X.compare("<", a, b), X.compare(">", a, b), X.compare("==", R(i.ra), u(i.simm)))

    def op_cmpl(self, i):
        a, b = R(i.ra), R(i.rb)
        return self.setcmp(i.crfd, X.compare("<", a, b), X.compare(">", a, b), X.compare("==", a, b))

    def op_cmpli(self, i):
        a, b = R(i.ra), u(i.uimm)
        return self.setcmp(i.crfd, X.compare("<", a, b), X.compare(">", a, b), X.compare("==", a, b))

    # CR / XER / SPR ----------------------------------------------------------------------------------------
    def crlogic(self, i):
        a, b = CR(i.crba), CR(i.crbb)
        o = i.op
        e = {"crand": lambda: X.flag_and(a, b), "cror": lambda: X.flag_or(a, b), "crxor": lambda: X.flag_xor(a, b),
             "crnand": lambda: X.lnot(X.flag_and(a, b)), "crnor": lambda: X.lnot(X.flag_or(a, b)),
             "creqv": lambda: X.lnot(X.flag_xor(a, b)), "crandc": lambda: X.flag_and(a, X.lnot(b)),
             "crorc": lambda: X.flag_or(a, X.lnot(b))}[o]()
        if i.crba == i.crbb and o in ("crxor", "creqv"):
            e = Const(0 if o == "crxor" else 1, "bool")
        return [Assign(crname(i.crbd), e)]

    op_crand = op_cror = op_crxor = op_crnand = op_crnor = op_creqv = op_crandc = op_crorc = crlogic

    def op_mcrf(self, i):
        if i.crfd == i.crfs:
            return []
        return [Assign(f"c{i.crfd}{x}", Var(f"c{i.crfs}{x}", "flag")) for x in CRB]

    def op_mfcr(self, i):
        e = ZERO
        for k in range(32):
            e = X.bor(e, X.shl(X.cast("u32", CR(k)), 31 - k)) if k != 31 else X.bor(e, X.cast("u32", CR(k)))
        return [Assign(f"r{i.rd}", e)]

    def op_mtcrf(self, i):
        out = []
        for fld in range(8):
            if i.crm & (0x80 >> fld):
                for j in range(4):
                    out.append(Assign(crname(4 * fld + j), X.band(X.shr(R(i.rs), 31 - (4 * fld + j)), X.ONE)))
        return out

    def op_mcrxr(self, i):
        return self.setcmp(i.crfd, SO(), OV(), CA(), ZERO)[:3] + [Assign(f"c{i.crfd}so", ZERO)] + [
            Assign("so", ZERO), Assign("ov", ZERO), Assign("ca", ZERO)]

    # memory -----------------------------------------------------------------------------------------------
    def int_load(self, i):
        o = i.op
        upd = o.endswith("u") or o.endswith("ux")
        ea = self.ea_x(i) if o.endswith("x") else self.ea_d(i)
        out = []
        if upd:
            out.append(Assign(f"r{i.ra}", ea))
            ea = R(i.ra)
        base = o.rstrip("x").rstrip("u") if o not in ("lwarx", "lwbrx", "lhbrx") else o
        if base in ("lwz", "lwarx"):
            e = load("rd32", ea)
        elif base == "lbz":
            e = X.to_u32(load("rd8", ea))
        elif base == "lhz":
            e = X.to_u32(load("rd16", ea))
        elif base == "lha":
            e = X.to_u32(X.cast("s16", load("rd16", ea)))
        elif base == "lhbrx":
            t = self.temp("u32")
            out.append(Assign(t, X.to_u32(load("rd16", ea))))
            tv = Var(t, "u32")
            e = X.bor(X.band(X.shl(tv, 8), u(0xFF00)), X.shr(tv, 8))
        elif base == "lwbrx":
            t = self.temp("u32")
            out.append(Assign(t, load("rd32", ea)))
            tv = Var(t, "u32")
            e = X.bor(X.bor(X.shl(tv, 24), X.band(X.shl(tv, 8), u(0xFF0000))),
                      X.bor(X.band(X.shr(tv, 8), u(0xFF00)), X.shr(tv, 24)))
        else:
            raise TranslateError(o)
        out.append(Assign(f"r{i.rd}", e))
        return out

    def int_store(self, i):
        o = i.op
        upd = o.endswith("u") or o.endswith("ux")
        ea = self.ea_x(i) if o.endswith("x") or o == "stwcx." else self.ea_d(i)   # stwcx. is indexed too
        rs = R(i.rs if "rs" in i.f else i.rd)
        base = o.rstrip("x").rstrip("u") if o not in ("stwcx.", "stwbrx", "sthbrx") else o
        out = []
        if base in ("stw", "stwcx."):
            out.append(Store("wr32", ea, rs))
        elif base == "sth":
            out.append(Store("wr16", ea, X.cast("u16", rs)))
        elif base == "stb":
            out.append(Store("wr8", ea, X.cast("u8", rs)))
        elif base == "sthbrx":
            out.append(Store("wr16", ea, X.cast("u16", X.bor(X.band(X.shl(rs, 8), u(0xFF00)),
                                                              X.band(X.shr(rs, 8), u(0xFF))))))
        elif base == "stwbrx":
            out.append(Store("wr32", ea, X.bor(X.bor(X.shl(rs, 24), X.band(X.shl(rs, 8), u(0xFF0000))),
                                               X.bor(X.band(X.shr(rs, 8), u(0xFF00)), X.shr(rs, 24)))))
        else:
            raise TranslateError(o)
        if upd:
            out.append(Assign(f"r{i.ra}", ea))
        if o == "stwcx.":
            out += self.setcmp(0, X.ZERO, X.ZERO, X.ONE)
        return out

    def op_lmw(self, i):
        t = self.temp("u32")
        out = [Assign(t, self.ea_d(i))]
        for k, r in enumerate(range(i.rd, 32)):
            out.append(Assign(f"r{r}", load("rd32", X.add(Var(t, "u32"), u(4 * k)))))
        return out

    def op_stmw(self, i):
        t = self.temp("u32")
        out = [Assign(t, self.ea_d(i))]
        for k, r in enumerate(range(i.rd, 32)):
            out.append(Store("wr32", X.add(Var(t, "u32"), u(4 * k)), R(r)))
        return out

    def op_lswi(self, i):
        nb = i.nb or 32
        t = self.temp("u32")
        out = [Assign(t, RA0(i.ra))]
        r = i.rd - 1
        for k in range(nb):
            if k % 4 == 0:
                r = (r + 1) % 32
                out.append(Assign(f"r{r}", ZERO))
            out.append(Assign(f"r{r}", X.bor(R(r), X.shl(X.to_u32(load("rd8", X.add(Var(t, "u32"), u(k)))),
                                                        24 - 8 * (k % 4)))))
        return out

    def op_stswi(self, i):
        nb = i.nb or 32
        t = self.temp("u32")
        out = [Assign(t, RA0(i.ra))]
        r = i.rd - 1
        for k in range(nb):
            if k % 4 == 0:
                r = (r + 1) % 32
            out.append(Store("wr8", X.add(Var(t, "u32"), u(k)), X.cast("u8", X.shr(R(r), 24 - 8 * (k % 4)))))
        return out

    def op_dcbz(self, i):
        t = self.temp("u32")
        out = [Assign(t, X.band(self.ea_x(i), u(0xFFFFFFE0)))]
        for k in range(8):
            out.append(Store("wr32", X.add(Var(t, "u32"), u(4 * k)), ZERO))
        return out

    def op_dcbz_l(self, i):
        self.notes.append(f"dcbz_l at {i.addr:08x}: zeroes the line as dcbz (locked cache not modelled)")
        return self.op_dcbz(i)

    def fp_load(self, i):
        o = i.op
        upd = o.endswith("u") or o.endswith("ux")
        ea = self.ea_x(i) if o.endswith("x") else self.ea_d(i)
        out = []
        if upd:
            out.append(Assign(f"r{i.ra}", ea))
            ea = R(i.ra)
        if o.startswith("lfs"):
            out += [Assign(f"f{i.rd}", X.cast("f64", load("rdf32", ea))), Assign(f"p{i.rd}", F(i.rd))]
        else:
            out.append(Assign(f"f{i.rd}", load("rdf64", ea)))
        return out

    def fp_store(self, i):
        o = i.op
        upd = o.endswith("u") or o.endswith("ux")
        ea = self.ea_x(i) if o.endswith("x") else self.ea_d(i)
        fs = F(i.rs if "rs" in i.f else i.rd)
        if o == "stfiwx":
            out = [Store("wr32", ea, X.cast("u32", fbits(fs)))]
            self.helpers.add("bits")
        elif o.startswith("stfs"):
            out = [Store("wrf32d", ea, fs)]
        else:
            out = [Store("wrf64", ea, fs)]
        if upd:
            out.append(Assign(f"r{i.ra}", ea))
        return out

    # floating point --------------------------------------------------------------------------------------
    def gqr(self, idx):
        if idx not in self.gqr_written and f"gqr{idx}" in self.facts.fixed:
            return self.facts.fixed[f"gqr{idx}"]
        return None

    def psq(self, i):
        o = i.op
        upd = o.endswith("u") or o.endswith("ux")
        ea = self.ea_x(i) if o.endswith("x") else self.ea_d(i)
        out = []
        if upd:
            out.append(Assign(f"r{i.ra}", ea))
            ea = R(i.ra)
        else:
            t = self.temp("u32")
            out.append(Assign(t, ea))
            ea = Var(t, "u32")
        g = self.gqr(i.i)
        if o.startswith("psq_l"):
            if g is None:
                self.helpers.add("psq")
                gv = Var(f"gqr{i.i}", "u32")
                e0 = Call("px_dq", [gv, ea], "f64")
                e1 = Const(1.0, "f64") if i.w else Call("px_dq", [gv, X.add(ea, Call("px_qsize", [
                    X.band(X.shr(gv, 16), u(7))], "u32"))], "f64")
            else:
                typ, sc = (g >> 16) & 7, (g >> 24) & 0x3F
                sc = sc - 64 if sc & 0x20 else sc
                size = {4: 1, 6: 1, 5: 2, 7: 2}.get(typ, 4)
                e0 = self.dq(typ, sc, ea)
                e1 = Const(1.0, "f64") if i.w else self.dq(typ, sc, X.add(ea, u(size)))
            t0, t1 = self.temp("f64"), self.temp("f64")
            out += [Assign(t0, e0), Assign(t1, e1), Assign(f"f{i.frd}", Var(t0, "f64")),
                    Assign(f"p{i.frd}", Var(t1, "f64"))]
            return out
        # store
        if g is None:
            self.helpers.add("psq")
            gv = Var(f"gqr{i.i}", "u32")
            out.append(_QStore(gv, ea, F(i.frd)))
            if not i.w:
                out.append(_QStore(gv, X.add(ea, Call("px_qsize", [X.band(gv, u(7))], "u32")), P(i.frd)))
            return out
        typ, sc = g & 7, (g >> 8) & 0x3F
        sc = sc - 64 if sc & 0x20 else sc
        size = {4: 1, 6: 1, 5: 2, 7: 2}.get(typ, 4)
        out += self.q(typ, sc, ea, F(i.frd))
        if not i.w:
            out += self.q(typ, sc, X.add(ea, u(size)), P(i.frd))
        return out

    def dq(self, typ, sc, ea):
        if typ not in (4, 5, 6, 7):
            return X.cast("f64", load("rdf32", ea))
        raw = {4: lambda: load("rd8", ea), 5: lambda: load("rd16", ea),
               6: lambda: X.cast("s8", load("rd8", ea)), 7: lambda: X.cast("s16", load("rd16", ea))}[typ]()
        v = X.cast("f64", raw)
        if sc:
            v = X.binop("*", v, Const(2.0 ** -sc, "f64"), "f64")
        return X.fround(v)

    def q(self, typ, sc, ea, v):
        if typ not in (4, 5, 6, 7):
            return [Store("wrf32d", ea, v)]
        lo, hi = {4: (0, 255), 5: (0, 65535), 6: (-128, 127), 7: (-32768, 32767)}[typ]
        self.helpers.add("quant")
        e = Call("px_quant", [v, Const(2.0 ** sc, "f64"), s(lo), s(hi)], "s32")
        if typ in (4, 6):
            return [Store("wr8", ea, X.cast("u8", e))]
        return [Store("wr16", ea, X.cast("u16", e))]
