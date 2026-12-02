"""The static counts `nativiser report` reads from one function's generated C (scan_c), in one pass per file.

Moved out of nativiser_report.py, which keeps every name it had (it imports them from here). The counts are the same,
byte for byte in the report; only the way they are found changed: every brace is matched once with a stack (not
character by character from each `do {`), each goto's label is looked up in one map of the file's labels (not one
search of the text before it, per goto), and a loop body's poll test reads the file's rd/wr/call positions (not two
searches of a copy of the body). On Power Stone 2 that was 125,630 searches and 13.2 million dict lookups over 1,201
files, 81% of the report's time.

Nearest existing: nativiser_report.scan_c - this is that function, made cheaper; nativiser_threads.scan_ppc is the
PowerPC form and keeps its own loop.
"""
import bisect
import re

RAM = {"saturn": ((0x06000000, 0x06100000), (0x26000000, 0x26100000), (0x00200000, 0x00300000), (0x20200000, 0x20300000)),
       "dreamcast": ((0x0c000000, 0x0d000000), (0x8c000000, 0x8d000000), (0xac000000, 0xad000000))}
ACCESS = re.compile(r"\b(rd|wr)(8|16|32)\(\s*([^,)]+)")
DIVIDER = {"saturn": (0xffffff00, 0xffffff20)}  # on-chip units a divide goes through, per console
HW_IO = re.compile(r"\btc_hw_(?:read|write)(?:8|16|32)\(\s*(0x[0-9a-fA-F]+)")
CALLS = re.compile(r"\b(tc_call|tc_call_sp|tx_call|tc_tail)\s*\(\s*(0x[0-9a-fA-F]+)?")
CONST = re.compile(r"\b(?:rd|wr)(?:8|16|32)\(\s*(0x[0-9a-fA-F]+)u?\s*[,)]")
DO = re.compile(r"\bdo\s*\{")
GOTO = re.compile(r"\bgoto\s+(\w+)\s*;")
LABEL = re.compile(r"\b(\w+)\s*:")
BRACE = re.compile(r"[{}]")
STEPS = re.compile(r"\btc_steps\s*\(")
PR_TESTS = re.compile(r"if\s*\(\s*pr\s*==")
REG_SYNC = re.compile(r"\b(sh4_set_r|sh4_r|sat_set_r)\s*\(")
POLL_READ = re.compile(r"\brd(8|16|32)\(")
POLL_NOT = re.compile(r"\b(wr(8|16|32)|tc_call\w*|tx_call|tc_tail)\s*\(")


def _is_poll(body):
    return bool(POLL_READ.search(body)) and not POLL_NOT.search(body)


class _Spans:
    """Where one pattern matches in the whole text, to ask whether a match lies inside text[a:b]. The same answer as
    searching the slice: a body starts after `{` or `:`, so a \\b at its start reads the same, no match of these
    patterns can hold `{` or `:`, and each match has only one possible end."""

    def __init__(self, pat, text):
        self.starts, self.ends = [], []
        for m in pat.finditer(text):
            self.starts.append(m.start())
            self.ends.append(m.end())

    def inside(self, a, b):
        k = bisect.bisect_left(self.starts, a)  # matches do not overlap: the first from a ends first
        return k < len(self.starts) and self.ends[k] <= b


def _closes(text):
    """{index of a `{`: index just past the `}` that closes it}; the stack gives the same `}` as counting depth from it."""
    st, out = [], {}
    for b in BRACE.finditer(text):
        if b.group() == "{":
            st.append(b.start())
        elif st:
            out[st.pop()] = b.end()
    return out


def scan_c(text, console="saturn"):
    """Static counts of one function's generated C: what each waste class's rule reads."""
    acc = ACCESS.findall(text)
    consts = [int(m.group(1), 16) for m in CONST.finditer(text)]
    ram = RAM.get(console, ())
    hw = sorted({a for a in consts if not any(lo <= a < hi for lo, hi in ram)})
    loops, polls = 0, 0
    dos, gotos = list(DO.finditer(text)), list(GOTO.finditer(text))
    if dos or gotos:
        rd, nopoll = _Spans(POLL_READ, text), _Spans(POLL_NOT, text)

        def poll(a, b):
            return rd.inside(a, b) and not nopoll.inside(a, b)
    if dos:
        closes = _closes(text)
        for m in dos:  # do { ... } while (...); by brace matching
            loops += 1
            polls += poll(m.end(), closes.get(m.end() - 1, len(text)))
    if gotos:
        labels = {}
        for m in LABEL.finditer(text):  # each label's first place, as a search of the text before the goto finds it
            labels.setdefault(m.group(1), m.span())
        for m in gotos:  # a backward goto: the body from its label
            lab = labels.get(m.group(1))
            if lab and lab[0] < m.start():
                loops += 1
                polls += poll(lab[1], m.start())
    calls, io = CALLS.findall(text), HW_IO.findall(text)
    lo, hi = DIVIDER.get(console, (1, 0))
    return {"statements": text.count(";"), "accesses": len(acc), "stack": sum(1 for a in acc if a[2].strip().startswith("r15")),
            "calls": len(calls), "callees": sorted({int(c[1], 16) for c in calls if c[1]}),
            "steps": len(STEPS.findall(text)), "pr_tests": len(PR_TESTS.findall(text)),
            "reg_sync": len(REG_SYNC.findall(text)), "loops": loops, "polls": polls,
            "hw": hw[:8], "const_reads": len({a for a in consts}),
            "divider": sum(1 for a in io if lo <= int(a, 16) < hi), "hw_io": len(io)}
