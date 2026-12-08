"""The slice judge, step 3: verdicts from three records of the same vectors: the Ghidra answer key (expected.txt),
our own reference xbref (ref.txt) and the translated C (got.txt).

Rules (AGENTS.md "What byte matched means", with the exit state compared from the start). A vector counts when BOTH
references run it without a fault. Per such vector, bit for bit: the eight registers at exit, every status flag the
original leaves defined plus DF, every call in order (target, registers, return address and 8 stack words), the final
bytes of every address written (stack included), and the xmm registers when the function uses them.
  - Ghidra's x86 model does not maintain AF, so AF is compared against xbref only.
  - The two references are compared with each other on every vector. A difference is a JUDGE FAULT: the function is
    reported REFDIS (never PASS) with what differs, and vectors valid in only one reference are counted by reason.
  - A vector the Ghidra record marks "not modelled" (it reads AF, or uses an operation Ghidra has no p-code for) is
    judged against xbref alone, and counted.
  - Floats: Ghidra's model is measured not to follow the processor on NaN results (it gives one fixed NaN), on
    denormals (it gives zero), on min/max and on conversions out of range. xbref notes a run that met one of
    those (a Q line); when the references then differ, the vector is judged against xbref alone and counted as
    such. A float difference on a run that met none of them is still a reference disagreement.
  - x87: Ghidra's model ignores the control word (measured), so a function that uses x87 is judged against xbref
    alone, and counted; xbref's x87 arithmetic is checked by a second oracle (xbref/x87_check.py).
  - FAIL: the C differs from the references on a vector they agree on. PASS: no difference on any counted vector.
  - No counted vector: "could not test". Never PASS.
"""
import collections
import json
import pathlib
import re

ALL_FLAGS, AF = 0xCD5, 0x10
REG = ("eax", "ecx", "edx", "ebx", "esp", "ebp", "esi", "edi")
XDK = {"d3d8ltcg", "d3dx8", "dsound", "xapilib", "xactengltcg", "LIBC", "xgraphicsltcg", "xboxkrnl", "d3d8", "xgraphics"}


def parse(path):
    """{addr: {"v": {index: vector}, "cov": (hit, total) or None}} of an expected, ref or got file."""
    with open(path, encoding="ascii") as fh:
        return parse_lines(fh)


def parse_text(text):
    """parse() of a record held as text."""
    return parse_lines(text.splitlines())


def parse_lines(lines):
    fns, cur, vec = {}, None, None
    for ln in lines:
        t = ln.split()
        if not t:
            continue
        if t[0] == "F":
            cur = fns.setdefault(t[1], dict(v={}, cov=None))
        elif t[0] == "V":
            if t[2] == "OK":
                vec = dict(ok=True, regs=t[3:11], flags=int(t[11], 16), undef=int(t[12], 16) if len(t) > 12 else 0,
                           calls=[], w={}, x=None)
            else:
                vec = dict(ok=False, why=" ".join(t[3:]))
            cur["v"][int(t[1])] = vec
        elif t[0] == "C":
            vec["calls"].append(t[1:])
        elif t[0] == "W":
            a = int(t[1], 16)
            for i, b in enumerate(bytes.fromhex(t[2])):
                vec["w"][a + i] = b
        elif t[0] == "X":
            vec["x"] = t[1:]
        elif t[0] == "Y":
            vec["y"] = t[1:]
        elif t[0] == "Q":
            vec["q"] = t[1:]
        elif t[0] == "N":
            cur["cov"] = (int(t[1]), int(t[2]))
    return fns


def diff(e, g, blind=0):
    """First difference between a reference vector e and another record g of it, or None."""
    if not g["ok"]:
        return "faults: " + g["why"]
    for name, x, y in zip(REG, e["regs"], g["regs"]):
        if x != y:
            return "%s %s, reference %s" % (name, y, x)
    m = ALL_FLAGS & ~e["undef"] & ~blind
    if (e["flags"] ^ g["flags"]) & m:
        return "flags %03x, reference %03x (compared %03x)" % (g["flags"] & m, e["flags"] & m, m)
    if e["calls"] != g["calls"]:
        return "calls differ: %d, reference %d" % (len(g["calls"]), len(e["calls"]))
    if e["w"] != g["w"]:
        bad = sorted(a for a in set(e["w"]) | set(g["w"]) if e["w"].get(a) != g["w"].get(a))
        return "memory at %08x: %s, reference %s (%d bytes differ)" % (bad[0], g["w"].get(bad[0]), e["w"].get(bad[0]), len(bad))
    if e["x"] is not None and g["x"] is not None and e["x"] != g["x"]:
        k = next(i for i, (x, y) in enumerate(zip(e["x"], g["x"])) if x != y)
        return ("xmm%d lane %d %s, reference %s" % (k // 4, k % 4, g["x"][k], e["x"][k]) if k < 32 else
                "mxcsr %s, reference %s" % (g["x"][k], e["x"][k]))
    ey, gy = e.get("y"), g.get("y")
    if ey and gy:  # control word, status word (less the condition bits the manual leaves undefined), empty bits, registers
        m = 0xFFFF & ~(int(ey[11], 16) if len(ey) > 11 else 0)
        if (int(ey[1], 16) ^ int(gy[1], 16)) & m:
            return "x87 status word %s, reference %s (compared %04x)" % (gy[1], ey[1], m)
        if ey[:1] + ey[2:11] != gy[:1] + gy[2:11]:
            k = next(i for i in (0, *range(2, 11)) if ey[i] != gy[i])
            return "x87 %s %s, reference %s" % ("control word" if k == 0 else "empty bits" if k == 2 else "register %d" % (k - 3), gy[k], ey[k])
    elif ey or gy:
        return "x87 state missing from one record"
    return None


def norm(why):
    return re.sub(r" at (unknown address )?(ram:)?[0-9a-f]{8}.*", "", why)


def judge(E, R, G, notes):
    """(status, text) of one function from its three records ({index: vector})."""
    v = judge_vectors(E, R, G, notes)
    if v["fails"]:
        return "FAIL", v["fails"][min(v["fails"])]
    if v["refdis"]:
        return "REFDIS", "%d vectors; %s" % (len(v["refdis"]), v["refdis"][0])
    if not v["counted"]:
        return "UNTESTED", "no valid vector: " + (v["bad"].most_common(1)[0][0] if v["bad"] else "no vectors")
    return "PASS", "%d vectors" % len(v["counted"])


def judge_vectors(E, R, G, notes, ids=None):
    """Every vector of ids (default all of E) by the rules above: {"counted": [index] (both references valid and
    agreeing, or xbref alone where Ghidra is measured not to model the processor), "fails": {index: text} (the C
    differs on a counted vector; G None: not asked), "refdis": [text] (the references disagree: a judge fault),
    "bad": Counter of why a vector is invalid}."""
    counted, fails, refdis = [], {}, []
    bad = collections.Counter()
    for i in sorted(E if ids is None else (i for i in ids if i in E)):
        e, r = E[i], R.get(i)
        if r is None:
            refdis.append("vector %d: no record from xbref" % i)
            continue
        if not e["ok"] and r["ok"] and (e["why"].startswith("not modelled") or "Unimplemented CALLOTHER" in e["why"]):
            notes["vectors judged by xbref alone: Ghidra " + norm(e["why"])] += 1
            e = r
        if not e["ok"] or not r["ok"]:
            why = norm(e["why"]) if not e["ok"] else "xbref: " + norm(r["why"])
            bad[why] += 1
            if e["ok"] != r["ok"]:
                notes["valid in one reference only: " + ("Ghidra BAD (%s)" % norm(e["why"]) if r["ok"] else
                                                         "xbref BAD (%s)" % norm(r["why"]))] += 1
            continue
        d = diff(e, r, AF)
        if d is None and r["undef"] & ~e["undef"]:
            d = "xbref leaves a flag undefined that the answer key's table defines: xbref %03x, Ghidra %03x" % (r["undef"], e["undef"])
        elif d is None and e["undef"] != r["undef"]:  # the job's static table cannot know a CL count of one defines OF
            notes["vectors where the answer key's undefined-flag mask is wider than xbref's: that flag is compared against xbref only"] += 1
        g = G.get(i) if G is not None else None
        if d and r.get("q"):  # measured: Ghidra's float model is not the processor's here (docs/XBOX_X86_TARGET.md)
            notes["vectors judged by xbref alone: Ghidra differs and the run met " + "+".join(r["q"])] += 1
            e, d = r, None
        if d:
            agree = "neither" if g is None or not g["ok"] else "/".join(
                n for n, x, b in (("Ghidra", e, AF), ("xbref", r, 0)) if diff(x, g, b) is None) or "neither"
            refdis.append("vector %d: xbref against Ghidra: %s; the C agrees with %s" % (i, d, agree))
            continue
        counted.append(i)
        if G is not None:
            d = "no result from the C" if g is None else diff(r, g, 0) or diff(e, g, AF)
            if d:
                fails[i] = "vector %d: C %s" % (i, d)
    return dict(counted=counted, fails=fails, refdis=refdis, bad=bad)


def verdicts(out, expected=None, ref=None, got=None, only=None, write=True):
    """({addr: (status, text)}, notes). Without an expected file the own reference stands alone, and says so."""
    out = pathlib.Path(out)
    tj = json.loads((out / "translate.json").read_text(encoding="utf-8"))
    res = parse(got or out / "got.txt")
    own = parse(ref or out / "ref.txt")
    exp_path = pathlib.Path(expected or out / "expected.txt")
    exp = parse(exp_path) if exp_path.exists() else None
    bp = pathlib.Path(got).parent / "build_errors.json" if got else out / "build_errors.json"
    errors = json.loads(bp.read_text(encoding="utf-8")) if bp.exists() else {}
    v, notes = {}, collections.Counter()
    if exp is None:
        notes["NO GHIDRA RECORD: xbref alone is the reference in this comparison"] += 1
    for addr, rec in tj["functions"].items():
        if not rec["translated"] or (only is not None and addr not in only):
            continue
        if addr in errors:
            v[addr] = ("FAIL", "build: " + errors[addr])
        elif not rec.get("in_job"):
            v[addr] = ("UNTESTED", "not in this job (sample)")
        elif addr not in own or (exp is not None and addr not in exp and not rec.get("x87")):
            v[addr] = ("UNTESTED", "no reference record")
        else:
            e = own[addr] if exp is None or rec.get("x87") else exp[addr]
            if exp is not None and rec.get("x87"):
                notes["functions judged by xbref alone: x87 (Ghidra's model ignores the control word)"] += 1
            st, text = judge(e["v"], own[addr]["v"], res.get(addr, dict(v={}))["v"], notes)
            cov = e["cov"] or (0, 0)
            v[addr] = (st, text + (", %d of %d instructions run" % cov if st == "PASS" else ""))
    if write:
        (out / "verdicts.json").write_text(json.dumps(v, indent=0), encoding="utf-8")
    return tj, v, notes


def origin(rec):
    return "game" if not rec["lib"] else "XDK" if rec["lib"] in XDK else "middleware"


def summary(tj, v, notes):
    fn = tj["functions"]
    c = collections.Counter(x[0] for x in v.values())
    print("functions %d  translated %d  judged %d  PASS %d  FAIL %d  REFDIS %d  could not test %d" % (
        len(fn), tj["summary"]["translated"], c["PASS"] + c["FAIL"] + c["REFDIS"], c["PASS"], c["FAIL"], c["REFDIS"],
        c["UNTESTED"]))
    for o in ("game", "middleware", "XDK"):
        a = [k for k in fn if origin(fn[k]) == o]
        cc = collections.Counter(v[k][0] for k in a if k in v)
        print("  %-10s %5d functions, translated %5d, PASS %5d, FAIL %d, REFDIS %d, could not test %d" % (
            o, len(a), sum(1 for k in a if fn[k]["translated"]), cc["PASS"], cc["FAIL"], cc["REFDIS"], cc["UNTESTED"]))
    for kind in ("UNTESTED", "FAIL", "REFDIS"):
        why = collections.Counter(re.sub(r"vector \d+: |\d+ vectors; ", "", re.sub(r"[0-9a-f]{8}|\b[0-9a-f]{2,3}\b|\d+", "N", x[1]))[:90]
                                  for x in v.values() if x[0] == kind)
        for k, n in why.most_common(10):
            print("  %-8s %5d  %s" % (kind, n, k))
    full = sum(1 for x in v.values() if x[0] == "PASS" and re.search(r"(\d+) of \1 ", x[1]))
    thin = sum(1 for x in v.values() if x[0] == "PASS" and int(x[1].split()[0]) < 3)
    print("PASS with every instruction run: %d; PASS on fewer than 3 vectors: %d" % (full, thin))
    for k, n in notes.most_common(12):
        print("  note %6d  %s" % (n, k))
    for kind in ("FAIL", "REFDIS"):
        rows = sorted((a, x) for a, x in v.items() if x[0] == kind)
        for a, x in rows[:40]:
            print("  %s %s %s [%s]: %s" % (kind, a, fn[a]["name"][:36], origin(fn[a]), x[1][:230]))
        if len(rows) > 40:
            print("  ... %d more %s in verdicts.json" % (len(rows) - 40, kind))
    return c
