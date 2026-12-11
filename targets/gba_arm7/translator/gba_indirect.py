"""Indirect-target discovery for gba_census: finds the code no direct branch reaches.

* Code pointers stored as data: every aligned ROM word that is a Thumb pointer (bit 0 set) or a word-aligned ARM
  pointer whose target looks like a function start (Thumb `push {.., lr}`, ARM `stmdb sp!, {.., lr}`, or a short
  clean leaf that returns), or any cleanly decoding entry of a table of such pointers. Callback tables, IRQ handler tables, task and state-machine tables and every
  `ldr rN, =fn` literal land here.
* Code pointers in discovered code's literal pools: the same, but any start whose code decodes cleanly (hand-written
  library routines that open with a load, not a push).
* Code copied from ROM to IWRAM/EWRAM: a RAM address D used as code (a jump target outside the ROM, or stored to
  the IRQ vector 0x03007FFC) that a function copies to from ROM address S (DMA source/destination/control
  registers, or SWI CpuSet/CpuFastSet r0/r1/r2, with registers tracked from literal pools) maps D onto S's bytes; D is
  translated at its RAM address from S's image, over the copy's size (an interrupt dispatcher or sound mixer run from IWRAM).

Nearest existing: targets/xbox_x86/tools/census_starts.py - finds x86 function starts from relocations and call
targets; no Thumb pointers and no ROM-to-RAM code copies.
"""
from array import array

from insn import ADD, SUB, RSB, AND, ORR, EOR, BIC, MOV, MVN, LSL, LSR, NO_WRITE, AL, PC, ROM_BASE, M32

RAM_REGIONS = ((0x02000000, 0x40000), (0x03000000, 0x8000))
DMA_REGS = (0x040000B0, 0x040000E0)
COPY_SWIS = (0x0B, 0x0C)
IRQ_VECTOR = 0x03007FFC
LEAF_MAX = 64
TABLE_RUN = 4


def ram_region(a):
    for base, size in RAM_REGIONS:
        if base <= a < base + size:
            return base, size
    return None


def looks_like_start(census, key):
    """True when key is a plausible function start: a frame-saving prologue, or a short clean leaf."""
    a, thumb = key
    if not census.mapped(a, 2 if thumb else 4):
        return False
    w = census.word(a, 2 if thumb else 4)
    if thumb and (w & 0xFF00) == 0xB500:
        return True
    if not thumb and (w & 0xFFFF4000) == 0xE92D4000:
        return True
    insns, calls, tables = census.walk(key)
    if not insns or len(insns) > LEAF_MAX or calls or tables:
        return False
    if any(i.kind in ("undef", "swi", "mrs", "msr") for i in insns):
        return False
    return insns[-1].kind == "bx" and insns[-1].rm == 14


def pointer_entries(census):
    """Function keys named by aligned ROM words (code pointers stored as data or in literal pools)."""
    rom = census.rom
    words = array("I")
    words.frombytes(rom[:len(rom) & ~3])
    lo, hi = ROM_BASE, ROM_BASE + len(rom)
    seen, out, run = {}, set(), []
    for w in list(words) + [0]:
        key = None
        if lo <= w < hi:
            key = (w & ~1, True) if w & 1 else ((w, False) if not w & 3 else None)
        if key is not None and key[1]:
            run.append(key)
        elif run:
            _table_run(census, run, seen, out)
            run = []
        if key is None:
            continue
        ok = seen.get(key)
        if ok is None:
            ok = seen[key] = looks_like_start(census, key)
        if ok:
            out.add(key)
    return out


def _table_run(census, run, seen, out):
    """A run of TABLE_RUN or more consecutive Thumb pointers, most of them function starts, is a handler table:
    its other entries need only decode cleanly (hand-written handlers that open with a move or a load)."""
    if len(run) < TABLE_RUN:
        return
    starts = sum(1 for k in run if seen.setdefault(k, looks_like_start(census, k)))
    if 2 * starts < len(run):
        return
    out.update(k for k in run if seen[k] or clean_code(census, k))


def copy_size(v):
    """Bytes moved by an enabled DMA control word (count, 16/32-bit), else None."""
    if not v >> 31:
        return None
    return ((v & 0xFFFF) or 0x10000) * (4 if v >> 26 & 1 else 2)


def clean_code(census, key):
    """True when key's code walks without an undefined instruction (a pointer a code literal names)."""
    insns, _, _ = census.walk(key)
    return bool(insns) and not any(i.kind == "undef" for i in insns)


def literal_entries(census, funcs):
    """Function keys named by literal-pool words that discovered code loads (`ldr rN, =fn`): a weaker shape test
    than for data words, because translated code itself names them. A Thumb pointer (bit 0) needs only to decode
    cleanly; an even word could be any data address, so it needs the full start test."""
    out = set()
    lo, hi = ROM_BASE, ROM_BASE + len(census.rom)
    for insns in funcs.values():
        for i in insns:
            v = _literal(census, i)
            if v is None or not lo <= v < hi or (not v & 1 and v & 3):
                continue
            key = (v & ~1, True) if v & 1 else (v, False)
            if key not in funcs and (clean_code(census, key) if v & 1 else looks_like_start(census, key)):
                out.add(key)
    return out


def _literal(census, i):
    if i.kind == "mem" and i.load and i.rn == PC and i.op2[0] == "imm" and i.pre and not i.wb and i.width == 4:
        a = (i.pc + i.op2[1] if i.up else i.pc - i.op2[1]) & M32
        if not a & 3 and census.mapped(a, 4):
            return census.word(a)
    return None


def _dp_value(i, consts):
    """The constant a data-processing instruction leaves in rd when its inputs are known (`bic r0, #1` on a
    literal, `lsl r1, r1, #2`, `mov r2, #0x40`, `neg r1, r1`), else None."""
    op2 = i.op2
    if op2[0] == "imm":
        b = op2[1]
    elif op2[0] == "reg" and op2[1] in consts and op2[2] in (LSL, LSR) and op2[3] < 32:
        b = consts[op2[1]] << op2[3] if op2[2] == LSL else consts[op2[1]] >> op2[3]
    else:
        return None
    if i.op in (MOV, MVN):
        return (b if i.op == MOV else ~b) & M32
    if i.rn not in consts or i.rn == PC:
        return None
    a = consts[i.rn]
    ops = {ADD: a + b, SUB: a - b, RSB: b - a, AND: a & b, ORR: a | b, EOR: a ^ b, BIC: a & ~b}
    return ops[i.op] & M32 if i.op in ops else None


def stores(census, insns):
    """Yields (insn, value stored or None, address or None, {reg: constant}) for one function, tracking registers
    loaded from literal pools along its instructions in address order."""
    consts = {}
    for i in insns:
        v = _literal(census, i)
        if v is not None:
            consts[i.rd] = v
            continue
        if i.kind == "mem" and not i.load and i.op2[0] == "imm" and i.rn in consts:
            ea = (consts[i.rn] + (i.op2[1] if i.up else -i.op2[1])) & M32
            yield i, consts.get(i.rd), ea, consts
        elif i.kind == "swi":
            yield i, None, None, consts
        if i.kind == "dp" and i.cond == AL and i.rd != PC and i.op not in NO_WRITE:
            v = _dp_value(i, consts)
            if v is not None:
                consts[i.rd] = v
                continue
        if i.kind in ("dp", "mem", "mul", "mrs") and not (i.kind == "mem" and not i.load):
            consts.pop(i.rd, None)
        if i.kind == "b" and i.link:
            t = census.decode(i.target, i.tthumb)        # bl CpuSet: a library stub that is one SWI
            if t is not None and t.kind == "swi":
                yield t, None, None, consts
            consts = {k: v for k, v in consts.items() if k >= 4}
        if i.kind == "block" and i.load:
            consts = {k: v for k, v in consts.items() if not i.rlist >> k & 1}


def copies(census, insns, wanted):
    """[(ram address, rom source, bytes, thumb)]: the copies one function makes from ROM to a RAM address used as
    code (wanted), by DMA (source, destination, control written to a channel's registers) or SWI CpuSet/
    CpuFastSet (r0, r1, r2)."""
    out, dma = [], {}
    for i, val, ea, consts in stores(census, insns):
        if i.kind == "swi":
            if i.imm in COPY_SWIS and 0 in consts and 1 in consts and 2 in consts:
                n = consts[2] & 0x1FFFFF
                job = (consts[0], consts[1], n * 4 if i.imm == 0x0C or consts[2] >> 26 & 1 else n * 2)
            else:
                continue
        elif DMA_REGS[0] <= ea < DMA_REGS[1] and val is not None:
            ch, reg = divmod(ea - DMA_REGS[0], 12)
            dma.setdefault(ch, {})[reg] = val
            if reg != 8 or not {0, 4} <= set(dma[ch]):
                continue
            job = (dma[ch][0], dma[ch][4], copy_size(val) or 0)
        else:
            continue
        src, dst, size = job
        if ROM_BASE <= src < ROM_BASE + len(census.rom) and dst & ~1 in wanted and ram_region(dst & ~3) and size:
            out.append((dst & ~1, src, size, wanted[dst & ~1]))
    return out


def wanted_ram(census, funcs, external):
    """{RAM address: thumb} used as code: jump targets outside the ROM, and values stored to the IRQ vector."""
    out = {k[0]: k[1] for k in external if ram_region(k[0])}
    for insns in funcs.values():
        for i, val, ea, consts in stores(census, insns):
            if ea == IRQ_VECTOR and val is not None and ram_region(val & ~3):
                out[val & ~1] = bool(val & 1)
    return out


def map_copy(census, dst, src, size, thumb):
    """Maps dst's RAM onto the ROM image from src (the copy moves whole units, so offsets match); returns the
    entry in the state the code is entered in."""
    s = src & ~1
    base, room = ram_region(dst)
    n = min(size, base + room - dst, ROM_BASE + len(census.rom) - s)
    census.add_segment(dst, s - ROM_BASE, n)
    return (dst, thumb)
