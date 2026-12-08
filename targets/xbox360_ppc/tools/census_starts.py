"""The rules the Xbox 360 census (census.py) adds function starts by where no .pdata record, bl or data word names
one, each with its guard against data in the code section. Measured on a prototype with a PDB (22,972 true starts):
1,345 were only ever built in code, 174 had no reference at all.

- legal / body / start_like: what "looks like a function start" means. The word is not a pointer into the image (a
  table of addresses decodes as lwz), and the flow from it (conditional and unconditional branches followed inside
  the span) meets only words the translator's decoder takes, ends at a blr, bctr or a b, and does not run on into
  the next known entry. A bctr fed by an indexed load is a switch: its case labels are reached only through the
  table, so the body is "open" and its end is not known from the flow.
- code_refs: every address the code builds with lis rD,hi + addi/ori rX,rD,lo (callbacks, atexit stubs, lis/lwz/b
  stubs). code_built_starts is the rule the port kit shares (gen_xbox --code-pointers), unchanged.
- sweep: the code between known functions. After a function's body ends (blr or tail b) and its alignment padding,
  the next word starts a function when it is start_like; a run that is not (a jump table, constants) is skipped to
  its first zero word and counted by reason. A blr the compiler leaves after a tail call is that function's end.

Nearest existing: ppcscan.py - it held code_built_starts and is over the file size limit; these rules moved out of
it so the census could gain the body check and the sweep.
"""
import bisect
import collections
import pathlib
import sys

LIS_WINDOW = 96                                              # bytes after a lis in which its addi / ori is looked for
PAIR_ENDS = (14, 15, 21, 24, 25, 32, 33, 34, 40)             # primary opcodes that write rD again: the lis pair ends
PAD = (0, 0x60000000)                                        # alignment padding between functions: zero words, nops
SWITCH_LOADS = (23, 87, 279, 343)                            # lwzx lbzx lhzx lhax: the table load before a switch's bctr
SWITCH_BACK = 8                                              # words before the bctr in which that load is looked for
BLR = 0x4E800020
_LEGAL = {}


def after_terminator(w):
    """Whether the word before a start ends the flow: blr, bctr, an unconditional branch (b), a zero word or a nop."""
    return w in (0x4E800020, 0x4E800420, 0, 0x60000000) or (w & 0xFC000003) == 0x48000000


def legal(w):
    """Whether w is an instruction: a vector word (opcodes 4, 5, 6: VMX128 is wider than any decoder table), or one
    the translator's decoder names. Opcode 0 is never one."""
    v = _LEGAL.get(w)
    if v is None:
        op = w >> 26
        if op in (4, 5, 6):
            v = True
        elif op == 0:
            v = False
        else:
            root = str(pathlib.Path(__file__).resolve().parents[1] / "translator")
            if root not in sys.path:
                sys.path.append(root)
            from xenontranslate import decode
            try:
                v = decode.decode(w).op != "illegal"
            except Exception:  # a word the decoder does not take
                v = False
        _LEGAL[w] = v
    return v


def body(image, start, limit):
    """(end, why, open) of the code that flows from start inside [start, limit). end is one past the last word
    reached, or None with the reason: a word that is no instruction ("not code"), or flow that reaches limit ("runs
    into the next entry"). A branch out of the span is a tail call. open: a switch's bctr was met (module doc)."""
    words, base = image.words, image.base
    seen, work, open_ = set(), [start], False
    while work:
        a = work.pop()
        while a not in seen:
            if a >= limit:
                return None, "runs into the next entry", False
            w = words[(a - base) >> 2]
            if not legal(w):
                return None, "not code", False
            seen.add(a)
            op = w >> 26
            if op == 18:
                if not w & 1:
                    li = w & 0x03FFFFFC
                    t = ((0 if w & 2 else a) + (li - 0x04000000 if li & 0x02000000 else li)) & 0xFFFFFFFF
                    if start <= t < limit:
                        work.append(t)
                    break
            elif op == 16 and not w & 1:
                bd = w & 0xFFFC
                t = ((0 if w & 2 else a) + (bd - 0x10000 if bd & 0x8000 else bd)) & 0xFFFFFFFF
                if start <= t < limit:
                    work.append(t)
                if (w >> 21) & 0x14 == 0x14:
                    break
            elif op == 19 and not w & 1 and (w >> 1) & 0x3FF in (16, 528):
                if (w >> 1) & 0x3FF == 528:
                    lo = max(start, a - 4 * SWITCH_BACK)
                    open_ = open_ or any(x >> 26 == 31 and (x >> 1) & 0x3FF in SWITCH_LOADS
                                         for x in words[(lo - base) >> 2:(a - base) >> 2])
                if (w >> 21) & 0x14 == 0x14:
                    break
            a += 4
    end = max(seen) + 4
    if end < limit and words[(end - base) >> 2] == BLR and words[(end - base - 4) >> 2] != BLR:
        end += 4   # the blr the compiler leaves after a tail call (b, bctr): dead, and the function's last word
    return end, None, open_


def start_like(image, t, limit):
    """body(), after the guard that t's own word is not an address inside the image (a pointer table in code)."""
    if image.base <= image.word(t) < image.base + 4 * len(image.words):
        return None, "a pointer word (a table of addresses)", False
    return body(image, t, limit)


def code_refs(image):
    """{address: {the lis that builds it}} for every word-aligned code address built with lis rD,hi followed within
    LIS_WINDOW bytes by addi/ori rX,rD,lo, before rD is written again."""
    words, base, refs = image.words, image.base, {}
    for lo, hi in image.code:
        i0, i1 = (lo - base) >> 2, (hi - base) >> 2
        for i in range(i0, i1):
            x = words[i]
            if x >> 26 != 15 or (x >> 16) & 31:   # lis rD, hi (addis rD, 0, hi)
                continue
            r, hv = (x >> 21) & 31, (x & 0xFFFF) << 16
            for j in range(i + 1, min(i1, i + LIS_WINDOW // 4)):
                y = words[j]
                op, ra, rd = y >> 26, (y >> 16) & 31, (y >> 21) & 31
                if op in (14, 24) and ra == r:   # addi / ori rX, rD, lo
                    lv = y & 0xFFFF
                    t = (hv + (lv - 0x10000 if op == 14 and lv & 0x8000 else lv)) & 0xFFFFFFFF
                    if image.in_code(t):
                        refs.setdefault(t, set()).add(base + 4 * i)
                    if rd == r:
                        break
                elif rd == r and op in PAIR_ENDS:
                    break
    return refs


def code_built_starts(image, funcs, eh_continuations=()):
    """Function starts the code builds with lis + addi/ori that no data word names (so the pointer pass misses them).
    image: an Image; funcs: {start: end} of the known functions; eh_continuations: the catch continuations
    (eh_tables.continuation_set), which the catch funclets also build this way but which run in their parent's frame.
    A target is kept when it is word-aligned in a code section, not a known start, right after a terminator
    (after_terminator), its first word's primary opcode is not 0 (data in the code section: Too Human's 8312ec1c,
    8312ec3c, 8312ec4c after a bctr), not a catch continuation, and built from outside the function that holds it (a
    jump table's case labels are built only by their own function, a function pointer by others; a target no
    function holds is kept). Too Human's 82644cf0, a vcall{64} thunk handed as a pointer-to-member to the delegate
    82581e68, sat inside 82644ce8, which the scan had sized to the next entry: the port stopped on missing_function
    (2026-11-14). The rule is gen_xbox code_pointers' (12e91f9e3, e101aebf3), shared: the port kit imports it; the
    census applies it with the body check on top (census.entries). Returns the sorted starts."""
    starts = sorted(funcs)

    def owner(a):
        i = bisect.bisect_right(starts, a) - 1
        if i < 0:
            return None
        lo, hi = starts[i], funcs[starts[i]]
        return (lo, hi) if lo <= a < hi else None

    conts = set(eh_continuations)
    out = []
    for t, rs in sorted(code_refs(image).items()):
        if t in funcs or t in conts or image.code_section(t - 4) is None:
            continue
        if not after_terminator(image.word(t - 4)) or image.word(t) >> 26 == 0:
            continue
        o = owner(t)
        if o is not None and all(o[0] <= r < o[1] for r in rs):
            continue
        out.append(t)
    return out


def sweep(image, regions, known):
    """The unreferenced starts in regions, [(lo, hi)] of code that no .pdata function, helper run or import thunk
    covers; known: the sorted starts already inside them. Walks each region: padding is skipped; a known start's
    body is stepped over (to its flow end, or when that is open or unknown to its first zero word, the size an
    added entry gets); any other word is a start when it is start_like up to the next known start, else its run is
    skipped the same way. Returns ([starts], Counter of the runs refused by reason)."""
    out, refused, word = [], collections.Counter(), image.word

    def run_end(a, nxt):
        a += 4
        while a < nxt and word(a) != 0:
            a += 4
        return a

    for lo, hi in regions:
        pos = lo
        while pos < hi:
            if word(pos) in PAD:
                pos += 4
                continue
            i = bisect.bisect_right(known, pos)
            nxt = min(known[i], hi) if i < len(known) else hi
            end, why, open_ = start_like(image, pos, nxt)
            if not (i and known[i - 1] == pos):
                if word(pos) == BLR:   # a lone blr with no reference: the dead return after a tail call
                    refused["a lone blr (the dead return after a tail call)"] += 1
                    pos += 4
                    continue
                if end is None:
                    refused[why] += 1
                else:
                    out.append(pos)
            pos = end if end is not None and not open_ else run_end(pos, nxt)
    return out, refused
