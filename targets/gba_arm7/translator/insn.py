"""The instruction record shared by the GBA ARM7TDMI translator: arm_decode and thumb_decode produce it, gba_census walks
it, gba_emit lowers it to C and gba_ref_interp executes it. Thumb instructions decode to the ARM operation they are
defined as (ARM7TDMI data sheet, Thumb formats 1-19), so one set of semantics serves both states.

Operand 2 / memory offset forms:
  ("imm", value, carry)      carry None keeps C, 0/1 is the rotated immediate's carry out
  ("reg", rm, type, n)       immediate shift, normalised: LSR/ASR #0 are #32, ROR #0 is RRX (type RRX, n 1)
  ("rs", rm, type, rs)       shift by the bottom byte of register rs (ARM register-specified shift)

Nearest existing: tools/arm7_translate.py - decodes ARM words inline inside its emitter (no Thumb, no record an
oracle interpreter could share).
"""
from dataclasses import dataclass

AND, EOR, SUB, RSB, ADD, ADC, SBC, RSC, TST, TEQ, CMP, CMN, ORR, MOV, BIC, MVN = range(16)
LOGICAL = {AND, EOR, TST, TEQ, ORR, MOV, BIC, MVN}
NO_WRITE = {TST, TEQ, CMP, CMN}
LSL, LSR, ASR, ROR, RRX = range(5)
SP, LR, PC = 13, 14, 15
AL = 14
M32 = 0xFFFFFFFF
ROM_BASE = 0x08000000


@dataclass
class Insn:
    addr: int
    size: int
    thumb: bool
    kind: str = "undef"   # dp mul mull mem block swp b bx swi mrs msr undef
    cond: int = AL
    pc: int = 0           # what a read of r15 gives
    op: int = 0
    s: bool = False
    rd: int = 0
    rn: int = 0
    rm: int = 0
    rs: int = 0
    op2: tuple = ()
    load: bool = False
    width: int = 4        # bytes moved by mem / swp
    signed: bool = False
    pre: bool = True
    up: bool = True
    wb: bool = False
    rlist: int = 0
    user: bool = False
    link: bool = False
    acc: bool = False
    target: int = 0
    tthumb: bool = False
    imm: int = 0          # swi number, msr field mask
    spsr: bool = False
    pcmode: str = "arm"   # how a write to r15 lands: arm (&~3, ARM), thumb (&~1, Thumb), bx (bit 0 picks)
    store_pc: int = 0     # what a store of r15 writes (ARM7TDMI: address + 12)

    @property
    def key(self):
        return (self.addr, self.thumb)


def sext(v, bits):
    v &= (1 << bits) - 1
    return v - (1 << bits) if v >> (bits - 1) else v


def ror(v, n):
    n &= 31
    return ((v >> n) | (v << (32 - n))) & M32 if n else v & M32


def writes_pc(i):
    """True when the instruction can change r15 other than by falling through (a branch, a load or ALU write)."""
    if i.kind in ("b", "bx"):
        return True
    if i.kind == "dp":
        return i.rd == PC and i.op not in NO_WRITE
    if i.kind in ("mem", "swp"):
        return i.load and i.rd == PC
    if i.kind == "block":
        return i.load and bool(i.rlist >> PC & 1)
    return i.kind == "undef"


def is_return(i):
    """bx lr, mov pc, lr, pop {.., pc}, ldmfd sp!, {.., pc}: leaves the function to its caller."""
    if i.kind == "bx" and i.rm == LR:
        return True
    if i.kind == "dp" and i.rd == PC and i.op == MOV and i.op2[:2] == ("reg", LR):
        return True
    return i.kind == "block" and i.load and i.rn == SP and bool(i.rlist >> PC & 1)


def is_call_pair(prev, i):
    """mov lr, pc right before an indirect jump: an ARM call through a register (returns to i.addr + 4)."""
    if prev is None or prev.thumb or i.thumb or prev.cond != AL or i.cond != AL:
        return False
    if not (prev.kind == "dp" and prev.op == MOV and prev.rd == LR and not prev.s and prev.op2 == ("reg", PC, LSL, 0)):
        return False
    return prev.addr + 4 == i.addr and writes_pc(i) and i.kind in ("bx", "dp", "mem") and not is_return(i)
