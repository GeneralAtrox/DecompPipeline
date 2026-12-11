"""The GameCube kit's port form of a translated function: the translator's judge form (tc_rt.h) made runnable in one
address space, plus the facts gen_gc.py reads from the executable (stack top, frame sizes, time-base functions).

The judge form starts every function on the same stack pointer (Facts.entry_sp, 0x817fe000) and folds it into literal
addresses. In a real run each call needs its own frame, so the literals of the stack window (0x817f0000..0x817fffff) are
rewritten relative to the function's entry stack pointer `tc_spe`, which the thunk takes from the kit's running stack
pointer `gc_sp` and lowers by the function's own frame (its prologue's stwu r1,-N(r1)) while the body runs. Its callees
therefore start on the frame the original's r1 points at, and their stw r0,4(r1) lands in the caller's link slot as on
the console. An indexed stack address the judge form folded to `i - 0x7e80XXXXu` (2^32 minus a stack address) is rebased
the same way (STACK_NEG). This is the kit's side until the translator has a port form of its own (the Xbox 360 one's Facts.port).

The time base: the judge form reads mftb as a constant, so a wait on it never ends. A function whose body is one of the
SDK's time-base shapes is not translated but given a host role (time_role): its 64-bit read, its 32-bit read, or a
spin of N ticks.

Nearest existing: targets/xbox360_ppc/tools/x360_check.gen_thunk (the Xbox 360 thunk from a meta.json signature; the
GameCube port form reads the register-named parameters from the C definition the translator wrote).
"""
from __future__ import annotations

import re

ENTRY_SP = 0x817FE000          # targets/gamecube_ppc/target.json abi.entry_sp: the judge form's stack pointer at entry
STACK_LO, STACK_HI = 0x817F0000, 0x81800000
STACK_LIT = re.compile(r"\b0x(817f[0-9a-f]{4})u\b", re.I)
STACK_NEG = re.compile(r"- ?0x(7e8[01][0-9a-f]{4})u\b", re.I)  # an indexed stack address folded: i + 0x817fdf38 is i - 0x7e8020c8
DEF = re.compile(r"^(u32|s32|u64|f64|f32|void) (fn_[0-9a-f]{8})\(([^)]*)\)(?=\s*\{)", re.M)
REL_LIT = re.compile(r"(?<!case )\b0x(81[89a-f][0-9a-f]{5})u\b", re.I)
REL_NEG = re.compile(r"- ?0x(7e[0-8][0-9a-f]{5})u\b", re.I)
REL_SWITCH = re.compile(r"\bswitch\s*\(\s*(g_|sw_)\s*\)")


def _w(dol, a):
    return dol.u32(a) if dol.has(a, 4) else 0


def frame_size(dol, body):
    """The frame the prologue makes: the first stwu r1,-N(r1) in the body (0 for a leaf without one)."""
    for lo, hi in body:
        for a in range(lo, hi, 4):
            w = _w(dol, a)
            if w >> 26 == 37 and (w >> 21) & 31 == 1 and (w >> 16) & 31 == 1:
                d = w & 0xFFFF
                return (0x10000 - d) if d & 0x8000 else 0
    return 0


def stack_align(dol, body):
    """The largest alignment the body rounds a stack address to (addi rA,r1,K, then within four instructions rlwinm
    rB,rA,0,0,ME: 2^(31-ME) bytes), or 0. The judge form folds that rounding against ENTRY_SP (0x2000-aligned), so the
    thunk enters such a function on a stack pointer aligned the same way."""
    best = 0
    for lo, hi in body:
        recent = {}  # register -> instructions since addi reg,r1,K set it
        for a in range(lo, hi, 4):
            w = _w(dol, a)
            op, rd, ra = w >> 26, (w >> 21) & 31, (w >> 16) & 31
            recent = {r: n + 1 for r, n in recent.items() if n < 4}
            if op == 21:  # rlwinm rA,rS,SH,MB,ME: rS in the rd field
                sh, mb, me = (w >> 11) & 31, (w >> 6) & 31, (w >> 1) & 31
                if rd in recent and sh == 0 and mb == 0 and 20 <= me <= 27:
                    best = max(best, 1 << (31 - me))
                recent.pop(ra, None)
            elif op == 14 and ra == 1:
                recent[rd] = 0
            else:
                recent.pop(rd, None)
    return min(best, 0x2000)


def stack_top(dol, entry, depth=2):
    """The stack pointer the boot code sets (CodeWarrior's __init_registers: lis r1,HI; ori/addi r1,r1,LO), from the entry
    point and the functions it calls directly; None if not found."""
    seen, todo = set(), [(entry, 0)]
    while todo:
        f, d = todo.pop(0)
        if f in seen:
            continue
        seen.add(f)
        hi = None
        for a in range(f, f + 0x100, 4):
            w = _w(dol, a)
            op, rd, ra = w >> 26, (w >> 21) & 31, (w >> 16) & 31
            if op == 15 and rd == 1 and ra == 0:
                hi = (w & 0xFFFF) << 16
            elif hi is not None and op in (24, 14) and ra == 1 and rd == 1 and op == 24:
                return hi | (w & 0xFFFF)
            elif hi is not None and op == 14 and rd == 1 and ra == 1:
                v = w & 0xFFFF
                return (hi + (v - 0x10000 if v & 0x8000 else v)) & 0xFFFFFFFF
            elif op == 18 and w & 1 and d < depth:
                t = w & 0x03FFFFFC
                todo.append((((a + (t - 0x04000000 if t & 0x02000000 else t)) & 0xFFFFFFFF), d + 1))
            elif w == 0x4E800020 and f != entry:
                break
    return None


def time_role(dol, body):
    """The SDK's time-base shapes: 'tb64' (mftbu, mftb, mftbu, cmpw, bne, blr: r3:r4), 'tb32' (mftb r3; blr) and
    'tb_spin' (mftb; mftb; subf; cmplwi N; blt: wait N ticks); None for any other body (a body without mftb included)."""
    words = [_w(dol, a) for lo, hi in body for a in range(lo, hi, 4)]
    mftb = [w for w in words if (w & 0xFC1FFFFF) in (0x7C0C42E6, 0x7C0D42E6)]
    if not mftb:
        return None
    if len(words) == 2 and words[0] == 0x7C6C42E6 and words[1] == 0x4E800020:
        return "tb32"
    if len(words) >= 6 and words[0] == 0x7C6D42E6 and words[1] == 0x7C8C42E6 and words[2] == 0x7CAD42E6:
        return "tb64"
    if len(words) >= 5 and len(mftb) == 2 and words[0] in mftb and words[1] in mftb and words[3] >> 26 == 10:
        return "tb_spin"
    return None


_OS_SHAPES = {
    "irq_off": (0x7C6000A6, 0x5464045E, 0x7C800124, 0x54638FFE, 0x4E800020),      # OSDisableInterrupts
    "irq_on": (0x7C6000A6, 0x60648000, 0x7C800124, 0x54638FFE, 0x4E800020),       # OSEnableInterrupts
    "irq_restore": (0x2C030000, 0x7C8000A6, 0x4182000C, 0x60858000, 0x48000008, 0x5485045E, 0x7CA00124, 0x54838FFE,
                    0x4E800020),                                                    # OSRestoreInterrupts
    "mtdec": (0x7C7603A6, 0x4E800020),                                              # PPCMtdec
    "mfdec": (0x7C7602A6, 0x4E800020),                                              # PPCMfdec
}


def os_role(dol, body):
    """The SDK's MSR and context shapes the kit answers (gc_irq.c, gc_thread.c): the interrupt switches and the
    decrementer by their exact words; 'ctx_save' (OSSaveContext: stmw r13,0x34(r3); mfspr GQR1) and 'ctx_load'
    (OSLoadContext: reads SRR0 from 0x198(r3), ends in rfi). None for any other body."""
    words = tuple(_w(dol, a) for lo, hi in body for a in range(lo, hi, 4))
    for name, shape in _OS_SHAPES.items():
        if words == shape:
            return name
    restore = _OS_SHAPES["irq_restore"]
    if words == (*restore[:-2], 0x54848FFE, restore[-1]):  # the void SDK variant extracts the old EE bit into r4
        return "irq_restore"
    if words[:2] == (0xBDA30034, 0x7C11E2A6):
        return "ctx_save"
    if words and words[-1] == 0x4C000064 and any((w & 0xFC1FFFFF) == 0x80030198 for w in words):
        return "ctx_load"
    return None


BACK_CHAIN = re.compile(r"wr32\(\(tc_spe - 0x([0-9a-f]+)u\), \(tc_spe \+ 0x0u\)\)")
WRAPPED = ("ctx_save",)  # roles that run their translated body too
SPIN = re.compile(r"^([ \t]*)(?:do \{\n\1\} while \((.*\brd(?:8|16|32)\(.*)\);|while \((.*\brd(?:8|16|32)\(.*)\) \{\n\1\})$", re.M)


U64_HELPERS = ("div2u", "div2i", "mod2u", "mod2i", "shl2i", "shr2u", "shr2i")
_SHIFTS = {"shl2i": (0x21050020, 0x3125FFE0, 0x7C632830, 0x7C8A4430, 0x7C635378, 0x7C8A4830, 0x7C635378, 0x7C842830, 0x4E800020),
           "shr2u": (0x21050020, 0x3125FFE0, 0x7C842C30, 0x7C6A4030, 0x7C845378, 0x7C6A4C30, 0x7C845378, 0x7C632C30, 0x4E800020),
           "shr2i": (0x21050020, 0x3525FFE0, 0x7C842C30, 0x7C6A4030, 0x7C845378, 0x7C6A4E30, 0x40810008, 0x7C845378, 0x7C632E30,
                     0x4E800020)}


def helper_role(dol, body):
    """MWCC's 64-bit runtime helpers (__div2u .. __shr2i: r3:r4 op r5:r6 or r5, result r3:r4), by shape; None otherwise.
    They are host roles because the translator's return kinds stop at 32 bits: the result's low word r4 is lost."""
    words = tuple(_w(dol, a) for lo, hi in body for a in range(lo, hi, 4))
    for name, shape in _SHIFTS.items():
        if words == shape:
            return name
    if len(words) < 20 or words[-1] != 0x4E800020:
        return None
    if words[:3] == (0x2C030000, 0x7C600034, 0x7C890034):  # cmpwi r3,0; cntlzw r0,r3; cntlzw r9,r4: unsigned
        return "mod2u" if words[-3:-1] == (0x7D044378, 0x7CE33B78) else "div2u"  # mr r4,r8; mr r3,r7: the remainder
    if words[:2] == (0x9421FFF0, 0x54690001):  # both signs kept on the stack: the quotient's sign is their xor
        return "div2i"
    if words[:2] == (0x2F830000, 0x409C000C):  # the dividend's sign in cr7: the remainder's sign
        return "mod2i"
    return None


def spin_ticks(dol, body):
    """tb_spin's N (its cmplwi immediate)."""
    words = [_w(dol, a) for lo, hi in body for a in range(lo, hi, 4)]
    return words[3] & 0xFFFF


def _function_span(src, name):
    m = re.search(rf"^[a-z0-9]+ {name}\(", src, re.M)
    if not m:
        return None
    end = src.find("\n}\n", m.start())
    return (m.start(), len(src) if end < 0 else end + 3)


def _rebase(m):
    v = int(m.group(1), 16)
    if not STACK_LO <= v < STACK_HI:
        return m.group(0)
    d = v - ENTRY_SP
    return f"(tc_spe + 0x{d:x}u)" if d >= 0 else f"(tc_spe - 0x{-d:x}u)"


def _rebase_neg(m):
    v = (1 << 32) - int(m.group(1), 16)
    if not STACK_LO <= v < STACK_HI:
        return m.group(0)
    d = v - ENTRY_SP
    return f"+ (tc_spe + 0x{d:x}u)" if d >= 0 else f"+ (tc_spe - 0x{-d:x}u)"


def _rebase_rel(body, sections):
    def live(m, negative=False):
        address = int(m.group(1), 16)
        if negative:
            address = (1 << 32) - address
        # An isolated lis value may still need its low half. The memory adapter resolves the completed address.
        if not any(lo <= address < hi and (address & 0xffff or address == lo) for lo, hi in sections):
            return m.group(0)
        prefix = "+ " if negative else ""
        return f"{prefix}gc_rel_addr(0x{address:08x}u)"

    body = REL_NEG.sub(lambda m: live(m, True), REL_LIT.sub(live, body))
    return REL_SWITCH.sub(r"switch (gc_rel_entry(\1))", body)


def port_form(src, addr, frame, rel_sections=(), align=0):
    """(C text, None) for the port form of one translated function, or (None, why). The function itself becomes static
    fn_ADDR(u32 tc_spe, ...) and the kit's thunk gx_ADDR(const TcArgs *, GcRet *) is appended. An integer body that
    reports f1 at exit (tc_xrf(1u, ...): the translator's frames.exit_f1, for a function whose return analysis found r3
    and f1 both written) hands f1 back beside r3 (kind 4); gc_mem.c's tc_xrf keeps it in gc_rf1."""
    name = f"fn_{addr:08x}"
    m = DEF.search(src)
    if not m or m.group(2) != name:
        return None, "no definition line of the expected form"
    span = _function_span(src, name)
    head, body, tail = src[:span[0]], src[span[0]:span[1]], src[span[1]:]
    if "state_->r1" in head:
        head = re.sub(r"\btc_call(f?)\(", r"gc_call\1_sp(state_->r1, ", head)
    ret, params = m.group(1), m.group(3)
    rebased = STACK_NEG.sub(_rebase_neg, STACK_LIT.sub(_rebase, body))
    chain = BACK_CHAIN.search(rebased)  # stwu r1,-N(r1) as the translator wrote it: the frame the body really makes
    if chain:
        frame = int(chain.group(1), 16)
    rebased = SPIN.sub(lambda m: f"{m.group(1)}while ({m.group(2) or m.group(3)}) {{\n{m.group(1)}    gc_spin();\n{m.group(1)}}}", rebased)
    plist = [] if params.strip() in ("", "void") else [p.strip() for p in params.split(",")]
    newp = ", ".join(["u32 tc_spe"] + plist)
    rebased = rebased.replace(f"{ret} {name}({params})", f"static {ret} {name}({newp})", 1)
    head = head.replace('#include "tc_rt.h"', '#include "gc_port.h"', 1)
    if "tc_spe" not in rebased.split("{", 1)[1]:
        rebased = rebased.replace("{", "{\n    (void)tc_spe;", 1)
    args = ["spe"]
    for p in plist:
        t, n = p.split()
        k = re.fullmatch(r"arg_([rf])(\d+)", n)
        if not k:
            return None, f"parameter {n} is not an argument register"
        i = int(k.group(2))
        args.append(f"a->r[{i - 3}]" if k.group(1) == "r" else f"a->f[{i - 1}]")
        if t not in ("u32", "f64"):
            args[-1] = f"({t}){args[-1]}"
    call = f"{name}({', '.join(args)})"
    store = {"void": f"{call};", "u32": f"o->r3 = {call};", "s32": f"o->r3 = (u32){call};",
             "f64": f"o->f1 = {call};", "f32": f"o->f1 = (f64){call};",
             "u64": f"{{ u64 v = {call}; o->r3 = (u32)(v >> 32); o->r4 = (u32)v; }}"}[ret]
    kind = {"void": 0, "u32": 1, "s32": 1, "f64": 2, "f32": 2, "u64": 3}[ret]
    if ret in ("u32", "s32") and "tc_xrf(1u, " in rebased:
        store, kind = f"gc_rf1 = 0.0;\n    {store}\n    o->f1 = gc_rf1;", 4
    enter = "spe"
    if align:  # stack_align: a stack buffer's rounding was folded against ENTRY_SP; enter on an SP aligned like it
        enter = "fspe"
        store = store.replace(f"{name}(spe", f"{name}(fspe", 1)
    thunk = (f"\nvoid gx_{addr:08x}(const TcArgs *a, GcRet *o)\n{{\n    u32 spe = gc_sp;\n" +
             (f"    u32 fspe = spe & ~0x{align - 1:x}u;\n" if align else "") +
             f"    gc_sp = {enter} - 0x{frame:x}u;\n    o->kind = {kind};\n    {store}\n    gc_sp = spe;\n}}\n")
    if not plist:
        thunk = thunk.replace("    u32 spe = gc_sp;\n", "    (void)a;\n    u32 spe = gc_sp;\n")
    body = head + rebased + tail
    if rel_sections:
        body = _rebase_rel(body, rel_sections)
    return body + thunk, None


CALL = re.compile(r"\btc_callf?\(0x([0-9a-f]{8})u")


def call_targets(src):
    """The direct call targets a translated function names."""
    return {int(t, 16) for t in CALL.findall(src)}
