"""Meaning of the instructions beyond decode.py's first integer subset: string instructions (with rep), the flag
instructions, jecxz, SSE1 (decode_sse.py) and MMX (decode_mmx.py). Operands of a string instruction: (width in bits,
rep prefix byte or None). Written from the Intel opcode map."""
from . import decode_bits, decode_mmx, decode_sse, decode_x87

STRING = {0xA4: "movs", 0xA5: "movs", 0xA6: "cmps", 0xA7: "cmps", 0xAA: "stos", 0xAB: "stos", 0xAC: "lods",
          0xAD: "lods", 0xAE: "scas", 0xAF: "scas"}
SIMPLE = {0x9E: "sahf", 0x9F: "lahf", 0xFC: "cld", 0xFD: "std", 0xF8: "clc", 0xF9: "stc", 0xF5: "cmc"}


def meaning(ins, two, op, reg, rm, imm, osz, rep):
    if two:
        decode_sse.meaning(ins, op, reg, rm, imm, osz, rep)
        if ins.mn is None and ins.why is None and not rep:
            decode_mmx.meaning(ins, op, reg, rm, imm, osz, rep)
        if ins.mn is None and ins.why is None and not rep:
            decode_bits.meaning(ins, two, op, reg, rm, imm, osz)
    elif op in STRING:
        ins.mn, ins.ops = STRING[op], (osz if op & 1 else 8, rep)
    elif rep:
        if op == 0xC3:  # "rep ret": a return
            ins.mn, ins.ops = "ret", (("i", 0, 16),)
    elif 0xD8 <= op <= 0xDF or op == 0x9B:
        decode_x87.meaning(ins, op, reg, rm, osz)
    elif op in SIMPLE:
        ins.mn = SIMPLE[op]
    elif op == 0xE3 and osz == 32:
        rel = imm - 256 if imm & 0x80 else imm
        ins.mn, ins.ops = "jecxz", (("j", (ins.addr + ins.size + rel) & 0xFFFFFFFF),)
    else:
        decode_bits.meaning(ins, two, op, reg, rm, imm, osz)
