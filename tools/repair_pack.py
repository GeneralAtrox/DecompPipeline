"""A repair pack: the smallest self-contained set of files that lets an agent reproduce and fix a game's translator failures on a laptop,
with the server switched off. Made at the end of a game's conversion (the gaps stage, tools/AutoOnboard/onboard_gaps.Gaps.run) into
<game>/.work/repair-pack/, which Bring back carries with the rest of .work and the bucket's results.zip includes.

usage: py -3.12 tools/repair_pack.py GAME_DIR [--out DIR] [--per-cause 5] [--causes 8] [--cap-mb 20]     (read-only on the game)

What goes in (a mini workspace, ws/, that `decomp.py --project <pack>/ws ...` accepts as a project):
  once per game  project.json, the game's main binary (when <= 8 MB), the small state files the judge and translator read
                 (function_bodies.txt, code_ranges.txt, fpscr_sz_entry.json, fr0_results.txt, switch_tables.tsv, catalog_overrides.txt ...)
  per function   harness/ADDR/* (meta.json, vectors.txt, expected.txt, oracle_summary.json), packets/ADDR/* (asm.txt, ghidra.c, meta.json),
                 runs/ADDR/translated/work.c and check.json when the translator wrote C (the judge's own failure record: stage, lint,
                 build, failing vector ids, first differences with expected and got), and functions/ADDR.json (cause, group, the tsv row).
  which          the top causes of each group in this game (batch_groups.group_of), up to --per-cause example functions each, the smallest
                 first, one per cause in rank order before any cause gets a second; stops at --cap-mb in all (counted before copying).
pack.json lists the causes, their examples, what was left out and why, and the commands. It holds no time stamp, so a second build of the
same results is byte-identical (Bring back compares by digest and refuses a changed folder).
Local commands (a judge needs the Visual Studio toolchain on that machine; none runs here):
  same C again   py -3.12 decomp.py --project <pack>/ws check ADDR --work <pack>/ws/runs/ADDR/translated/work.c
  re-translate   py -3.12 tools/bounded.py 900 py -3.12 tools/translate_backlog.py --project <pack>/ws --only ADDR --json OUT.json
  no test inputs py -3.12 decomp.py --project <pack>/ws prepare ADDR     (needs Ghidra and the game's Ghidra project: not in the pack)
Nearest existing: tools/AutoOnboard/onboard_s3results.py (packs a game's small records for the bucket: no function's C, packet or harness, no
choice by cause) and onboard_bring.py (carries the whole lean workspace, gigabytes a game) - neither selects what one repair needs.
"""
import argparse
import json
import pathlib
import shutil
import sys

TOOLS = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(TOOLS)]
import batch_groups as BG  # noqa: E402

MB = 1 << 20
BINARY_MAX = 8 * MB
STATE_FILES = ("function_bodies.txt", "code_ranges.txt", "fpscr_sz_entry.json", "fr0_results.txt", "switch_tables.tsv", "catalog_overrides.txt",
               "run_functions.tsv", "pool_functions.tsv", "dead_functions.tsv", "orphan_functions.tsv", "jumpin_functions.tsv",
               "pruned_functions.tsv", "game_setup.json", "vectors.json")
COMMANDS = {
    "same_c": "py -3.12 decomp.py --project {pack}/ws check {addr} --work {pack}/ws/runs/{addr}/translated/work.c",
    "retranslate": "py -3.12 tools/bounded.py 900 py -3.12 tools/translate_backlog.py --project {pack}/ws --only {addr} --json {pack}/retry_{addr}.json",
    "prepare": "py -3.12 decomp.py --project {pack}/ws prepare {addr}",
}


def tree_size(p):
    p = pathlib.Path(p)
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) if p.is_dir() else (p.stat().st_size if p.is_file() else 0)


def rows(ws):
    """{addr: [verdict, stage, harness, why]}: the newest translate row of each function (the tsv judge rows)."""
    out, f = {}, pathlib.Path(ws) / "state" / "wave_game_translate.tsv"
    for line in f.read_text(encoding="utf-8", errors="replace").splitlines() if f.is_file() else []:
        p = line.split("\t")
        if len(p) >= 5:
            out[p[0]] = p[1:5]
    return out


def sources(ws, addr):
    """[(source path, relative path in the pack's ws)] for one function: every file the judge and the translator read for it."""
    ws, out = pathlib.Path(ws), []
    for d in ("harness", "packets"):
        for f in sorted((ws / d / addr).rglob("*")) if (ws / d / addr).is_dir() else []:
            if f.is_file():
                out.append((f, f.relative_to(ws).as_posix()))
    for n in ("work.c", "check.json"):
        f = ws / "runs" / addr / "translated" / n
        if f.is_file():
            out.append((f, f.relative_to(ws).as_posix()))
    return out


def failure(ws, addr, row):
    """The judge's own failure detail for functions/ADDR.json: its row and check.json's stage, lint, build, failing ids, first differences."""
    rec = {"tsv_row": dict(zip(("verdict", "stage", "harness", "why"), row))} if row else {}
    try:
        c = json.loads((pathlib.Path(ws) / "runs" / addr / "translated" / "check.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return rec
    rec["judge"] = {"verdict": c.get("verdict"), "stage": c.get("stage"), "lint": [str(x)[:600] for x in (c.get("lint") or [])[:3]],
                    "build": [str(x)[:600] for x in (c.get("build") or [])[:3]], "failing": c.get("failing"), "total": c.get("total"),
                    "failing_ids": {k: (v.get("failing_ids") or [])[:20] for k, v in (c.get("vectors") or {}).items() if isinstance(v, dict)},
                    "first_diffs": [{"vector": d.get("vector"), "inputs": str(d.get("inputs"))[:300], "diffs": [str(x)[:300] for x in (d.get("diffs") or [])[:5]]}
                                    for d in (c.get("first_diffs") or [])[:5]]}
    return rec


def select(ws, outs, per_cause, causes, budget):
    """(chosen [(group, cause, [addr...], total in game)], left_out [text]): the top `causes` of each group, examples smallest first, one
    per cause in rank order per round, while the bytes still fit in budget."""
    by = {}
    for a, (kind, why) in outs.items():
        if kind != "translated":
            by.setdefault((BG.group_of(why), why), []).append(a)
    chosen, left = [], []
    for key, _, _ in BG.GROUPS[:3]:  # not "other": a PASS on a stale harness needs no repair
        ranked = sorted(((w, a) for (g, w), a in by.items() if g == key), key=lambda x: (-len(x[1]), x[0]))
        chosen += [[key, w, sorted(a, key=lambda x: (sum(f.stat().st_size for f, _ in sources(ws, x)), x)), len(a), []] for w, a in ranked[:causes]]
        left += ["%s: %d further cause(s) not packed (only the top %d per group)" % (BG.TITLE[key], len(ranked) - causes, causes)] if len(ranked) > causes else []
    used, taken = 0, set()
    for rnd in range(per_cause):
        for c in chosen:
            cand = [a for a in c[2] if a not in taken][:1]
            for a in cand:
                size = sum(f.stat().st_size for f, _ in sources(ws, a))
                if used + size > budget:
                    left.append("%s: %s not packed (%.1f MB would pass the cap)" % (c[1][:60], a, size / MB))
                    c[2].remove(a)
                    continue
                used, taken = used + size, taken | {a}
                c[4].append(a)
    return [(g, w, ex, n) for g, w, _, n, ex in chosen if ex], left, used


def pack_one(ws, wsdir, out, per_cause, causes, room):
    """Packs one workspace into out/<wsdir>. Returns (files, funcs {addr: record}, picked, notes, bytes used, binary_in_pack, scope, project.json)."""
    import batch_summary as B
    ws = pathlib.Path(ws)
    n, outs = B.functions(ws)
    notes, shared = [], []
    proj = json.loads((ws / "project.json").read_text(encoding="utf-8"))
    binary = ws / proj.get("binary", "")
    if proj.get("binary") and binary.is_file() and binary.stat().st_size <= BINARY_MAX:
        shared.append((binary, proj["binary"]))
    else:
        notes.append("the main binary (%s) is not in the pack (%s): copy it from the game's disc folder to %s/%s before re-translating" % (
            proj.get("binary"), "over %d MB" % (BINARY_MAX // MB) if binary.is_file() else "not found", wsdir, proj.get("binary")))
    shared += [(ws / "project.json", "project.json")] + [(ws / "state" / s, "state/" + s) for s in STATE_FILES if (ws / "state" / s).is_file()]
    base = sum(f.stat().st_size for f, _ in shared)
    picked, left, used = select(ws, outs, per_cause, causes, max(room - base, 0))
    notes += left
    rv, files = rows(ws), 0
    for src, rel in shared + [s for _, _, ex, _ in picked for a in ex for s in sources(ws, a)]:
        dst = out / wsdir / rel
        if not dst.exists():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dst)
            files += 1
    funcs = {}
    for g, why, ex, total in picked:
        for a in ex:
            funcs[a] = dict(group=g, cause=why, **failure(ws, a, rv.get(a)))
            (out / wsdir / "functions").mkdir(parents=True, exist_ok=True)
            (out / wsdir / "functions" / (a + ".json")).write_text(json.dumps(funcs[a], indent=1), encoding="utf-8")
    return files, funcs, picked, notes, base + used, any(r == proj.get("binary") for _, r in shared), n, proj


def build(project, out=None, per_cause=5, causes=8, cap=20 * MB):
    """Makes <project>/.work/repair-pack (or out). Returns {"files", "bytes", "functions", "causes", "dir", "notes"}.
    A Dreamcast game with several programs gets one mini workspace each (ws for the boot file, ws@NAME for the others, the list
    batch_summary.program_workspaces gives), sharing the one size cap; a one-program game is packed exactly as before."""
    import batch_summary as B
    game, ws = B.resolve(project)
    assert ws, "no workspace under %s" % project
    out = pathlib.Path(out or pathlib.Path(game or project) / ".work" / "repair-pack")
    parts = B.program_workspaces(game, ws)
    if out.exists():
        shutil.rmtree(out)
    notes, files, nfuncs, nscope, used, causes_out, binary_in, name = [], 0, 0, 0, 0, [], False, None
    for suffix, w in parts:
        wsdir = "ws" + suffix
        f, funcs, picked, nt, u, bin_in, n, proj = pack_one(w, wsdir, out, per_cause, causes, max(cap - used, 0))
        files, nfuncs, nscope, used = files + f, nfuncs + len(funcs), nscope + (n or 0), used + u
        notes += nt
        if not suffix:
            binary_in, name = bin_in, proj.get("name")
        name = name or proj.get("name")
        causes_out += [dict({"group": g, "cause": c, "functions_in_game": t, "examples": ex}, **({"workspace": wsdir} if len(parts) > 1 else {}))
                       for g, c, ex, t in picked]
    man = {"game": (name or pathlib.Path(project).name), "scope": nscope, "binary_in_pack": binary_in,
           "causes": causes_out, "commands": COMMANDS, "notes": notes}
    if len(parts) > 1:
        man["workspaces"] = ["ws" + sfx for sfx, _ in parts]
    (out / "pack.json").write_text(json.dumps(man, indent=1), encoding="utf-8")
    total = tree_size(out)
    assert total <= cap + 1 * MB * len(parts), "repair pack %d bytes is over the cap %d" % (total, cap)  # the manifest and records are the only extra
    return {"files": files + nfuncs + 1, "bytes": total, "functions": nfuncs, "causes": len(causes_out), "dir": str(out), "notes": notes}


def build_safe(project):
    """For the gaps stage: never raises (a pack that could not be made must not fail the stage). One short sentence."""
    try:
        r = build(project)
        return "repair pack: %d functions of %d causes, %.1f MB, %s" % (r["functions"], r["causes"], r["bytes"] / MB, r["dir"])
    except Exception as e:  # noqa: BLE001 - see the docstring
        return "repair pack not made: %s" % str(e)[:160]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("game")
    ap.add_argument("--out")
    ap.add_argument("--per-cause", type=int, default=5)
    ap.add_argument("--causes", type=int, default=8)
    ap.add_argument("--cap-mb", type=int, default=20)
    a = ap.parse_args(argv)
    r = build(a.game, a.out, a.per_cause, a.causes, a.cap_mb * MB)
    print(json.dumps({k: v for k, v in r.items() if k != "notes"}), *r["notes"][:10], sep="\n")


if __name__ == "__main__":
    main()
