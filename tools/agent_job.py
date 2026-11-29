"""Job folders: list them, show one, hand one in. For any agent or person, no agent program needed.

Nearest existing: tools/requeue.py --seed - seeds import/ from matched C and requeues; it cannot take a job folder's
work.c nor check the folder first. Its seed and requeue route are reused here.

usage: py -3.12 tools/agent_job.py list   --project DIR
       py -3.12 tools/agent_job.py show   --project DIR ADDR
       py -3.12 tools/agent_job.py submit --project DIR ADDR
  list    the functions waiting in a job folder (ledger: skipped, "handoff: ..."; core/handoff.py)
  show    the folder, HANDOFF.md, and whether anything but work.c changed so far
  submit  the built-in check first: anything but work.c changed in the folder, or a harness or judge file changed,
          refuses the hand-in (TAMPER) and nothing is judged. Then the pipeline's own judge on a copy of work.c
          (dev + hidden; hidden differences are counted, never printed). PASS: work.c goes to import/ADDR.c with a
          "handed in from a job folder" note and the function is requeued, so a worker records the match through the
          normal import route (attempt 0, no agent run). FAIL: nothing changes; edit work.c and submit again.
Nothing is read from any agent's messages: only work.c and the judge decide.
"""
import argparse
import json
import pathlib
import shutil
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))  # also under python -I
from common import api, project_json, server_state, use_project  # noqa: E402


def rows(ws):
    led = json.loads((ws / "state" / "ledger.json").read_text(encoding="utf-8"))["functions"]
    return {a: r for a, r in led.items() if r.get("status") == "skipped"
            and (r.get("verdict_detail") or "").startswith("handoff:")}


def requeue(ws, addr, note):
    """tools/requeue.py's route: the server's /api/requeue when it answers (it owns the ledger), else the ledger file
    under its lock, as the server does it."""
    import requeue as rq
    if server_state(ws):
        return api(project_json(ws)["port"], "/api/requeue", {"addrs": [addr], "note": note})["requeued"], "server"
    led = json.loads((ws / "state" / "ledger.json").read_text(encoding="utf-8"))
    return rq.requeue_offline(ws, led, [addr], note), "offline (picked up at the next serve)"


def submit(ws, addr):
    from core import check, handoff, paths
    box = paths.SANDBOX / addr
    if not (box / "handoff.json").is_file():
        return print(f"{addr}: no job folder at {box} (see: agent_job.py list)") or 1
    bad = handoff.verify(box)
    if bad:
        print(f"TAMPER: refused, not judged. Only work.c may change; these changed: {', '.join(bad[:12])}"
              + (f" (+{len(bad) - 12} more)" if len(bad) > 12 else ""))
        print("If the harness or the judge changed for a reason of its own, requeue the function for a new folder.")
        return 2
    cfg = paths.config()
    out = paths.BUILD / addr / "handoff"
    out.mkdir(parents=True, exist_ok=True)
    work = out / "work.c"
    shutil.copyfile(box / "work.c", work)
    res = check.run_check(cfg, addr, str(work), sets=("dev", "hidden"), build_dir=out / "build")
    (out / "check.json").write_text(check.dumps(res), encoding="utf-8")
    dev, hid = res["vectors"].get("dev", {}), res["vectors"].get("hidden", {})
    print(f"{addr}: {res['verdict']} (stage {res['stage']}; dev {dev.get('failing')}/{dev.get('total')} differ, "
          f"hidden {hid.get('failing')}/{hid.get('total')} differ)")
    if res["verdict"] != "PASS":
        print("\n".join(check.format_for_agent(res).splitlines()[:14]))
        print("Nothing changed. Edit work.c and submit again.")
        return 1
    imp = paths.IMPORTS
    imp.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(work, imp / f"{addr}.c")
    note = f"{handoff.NOTE_HEAD} (tools/agent_job.py submit); judged PASS at hand-in, checked unchanged: sandbox, harness, judge."
    (imp / f"{addr}.note").write_text(note + "\n", encoding="utf-8")
    done, how = requeue(ws, addr, note)
    print(f"handed in: import/{addr}.c; requeued {len(done)} via {how}; the worker records the match (attempt 0)")
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("cmd", choices=("list", "show", "submit"))
    ap.add_argument("--project", required=True)
    ap.add_argument("addr", nargs="?")
    a = ap.parse_args()
    ws = use_project(a.project)
    from core import handoff, paths
    if a.cmd == "list":
        r = rows(ws)
        print(f"{len(r)} function(s) wait in a job folder")
        for addr, row in sorted(r.items()):
            print(f"  {addr}  {row.get('handoff') or paths.SANDBOX / addr}")
        return 0
    if not a.addr:
        sys.exit(f"{a.cmd} needs ADDR")
    addr = paths.norm_addr(a.addr)
    if a.cmd == "submit":
        return submit(ws, addr)
    box = paths.SANDBOX / addr
    print(f"{addr}: folder {box}; read {box / 'HANDOFF.md'}")
    if (box / "handoff.json").is_file():
        bad = handoff.verify(box)
        print("changed besides work.c: " + (", ".join(bad) if bad else "nothing (a hand-in would be judged)"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
