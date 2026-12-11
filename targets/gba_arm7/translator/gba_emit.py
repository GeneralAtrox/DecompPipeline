"""Lowers one decoded ARM7TDMI instruction (insn.Insn, ARM or Thumb) to portable C over rt/gba_cpu.h: the per-
instruction half of gba_translate.py. Branches inside the function become gotos (a BL into its own body too), BL
a direct C call followed by a run-until-return, every other change of r15 an exit to the dispatcher (cpu->pc /
cpu->t, then return), with an inline switch over the jump-table targets the census found. ROM literal-pool loads fold to constants (the ROM is
read-only). Each emitted line is /W4 /WX clean under MSVC: no constant conditions, no unused locals or labels.

Nearest existing: tools/arm7_translate.py - emits ARM-state blocks that replay the AICA interpreter's cycle counts;
no Thumb, no interworking, no direct calls between translated functions.
"""
from insn import (AND, EOR, SUB, RSB, ADD, ADC, SBC, RSC, TST, TEQ, CMP, CMN, ORR, MOV, BIC, MVN,
                  LSL, NO_WRITE, LOGICAL, PC, LR, AL, M32, ROM_BASE, ror, is_call_pair)

CONDS = ["cpu->z", "!cpu->z", "cpu->c", "!cpu->c", "cpu->n", "!cpu->n", "cpu->v", "!cpu->v",
         "(cpu->c && !cpu->z)", "(!cpu->c || cpu->z)", "(cpu->n == cpu->v)", "(cpu->n != cpu->v)",
         "(!cpu->z && cpu->n == cpu->v)", "(cpu->z || cpu->n != cpu->v)"]
ADC_ARGS = {ADD: ("a", "b", "0u"), CMN: ("a", "b", "0u"), ADC: ("a", "b", "cpu->c"), SUB: ("a", "~b", "1u"),
            CMP: ("a", "~b", "1u"), SBC: ("a", "~b", "cpu->c"), RSB: ("b", "~a", "1u"), RSC: ("b", "~a", "cpu->c")}
LOGIC = {AND: "a & b", TST: "a & b", EOR: "a ^ b", TEQ: "a ^ b", ORR: "a | b", MOV: "b", BIC: "a & ~b", MVN: "~b"}


def h(v):
    return "0x%08Xu" % (v & M32)


def label(key):
    return "L%s_%08X" % ("t" if key[1] else "a", key[0])


class Ctx:
    """What one function's emission needs: its own instruction keys, every function's C name, the ROM and the
    jump tables; collects the labels its gotos use."""

    def __init__(self, keys, names, rom, tables, entry=None, long=frozenset()):
        self.keys, self.names, self.rom, self.tables = keys, names, rom, tables
        self.entry, self.long = entry, long                # long: (entry, BL key) pairs the census made branches
        self.used = set()

    def goto(self, target, thumb):
        key = (target & M32, bool(thumb))
        if key in self.keys:
            self.used.add(key)
            return ["goto %s;" % label(key)]
        return ["gba_jump(cpu, %s, %du);" % (h(target), int(thumb)), "return;"]

    def rom_word(self, a):
        o = a - ROM_BASE
        if a & 3 or not 0 <= o <= len(self.rom) - 4:
            return None
        return int.from_bytes(self.rom[o:o + 4], "little")


def reg(i, r):
    return h(i.pc) if r == PC else "cpu->r[%d]" % r


def exit_dyn(i, ctx, expr, mode):
    """Leave for the dispatcher at a computed address; jump-table targets inside the function resolve inline."""
    thumb = {"arm": "0u", "thumb": "1u"}.get(mode, "(j & 1u)")
    out = ["{", "uint32_t j = %s;" % expr, "gba_jump(cpu, j, %s);" % thumb]
    cases = [t for t in ctx.tables.get(i.key, ()) if (t, i.thumb) in ctx.keys]
    if cases and mode != "bx":
        out.append("switch (cpu->pc) {")
        for t in sorted(set(cases)):
            ctx.used.add((t, i.thumb))
            out.append("case %s: goto %s;" % (h(t), label((t, i.thumb))))
        out += ["default: break;", "}"]
    return out + ["return;", "}"]


def operand(i, op2, carry):
    """(declarations, expression) for operand 2; with carry the shifter's carry lands in local sc."""
    if op2[0] == "imm":
        return [], h(op2[1])
    if op2[0] == "reg" and op2[2] == LSL and op2[3] == 0:
        return [], reg(i, op2[1])
    n = "%du" % op2[3] if op2[0] == "reg" else "(%s & 0xFFu)" % reg(i, op2[3])
    if not carry:
        return [], "gba_shv(%s, %du, %s, cpu->c)" % (reg(i, op2[1]), op2[2], n)
    return ["uint32_t sc = cpu->c;"], "gba_shift(%s, %du, %s, &sc)" % (reg(i, op2[1]), op2[2], n)


def e_dp(i, ctx, prev):
    op, logic_s = i.op, i.s and i.op in LOGICAL
    decl, b = operand(i, i.op2, logic_s)
    out = ["{"] + decl + ["uint32_t b = %s;" % b]
    if op not in (MOV, MVN):
        out.append("uint32_t a = %s;" % reg(i, i.rn))
    if op in LOGIC:
        expr = LOGIC[op]
    else:
        x, y, cin = ADC_ARGS[op]
        expr = "gba_adc(cpu, %s, %s, %s, %d)" % (x, y, cin, int(i.s))
    if op in NO_WRITE:
        out.append("(void)%s;" % expr if op not in LOGIC else "gba_nz(cpu, %s);" % expr)
    else:
        out.append("uint32_t r = %s;" % expr)
        if logic_s:
            out.append("gba_nz(cpu, r);")
    if logic_s and decl:
        out.append("cpu->c = sc;")
    elif logic_s and i.op2[0] == "imm" and i.op2[2] is not None:
        out.append("cpu->c = %du;" % i.op2[2])
    if op in NO_WRITE:
        return out + ["}"], False
    if i.rd != PC:
        return out + ["cpu->r[%d] = r;" % i.rd, "}"], False
    if is_call_pair(prev, i):
        return out + call_dyn(i, "r") + ["}"], False
    return out + exit_dyn(i, ctx, "r", i.pcmode) + ["}"], True


def call_dyn(i, expr):
    """The second half of `mov lr, pc; bx rN`: an indirect call that returns to the next instruction."""
    mode = "(%s & 1u)" % expr if i.pcmode == "bx" else ("1u" if i.pcmode == "thumb" else "0u")
    return ["gba_jump(cpu, %s, %s);" % (expr, mode), "gba_dispatch(cpu);",
            "gba_run_until(cpu, %s);" % h(i.addr + i.size), "if (cpu->halted) return;"]


def load_expr(i):
    if i.width == 4:
        return "gba_ld32(cpu, ea)"
    if i.width == 2:
        return "gba_ld16s(cpu, ea)" if i.signed else "gba_ld16(cpu, ea)"
    return "gba_ld8s(cpu, ea)" if i.signed else "gba_r8(cpu, ea)"


def e_mem(i, ctx, prev):
    if i.load and i.rn == PC and i.op2[0] == "imm" and i.pre and not i.wb and i.width == 4 and not i.signed:
        a = (i.pc + i.op2[1] if i.up else i.pc - i.op2[1]) & M32
        w = ctx.rom_word(a & ~3)
        if w is not None and i.rd != PC:
            return ["cpu->r[%d] = %s;" % (i.rd, h(ror(w, (a & 3) * 8)))], False
    _, off = operand(i, i.op2, False)
    moved = "base" if off == h(0) else "base %s %s" % ("+" if i.up else "-", off)
    out = ["{", "uint32_t base = %s;" % reg(i, i.rn), "uint32_t ea = %s;" % (moved if i.pre else "base")]
    if not i.load:
        out.append("uint32_t val = %s;" % (h(i.store_pc) if i.rd == PC else reg(i, i.rd)))
    if i.wb:
        out.append("cpu->r[%d] = %s;" % (i.rn, moved))
    if not i.load:
        mask = {4: " & ~3u", 2: " & ~1u", 1: ""}[i.width]
        return out + ["gba_w%d(cpu, ea%s, val);" % (i.width * 8, mask), "}"], False
    if i.rd != PC:
        return out + ["cpu->r[%d] = %s;" % (i.rd, load_expr(i)), "}"], False
    if is_call_pair(prev, i):
        return out + ["uint32_t v = %s;" % load_expr(i)] + call_dyn(i, "v") + ["}"], False
    return out + exit_dyn(i, ctx, load_expr(i), i.pcmode) + ["}"], True


def e_block(i, ctx, prev):
    regs = [r for r in range(16) if i.rlist >> r & 1]
    n = len(regs)
    if i.user and i.load and PC in regs:
        return ["gba_unhandled(cpu, %s);" % h(i.addr), "return;"], True
    start = ((4 if i.pre else 0) if i.up else -4 * n + (0 if i.pre else 4)) & M32
    new = "base + %s" % h(4 * n) if i.up else "base - %s" % h(4 * n)
    out = ["{", "uint32_t base = cpu->r[%d];" % i.rn, "uint32_t ea = (base + %s) & ~3u;" % h(start)]
    if not i.load:
        for k, r in enumerate(regs):
            v = h(i.store_pc) if r == PC else ("(%s)" % new if r == i.rn and i.wb and k else reg(i, r))
            out.append("gba_w32(cpu, ea + %du, %s);" % (4 * k, v))
        if i.wb:
            out.append("cpu->r[%d] = %s;" % (i.rn, new))
        return out + ["}"], False
    out += ["uint32_t v%d = gba_r32(cpu, ea + %du);" % (r, 4 * k) for k, r in enumerate(regs)]
    if i.wb:
        out.append("cpu->r[%d] = %s;" % (i.rn, new))
    out += ["cpu->r[%d] = v%d;" % (r, r) for r in regs if r != PC]
    if PC in regs:
        return out + exit_dyn(i, ctx, "v15", i.pcmode) + ["}"], True
    return out + ["}"], False


def e_mul(i, ctx, prev):
    acc = " + cpu->r[%d]" % i.rn if i.acc else ""
    out = ["{", "uint32_t r = cpu->r[%d] * cpu->r[%d]%s;" % (i.rm, i.rs, acc)]
    if i.s:
        out.append("gba_nz(cpu, r);")
    return out + ["cpu->r[%d] = r;" % i.rd, "}"], False


def e_mull(i, ctx, prev):
    if i.signed:
        p = "(uint64_t)((int64_t)(int32_t)cpu->r[%d] * (int64_t)(int32_t)cpu->r[%d])" % (i.rm, i.rs)
    else:
        p = "(uint64_t)cpu->r[%d] * cpu->r[%d]" % (i.rm, i.rs)
    if i.acc:
        p += " + (((uint64_t)cpu->r[%d] << 32) | cpu->r[%d])" % (i.rn, i.rd)
    out = ["{", "uint64_t p = %s;" % p, "cpu->r[%d] = (uint32_t)p;" % i.rd, "cpu->r[%d] = (uint32_t)(p >> 32);" % i.rn]
    if i.s:
        out += ["cpu->n = (uint32_t)(p >> 63);", "cpu->z = p == 0u;"]
    return out + ["}"], False


def e_swp(i, ctx, prev):
    ld, st = ("gba_ld32(cpu, a)", "gba_w32(cpu, a & ~3u, ") if i.width == 4 else ("gba_r8(cpu, a)", "gba_w8(cpu, a, ")
    return ["{", "uint32_t a = cpu->r[%d];" % i.rn, "uint32_t old = %s;" % ld, "%scpu->r[%d]);" % (st, i.rm),
            "cpu->r[%d] = old;" % i.rd, "}"], False


def e_b(i, ctx, prev):
    if not i.link:
        return ctx.goto(i.target, i.tthumb), True
    key = (i.target, i.tthumb)
    out = ["cpu->r[%d] = %s;" % (LR, h((i.addr + i.size) | int(i.thumb)))]
    if (ctx.entry, i.key) in ctx.long:                 # agbcc's long branch inside a function
        return out + ctx.goto(i.target, i.tthumb), True
    if key in ctx.names:
        out.append("%s(cpu);" % ctx.names[key])
    else:
        out += ["gba_jump(cpu, %s, %du);" % (h(i.target), int(i.tthumb)), "gba_dispatch(cpu);"]
    return out + ["gba_run_until(cpu, %s);" % h(i.addr + i.size), "if (cpu->halted) return;"], False


def e_bx(i, ctx, prev):
    if is_call_pair(prev, i):
        return ["{", "uint32_t j = %s;" % reg(i, i.rm)] + call_dyn(i, "j") + ["}"], False
    return exit_dyn(i, ctx, reg(i, i.rm), "bx"), True


def e_swi(i, ctx, prev):
    return ["gba_swi(cpu, %du);" % i.imm, "if (cpu->halted) return;"], False


def e_mrs(i, ctx, prev):
    return ["cpu->r[%d] = %s;" % (i.rd, "cpu->spsr" if i.spsr else "gba_cpsr(cpu)")], False


def e_msr(i, ctx, prev):
    _, v = operand(i, i.op2, False)
    return ["gba_msr(cpu, %s, %du, %d);" % (v, i.imm, int(i.spsr))], False


def e_undef(i, ctx, prev):
    return ["gba_unhandled(cpu, %s);" % h(i.addr), "return;"], True


def emit(i, ctx, prev=None):
    """(C lines, ends): ends is True when control never falls through to the next instruction."""
    lines, ends = globals()["e_" + i.kind](i, ctx, prev)
    if i.cond == AL or i.kind == "undef":
        return lines, ends
    return ["if (%s) {" % CONDS[i.cond]] + lines + ["}"], False
