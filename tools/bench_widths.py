"""Raw C worker widths compared fairly: tools/bench_rawc.py at several Ghidra slot and judge job counts, each width on
the same fixed sample of functions, each in a fresh copy of the workspace (no harness, no matched C, no ledger, no
memo), after one warm-up prepare outside the sample; plus bench_rawc's warm-up and prepare-error helpers.

usage: py -3.12 tools/bench_widths.py --project WS [--widths 4x4,7x8] [--sample @FILE] [--prepare-s 240] [--judge-s 90]
           [--kill-s 120] [-- MORE bench_rawc.py ARGS]
  --widths  SLOTSxJOBS,...  in this order; the first width draws the sample (bench_rawc's seeded draw) unless --sample
            names one, and every later width gets that same list (sample.txt of the first run)
Prints one line per width (functions, prepare and judge wall, functions/min, prepare states, errors with their first
reason, CPU) and the bench.json of each; each run is bounded (prepare-s + judge-s + kill-s + SETUP_S).
Why: the earlier width comparison ran the route itself at each width, and the later widths found only the functions
the first had not finished, so it measured different work; and on AWS every prepare of one run ended "error" with no
reason shown.

  py -3.12 tools/bench_widths.py _toolchain WS    (bench_rawc's child: tools/prepare_halt.warm in WS)

Nearest existing: tools/bench_rawc.py - one width per run, sample drawn per run; this repeats it with one sample.
tools/prepare_halt.warm - the toolchain caches before a stamp is held, called the same way tools/wave_game.py does.
"""
import json
import os
import pathlib
import subprocess
import sys
import time

TOOL = pathlib.Path(__file__).resolve().parents[1]
PY = sys.executable
SETUP_S = 900  # a run's copy, warm-up and runner replays beside its prepare and judge limits


def errors(tsv):
    """{reason kind: {"n", "first"}} of a prepare.tsv's error and timeout rows (kind: the detail up to its first ':',
    or its 'not tried: X' cause), so a run whose prepares all failed says why."""
    out = {}
    try:
        rows = pathlib.Path(tsv).read_text(encoding="utf-8").splitlines()
    except OSError:
        return {"(no prepare.tsv)": {"n": 0, "first": "prepare_list wrote no rows: see run.log"}}
    head = rows[0].split("\t") if rows else []
    for ln in rows[1:]:
        r = dict(zip(head, ln.split("\t")))
        if r.get("state") not in ("error", "timeout"):
            continue
        d = r.get("detail", "") or "(no detail)"
        kind = d.split(":")[0].strip() if not d.startswith("not tried:") else "not tried: " + d[10:].split(":")[0].strip()
        e = out.setdefault(f"{r['state']} {kind}"[:80], {"n": 0, "first": d[:300]})
        e["n"] += 1
    return out


def own_projects(*roots):
    """Make every Ghidra project copy under roots owned by the current user: a copied project made under another
    Windows user refuses to open (NotOwnerException). Rewrites OWNER in each *.rep/project.prp; asserts it for any
    .rep folder found. Copies only, never the source workspace."""
    import getpass
    import re
    me = getpass.getuser()
    for root in roots:
        for rep in pathlib.Path(root).rglob("*.rep"):
            prp = rep / "project.prp"
            txt = prp.read_text(encoding="utf-8")
            new, k = re.subn(r'(<STATE NAME="OWNER" TYPE="string" VALUE=")[^"]*(")', lambda m: m.group(1) + me + m.group(2), txt)
            assert k == 1, f"{prp}: no OWNER state to rewrite"
            prp.write_text(new, encoding="utf-8")
            assert f'VALUE="{me}"' in prp.read_text(encoding="utf-8")


def log_tail(log, n=6):
    """The run log's last lines that say why (stopping, Error, Traceback), else its last n lines."""
    try:
        lines = pathlib.Path(log).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    why = [ln for ln in lines if any(k in ln for k in ("stopping:", "Error", "Traceback", "refuse", "exited"))]
    return [ln[:300] for ln in (why or lines)[-n:]]


def warm(copy, sample, env, log, kill_s, run_bounded):
    """Before the timed prepare: the toolchain caches (prepare_halt.warm, as wave_game does before any stamp is held),
    then one prepare of the smallest catalog function outside the sample on one served slot, so the first JVM's start
    (the Ghidra bundle compile, a cold disk) is measured here and not inside the first width's prepare."""
    t0 = time.monotonic()
    r = subprocess.run([PY, "-B", __file__, "_toolchain", str(copy)], capture_output=True, text=True, env=env,
                       cwd=TOOL, timeout=600)
    tool = (r.stdout.strip().splitlines() or [r.stderr.strip()[-200:]])[-1]
    t1 = time.monotonic()
    cat = json.loads((copy / "state" / "catalog.json").read_text(encoding="utf-8"))["functions"]
    pick = min((f for f in cat if f["addr"] not in set(sample)), key=lambda f: f.get("bytes") or 0, default=None)
    if not pick:
        return {"toolchain": tool, "toolchain_s": round(t1 - t0, 1)}
    lst = copy.parent / "warm.txt"
    lst.write_text(pick["addr"] + "\n", encoding="utf-8")
    rc = run_bounded(["-B", TOOL / "tools" / "prepare_list.py", "--project", copy, f"@{lst}", "--serve", "--slots", 1,
                      "--kill-s", kill_s, "--out", copy.parent / "warm.tsv"], kill_s + 300, env, log)
    return {"toolchain": tool, "toolchain_s": round(t1 - t0, 1), "addr": pick["addr"], "rc": rc,
            "prepare_s": round(time.monotonic() - t1, 1), "errors": errors(copy.parent / "warm.tsv")}


def toolchain(ws):
    sys.path[:0] = [str(TOOL), str(TOOL / "tools")]
    from common import use_project
    use_project(ws)
    import prepare_halt
    print(json.dumps(prepare_halt.warm()))
    return 0


def main(argv):
    if argv[:1] == ["_toolchain"]:
        return toolchain(argv[1])
    more = argv[argv.index("--") + 1:] if "--" in argv else []
    argv = argv[:argv.index("--")] if "--" in argv else argv
    opt = {"--project": "", "--widths": "4x4,7x8", "--sample": "", "--prepare-s": "240", "--judge-s": "90",
           "--kill-s": "120"}
    for i in range(0, len(argv) - 1, 2):
        if argv[i] not in opt:
            sys.exit(f"unknown option {argv[i]} (bench_rawc options go after --)")
        opt[argv[i]] = argv[i + 1]
    if not opt["--project"]:
        sys.exit(__doc__.split("\n\n")[1])
    widths = [tuple(int(x) for x in w.lower().split("x")) for w in opt["--widths"].split(",")]
    limit = int(opt["--prepare-s"]) + int(opt["--judge-s"]) + int(opt["--kill-s"]) + SETUP_S
    sample, n, lines, bad = opt["--sample"], None, [], False
    for slots, jobs in widths:
        cmd = [PY, "-B", str(TOOL / "tools" / "bench_rawc.py"), "--project", opt["--project"], "--slots", str(slots),
               "--jobs", str(jobs), "--prepare-s", opt["--prepare-s"], "--judge-s", opt["--judge-s"],
               "--kill-s", opt["--kill-s"]] + (["--sample", sample] if sample else []) + more
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=limit,
                               cwd=TOOL)
            out = r.stdout
        except subprocess.TimeoutExpired as e:
            lines.append(f"{slots}x{jobs}: no result within {limit} s ({(e.stdout or b'')[-200:]!r})")
            continue
        bj = next((ln.split("written: ", 1)[1].strip() for ln in out.splitlines() if ln.startswith("written: ")), "")
        if not bj or not pathlib.Path(bj).is_file():
            lines.append(f"{slots}x{jobs}: bench_rawc exited {r.returncode}: {(r.stderr or out).strip()[-400:]}")
            continue
        res = json.loads(pathlib.Path(bj).read_text(encoding="utf-8"))
        if not sample:
            sample = "@" + str(pathlib.Path(bj).parent / "sample.txt")
        n = n or res["functions"]
        assert res["functions"] == n, f"width {slots}x{jobs} ran {res['functions']} functions, not the first's {n}"
        p, j = res["prepare"], res["judge"]
        if not (p["states"].get("prepared") or p["states"].get("current")):
            bad = True
            lines.append(f"FAIL {slots}x{jobs}: no function prepared; first reason: "
                         f"{next(iter((p.get('errors') or {}).values()), {}).get('first', '(none recorded)')}")
        errs = "; ".join(f"{k} x{v['n']}: {v['first'][:140]}" for k, v in (p.get("errors") or {}).items())
        lines.append(f"{slots}x{jobs}: {res['functions']} functions, prepare {p['wall_s']} s, judge {j['wall_s']} s, "
                     f"{res['per_min']}/min, states {p['states']}, CPU {p['cpu_pct']}%/{j['cpu_pct']}%, warm-up "
                     f"{(res.get('warm') or {}).get('prepare_s')} s{', errors: ' + errs if errs else ''}  [{bj}]")
    print("\n".join(lines))
    print(f"sample: {sample} ({n} functions, the same at every width)")
    return 0 if not bad and all(" functions, prepare " in ln for ln in lines) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
