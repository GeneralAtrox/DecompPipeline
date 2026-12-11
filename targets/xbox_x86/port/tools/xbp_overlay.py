"""The port's own workspace (OUT/ws): the title's xbx86 workspace with the port-form fixes the translator's judge form
does not need, recorded in OUT/ws/port_patches.json and switchable (gen_xbox_x86.py --no-patches). The source
workspace is never written; the run loads the XBE from the disc, so a patch changes only what is translated.

  noreturn-int3  an int3 straight after `call [slot]` of a kernel export that never returns (PsTerminateSystemThread,
                 KeBugCheck, KeBugCheckEx, HalReturnToFirmware) cannot run: the compiler's padding after a no-return
                 call. It becomes `ret`, so the function translates (XapiThreadStartup in every XAPI title).
  lib-start      a function start libmatch found that the catalogue lacks (a callback set by an instruction).
  after-table    the code right after a function's jump table (past nop or int3 padding) that no walked body holds:
                 a function the catalogue missed because it took the table for one.
  call-target    the target of a direct call in a walked body that no catalogue start has: a function the catalogue
                 missed although translated code calls it by address.
  code-imm       a code address a walked body pushes or moves as a 32-bit immediate (a callback handed to a routine)
                 that lies outside the body of the start before it, straight after a ret or padding: a function only reached
                 through that pointer.
  data-entry     a code address held in an aligned word of a data section (an init table, a vtable, a callback) that no
                 catalogue start has becomes a function start, so an indirect call to it finds a body.

Nearest existing: targets/gamecube_ppc/port/tools/gen_gc.py's overlay (OUT/ws with switch cases and pointer bodies
added to the GameCube workspace's state); the Xbox one patches unreachable bytes of image.bin instead.
"""
import hashlib
import json
import pathlib
import shutil
import struct

NORETURN = {49: "HalReturnToFirmware", 95: "KeBugCheck", 96: "KeBugCheckEx", 258: "PsTerminateSystemThread"}
FILES = ("image.json", "project.json")


def _section(info, a):
    for s in info["sections"]:
        if s["va"] <= a < s["va"] + s["vsize"]:
            return s
    return None


def _data_entries(ws_dir, img, info):
    """Code addresses held in aligned words of the data sections that start an instruction of the walked body they
    fall in, or fall in no instruction of it."""
    import bisect
    from xbx86 import func, workspace
    ws = workspace.Workspace(ws_dir)
    # XBE section flags mark nearly every section executable: code sections are the ones the catalogue starts in
    code = [s for s in info["sections"] if any(s["va"] <= a < s["va"] + s["vsize"] for a in ws.starts)]
    base, found, walks = info["base"], set(), {}
    for s in info["sections"]:
        if s in code:
            continue
        lo, hi = s["va"] - base, s["va"] - base + min(s["vsize"], s["rawsize"])
        for off in range(lo + (-lo & 3), hi - 3, 4):
            v = struct.unpack_from("<I", img, off)[0]
            if v not in ws.functions and any(c["va"] <= v < c["va"] + min(c["vsize"], c["rawsize"]) for c in code):
                found.add(v)
    out = []
    for v in sorted(found):
        i = bisect.bisect_right(ws.starts, v) - 1
        if i < 0:
            continue
        f = ws.starts[i]
        if f not in walks:
            w = func.walk(ws, f)
            walks[f] = (set(w.insns) - w.labels, {a + k for a, i in w.insns.items() for k in range(1, i.size)} | w.labels)
        starts, inner = walks[f]  # a jump target of its container (a case label) is not an entry
        if v in starts or v not in inner:
            out.append(v)
    return out, found


def _after_tables(ws_dir, data_pointers):
    """The first instruction after each jump table of a walked body, past its padding, when no body holds it."""
    from xbx86 import func, workspace
    ws = workspace.Workspace(ws_dir)
    held, tails, immediates, remaps = set(), set(), set(), set()
    for a in ws.starts:
        try:
            w = func.walk(ws, a)
        except Exception:  # noqa: BLE001 - a start the walker cannot follow holds nothing
            continue
        held.update(w.insns)
        if not w.blockers:
            remaps.update(w.byte_tables.values())
        for ins in w.insns.values():
            if ins.mn in ("push", "mov"):
                immediates.update(o[1] for o in ins.ops if o[0] == "i" and o[2] == 32)
            if ins.table and ins.ops and ins.ops[0][0] == "m" and ins.ops[0][3] == 4 and ins.ops[0][1] is None:
                t, cases = ins.ops[0][4], set(ins.table)
                while cases and int.from_bytes(ws.buf[t - ws.base:t - ws.base + 4], "little") in cases:
                    t += 4
                while ws.buf[t - ws.base] in (0x90, 0xCC):
                    t += 1
                if cases and t != ins.ops[0][4]:
                    tails.add(t)
    starts = set(ws.starts)
    # A catalogue start inside the remap can walk its data as code and claim the
    # next callback. Require an explicit pointer and a frame prologue or a
    # short argument-adjusting thunk that tail calls a catalogue function.
    def callback(lo, end):
        if ws.buf[end - ws.base:end - ws.base + 3] in (b"\x55\x8b\xec", b"\x55\x89\xe5"):
            return end in data_pointers or any(lo <= start < end for start in starts)
        w = func.walk(ws, end)
        insns = [p.mn for _, p in sorted(w.insns.items())]
        return (not w.blockers and w.tails and not w.falls and 1 <= len(insns) <= 4
                and insns[-1] == "jmp" and all(m in ("mov", "lea") for m in insns[:-1]))

    callbacks = {
        end for lo, end in remaps
        if (end in immediates or end in data_pointers) and callback(lo, end)
    }
    remap_starts = {lo for lo, _end in remaps}
    return sorted(((tails - held - remap_starts) | callbacks) - starts)


def _call_targets(ws_dir, info, have):
    """Starts the walked bodies point at that no start in `have` (the catalogue and the other passes' starts) is, in a
    section the catalogue starts in: direct call targets ("call-target"), and code addresses pushed or moved as
    immediates that start a new body or address a shared return instruction ("code-imm"); repeated over the new ones."""
    import bisect
    from xbx86 import func, workspace
    ws = workspace.Workspace(ws_dir)
    code = [s for s in info["sections"] if any(s["va"] <= a < s["va"] + s["vsize"] for a in ws.starts)]
    in_code = lambda t: isinstance(t, int) and any(s["va"] <= t < s["va"] + min(s["vsize"], s["rawsize"]) for s in code)
    walks = {}
    def after_end(v, previous):
        at = v - ws.base
        if ws.buf[at - 1] in (0xC3, 0xCC, 0x90) or ws.buf[at - 3] == 0xC2:
            return True
        if at < 5 or ws.buf[at - 5] != 0xE9:
            return False
        # A terminal jump back into the preceding code can end a function too.
        destination = v + int.from_bytes(ws.buf[at - 4:at], "little", signed=True)
        candidate = body(v)[0]
        return previous <= destination < v - 5 and candidate is not None and not candidate.blockers

    def body(a):
        if a not in walks:
            try:
                w = func.walk(ws, a)
                walks[a] = (w, {x + k for x, i in w.insns.items() for k in range(i.size)})
            except Exception:  # noqa: BLE001 - a start the walker cannot follow holds and calls nothing
                walks[a] = (None, set())
        return walks[a]

    known, todo, out = set(have), sorted(have), []
    while todo:
        calls, imms = set(), set()
        for a in todo:
            w = body(a)[0]
            if w is None:
                continue
            calls.update(t for t in w.calls if in_code(t) and t not in known)
            for ins in w.insns.values():
                if ins.mn in ("push", "mov"):
                    imms.update(o[1] for o in ins.ops if o[0] == "i" and o[2] == 32 and in_code(o[1]) and o[1] not in known)
        new = [(t, "call-target") for t in sorted(calls)]
        starts = sorted(known)
        for v in sorted(imms - calls):
            i = bisect.bisect_right(starts, v) - 1
            if i < 0:
                continue
            owner, occupied = body(starts[i])
            # The linker may fold an empty callback into another function's final RET.
            shared_ret = owner and v in owner.insns and owner.insns[v].mn == "ret" and v not in owner.labels
            # A padded catalogue start can claim the real callback immediately following it.
            prefix = ws.buf[starts[i] - ws.base:v - ws.base]
            padding_entry = owner and v in owner.insns and prefix and not prefix.strip(b"\x90\xcc")
            if shared_ret or padding_entry or (v not in occupied and after_end(v, starts[i])):
                new.append((v, "code-imm"))
        known.update(t for t, _k in new)
        out += new
        todo = [t for t, _k in new]
    return out


def _lib_starts(tsv, info, have):
    """Function starts libmatch found (lib/xdk_functions.tsv) that the catalogue lacks: a library function reached only
    through a pointer in code (a callback stored by an instruction) or after a function that never returns."""
    if not tsv.exists():
        return []
    out = []
    for line in tsv.read_text(encoding="utf-8").splitlines()[1:]:
        f = line.split("	")
        a = int(f[0], 16) if f and f[0] else 0
        if a and a not in have and _section(info, a) is not None:
            out.append(a)
    return out


def overlay(src, dst, patches=True):
    """dst ready to translate from (src copied where newer); returns (dst, digest of the patches applied)."""
    src, dst = pathlib.Path(src), pathlib.Path(dst)
    dst.mkdir(parents=True, exist_ok=True)
    for rel in FILES:
        s, d = src / rel, dst / rel
        if not d.exists() or d.stat().st_mtime < s.stat().st_mtime:
            shutil.copy2(s, d)
    # Port-only workspaces have no judge catalogue to carry over.
    if (src / "state").is_dir() and not (dst / "state").exists():
        shutil.copytree(src / "state", dst / "state")
    info = json.loads((src / "image.json").read_text(encoding="utf-8"))
    img = bytearray((src / "image.bin").read_bytes())
    base, done = info["base"], []
    if patches:
        slots = {info["thunk"]["addr"] + 4 * k: NORETURN[o] for k, o in enumerate(info["thunk"]["ordinals"]) if o in NORETURN}
        code = [(s["va"] - base, s["va"] - base + min(s["vsize"], s["rawsize"])) for s in info["sections"] if s["flags"] & 4]
        for lo, hi in code:
            at = img.find(b"\xff\x15", lo, hi)
            while 0 <= at < hi - 6:
                slot = struct.unpack_from("<I", img, at + 2)[0]
                if slot in slots and img[at + 6] == 0xCC:
                    img[at + 6] = 0xC3
                    done.append({"addr": f"{base + at + 6:08x}", "kind": "noreturn-int3", "after": slots[slot]})
                at = img.find(b"\xff\x15", at + 1, hi)
    old = dst / "image.bin"
    if not old.exists() or old.read_bytes() != img:
        old.write_bytes(bytes(img))
    cat_text = (src / "catalog_inputs.json").read_text(encoding="utf-8")
    cdst = dst / "catalog_inputs.json"
    if patches:
        cat = json.loads(cat_text)
        cdst.write_text(cat_text, encoding="utf-8")  # the entries are found against the source catalogue, not the last run's
        data_entries, data_pointers = _data_entries(dst, img, info)
        for a in data_entries:
            cat["functions"].append({"addr": f"{a:08x}", "names": [f"sub_{a:08x}"], "lib": None, "obj": "", "static": False,
                                     "section": _section(info, a)["name"], "source": "data-entry"})
            done.append({"addr": f"{a:08x}", "kind": "data-entry"})
        have = {int(f["addr"], 16) for f in cat["functions"]}
        for a in _after_tables(src, data_pointers):
            if a not in have:
                cat["functions"].append({"addr": f"{a:08x}", "names": [f"sub_{a:08x}"], "lib": None, "obj": "",
                                         "static": False, "section": _section(info, a)["name"], "source": "after-table"})
                done.append({"addr": f"{a:08x}", "kind": "after-table"})
        have = {int(f["addr"], 16) for f in cat["functions"]}
        for a in _lib_starts(src.parent / "lib" / "xdk_functions.tsv", info, have):
            cat["functions"].append({"addr": f"{a:08x}", "names": [f"sub_{a:08x}"], "lib": None, "obj": "", "static": False,
                                     "section": _section(info, a)["name"], "source": "lib-start"})
            done.append({"addr": f"{a:08x}", "kind": "lib-start"})
        for a, kind in _call_targets(src, info, {int(f["addr"], 16) for f in cat["functions"]}):
            cat["functions"].append({"addr": f"{a:08x}", "names": [f"sub_{a:08x}"], "lib": None, "obj": "", "static": False,
                                     "section": _section(info, a)["name"], "source": kind})
            done.append({"addr": f"{a:08x}", "kind": kind})
        cat["functions"].sort(key=lambda f: int(f["addr"], 16))
        cat_text = json.dumps(cat, separators=(",", ":"))
    if not cdst.exists() or cdst.read_text(encoding="utf-8") != cat_text:
        cdst.write_text(cat_text, encoding="utf-8")
    text = json.dumps(done, indent=1)
    (dst / "port_patches.json").write_text(text, encoding="utf-8")
    return dst, hashlib.sha1(text.encode()).hexdigest()[:8]
