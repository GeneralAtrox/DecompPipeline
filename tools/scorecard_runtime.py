"""Gate 6 of tools/scorecard.py (docs/DEFINITION_OF_DONE.md, docs/RUNTIME_TARGET.md): does a console's reference game run at
60 fps at 2560x1600 (the bar since 2026-11-24; 144 fps is the later aim, an info row) with no emulated hardware in its
default play path. Not a tool itself; it only reads.

Two sources, each "unmeasured" until it exists (and an unmeasured check never turns the gate green):
- the game log's session summary and verdict, the last lines a play session writes (rule point 5 of RUNTIME_TARGET.md),
  read from the launcher's own data folder (spec: consoles.KEY.runtime.logs, relative to the projects folder):
      play summary: shown_fps 143.9 output 2560x1600 frames 8640 tick_ms 1.10/2.30/9.10 draw_ms 2.00/3.10/12.00 frame_ms 6.90/7.20/14.00 make_ms 1.90/5.10/12.00
      play verdict: pass at 60 fps make_ms p99 5.10 (bar 16.67) late 1 of 8600 shown (0.12 per 1000 of 60 slots, bar 1); 144 aim met: make_ms p99 (aim 6.67) late 4 (0.47 per 1000 of 144 slots, aim 1); loading 40 shown 9 late machine LAPTOP-NAME
  the times are median/99th percentile/worst, in milliseconds. The bar (60 fps) is two checks: make p99
  (thresholds.runtime.make_p99_ms, 16.67) and missed slots of 60 per 1,000 shown frames (late_per_1000), loading screens
  left out. The 144 aim (aim_make_p99_ms 6.67, slots of 144) is a fifth row, info only. The kit's line before 2026-11-24
  (VERDICT_OLD: "make_ms p99 P (bar 6.67) late L of N shown (R per 1000, bar 1)", L in slots of 144) is still read until
  each game's exe is rebuilt: its p99 is judged against the bar, and its 144-slot count passes the late check when it is
  within the bar (a missed slot of 60 is always one of 144 too); over it, the late check is unmeasured, asking for a
  rebuild. Shown-frame spacing is not a check: under the 144 cap it can't go below 6.94 ms. A session counts only at the target output
  size and with at least spec thresholds.runtime.min_frames shown frames; the gate takes the worst session of the logs
  kept (the heaviest section is what the target names), and a session without the figures (a log older than the bar)
  leaves the check unmeasured. Only sessions whose verdict names the user's laptop count (target_machine: the spec
  has only a label, thresholds.runtime.machine; the computer name is set on the machine that runs the scorecard): the
  build boxes compare builds, and their sessions leave the checks unmeasured, never failed.
- the "Emulated layers in the play path" table of RUNTIME_TARGET.md: a layer of this console (spec: runtime.layers) is
  open unless its Status starts with one of thresholds.runtime.layer_done. game.json has no per-game switch for a
  layer yet; when one exists this is where it is read.
- the "Aspect-ratio proof per game" table of RUNTIME_TARGET.md ("Any aspect ratio"): the reference game's row must list all of
  thresholds.runtime.aspect_shapes, say Yes for default on and for gameplay identical (replay, wide view on and off), and
  name evidence paths (relative to the checkout) that exist. No row is unmeasured; a row that falls short fails; nothing
  else can make the check green.
Nearest existing: scorecard_data.py - its readers cover workspaces' state files and the checkout's tools; none reads a
port's play logs or a markdown table.
"""
import glob
import json
import os
import pathlib
import re

from scorecard_data import at_least, at_most, check, unmeasured

LINE = "play summary:"
SUMMARY = re.compile(r"play summary: shown_fps ([\d.]+) output (\d+)x(\d+) frames (\d+)((?: \w+_ms [\d.]+/[\d.]+/[\d.]+)+)")
VERDICT = re.compile(r"play verdict: (pass|fail|none) at (\d+) fps make_ms p99 ([\d.]+) \(bar [\d.]+\) late (\d+) of (\d+) shown "
                     r"\([\d.]+ per 1000 of \d+ slots, bar [\d.]+\); (\d+) aim (met|not met): make_ms p99 \(aim [\d.]+\) "
                     r"late (\d+) \([\d.]+ per 1000 of \d+ slots, aim [\d.]+\); loading (\d+) shown (\d+) late(?: machine (\S+))?")
# the kit's line before 2026-11-24 (one late count, of 144 slots); live exes write it until their next rebuild
VERDICT_OLD = re.compile(r"play verdict: (pass|fail|none) make_ms p99 ([\d.]+) \(bar [\d.]+\) late (\d+) of (\d+) shown "
                         r"\([\d.]+ per 1000, bar [\d.]+\) loading (\d+) shown (\d+) late(?: machine (\S+))?")
TABLE_HEAD = "## Emulated layers in the play path"
ASPECT_HEAD = "### Aspect-ratio proof per game"
MACHINE_ENV = "DP_TARGET_MACHINE"


def target_machine(th, tool):
    """The computer name of the user's laptop, the only machine whose sessions pass or fail. The tracked spec names it only
    by a label (thresholds.runtime.machine), so no computer name is published: the name is DP_TARGET_MACHINE, else the
    checkout's git-ignored machines.local.json "target_machine", else the label itself. Not config.local.json: the judge's
    stamp hashes the whole config (core/verdict_memo), and a machine's name must not change it."""
    name = os.environ.get(MACHINE_ENV, "").strip()
    if not name:
        try:
            name = str(json.loads((pathlib.Path(tool) / "machines.local.json").read_text(encoding="utf-8")).get("target_machine") or "")
        except (OSError, ValueError, AttributeError):
            name = ""
    return name.strip() or th["machine"]


def parse_summary(text):
    """The last session summary in `text` as {"fps", "w", "h", "frames", "tick_ms": (median, p99, worst), ...}, or None;
    with the last verdict line's "verdict", "late" (slots of the bar, 60), "late144", "judged", "shown_loading", "late_loading",
    "machine", "bar_fps", "aim_fps" and "aim" (met / not met) when there is one; an old line (VERDICT_OLD) gives "old_line"
    and "late144" but no "late"."""
    found = SUMMARY.findall(text)
    if not found:
        return None
    fps, w, h, frames, times = found[-1]
    out = {"fps": float(fps), "w": int(w), "h": int(h), "frames": int(frames)}
    for name, m, p, x in re.findall(r"(\w+_ms) ([\d.]+)/([\d.]+)/([\d.]+)", times):
        out[name] = (float(m), float(p), float(x))
    v = [(m.start(), m, True) for m in VERDICT.finditer(text)] + [(m.start(), m, False) for m in VERDICT_OLD.finditer(text)]
    if v:
        _, m, new = max(v, key=lambda x: x[0])
        if new:
            verdict, bar_fps, _, late, judged, aim_fps, aim, late144, shown_l, late_l, machine = m.groups()
            out.update(late=int(late), bar_fps=int(bar_fps), aim_fps=int(aim_fps), aim=aim)
        else:
            verdict, _, late144, judged, shown_l, late_l, machine = m.groups()
            out["old_line"] = True
        out.update(verdict=verdict, late144=int(late144), judged=int(judged), shown_loading=int(shown_l),
                   late_loading=int(late_l), machine=machine or None)
    return out


def sessions(projects_dir, patterns):
    """[(file, summary)] for the logs matching `patterns` (relative to projects_dir) that carry a summary."""
    out = []
    for pat in patterns:
        for f in sorted(glob.glob(str(pathlib.Path(projects_dir) / pat))):
            try:
                s = parse_summary(pathlib.Path(f).read_text(encoding="utf-8", errors="replace"))
            except OSError:
                continue
            if s:
                out.append((f, s))
    return out


def layer_rows(doc):
    """[(layer, where, cost, status)] of the emulated-layers table in RUNTIME_TARGET.md's text."""
    if TABLE_HEAD not in doc:
        return []
    rows = []
    for ln in doc.split(TABLE_HEAD, 1)[1].splitlines():
        if ln.startswith("## "):
            break
        cells = [c.strip() for c in ln.strip().strip("|").split("|")] if ln.startswith("|") else []
        if len(cells) == 4 and cells[0] not in ("Layer",) and not set(cells[0]) <= set("-: "):
            rows.append(tuple(cells))
    return rows


def layers_check(doc, keys, done):
    name = "emulated layers in the default play path"
    mine = [r for r in layer_rows(doc or "") if any(k in r[0] for k in keys)]
    if not mine:
        return unmeasured(name, "no row for this console in docs/RUNTIME_TARGET.md's emulated-layers table", "0")
    if all(r[1].startswith("No port kit") for r in mine):
        return unmeasured(name, "no port kit for this console yet (docs/RUNTIME_TARGET.md)", "0")
    open_ = [r[0] for r in mine if not r[3].startswith(tuple(done)) and not r[1].startswith("No port kit")]
    return check(name, "fail" if open_ else "pass", len(open_), "0",
                 "docs/RUNTIME_TARGET.md table" + (": " + "; ".join(open_) if open_ else ""))


def aspect_rows(doc):
    """[(game, shapes, default_on, gameplay_identical, evidence)] of the aspect-ratio proof table in RUNTIME_TARGET.md's text."""
    if ASPECT_HEAD not in doc:
        return []
    rows = []
    for ln in doc.split(ASPECT_HEAD, 1)[1].splitlines():
        if ln.startswith("#"):
            break
        cells = [c.strip() for c in ln.strip().strip("|").split("|")] if ln.startswith("|") else []
        if len(cells) == 5 and cells[0] != "Game" and not set(cells[0]) <= set("-: "):
            rows.append(tuple(cells))
    return rows


def aspect_check(doc, game, shapes, tool):
    """Never green without a proof: a row for the game that lists every shape, says default on and gameplay identical, and
    names evidence (paths in `tool`, comma separated) that all exist. A row that falls short fails; no row is unmeasured."""
    name = "any aspect ratio, on by default"
    target = "yes, at " + ", ".join(shapes)
    mine = [r for r in aspect_rows(doc or "") if game and game.lower() in r[0].lower()]
    if not mine:
        return unmeasured(name, f"no row for {game or 'a reference game'} in docs/RUNTIME_TARGET.md's aspect-ratio proof table"
                          if game else "no reference game for this console", target)
    _, seen, default_on, same, evidence = mine[0]
    have = {s.strip().lower() for s in re.split(r"[,;]", seen)}
    lacking = [f"shape {s}" for s in shapes if s.lower() not in have]
    lacking += [w for w, v in (("not on by default", default_on), ("gameplay not shown identical", same)) if not v.lower().startswith("yes")]
    paths = [e.strip("` ") for e in re.split(r"[,;]", evidence) if e.strip("` ")]
    gone = [p for p in paths if not (pathlib.Path(tool) / p).is_file()]  # a folder that exists shows nothing
    lacking += ["no evidence path"] if not paths else [f"evidence missing: {p}" for p in gone]
    return check(name, "fail" if lacking else "pass", len(shapes) - sum(1 for s in shapes if s.lower() not in have), target,
                 f"{game}, docs/RUNTIME_TARGET.md proof table" + (": " + "; ".join(lacking) if lacking else ""))


def gate_runtime(spec, con, projects_dir, tool):
    th = spec["thresholds"]["runtime"]
    rt = con.get("runtime") or {}
    pats = rt.get("logs") or []
    ref = rt.get("reference") or "a reference game"
    found = sessions(projects_dir, pats)
    want = f"{th['width']}x{th['height']}"
    good = [(f, s) for f, s in found if s["w"] * s["h"] >= th["width"] * th["height"] and s["frames"] >= th["min_frames"]]
    mine = target_machine(th, tool).lower()  # the user's laptop: the only machine whose sessions pass or fail
    elsewhere = sorted({s.get("machine") or "a machine not named" for _, s in good if (s.get("machine") or "").lower() != mine})
    good = [(f, s) for f, s in good if (s.get("machine") or "").lower() == mine]
    names = ["frame making time, 99th percentile", "late frames: 60 slots missed per 1,000 shown"]
    aim_name = "144 fps aim (information, not the bar)"
    if not good:
        why = (f"no '{LINE}' line yet in {', '.join(pats) or 'any log (the spec names none for this console)'}: the kit writes it at "
               f"the end of a play session" if not found else
               f"no session at {want} from {th['machine']} (the user's laptop, the only machine that passes or fails): "
               f"{', '.join(elsewhere)} compare builds only" if elsewhere else
               f"{len(found)} session(s) in the logs, none at {want} with {th['min_frames']}+ frames: "
               + "; ".join(f"{s['w']}x{s['h']} {s['frames']} frames {s['fps']} fps" for _, s in found[:3]))
        out = [unmeasured(names[0], why, f"<= {th['make_p99_ms']} ms"),
               unmeasured(names[1], why, f"<= {th['late_per_1000']} per 1000")]
        aim = check(aim_name, "info", None, f"<= {th['aim_make_p99_ms']} ms, <= {th['aim_late_per_1000']} per 1000", why)
    else:
        src = f"{ref}: {len(good)} session(s) at {want}, the worst counts"
        make = [s["make_ms"][1] for _, s in good if "make_ms" in s]
        make = max(make) if len(make) == len(good) else None
        judged = [s for _, s in good if s.get("judged")]
        late = [1000.0 * s["late"] / s["judged"] for s in judged if "late" in s]
        old = [1000.0 * s["late144"] / s["judged"] for s in judged if s.get("old_line")]  # slots of 144, >= slots of 60
        late144 = [1000.0 * s["late144"] / s["judged"] for s in judged]
        out = [at_most(names[0], make, th["make_p99_ms"], src + "; make_ms p99", " ms")]
        if old and max(old) > th["late_per_1000"]:
            out.append(unmeasured(names[1], f"{len(old)} session(s) wrote the verdict line from before 2026-11-24, which counts "
                                  f"slots of 144 only ({max(old):.2f} per 1000): rebuild the game to count slots of 60",
                                  f"<= {th['late_per_1000']} per 1000"))
        else:
            out.append(at_most(names[1], max(late + old) if len(late) + len(old) == len(good) else None, th["late_per_1000"],
                               src + "; play verdict, loading screens left out"
                               + (f"; {len(old)} old line(s) from before 2026-11-24: their 144-slot count, never below the "
                                  "60-slot one" if old else ""), " per 1000"))
        met = (make is not None and make <= th["aim_make_p99_ms"] and len(late144) == len(good)
               and max(late144) <= th["aim_late_per_1000"])
        aim = check(aim_name, "info", "met" if met else "not met",
                    f"<= {th['aim_make_p99_ms']} ms, <= {th['aim_late_per_1000']} per 1000",
                    src + (f"; p99 {make} ms against {th['aim_make_p99_ms']} ms" if make is not None else "")
                    + (f"; late {max(late144):.2f} per 1000 of 144 slots" if len(late144) == len(good) else ""))
    doc = (pathlib.Path(tool) / "docs" / "RUNTIME_TARGET.md")
    text = doc.read_text(encoding="utf-8") if doc.is_file() else None
    out.append(layers_check(text, rt.get("layers") or [], th["layer_done"]) if text is not None else
               unmeasured("emulated layers in the default play path", "docs/RUNTIME_TARGET.md not found", "0"))
    out.append(aspect_check(text, rt.get("reference"), th["aspect_shapes"], tool) if text is not None else
               unmeasured("any aspect ratio, on by default", "docs/RUNTIME_TARGET.md not found", "yes"))
    out.append(aim)  # last, info: never colours the gate
    return out
