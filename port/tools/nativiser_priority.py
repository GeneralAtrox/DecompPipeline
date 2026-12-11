"""nativiser_priority.py: the report's two closing sections (docs/NATIVISER.md, "Finishing the nativiser").

The user, 2026-11-25: "Can we focus on solely automation only improvements, so time is spent finishing the nativiser,
not working on extended scope? I am happy for functions to be left alone, but noted as "the top priority for
performance"". So the report no longer raises work orders. It closes with:
  Top priority for performance (left alone)  what no game-agnostic transform fixes (genuine game logic, library time,
                                             the kit's emulated hardware), ranked by ms on the critical path, each with
                                             why no transform applies. Nothing in it is for an agent to rewrite by hand.
  Automation: what is left to build          per transform (the ledger below): status, the consoles it is wired for,
                                             the ms it could remove in this game's scenes and the functions it would
                                             act on. A game is finished for the nativiser when this list is empty.
The ledger is the one table docs/NATIVISER.md's roadmap is built from; update both when a transform's status changes.

usage: py -3.12 port/tools/nativiser_priority.py rerender --json REPORT.JSON --out DIR [--native T,..] [--console C]
       renders REPORT.md again from a saved report.json (no run; the wait-loop rows need the C where it was made)

Nearest existing: nativiser_report.py - it measures and classes each tick; it is at its size cap, and this ledger is
shared with the roadmap, so the closing sections and the re-render live here.
"""
import argparse
import collections
import json
import pathlib

import nativiser_report as nr

CONSOLES = (("saturn", "Saturn SH-2"), ("dreamcast", "Dreamcast SH-4"), ("xbox360", "Xbox 360 PPC"), ("gamecube", "GameCube PPC"))
KITS = ("saturn", "dreamcast", "xbox360")  # consoles with a port kit (GameCube's translator C runs only in the judge)
# name, taxonomy row (NATIVISER.md section 3; M2 id), status (built / designed / not designed), wired per console
# (D: the report measures its class there, T: the transform exists there, J: its copies are judged as built), note
LEDGER = (
    ("direct_calls", "Call-path overhead, hot tiny callees (M2 T1)", "designed", {"saturn": "D", "dreamcast": "D", "xbox360": "D"},
     "constant-target calls; shares the call-dispatch pool with call_table (the profile does not split the two)"),
    ("call_table", "Call-path overhead (M2 T6)", "designed", {"saturn": "D", "dreamcast": "D", "xbox360": "D"},
     "indirect calls: one flat table in place of the per-call search"),
    ("reg_summaries", "Register and stack spills: registers (M2 T2)", "designed", {"saturn": "D", "dreamcast": "D", "xbox360": "D"}, ""),
    ("math_helpers", "Math helpers", "designed", {"saturn": "D", "xbox360": "D"},
     "per CPU: the SH-2 divider; PowerPC FPU helpers (fma_single) and the C library under them"),
    ("inline_accessors", "Memory-access overhead (M1 2a)", "designed", {"saturn": "D", "dreamcast": "D", "xbox360": "D"},
     "Dreamcast's accessors are already inline in the kit (tc_rt_inline.h); Xbox 360: the runtime helpers"),
    ("vector_native", "Math helpers: emulated vector instructions", "designed", {"xbox360": "D"}, "PowerPC VMX helpers (xv_*)"),
    ("frame_locals", "Register and stack spills: stack (M2 T4)", "designed", {"saturn": "D", "dreamcast": "D"},
     "the stack share of the memory helpers (r15-relative accesses in the C)"),
    ("wait_loops", "Idle / poll loops (M3)", "built", {"saturn": "DT", "dreamcast": "DT", "xbox360": "DT"},
     "only the Saturn kit has the wait primitive; proven by replay, no nativised judge"),
    ("ret_switch", "Internal returns (M1)", "built", {"dreamcast": "DTJ", "saturn": "D"}, ""),
    ("local_returns", "Internal returns (M2 T3)", "designed", {"dreamcast": "D", "saturn": "D"}, "after ret_switch: exit-only state sync"),
    ("o2", "Build (row 8)", "built", {"dreamcast": "TJ"}, "no class of its own: the compiler's share of translated time"),
    ("fpu_fold", "FPU mode switches (M2 T7)", "designed", {"dreamcast": ""}, "sh4_fschg has no class in the report yet"),
    ("inline_small", "Hot tiny callees (M2 T5)", "designed", {}, "only if LTCG leaves hot small callees after direct_calls"),
    ("copy_fill", "Copy / fill loops", "not designed", {}, "no detector yet"),
    ("translate", "Interpreter fallback", "built", {"saturn": "DT"}, "the translator and overlay translation, not a native switch"),
)
BY_NAME = {t[0]: t for t in LEDGER}
ROUTE = {"register_traffic": "reg_summaries", "runtime_helpers": "inline_accessors", "math_helper": "math_helpers",
         "vector_emulation": "vector_native", "wait_poll": "wait_loops", "interpreter": "translate"}
NO_CLASS = {"o2": KITS, "fpu_fold": ("dreamcast",)}  # listed per game while not on, with no measured ms
SKIP = ("pacing", "resume")  # waiting, and the state-load artefact (not the play path)
WHY = {"heavy": "genuine game logic: its C shows no waste kind a transform reads",
       "library": "C library or runtime calls under it: no transform replaces a library call",
       "native": "already native code (a kit replacement): no translated C for a transform",
       "hardware": "the kit's emulated chip access path: kit cost, not a nativiser transform",
       "time_model": "the kit's time-model counting: kit cost, not a nativiser transform",
       "system": "operating system and driver time: no guest code", "descheduled": "time Windows did not run the thread"}
TOP = 25


def wired(name):
    w = BY_NAME[name][3]
    return ", ".join(f"{label} {w.get(c) or '-'}" for c, label in CONSOLES)


def status(name, console, on):
    _n, _row, st, w, _note = BY_NAME[name]
    if st != "built":
        return st
    if name == "translate":
        return "built (translator)"
    if "T" not in w.get(console, ""):
        return "built for " + (", ".join(lab for c, lab in CONSOLES if "T" in w.get(c, "")) or "-") + f", not wired for {console}"
    return "built and on" if name in on else "built and off"


def routes(cls, f, on):
    """[(transform, share)] that would remove a class's ms in one function (call dispatch: one pool, two transforms)."""
    if cls == "call_dispatch":
        return [("direct_calls", 1.0), ("call_table", 1.0)]
    if cls == "return_dispatch":
        return [("local_returns" if "ret_switch" in on else "ret_switch", 1.0)]
    if cls == "memory_helpers":
        s = (f or {}).get("scan") or {}
        st = s.get("stack", 0) / s["accesses"] if s.get("accesses") else 0.0
        return [(t, v) for t, v in (("frame_locals", st), ("inline_accessors", 1.0 - st)) if v > 0]
    return [(ROUTE[cls], 1.0)] if cls in ROUTE else []


def critical(sc):
    """(functions, time outside any function, drawing split or None, unit) of the scene's critical path."""
    if "threads" in sc:
        t = next((x for x in sc["threads"] if x.get("slot") == 0), sc["threads"][0])
        return t["functions"], t["outside_ms"], t.get("drawing"), "frame"
    return sc["functions"], sc["outside_ms"], None, "tick"


def analyse(scenes, native_on=(), console=None, row_ms=0.01):
    """{left_alone: [row], to_build: [row], finished, console} over the report's scenes."""
    on, left = set(native_on or ()), []
    acc = {t[0]: {"ms": collections.Counter(), "fns": collections.Counter()} for t in LEDGER}
    cons = console or ("xbox360" if any("threads" in s for s in scenes.values()) else "saturn")
    for name, sc in scenes.items():
        funcs, outside, drawing, unit = critical(sc)
        kit = collections.Counter()

        def charge(c, v, f):  # -> the ms left alone (a transform that is on: what is left are its refusals)
            rs = routes(c, f, on)
            if not rs:
                return v, ""
            if all(status(t, cons, on) == "built and on" for t, _ in rs):
                return v, f"{rs[0][0]} is on: what is left are the sites it refused"
            for t, s in rs:
                if status(t, cons, on) != "built and on":
                    acc[t]["ms"][name] += v * s
                    if f:
                        acc[t]["fns"][f["addr"]] += v * s
            return 0.0, ""

        for f in funcs:
            rest, why = collections.Counter(), {}
            for c, v in f["ms"].items():
                if c in SKIP:
                    continue
                if c in ("hardware", "time_model"):
                    kit[c] += v
                    continue
                v2, w = charge(c, v, f)
                if v2:
                    rest[c] += v2
                    why[c] = w or WHY.get(c, "no transform reads this class")
            if sum(rest.values()) >= row_ms:
                c0 = max(rest, key=rest.get)
                ev = f.get("own_why") if c0 == "heavy" else ", ".join(f"{h} {v:.2f}" for h, v in (f.get("hosts") or [])[:2])
                left.append({"scene": name, "unit": unit, "what": f["addr"] + (f" ({f['overlay']})" if f.get("overlay") else ""),
                             "kind": "guest function", "ms": sum(rest.values()), "class": ", ".join(
                                 f"{nr.CLASSES[c][0] if c in nr.CLASSES else c} {v:.2f}" for c, v in rest.most_common(3)),
                             "why": why[c0] + (f" ({ev})" if ev else "")})
        parts = [(f"kit graphics: {p}", v, "graphics") for p, v in (drawing or {}).get("by_part", [])]
        for k, v in outside.items():
            if k in SKIP or (parts and k == "kit: graphics"):
                continue
            v2, w = charge(k, v, None) if k in ROUTE or k in nr.CLASSES else (v, "")
            if v2:
                parts.append((k, v2, k)) if not w else kit.update({k: v2})
        parts += [(nr.CLASSES[k][0] + " (kit)" if k in nr.CLASSES else k, v, k) for k, v in kit.items()]
        for what, v, key in parts:
            if v >= row_ms:
                left.append({"scene": name, "unit": unit, "what": what, "kind": "kit part" if key not in ("system", "descheduled")
                             else "system", "ms": v, "class": what, "why": WHY.get(key) or "the kit's emulation of the console "
                             "(emulated hardware): kit cost, not a nativiser transform"})
    left.sort(key=lambda r: -r["ms"])
    build = []
    for name, row, _st, _w, note in LEDGER:
        st, a = status(name, cons, on), acc[name]
        ms = {k: v for k, v in a["ms"].items() if v >= row_ms}
        if st == "built and on" or not (ms or (cons in NO_CLASS.get(name, ()))):
            continue
        build.append({"transform": name, "row": row, "status": st, "wired": wired(name), "ms": ms, "note": note,
                      "max_ms": max(ms.values()) if ms else None, "functions": [f for f, _ in a["fns"].most_common(6)]})
    build.sort(key=lambda r: -(r["max_ms"] if r["max_ms"] is not None else -1))
    return {"console": cons, "left_alone": left, "to_build": build, "finished": not build}


def summary(res):
    b, la = res["to_build"], res["left_alone"]
    head = (f"**Finished for the nativiser: {'yes' if res['finished'] else 'no'}.** "
            + (f"{len(b)} transform(s) left to build, the largest {b[0]['transform']} "
               + (f"({b[0]['max_ms']:.2f} ms in one scene)" if b[0]["max_ms"] is not None else "(not measured)") if b else
               "No transform is left to build for this game (\"Automation: what is left to build\" is empty)"))
    return head + (f". Top priority for performance (left alone): {la[0]['what']} {la[0]['ms']:.2f} ms a {la[0]['unit']} "
                   f"({la[0]['scene']}), {len(la)} rows." if la else ".")


def close(md, out, scenes, native_on, console):
    """The report's lines with the summary after its heading and the two sections appended; out["priority"] holds them."""
    res = out["priority"] = analyse(scenes, native_on, console)
    return md[:4] + [summary(res), ""] + md[4:] + render(res)


def render(res):
    """Markdown lines of the two closing sections."""
    md = ["## Top priority for performance (left alone)", "",
          "What no game-agnostic transform fixes, highest ms on the critical path first (the game thread: its ms are tick or "
          "frame time). It is listed and left alone: nothing here is for an agent to rewrite by hand (the user, 2026-11-25: "
          "\"I am happy for functions to be left alone, but noted as \"the top priority for performance\"\"). MAGNUS and "
          "laptop2 rank only.", "", "| # | scene | what | kind | ms | class | why no transform applies |", "|---|---|---|---|---|---|---|"]
    md += [f"| {i} | {r['scene']} | {r['what']} | {r['kind']} | {r['ms']:.2f} a {r['unit']} | {r['class']} | "
           f"{str(r['why']).replace('|', '/')[:240]} |" for i, r in enumerate(res["left_alone"][:TOP], 1)] or ["| - | - | none | - | - | - | - |"]
    md += ["", "## Automation: what is left to build", "",
           f"Per transform (the ledger in port/tools/nativiser_priority.py; console {res['console']}), ranked by the ms it would "
           "remove on the critical path. Wired: D the report measures its class there, T the transform exists there, J its "
           "copies are judged as built. The game is finished for the nativiser when this section is empty.", "",
           "| # | transform | taxonomy row | status | wired | ms it could remove | functions it would act on | note |",
           "|---|---|---|---|---|---|---|---|"]
    md += [f"| {i} | {r['transform']} | {r['row']} | {r['status']} | {r['wired']} | "
           + (", ".join(f"{k} {v:.2f}" for k, v in r["ms"].items()) or "not measured") + f" | {', '.join(r['functions']) or '-'} | "
           f"{r['note'] or '-'} |" for i, r in enumerate(res["to_build"], 1)] or ["None: finished for the nativiser."]
    return md + [""]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("rerender")
    r.add_argument("--json", required=True)
    r.add_argument("--out", required=True)
    r.add_argument("--native", default="", help="the game.json native list the run was made with (default none)")
    r.add_argument("--console", choices=[c for c, _ in CONSOLES])
    a = ap.parse_args(argv)
    data = json.loads(pathlib.Path(a.json).read_text(encoding="utf-8"))
    md, out = nr.report(data["scenes"], data.get("order_ms", 0.25), native_on=[t for t in a.native.split(",") if t],
                        console=a.console)
    if data.get("judge"):
        import nativiser_judge as nj  # noqa: E402
        out["judge"] = data["judge"]
        md += "\n" + nj.section(data["judge"])
    print(f"report: {nr.write_report(a.out, md, out)}")
    print(summary(out["priority"]))


if __name__ == "__main__":
    main()
