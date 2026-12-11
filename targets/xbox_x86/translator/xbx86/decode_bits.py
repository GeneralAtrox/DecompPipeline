"""Meaning of the bit, double-shift, exchange and system instructions beyond decode.py and decode_ext.py: bsf bsr,
bt bts btr btc, shld shrd, cmpxchg xadd, xlatb, loop loope loopne, enter (level 0), pushfd popfd and salc. Port builds
(XBX86_PORT=1, set by the port kit) also give a meaning to the console's own instructions: int3 hlt rdtsc cpuid in
out cli sti. The judge never sees those translated: nothing can answer for them but the console. Written from the Intel
opcode map."""
import os

PORT = os.environ.get("XBX86_PORT") == "1"
BT = {0xA3: "bt", 0xAB: "bts", 0xB3: "btr", 0xBB: "btc"}
BT_GROUP = {4: "bt", 5: "bts", 6: "btr", 7: "btc"}
LOOP = {0xE0: "loopne", 0xE1: "loope", 0xE2: "loop"}
ONE = {0xD7: "xlatb", 0x9C: "pushfd", 0x9D: "popfd", 0xD6: "salc"}
TRAP = {0xCC: "int3", 0xF4: "hlt"}
IRQ = {0xFA: "cli", 0xFB: "sti"}


def meaning(ins, two, op, reg, rm, imm, osz):
    def E(bits):
        return ("r", rm[1], bits) if rm[0] == "r" else rm + (bits,)

    def set_(mn, *ops):
        ins.mn, ins.ops = mn, ops

    w = osz if op & 1 else 8
    if two:
        if op in (0xBC, 0xBD):
            set_("bsf" if op == 0xBC else "bsr", ("r", reg, osz), E(osz))
        elif op in BT:
            set_(BT[op], E(osz), ("r", reg, osz))
        elif op == 0xBA and reg >= 4:
            set_(BT_GROUP[reg], E(osz), ("i", imm & 0xFF, 8))
        elif op in (0xA4, 0xA5, 0xAC, 0xAD):
            cnt = ("i", imm & 0xFF, 8) if op in (0xA4, 0xAC) else ("r", 1, 8)
            set_("shld" if op < 0xA8 else "shrd", E(osz), ("r", reg, osz), cnt)
        elif op in (0xB0, 0xB1, 0xC0, 0xC1):
            set_("cmpxchg" if op < 0xC0 else "xadd", E(w), ("r", reg, w))
        elif PORT and op == 0x31:
            set_("rdtsc")
        elif PORT and op == 0xA2:
            set_("cpuid")
        return
    if osz != 32:
        return
    if op in ONE:
        set_(ONE[op])
    elif op in LOOP:
        rel = imm - 256 if imm & 0x80 else imm
        set_(LOOP[op], ("j", (ins.addr + ins.size + rel) & 0xFFFFFFFF))
    elif op == 0xC8 and imm >> 16 == 0:
        set_("enter", ("i", imm & 0xFFFF, 16))
    elif PORT and op in TRAP:
        set_(TRAP[op])
    elif PORT and op in IRQ:
        set_(IRQ[op])
    elif PORT and op in (0xE4, 0xE5, 0xEC, 0xED, 0xE6, 0xE7, 0xEE, 0xEF):
        port = ("i", imm & 0xFF, 8) if op in (0xE4, 0xE5, 0xE6, 0xE7) else ("r", 2, 16)
        set_("in" if op in (0xE4, 0xE5, 0xEC, 0xED) else "out", port, 32 if op & 1 else 8)
