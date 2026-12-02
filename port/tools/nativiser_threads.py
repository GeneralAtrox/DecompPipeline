"""`nativiser.py report` on a run that samples every guest thread (a kit with no game-thread sections, such as the Xbox
360's): nativiser_report.py's waste classes and fixes, per thread, led by the critical path. Each sample is placed by what
its code is (perf_split.part_of) and charged as nativiser_report.scene charges it: a translated body by its C; a static
helper (an emulated vector instruction is its own class), code the linker kept one copy of for many functions, and the C
library under a helper (an FPU op's rounding) to the guest function running; the call path to the callers by counted
calls (XB_PROF_CALLS); other library and runtime time to the guest function on the stack. Summed ms is not frame
time: the critical path is the game thread (base/perf.h PERF_GAME), with the threads busy while it waited. Library time
is split by host caller and drawing by kit object and function (base/perf_where.c perf_callers); the hot set (80% of
translated time) is checked against the judge's verdicts. Nothing here names a game or a function: classes come from the C.
Nearest existing: nativiser_report.py scene() - the game thread only, placed by the kit's sections (Saturn, Dreamcast), at
the 400-line cap; perf_split.py - every thread by part, but no waste class, fix, caller charge or library caller split.
"""
import collections
import pathlib
import re

import nativiser_cols as ncol
import nativiser_report as nr
import perf_report as pr
import perf_split as ps
from perf_map import ADDR_IN_SYM, LIB, NATIVE, RAW, READABLE

_top = lambda c, n, k=12: [[name, v / n] for name, v in c.most_common(k)]  # noqa: E731
_line = lambda title, rows: [f"- {title}: " + (", ".join(f"{k} {v:.2f}" for k, v in rows) or "none")]  # noqa: E731
CONSOLES, CRITICAL = ("xbox360",), 0  # kits writing PowerPC C (scan_ppc); base/perf.h PERF_GAME, the thread running the tick
EMULATED_OP = re.compile(r"^xv_\w+$")  # a static helper the PowerPC translator writes for one VMX instruction (fn_parts)
OUTSIDE = {"system": "system", "graphics": "kit: graphics", "other": "kit: other code", "waiting": "pacing", "descheduled": "descheduled"}
CALLER_KINDS = (("translated", "translated game code"), ("graphics", "kit drawing code"), ("runtime", "memory and runtime helpers"),
                ("dispatch", "call dispatch"), ("system", "kernel and system-library calls"), ("core", "Core"),
                ("other", "other kit code"), ("none", "caller not found"), ("unrecorded", "callers not recorded"))

PPC_BODY = re.compile(r"^\w[\w ]*\bfn_[0-9a-fA-F]{8}\s*\([^;{]*\)\s*\{", re.M)
PPC_ACCESS = re.compile(r"\b(rd|wr)(8|16|32|64)\(")
PPC_CALLS = re.compile(r"\b(tc_call\w*)\s*\(\s*(0x[0-9a-fA-F]+)?")
EMULATED_CALL = re.compile(r"\bxv_(?!ldv?\b|stv?\b)\w+\s*\(")  # a vector instruction's helper, not a load or store
ARG_SYNC = re.compile(r"\b(a\.(r|f|s)\[\d+\]\s*=|xv_(ldv|stv)\s*\()")


def scan_ppc(text):
    """nativiser_report.scan_c's counts for the PowerPC translator's C (one function and its static helpers to a file):
    only the function's own body is read, its accesses 8 to 64 bits wide, its calls tc_call and tc_callf; the register
    traffic is the arguments and vector registers copied in and out around each call; emulated_ops counts the calls of
    helpers that emulate one vector instruction."""
    m = PPC_BODY.search(text)
    body = text[m.end():_close(text, m.end())] if m else text
    acc = [body[a.end():_close(body, a.end(), "(", ")")].split(",")[0] for a in PPC_ACCESS.finditer(body)]
    consts = {int(c, 16) for c in re.findall(r"\b(?:rd|wr)(?:8|16|32|64)\(\s*(0x[0-9a-fA-F]+)u?\s*[,)]", body)}
    loops = polls = 0
    for k in re.finditer(r"\b(do\s*\{|for\s*\(|while\s*\()", body):  # a block loop: do { }, for ( ) { }, while ( ) { }
        start = k.end() if k.group(1).startswith("do") else _close(body, k.end(), "(", ")")
        if not k.group(1).startswith("do"):
            g = re.match(r"\s*\{", body[start:])
            if not g:
                continue  # the tail of a do-while, or a loop with no block
            start += g.end()
        loops, polls = loops + 1, polls + _is_poll(body[start:_close(body, start)])
    for g in re.finditer(r"\bgoto\s+(\w+)\s*;", body):  # a backward goto: the body from its label
        lab = re.search(r"\b" + g.group(1) + r"\s*:", body[:g.start()])
        if lab:
            loops, polls = loops + 1, polls + _is_poll(body[lab.end():g.start()])
    calls = PPC_CALLS.findall(body)
    return {"statements": body.count(";"), "accesses": len(acc), "stack": sum(1 for a in acc if re.search(r"\b(r1|sp0)\b", a)),
            "calls": len(calls), "callees": sorted({int(c[1], 16) for c in calls if c[1]}), "steps": 0, "pr_tests": 0,
            "reg_sync": len(ARG_SYNC.findall(body)), "loops": loops, "polls": polls, "hw": [], "const_reads": len(consts),
            "divider": 0, "hw_io": 0, "emulated_ops": len(EMULATED_CALL.findall(body))}


def _close(text, i, op="{", cl="}"):
    """The index just past the bracket that closes the one opened before text[i]."""
    depth = 1
    while i < len(text) and depth:
        depth += {op: 1, cl: -1}.get(text[i], 0)
        i += 1
    return i


def _is_poll(body):
    return bool(re.search(r"\brd(8|16|32|64)\(", body)) and not re.search(r"\b(wr(8|16|32|64)|tc_call\w*|xv_st)\s*\(", body)


def run_files(path):
    """(samples, frames, log) of a run: a perf.py segment folder (run.*) or a run's files without their ending."""
    p = pathlib.Path(path)
    stem = p / "run" if p.is_dir() else p
    return tuple(stem.with_name(stem.name + e) for e in (".samples.bin", ".frames.csv", ".log"))


def read_calls(path):
    """({host thread or None: {caller: {target: n}}}, blanks) from an XB_PROF_CALLS (or --prof-calls) file."""
    edges, blanks = collections.defaultdict(lambda: collections.defaultdict(collections.Counter)), 0
    for ln in open(path, encoding="utf-8", errors="replace"):
        m = re.search(r"over (\d+) vertical blanks", ln)
        blanks = int(m.group(1)) if m else blanks
        w = ln.split()
        if not ln.startswith("#") and len(w) >= 3:
            edges[int(w[3]) if len(w) > 3 else None][int(w[0], 16)][int(w[1], 16)] += int(w[2])
    return edges, blanks


def caller_kind(e):
    """Which kind of code a host caller is (CALLER_KINDS)."""
    kind, tier = e.get("kind", ""), e.get("tier")
    if tier in (RAW, READABLE, NATIVE):
        return "translated"
    if "graphics" in kind:
        return "graphics"
    if "translated-code runtime" in kind or nr.MEMORY.match(e["name"].lstrip("_")):
        return "runtime"
    if "call dispatch" in kind or "call glue" in kind:
        return "dispatch"
    if "kernel and system" in kind:
        return "system"
    return "core" if e.get("layer") == "Core" and tier != LIB else "other"


def host_caller(mp, callers, size):
    """The first host caller that is not library code: (kind, entry), or ('none'/'unrecorded', None)."""
    if callers is None:
        return "unrecorded", None
    for off in callers:
        e = mp.at(off) if off < size else None
        if e and e["tier"] != LIB:
            return caller_kind(e), e
    return "none", None


def place(e, part, top):
    """(class or outside label, the guest address charged, the helper's name or '') of one sample."""
    if part == "translated":  # a helper, or code the linker folded (one address, many objects), is the running function's
        helper = "" if ADDR_IN_SYM.match(e["name"]) else e["name"].lstrip("_")
        cls = "vector_emulation" if EMULATED_OP.match(helper) else "own"
        shared = bool(helper) or e.get("folded", 0) > 0
        helper += f" (one copy for {e['folded'] + 1} functions)" if helper and e.get("folded") else ""
        return cls, top if shared and top is not None else e["addr"], helper
    if part == "dispatch":
        return "call_dispatch", top, ""
    if part == "runtime":  # the helper of one CPU instruction (an FPU op) is a math helper; the rest by name
        cls = "math_helper" if "CPU instructions" in e.get("kind", "") else "memory_helpers" if nr.MEMORY.match(e["name"].lstrip("_")) else "runtime_helpers"
        return cls, top, e["name"] if cls == "math_helper" else ""
    if part == "library":
        return "library", top, ""
    return OUTSIDE[part], None, ""


def scene(run, mp, csrc, console="xbox360", calls=None, v0=0, v1=1 << 31, verdicts=None, machine=""):
    """One stretch [v0, v1) of vertical blanks of a run: per thread, per function ms per frame by class, and the splits."""
    fs, ff, fl = run_files(run)
    frames = pr.read_frames(ff) if ff.exists() else []
    tid = ps.log_info(fl)[0] if fl.exists() else {}
    span = [r for r in frames if v0 <= r["vblank"] < v1]
    (n, w, fn, helpers, hosts, outside, pool, pool_by, incl, parts, lib_fn, lib_kind, lib_by, gfx_where, gfx_fn, gfx_drv, entry,
     waited) = ncol.all_threads(fs, mp, v0, v1, len(span))  # the per-sample charge (DP_PERF_FAST_REPORT: once per distinct key)
    rates, per_call = charge_calls(calls, tid, pool, pool_by, fn, n, outside)
    scans, threads = {}, []
    for th in sorted(parts):
        funcs = functions(fn[th], helpers[th], hosts[th], incl[th], rates.get(th, {}), csrc, console, scans, mp, n)
        e0 = entry[th].most_common(1)
        threads.append({"slot": th, "name": "game thread" if th == CRITICAL else f"thread {th}", "host_tid": tid.get(th),
                        "entry": f"{e0[0][0]:08x}" if e0 else "", "parts": {k: v / n for k, v in parts[th].items()},
                        "busy_ms": sum(v for k, v in parts[th].items() if k not in ("waiting", "descheduled")) / n,
                        "call_path_ms": pool[th] / n, "us_per_call": per_call.get(th), "outside_ms": {k: v / n for k, v in outside[th].items()},
                        "busy_while_game_waited_ms": waited[th] / n, "functions": funcs,
                        "library": {"by_function": _top(lib_fn[th], n), "by_caller_kind": _top(lib_kind[th], n),
                                    "by_caller": _top(lib_by[th], n)},
                        "drawing": {"by_part": _top(gfx_where[th], n), "kit_functions": _top(gfx_fn[th], n),
                                    "driver_by_caller": _top(gfx_drv[th], n)}})
    crit = next((t for t in threads if t["slot"] == CRITICAL), threads[0] if threads else None)
    summed = merge([t["functions"] for t in threads])
    wall = (span[-1]["t_us"] - span[0]["t_us"]) / 1000.0 / max(1, len(span) - 1) if len(span) > 1 else None
    return {"segment": str(run), "machine": machine, "ticks": n, "vblanks": [v0, v1], "wall_ms_per_frame": wall,
            "sample_ms": w.get(CRITICAL, 0.0), "parts": {}, "make_ms": None, "counted": bool(per_call),
            "call_path_ms": crit["call_path_ms"] if crit else 0.0, "us_per_call": crit["us_per_call"] if crit else None,
            "outside_ms": crit["outside_ms"] if crit else {}, "functions": crit["functions"] if crit else [],
            "threads": threads, "summed_functions": summed, "hot_set": hot_set(summed, verdicts)}


def charge_calls(calls, tid, pool, pool_by, fn, n, outside):
    """Each thread's call path to its callers: by counted calls on that thread when the counts carry threads, else by the
    frame under the callee. Returns ({slot: {caller: calls per frame}}, {slot: us per call})."""
    rates, per_call = {}, {}
    edges, blanks = calls if calls else ({}, 0)
    for th in pool:
        e = edges.get(tid.get(th)) if tid.get(th) is not None else None
        total = sum(sum(t.values()) for t in e.values()) if e else 0
        if total and blanks:
            pc = (pool[th] / n) / (total / blanks)  # ms of call path per call on this thread
            per_call[th] = pc * 1000
            rates[th] = {a: sum(t.values()) / blanks for a, t in e.items()}
            for a, r in rates[th].items():
                (fn[th][a] if a else outside[th])["call_dispatch"] += r * pc * n  # 0: no guest frame under the call
        else:
            for a, v in pool_by[th].items():
                (fn[th][a] if a else outside[th])["call_dispatch"] += v
    return rates, per_call


def functions(fn, helpers, hosts, incl, rates, csrc, console, scans, mp, n):
    """The thread's functions as nativiser_report.scene lists them (ms per frame by class, its C's scan and evidence)."""
    out = []
    for a, cls in fn.items():
        if a not in scans:
            path = nr.pick_c(csrc.get(a, []), "")
            text = path.read_text(encoding="utf-8", errors="replace") if path else None
            scans[a] = (path, None if text is None else scan_ppc(text) if console in CONSOLES else nr.scan_c(text, console))
        path, s = scans[a]
        ms = {k: v / n for k, v in cls.items() if v}
        why = ""
        if "own" in ms:
            oc, why = nr.own_class(s)
            if s and s.get("emulated_ops", 0) >= 8 and not s["polls"] and not ms.get("vector_emulation"):  # helpers inlined
                oc, why = "vector_emulation", f"{s['emulated_ops']} emulated vector instructions in {s['statements']} statements"
            ms[oc] = ms.get(oc, 0.0) + ms.pop("own")
        for c, label, vec in (("vector_emulation", "emulated vector instructions", True), ("math_helper", "math helpers", False)):
            hs = ", ".join(f"{h} {v / n:.2f}" for h, v in helpers[a].most_common(4) if bool(EMULATED_OP.match(h.split()[0])) == vec)
            if ms.get(c) and (hs or vec):  # the helper's name; one the linker shared says for how many functions
                why = (why + "; " if why else "") + f"{label}: {hs}" + (f" ({s['emulated_ops']} in its C)" if vec and s and s.get("emulated_ops") else "")
        out.append({"addr": f"{a:08x}", "overlay": "", "ms": ms, "self_ms": sum(ms.values()),
                    "inclusive_ms": max(incl[a] / n, sum(ms.values())), "calls_out_per_tick": rates.get(a),
                    "c": str(path) if path else None, "scan": s, "own_why": why,
                    "hosts": [(h, v / n) for h, v in hosts[a].most_common(4)],
                    "helpers": {h: v / n for h, v in helpers[a].items()}, "translated_in_exe": bool(mp and a in mp.by_addr)})
    out.sort(key=lambda f: -f["self_ms"])
    return out


def merge(lists):
    """Functions summed over threads (ms per frame of each thread added: not frame time), with each one's heaviest thread."""
    by = {}
    for th, funcs in enumerate(lists):
        for f in funcs:
            g = by.setdefault(f["addr"], dict(f, ms=collections.Counter(), self_ms=0.0, inclusive_ms=0.0, calls_out_per_tick=0.0,
                                              max_thread_ms=0.0))
            g["ms"].update(f["ms"])
            g["self_ms"] += f["self_ms"]
            g["inclusive_ms"] += f["inclusive_ms"]
            g["calls_out_per_tick"] += f["calls_out_per_tick"] or 0.0
            g["max_thread_ms"] = max(g["max_thread_ms"], sum(f["ms"].get(c, 0) for c in nr.ORDER))
    out = [dict(g, ms=dict(g["ms"])) for g in by.values()]
    return sorted(out, key=lambda f: -f["self_ms"])


def hot_set(funcs, verdicts, share=0.8):
    """The functions holding `share` of translated time (own body and its helpers, all threads) and their judge verdicts."""
    own = sorted(((f["addr"], sum(v for c, v in f["ms"].items() if c not in nr.OUTSIDE_OWN and c != "runtime_helpers"))
                  for f in funcs), key=lambda x: -x[1])
    total, acc, hot = sum(v for _, v in own) or 1.0, 0.0, []
    for a, v in own:
        if acc >= share * total:
            break
        acc += v
        hot.append(a)
    if verdicts is None:
        return {"functions": hot, "of": len(own), "verdicts": None}
    pas = [a for a in hot if str(verdicts.get(int(a, 16), "")).upper() == "PASS"]
    return {"functions": hot, "of": len(own), "verdicts": len(verdicts), "with_verdict": sum(1 for a in hot if int(a, 16) in verdicts),
            "pass": pas, "next_for_the_judge": [a for a in hot if a not in pas]}


def totals(threads_or_funcs, outside, order_ms):
    """nativiser_report's top line for one thread (or the sum of all), with time Windows did not run it as not game code."""
    tot = collections.Counter()
    for f in threads_or_funcs:
        tot.update(f["ms"])
    tot.update(outside)
    heavy = sum(v for f in threads_or_funcs if (v := sum(f["ms"].get(c, 0) for c in nr.ORDER)) >= order_ms)
    notgame = sum(v for c, v in tot.items() if c.startswith("kit") or c in nr.NOT_GAME or c in ("system", "descheduled"))
    return {"automation_ms": sum(tot[c] for c in nr.AUTOMATION), "work_order_ms": heavy, "not_cpu_game_code_ms": notgame,
            "waiting_ms": tot["pacing"], "game_logic_below_threshold_ms": sum(tot[c] for c in nr.ORDER) - heavy, "by_class_ms": dict(tot)}


def _rows(funcs, native_on, top, row_ms, extra=None):
    md = ["| function | self ms | incl ms | calls out/frame | class (ms) | fix | evidence |" + (" heaviest thread ms |" if extra else ""),
          "|---|---|---|---|---|---|---|" + ("---|" if extra else "")]
    for f in funcs[:top]:
        if f["self_ms"] < row_ms:
            break
        cl = nr.primary(f)
        cls = ", ".join(f"{nr.CLASSES[c][0]} {v:.2f}" for c, v in sorted(f["ms"].items(), key=lambda kv: -kv[1])[:3])
        ev = f["own_why"] if cl not in nr.OUTSIDE_OWN else ""
        ev = ev or ", ".join(f"{h} {v:.2f}" for h, v in f["hosts"][:3]) or "-"
        co = f["calls_out_per_tick"]
        md.append(f"| {f['addr']} | {f['self_ms']:.2f} | {f['inclusive_ms']:.2f} | {'-' if not co else f'{co:.0f}'} | {cls} | "
                  f"{re.sub(r'; SH-2:[^)]*', '', nr.fix_text(cl, native_on))} | {ev} |" + (f" {f['max_thread_ms']:.2f} |" if extra else ""))
    return md


def render(name, sc, order_ms, row_ms, native_on, top, k0):
    """(markdown lines, totals, work orders) of one multi-thread scene."""
    th = sc["threads"]
    crit = next((t for t in th if t["slot"] == CRITICAL), th[0])
    tc = totals(crit["functions"], crit["outside_ms"], order_ms)
    ta = totals(sc["summed_functions"], sum((collections.Counter(t["outside_ms"]) for t in th), collections.Counter()), order_ms)
    md = [f"## {name}", "", f"Vertical blanks {sc['vblanks'][0]}..{sc['vblanks'][1]}, {sc['ticks']} frames"
          + (f", {sc['wall_ms_per_frame']:.2f} ms a frame on the wall clock" if sc["wall_ms_per_frame"] else "")
          + f"; {len(th)} threads sampled. Call path on the critical path {crit['call_path_ms']:.2f} ms a frame"
          + (f", {crit['us_per_call']:.3f} us per call (counted calls)." if crit["us_per_call"] else " (no call counts: charged to the frame under the callee)."), "",
          f"**Critical path: the {crit['name']}** (it runs the tick and shows the frame; busy {crit['busy_ms']:.2f} ms a frame). "
          "Ms per frame on it is frame time; summed over threads it is not.", "",
          f"**Top line ({name}, critical path):** automation could remove up to {tc['automation_ms']:.2f} ms a frame; {'work orders' if nr.ORDERS else 'left alone over the threshold'} "
          f"cover {tc['work_order_ms']:.2f} ms; {tc['not_cpu_game_code_ms']:.2f} ms is not CPU game code (drawing, the system, "
          f"time Windows did not run it); waiting {tc['waiting_ms']:.2f} ms; game logic under the {order_ms} ms threshold "
          f"{tc['game_logic_below_threshold_ms']:.2f} ms.", "",
          f"Summed over all threads (work beside the critical path, not frame time): automation {ta['automation_ms']:.2f}, "
          f"{'work orders' if nr.ORDERS else 'left alone'} {ta['work_order_ms']:.2f}, not CPU game code {ta['not_cpu_game_code_ms']:.2f} ms a frame.", "",
          "| class | critical path ms | all threads ms |", "|---|---|---|"]
    allc = collections.Counter(ta["by_class_ms"])
    md += [f"| {nr.CLASSES[c][0] if c in nr.CLASSES else c} | {tc['by_class_ms'].get(c, 0):.2f} | {v:.2f} |" for c, v in allc.most_common()]
    md += ["", "| thread | entry | busy ms | game logic | automation | not game code | waiting | busy while the game thread waited | top function |",
           "|---|---|---|---|---|---|---|---|---|"]
    for t in th:
        tt = totals(t["functions"], t["outside_ms"], order_ms)
        f0 = t["functions"][0] if t["functions"] else None
        md.append(f"| {t['name']} | {t['entry']} | {t['busy_ms']:.2f} | {tt['work_order_ms'] + tt['game_logic_below_threshold_ms']:.2f} | "
                  f"{tt['automation_ms']:.2f} | {tt['not_cpu_game_code_ms']:.2f} | {tt['waiting_ms']:.2f} | {t['busy_while_game_waited_ms']:.2f} | "
                  + (f"{f0['addr']} {f0['self_ms']:.2f} ({nr.CLASSES[nr.primary(f0)][0]})" if f0 else "-") + " |")
    d, lb = crit["drawing"], crit["library"]
    lib_all, kinds = sum((collections.Counter(dict(t["library"]["by_caller_kind"])) for t in th), collections.Counter()), dict(CALLER_KINDS)
    md += ["", f"### Drawing on the critical path ({sum(v for _, v in d['by_part']):.2f} ms a frame: not nativiser work, a kit card's start)", ""]
    md += _line("by part (kit object, or the driver under it)", d["by_part"]) + _line("kit functions by self ms", d["kit_functions"][:10])
    md += _line("driver and system time by the kit function that called it", d["driver_by_caller"][:8])
    md += ["", f"### C runtime and library time on the critical path ({sum(v for _, v in lb['by_function']):.2f} ms a frame)", ""]
    md += _line("by function", lb["by_function"][:10]) + _line("by the kind of code that called it", [(kinds[k], v) for k, v in lb["by_caller_kind"]])
    md += _line("by caller", lb["by_caller"][:10]) + _line("all threads, by the kind of caller", [(kinds[k], v) for k, v in lib_all.most_common()])
    md += ["", f"### Functions on the critical path ({crit['name']})", ""] + _rows(crit["functions"], native_on, top, row_ms)
    md += ["", "### Functions summed over all threads (not frame time; the heaviest thread's game logic beside it)", ""]
    md += _rows(sc["summed_functions"], native_on, top, row_ms, extra=True)
    h = sc["hot_set"]
    md += ["", "### Judge coverage of the hot set", "",
           f"{len(h['functions'])} of {h['of']} translated functions hold 80% of translated time (all threads). "
           + (f"{h['with_verdict']} have a judge verdict, {len(h['pass'])} PASS (of {h['verdicts']} verdicts in the file). The nativiser "
              "takes only judged-PASS functions, so these are the judge's next work: " + ", ".join(h["next_for_the_judge"])
              if h["verdicts"] is not None else "No verdict file was given: coverage unknown.")]
    unk = sum((collections.Counter({c: v for c, v in t["outside_ms"].items() if c.endswith("(no guest frame)")}) for t in th), collections.Counter())
    heavy_noc = [f["addr"] for f in sc["summed_functions"] if f["scan"] is None and f["self_ms"] >= row_ms]
    md += ["", "### What this report cannot classify yet", "",
           f"- Time with no guest frame on the thread's stack (charged to no function): "
           + (", ".join(f"{c} {v:.2f}" for c, v in unk.items()) or "none") + ".",
           f"- Functions with time but no generated C found: {', '.join(heavy_noc) or 'none'}.", ""]
    orders = []
    for t in th:
        for f in t["functions"]:
            if sum(f["ms"].get(c, 0) for c in nr.ORDER) >= order_ms:
                orders.append(nr.work_order(f, f"{name}, {t['name']}", sc, k0 + len(orders) + 1))
    return md, {"critical_path": tc, "all_threads": ta}, orders
