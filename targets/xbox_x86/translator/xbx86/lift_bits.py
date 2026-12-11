"""Bit scans and tests, double shifts, rotates through carry, exchanges and the system instructions to C
(decode_bits.py). Same contract as lift.lift: (C text, (kind, defined, undefined, read)); kind 1 is a count in CL,
which changes no flag when CL & 31 is 0; kind 6 sets AF from a value (popfd), as sahf does. A bsf or bsr of zero
leaves its destination as it was, as the processor does (the manuals call it undefined). The console instructions
(int3 hlt rdtsc cpuid in out) call the port's runtime (xb_rt.h); only port builds decode them."""
from .decode import MASK
from .decode_bits import PORT
from .lift import AF, ALL, CF, NONE, OF, PF, SF, SZP, ZF, Unsupported, ea, hx, mask, nb, rd, szp, wr


def _scan(ins):
    d, s = ins.ops
    f = "xb_bsf" if ins.mn == "bsf" else "xb_bsr"
    return ("{ u32 s = %s; zf = (u32)(s == 0u); if (s) { %s } }" % (rd(s), wr(d, "%s(s)" % f)),
            (0, ZF, CF | OF | SF | AF | PF, 0))


def _bt(ins):
    d, s = ins.ops
    bits, mn = nb(d), ins.mn
    upd = {"bts": "v | m", "btr": "v & ~m", "btc": "v ^ m"}.get(mn)
    fl = (0, CF, OF | SF | AF | PF, 0)
    if d[0] == "m" and s[0] == "r":  # the bit offset is signed and reaches past the addressed word
        if bits != 32:
            raise Unsupported(mn + " m16")
        c = ("{ u32 o = %s; u32 p = %s + (u32)(((s32)o >> 5) * 4); u32 v = rd32(p), m = 1u << (o & 31u); "
             "cf = (v >> (o & 31u)) & 1u; %s}" % (rd(s), ea(d), "wr32(p, %s); " % upd if upd else ""))
        return c, fl
    c = "{ u32 o = %s & %du; u32 v = %s, m = 1u << o; cf = (v >> o) & 1u; %s}" % (
        rd(s), bits - 1, rd(d), wr(d, mask(bits, upd)) + " " if upd else "")
    return c, fl


def _back(d):
    return wr(d, "a") if d[0] == "m" else ""


def _dshift(ins):
    d, s, cnt = ins.ops
    if nb(d) != 32:
        raise Unsupported(ins.mn + " 16-bit")
    var, back = cnt[0] == "r", _back(d)
    if not var and cnt[1] & 31 == 0:
        return ("{ u32 a = %s; %s }" % (rd(d), back) if back else ";"), NONE
    N = "n" if var else "%du" % (cnt[1] & 31)
    if ins.mn == "shld":
        core = "u32 r = (a << %s) | (b >> (32u - %s)); cf = (a >> (32u - %s)) & 1u; " % (N, N, N)
    else:
        core = "u32 r = (a >> %s) | (b << (32u - %s)); cf = (a >> (%s - 1u)) & 1u; " % (N, N, N)
    of1, tail = "of = ((r ^ a) >> 31) & 1u; ", szp(32) + " " + wr(d, "r")
    if var:
        c = "{ u32 n = ecx & 31u; u32 a = %s, b = %s; if (n) { %sif (n == 1u) { %s} %s }%s }" % (
            rd(d), rd(s), core, of1, tail, " else { %s }" % back if back else "")
        return c, (1, CF | SZP, OF | AF, 0)
    one = cnt[1] & 31 == 1
    c = "{ u32 a = %s, b = %s; %s%s%s }" % (rd(d), rd(s), core, of1 if one else "", tail)
    return c, (0, CF | SZP | (OF if one else 0), AF | (0 if one else OF), 0)


def _rc(ins):
    d, cnt = ins.ops
    bits, mn = nb(d), ins.mn
    w, top, var, back = bits + 1, bits - 1, cnt[0] == "r", _back(d)
    if not var and cnt[1] & 31 == 0:
        return ("{ u32 a = %s; %s }" % (rd(d), back) if back else ";"), NONE
    k = "k" if var else "%du" % ((cnt[1] & 31) % w)
    rot = ("(v << %s) | (v >> (%du - %s))" if mn == "rcl" else "(v >> %s) | (v << (%du - %s))") % (k, w, k)
    core = "u64 v = ((u64)cf << %d) | a; v = (%s) & 0x%xull; u32 r = (u32)v & %s; cf = (u32)(v >> %d) & 1u; " % (
        bits, rot, (1 << w) - 1, hx(MASK[bits]), bits)
    of1 = ("of = ((r >> %d) ^ cf) & 1u; " % top if mn == "rcl" else
           "of = ((r >> %d) ^ (r >> %d)) & 1u; " % (top, top - 1))
    if var:
        c = "{ u32 n = ecx & 31u; u32 a = %s; if (n) { u32 k = n %% %du; %sif (n == 1u) { %s} %s }%s }" % (
            rd(d), w, core, of1, wr(d, "r"), " else { %s }" % back if back else "")
        return c, (1, CF, OF, CF)
    one = cnt[1] & 31 == 1
    c = "{ u32 a = %s; %s%s%s }" % (rd(d), core, of1 if one else "", wr(d, "r"))
    return c, (0, CF | (OF if one else 0), 0 if one else OF, CF)


def _xchg_ops(ins):
    d, s = ins.ops
    bits = nb(d)
    sb = bits - 1
    if ins.mn == "xadd":
        c = ("{ u32 a = %s, b = %s; u32 r = %s; cf = (u32)(r < a); of = (((a ^ r) & (b ^ r)) >> %d) & 1u; "
             "af = ((a ^ b ^ r) >> 4) & 1u; %s %s %s }" % (rd(d), rd(s), mask(bits, "a + b"), sb, szp(bits), wr(s, "a"),
                                                         wr(d, "r")))
        return c, (0, ALL, 0, 0)
    acc = ("r", 0, bits)  # cmpxchg: the processor writes the destination either way
    c = ("{ u32 a = %s, b = %s; u32 r = %s; cf = (u32)(a < b); of = (((a ^ b) & (a ^ r)) >> %d) & 1u; "
         "af = ((a ^ b ^ r) >> 4) & 1u; %s if (zf) { %s } else { %s%s } }" % (
             rd(acc), rd(d), mask(bits, "a - b"), sb, szp(bits), wr(d, rd(s)),
             wr(d, "b") + " " if d[0] == "m" else "", wr(acc, "b")))
    return c, (0, ALL, 0, 0)


def _misc(ins):
    mn = ins.mn
    if mn == "xlatb":
        return wr(("r", 0, 8), "rd8(ebx + (eax & 0xffu))"), NONE
    if mn == "enter":
        return "{ esp -= 4u; wr32(esp, ebp); ebp = esp; esp -= %s; }" % hx(ins.ops[0][1]), NONE
    if mn == "pushfd":
        irq_flag = "(c->irq_disabled ? 0u : 0x200u)" if PORT else "0x200u"
        return ("{ u32 t = cf | 2u | (pf << 2) | (af << 4) | (zf << 6) | (sf << 7) | " + irq_flag + " | (df << 10) | (of << 11); "
                "esp -= 4u; wr32(esp, t); }"), (0, 0, 0, ALL)
    if mn == "popfd":
        irq_restore = "c->irq_disabled = !(t & 0x200u); " if PORT else ""
        return ("{ u32 t = rd32(esp); esp += 4u; cf = t & 1u; pf = (t >> 2) & 1u; af = (t >> 4) & 1u; "
                "zf = (t >> 6) & 1u; sf = (t >> 7) & 1u; df = (t >> 10) & 1u; of = (t >> 11) & 1u; "
                + irq_restore + "}"), (6, ALL, 0, 0)
    if mn in ("cli", "sti"):
        return f"c->irq_disabled = {int(mn == 'cli')}u;", NONE
    if mn == "salc":
        return wr(("r", 0, 8), "cf ? 0xffu : 0u"), (0, 0, 0, CF)
    if mn == "rdtsc":
        return "{ u64 t = xb_rdtsc(); eax = (u32)t; edx = (u32)(t >> 32); }", NONE
    if mn == "cpuid":
        return "{ u32 r[4]; xb_cpuid(eax, ecx, r); eax = r[0]; ebx = r[1]; ecx = r[2]; edx = r[3]; }", NONE
    if mn in ("int3", "hlt"):
        return "XB_SAVE(c); xb_trap(c, %s, %du); return;" % (hx(ins.addr), 3 if mn == "int3" else 0xF4), NONE
    port, bits = ins.ops
    if mn == "in":
        return wr(("r", 0, bits), "xb_port_in(%s, %du)" % (rd(port), bits)), NONE
    return "xb_port_out(%s, %du, %s);" % (rd(port), bits, rd(("r", 0, bits))), NONE


HANDLERS = {"bsf": _scan, "bsr": _scan, "bt": _bt, "bts": _bt, "btr": _bt, "btc": _bt, "shld": _dshift,
            "shrd": _dshift, "rcl": _rc, "rcr": _rc, "cmpxchg": _xchg_ops, "xadd": _xchg_ops,
            **{k: _misc for k in ("xlatb", "enter", "pushfd", "popfd", "salc", "rdtsc", "cpuid", "int3", "hlt", "in",
                                  "out", "cli", "sti")}}
