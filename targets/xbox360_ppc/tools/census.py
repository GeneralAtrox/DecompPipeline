"""The Xbox 360 function-start census: which addresses of a loaded image (xex.py) are functions, and how long each
is. ppcscan.scan calls entries() and adds the per-function features. The rules, in the order they apply:

1. helpers (helper_runs): a register save/restore helper run (`__savegprlr_14..31`, `__restgprlr`, `__savefpr`,
   `__restfpr`, `__savevmx`, `__restvmx`, the VMX128 pairs) is the family's whole word sequence, one entry per
   register in order, then at most HELPER_TAIL words to its blr. Every copy is kept (a second copy's entries are
   named <family>_<N>_copy2); every entry of every run is a known entry and never a function. A function that saves
   all eighteen registers itself holds the family's first word and nothing else of the run: counted, not kept.
2. .pdata: every record is an entry with the record's length.
3. funclets: a .pdata entry is a funclet, not a function, when its parent's exception tables name its address: a
   handler of the parent's scope table (__C_specific_handler: a __finally block or an __except filter) or an unwind
   action or catch handler of the FuncInfo the parent's handler data points at (magic 0x1993052x). A function that
   merely follows another is named by no table. Its row keeps its bytes (the runtime calls it at a throw) with kind
   "funclet" and its parent; the parent's "extent" runs over the funclets that follow it (a catch funclet after its
   two handler words).
4. bl targets and data words that point at code no entry covers ("bl", "pointer"), as before.
5. code-built addresses (census_starts.code_refs, "codeptr"): kept when not inside a .pdata function, helper run or
   import thunk, not a catch continuation, right after a flow end (blr, bctr, b, padding, or the end of a .pdata
   function), built from outside the entry that holds it or ends at it after a bctr (a case label), and start_like
   (census_starts) up to the next entry.
6. the sweep (census_starts.sweep, "sweep"): unreferenced code between entries.
An import thunk (16 bytes: two record words the loader fills, mtctr, bctr) is never an entry.
check: counts any game's census reports (catalog_inputs.json "census_check"); a start this module added that is off
an instruction boundary or inside a thunk or helper run is a fault of the rules and raises CensusFault.

Nearest existing: ppcscan.py - scan() built the entries inline with find_helpers; it is over the file size limit and
could not take the funclet, code-built and sweep rules, so the census moved here and scan() calls it.
"""
import array
import bisect
import collections
import pathlib
import sys

import census_starts

HERE = pathlib.Path(__file__).resolve().parent
HELPER_TAIL = 4


class CensusFault(ValueError):
    pass


def helper_families():
    """{family: (first register, [[the words of one entry]])}."""
    def d(op, rt, ra, disp):
        return (op << 26) | (rt << 21) | (ra << 16) | (disp & 0xFFFF)

    def vmx(first, last, top, stem, wide):
        return [[d(14, 11, 0, top + 16 * (n - first)), stem | ((n & 31) << 21) | (((n >> 5) & 3) << 2 if wide else 0)]
                for n in range(first, last + 1)]
    out = {}
    for name, op in (("savegprlr", 62), ("restgprlr", 58)):                  # std / ld rN,-0x98+8k(r1)
        out[name] = (14, [[d(op, n, 1, -0x98 + 8 * (n - 14))] for n in range(14, 32)])
    for name, op in (("savefpr", 54), ("restfpr", 50)):                      # stfd / lfd fN,-0x90+8k(r12)
        out[name] = (14, [[d(op, n, 12, -0x90 + 8 * (n - 14))] for n in range(14, 32)])
    out["savevmx"] = (14, vmx(14, 31, -0x120, 0x7C0B61CE, False))            # li r11,d; stvx vN,r11,r12
    out["restvmx"] = (14, vmx(14, 31, -0x120, 0x7C0B60CE, False))            # li r11,d; lvx vN,r11,r12
    out["savevmx128"] = (64, vmx(64, 127, -0x400, 0x100B61C3, True))         # li r11,d; stvx128 vN,r11,r12
    out["restvmx128"] = (64, vmx(64, 127, -0x400, 0x100B60C3, True))         # li r11,d; lvx128 vN,r11,r12
    return out


def helper_runs(im):
    """({name_N: address}, [(family, start, end)], first-word matches that are no run) of the save/restore helpers
    (module doc, rule 1)."""
    found, ranges, refused, w = {}, [], 0, im.words
    for name, (first, entries_) in helper_families().items():
        flat = array.array("I", [x for e in entries_ for x in e])
        step, copies = 4 * len(entries_[0]), 0
        for lo, hi in im.code:
            i, end = (lo - im.base) >> 2, (hi - im.base) >> 2
            while True:
                try:
                    i = w.index(flat[0], i, end)
                except ValueError:
                    break
                tail = i + len(flat)
                stop = next((k for k in range(tail, min(tail + HELPER_TAIL, end)) if w[k] == 0x4E800020), None)
                if w[i:tail] != flat or stop is None:
                    refused += 1
                    i += 1
                    continue
                copies += 1
                start = im.base + 4 * i
                for k in range(len(entries_)):
                    found[f"{name}_{first + k}" + (f"_copy{copies}" if copies > 1 else "")] = start + step * k
                ranges.append((name, start, im.base + 4 * stop + 4))
                i = stop + 1
    return found, sorted(ranges, key=lambda r: r[1]), refused


def find_helpers(im):
    found, ranges, _ = helper_runs(im)
    return found, ranges


def _eh_tables():
    for p in (HERE.parent / "port" / "tools", HERE.parent / "translator"):
        if str(p) not in sys.path:
            sys.path.append(str(p))
    import eh_tables
    return eh_tables


def eh_continuations(img, desc, eh=None):
    """The image's catch continuations, read by the port kit's eh_tables (port/tools): eh is port/games/<game>/eh.json
    ({"frame_handler", "throw"}, eh_tables.load); without it the frame handler is found by its FuncInfo magic
    (eh_tables.frame_handler) and no throw is known. An empty set when the image has no C++ exception tables."""
    eh_tables = _eh_tables()
    fh, throws = (eh["frame_handler"], eh.get("throw", ())) if eh else (eh_tables.frame_handler(img, desc), ())
    if fh is None:
        return set()
    return eh_tables.continuation_set(eh_tables.scan(img, desc, fh, throws))


def funclets(img, desc):
    """{funclet: (parent, why)} of the .pdata entries the exception tables name (module doc, rule 3). A catch funclet
    shares its parent's FuncInfo and so names its siblings too: a funclet is never a parent."""
    eh_tables = _eh_tables()
    im = eh_tables.Img(img, desc["load_address"])
    rows = eh_tables.pdata(im, desc)
    begins = {b for b, _e, _x in rows}
    seh = eh_tables.seh_handler(desc)
    out = {}
    for b, e, flag in rows:
        if not (flag and im.has(b - 8, 8)):
            continue
        data, named = im.w(b - 4), []
        if seh is not None and im.w(b - 8) == seh:
            named = [(h, "seh finally" if target == 0 else "seh filter")
                     for _lo, _hi, h, target in eh_tables.read_seh(im, b, e, begins)["scopes"]]
        elif im.has(data) and im.w(data) & 0x1FFFFFFF in eh_tables.MAGIC:
            g = eh_tables.read_group(im, data, [(b, e)])
            named = [(act, "eh unwind") for _to, act in g["unwind"]]
            named += [(h[3], "eh catch") for t in g["tries"] for h in t["handlers"]]
        for a, why in named:
            if a in begins and a != b:
                out.setdefault(a, (b, why))
    for a, (p, why) in list(out.items()):
        for _ in range(8):
            if p not in out:
                break
            p = out[p][0]
        out[a] = (p, why)
    return {a: v for a, v in out.items() if v[0] not in out}


def _merge(spans):
    out = []
    for lo, hi in sorted(spans):
        if out and lo <= out[-1][1]:
            out[-1][1] = max(out[-1][1], hi)
        else:
            out.append([lo, hi])
    return out


def _within(spans, lows, a):
    i = bisect.bisect_right(lows, a) - 1
    return i >= 0 and a < spans[i][1]


def entries(im, img, desc, eh=None):
    """{"funcs": {start: {size, source[, kind, parent, why, funclets, extent]}}, "helpers", "helper_ranges", "mids"
    (bl targets inside a function), "check"} for the loaded image (module doc)."""
    helpers, helper_ranges, helper_refused = helper_runs(im)
    thunks = sorted(e["thunk"] for e in desc["imports"] if e["thunk"])
    funcs = {b: {"size": n, "source": "pdata"} for b, n, _prolog in desc["pdata"]}
    soft = _merge([(lo, hi) for _, lo, hi in helper_ranges] + [(t, t + 16) for t in thunks])
    pd = _merge((b, b + f["size"]) for b, f in funcs.items())
    hard = _merge([tuple(s) for s in soft + pd])
    soft_lo, pd_lo, hard_lo = ([s[0] for s in x] for x in (soft, pd, hard))
    hard_ends = {hi for _lo, hi in hard}
    section_ends = {hi for _lo, hi in im.code}
    # rule 4: bl targets and data pointers that no .pdata function covers become entries.
    bl_targets, added = set(), {}
    for lo, hi in im.code:
        for a in range(lo, hi, 4):
            w = im.word(a)
            if w >> 26 == 18 and w & 1:
                li = w & 0x03FFFFFC
                t = ((0 if w & 2 else a) + (li - 0x04000000 if li & 0x02000000 else li)) & 0xFFFFFFFF
                if im.in_code(t):
                    bl_targets.add(t)
    for t in sorted(bl_targets):
        if not _within(hard, hard_lo, t):
            added[t] = "bl"
    ptrs = set()
    for lo, hi in im.data:
        for a in range(lo & ~3, hi - 3, 4):
            v = im.word(a)
            if im.in_code(v):
                ptrs.add(v)
    for t in sorted(ptrs):
        if t not in added and not _within(hard, hard_lo, t) and im.word(t) != 0:
            added[t] = "pointer"

    def bounds():
        return sorted(set(funcs) | set(added) | set(soft_lo) | set(thunks) | section_ends)

    def size_added():
        """An added entry runs to the next entry, helper, thunk or the end of its code section, and stops at its first
        zero word: an illegal instruction, so alignment padding, and what follows it is not the entry's code."""
        bs = bounds()
        for t, src in added.items():
            sec_hi = im.code_section(t)[1]
            i = bisect.bisect_right(bs, t)
            end = min(bs[i], sec_hi) if i < len(bs) else sec_hi
            a = t + 4
            while a < end and im.word(a) != 0:
                a += 4
            funcs[t] = {"size": a - t, "source": src}
    size_added()
    # rule 5: code-built addresses
    ends = {b: b + f["size"] for b, f in funcs.items()}
    order, bs = sorted(ends), bounds()
    conts = eh_continuations(img, desc, eh)
    known = set(funcs) | set(helpers.values()) | set(thunks)
    built = collections.Counter()
    code_refs = census_starts.code_refs(im)
    for t, refs in sorted(code_refs.items()):
        if t in known:
            continue
        i = bisect.bisect_right(order, t) - 1
        own = order[i] if i >= 0 and t < ends[order[i]] else None
        if _within(soft, soft_lo, t):
            why = "inside a helper run or an import thunk"
        elif t in conts:
            why = "a catch continuation"
        elif _within(pd, pd_lo, t):
            why = "inside a .pdata function (a label)"
        elif im.code_section(t - 4) is not None and t not in hard_ends \
                and not census_starts.after_terminator(im.word(t - 4)):
            why = "not after a flow end"
        elif own is not None and all(own <= r < ends[own] for r in refs):
            why = "built only by the entry that holds it (a label)"
        else:
            j = bisect.bisect_right(bs, t)
            why = census_starts.start_like(im, t, min(bs[j] if j < len(bs) else t + 4, im.code_section(t)[1]))[1]
        if why is None:
            added[t] = "codeptr"
        built[why or "added"] += 1
    size_added()
    # a code-built address right after a switch's bctr, built only by the added entry that ends there, is its case label
    order = sorted(funcs)
    for t in [t for t, src in added.items() if src == "codeptr" and im.word(t - 4) == 0x4E800420]:
        p = order[bisect.bisect_left(order, t) - 1]
        if p in added and p + funcs[p]["size"] == t and all(p <= r < t for r in code_refs[t]):
            del added[t], funcs[t]
            built["added"] -= 1
            built["a case label of the entry before it"] += 1
    size_added()
    # rule 6: the sweep of what nothing covers
    regions = []
    for lo, hi in im.code:
        at = lo
        for h_lo, h_hi in hard:
            if h_hi <= lo or h_lo >= hi:
                continue
            if h_lo > at:
                regions.append((at, h_lo))
            at = max(at, h_hi)
        if at < hi:
            regions.append((at, hi))
    swept, sweep_refused = census_starts.sweep(im, regions, sorted(added))
    for t in swept:
        added[t] = "sweep"
    size_added()
    # rules 1 and 3: what is an entry but not a function
    for b, f in funcs.items():
        if _within(soft, soft_lo, b):   # the helpers have .pdata entries, but they are part of their callers' frames
            f["kind"] = "frame_helper"
    fl = {a: v for a, v in funclets(img, desc).items() if a in funcs and v[0] in funcs}
    kids = {}
    for a, (parent, why) in sorted(fl.items()):
        funcs[a].update(kind="funclet", parent=parent, why=why)
        kids.setdefault(parent, []).append(a)
    for parent, ks in kids.items():
        end = parent + funcs[parent]["size"]
        for a in ks:
            if a - end in (0, 8):   # 8: a catch funclet's own handler and FuncInfo words lie before it
                end = a + funcs[a]["size"]
        funcs[parent].update(funclets=ks, extent=end - parent)
    mids = sorted(t for t in bl_targets if t not in funcs and _within(pd, pd_lo, t) and not _within(soft, soft_lo, t))
    return {"funcs": funcs, "helpers": helpers, "helper_ranges": helper_ranges, "mids": mids,
            "check": check(im, funcs, added, soft, soft_lo, helper_ranges, helper_refused, fl, built, sweep_refused)}


def check(im, funcs, added, soft, soft_lo, helper_ranges, helper_refused, fl, built, sweep_refused):
    """The census's own check (module doc): the counts, and CensusFault for a start this module added wrongly."""
    off = sorted(b for b in funcs if b & 3 or not im.in_code(b))
    bad = [b for b in off if b in added] + sorted(b for b in added if _within(soft, soft_lo, b))
    if bad:
        raise CensusFault("census added a start off an instruction boundary or inside a helper run or import thunk: "
                          + ", ".join(f"{b:08x}" for b in bad[:8]))
    inside, top = [], 0
    for b in sorted(funcs):
        if funcs[b].get("kind") == "frame_helper":
            continue
        if b < top:
            inside.append(b)
        top = max(top, b + funcs[b]["size"])
    by = collections.Counter(f["source"] for f in funcs.values())
    return {"entries": dict(by),
            "inside_another_entry": {"count": len(inside), "examples": [f"{b:08x}" for b in inside[:8]]},
            "off_instruction_boundary": {"count": len(off), "examples": [f"{b:08x}" for b in off[:8]]},
            "helper_runs": {"kept": len(helper_ranges), "first_word_only": helper_refused,
                            "copies": max(collections.Counter(n for n, _lo, _hi in helper_ranges).values(), default=0)},
            "funclets": dict(collections.Counter(why for _p, why in fl.values())),
            "code_built": {"candidates": sum(built.values()), "added": built.get("added", 0),
                           "rejected": {k: v for k, v in sorted(built.items()) if k != "added"}},
            "sweep": {"added": by.get("sweep", 0), "runs_refused": dict(sweep_refused)}}
