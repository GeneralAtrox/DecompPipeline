"""xbref: the edges worth a vector (docs/LESSONS.md, "compare edges need their own vectors").

Called by the handlers only while vectors are being chosen (Machine.probe). tag(): this run reached an edge at this
instruction (operands equal, a carry out, a negative source, a zero count...). want(): an edge not reached yet and
the operand value that would reach it; Machine.mutation turns that into a changed input when the operand's value
traces back to one. vectors.py keeps a vector only when it reaches an edge no kept vector has. The edges are
properties of the instruction's operands, not of any planted fault.
"""


def alu(m, ins, a, b, r, bits):
    mn, (d, s) = ins.mn, ins.ops
    mask, sign = (1 << bits) - 1, 1 << (bits - 1)
    t, w = m.tag, m.want
    t("z" if r == 0 else "s" if r & sign else "p")
    if mn in ("and", "or", "xor", "test"):
        w("z", d, 0)
        w("s", d, sign | 1)
        if s[0] == "i":
            w("p", d, b & (sign - 1))
        return
    if a == b:
        t("eq")
    if b == 0:
        t("b0")
    t("cy" if m.cf else "nc")
    if m.of:
        t("ov")
    if mn in ("add", "adc"):
        w("b0", s, 0)
        # a sum that wraps to zero (carry out and zero together): through the destination, else through the source
        # when the destination is computed (a shifted index plus a table word, a pointer plus a field)
        if not w("z", d, -b & mask) and s[0] != "i":
            w("z", s, -a & mask)
        w("cy", d, mask)
        w("ov", d, sign - 1)
        w("nc", d, 0)
        return
    if a == (b - 1) & mask:
        t("lt1")
    if a == (b + 1) & mask:
        t("gt1")
    if not w("eq", d, b):
        w("eq", s, a)
    if not w("lt1", d, (b - 1) & mask):
        w("lt1", s, (a + 1) & mask)
    if not w("gt1", d, (b + 1) & mask):
        w("gt1", s, (a - 1) & mask)
    w("ov", d, b ^ sign)
    w("b0", s, 0)
    if mn == "cmp" and s[0] == "i" and b <= 16:  # a small bound: a switch or a table index; reach every value
        if a <= b:
            t("v%d" % a)
        for k in range(b + 1):
            w("v%d" % k, d, k)


def unary(m, ins, a, r, bits):
    mask, sign = (1 << bits) - 1, 1 << (bits - 1)
    d = ins.ops[0]
    m.tag("z" if r == 0 else "s" if r & sign else "p")
    if m.of:
        m.tag("ov")
    if ins.mn == "inc":
        m.want("z", d, mask)
        m.want("ov", d, sign - 1)
    elif ins.mn == "dec":
        m.want("z", d, 1)
        m.want("ov", d, sign)
        m.want("s", d, 0)
    else:
        m.want("z", d, 0)
        m.want("ov", d, sign)


def shift(m, ins, a, n, bits):
    d, cnt = ins.ops
    sign = 1 << (bits - 1)
    m.tag("neg" if a & sign else "pos")
    m.tag("c0" if n == 0 else "c1" if n == 1 else "cbig" if n >= bits else "cn")
    m.want("neg", d, a | sign | 1)
    m.want("pos", d, (a & (sign - 1)) | 2)
    if cnt[0] == "r":
        m.want("c0", cnt, 0)
        m.want("c1", cnt, 1)
        m.want("cn", cnt, bits - 1)
        m.want("cbig", cnt, 31)


def ext(m, s, v, bits):
    sign = 1 << (bits - 1)
    m.tag("neg" if v & sign else "pos")
    m.want("neg", s, v | sign | 1)
    m.want("pos", s, v & (sign - 1))


def mul(m, x, a, b, bits):
    sign = 1 << (bits - 1)
    m.tag("ov" if m.cf else "nov")
    if (a | b) & sign:
        m.tag("neg")
    m.want("ov", x, sign | 3)
    m.want("neg", x, (1 << bits) - 1)
    m.want("nov", x, 1)


def lea(m, s):
    ix = ("r", s[2], 32)
    m.tag("ix" if m.r[s[2]] else "ix0")
    m.want("ix", ix, 1)
    m.want("ix0", ix, 0)


def div(m, s, a, b, bits, signed):
    sign = 1 << (bits - 1)
    m.tag("b1" if b == 1 else "bneg" if b & sign else "b")
    if a & (1 << (2 * bits - 1)):
        m.tag("aneg")
    m.want("b1", s, 1)
    m.want("b", s, 3)
    if signed:
        m.want("bneg", s, (1 << bits) - 3)


def rep(m, n):
    m.tag("rep0" if n == 0 else "rep1" if n == 1 else "repn")
    cx = ("r", 1, 32)
    m.want("rep0", cx, 0)
    m.want("rep1", cx, 1)
    m.want("repn", cx, 3)
