"""The C's size and shape for DP: every call's TcArgs fields written alike (fill_call_args, for DP's draft step), and the
translation fitted under DP's 60 KB work.c cap (fit, compact). Moved out of translate.py (its size cap) unchanged, with
fit's last step (lean) added."""
import re


FIELD_LINE = re.compile(r"^\s*a\.(r|fr|s|rlo)\[(\d)\] = (.*);$")
FIELD_ORDER = [("r", k) for k in range(4)] + [("fr", k) for k in range(8)] + [("s", k) for k in range(8)] + [("rlo", k) for k in range(4)]


def fill_call_args(body):
    """Every call writes the same TcArgs fields: those any call of the function writes, 0 where its callee takes
    nothing there. (DP's draft step takes a field's value from the assignments right before the call, or from the
    block's initializer only when no statement ever writes that field.)"""
    used = {(m.group(1), int(m.group(2))) for x in body for m in [FIELD_LINE.match(x)] if m}
    if not used:
        return body
    want = [f for f in FIELD_ORDER if f in used]
    out = []
    for x in body:
        if "tc_call(" not in x:
            out.append(x)
            continue
        got = {}
        while out and FIELD_LINE.match(out[-1]):
            m = FIELD_LINE.match(out.pop())
            got.setdefault((m.group(1), int(m.group(2))), m.group(3))
        ind = x[:len(x) - len(x.lstrip())]
        out += [f"{ind}a.{f}[{k}] = {got.get((f, k), '0')};" for f, k in want]
        out.append(x)
    return out


def fit(make, comments=True):
    """The translation under DP's 60 KB work.c cap: without comments, then compact, then with the calls to
    callees DP's meta does not list through the tx_call helper (make(comments, helper) translates), then without
    fill_call_args' 0 fields (lean): a call writes only the TcArgs fields its callee takes, the judge compares no other
    (Dynamite Cop 8c085b9e: 264 calls, each writing 15 fields)."""
    src = make(comments)
    if comments and len(src) > 58000:
        src = make(False)
    if len(src) > 58000:
        src = compact(src)
    if len(src) > 58000:
        src = compact(make(False, True))
    if len(src) > 58000:
        src = compact(make(False, True, lean=True))
    return src


def compact(src, helper_min=5):
    """The same C without optional whitespace. A space is kept only between two identifier/number characters (`u32 r0`, `goto L_x`) or
    between two operator characters (where `a - -b` must not become `a--b`), so no token changes. (The output has no string literals.)"""
    def idc(c):
        return c.isalnum() or c == "_"
    ops = set("+-*/%&|^<>=!~")
    out = []
    for ln in src.splitlines():
        ln = ln.strip()
        if ln.startswith("#"):
            out.append(ln)      # the #include line stays as it is
            continue
        r = []
        for k, ch in enumerate(ln):
            if ch == " " and r and k + 1 < len(ln):
                left, right = r[-1], ln[k + 1]
                if not (idc(left) and idc(right)) and not (left in ops and right in ops):
                    continue
            r.append(ch)
        out.append("".join(r))
    # Sign-extending loads through a static helper: `(u32)(s32)(s16)rd16(x)` is a call whose result is cast, so
    # `sx16(x)` with sx16 returning that same expression is the same value.
    helpers = []
    for bits, cast in ((8, "(u32)(s32)(s8)rd8("), (16, "(u32)(s32)(s16)rd16(")):
        uses = sum(x.count(cast) for x in out)
        if uses >= helper_min:
            out = [x.replace(cast, f"sx{bits}(") for x in out]
            helpers.append(f"static u32 sx{bits}(u32 a){{return {cast}a);}}")
    if helpers:
        k = next(j for j, x in enumerate(out) if x.startswith("#include"))
        out[k + 1:k + 1] = helpers
    # Several statements to a line (never the #include line). A call ends its line, so a line holds the TcArgs
    # statements of one call only (DP's R12 lint reads them line by line: Spawn 8c5ad9ec).
    joined, cur = [], ""
    for x in out:
        if x.startswith("#") or not x:
            if cur:
                joined.append(cur)
            joined.append(x)
            cur = ""
        elif cur and len(cur) + len(x) <= 160:
            cur += (" " if idc(cur[-1]) and idc(x[0]) else "") + x
        else:
            if cur:
                joined.append(cur)
            cur = x
        if "tc_call" in x and cur:
            joined.append(cur)
            cur = ""
    if cur:
        joined.append(cur)
    return "\n".join(joined) + "\n"
