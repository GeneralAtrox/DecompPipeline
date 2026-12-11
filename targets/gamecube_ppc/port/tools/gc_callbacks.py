"""Functions reached only through a pointer: callbacks the SDK and the game pass by address (DVDInquiryAsync's
InquiryCallback, alarm and thread functions), which a workspace's body list (Ghidra's, from calls) can miss. A port
calls them through tc_call like any other, so each needs a body to translate.

A pointer is a word in the executable's data, or an address the code builds (lis rX,HI then addi/ori rY,rX,LO), that lands
in the text outside every known body. Each becomes a body from its address to the next known body or pointer, its
trailing zero padding cut, if it ends in a return or a branch.

A jump table's entries are words in the data too, but they are the cases of a switch (lis/addi of the table, lwzx, mtctr,
bcctr), not functions: switch_bodies gives each such run of cases outside the known bodies to the function that switches
(as the judge's TcSwitchBody does for a harnessed one), and pointer_bodies leaves them alone. Taken as functions, a case
lost the switching function's registers (Skies of Arcadia's text box 8010bbd8: a null object at its case 8010bf0c).

Nearest existing: targets/gamecube_ppc/port/tools/gc_port_form.stack_top (reads lis/addi pairs from the boot code only);
The workspace's own body list comes from Ghidra's prepare, which the kit does not re-run.
"""
from __future__ import annotations

import bisect
import struct

from ppctranslate.decode import decode
from ppctranslate.flow import FlowAnalysis, gpr_writes

BLR, RFI, BCTR = 0x4E800020, 0x4C000064, 0x4E800420


def _words(data):
    return struct.unpack(f">{len(data) // 4}I", data[:len(data) // 4 * 4])


def _refs(dol):
    """Every address the image names: data words and the code's lis/addi (or ori) pairs."""
    out = set()
    for base, data, text in dol.sections:
        w = _words(data)
        if not text:
            out.update(w)
            continue
        for i, x in enumerate(w):
            if x >> 26 != 15 or (x >> 16) & 31:  # lis rD,HI (addis rD,0,HI)
                continue
            rd, hi = (x >> 21) & 31, (x & 0xFFFF) << 16
            for y in w[i + 1:i + 17]:  # 16: the scheduler spreads a pair (Skies' salInitDsp: lis r4 9 before addi r4,r4)
                op, rt, ra, lo = y >> 26, (y >> 21) & 31, (y >> 16) & 31, y & 0xFFFF
                if ra == rd and op == 14:
                    out.add((hi + (lo - 0x10000 if lo & 0x8000 else lo)) & 0xFFFFFFFF)
                    break
                if ra == rd and op == 24:
                    out.add(hi | lo)
                    break
                if rt == rd and op not in (36, 44, 38):  # rD rewritten by anything but a store
                    break
    return out


def _table(dol, words, k):
    """Find the data table loaded into CTR and the nearby unsigned bound on its index."""
    trace = []
    for word in reversed(words[max(0, k - 32):k]):
        insn = decode(word)
        indirect = insn.op in ("bclr", "bcctr") and insn.bo & 0x14 == 0x14
        linked = insn.op in ("bc", "bclr", "bcctr") and insn.lk
        if insn.op == "b" or indirect or linked:
            break
        trace.append(insn)
    count = next((i.uimm + 1 for i in trace if i.op == "cmpli"), None)
    move = next((j for j, i in enumerate(trace) if i.op == "mtspr" and i.spr == 9), len(trace))
    if move == len(trace):
        return None, count
    source = trace[move].rd
    for j in range(move + 1, len(trace)):
        load = trace[j]
        if source not in gpr_writes(load):
            continue
        if load.op == "lwzx":
            for reg in (load.ra, load.rb):
                base = FlowAnalysis().resolve(reg, trace, j + 1) if reg else None
                if base is not None and dol.has(base, 4) and not dol.is_text(base):
                    return base, count
        break
    return None, count


def switch_bodies(dol, bodies):
    """{addr: [(lo, hi)]}: the cases of each function's jump tables that lie outside every known body, as more of its
    body: from the first such case to the next known body."""
    spans = sorted((lo, hi) for rs in bodies.values() for lo, hi in rs)
    los = [lo for lo, _ in spans]
    out = {}
    for f, rs in bodies.items():
        for lo, hi in rs:
            words = [dol.u32(a) for a in range(lo, hi, 4)] if dol.has(lo, hi - lo) else []
            for k, x in enumerate(words):
                if x != BCTR:
                    continue
                base, n = _table(dol, words, k)
                if base is None or dol.is_text(base) or not dol.has(base, 4):
                    continue
                cases = []
                for i in range(n or 1024):
                    t = dol.u32(base + 4 * i) if dol.has(base + 4 * i, 4) else 1
                    if t & 3 or not dol.is_text(t) or abs(t - lo) > 0x10000:
                        break
                    cases.append(t)
                if n and len(cases) < n:
                    continue
                outside = sorted(t for t in set(cases) if not any(a <= t < b for a, b in spans + out.get(f, [])))
                if not outside:
                    continue
                k2 = bisect.bisect_right(los, outside[0])
                end = los[k2] if k2 < len(los) else outside[-1] + 4
                if end > outside[-1]:
                    out.setdefault(f, []).append((outside[0], end))
    return out


def pointer_bodies(dol, bodies):
    """{addr: [(lo, hi)]} for each function named only by pointer, outside the known bodies (with switch_bodies' cases
    counted as known)."""
    spans = sorted((lo, hi) for rs in bodies.values() for lo, hi in rs)
    los = [lo for lo, _ in spans]

    def covered(a):
        k = bisect.bisect_right(los, a) - 1
        return k >= 0 and spans[k][0] <= a < spans[k][1]

    cands = sorted(a for a in _refs(dol) if a % 4 == 0 and dol.is_text(a) and not covered(a) and a not in bodies)
    starts = sorted(set(los) | set(cands))
    out = {}
    for a in cands:
        k = bisect.bisect_right(starts, a)
        end = starts[k] if k < len(starts) else a + 0x4000
        sec = dol.find(a, 4)
        end = min(end, sec[0] + len(sec[1]))
        while end > a and dol.u32(end - 4) == 0:
            end -= 4
        if end <= a or dol.u32(a) == 0:
            continue
        last = dol.u32(end - 4)
        if last in (BLR, RFI) or (last >> 26 == 18 and not last & 1):
            out[a] = [(a, end)]
    for a in cands:
        k = bisect.bisect_right(starts, a)
        if k == len(starts):
            continue
        end = starts[k]
        lo = max(a, end - 132)
        if not dol.has(lo, end - lo) or dol.u32(end - 4) != BCTR:
            continue
        words = [dol.u32(p) for p in range(lo, end, 4)]
        table, count = _table(dol, words, len(words) - 1)
        if table is None or not count or dol.is_text(table) or not dol.has(table, 4 * count):
            continue
        cases = {dol.u32(table + 4 * i) for i in range(count)}
        # The catalogue or the pointer scan can split the cases away from their dispatch head.
        if all(end <= t <= end + 0x10000 and (t in bodies or t in out) for t in cases):
            out[a] = [(a, end)] + sorted({span for t in cases for span in (bodies.get(t) or out[t])})
    return out
