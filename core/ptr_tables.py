"""SH-4 functions held only in tables of code pointers (handler, state and dispatch tables), found by decoding: the
entries no call reaches, so the census never makes them; and the data filter for other rules' candidates (is_code).

tables(image, base, code_end, starts, bodies) scans every aligned word of the image outside the function bodies for
runs of code-range pointers (any RAM mirror, even, inside [base, code_end)), up to RECORD_GAP zero words between two
(tables of records). A word is good when it points at a known function start or at bytes outside every body that decode
as a whole subroutine of MIN_NEW or more instructions (flow()). A run is a table of functions when TABLE_MIN or more of
its words are good, at least half of them, and either one is a known start or all are good: a table mixing handlers
with pointers to the game's constant data (strings, models) keeps its handlers; a run of pointers into data, inside
bodies (a jump table into one function) or at code that does not hold together gives nothing. Literal pools (the words code loads with mov.l @(disp,PC)) are no
tables. Returns {target: [table word address, ...]} of the targets that are no function yet.

flow(image, base, a, starts, bodies) decodes from a the way the CPU would run it: both ways of each conditional
branch, on through calls, to an rts, rte, jmp or braf on every path, with each delay slot checked (a branch or an
illegal word there is no code). It refuses an illegal or privileged word, a path that runs into a literal pool its own
code loads, into another function's body or out of the image, a path longer than MAX_INSNS, and fewer than MIN_INSNS
instructions in all: tables of floats, vertices and offsets decode as instructions often enough, but almost never as
a closed flow of them. A run whose targets lie inside each other's flow is one routine entered at several places (an
unrolled copy's jump table, Dynamite Cop 8c0ad746..), not a table of functions. is_code() is the same test for one
address: tools/data_funcs.py --auto sends only addresses that pass it to Ghidra (2026-12-10: of core/data_funcs.tables'
candidates, 12 of 12 on Sonic Adventure 2, 4 of 4 on Hydro Thunder, 17 of 19 on PenPen and 53 of 63 on Tech Romancer
were strings, zero words or model data).

Measured 2026-12-10 against finished catalogs (new functions found): Sonic Adventure 2 1 (8c189480), PenPen 2,
Tech Romancer 8, Dynamite Cop 0, Hydro Thunder 0; every known start but 21 of Sonic Adventure 2's 5,879 passes flow()
(the 21 share a tail with another function or run privileged code), and 3% of random even addresses outside every
body do (most of them real code no function owns).

  python -m core.ptr_tables IMAGE BASE CODE_END STATE_DIR   counts, then each new target and its table words

Nearest existing: core/data_funcs.tables - takes a run only when half its words are function starts already and a word
near a body as code without decoding it (a table of new handlers, all unknown, gives nothing); TcSeed's pointer seeds
take a target only when it starts with a prologue (leaf handlers have none); TcOrphans needs 6 words in a row pointing
at never-decoded bytes. This pass decodes each target, so it takes leaf handlers and all-new tables and refuses data.
"""
import bisect
import json
import pathlib
import struct
import sys

_TR = pathlib.Path(__file__).resolve().parents[1] / "targets" / "dreamcast_sh4" / "translator"
if str(_TR) not in sys.path:
    sys.path.insert(0, str(_TR))
from sh4translate.decode import SLOT_ILLEGAL, SYSTEM, decode  # noqa: E402

TABLE_MIN = 3     # code pointers in a run that make a table
RECORD_GAP = 3    # zero words a table of records may hold between two of its code pointers (core/data_funcs's)
MAX_INSNS = 4096  # instructions one subroutine's flow may decode
MIN_INSNS = 2     # ... and at least (an "rts; nop" stub is code)
MIN_NEW = 4       # instructions a table target that is no function yet must decode to (two words of data rarely do)
ENDS = {"rts", "rte", "jmp", "braf"}
POOL_LOADS = {"mov.l@pc": 4, "mov.w@pc": 2}


def p1(v):
    """The P1 (0x8c...) form of an SH-4 RAM address, or None outside RAM's P0/P1/P2 forms."""
    return (v & 0x1FFFFFFF) | 0x80000000 if v >> 29 in (0, 4, 5) and 0x0C000000 <= v & 0x1FFFFFFF < 0x0D000000 else None


class Bodies:
    """Sorted, merged body ranges of state/function_bodies.txt ("entry lo hi"); owner(a) is the entry whose body holds a."""

    def __init__(self, rows):
        self.rows = sorted(rows)  # (lo, hi, entry)
        self.lows = [r[0] for r in self.rows]

    @classmethod
    def read(cls, path):
        rows = []
        for ln in pathlib.Path(path).read_text(encoding="utf-8").splitlines():
            t = ln.split()
            if len(t) == 3:
                rows.append((int(t[1], 16), int(t[2], 16), int(t[0], 16)))
        return cls(rows)

    def owner(self, a):
        k = bisect.bisect_right(self.lows, a) - 1
        while k >= 0 and self.rows[k][0] > a - 0x10000:  # chunks may nest in a sorted list: look back a little
            if self.rows[k][0] <= a < self.rows[k][1]:
                return self.rows[k][2]
            k -= 1
        return None


def flow(image, base, a, starts=frozenset(), bodies=None, own=None):
    """(ok, why, instructions decoded, pool addresses) for the subroutine at a. own: the entry whose body a path may run
    in (a catalog function checked against itself); bodies None: no body check."""
    end = base + len(image)
    seen, pools, todo, n = set(), set(), [a], 0

    def word(pc):
        return struct.unpack_from("<H", image, pc - base)[0]

    while todo:
        pc = todo.pop()
        while True:
            if pc in seen:
                break
            if not base <= pc < end - 1 or pc % 2:
                return False, f"runs out of the image at {pc:08x}", n, pools
            if pc != a and pc in starts:
                break  # falls or branches into a known function: that path ends in code already judged
            if bodies is not None and (o := bodies.owner(pc)) is not None and o != own:
                return False, f"runs into function {o:08x}'s body at {pc:08x}", n, pools
            if pc in pools:
                return False, f"executes its own literal pool at {pc:08x}", n, pools
            x = decode(word(pc), pc)
            seen.add(pc)
            n += 1
            if n > MAX_INSNS:
                return False, f"more than {MAX_INSNS} instructions", n, pools
            if x.op == "illegal" or x.op in SYSTEM:
                return False, f"{'an illegal' if x.op == 'illegal' else 'a privileged'} word {x.word:04x} at {pc:08x}", n, pools
            if x.op in POOL_LOADS or x.op == "mova":
                ea = x.ea
                if not base <= ea < end:
                    return False, f"loads from {ea:08x}, outside the image, at {pc:08x}", n, pools
                if x.op in POOL_LOADS:
                    pools.update(range(ea, ea + POOL_LOADS[x.op], 2))
                    if seen & set(range(ea, ea + POOL_LOADS[x.op], 2)):
                        return False, f"loads its own code as a constant at {pc:08x}", n, pools
            if x.delayed:
                s = pc + 2
                if not base <= s < end - 1:
                    return False, f"delay slot out of the image at {s:08x}", n, pools
                y = decode(word(s), s)
                if y.op == "illegal" or y.op in SLOT_ILLEGAL or y.op in SYSTEM:
                    return False, f"a branch or illegal word in the delay slot at {s:08x}", n, pools
                if y.op in POOL_LOADS:
                    pools.update(range(y.ea, y.ea + POOL_LOADS[y.op], 2))
                seen.add(s)
                n += 1
                if x.op in ENDS:
                    break
                if x.op == "bra":
                    pc = x.ea
                    continue
                if x.op in ("bt/s", "bf/s"):
                    todo.append(x.ea)
                pc += 4  # bsr, jsr, bsrf return here; a delayed conditional falls through
                continue
            if x.op in ("bt", "bf"):
                todo.append(x.ea)
            pc += 2
    if n < MIN_INSNS:
        return False, "fewer than two instructions", n, pools
    flow.span = (min(seen), max(seen) + 2)
    return True, "", n, pools


def code_pools(image, base, starts, bodies=None):
    """Every literal-pool address the known functions' code loads (no table word sits there)."""
    out = set()
    for s in starts:
        if base <= s < base + len(image):
            out |= {p & ~3 for p in flow(image, base, s, frozenset(), None)[3]}
    return out


def tables(image, base, code_end, starts, bodies, pools=frozenset()):
    """{target: [table word, ...]} of the new functions the image's tables of code pointers hold (module notes)."""
    starts = set(starts)
    hold, spans = {}, {}  # target -> instructions its flow decodes to (0: no closed flow); [lo, hi) it decodes

    def size(t):
        """instructions the target decodes to as a whole subroutine; 0: none (inside a body, or no closed flow)"""
        if t in starts:
            return MAX_INSNS
        if t not in hold:
            ok, _, n, _ = flow(image, base, t, starts, bodies) if bodies.owner(t) is None else (False, "", 0, ())
            hold[t] = n if ok else 0
            spans[t] = flow.span if ok else (t, t)
        return hold[t]

    def one_routine(ts):
        """a target inside another's flow: entries into one routine (an unrolled copy's jump table), no functions"""
        return any(lo < u < hi for t in ts if t not in starts for lo, hi in [spans[t]] for u in ts if u != t)

    out, run, gap = {}, [], 0

    def close():
        n = [size(t) for _, t in run]
        known = sum(t in starts for _, t in run)
        if len(run) >= TABLE_MIN and all(n):  # every word a function: short stubs too ("rts; mov #0,r0")
            good = run
        elif known:  # handlers among pointers to data: each new one must be more than a few words
            good = [r for r, k in zip(run, n) if k >= MIN_NEW]
            good = good if len(good) >= TABLE_MIN and 2 * len(good) >= len(run) else []
        else:
            good = []
        if one_routine([t for _, t in good]):
            good = []
        for at, t in good:
            if t not in starts:
                out.setdefault(t, []).append(at)
        run.clear()

    for i, w in enumerate(struct.unpack_from(f"<{len(image) // 4}I", image, 0)):
        at = base + 4 * i
        t = p1(w)
        if (t is not None and t % 2 == 0 and base <= t < code_end and at not in pools
                and bodies.owner(at) is None):
            run.append((at, t))
            gap = 0
        elif w == 0 and run and gap < RECORD_GAP:
            gap += 1
        else:
            close()
            gap = 0
    close()
    return out


def scan(image, base, code_end, starts, bodies):
    """tables() with the known functions' literal pools left out: {target: [table words]}."""
    return tables(image, base, code_end, starts, bodies, code_pools(image, base, starts))


def is_code(image, base, a, starts, bodies):
    """Does a decode as a whole subroutine outside every body (flow())? The data filter for other rules' candidates."""
    return bodies.owner(a) is None and flow(image, base, a, starts, bodies)[0]


def main(argv):
    if len(argv) != 5:
        print(__doc__)
        return 2
    image = pathlib.Path(argv[1]).read_bytes()
    state = pathlib.Path(argv[4])
    starts = {int(f["addr"], 16) for f in json.loads((state / "catalog.json").read_text(encoding="utf-8"))["functions"]}
    new = scan(image, int(argv[2], 16), int(argv[3], 16), starts, Bodies.read(state / "function_bodies.txt"))
    print(f"new table-held functions: {len(new)}")
    for t, ws in sorted(new.items()):
        print(f"  {t:08x}  in table word(s) {' '.join(f'{w:08x}' for w in ws[:4])}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
