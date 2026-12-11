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


NARROW_RD = re.compile(r"\brd(?:8|16)\(")
STEP_LINE = re.compile(r"^(r1[0-5]|r[0-9]) [+-]= (?:0x[0-9a-f]+u|\d+u);$")
PLAIN_STMT = re.compile(r"^(?:[A-Za-z_][\w.\[\]]* (?:[-+&|^]|<<|>>)?= [^{}]*|[a-z_]\w*\([^{}]*\));$")
CALL_IN = re.compile(r"\b\w+\(")
NAME = re.compile(r"\b[A-Za-z_]\w*\b(?!\s*\()")
LHS = re.compile(r"^([A-Za-z_][\w.\[\]]*) (?:[-+&|^]|<<|>>)?= ")


def sink_steps(body):
    """In a run of plain statements, a call that follows `rN += K;` (itself after an 8- or 16-bit read)
    and does not depend on the step moves above it, with the statements that do depend on it staying in order
    after the call. The judge's compiler (MSVC /O1) miscompiles the first form: it gives the read's address (rN plus
    something else) an induction variable of its own and steps it before the read instead of after (PS2 8c02cc20
    read each byte 7 too far: `r3 = rd8(r6 + r5); r5 += 7u; wr8(r4, (u8)r3);` in a counted loop; a 32-bit read, or
    the step after the call, compiles right; 8c126500 likewise through a copy, `r0 = r4 << 1; ... rd16(r0 + r5)`).
    Only statements that touch nothing the others touch change places, and never two memory accesses or calls."""
    out = list(body)

    def plain(x):           # a comment, or assignments and calls only (no if, break, label, brace, return)
        y = x.strip()
        return y.startswith("/*") or (all(PLAIN_STMT.match(z.strip() + ";") for z in y[:-1].split(";"))
                                      and y.endswith(";") and not y.startswith(("return", "goto", "break", "continue")))

    def ind(x):
        return len(x) - len(x.lstrip())

    def code(x):
        return not x.strip().startswith("/*")

    def names(x):
        return set(NAME.findall(re.sub(r"\b0x[0-9a-f]+u\b|\b\d+u?\b", "", x))) - {"u32", "s32", "u16", "s16", "u8", "s8", "f32"}

    def writes(x):
        out = set()
        for z in x.strip().split(";"):
            m = LHS.match(z.strip())
            if m:
                out.add(m.group(1).split("[")[0].split(".")[0])
        return out
    i = 0
    while i < len(out):
        m = STEP_LINE.match(out[i].strip())
        if not m:
            i += 1
            continue
        reg, lv = m.group(1), ind(out[i])

        def same(k):
            return 0 <= k < len(out) and plain(out[k]) and ind(out[k]) == lv
        j = i - 1          # an 8- or 16-bit read since reg was last written, in this run
        hit = False
        while same(j) and not (code(out[j]) and reg in writes(out[j])):
            hit |= code(out[j]) and bool(NARROW_RD.search(out[j]))    # (through reg or a copy of it: r0 = r4 << 1)
            j -= 1
        if not hit:
            i += 1
            continue
        k, units, cur = i, [], []  # units: a statement with the comments right before it
        while same(k):
            cur.append(out[k])
            if code(out[k]):
                units.append(cur)
                cur = []
            k += 1
        tail = cur              # comments at the end of the run stay there
        dep, free = [units[0]], []
        dn, dw = names(units[0][-1]), writes(units[0][-1])
        dcall = bool(CALL_IN.search(units[0][-1]))
        for u in units[1:]:
            x = u[-1]
            xn, xw, xc = names(x), writes(x), bool(CALL_IN.search(x))
            # u crosses the dependent statements before it: it reads none of their results, writes nothing they
            # name, and is not a second memory access or call
            if not (xn & dw) and not (xw & dn) and not (xc and dcall):
                free.append(u)
            else:
                dep.append(u)
                dn |= xn
                dw |= xw
                dcall |= xc
        if any(CALL_IN.search(u[-1]) for u in free):
            new = [y for u in free + dep for y in u] + tail
            out[i:k] = new
        i += 1
    return out
