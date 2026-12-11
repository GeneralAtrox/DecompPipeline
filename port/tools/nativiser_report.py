"""`nativiser report` (docs/NATIVISER.md, "The report"): where each tick goes, of which waste class, and what fixes it.

Input: perf.py segment runs kept with --keep (run.samples.bin, run.ticks.csv, run.frames.csv, run.log), one per scene,
each optionally with a --prof-calls file (caller target count; target count on a kit that has no caller), the exe's map
and the folders of the generated C. Every sample of the game's thread is put in one bucket by the kit's section and the
exe function it was in, and charged to a guest function from the sampler's call stack:
  own        the translated function's own body (its waste class then comes from its C: rules in own_class);
  interpreter, wait_poll, call_dispatch, memory_helpers, time_model, hardware, library, native: what the names say;
  kit parts, pacing and the system are not CPU game code and are not charged to a function.
The call path's sampled time is shared out to the callers by their counted calls (the cost of one call is the scene's
call-path time over its calls: NATIVISER_M2.md section 5, measured in the profile itself); without counts it goes to
the frame under the callee (approximate, said so). Times are ms per tick, means over the segment. The machine is named:
MAGNUS and laptop2 rank only; the verdict against 16.67 ms comes only from the user's laptop.

Nearest existing: perf_report.py and perf_late.py - rank host functions by tier and name late frames' causes; neither
charges the call path to its caller, reads the generated C, or says which transform or work order fixes a cost. This
reads their files with their readers (read_samples, read_frames, frame_stats, perf_map.Map).
"""
import collections
import hashlib
import json
import os
import pathlib
import pickle
import re

import nativiser_cols as ncol
import perf_report as pr
from nativiser_scan import ACCESS, CALLS, DIVIDER, HW_IO, RAM, _is_poll, scan_c  # noqa: F401 (kept names)

BAR_MS = 16.67
ORDERS = False  # report --orders on: work orders; off (default): the left-alone list (nativiser_priority.py)
CALL_PATH = re.compile(r"^(tc_call\w*|call_in|call_tick|find|run_frame|frame_site|sat_feat_\w+|sat_ovl_call|call|call_target|"
                       r"glue_\w+|port_tx_enter|tc_tail\w*|sat_find_fn|sat_fn_resident)$")
MEMORY = re.compile(r"^((rd|wr)(8|16|32)\w*|sat_(rd|wr|mem|peek|poke)\w*|be_\w+|tc_(rd|wr)\w*|guest_\w+|\w*bus_(rd|wr)\w*)$")
RESUME = re.compile(r"\w*interp\w*resume\w*|\w*resume\w*interp\w*")  # a kit running open frames interpreted after a load
TIME = re.compile(r"^(sat_steps\w*|tc_steps|tc_spin|sat_irq_poll|sat_cpu_yield|sat_poll_hint|sat_busy_poll|sat_wait_poll)$")
# class: (title, kind of fix, the fix). Kinds: existing / designed (an agnostic transform, built or not), kit (the
# console kit's emulation, not the nativiser), order (a work order: one game's code).
CLASSES = {
    "interpreter": ("interpreter fallback", "existing", "translate it: the translated set (onboarding's fallback list, "
                    "overlay translation); a translation that exists but is not taken is a kit or guard question"),
    "wait_poll": ("wait / poll loop", "existing", "wait_loops (game.json native; Saturn, nativiser_wait.py): the kit counts the "
                  "passes no event can reach instead of running them; a refused loop is a work order (section Wait loops)"),
    "call_dispatch": ("call dispatch", "designed", "NATIVISER_M2 T1 direct_calls with T6 call_table"),
    "return_dispatch": ("return dispatch", "existing", "ret_switch"),
    "memory_helpers": ("memory-access helpers", "designed", "inline accessors for proven RAM (NATIVISER.md M1 2a; not built "
                       "for SH-2) and NATIVISER_M2 T4 frame_locals for the stack share"),
    "register_traffic": ("register traffic", "designed", "NATIVISER_M2 T2 reg_summaries"),
    "resume": ("interpreter resume after a state load", "kit", "not the play path: after a load the kit runs the frames "
               "that were open in its interpreter until they return (a main loop never does). Measure from a replay from "
               "boot; kit: hand the resumed frames back to translated code"),
    "math_helper": ("math helper on emulated hardware", "designed", "inline it as the native operation with the unit's exact "
                    "results (NATIVISER.md section 3, Math helpers; SH-2: the DIVU divider at ffffff00-ffffff1f)"),
    "time_model": ("time-model counting", "kit", "kit: fewer count points (one per block) or the calls time model once "
                   "replays agree under it"),
    "hardware": ("hardware-register emulation", "kit", "kit work on the emulated chip's access path (not the nativiser)"),
    "library": ("library or runtime call", "order", "cache it or move it off the frame at its caller"),
    "native": ("already native code", "order", "ordinary optimisation"),
    "heavy": ("genuine game logic", "order", "work order: a native rewrite of the function"),
    # classes only a multi-thread kit's report gives (nativiser_threads.py): a PowerPC translator's helpers
    "vector_emulation": ("emulated vector instruction", "designed", "a native SIMD form of each emulated instruction with the "
                         "unit's exact results (NATIVISER.md section 3, Math helpers), judged on vectors: per CPU, not per game"),
    "runtime_helpers": ("translated-code runtime helper", "designed", "inline the helper into the translated C (NATIVISER.md M1 2a "
                        "inline accessors) where it is a memory, FPU or register accessor"),
}
THREAD_ONLY = ("vector_emulation", "runtime_helpers")
ORDER = ("heavy", "native", "library")  # classes a work order fixes (one game's code)
OUTSIDE_OWN = ("native", "library", "hardware", "memory_helpers", "time_model", "call_dispatch", "interpreter")
AUTOMATION = ("math_helper", "interpreter", "call_dispatch", "return_dispatch", "memory_helpers", "register_traffic") + THREAD_ONLY
NOT_GAME = ("hardware", "time_model", "resume")


def own_class(s):
    """The waste class of a translated function's own time, by game-agnostic rules on its C (None: no C found)."""
    if not s:
        return "heavy", "no generated C found for it"
    n = max(1, s["statements"])
    if s["polls"] and (n <= 80 or s["polls"] == s["loops"]):  # small, or its only loops are polls (its other work runs once)
        return "wait_poll", f"{s['polls']} poll loop(s) (reads, no stores or calls) of {s['loops']} loop(s) in {n} statements"
    if s.get("divider", 0) >= 2 and s["divider"] == s.get("hw_io", 0) and not s["accesses"] and not s["calls"]:
        return "math_helper", f"{s['divider']} on-chip divider accesses and nothing else in {n} statements"
    if s["pr_tests"] >= 20:
        return "return_dispatch", f"{s['pr_tests']} `if (pr == ...)` return tests"
    if s["steps"] >= 0.3 * n:
        return "time_model", f"{s['steps']} tc_steps count points in {n} statements"
    if s["reg_sync"] >= 0.3 * n:
        return "register_traffic", f"{s['reg_sync']} register syncs in {n} statements"
    return "heavy", f"{n} statements, {s['accesses']} memory accesses ({s['stack']} on the stack), {s['calls']} calls"


def read_calls(path):
    """({caller: {target: n}} (caller None: a target-only file), blanks) from a --prof-calls file."""
    edges, blanks = collections.defaultdict(collections.Counter), 0
    for ln in open(path, encoding="utf-8", errors="replace"):
        m = re.search(r"over (\d+) vertical blanks", ln)
        if m:
            blanks = int(m.group(1))
        w = ln.split()
        if ln.startswith("#") or len(w) < 2:
            continue
        if len(w) >= 3:
            edges[int(w[0], 16)][int(w[1], 16)] += int(w[2])
        else:
            edges[None][int(w[0], 16)] += int(w[1])
    return edges, blanks


def bucket(row, sections, mp):
    """(class or a not-game label, the guest address it is charged to, the overlay named by the map or '')."""
    _t, _tick, _vb, _th, section, off, in_system, stack = row
    sec = sections[section] if section < len(sections) else ""
    top = stack[-1] if stack else None
    if in_system:
        return "system", None, ""
    if sec.startswith("wait: pacing") or sec.startswith("wait") and "poll" not in sec:
        return "pacing", None, ""
    if sec.startswith("kit"):
        return sec, None, ""
    if sec.startswith("wait"):
        return "wait_poll", top, ""
    e = mp.at(off) if mp else None
    if "interpreter" in sec:
        return ("resume" if e and RESUME.fullmatch(e["name"].lstrip("_")) else "interpreter"), top, ""
    if not e:
        return "library", top, ""
    name = e["name"].lstrip("_")
    if e["tier"] in (pr.RAW, pr.READABLE, pr.NATIVE) and e["addr"] is not None:
        m = re.search(r"_([A-Za-z]\w*)$", name)
        return "own", e["addr"], m.group(1) if m and not re.fullmatch(r"[0-9a-f]{8}", m.group(1)) else ""
    if "interpreter" in e["kind"]:
        return ("resume" if RESUME.fullmatch(name) else "interpreter"), top, ""
    if CALL_PATH.match(name) or "call glue" in e["kind"]:
        return "call_dispatch", top, ""
    if MEMORY.match(name):
        return "memory_helpers", top, ""
    if TIME.match(name):
        return "time_model", top, ""
    if e["tier"] == pr.NATIVE:
        return "native", top, ""
    return ("hardware" if e["tier"] == pr.KIT else "library"), top, ""


def ticks_stats(rows):
    """{part: (mean, p99, worst)} in ms from run.ticks.csv rows."""
    out = {}
    for k in (rows[0].keys() if rows else ()):
        if k in ("t_us", "tick", "vblank"):
            continue
        v = [r[k] / 1000 for r in rows]
        out[k] = (sum(v) / len(v), pr.pct(v, 0.99), max(v))
    return out


def scene(seg, mp, csrc, console, calls=None):
    """One scene's analysis: tick figures, per-function ms per tick by class, totals."""
    seg = pathlib.Path(seg)
    n, w, fn, incl, overlay, outside, call_pool, pool_by, hosts = ncol.game_thread(seg / "run.samples.bin", mp)
    per_call = None
    if calls:
        edges, blanks = calls
        out_calls = {a: sum(t.values()) for a, t in edges.items() if a is not None}
        total = sum(out_calls.values())
        if total:  # the counts may come from another run of the scene: both sides per tick (a blank is a tick)
            call_rate = {a: k / max(1, blanks) for a, k in out_calls.items()}
            per_call = (call_pool / n) / (total / max(1, blanks))  # ms of call path per call, this scene
            for a, r in call_rate.items():
                fn[a]["call_dispatch"] += r * per_call * n
    if per_call is None:
        for a, v in pool_by.items():  # a call path with no function above it is time outside any function
            (outside if a is None else fn[a])["call_dispatch"] += v
        call_rate = {}
    for cls in fn.values():  # the resume loop calls the interpreter's own step: a frame it resumes is resumed throughout
        if cls.get("resume") and cls.get("interpreter"):
            cls["resume"] += cls.pop("interpreter")
    funcs = []
    for a, cls in fn.items():
        path = pick_c(csrc.get(a, []), overlay.get(a, ""))
        s = scan_c(path.read_text(encoding="utf-8", errors="replace"), console) if path else None
        ms = {k: v / n for k, v in cls.items() if v}
        if "own" in ms:
            oc, why = own_class(s)
            ms[oc] = ms.get(oc, 0.0) + ms.pop("own")
            if oc in ("wait_poll", "math_helper"):  # a poll's reads, a divide's unit: the waste itself, not a separate one
                ms[oc] += ms.pop("memory_helpers", 0.0) + ms.pop("hardware", 0.0)
        else:
            why = ""
        funcs.append({"addr": f"{a:08x}", "overlay": overlay.get(a, ""), "ms": ms, "self_ms": sum(ms.values()),
                      "inclusive_ms": max(incl[a] / n, sum(ms.values())), "calls_out_per_tick": call_rate.get(a),
                      "c": str(path) if path else None, "scan": s, "own_why": why,
                      "hosts": [(h, v / n) for h, v in hosts[a].most_common(4)],
                      "translated_in_exe": bool(mp and a in getattr(mp, "by_addr", {}))})
    funcs.sort(key=lambda f: -f["self_ms"])
    ticks = pr.read_frames(seg / "run.ticks.csv") if (seg / "run.ticks.csv").exists() else []
    frames = pr.read_frames(seg / "run.frames.csv") if (seg / "run.frames.csv").exists() else []
    machine = next((json.loads(p.read_text())["meta"]["machine"] for p in sorted(seg.glob("late-*.json"))), "")
    return {"segment": str(seg), "machine": machine, "ticks": n, "sample_ms": w, "parts": ticks_stats(ticks),
            "make_ms": pr.frame_stats(frames, pr.BAR_60_US)["make_ms"] if frames else None,
            "outside_ms": {k: v / n for k, v in outside.items()}, "call_path_ms": call_pool / n,
            "us_per_call": per_call * 1000 if per_call else None, "counted": per_call is not None, "functions": funcs}


def scene_memo(seg, map_path, csrc, console, calls_path=None):
    """scene() of an unchanged scene, read back from <seg>/run.report_memo.pkl (DP_REPORT_MEMO=0: always computed).

    The key is the SHA-256 of every input scene() reads (the segment's samples, ticks, frames and late files, the map,
    the counts file, the console) and of the code that computes it, plus the path, size and mtime of every generated C
    file indexed (core/oracle_stamp's stat key: hashing their bytes cost more than the report), so any change recomputes. The memo holds the scene() dict itself, so the report is byte-identical with the memo on and off."""
    from perf_map import Map
    load = lambda: scene(seg, Map(map_path), csrc, console, read_calls(calls_path) if calls_path else None)  # noqa: E731
    if os.environ.get("DP_REPORT_MEMO") == "0":
        return load()
    seg, h = pathlib.Path(seg), hashlib.sha256(console.encode())
    here = pathlib.Path(__file__).parent
    paths = [seg / n for n in ("run.samples.bin", "run.ticks.csv", "run.frames.csv")] + sorted(seg.glob("late-*.json"))
    paths += [pathlib.Path(x) for x in (map_path, calls_path) if x]
    paths += [here / n for n in ("nativiser_report.py", "nativiser_scan.py", "perf_report.py", "perf_map.py", "nativiser_cols.py", "perf_cols.py")]
    for q in paths:
        h.update(str(q.name).encode() + (hashlib.sha256(q.read_bytes()).digest() if q.exists() else b"-"))
    for q in sorted({str(q) for v in csrc.values() for q in v}):  # the kit's stat key (core/oracle_stamp), not the bytes
        try:
            st = os.stat(q)
            h.update(f"{q} {st.st_size} {st.st_mtime_ns}".encode())
        except OSError:
            h.update(f"{q} -".encode())
    memo, key = seg / "run.report_memo.pkl", h.hexdigest()
    try:
        saved = pickle.loads(memo.read_bytes())
        if saved[0] == key:
            return saved[1]
    except (OSError, pickle.PickleError, EOFError, IndexError, TypeError):
        pass
    out = load()
    memo.write_bytes(pickle.dumps((key, out)))
    return out


def pick_c(paths, overlay):
    if not paths:
        return None
    return next((p for p in paths if overlay and overlay.lower() in str(p).lower()), None) or \
        next((p for p in paths if "_ovl_" not in str(p).lower()), paths[0])


def index_c(dirs):
    """{guest address: [paths]} of the generated C under the folders: files named by an 8-digit address."""
    out = collections.defaultdict(list)
    for d in dirs or ():
        for p in sorted(pathlib.Path(d).rglob("*.c")):
            m = re.search(r"(?:^|[_\-])([0-9a-fA-F]{8})$", p.stem)
            if m:
                out[int(m.group(1), 16)].append(p)
    return out


def primary(f):
    return max(f["ms"], key=f["ms"].get) if f["ms"] else "heavy"


def fix_text(cls, native_on):
    title, kind, fix = CLASSES[cls]
    if not ORDERS and kind == "order":
        return "no transform applies: listed under Top priority for performance (left alone)"
    if cls == "return_dispatch":
        return f"existing transform ret_switch ({'on' if 'ret_switch' in native_on else 'off'} in game.json native)"
    if cls == "wait_poll":
        return f"existing transform wait_loops ({'on' if 'wait_loops' in native_on else 'off'} in game.json native); see Wait loops"
    if cls == "heavy":
        return fix + f"; the existing o2 transform ({'on' if 'o2' in native_on else 'off'}) is the compiler's share"
    return {"existing": "existing: ", "designed": "designed, not built: ", "kit": "", "order": ""}[kind] + fix


def work_order(f, scene_name, sc, rank):
    s, c = f["scan"] or {}, f["addr"]
    does = (f"{s.get('statements', '?')} statements; {s.get('accesses', '?')} guest memory accesses ({s.get('stack', '?')} on "
            f"the stack, {s.get('const_reads', '?')} fixed addresses"
            + (f", hardware {', '.join(f'{a:08x}' for a in s['hw'])}" if s.get("hw") else "") + f"); {s.get('calls', '?')} calls"
            + (f" (to {', '.join(f'{a:08x}' for a in s['callees'][:6])})" if s.get("callees") else "")
            + f"; {s.get('loops', '?')} loops") if s else "no generated C was found: read the guest code first"
    return (f"### WO-{rank}: {c}{' (' + f['overlay'] + ')' if f['overlay'] else ''}, {scene_name}\n\n"
            f"- At stake: {sum(f['ms'].get(c, 0) for c in ORDER):.2f} ms per tick of game logic (its own body, the native or "
            f"library code it runs: {', '.join(f'{h} {v:.2f}' for h, v in f.get('hosts', [])[:3]) or 'its own body'}) (self {f['self_ms']:.2f}, inclusive "
            f"{f['inclusive_ms']:.2f}) on {sc['machine'] or 'this machine'}: a ranking figure, not the verdict.\n"
            f"- What the code shows: {does}. Source: `{f['c'] or '-'}`.\n"
            f"- Preserve: every guest-memory write and its order where hardware or the other CPU can see it, the exit registers "
            f"and return value its callers read, the calls it makes with their arguments and order (the caller-visible rule, "
            f"docs/NATIVISER.md Decision 2), and the tick timing of the scene.\n"
            f"- Prove: dp_judge.py --native on its vectors (strict, then --caller-visible if needed); one replay of the scene with "
            f"0 differing frames against the build without it; a paired A/B perf.py segment on MAGNUS or laptop2.\n")


def report(scenes, order_ms=0.25, row_ms=0.05, native_on=(), top=25, before=None, console=None, orders=False):
    """(markdown, json-able dict) over {scene name: scene()}; before: an earlier report.json for the wait loops' before/after."""
    globals()["ORDERS"], md, out = orders, [], {"scenes": scenes, "order_ms": order_ms, "totals": {}}
    machines = sorted({s["machine"] for s in scenes.values() if s["machine"]})
    md += ["# Nativiser report", "", f"Measured on {', '.join(machines) or 'an unnamed machine'}. These numbers rank work; the "
           "pass or fail verdict against 16.67 ms comes only from the user's laptop (docs/RUNTIME_TARGET.md).", ""]
    orders, k = [], 0
    for name, sc in scenes.items():
        if "threads" in sc:  # a run that samples every guest thread: per thread, with the critical path (nativiser_threads.py)
            import nativiser_threads as nt  # noqa: E402
            part, out["totals"][name], wo = nt.render(name, sc, order_ms, row_ms, native_on, top, k)
            md, orders, k = md + part, orders + wo, k + len(wo)
            continue
        p = sc["parts"]
        md += [f"## {name}", "", f"Ticks {sc['ticks']}, a sample stands for {sc['sample_ms']:.2f} ms. Call path {sc['call_path_ms']:.2f} "
               f"ms per tick" + (f", {sc['us_per_call']:.2f} us per call (counted calls)" if sc["us_per_call"] else
                                 " (no call counts: charged to the frame under the callee, approximate)") + ".", ""]
        if sc["make_ms"]:
            m = sc["make_ms"]
            md.append(f"Make time per shown frame: median {m['median']:.2f}, p99 {m['p99']:.2f}, worst {m['worst']:.2f} ms (bar 16.67).")
        md += ["", "| tick part | mean ms | p99 ms | worst ms |", "|---|---|---|---|"]
        md += [f"| {k2} | {v[0]:.2f} | {v[1]:.2f} | {v[2]:.2f} |" for k2, v in p.items()]
        tot = collections.Counter()
        for f in sc["functions"]:
            for c, v in f["ms"].items():
                tot[c] += v
        for c, v in sc["outside_ms"].items():
            tot[c] += v
        game = [sum(f["ms"].get(c, 0) for c in ORDER) for f in sc["functions"]]
        heavy_order = sum(v for v in game if v >= order_ms)
        kit = sum(v for c, v in tot.items() if c.startswith("kit") or c in NOT_GAME or c == "system")
        t = {"automation_ms": sum(tot[c] for c in AUTOMATION), "work_order_ms": heavy_order, "not_cpu_game_code_ms": kit,
             "polling_ms": tot["wait_poll"], "pacing_ms": tot["pacing"],
             "game_logic_below_threshold_ms": sum(tot[c] for c in ("heavy", "library", "native")) - heavy_order,
             "by_class_ms": dict(tot)}
        out["totals"][name] = t
        md += ["", f"**Top line ({name}):** automation could remove up to {t['automation_ms']:.2f} ms per tick (classes with an "
               f"existing or designed transform); {'work orders cover' if ORDERS else 'left alone over the threshold'} {t['work_order_ms']:.2f} ms; {t['not_cpu_game_code_ms']:.2f} ms "
               f"is not CPU game code (the kit's chips, its time model, the system); polling {t['polling_ms']:.2f} ms (outside "
               f"the tick's work: freeing it shortens nothing until the wait becomes an event); game logic under the "
               f"{order_ms} ms threshold {t['game_logic_below_threshold_ms']:.2f} ms.", "",
               "| class | ms per tick |", "|---|---|"] + [f"| {CLASSES[c][0] if c in CLASSES else c} | {v:.2f} |"
                                                         for c, v in tot.most_common()]
        md += ["", "| function | self ms | incl ms | calls out/tick | class (ms) | fix | evidence |", "|---|---|---|---|---|---|---|"]
        for f in sc["functions"][:top]:
            if f["self_ms"] < row_ms:
                break
            cl = primary(f)
            cls = ", ".join(f"{CLASSES[c][0]} {v:.2f}" for c, v in sorted(f["ms"].items(), key=lambda kv: -kv[1])[:3])
            ev = f["own_why"] if cl not in OUTSIDE_OWN else ""
            if cl == "interpreter":  # the fix differs: translate it, or find why the translation is not taken
                ev = ("a translation of it is linked in the exe but the interpreter runs it: entered interpreted (an outer "
                      "frame that never returns, or a resident guard that failed), a kit question" if f.get("translated_in_exe")
                      else "no translation of it in the exe")
            ev = ev or ", ".join(f"{h} {v:.2f}" for h, v in f["hosts"][:3]) or ("; ".join(f"{a}={b}" for a, b in (f["scan"] or {}).items()
                                            if a in ("statements", "accesses", "stack", "calls", "polls", "steps")) or "-")
            co = f["calls_out_per_tick"]
            md.append(f"| {f['addr']}{' ' + f['overlay'] if f['overlay'] else ''} | {f['self_ms']:.2f} | {f['inclusive_ms']:.2f} | "
                      f"{'-' if co is None else f'{co:.0f}'} | {cls} | {fix_text(cl, native_on)} | {ev} |")
        for f in sc["functions"]:
            if sum(f["ms"].get(c, 0) for c in ORDER) >= order_ms:
                k += 1
                orders.append(work_order(f, name, sc, k))
        md.append("")
    import nativiser_wait as nw  # noqa: E402  (wait loops: candidates, before/after, refused ones as work orders)
    part, out["wait_loops"], wo = nw.render(scenes, before, native_on, row_ms, console=console or "saturn")
    md, orders = md + part, orders + wo
    import nativiser_priority as npr  # noqa: E402  (closing sections: left alone, automation left to build)
    md = npr.close(md, out, scenes, native_on, console)
    if ORDERS:
        md += ["## Work orders", "", f"Triggered by {order_ms} ms per tick of a function's own game logic (a share of the 16.67 ms "
               "bar, not a percentage).", ""] + (orders or ["None at this threshold.", ""])
    md += ["## Classes", "", "| class | fix kind | fix |", "|---|---|---|"]
    md += [f"| {v[0]} | {v[1]} | {v[2] if ORDERS else fix_text(c, native_on)} |" for c, v in CLASSES.items() if c not in THREAD_ONLY
           or any("threads" in s for s in scenes.values())]
    return "\n".join(md) + "\n", out


def write_report(out, md, data):
    out = pathlib.Path(out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "REPORT.md").write_text(md, encoding="utf-8")
    (out / "report.json").write_text(json.dumps(data, indent=1, default=str), encoding="utf-8")
    return out / "REPORT.md"
