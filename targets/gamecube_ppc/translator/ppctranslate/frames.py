"""The exit frame and self-recursion of a translated function (translate.translate_function): the generic return
kind, the callee-saved registers each return reports, and the registers shared by recursive calls."""
import pathlib
import re

from .expr import Call, Var
from .ir import CallS, Ret, Switch

# the port runtime hands a call's f2 back (tc_lastf2) once the runtime header declares it
_RT_H = pathlib.Path(__file__).resolve().parents[2] / "runtime" / "tc_rt.h"
HAS_LAST2 = _RT_H.exists() and "tc_lastf2" in _RT_H.read_text(encoding="utf-8", errors="replace")

CALLEE_SAVED = re.compile(r"([rf])(1[4-9]|2[0-9]|3[01])")


def generic_ret(blocks):
    from .translate import Clobber, all_stmts
    w = set()
    for s in all_stmts(blocks[1:]):
        if not isinstance(s, Clobber):
            w |= s.writes() if not isinstance(s, CallS) else {"r3"}
    return "u32" if "r3" in w else "f64" if "f1" in w else "void"


def attach_exit_regs(blocks, types):
    """Every return reports the callee-saved registers (r14..r31, f14..f31) the function writes: their values at exit
    are part of its result (a restore it gets wrong, a stack overrun into a save slot)."""
    from .translate import Clobber, all_stmts
    w = set()
    for s in all_stmts(blocks):
        if not isinstance(s, Clobber):
            w |= s.writes()
    xr = []
    for n in w & set(types):
        m = CALLEE_SAVED.fullmatch(n)
        if m:
            xr.append((int(m.group(2)), m.group(1), Var(n, types[n])))
    if "msr" in w:  # a mtmsr: MSR at exit (tc_xmsr; expected.txt "MSR")
        xr.append((0, "m", Var("msr", "u32")))
    xr.sort(key=lambda t: (t[1] != "r", t[0]))
    for b in blocks:
        rets = [b.term] if isinstance(b.term, Ret) else []
        if isinstance(b.term, Switch):
            rets += [s for s in b.term.default if isinstance(s, Ret)]
        for r in rets:
            r.xr = list(xr)


def exit_f1(blocks, types, kind, ret):
    """A generic function the return analysis could not settle ('?': r3 and f1 both written before its returns) and
    typed u32 also reports f1 at exit (tc_xrf(1u, f1)): the judge's runtime ignores it, it keeps the f1 the body leaves
    alive through the passes, and a port runtime hands it back beside r3. Skies' script evaluator 801f6120 returns its
    value with lfs f1,0x28(r1) just before blr, but typed u32 that load was dead and every caller read a stale f1."""
    if kind != "?" or ret != "u32" or "f1" not in types:
        return
    for b in blocks:
        rets = [b.term] if isinstance(b.term, Ret) else []
        if isinstance(b.term, Switch):
            rets += [s for s in b.term.default if isinstance(s, Ret)]
        for r in rets:
            r.xr = [(1, "f", Var("f1", types["f1"]))] + [x for x in r.xr if x[:2] != (1, "f")]


def recursive_state(ft, fn):
    """Bind entry registers in the wrapper. Self-calls enter with the caller's live guest registers."""
    from .passes import HAS_LAST, live_out, liveness
    from .translate import all_stmts

    entry, *body = fn.blocks
    if HAS_LAST and not any(not isinstance(s, CallS) and "f1" in s.writes() for s in all_stmts(fn.blocks)):
        # With no incoming f1 or instruction writing it, only mocked calls set f1.
        # Read that result from the runtime at each use as a call argument.
        for s in all_stmts(body):
            if isinstance(s, CallS) and not s.selfc:
                s.args = [(f, k, Call("tc_lastf", [], "f64") if isinstance(e, Var) and e.name == "f1" else e)
                          for f, k, e in s.args]
    ft.entry_bindings, entry.stmts = entry.stmts, []
    live_in = liveness(fn)
    shared = set(live_in[entry.label]) | {"lr"}
    calls, exits = [], []
    for b in body:
        paths = [b.stmts]
        if isinstance(b.term, Ret):
            exits.append(b.term)
        elif isinstance(b.term, Switch):
            paths.append(b.term.default)
            exits.extend(s for s in b.term.default if isinstance(s, Ret))
        for statements in paths:
            live = live_out(fn, live_in, b)
            for s in reversed(statements):
                if isinstance(s, CallS) and s.selfc:
                    shared.update(live)
                    calls.append(s)
                live -= s.writes()
                live |= s.reads()

    # The wrapper observes the return and exit registers only after the outer frame finishes.
    shared.update(n for r in exits for n in r.reads())
    ft.rec_regs = frozenset(shared - set(ft.temps) - {"g_"})
    ft.rec_exit = Ret(exits[0].e, exits[0].xr) if exits else Ret()
    for r in exits:
        r.e = None
        r.xr = []
        r.state = ft.rec_regs
    for call in calls:
        call.state = ft.rec_regs


def exit_f2(blocks, types):
    """A body that writes f2 itself reports it at exit (tc_xrf(2u, f2)), and its callers read it as tc_lastf2(): the
    PowerPC ABI leaves f2 to the callee, and some return a second float there. SA2B's sine/cosine lookup 8011bba8 loads
    sin to f1 and cos to f2 before blr; with f2 dead at the return the cosine load was dropped and each caller read 0,
    so every rotation lost its axes, the collision meshes built through them collapsed to points and Sonic fell
    through City Escape. Writes by calls (their clobber is already tc_lastf2()) do not count."""
    if "f2" not in types or not any(type(s).__name__ not in ("CallS", "Clobber") and "f2" in s.writes()
                                    for b in blocks for s in b.stmts):
        return
    for b in blocks:
        rets = [b.term] if isinstance(b.term, Ret) else []
        if isinstance(b.term, Switch):
            rets += [s for s in b.term.default if isinstance(s, Ret)]
        for r in rets:
            r.xr = [x for x in r.xr if x[:2] != (2, "f")] + [(2, "f", Var("f2", types["f2"]))]


def reads_r12_on_entry(dol, a, limit=8):
    """True when the function at a reads r12 before anything writes it, in its first straight-line instructions: MWCC's
    __ptmf_scall (lwz r0,0(r12)) takes the member pointer there. A call to one passes r12 (TcArgs.r12), and the function
    starts r12 from tc_inr(12u). Only a D-form load, store or addi based on r12 counts as a read; any other instruction
    naming r12, and any branch, ends the look."""
    for k in range(limit):
        if not dol.has(a + 4 * k, 4):
            return False
        w = dol.u32(a + 4 * k)
        op, rd, ra = w >> 26, (w >> 21) & 31, (w >> 16) & 31
        if op in (16, 18, 19):
            return False
        if (32 <= op <= 55 or op in (14, 15)) and ra == 12:
            return True
        if 12 in (rd, ra) or op == 31 and (w >> 11) & 31 == 12:
            return False
    return False
