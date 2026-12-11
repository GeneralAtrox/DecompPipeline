"""Library names by the code's shape, for the copies no signature source names: setjmp and longjmp (the translator's
sh4translate/jmpshape.py reads them: a straight run that saves r8..r15 and PR into a block at r4, or loads them back and
returns), thread switches (ctxshape.py), and SHC QuickMove's relocated jump table. Each gets the name of the kit
function that answers it. Written as registry rows by libwrite.write, tier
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
NAMES.update({"fiber_jump": "u32 guest_fiber_jump(u32 env, u32 value)"})
NAMES.update({f"ctx_{k}": v for k, v in ctxshape.NAMES.items()})  # thread switches (ctxshape.py, port/sdk/guest_ctx.c)

QUICK_MOVE = "void Shc_QuickMove(u32 size, void *dst, const void *src)"
STORAGE = {"Shc_QuickMove": ("r0", "r1", "r2")}
RAM_MASK = 0x1FFFFFFF
QUICK_ENTRY = (0x2F36, 0xE340, 0x3302, 0x8B4B, 0xD301, 0x033E, 0x432B, 0x0009)
QUICK_SHORT = (0x0009, *(w for n in range(15, 0, -1) for w in (0x5020 + n, 0x1100 + n)),
               0x6022, 0x2102, 0x000B, 0x63F6, 0x0009)
QUICK_LONG = (0x2F26, 0x6323, 0x330C, 0x6026, 0x3322, 0x8B06, 0x2102, 0x6026,
              0x3322, 0x8B02, 0x1101, 0xAFF6, 0x7108, 0x62F6, 0x000B, 0x63F6)


def quick_move(img, a):
    """Match the r0-size dispatcher, descending word copies and ascending large-copy loop.

    The catalog's contiguous span can include the inline pointer at +0x10, so its two halves differ across
    linked builds. Check it and all 17 jump-table entries relative to the function, allowing SH-4 RAM aliases.
    """
    if a & 3 or not img.in_image(a, 0xC0) or img.u16(a) != QUICK_ENTRY[0]:
        return False
    for offset, words in ((0, QUICK_ENTRY), (0x14, QUICK_SHORT), (0xA0, QUICK_LONG)):
        if any(img.u16(a + offset + i * 2) != word for i, word in enumerate(words)):
            return False
    table = a + 0x5C
    return ((img.u32(a + 0x10) & RAM_MASK) == (table & RAM_MASK)
            and all((img.u32(table + size) & RAM_MASK) == ((a + 0x56 - size) & RAM_MASK)
                    for size in range(0, 65, 4)))


def find(img):
    """{addr: (prototype, kind)} of the catalog's recognized functions (img: core.xmatch.Image). A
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
        for i, a in enumerate(sorted(addrs, key=lambda a: (calls[a], a), reverse=True)[:2 if k != "fiber_jump" else 1]):
            out[a] = (NAMES[k + ("_b" if i else "")], k)
    out.update({a: (proto, f"thread {k}") for a, (proto, k) in ctxshape.find(img).items() if a not in out})
    moves = [a for a in img.functions if quick_move(img, int(a, 16))]
    if len(moves) == 1 and moves[0] not in out:
        out[moves[0]] = (QUICK_MOVE, "Shc_QuickMove")
    return out
