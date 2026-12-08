"""DecompPipeline: behaviour-checked function decompilation with locked-down LLM agents.

Every command works on one project workspace (a folder with project.json):
  python decomp.py --project DIR setup [--force]      build the Ghidra project + catalog (once)
  python decomp.py --project DIR catalog              re-run the function catalog on the existing project
  python decomp.py --project DIR seed                 find more functions (TcSeed) in the existing project + catalog
      setup, catalog and seed then retire the artefacts of every address that is no longer a function (tools/retire.py)
      and requeue each matched function whose body took a removed function its C still calls (core/joined.py)
  python decomp.py --project DIR serve                start the monitor UI
  python decomp.py --project DIR prepare ADDR         export packet + vectors + oracle for one function
  python decomp.py --project DIR check ADDR --work F  official verdict for a C file (dev + hidden)
  python decomp.py --project DIR investigate [ADDR]   run one investigation without the UI
  python decomp.py --project DIR systems [--graph] [--extend]  group functions into systems (--graph: re-export; --extend: keep ids)
  python decomp.py --project DIR export OUT ADDR...   disassembly + pseudo-C of any functions (libraries too)
  python decomp.py --project DIR sizes                fail if any pipeline or project source file exceeds 400 lines
  python decomp.py --project DIR audit [--project DIR ...] [--verbose] [--json]
                                                      unmatched functions by blocker kind (exit 2: UNDECLARED kinds)
  python decomp.py --project DIR divergence [NAME...|--all] [--game DIR] [--build-dir B] [--workers N] [--requeue]
                                                      the port in check mode against Flycast: the first differing
                                                      word per scenario and the function that wrote it
                                                      (core/divergence.py; state/divergence.json)
--project may be omitted when $DECOMP_PROJECT is set or the current folder holds project.json.
"""
import argparse
import json
import os
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from core import oplog  # noqa: E402  (imports nothing else of core: the project is not chosen yet)

# the commands that are steps of a run (core/oplog: a start, and a stop when one does not finish); the rest only read
# or judge one file
DRIVERS = ("setup", "catalog", "seed", "serve", "prepare", "investigate", "systems")


def retire_removed(ws, note):
    """After a catalog change: move the artefacts of every address that is no longer a function to retired/
    (tools/retire.py). Refused while a writer may run; completeness.py --check and the server say so until done."""
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent / "tools"))
    import retire as retire_tool  # tools/retire.py
    refused = retire_tool.run(ws, note=note)[2]
    if refused:
        print(f"NOT RETIRED: {refused}. Run  python tools/retire.py --project {ws}  once idle; the project is not "
              "complete until then (completeness.py --check fails).")
    from core import sysassign
    loose = sysassign.unassigned(ws)[0]
    if loose:  # new functions: placed by hand-checked rules, never silently (designs refer to the systems)
        print(f"{len(loose)} game function(s) in no system: python tools/assign_systems.py --project {ws} --dry, "
              "then without --dry (completeness.py --check fails until then)")


def requeue_joined(ws, cmd, before, before_bodies):
    """After a catalog change: requeue each matched function whose body took a function the run removed and whose
    matched C still calls it (core/joined.py: a TcJumpIn join), through tools/requeue.py (the server's API when one
    runs). The next job judges that C again on the new body first; an agent runs only if it fails."""
    from core import joined, paths
    led = (paths.read_json(paths.LEDGER) or {}).get("functions") or {}
    after = {f["addr"] for f in (paths.read_json(paths.CATALOG) or {}).get("functions", [])}
    after_bodies = joined.read_bodies(paths.FUNCTION_BODIES.read_text(encoding="utf-8")
                                      if paths.FUNCTION_BODIES.exists() else "")

    def matched_c(a):
        f = paths.MATCHED / f"{a}.c"
        ok = (led.get(a) or {}).get("status") == "matched" and f.exists()
        return f.read_text(encoding="utf-8", errors="replace") if ok else None
    stale = joined.stale(joined.grown(before, before_bodies, after, after_bodies), matched_c)
    for p, kids in stale.items():
        note = (f"decomp.py {cmd}: {' '.join(kids)} joined this function's body (TcJumpIn); its matched C still calls "
                f"{'them' if len(kids) > 1 else 'it'}")
        rc, out, why = paths.run_bounded([sys.executable, str(pathlib.Path(__file__).resolve().parent / "tools" /
                                                               "requeue.py"), "--project", str(ws), "--note", note, p], 300)
        print(f"stale jump-in parent {p} ({' '.join(kids)}): " + (out.strip().splitlines() or ["?"])[-1]
              + ("" if rc == 0 else f" (requeue.py exit {rc}{', ' + why if why else ''}: requeue it by hand)"))
    return stale


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", help="game workspace: a folder with project.json")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("setup")
    s.add_argument("--force", action="store_true")
    sub.add_parser("catalog")
    sub.add_parser("seed")
    sub.add_parser("serve")
    p = sub.add_parser("prepare")
    p.add_argument("addr")
    c = sub.add_parser("check")
    c.add_argument("addr")
    c.add_argument("--work", required=True)
    c.add_argument("--agent", action="store_true", help="dev set only, agent-facing output")
    c.add_argument("--json", action="store_true")
    sub.add_parser("sizes")
    ex = sub.add_parser("export")
    ex.add_argument("out")
    ex.add_argument("addrs", nargs="+")
    sy = sub.add_parser("systems")
    sy.add_argument("--graph", action="store_true")
    sy.add_argument("--extend", action="store_true", help="add new functions to the existing systems (ids kept)")
    i = sub.add_parser("investigate")
    i.add_argument("addr", nargs="?")
    au = sub.add_parser("audit", help="unmatched functions by blocker kind (target.json blocker_kinds)")
    au.add_argument("--project", dest="audit_projects", action="append", default=[],
                    help="more workspaces for one combined table (repeatable)")
    au.add_argument("--json", action="store_true")
    au.add_argument("--verbose", action="store_true", help="list the addresses of every kind")
    dv = sub.add_parser("divergence", help="the port against Flycast, scenario by scenario (core/divergence.py)")
    dv.add_argument("scenario", nargs="*")
    dv.add_argument("--all", action="store_true")
    dv.add_argument("--game", help="the port folder with game.json (default: the workspace's sibling port/)")
    dv.add_argument("--build-dir", default="x86-agent")
    dv.add_argument("--workers", type=int, default=2)
    dv.add_argument("--timeout", type=int, default=1800, help="seconds per recording and per port run")
    dv.add_argument("--requeue", action="store_true", help="reviewer's notes and readable redos for the writers")
    dv.add_argument("--float-ulps", type=int, default=0, help="TEMPORARY diagnostic: float words this close are "
                    "counted apart (status float-close, never clean)")
    a = ap.parse_args()
    if a.cmd == "audit":  # read-only; several workspaces at once
        wss = [str(pathlib.Path(p).resolve()) for p in ([a.project] if a.project else []) + a.audit_projects]
        if wss:
            os.environ["DECOMP_PROJECT"] = wss[0]
        from core import audit, paths
        sys.exit(audit.main(wss or [str(paths.ROOT)], as_json=a.json, verbose=a.verbose))
    if a.cmd == "sizes" and not a.project:  # DP's own files and the cap ratchet: no project needed
        sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent / "tools"))
        import sizes
        sys.exit(sizes.main([]))
    if a.project:
        os.environ["DECOMP_PROJECT"] = str(pathlib.Path(a.project).resolve())
    from core import check, ghidra, joined, paths  # paths resolves the project at import
    cfg = paths.config()
    if a.cmd in DRIVERS:
        oplog.begin(f"decomp.py {a.cmd}", [paths.ROOT])

    if a.cmd == "seed" and not cfg.get("seed_functions"):  # opted out (as at setup): TcSeed is not part of this project
        print('seed: nothing to seed: project.json has no "seed_functions"; Ghidra was not run, the catalog is as it was')
        sys.exit(0)
    if a.cmd in ("setup", "catalog", "seed"):
        before = {f["addr"] for f in (paths.read_json(paths.CATALOG) or {}).get("functions", [])}
        before_bodies = joined.read_bodies(paths.FUNCTION_BODIES.read_text(encoding="utf-8")
                                           if paths.FUNCTION_BODIES.exists() else "")
        if a.cmd == "setup":
            ghidra.setup(cfg, force=a.force)
        else:
            (ghidra.catalog if a.cmd == "catalog" else ghidra.seed)(cfg)
        cat = paths.read_json(paths.CATALOG)
        after = {f["addr"] for f in cat["functions"]}
        print(f"catalog: {len(after)} functions ({len(after - before)} new, {len(before - after)} gone)"
              + (f"; FPSCR loads: {cat['fpscr_loads'][:12]}" if a.cmd == "setup" and cat.get("fpscr_loads") else ""))
        if a.cmd == "seed" and after == before:
            print("seed: nothing new to seed; the function list is as it was")
        requeue_joined(paths.ROOT, a.cmd, before, before_bodies)  # before retire: it reads the parents' matched C
        retire_removed(paths.ROOT, f"decomp.py {a.cmd}: no longer in the catalog")
    elif a.cmd == "serve":
        from core import orch, server
        why = server.port_taken(cfg["port"], cfg.get("name"))
        if why:
            sys.exit(f"serve refused: {why}")
        o = orch.Orchestrator()
        o.requeue_stale_skips()  # a landing since fixed their blocker kind (target.json "fixed_at")
        server.serve(o, cfg["port"])
    elif a.cmd == "prepare":
        meta, summary = ghidra.prepare(cfg, paths.norm_addr(a.addr), on_line=None)
        print(json.dumps({"signature": meta["signature"], "unsupported": meta["unsupported"], "oracle": summary}, indent=2))
        if meta.get("stale_callers"):  # ghidra.prepare: the signature changed, so the callers' records are stale
            print(f"the signature changed: {len(meta['stale_callers'])} caller harness(es) now record the old one; "
                  f"re-prepare them (decomp.py prepare ADDR each, or tools/reprepare_stale.py, which repeats until nothing "
                  f"changes): {' '.join(meta['stale_callers'])}")
    elif a.cmd == "check":
        addr = paths.norm_addr(a.addr)
        if a.agent:
            res = check.run_check(cfg, addr, a.work, sets=("dev",), build_dir=paths.BUILD / addr / "agent")
            print(check.format_for_agent(res))
            sys.exit(0 if res["verdict"] == "PASS" else 1)
        res = check.run_check(cfg, addr, a.work, sets=("dev", "hidden"), build_dir=paths.BUILD / addr / "manual")
        grade = "" if not res.get("grade") else (  # a target's byte-match check (gamecube_ppc), when present
            f"  grade={res['grade']} ({res['check']})" + (f"  match={res['match'].get('percent')}% "
                                                           f"[{res['match'].get('stage')}]" if res.get("match") else ""))
        print(check.dumps(res) if a.json else f"{res['verdict']}  stage={res['stage']}  failing={res['failing']}/"
              f"{res['total']}{grade}\n" + check.format_for_agent({**res, "verdict": res["verdict"]}))
        sys.exit(0 if res["verdict"] == "PASS" else 1)
    elif a.cmd == "systems":
        from core import orch, systems
        if a.graph or not systems.GRAPH.exists():
            ghidra.graph(cfg)
        o = orch.Orchestrator()
        game = {x: f for x, f in o.functions.items() if x not in o.extras}  # extras: their own systems (sysassign)
        if a.extend:
            built, n = systems.extend(game)
            print(f"{n} new function(s) added to existing systems")
        else:
            print(systems.dumps_debug(systems.build(game)))
        if o.extras:
            print(f"{len(o.extras)} extra function(s) (project.json extra_functions) get systems of their own: python "
                  f"tools/assign_systems.py --project {paths.ROOT} --dry, then without --dry")
    elif a.cmd == "export":
        ghidra.export(cfg, [paths.norm_addr(x) for x in a.addrs], pathlib.Path(a.out).resolve())
    elif a.cmd == "sizes":  # the project's own files (DP's: tools/sizes.py, also run without --project)
        sys.path.insert(0, str(paths.TOOL / "tools"))
        import sizes
        dirs = [paths.REFERENCE, paths.ROOT / "oracle"]
        files = [p for d in dirs if d.is_dir() for p in d.rglob("*")] + list(paths.ROOT.glob("*.md"))
        for n, p in sizes.over_cap(files):
            print(f"{n:5d}  {paths.show(p)}")
        sys.exit(sizes.main([]))
    elif a.cmd == "divergence":
        from core import divergence
        sys.exit(divergence.main(a))
    elif a.cmd == "investigate":
        from core import orch
        o = orch.Orchestrator()
        o.log = lambda m: print(m, flush=True)
        o.run_one(paths.norm_addr(a.addr) if a.addr else None)


if __name__ == "__main__":
    oplog.main(main)
