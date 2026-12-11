"""setjmp and longjmp by their shape: SH-4 functions that save the callee-saved registers into a block, or load them back
and return into the code that saved them. Game-agnostic: the code is read, not its address or name, so a game whose copy
no library map names (Dynamite Cop's SHC runtime, 8c0ad328 / 8c0ad38e) is covered like one whose copy a map names.

A setjmp: one straight run of instructions up to rts (no branch, call or jump), storing r8..r15 and PR (through a
register: `sts pr,Rn` then the store) at offsets from r4 (r4 may move by `add #imm,r4`; fmov stores with @-r4 move it
too), and returning 0 in r0. It may store the other registers as well (SHC's saves every one).
A longjmp: one straight run up to rts loading r8..r15 and PR (`lds Rn,pr` of a word loaded from the block) from
offsets of r4. Its result is not read here (SHC's returns r5 through a static word). RF's fiber jump restores
SP and PR at offsets 0 and 8, and ends with a branch that makes a zero result return 1.

The translator (translate.py call_stmt) gives a setjmp call a host setjmp at the call site, so a later longjmp comes back
to the caller's own frame (tc_rt.h tc_setjmp_site); the library naming (targets/dreamcast_sh4/tools/libshape.py) gives
both registry names a kit module answers (port/sdk/guest_jmp.c). Nearest existing: decode.py - one instruction; this
reads one function's straight line of them.
"""
from .decode import decode

LIMIT = 160  # instructions read before giving up: SHC's setjmp has 51, its longjmp 59
SAVED = tuple(range(8, 16))  # r8..r15: what both must carry (the callee-saved registers and the stack pointer)
STOP = {"bra", "bsr", "braf", "bsrf", "jmp", "jsr", "bt", "bf", "bt/s", "bf/s", "rte", "trapa", "sleep", "illegal"}
STORES = ("mov.l@disp_st", "mov.l@_st", "mov.l@-_st")
NO_WRITE = ("tst", "cmp", "fcmp", "pref", "ocb", "lds", "ldc", "clrt", "sett", "clrmac", "nop", "fschg", "frchg")


def _run(u16, a):
    """The straight run and whether it ends in RF's tail, or None for unsupported control flow."""
    out = []
    for k in range(LIMIT):
        try:
            i = decode(u16(a + 2 * k), a + 2 * k)
            if i.word == 0x8b00 and k and out[-1].word == 0x8800 and (
                u16(i.addr + 2), u16(i.addr + 4), u16(i.addr + 6)
            ) == (0xe001, 0x000b, 0x0009):
                # RF's longjmp returns 1 when r0 is zero, after restoring the saved context.
                return out, True
        except Exception:  # noqa: BLE001  (outside the image)
            return None
        if i.op in STOP:
            return None
        out.append(i)
        if len(out) >= 2 and out[-2].op == "rts":
            return out, False
    return None


def _walk(run):
    """(stored {value: offset}, loaded {register: offset}, pr from {offset}, r0 at exit) over a straight run, offsets from
    r4's value at entry. A value is ("r", n) for register n as at entry, ("pr",) or ("k", imm)."""
    val = {n: ("r", n) for n in range(16)}
    base = {4: 0}  # registers holding r4 at entry plus an offset
    stored, loaded, pr_from = {}, {}, None
    for i in run:
        op = i.op
        if op in STORES and i.n in base:
            if op == "mov.l@-_st":
                base[i.n] -= 4
            off = base[i.n] + (i.imm if op == "mov.l@disp_st" else 0)
            stored.setdefault(val[i.m], off)
            continue
        if op in ("mov.l@disp_ld", "mov.l@_ld") and i.m in base:
            off = base[i.m] + (i.imm if op == "mov.l@disp_ld" else 0)
            loaded[i.n], val[i.n] = off, ("w", off)
            base.pop(i.n, None)
            continue
        if op.startswith("fmov") and ("@-" in op or "@+" in op):
            reg = i.n if "@-" in op else i.m
            if reg in base:
                base[reg] += -4 if "@-" in op else 4
            continue
        if op == "add#" and i.n in base:
            base[i.n] += i.imm
            continue
        if op == "mov":
            val[i.n] = val[i.m]
            if i.m in base:
                base[i.n] = base[i.m]
            else:
                base.pop(i.n, None)
            continue
        if op == "sts" and i.imm == 2:
            val[i.n] = ("pr",)
            base.pop(i.n, None)
            continue
        if op == "lds" and i.imm == 2:
            pr_from = val[i.m][1] if val[i.m][0] == "w" else None
            continue
        if op == "mov#":
            val[i.n] = ("k", i.imm)
            base.pop(i.n, None)
            continue
        if op.startswith(("f", "rts")) or op.startswith(NO_WRITE) or op in STORES or op.endswith("_st"):
            continue
        val[i.n] = ("x",)  # anything else may write Rn
        base.pop(i.n, None)
    return stored, loaded, pr_from, val[0]


def kind(u16, a):
    """The jump shape of the function at a, if matched (u16(addr): the image's halfword there)."""
    shape = _run(u16, a)
    if shape is None:
        return None
    run, fiber = shape
    stored, loaded, pr_from, r0 = _walk(run)
    if not fiber and all(("r", n) in stored for n in SAVED) and ("pr",) in stored and r0 == ("k", 0):
        return "setjmp"
    if all(n in loaded for n in SAVED) and pr_from is not None:
        if not fiber:
            return "longjmp"
        if loaded[15] == 0 and pr_from == 8:
            return "fiber_jump"
    return None


def code_addr(target):
    """A call target as the image's own address: the U0/P0, P1 and P2 views of RAM are one code (0x0c.. = 0x8c..)."""
    return (target & 0x1FFFFFFF) | 0x80000000 if target < 0xC0000000 else target
