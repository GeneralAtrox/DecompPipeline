"""Library names by the code's shape, for the copies no signature source names: setjmp and longjmp (the translator's
sh4translate/jmpshape.py reads them: a straight run that saves r8..r15 and PR into a block at r4, or loads them back and
returns), and thread switches (ctxshape.py). Each gets the name of the kit function that answers it (port/sdk/guest_jmp.c), so the port's longjmp goes
back to the translated setjmp call (port/runtime/tx/tx_jmp.c). Written as registry rows by libwrite.write, tier
"shape"; an address another registry file names keeps that name.

Nearest existing: libmatch.py - names a function by its bytes against named sources' signatures, so Dynamite Cop's
SHC setjmp (8c0ad328), whose layout differs from every named copy and whose name the C library reserves, stays unnamed.
"""
import pathlib
import sys

import ctxshape

TRANSLATOR = pathlib.Path(__file__).resolve().parents[1] / "translator"
NAMES = {"setjmp": "u32 guest_setjmp(u32 env)", "longjmp": "u32 guest_longjmp(u32 env, u32 value)"}
NAMES.update({"setjmp_b": "u32 guest_setjmp_b(u32 env)", "longjmp_b": "u32 guest_longjmp_b(u32 env, u32 value)"})
NAMES.update({f"ctx_{k}": v for k, v in ctxshape.NAMES.items()})  # thread switches (ctxshape.py, port/sdk/guest_ctx.c)


def find(img):
    """{addr: (prototype, kind)} of the catalog's functions with a setjmp or longjmp shape (img: core.xmatch.Image). A
    registry name is used once: where a game links two copies of one (Dynamite Cop: SHC's at 8c0ad328 and another
    runtime's at 8c0bff10), the copy with the most callers takes it and the next one the _b name (the same kit
    answer: the judge failed 8c0bff10's translated C, so it was a stub); any further copy stays unnamed and keeps its
    translated C (the translator still puts a site at every call to any of them, and the kit's longjmp serves them all)."""
    if str(TRANSLATOR) not in sys.path:
        sys.path.insert(0, str(TRANSLATOR))
    from sh4translate import jmpshape
    found = {}
    for a in img.functions:
        k = jmpshape.kind(img.u16, int(a, 16))
        if k:
            found.setdefault(k, []).append(a)
    calls = {a: img.functions[a].get("callers", 0) for k in found for a in found[k]}
    out = {}
    for k, addrs in found.items():
        for i, a in enumerate(sorted(addrs, key=lambda a: (calls[a], a), reverse=True)[:2]):
            out[a] = (NAMES[k + ("_b" if i else "")], k)
    out.update({a: (proto, f"thread {k}") for a, (proto, k) in ctxshape.find(img).items() if a not in out})
    return out
