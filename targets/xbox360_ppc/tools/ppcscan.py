"""Offline instruction scan of a loaded Xbox 360 image (xex.py): the catalog inputs, without Ghidra.

Decoding is DecompPipeline's own, by primary and extended opcode (IBM PowerPC Architecture Book I-III; Xenon's
VMX128 opcodes 4, 5 and 6), and only as far as the catalog needs: what class each instruction is in, and where
branches go. It gives
- the function entries (census.py: the rules and their guards): every `.pdata` function, every `bl` target and
  data pointer outside them, every address the code builds with lis + addi/ori that looks like a function start
  ("codeptr"), and the unreferenced code between them ("sweep"); an exception-handling funclet is an entry of kind
  "funclet" with its parent, not a function; an added entry runs to the next known entry or the end of its section;
- the register save/restore helpers the compiler calls from prologues and epilogues (`__savegprlr_N`,
  `__restgprlr_N`, `__savefpr_N`, `__restfpr_N`, `__savevmx_N`, `__restvmx_N`), found by their encodings;
- per function: instruction counts by class, direct callees, tail branches, indirect calls, jump tables, and the
  phase 1 refusal (DESIGN.md "Phase 1"): VMX/VMX128, FPSCR writes, estimates, atomics, cache and system
  instructions are refused before any Ghidra time is spent on them.

Ghidra's PowerPC languages decode no VMX128 at all, and some VMX128 words in opcode 4 decode there as other AltiVec
instructions; this scan, not Ghidra's mnemonics, decides which functions use vectors.
"""
import array
import pathlib
import struct
import sys

HERE = pathlib.Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import census  # noqa: E402
import census_starts  # noqa: E402

# Extended opcodes (bits 21-30) of primary opcode 31 by class.
VMX31 = {6, 7, 38, 39, 71, 103, 135, 167, 199, 231, 359, 487, 519, 551, 647, 679, 775, 807, 903, 935,
         342, 374, 822}                                      # vector loads/stores, lvsl/lvsr, data stream touch
FLOAD31 = {535, 567, 599, 631}                               # lfsx lfsux lfdx lfdux
FSTORE31 = {663, 695, 727, 759, 983}                         # stfsx stfsux stfdx stfdux stfiwx
ATOMIC31 = {20, 84, 150, 214}                                # lwarx ldarx stwcx. stdcx.
CACHE31 = {1014, 86, 54, 470, 982}                           # dcbz/dcbz128 dcbf dcbst dcbi icbi
HINT31 = {278, 246}                                          # dcbt dcbtst (no effect on memory)
BARRIER31 = {598, 854}                                       # sync/lwsync eieio
SYS31 = {83, 146, 178, 371, 306, 566, 402, 434, 498, 915, 851}  # msr, mftb, tlb, slb
TRAP31 = {4, 68}                                             # tw td
FPMODE63 = {38, 70, 134, 583, 711, 64}                       # mtfsb1 mtfsb0 mtfsfi mffs mtfsf mcrfs
FCONV63 = {14, 15, 814, 815, 846}                            # fctiw fctiwz fctid fctidz fcfid
SPR_PLAIN = {1, 8, 9}                                        # XER LR CTR
SPR_VRSAVE = 256

CLASSES = ("vmx", "fpu", "fma", "estimate", "fconv", "fp_mode", "atomic", "cache", "barrier", "sys", "trap",
           "ld64", "r13")

# Refusals by instruction class, in the order they are reported (DESIGN.md). Vector words ("vmx") are not refused by
# class any more: the oracle runs them in TcVmx and refuses the ones it cannot (vector estimates, Direct3D formats).
REFUSE = (("fp_mode", "unsupported: FPSCR"), ("estimate", "unsupported: estimate"),
          ("atomic", "unsupported: atomic"), ("cache", "unsupported: cache"), ("sys", "unsupported: system"))


def classify(w):
    """The classes of one instruction word (a tuple of CLASSES names, usually empty)."""
    op = w >> 26
    if op in (4, 5, 6):
        return ("vmx",)
    if op in (2, 3):
        return ("trap",)
    if op == 17:
        return ("sys",)
    if 48 <= op <= 55:
        return ("fpu",)
    if op == 58 or op == 62:
        return ("ld64",)
    if op == 59 or op == 63:
        xo5, xo10 = (w >> 1) & 0x1F, (w >> 1) & 0x3FF
        if op == 63 and xo10 in FPMODE63:
            return ("fpu", "fp_mode")
        if xo5 in (28, 29, 30, 31):
            return ("fpu", "fma")
        if (op == 59 and xo5 == 24) or (op == 63 and xo5 == 26):
            return ("fpu", "estimate")
        if op == 63 and xo10 in FCONV63:
            return ("fpu", "fconv")
        return ("fpu",)
    if op == 19:
        xo10 = (w >> 1) & 0x3FF
        return ("sys",) if xo10 in (18, 274) else ("barrier",) if xo10 == 150 else ()
    if op == 31:
        xo10 = (w >> 1) & 0x3FF
        if xo10 in VMX31:
            return ("vmx",)
        if xo10 in FLOAD31 or xo10 in FSTORE31:
            return ("fpu",)
        if xo10 in ATOMIC31:
            return ("atomic",)
        if xo10 in CACHE31:
            return ("cache",)
        if xo10 in BARRIER31:
            return ("barrier",)
        if xo10 in TRAP31:
            return ("trap",)
        if xo10 in (339, 467):  # mfspr / mtspr
            spr = ((w >> 16) & 31) | (((w >> 11) & 31) << 5)
            if spr in SPR_PLAIN:
                return ()
            return ("vmx",) if spr == SPR_VRSAVE else ("sys",)
        if xo10 in SYS31:
            return ("sys",)
    return ()


NAMES31 = {83: "mfmsr", 146: "mtmsr", 178: "mtmsrd", 371: "mftb", 306: "tlbie", 566: "tlbsync", 402: "slbmte", 434: "slbie",
           498: "slbia", 915: "slbmfee", 851: "slbmfev", 1014: "dcbz", 86: "dcbf", 54: "dcbst", 470: "dcbi", 982: "icbi",
           20: "lwarx", 84: "ldarx", 150: "stwcx.", 214: "stdcx."}
NAMES63 = {38: "mtfsb1", 70: "mtfsb0", 134: "mtfsfi", 583: "mffs", 711: "mtfsf", 64: "mcrfs"}


def mnemonic(w):
    """The mnemonic of a word in a refused class (REFUSE: FPSCR, estimate, atomic, cache, system), for grouping
    refusals by the instruction that caused them (tools/AutoOnboard/onboard_gaps.py); None for any other word. dcbz with RT 1 is
    the Xenon's 128-byte form, which Ghidra and the judge call dcbzl; mfspr of the time base is mftb."""
    op, xo10 = w >> 26, (w >> 1) & 0x3FF
    if op == 17:
        return "sc"
    if op == 19:
        return {18: "rfid", 274: "hrfid"}.get(xo10)
    if op in (59, 63):
        if op == 63 and xo10 in NAMES63:
            return NAMES63[xo10]
        return "fres" if op == 59 and (w >> 1) & 0x1F == 24 else "frsqrte" if op == 63 and (w >> 1) & 0x1F == 26 else None
    if op != 31:
        return None
    if xo10 == 1014:
        return "dcbzl" if (w >> 21) & 31 == 1 else "dcbz"
    if xo10 in (339, 467):
        spr = ((w >> 16) & 31) | (((w >> 11) & 31) << 5)
        if spr in SPR_PLAIN or spr == SPR_VRSAVE:
            return None
        return "mftb" if xo10 == 339 and spr in (268, 269) else f"{'mfspr' if xo10 == 339 else 'mtspr'} {spr}"
    return NAMES31.get(xo10)


VMX_REFUSE = ("vrefp", "vrsqrtefp", "vexptefp", "vlogefp", "vpkd3d", "vupkd3d")  # DESIGN.md: refused vector ops


def vector_name(w):
    """A vector word's mnemonic from the translator's decoder (translator/xenontranslate/decode.py), or None."""
    root = str(pathlib.Path(__file__).resolve().parents[1] / "translator")
    if root not in sys.path:
        sys.path.append(root)
    from xenontranslate import decode
    try:
        return decode.decode(w).op
    except Exception:  # a word the decoder does not take: no name
        return None


def refusing_ops(img, base, addr, size):
    """{mnemonic: count} of the words in the function at addr whose class decided its refusal (the first class of
    REFUSE it holds), read from the loaded image. With none of those, its vector ops that are refused (VMX_REFUSE:
    the estimates and the Direct3D pack/unpack), else {}."""
    import collections
    lo = addr - base
    words = struct.unpack_from(f">{size // 4}I", img, lo) if 0 <= lo and lo + size <= len(img) else ()
    by = {}
    for w in words:
        for c in classify(w):
            by.setdefault(c, collections.Counter())[mnemonic(w) or f"op {w >> 26}"] += 1
    first = next((c for c, _why in REFUSE if c in by), None)
    if first:
        return dict(by[first])
    vec = collections.Counter(n for n in (vector_name(w) for w in words if "vmx" in classify(w))
                              if n and n.startswith(VMX_REFUSE))
    return dict(vec)


def uses_r13(w):
    """A D-form load/store or addi whose base register is r13 (the processor control block: TLS, thread)."""
    op = w >> 26
    return ((w >> 16) & 31) == 13 and (32 <= op <= 55 or op in (14, 58, 62))


def branch_target(w, addr):
    """(target, link) of an I-form branch (b, bl, ba, bla), else None."""
    if w >> 26 != 18:
        return None
    li = w & 0x03FFFFFC
    if li & 0x02000000:
        li -= 0x04000000
    return ((0 if w & 2 else addr) + li) & 0xFFFFFFFF, bool(w & 1)


def is_bcctr(w):
    return w >> 26 == 19 and ((w >> 1) & 0x3FF) == 528


def is_blr(w):
    return w == 0x4E800020


# -- the image --------------------------------------------------------------------------------------------------

class Image:
    def __init__(self, img, desc):
        self.img, self.desc, self.base = img, desc, desc["load_address"]
        self.words = array.array("I", img[:len(img) - len(img) % 4])
        if sys.byteorder == "little":
            self.words.byteswap()
        loaded = [s for s in desc["sections"] if s.get("loaded", True)]
        self.code = [(s["start"], s["raw_end"]) for s in loaded if s["execute"]]
        self.data = [(s["start"], s["raw_end"]) for s in loaded if not s["execute"]]

    def word(self, a):
        return self.words[(a - self.base) >> 2]

    def in_code(self, a):
        return any(lo <= a < hi for lo, hi in self.code) and not a & 3

    def code_section(self, a):
        return next(((lo, hi) for lo, hi in self.code if lo <= a < hi), None)


# -- the census (census.py: entries, helpers, funclets; census_starts.py: the rules for starts in code) ------------

after_terminator = census_starts.after_terminator
code_built_starts = census_starts.code_built_starts   # gen_xbox --code-pointers applies it to the kit's bodies
eh_continuations = census.eh_continuations
find_helpers = census.find_helpers


def scan(img, desc, eh=None):
    """The catalog inputs (see the module doc) as a dict. eh: the game's eh.json (eh_tables.load), for the catch
    continuations (census.eh_continuations); without it they are found from the image."""
    im = Image(img, desc)
    c = census.entries(im, img, desc, eh)
    thunks = {e["thunk"]: e for e in desc["imports"] if e["thunk"]}
    out = []
    for begin in sorted(c["funcs"]):
        f = c["funcs"][begin]
        feat = features(im, begin, f["size"], f["source"], c["helpers"], thunks)
        if f.get("kind") == "frame_helper":
            feat["kind"], feat["refuse"] = "frame_helper", "frame helper: runs inline in its callers"
        elif f.get("kind") == "funclet":   # run by the exception dispatcher in its parent's frame
            feat["kind"], feat["parent"], feat["funclet"] = "funclet", f"{f['parent']:08x}", f["why"]
        if f.get("funclets"):
            feat["funclets"], feat["extent"] = [f"{a:08x}" for a in f["funclets"]], f["extent"]
        out.append(feat)
    return {
        "image": {k: desc[k] for k in ("original_pe_name", "load_address", "image_size", "entry_point",
                                        "image_sha1")},
        "helpers": c["helpers"],
        "helper_ranges": [[n, lo, hi] for n, lo, hi in c["helper_ranges"]],
        "imports": desc["imports"],
        "functions": out,
        "mid_entries": c["mids"],
        "stats": stats(out, c["mids"]),
        "census_check": c["check"],
    }


def features(im, begin, size, source, helpers, thunks):
    helper_addrs = {v for v in (helpers or {}).values() if isinstance(v, int)}   # an old catalog holds *_ambiguous lists
    counts = dict.fromkeys(CLASSES, 0)
    callees, tails, imports, frame_helpers = [], [], [], []
    insns = indirect = tables = 0
    end = begin + size
    for a in range(begin, end, 4):
        w = im.word(a)
        insns += 1
        for c in classify(w):
            counts[c] += 1
        if uses_r13(w):
            counts["r13"] += 1
        bt = branch_target(w, a)
        if bt:
            t, link = bt
            if t in thunks:
                imports.append(t)
            elif t in helper_addrs:
                frame_helpers.append(t)
            elif link:
                callees.append(t)
            elif not begin <= t < end:
                tails.append(t)
        elif is_bcctr(w):
            if w & 1:
                indirect += 1
            else:
                tables += 1
    refuse = next((why for c, why in REFUSE if counts[c]), None)
    return {"addr": f"{begin:08x}", "size": size, "source": source, "kind": "function", "insns": insns,
            "counts": {k: v for k, v in counts.items() if v}, "callees": sorted({f"{t:08x}" for t in callees}),
            "tail_calls": sorted({f"{t:08x}" for t in tails}), "imports": sorted({f"{t:08x}" for t in imports}),
            "frame_helpers": len(frame_helpers), "indirect_calls": indirect, "jump_tables": tables,
            "refuse": refuse}


def stats(funcs, mids):
    by_source, refused = {}, {}
    for f in funcs:
        by_source[f["source"]] = by_source.get(f["source"], 0) + 1
        if f["refuse"]:
            refused[f["refuse"]] = refused.get(f["refuse"], 0) + 1
    ok = [f for f in funcs if not f["refuse"]]
    return {"functions": len(funcs), "funclets": sum(1 for f in funcs if f["kind"] == "funclet"),
            "by_source": by_source, "refused": refused, "phase1": len(ok),
            "phase1_insns": sum(f["insns"] for f in ok), "with_fma": sum(1 for f in ok if "fma" in f["counts"]),
            "mid_entries": len(mids)}
