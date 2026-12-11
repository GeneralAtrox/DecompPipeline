"""Position-independent ROM routines run from RAM at an address known only at run time: a routine a game copies to
a stack buffer by hand and calls through a pointer (cartridge flash libraries do this for their ID and program
loops). gba_translate emits gba_pic_run, which the dispatcher calls when it meets a RAM address it has no case for:
it compares the RAM there with each candidate's ROM bytes and, on a match, runs the candidate's translation.

A candidate is a function the census reached through a code pointer whose behaviour cannot depend on where it runs:
no calls, SWIs or status-register access, no reads of r15 except literal loads (the copy carries the pool, so the
folded constant is what RAM holds; the compare covers the pool), and every way out a return.

Nearest existing: gba_indirect.map_copy - maps a copy whose RAM address is a constant at translation time; a stack
buffer's address is not.
"""
from insn import PC, M32, writes_pc, is_return

SPAN_MAX = 0x200


def span(i):
    """(start, end) of the bytes instruction i depends on: itself, and the pool word of a literal load."""
    if i.kind == "mem" and i.rn == PC:
        a = (i.pc + i.op2[1] if i.up else i.pc - i.op2[1]) & M32 & ~3
        return min(i.addr, a), max(i.addr + i.size, a + 4)
    return i.addr, i.addr + i.size


def pops_return(prev, i):
    """`pop {rN}; bx rN`: the Thumb compilers' return through a popped register."""
    return (prev is not None and i.kind == "bx" and prev.kind == "block" and prev.load and prev.rn == 13
            and bool(prev.rlist >> i.rm & 1) and prev.addr + prev.size == i.addr)


def position_independent(i, keys, prev=None):
    if i.kind in ("swi", "mrs", "msr", "undef") or (i.kind == "b" and i.link):
        return False
    if i.kind == "b":
        return (i.target, i.tthumb) in keys
    if writes_pc(i):
        return is_return(i) or pops_return(prev, i)
    if i.kind == "mem" and i.rn == PC:
        return i.load and i.op2[0] == "imm" and i.pre and not i.wb and i.width == 4 and i.rd != PC
    if i.kind == "dp":
        return i.rn != PC and not (i.op2[0] in ("reg", "rs") and PC in (i.op2[1], i.op2[3]))
    if i.kind in ("block", "mem"):
        return i.rn != PC and not (i.kind == "block" and i.rlist >> PC & 1)
    return True


def candidates(census, funcs, pointed):
    """[(key, start, halfwords)] for the pointed-to functions that may run from anywhere."""
    out = []
    for key in sorted(pointed):
        insns = funcs.get(key)
        if not insns or insns[0].key != key:
            continue
        keys = {i.key for i in insns}
        if not all(position_independent(i, keys, p) for p, i in zip([None] + insns, insns)):
            continue
        lo = min(span(i)[0] for i in insns)
        hi = max(span(i)[1] for i in insns)
        if lo != key[0] or hi - lo > SPAN_MAX:
            continue
        out.append((key, lo, [census.word(a, 2) for a in range(lo, hi, 2)]))
    return out


def emit(cands, names):
    """C for gba_pic_run (a static helper of the dispatcher's unit), or [] when there are no candidates."""
    if not cands:
        return []
    words, rows = [], []
    for key, lo, half in cands:
        rows.append("    {0x%08Xu, %du, %du, %du}," % (key[0], int(key[1]), len(words), len(half)))
        words += half
    out = ["static const uint16_t gba_pic_code[] = {"]
    out += ["    " + ", ".join("0x%04Xu" % w for w in words[k:k + 12]) + "," for k in range(0, len(words), 12)]
    out += ["};", "static const struct { uint32_t addr, t, off, n; } gba_pic[] = {"] + rows + ["};", ""]
    out += ["static int gba_pic_run(gba_cpu_t *cpu)", "{",
            "    uint32_t pc = cpu->pc, first, k, j;",
            "    if (pc < 0x02000000u || pc >= 0x04000000u)", "        return 0;",
            "    first = gba_r16(cpu, pc);",
            "    for (k = 0u; k < sizeof gba_pic / sizeof gba_pic[0]; k++) {",
            "        if (gba_pic[k].t != cpu->t || gba_pic_code[gba_pic[k].off] != first)", "            continue;",
            "        for (j = 1u; j < gba_pic[k].n; j++)",
            "            if (gba_r16(cpu, pc + 2u * j) != gba_pic_code[gba_pic[k].off + j])", "                break;",
            "        if (j == gba_pic[k].n) {",
            "            cpu->pc = gba_pic[k].addr;", "            gba_dispatch(cpu);", "            return 1;", "        }",
            "    }", "    return 0;", "}", ""]
    return out
