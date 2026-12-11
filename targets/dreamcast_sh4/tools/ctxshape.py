"""Thread switches by the code's shape, for the library naming: the guest's own thread library, which switches threads by
saving the whole register set on the running thread's stack and returning from an exception into the next one (rte).
The port answers it with host coroutines (port/sdk/guest_ctx.c), so each name here is the kit function that does.

Two shapes, game-agnostic (the code is read, not its address or name):
- A switch: a straight run up to `jmp @Rn` that loads SSR (`ldc Rm,SSR`) and SPC from PR (`sts pr,Rk` then
  `ldc Rk,SPC`), stores r4 (the next thread) into a fixed word W, and jumps to a core that saves the register banks
  (8 or more `stc.l Rn_BANK,@-r15`), calls exactly two functions (store the running thread's stack pointer, load the
  next one's) and ends in rte. Dynamite Cop (CRI's thread library under Sofdec): 8c0d2448 (saves the FPU too) and
  8c0d2488 (does not), both into the core 8c0d24d8.
- A switch at the interrupt's end: a straight run that jumps (once) to code storing r4 into the same word W, reading VBR
  and returning (rts), with no SPC load: it arms the switch for when the running interrupt returns. Dynamite Cop:
  8c0d2664 (into 8c0d2686), called by its timer handler. Or, instead of reading VBR, the code rewrites the interrupt's
  saved frame so that it returns into a resume stub (a straight run loading SSR and SPC and jumping to a switch's core):
  PenPen (Sofdec's V-blank handler preempting its decoder thread) 8c0e2b3c (into 8c0e2b5e, stub 8c0e29a0).
The core's constants (the current-thread word, the two calls, the frame layout) are read again by guest_ctx.c from
the boot image, so nothing here needs to reach the C but the names.

Nearest existing: jmpshape.py (setjmp and longjmp by their straight runs; libshape.py names them). Decoding here is by
the raw 16-bit words, as guest_ctx.c decodes the same code.
"""

LIMIT = 40     # instructions of a switch's (or arming function's) straight run
CORE_LIMIT = 320  # instructions of the core up to rte (Dynamite Cop's has 175)
NAMES = {"switch": "void guest_ctx_switch(u32 thread)", "switch_b": "void guest_ctx_switch_b(u32 thread)",
         "switch_irq": "void guest_ctx_switch_irq(u32 thread)"}


def _lit(img, pc, w):
    """The word a `mov.l @(disp,PC),Rn` (0xDndd) at pc loads."""
    return img.u32(((pc & ~3) + 4 + (w & 0xFF) * 4))


def _run(img, a, limit=LIMIT, over=False):
    """[(pc, word, {reg: constant})] of a straight run from a through its jmp/rts and delay slot, or None (a branch,
    call or rte first, or too long; over: conditional branches are read past, in address order). Constants: registers loaded by `mov.l @(disp,PC)` or moved from one."""
    out, k = [], {}
    for i in range(limit):
        pc = a + 2 * i
        if not img.in_image(pc):
            return None
        w = img.u16(pc)
        out.append((pc, w, dict(k)))
        if len(out) >= 2 and (out[-2][1] & 0xF0FF) in (0x402B, 0x000B):  # jmp @Rn / rts, then its delay slot
            return out
        hi, n, m, lo = w >> 12, (w >> 8) & 15, (w >> 4) & 15, w & 15
        branch = (hi == 0x8 and n in (0x9, 0xB, 0xD, 0xF)) or hi in (0xA, 0xB)
        if over and hi == 0x8 and n in (0x9, 0xB, 0xD, 0xF):
            branch = False
        if branch or w == 0x002B or (w & 0xF0FF) in (0x400B, 0x0023, 0x0003):
            return None  # bt/bf(/s), bra, bsr, rte, jsr, braf, bsrf
        if hi == 0xD:
            k[n] = _lit(img, pc, w)
        elif hi == 0x6 and lo == 3:
            if m in k:
                k[n] = k[m]
            else:
                k.pop(n, None)
        elif not _keeps_rn(hi, lo, w):
            k.pop(n, None)
    return None


def _keeps_rn(hi, lo, w):
    """The instruction writes no Rn field register: plain stores, tst and compares, ldc/lds Rm and the r0/imm forms."""
    return ((hi == 0x2 and lo in (0, 1, 2, 8)) or (hi == 0x3 and lo in (0, 2, 3, 6, 7)) or hi in (0x1, 0x8, 0xC)
            or (hi == 0x4 and (w & 0xF) in (0xE, 0xA, 0xB)) or (hi == 0x0 and lo in (4, 5, 6, 8, 9, 0xB)))


def _jmp(run):
    """(jump target, the run's r4 store words) of a straight run ending in `jmp @Rn` with Rn a constant."""
    if not run or len(run) < 2 or (run[-2][1] & 0xF0FF) != 0x402B:
        return None, set()
    w, k = run[-2][1], run[-2][2]
    stores = {e[2][(e[1] >> 8) & 15] for e in run if (e[1] & 0xF0FF) == 0x2042 and (e[1] >> 8) & 15 in e[2]}
    return (k.get((w >> 8) & 15) or None), stores  # mov.l r4,@Rn


def is_core(img, a):
    """A function saving the register banks, calling exactly two functions and ending in rte."""
    banks = calls = 0
    for i in range(CORE_LIMIT):
        pc = a + 2 * i
        if not img.in_image(pc):
            return False
        w = img.u16(pc)
        banks += (w & 0xFF8F) == 0x4F83  # stc.l Rn_BANK,@-r15
        calls += (w & 0xF0FF) == 0x400B  # jsr @Rm
        if w == 0x002B:
            return banks >= 8 and calls == 2
        if (w & 0xF0FF) in (0x402B, 0x000B):
            return False
    return False


def switch_word(img, a):
    """W (the next-thread word) when a is a switch entry, else None."""
    run = _run(img, a)
    if not run:
        return None
    ws = [w for _, w, _ in run]
    ssr = any((w & 0xF0FF) == 0x403E for w in ws)
    pr = {(w >> 8) & 15 for w in ws if (w & 0xF0FF) == 0x002A}
    spc = any((w & 0xF0FF) == 0x404E and (w >> 8) & 15 in pr for w in ws)
    core, stores = _jmp(run)
    if not (ssr and spc and core and len(stores) == 1 and img.in_image(core | 0x80000000) and is_core(img, core | 0x80000000)):
        return None
    return next(iter(stores)) & 0x1FFFFFFF


def _resume_stub(img, v):
    """v is a resume stub: a straight run loading SSR and SPC (`ldc Rm,SSR`, `ldc Rm,SPC`) and jumping to a core."""
    a = v | 0x80000000
    if not (0x80000000 <= a < 0xA0000000) or not img.in_image(a):
        return False
    run = _run(img, a)
    ws = [w for _, w, _ in run] if run else []
    core, _ = _jmp(run)
    return (any((w & 0xF0FF) == 0x403E for w in ws) and any((w & 0xF0FF) == 0x404E for w in ws) and core is not None
            and img.in_image(core | 0x80000000) and is_core(img, core | 0x80000000))


def arm_word(img, a):
    """W when a is a switch armed for the interrupt's end (no SPC load; one jump to code storing r4 to W that reads VBR or returns the interrupt into a resume stub)."""
    run = _run(img, a)
    if not run or any((w & 0xF0FF) == 0x404E for _, w, _ in run):
        return None
    to, _ = _jmp(run)
    if not to or not img.in_image(to | 0x80000000):
        return None
    tail = _run(img, to | 0x80000000, over=True)
    if not tail or tail[-2][1] != 0x000B:
        return None
    vbr = any((w & 0xF0FF) == 0x0022 for _, w, _ in tail)  # stc VBR,Rn
    if not vbr and not any(_resume_stub(img, v) for _, _, k in tail for v in set(k.values())):
        return None
    stores = {e[2][(e[1] >> 8) & 15] & 0x1FFFFFFF for e in tail if (e[1] & 0xF0FF) == 0x2042 and (e[1] >> 8) & 15 in e[2]}
    return next(iter(stores)) if len(stores) == 1 else None


def find(img):
    """{addr: (prototype, kind)} of the catalog's thread switches (img: core.xmatch.Image). The first two switch entries
    by address get guest_ctx_switch and guest_ctx_switch_b; an arming function gets guest_ctx_switch_irq only when it
    stores into a switch entry's word. More copies stay unnamed (a log line from guest_ctx.c would show them called)."""
    sw = {}
    for a in sorted(img.functions):
        w = switch_word(img, int(a, 16))
        if w is not None:
            sw[a] = w
    out = {}
    for name, a in zip(("switch", "switch_b"), sorted(sw)):
        out[a] = (NAMES[name], name)
    words = set(sw.values())
    for a in sorted(img.functions):
        if a in sw or not words:
            continue
        if arm_word(img, int(a, 16)) in words:
            out[a] = (NAMES["switch_irq"], "switch_irq")
            break
    return out
