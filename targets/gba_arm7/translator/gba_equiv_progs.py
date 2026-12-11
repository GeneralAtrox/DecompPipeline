"""The programs the GBA translator's equivalence oracle (gba_equiv.py) runs both ways: hand-written ARM and Thumb
routines covering the ALU and barrel-shifter carry, every condition, MUL/MLA and the long multiplies, LDRH/LDRSB/LDRSH
and unaligned loads, LDM/STM addressing modes, SWP, MRS/MSR, loops, BL, ARM<->Thumb interworking (mov lr, pc; bx and
the _call_via_rN veneer), PUSH/POP, both jump-table shapes and SWI; then seeded random ARM data-processing and Thumb
ALU sequences. ARM routines log r0-r11 (r11 = CPSR) through r12 after each step, Thumb ones r0-r6 through r7.

Nearest existing: tests/test_fmac.py - hand-made SH-4 cases for one instruction; no program builder, no ARM.
"""
import random

from gba_asm import (Asm, I, Rg, Rs, dp, mul, mull, mem, memh, block, b, bx, swi, mrs, msr, swp, t_shift, t_addsub,
                     t_imm, t_alu, t_hi, t_ldrpc, t_memreg, t_memsh, t_memimm, t_memh, t_sprel, t_addr, t_addsp,
                     t_push, t_pop, t_ldm, t_bcond, t_swi, t_b, t_bl)
from insn import (AND, EOR, SUB, RSB, ADD, ADC, SBC, RSC, TST, TEQ, CMP, CMN, ORR, MOV, BIC, MVN,
                  LSL, LSR, ASR, ROR, ROM_BASE)

BUF, EWRAM = 0x03000000, 0x02000000
INTERESTING = [0, 1, 2, 7, 31, 32, 33, 255, 256, 0x7FFFFFFF, 0x80000000, 0xFFFFFFFF, 0xFFFFFFFE, 0x55555555,
               0x0000FFFF, 0x8000FFFF]
LOG = block(False, 12, 0x0FFF, wb=True)            # stmia r12!, {r0-r11}
TLOG = t_ldm(False, 7, 0x7F)                       # stmia r7!, {r0-r6}


def arm_logged(a, *ops):
    for op in ops:
        a.arm(op, mrs(11), LOG)


def p_arm_alu(a):
    a.label("arm_alu")
    a.arm(dp(MOV, 12, 0, I(BUF)))
    arm_logged(a, dp(ADD, 0, 1, Rg(2), True), dp(ADC, 3, 4, Rg(5), True), dp(SUB, 6, 7, Rg(8), True),
               dp(SBC, 9, 10, Rg(1), True), dp(RSB, 2, 3, Rg(4), True), dp(RSC, 5, 6, Rg(7), True),
               dp(CMP, 0, 1, Rg(2), True), dp(CMN, 0, 3, Rg(4), True), dp(TST, 0, 5, I(0xF0000000), True),
               dp(TEQ, 0, 6, Rg(7, LSL, 1), True), dp(AND, 0, 1, I(0x80000000), True),
               dp(MOV, 1, 0, Rg(2, LSL, 31), True), dp(MOV, 3, 0, Rg(4, LSR, 0), True),
               dp(MOV, 4, 0, Rg(5, ASR, 0), True), dp(MOV, 5, 0, Rg(6, ROR, 7), True),
               dp(MOV, 6, 0, Rg(7, ROR, 0), True), dp(MOV, 7, 0, Rs(8, LSL, 1), True),
               dp(MOV, 8, 0, Rs(9, LSR, 2), True), dp(MOV, 9, 0, Rs(10, ASR, 3), True),
               dp(MOV, 10, 0, Rs(1, ROR, 4), True), dp(ORR, 0, 1, Rs(2, LSL, 3), True),
               dp(EOR, 1, 2, Rs(3, LSR, 4), True), dp(BIC, 2, 3, Rs(4, ASR, 5), True),
               dp(MVN, 3, 0, Rs(4, ROR, 5), True), dp(ADD, 4, 5, Rs(6, LSL, 7)),
               dp(ADD, 5, 15, I(4)), dp(ADD, 6, 1, Rs(15, LSL, 2)), dp(ADC, 7, 8, Rg(9, ASR, 4), True),
               msr(I(0xF0000000), 8), msr(("r", 3), 8), dp(MOV, 8, 0, I(0x3FC), True))
    for c in range(14):
        a.arm(dp(ADD, c % 11, c % 11, I(1 << c), cond=c), dp(ADD, 0, 1, Rg(c % 11), True, cond=13 - c))
        a.arm(mrs(11), LOG)
    a.arm(bx(14))


def p_arm_mul(a):
    a.label("arm_mul")
    a.arm(dp(MOV, 12, 0, I(BUF)))
    arm_logged(a, mul(0, 1, 2, s=True), mul(3, 4, 5, 6, acc=True, s=True), mul(7, 8, 9),
               mull(0, 1, 2, 3, s=True), mull(4, 5, 6, 7, signed=True, s=True),
               mull(8, 9, 10, 1, acc=True, s=True), mull(2, 3, 4, 5, signed=True, acc=True, s=True),
               mull(6, 7, 0, 0, signed=True), mull(9, 10, 2, 2, acc=True))
    a.arm(bx(14))


def p_arm_mem(a):
    a.label("arm_mem")
    a.arm(dp(MOV, 12, 0, I(BUF)), dp(MOV, 11, 0, I(EWRAM)), block(False, 11, 0x07FF, up=True, wb=False),
          dp(AND, 9, 9, I(0x3C)), dp(AND, 10, 10, I(0x1C)))
    ops = [memh(True, 0, 11, 2, 1), memh(True, 1, 11, 3, 1), memh(True, 2, 11, 5, 2), memh(True, 3, 11, 6, 3),
           memh(True, 4, 11, 7, 3), mem(True, 5, 11, 9, byte=True), mem(True, 6, 11, 1), mem(True, 7, 11, 6),
           memh(False, 1, 11, 0x46, 1), mem(False, 2, 11, 0x4B, byte=True), mem(False, 3, 11, 0x4D),
           mem(True, 0, 11, Rg(9)), mem(True, 1, 11, ("r", 10, LSL, 2), up=True),
           memh(True, 2, 11, (10,), 2), memh(False, 4, 11, (9,), 1, up=True)]
    for op in ops:
        a.arm(op, dp(MOV, 11, 0, I(EWRAM)), mrs(8), block(False, 12, 0x01FF, wb=True))
    a.arm(dp(MOV, 8, 0, I(EWRAM)), dp(ADD, 8, 8, I(0x80)),
          mem(True, 0, 8, 4, pre=False, up=True), mem(True, 1, 8, 8, pre=True, wb=True), mem(False, 15, 8, 4),
          block(False, 8, 0x00FE, pre=True, up=False, wb=True), block(True, 8, 0x003C, pre=True, up=True),
          block(False, 8, 0x0106, pre=False, up=False, wb=True), block(True, 8, 0x00C0, pre=False, up=False),
          block(False, 8, 0x0181, pre=False, up=True, wb=True), block(True, 8, 0x0003, pre=True, up=False),
          swp(5, 6, 8), swp(7, 5, 8, byte=True), block(False, 12, 0x01FF, wb=True), bx(14))


def p_arm_flow(a):
    a.label("arm_flow")
    a.arm(block(False, 13, 0x4FF0, pre=True, up=False, wb=True), dp(MOV, 12, 0, I(BUF)),
          dp(MOV, 4, 0, I(0)), dp(MOV, 5, 0, I(10)))
    a.label("af_loop")
    a.arm(dp(ADD, 4, 4, Rg(5)), dp(SUB, 5, 5, I(1), True), dp(ADD, 4, 4, I(1), cond=12), b("af_loop", cond=1),
          b("arm_leaf", link=True), mem(True, 3, 15, 0), b("af_skip"))
    a.word(lambda pc, L: L["thumb_leaf"] | 1)
    a.label("af_skip")
    a.arm(dp(MOV, 14, 0, Rg(15)), bx(3), mem(False, 0, 12, 4, pre=False),
          dp(AND, 0, 1, I(3)), mem(True, 15, 15, ("r", 0, LSL, 2)), dp(MOV, 0, 0, Rg(0)))
    for k in range(4):
        a.word(lambda pc, L, k=k: L["af_case%d" % k])
    for k in range(4):
        a.label("af_case%d" % k)
        a.arm(dp(ADD, 6, 4, I(17 * (k + 1))), b("af_join"))
    a.label("af_join")
    a.arm(swi(5), block(False, 12, 0x00FF, wb=True), block(True, 13, 0x4FF0, wb=True), bx(14))
    a.label("arm_leaf")
    a.arm(mul(0, 4, 5, 4, acc=True), dp(ADD, 0, 0, Rg(4, LSR, 1)), bx(14))
    a.label("thumb_leaf")
    a.thumb(t_push(0x10, lr=True), t_imm(0, 4, 9), t_alu(13, 0, 4), t_addsub(0, 0, 0, 3, True), t_pop(0x10),
            t_pop(0x02), t_hi(3, 0, 1))


def p_thumb(a):
    a.align(4)
    a.label("thumb_main")
    a.thumb(t_push(0xF0, lr=True), t_ldrpc(7, "tm_buf"),
            t_shift(0, 0, 1, 3), t_shift(1, 2, 3, 0), t_shift(2, 4, 5, 31), t_shift(0, 6, 6, 0), TLOG,
            t_addsub(0, 0, 1, 2), t_addsub(1, 3, 4, 5, True), t_imm(0, 0, 200), t_imm(1, 1, 7), TLOG,
            t_imm(2, 2, 255), t_imm(3, 3, 1), TLOG)
    for op in range(16):
        a.thumb(t_alu(op, op % 7, (op * 3 + 1) % 7), TLOG)
    a.thumb(t_hi(0, 8, 0), t_hi(2, 0, 8), t_hi(1, 0, 9), t_hi(2, 1, 13), t_hi(0, 1, 15), TLOG,
            t_ldrpc(0, "tm_lit"), t_addsp(True, 8), t_sprel(False, 0, 0), t_sprel(False, 1, 7), t_sprel(True, 2, 0),
            t_addr(True, 3, 4), t_addr(False, 4, 2), TLOG, t_ldrpc(6, "tm_ew"), t_imm(0, 5, 3),
            t_memreg(False, False, 1, 6, 5), t_memreg(False, True, 2, 6, 5), t_memreg(True, False, 3, 6, 5),
            t_memreg(True, True, 4, 6, 5), t_memsh(0, 0, 0, 6, 5), t_memsh(0, 1, 1, 6, 5), t_memsh(1, 0, 2, 6, 5),
            t_memsh(1, 1, 3, 6, 5), t_memimm(False, False, 0, 6, 3), t_memimm(True, True, 4, 6, 13),
            t_memh(False, 1, 6, 9), t_memh(True, 2, 6, 9), t_memimm(True, False, 5, 6, 1), TLOG,
            t_ldm(True, 6, 0x0F), TLOG, t_addsp(False, 8), t_imm(0, 0, 5))
    a.label("tm_loop")
    a.thumb(t_imm(2, 1, 3), t_imm(3, 0, 1), t_bcond(1, "tm_loop"), t_bcond(2, "tm_cs"), t_imm(0, 2, 99))
    a.label("tm_cs")
    a.thumb(t_swi(6), TLOG, t_b("tm_over"), 0xDEFE)
    a.label("tm_over")
    a.thumb(t_bl("thumb_leaf"), t_ldrpc(3, "tm_armleaf"), t_bl("call_via_r3"), TLOG,
            t_imm(0, 0, 2), t_shift(0, 0, 0, 2), t_ldrpc(1, "tm_tabp"), t_addsub(0, 0, 0, 1),
            t_memimm(True, False, 0, 0, 0), t_hi(2, 15, 0))
    a.align(4)
    a.label("tm_tabp")
    a.word(lambda pc, L: L["tm_tab"])
    a.label("tm_tab")
    for k in range(4):
        a.word(lambda pc, L, k=k: L["tm_c%d" % k])
    for k in range(4):
        a.label("tm_c%d" % k)
        a.thumb(t_imm(0, 6, 11 * (k + 1)), t_b("tm_join"))
    a.label("tm_join")
    a.thumb(TLOG, t_pop(0xF0), t_pop(0x08), t_hi(3, 0, 3))
    a.label("call_via_r3")
    a.thumb(t_hi(3, 0, 3))
    a.align(4)
    for name, v in (("tm_buf", BUF), ("tm_lit", 0x12345678), ("tm_ew", EWRAM)):
        a.label(name)
        a.word(v)
    a.label("tm_armleaf")
    a.word(lambda pc, L: L["arm_leaf"])


def p_fuzz_arm(a, rng, n=160):
    a.label("fuzz_arm")
    a.arm(dp(MOV, 12, 0, I(BUF)))
    for _ in range(n):
        op, kind = rng.randrange(16), rng.randrange(4)
        o = (I(rng.choice([0, 1, 0xFF, 0x80000000, 0xF000000F, 0x3FC00, 0xC0000003])) if kind == 0 else
             Rg(rng.randrange(11), rng.randrange(4), rng.randrange(32)) if kind == 1 else
             Rs(rng.randrange(11), rng.randrange(4), rng.randrange(11)) if kind == 2 else Rg(rng.randrange(11)))
        s = op in (TST, TEQ, CMP, CMN) or rng.random() < 0.7
        cond = 14 if rng.random() < 0.6 else rng.randrange(14)
        if rng.random() < 0.9:
            ins = dp(op, rng.randrange(11), rng.randrange(11), o, s, cond)
        else:
            ins = mull(*rng.sample(range(11), 4), signed=rng.random() < 0.5, acc=rng.random() < 0.5, s=True)
        a.arm(ins, mrs(11), LOG)
    a.arm(bx(14))


def p_fuzz_thumb(a, rng, n=160):
    a.align(4)
    a.label("fuzz_thumb")
    a.thumb(t_imm(0, 7, 3), t_shift(0, 7, 7, 24))
    for k in range(n):
        r = [rng.randrange(7) for _ in range(3)]
        f = rng.randrange(5)
        op = (t_shift(rng.randrange(3), r[0], r[1], rng.randrange(32)) if f == 0 else
              t_addsub(rng.random() < 0.5, r[0], r[1], r[2], rng.random() < 0.5) if f == 1 else
              t_imm(rng.randrange(4), r[0], rng.randrange(256)) if f == 2 else t_alu(rng.randrange(16), r[0], r[1]))
        if rng.random() < 0.25:
            a.thumb(t_bcond(rng.randrange(14), "ft_s%d" % k), op)
            a.label("ft_s%d" % k)
        else:
            a.thumb(op)
        a.thumb(TLOG)
    a.thumb(t_hi(3, 0, 14))


ENTRIES = [("arm_alu", 0), ("arm_mul", 0), ("arm_mem", 0), ("arm_flow", 0), ("thumb_main", 1), ("fuzz_arm", 0),
           ("fuzz_thumb", 1)]


def build(seed):
    """(rom bytes, [(name, entry address | Thumb bit)]) for every program, fuzz drawn from seed."""
    rng = random.Random(seed)
    a = Asm(ROM_BASE)
    a.arm(b("arm_alu"))
    for p in (p_arm_alu, p_arm_mul, p_arm_mem, p_arm_flow, p_thumb):
        p(a)
    p_fuzz_arm(a, rng)
    p_fuzz_thumb(a, rng)
    rom = a.build()
    return rom, [(n, a.labels[n] | t) for n, t in ENTRIES]


def cases(seed, per_entry):
    """Starting registers r0-r12 and NZCV for each run: interesting edge values mixed with random words."""
    rng = random.Random(seed ^ 0x5EED)
    out = []
    for _ in range(per_entry):
        regs = [rng.choice(INTERESTING) if rng.random() < 0.5 else rng.getrandbits(32) for _ in range(13)]
        out.append((regs, rng.randrange(16)))
    return out
