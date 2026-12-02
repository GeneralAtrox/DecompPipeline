"""Every sampled thread's time per frame, split by what the code is: the view that says what share of a frame a
translated-code transform (the nativiser) could reach, and what is drawing or waiting that it cannot.

Reads what base/perf.c writes (--perf-samples, --play-frames, the log's `perf:` lines) and the build's map (perf_map.py).
Per thread and in all, per shown frame inside a stretch of vertical blanks:
  translated game code, call dispatch, kernel and system-library calls, graphics (command translation, draw submission and
  the driver under it), present / waiting / idle, other translated-code runtime, C runtime and libraries, other Core and
  kit code, and time Windows did not run a ready thread.
Plus the guest functions by self and by inclusive time (from each thread's own call stack, perf_thread_stack), how many
functions hold 80% of translated time and how many of those have a PASS verdict, and the calls through the kit's call
lookup per frame (a kit's `perf: calls host thread ...` lines). Nothing here knows a game; the parts come from where
each function's source lives (perf_map.KIT_KINDS).

Nearest existing: port/tools/perf_report.py analyse - ranks the game thread and the thread showing frames only, by tier
and layer, with no per-thread part split, no inclusive time on other threads and no call counts; it is at the 400-line
cap, so the all-thread split lives here and perf.py's `threads` step calls it.
"""
import collections
import json
import pathlib
import re

import perf_report as pr
from perf_map import LIB, RAW, READABLE, Map

PARTS = (("translated", "translated game code"), ("dispatch", "call dispatch (lookup by address)"),
         ("system", "kernel and system-library calls"), ("graphics", "graphics: command translation, draw submission, driver"),
         ("waiting", "present, waiting and idle (thread blocked)"), ("runtime", "other translated-code runtime (memory, FPU)"),
         ("library", "C runtime and libraries (memcpy and the like)"), ("other", "other Core and kit code (sound, input, log)"),
         ("descheduled", "ready but not run by Windows"))
PRESENT = re.compile(r"present|swap|vblank|pace|sleep|show_wait", re.I)
SAMPLES_OF = re.compile(r"perf: (\d+) samples of thread (\d+) \(host thread (\d+)\)")
CALLS = re.compile(r"perf: calls host thread (\d+) entry ([0-9a-f]{8}): (\d+) translated, (\d+) imports, (\d+) library entries")
TICKS = re.compile(r"perf: sampled ticks (\d+) to (\d+)")


def part_of(e, in_system, busy):
    """Which part one sample is (e: perf_map entry of where the thread was, or of the exe function that made the system call)."""
    if not busy:
        return "waiting" if in_system else "descheduled"  # blocked in a wait, or ready but not run
    kind, tier = e.get("kind", ""), e.get("tier")
    if "call dispatch" in kind:
        return "dispatch"
    if "kernel and system" in kind:
        return "system"
    if "graphics" in kind:
        return "graphics"
    if PRESENT.search(e.get("name", "")):
        return "waiting"  # busy in present or a pacing spin: the frame's wait, not its work
    if tier in (RAW, READABLE):
        return "system" if in_system else "translated"
    if "translated-code runtime" in kind:
        return "runtime"
    if tier == LIB:
        return "library"
    return "other"


def log_info(path):
    """{host tid by sampler slot, call counts by host tid, the sampled tick range} from the log's `perf:` lines."""
    tid, calls, ticks = {}, {}, None
    text = pathlib.Path(path).read_text(encoding="utf-8", errors="replace") if path and pathlib.Path(path).exists() else ""
    for ln in text.splitlines():
        m = SAMPLES_OF.search(ln)
        if m:
            tid[int(m.group(2))] = int(m.group(3))
        m = CALLS.search(ln)
        if m:
            calls[int(m.group(1))] = {"entry": m.group(2), "translated": int(m.group(3)), "imports": int(m.group(4)),
                                      "library": int(m.group(5))}
        m = TICKS.search(ln)
        if m:
            ticks = (int(m.group(1)), int(m.group(2)))
    return tid, calls, ticks


def load_verdicts(path):
    """{guest address: verdict} from a translator verdict file ({addr: verdict}, {addr: {verdict: ...}}, a list of rows, or
    any of those under a "verdicts" or "functions" key, as state/translator_verdicts.json). None when there is no file."""
    if not path or not pathlib.Path(path).exists():
        return None
    d = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    for key in ("verdicts", "functions"):
        if isinstance(d, dict) and isinstance(d.get(key), (dict, list)):
            return load_verdicts_obj(d[key])
    return load_verdicts_obj(d)


def load_verdicts_obj(d):
    out = {}
    items = d.items() if isinstance(d, dict) else ((r.get("addr") or r.get("address"), r) for r in d)
    for k, v in items:
        try:
            a = int(str(k).replace("fn_", ""), 16)
        except (TypeError, ValueError):
            continue
        out[a] = (v.get("verdict") or v.get("status") or "") if isinstance(v, dict) else str(v)
    return out


def split(samples, frames, mp, v0=0, v1=1 << 31, log=None, verdicts=None, top=20):
    """samples: perf_report.read_samples(); frames: read_frames(); mp: perf_map.Map. The stretch is vertical blanks [v0, v1)."""
    rows = samples["rows"]
    busy = samples["busy"]
    size = samples.get("image_size") or 0x7ffffff0
    nframes = sum(1 for r in frames if v0 <= r["vblank"] < v1)
    if not nframes:
        return {"frames": 0}
    span = [r for r in frames if v0 <= r["vblank"] < v1]
    wall_ms = (span[-1]["t_us"] - span[0]["t_us"]) / 1000.0 if len(span) > 1 else 0.0
    by_thread = collections.defaultdict(list)
    for i, r in enumerate(rows):
        by_thread[r[3]].append(i)
    w = {}  # ms one sample of each thread stands for (the sampler takes every thread on each pass)
    for t, ix in by_thread.items():
        w[t] = (rows[ix[-1]][0] - rows[ix[0]][0]) / 1000.0 / (len(ix) - 1) if len(ix) > 1 else 0.0
    part_ms = collections.defaultdict(collections.Counter)
    self_ms, incl_ms, entry_seen = collections.Counter(), collections.Counter(), collections.defaultdict(collections.Counter)
    sys_under = collections.Counter()
    for i, (_t, _tick, vb, th, _sec, off, in_sys, stack) in enumerate(rows):
        if not v0 <= vb < v1:
            continue
        e = mp.at(off) if off < size else None
        e = e or {"name": "(outside the exe)", "tier": LIB, "kind": "system", "addr": None}
        p = part_of(e, in_sys, busy[i])
        part_ms[th][p] += w[th]
        if len(stack) < 48 and stack:
            entry_seen[th][stack[0]] += 1
        if p == "translated":
            self_ms[e["addr"] if e.get("addr") is not None else e["name"]] += w[th]
        if p in ("translated", "dispatch", "system", "runtime", "library", "graphics") and busy[i]:
            for a in set(stack):
                incl_ms[a] += w[th]
        if p in ("system", "graphics") and in_sys and stack:
            sys_under[stack[-1]] += w[th]
    tid, calls, ticks = log_info(log)
    threads = []
    for th in sorted(part_ms):
        entry = entry_seen[th].most_common(1)[0][0] if entry_seen[th] else None
        c = calls.get(tid.get(th, -1))
        row = {"slot": th, "name": "game thread" if th == 0 else "thread showing frames" if th == 1 else f"thread {th}",
               "host_tid": tid.get(th), "guest_entry": f"{entry:08x}" if entry is not None else (c or {}).get("entry"),
               "ms_per_frame": {k: part_ms[th][k] / nframes for k, _ in PARTS},
               "busy_ms_per_frame": sum(v for k, v in part_ms[th].items() if k not in ("waiting", "descheduled")) / nframes}
        threads.append(row)
    total = {k: sum(t["ms_per_frame"][k] for t in threads) for k, _ in PARTS}
    tr_total = sum(self_ms.values()) or 1.0
    ranked = sorted(((k, v) for k, v in self_ms.items()), key=lambda kv: -kv[1])
    acc, n80 = 0.0, 0
    for _k, v in ranked:
        if acc >= 0.8 * tr_total:
            break
        acc, n80 = acc + v, n80 + 1
    top80 = [k for k, _ in ranked[:n80] if isinstance(k, int)]
    judged = None
    if verdicts is not None:
        judged = {"of": len(top80), "with_verdict": sum(1 for a in top80 if a in verdicts),
                  "pass": sum(1 for a in top80 if str(verdicts.get(a, "")).upper() == "PASS"), "verdicts_in_file": len(verdicts),
                  "pass_in_file": sum(1 for v in verdicts.values() if str(v).upper() == "PASS")}
    name = lambda k: f"fn_{k:08x}" if isinstance(k, int) else str(k)  # noqa: E731
    all_calls = {k: sum(c[k] for c in calls.values()) for k in ("translated", "imports", "library")} if calls else None
    tick_span = ticks[1] - ticks[0] if ticks else None
    return {"vblanks": [v0, v1], "frames": nframes, "wall_ms_per_frame": wall_ms / nframes if wall_ms else None,
            "parts": [[k, label] for k, label in PARTS], "threads": threads, "all_threads_ms_per_frame": total,
            "game_thread": next((t for t in threads if t["slot"] == 0), None),
            "guest_self_ms_per_frame": [[name(k), v / nframes] for k, v in ranked[:top]],
            "guest_inclusive_ms_per_frame": [[name(k), v / nframes] for k, v in incl_ms.most_common(top)],
            "system_time_under_guest": [[name(k), v / nframes] for k, v in sys_under.most_common(8)],
            "translated_functions": len([k for k in self_ms if isinstance(k, int)]), "functions_for_80pct": n80,
            "judged_of_80pct": judged,
            "calls_whole_run": all_calls, "calls_ticks": list(ticks) if ticks else None,
            "calls_per_tick": {k: v / tick_span for k, v in all_calls.items()} if all_calls and tick_span else None,
            "calls_by_thread": calls}


def text(s, title=""):
    """A short Markdown view of one split."""
    if not s.get("frames"):
        return f"## {title}\n\nNo frames in the stretch.\n"
    out = [f"## {title}", "", f"Vertical blanks {s['vblanks'][0]}..{s['vblanks'][1]}, {s['frames']} frames"
           + (f", {s['wall_ms_per_frame']:.2f} ms a frame on the wall clock" if s.get("wall_ms_per_frame") else "") + ".", "",
           "| Part | Game thread ms/frame | All threads ms/frame |", "|---|---|---|"]
    g = s["game_thread"]["ms_per_frame"] if s.get("game_thread") else {}
    for k, label in s["parts"]:
        out.append(f"| {label} | {g.get(k, 0):.2f} | {s['all_threads_ms_per_frame'][k]:.2f} |")
    out += ["", "| Thread | Entry | Busy ms/frame | Translated | Dispatch | System | Graphics | Waiting |", "|---|---|---|---|---|---|---|---|"]
    for t in s["threads"]:
        m = t["ms_per_frame"]
        out.append(f"| {t['name']} | {t['guest_entry'] or ''} | {t['busy_ms_per_frame']:.2f} | {m['translated']:.2f} | {m['dispatch']:.2f} "
                   f"| {m['system']:.2f} | {m['graphics']:.2f} | {m['waiting']:.2f} |")
    out += ["", "Guest functions by self ms/frame: " + ", ".join(f"{n} {v:.2f}" for n, v in s["guest_self_ms_per_frame"]),
            "", "By inclusive ms/frame: " + ", ".join(f"{n} {v:.2f}" for n, v in s["guest_inclusive_ms_per_frame"]),
            "", f"Translated functions seen: {s['translated_functions']}; {s['functions_for_80pct']} hold 80% of translated time."]
    if s.get("judged_of_80pct"):
        j = s["judged_of_80pct"]
        out.append(f"Of those {j['of']}: {j['with_verdict']} have a verdict, {j['pass']} PASS.")
    if s.get("calls_per_tick"):
        c = s["calls_per_tick"]
        out.append(f"Calls through the lookup per tick (whole sampled stretch): {c['translated']:.0f} translated, "
                   f"{c['imports']:.0f} imports, {c['library']:.0f} library entries.")
    return "\n".join(out) + "\n"


def do_threads(a, out):
    """perf.py threads: --a BUILD --exe EXE --run RUN [--stretch NAME:V0:V1 ...] [--verdicts FILE] --out DIR."""
    run = pathlib.Path(a.run)
    samples = pr.read_samples(run.with_name(run.name + ".samples.bin"))
    frames = pr.read_frames(run.with_name(run.name + ".frames.csv"))
    mp, verdicts = Map((pathlib.Path(a.a) / a.exe).with_suffix(".map")), load_verdicts(a.verdicts)
    rep, md = {}, []
    for st in a.stretch or ["all:0:2147483647"]:
        name, v0, v1 = st.rsplit(":", 2)
        rep[name] = split(samples, frames, mp, int(v0), int(v1), run.with_name(run.name + ".log"), verdicts)
        md.append(text(rep[name], name))
    (out / f"threads-{run.name}.json").write_text(json.dumps(rep, indent=1), encoding="utf-8")
    (out / f"threads-{run.name}.md").write_text("\n".join(md), encoding="utf-8")
    print(f"threads: {out / f'threads-{run.name}.md'}")
    return rep
