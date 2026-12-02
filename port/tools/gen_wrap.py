"""gen_port.py's wrapping and own-C helpers: game.json wrap defines, the wrapper prototype, the dispatch row's pointer
adapter and the CRT float functions whose own judged C the port takes (OWN_CRT).

Nearest existing: gen_port.py - it still holds the generator itself and was over the 400-line file limit; gen_inputs.py
(the run's inputs and glue) and gen_hw.py (hardware forwarders) hold other seams, none of them wrapping or adapters.
"""
import os
import pathlib
import re

IDENT = re.compile(r"\w+")

# The CRT names runtime/port_libm.c gives way on: the console's single-precision float maths rounds its own way, so
# where the game's own C of one passes the judge (readable, or the translator's in a build with translator C), the
# port compiles that instead of the host's double function (port_config.h PORT_OWN_CRT_name). sqrtf stays the SSE
# root (fsqrt is exact IEEE on both); a game without its own judged C of these keeps the host's, as before.
OWN_CRT = {"sinf", "cosf", "tanf", "acosf", "atan2f", "log10f", "powf", "ldexpf", "floorf", "ceilf"}


def wrap_defines(src, files, wrap, names, pnames, tx=(), keep=None):
    """game.json wrap {addr: Wrapper}: each readable file that names the wrapped function, other than its own file,
    compiles with Name=Wrapper, so its calls (and the address it takes) go to the game's wrapper, which calls the
    readable function itself. The verified text is compiled unchanged; only the callee's symbol differs. keep: a
    src_keep.SrcKeep (DP_GEN_SRC_KEEP) answers for a file without an fnv/ copy."""
    tx = frozenset(tx)  # a list: 749 wraps x 6,607 functions of membership tests
    uses, out = word_finder(src, keep), {}
    for x, w in sorted(wrap.items()):
        name = names.get(x)
        if not name or (x not in files and x not in tx):
            engine = (pathlib.Path(src) / f"{x}.c").exists()  # past game_end: compiled only with --engine
            raise SystemExit(f"game.json wrap {x}: not a readable function the port compiles ({name!r})"
                             + ("; it is engine code: build with --engine" if engine else ""))
        if w not in pnames:
            raise SystemExit(f"game.json wrap {x}: the game's sources define no {w}")
        word = re.compile(rf"\b{re.escape(name)}\b")
        for f in files:
            if f != x and uses(f, name, word):
                out.setdefault(f, []).append(f"{name}={w}")
    return out


def kept(src, keep, f):
    """keep's row for readable file f when src reads the original (no fnv/ copy) and keep answers for it, else None."""
    copies = getattr(src, "copies", {})
    return keep.row(f) if keep and f"{f}.c" not in copies and f in keep.rows else None


def word_finder(src, keep=None):
    """uses(f, name, word): whether readable file f names name as a whole word. DP_WRAP_SCAN (on by default; 0 turns it off) reads each file once and
    keeps its set of words (an identifier matches \\bname\\b exactly when it is one of the file's maximal \\w+ runs);
    DP_WRAP_SCAN=0 reads the file again for every wrap, as before (identical output, 198 of 198 files): 749 wraps x 2,720 files on one Dreamcast game was
    175,000 reads, about 11 s of a 15 s one-function gen_port.py (NP-D2, 2026-12-01)."""
    def text(f):
        return (src / f"{f}.c").read_text(encoding="utf-8", errors="replace")
    if os.environ.get("DP_WRAP_SCAN", "1") == "0":
        return lambda f, name, word: word.search(text(f))
    seen = {}

    def uses(f, name, word):
        if not IDENT.fullmatch(name):  # not a plain identifier: the regex, as before
            return word.search(text(f))
        row = kept(src, keep, f) if name in getattr(keep, "wrapnames", ()) else None
        if row:
            return name in row[1]
        if f not in seen:
            seen[f] = frozenset(IDENT.findall(text(f)))
        return name in seen[f]
    return uses


def no_pch(src, files, defines, keep=None):
    """The readable files that cannot use the precompiled game.h (CMakeLists.txt): it stands in for a first line of
    #include "game.h", and is built without a file's own Name=Wrapper defines."""
    def first_line(x):
        row = kept(src, keep, x)
        if row:
            return row[2]
        with open(src / f"{x}.c", encoding="utf-8", errors="replace") as f:
            return f.readline().strip()
    return [x for x in files if x in defines or first_line(x) != '#include "game.h"']


def wrapper_proto(proto, name, wrapper):
    return re.sub(rf"\b{re.escape(name)}(?=\s*\()", wrapper, proto.strip().rstrip(";"), count=1) + ";"


ARG_REGS = ("r4", "r5", "r6", "r7")


def pointer_adapter(reg, readable, readable_abi, addr, proto, meta, fn):
    """(name, C) of the dispatch row's adapter, or None. A call through a guest pointer (dispatch.c's thunk) passes the
    argument registers in order: readable C types a pointer call with the registers raw.c fills, r4..r7 first. A
    function whose own parameters skip or reorder them (say r4 and r6) gets an adapter that takes r4..r7
    and calls fn with its own; one with float, stack or variadic parameters keeps its row."""
    try:
        st = readable_abi.own_storages(reg, addr, proto, meta)
        ret, _, params = readable.parse_proto(proto)
        kinds = [reg.kind(t) for t, _ in params]
    except readable.RegistryError:
        return None
    if (readable.is_variadic(proto) or any(s not in ARG_REGS + ("none",) for s in st)
            or any(k not in "cChHi" for k in kinds) or list(st) == list(ARG_REGS[:len(st)])):
        return None
    top = max([ARG_REGS.index(s) + 1 for s in st if s != "none"] + [1])
    args = ["0" if s == "none" else f"({t})(uintptr_t){s}" if "*" in t else f"({t}){s}" for (t, _), s in zip(params, st)]
    unused = "".join(f" (void){r};" for r in ARG_REGS[:top] if r not in st)
    call = f"{fn}({', '.join(args)});"
    name = f"pa_{addr}"
    return name, (f"static {ret} {name}({', '.join(f'u32 {r}' for r in ARG_REGS[:top])}) {{{unused} "
                  f"{call if reg.kind(ret) == 'v' else 'return ' + call} }}")


def own_float_maths(names, have, meta_of):
    """The OWN_CRT functions whose own C the port can take: x and every function its C calls (harness meta.json
    "callees", followed down) have judged C in have. One callee without (e.g. a kernel whose translator C fails)
    keeps the host's function, so the game's C never calls a logging stub."""
    def whole(x, seen):
        if x in seen:
            return True
        seen.add(x)
        return x in have and all(whole(c["addr"], seen) for c in (meta_of(x) or {}).get("callees", []))
    return {x for x, n in names.items() if n in OWN_CRT and whole(x, set())}
