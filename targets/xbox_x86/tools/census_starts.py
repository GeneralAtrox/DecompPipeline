"""Function starts of an original Xbox image that has no linker map: a census by flow and by reference.

Rewritten from the 2026-12-05 census measurement (.work/xboxcensus/census.py, passes P1 to P3) on the target's own
decoder, with the Dreamcast and Xbox 360 census lessons applied (docs/LESSONS.md, docs/NEW_GAME.md,
targets/xbox360_ppc/tools/census_starts.py):
  - a start is an address something refers to: the entry point, a direct call, a code pointer in data or in an
    immediate, or a tail jump. Each start records its source;
  - no start inside another function's body: a start with a weak source (pointer, immediate, tail jump) that another
    function reaches by falling through or by a conditional jump is that function's label and is dropped. A called
    address reached that way is kept and counted (calls are the strongest evidence there is);
  - a fragment reached only by its parent's jumps stays the parent's (no start is made for it);
  - a weak start must decode cleanly to its returns, must not overlap decoded instructions, and must follow the end
    of code (a return, a jump, padding, a section start);
  - a prologue nothing refers to is a candidate, never a function: candidates are listed and counted apart.
Jump tables are followed here without the translator's bounds proof (every consecutive table word that points into
the same section), so their case labels are known to be labels. The image is decoded, never run.

usage: python census_starts.py IMAGE_DIR           (a folder with image.bin and image.json: prints the counts)
"""
import bisect
import collections
import json
import pathlib
import re
import struct
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "translator"))
from xbx86 import xbe  # noqa: E402
from xbx86.decode import Undecodable, decode  # noqa: E402

STRONG = ("entry", "call")
PROLOGUE = re.compile(rb"\x55\x8b\xec|\x6a\xff\x68|\x83\xec[\x04-\x7f]|\x81\xec|\x56\x8b\xf1|\x51\x56|\x53\x56\x57|\x56\x57"
                      rb"|\x8b\x44\x24\x04|\x8b\x4c\x24\x04|\xa1....\x85", re.S)
TABLE_MAX, TABLE_NEAR = 1024, 0x4000
PAD = (0xCC, 0x90, 0x00)


class Census:
    def __init__(self, buf, base, sections, entry):
        self.buf, self.base, self.entry = bytes(buf), base, entry
        self.code = sorted((s["va"], s["va"] + min(s["vsize"], s["rawsize"]), s["name"]) for s in sections
                           if s["flags"] & 4 and s["name"] not in xbe.DATA_SECTIONS and min(s["vsize"], s["rawsize"]) > 0)
        self.data = [(s["va"], s["va"] + min(s["vsize"], s["rawsize"])) for s in sections]
        self.ins = {}                       # addr -> (size, kind, target or targets)
        self.cov = bytearray(len(buf))      # 1: an instruction starts here, 2: inside one
        self.starts = {}                    # addr -> source
        self.refused = collections.Counter()
        self.imms = set()
        self.notes = collections.Counter()

    def sec(self, a):
        for lo, hi, name in self.code:
            if lo <= a < hi:
                return lo, hi, name
        return None

    def _decode(self, a):
        """(size, kind, target, immediates) of the instruction at a, None when the bytes are no instruction. Kinds:
        n plain, c direct call, C indirect call, j direct jump, J indirect jump (target: the table's entries),
        b conditional jump, r return, x stop (padding, int3, hlt)."""
        try:
            i = decode(self.buf, a - self.base, a)
        except (Undecodable, IndexError, struct.error):
            return None
        mn, ops = i.mn, i.ops
        imm = [o[1] for o in ops if o[0] == "i" and self.sec(o[1])] if mn in ("push", "mov") else []
        if mn is None:
            return i.size, "x" if i.stop else "n", None, imm
        if mn == "ret":
            return i.size, "r", None, imm
        if mn in ("call", "jmp"):
            if ops[0][0] == "j":
                return i.size, "c" if mn == "call" else "j", ops[0][1], imm
            if mn == "call":
                return i.size, "C", None, imm
            return i.size, "J", ops[0], imm
        if mn[0] == "j" and ops and ops[0][0] == "j":
            return i.size, "b", ops[0][1], imm
        if mn == "cmp" and ops[0][0] == "r" and ops[1][0] == "i" and ops[1][1] < TABLE_MAX:
            return i.size, "n", ops[1][1] + 1, imm  # the bound of a jump table that follows (cmp reg, N; ja)
        return i.size, "n", None, imm

    def _table(self, a, op, bound):
        """The entries of jmp [reg*4 + table]: consecutive words that point into the jump's own section, at most
        the bound a cmp just before gave; with no bound, only entries within TABLE_NEAR of the jump, up to the first
        known start (a vtable may follow the table)."""
        if op[0] != "m" or op[1] is not None or op[2] is None or op[3] != 4:
            return ()
        s, out, off = self.sec(a), [], op[4] - self.base
        while len(out) < (bound or TABLE_MAX) and 0 <= off <= len(self.buf) - 4:
            v = struct.unpack_from("<I", self.buf, off)[0]
            if not s or not s[0] <= v < s[1] or (not bound and (abs(v - a) > TABLE_NEAR or v in self.starts)):
                break
            out.append(v)
            off += 4
        return tuple(out)

    def flow(self, seed, strong):
        """Decode everything reached from seed. A weak seed is all or nothing: bytes that are no instruction, flow
        out of the code, a call out of the code or an overlap with decoded instructions refuse it (the reason is
        returned). Returns (None, calls) when taken."""
        new, calls, imms, work, bad = {}, set(), set(), [seed], None
        while work and not (bad and not strong):
            a, bound = work.pop(), (None, 0)
            while a not in self.ins and a not in new:
                s = self.sec(a)
                d = self._decode(a) if s else None
                if d is None or a + d[0] > s[1]:
                    bad = "flow leaves the code" if not s else "bytes that are no instruction"
                    break
                if any(self.cov[a - self.base:a - self.base + d[0]]):
                    bad = "overlaps decoded instructions"
                    break
                size, kind, t = d[:3]
                if kind == "n":
                    bound, t = ((t, 6) if t else (bound[0], bound[1] - 1)), None
                elif kind == "J":
                    t = self._table(a, t, bound[0] if bound[1] > 0 else None)
                new[a] = (size, kind, t)
                imms.update(d[3])
                if kind == "c":
                    if self.sec(t):
                        calls.add(t)
                    elif not strong:
                        bad = "a call out of the code"
                        break
                elif kind == "b":
                    work.append(t)
                elif kind == "J":
                    work.extend(t)
                elif kind == "j":
                    a = t
                    continue
                if kind in "rxJ":
                    break
                a += size
        if bad and not strong:
            return bad, ()
        if bad:
            self.notes["strong start whose flow ends badly: " + bad] += 1
        for a, d in new.items():
            o = a - self.base
            if not any(self.cov[o:o + d[0]]):  # a strong flow's last bad instruction may overlap: left out
                self.ins[a] = d
                self.cov[o] = 1
                self.cov[o + 1:o + d[0]] = b"\x02" * (d[0] - 1)
        self.imms |= imms
        return None, calls

    def add_strong(self, seeds, source):
        work = list(seeds)
        while work:
            a = work.pop()
            if self.starts.get(a) in STRONG:
                continue
            if self.cov[a - self.base] == 2:
                self.notes["call into the middle of a decoded instruction (not taken)"] += 1
                continue
            self.starts[a] = source if a != self.entry else "entry"
            work.extend(self.flow(a, True)[1])
            source = "call"

    def after_end(self, a):
        """Whether a follows the end of code: a section start, padding, or an instruction that does not fall through."""
        s = self.sec(a)
        if s and a == s[0]:
            return True
        o = a - self.base
        if self.cov[o - 1]:
            for k in range(1, 16):
                d = self.ins.get(a - k)
                if d is not None:
                    return a - k + d[0] == a and d[1] in "rjJx"
            return False
        return self.buf[o - 1] in (0xCC, 0x90, 0xC3) or (self.buf[o - 3] == 0xC2 and self.buf[o - 1] == 0)

    def pointers(self):
        """{code address: source} of the 4-byte-aligned words outside decoded instructions that point into the code.
        A run of two or more is a vtable; a single word is a pointer. A run whose every target lies just below the
        run itself (within TABLE_NEAR) is a jump table left behind its function, whether or not the jump that uses
        it was reached: its targets are that function's case labels, never starts."""
        out, labels = {}, set()

        def close(run, at):
            if len(run) > 1 and all(0 < at - t < TABLE_NEAR for t in run):
                labels.update(run)
                return
            for t in run:
                out[t] = "vtable" if len(run) > 1 or out.get(t) == "vtable" else "pointer"

        for lo, hi in self.data:
            run, at = [], lo
            for a in range(lo, hi - 3, 4):
                o = a - self.base
                v = struct.unpack_from("<I", self.buf, o)[0]
                if not any(self.cov[o:o + 4]) and self.sec(v):
                    at = a if not run else at
                    run.append(v)
                else:
                    close(run, at)
                    run = []
            close(run, at)
        self.notes["case labels of jump tables behind their functions (not starts)"] = len(labels)
        return {t: src for t, src in out.items() if t not in labels}

    def weak(self, cands):
        """Take each candidate {addr: source} that has start evidence and decodes cleanly; True when one was taken."""
        took = False
        for a in sorted(cands):
            if a in self.starts or (a, cands[a]) in self.tried:
                continue
            self.tried.add((a, cands[a]))
            o = a - self.base
            if self.cov[o] == 2:
                self.refused["points into the middle of an instruction"] += 1
            elif not self.after_end(a):
                self.refused["does not follow the end of code" if not self.cov[o] else "a label inside decoded code"] += 1
            elif self.buf[o] in PAD:
                self.refused["points at padding"] += 1
            else:
                why, calls = (None, ()) if self.cov[o] else self.flow(a, False)
                if why:
                    self.refused[why] += 1
                    continue
                self.starts[a] = cands[a]
                self.add_strong(calls, "call")
                took = True
        return took

    def ownership(self):
        """Drops each weak start that lies in another function's body, and returns the addresses only direct jumps
        reach (tail-jump targets). In a body: reached by falling through (not after a call: the callee may not
        return), named by a conditional jump or a jump table, or below the furthest address the function reaches by
        those and by short jumps (an exception filter or handler the function jumps over: a fragment its tables
        point to, owned by its parent). A walk stops at a called start and crosses a weak one."""
        inside, jumped = {}, collections.defaultdict(set)
        weak = sorted(a for a, src in self.starts.items() if src not in STRONG)
        for f in sorted(self.starts):
            seen, work, top = set(), [(f, True)], f
            while work:
                (a, near), fell = work.pop(), False
                while a not in seen and a in self.ins:
                    if a != f and a in self.starts:
                        if fell is None:  # after a call that need not return: the next function, not this one
                            break
                        if self.starts[a] in STRONG:
                            self.shared.add(a)
                            break
                        inside.setdefault(a, f)
                    seen.add(a)
                    top = max(top, a) if near else top
                    size, kind, t = self.ins[a]
                    if kind in "bJ":
                        for x in (t,) if kind == "b" else t:
                            if x in self.starts and x != f and self.starts[x] not in STRONG:
                                inside.setdefault(x, f)
                            if self.starts.get(x) not in STRONG:
                                work.append((x, near))
                    elif kind == "j":
                        jumped[t].add(f)
                        if t not in self.starts:
                            work.append((t, near and size == 2))
                    if kind in "rxjJ":
                        break
                    fell = None if kind in "cC" and a + size in self.starts else True
                    a += size
            for t in weak[bisect.bisect_right(weak, f):bisect.bisect_left(weak, top)]:
                inside.setdefault(t, f)
        for a, f in inside.items():
            self.refused["inside the body of another function (%s)" % self.starts.pop(a)] += 1
        return {t for t in jumped if t not in self.starts and t in self.ins}, jumped

    def tail_starts(self, tails, jumped):
        """A jump target is a start when only jumps reach it (nothing falls into it, no conditional jump names it) and
        it follows the end of code; else it is a fragment of the function that jumps to it."""
        fall = {a + d[0] for a, d in self.ins.items() if d[1] in "nbcC"} | {d[2] for d in self.ins.values() if d[1] == "b"}
        fall |= {x for d in self.ins.values() if d[1] == "J" for x in d[2]}
        took = False
        for t in sorted(tails):
            if t not in fall and self.after_end(t) and any(f > t or t - f > 16 for f in jumped[t]):
                self.starts[t] = "tailjmp"
                took = True
        return took

    def candidates(self):
        """Code nothing refers to: {addr: "prologue" or "sweep"} for each undecoded address that follows the end of
        code, is not padding and decodes cleanly to its returns. Candidates, not functions: nothing here is added to
        the starts. Their instructions are marked decoded so one candidate is counted once (call last)."""
        out = {}
        for lo, hi, _ in self.code:
            for a in range(lo, hi):
                o = a - self.base
                if self.cov[o] or self.buf[o] in PAD or not self.after_end(a):
                    continue
                if self.flow(a, False)[0] is None:
                    out[a] = "prologue" if PROLOGUE.match(self.buf, o) else "sweep"
        return out

    def run(self):
        self.tried, self.shared = set(), set()
        self.add_strong([self.entry], "entry")
        for _ in range(12):
            cands = dict.fromkeys(self.imms, "immediate")
            cands.update(self.pointers())
            took = self.weak(cands)
            tails, jumped = self.ownership()
            took |= self.tail_starts(tails, jumped)
            if not took:
                break
        self.ownership()
        if self.shared:
            self.notes["called starts that another function's flow also reaches (kept)"] = len(self.shared)
        return self


def census(buf, info):
    """({addr: source}, statistics) for a loaded image and its image.json facts."""
    c = Census(buf, info["base"], info["sections"], info["entry"]).run()
    cand = c.candidates()
    stats = dict(starts=len(c.starts), by_source=dict(collections.Counter(c.starts.values()).most_common()),
                 instructions=len(c.ins), decoded_bytes=sum(d[0] for d in c.ins.values()),
                 code_bytes=sum(hi - lo for lo, hi, _ in c.code), refused=dict(c.refused.most_common()),
                 candidates=dict(collections.Counter(cand.values())), notes=dict(c.notes))
    return c.starts, stats, cand


def main():
    d = pathlib.Path(sys.argv[1])
    info = json.loads((d / "image.json").read_text(encoding="utf-8"))
    starts, stats, _ = census((d / "image.bin").read_bytes(), info)
    print(json.dumps(stats, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
