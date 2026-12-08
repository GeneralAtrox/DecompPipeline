"""What else runs on this machine, for core/admit's status line: the load that is not the pipeline's own, the game
supervisors running here, and a proof's CPU limit.

outside(): cores (of the whole machine) used since the last check by processes outside the pipeline's own trees: the
  trees of the game supervisors (gm_runner.py) and of the Ghidra JVMs the broker counts. Each process's CPU seconds are kept between checks in the broker folder's outside.json, so the reading costs
  no sample wait. A process that starts and ends between two checks is seen by neither side, so the figure is a floor
  ("about"). The status line names it from SAY_CORES up (half a core), so a low "cores busy" figure is not misread on
  a machine other work shares: on MAGNUS, 2026-12-05, other sessions' jobs held 1 to 5.6 cores through a 4-core proof.
runners(): the top gm_runner.py supervisors among a process list (a py.exe launcher and its python child count once).
cpu_limit(): the CPUs a proof limits this machine's sizing to, from cpus.json in the broker folder ({"cpus": [0, 1, 2,
  3]}: "a 4-core server" tried on a 12-core box). Every process that sizes (a pinned job, the status read over ssh,
  which is not pinned) then counts the same cores. The proof pins its job trees itself; no file, no limit.
Scheduling readings only: nothing here changes what a prepare, the translator or the judge computes.

Nearest existing: tools/machine_size.busy_cores - one 1 s sample of the whole machine less one process tree, taken for
one game's plan; it keeps nothing between calls and knows one tree, where the machine's own check needs every tree its
limits cover and no wait.
"""
import json
import os

OUTSIDE, LIMIT = "outside.json", "cpus.json"
SAY_CORES = 0.5  # the status line names outside load from this many cores up
RUNNER = "gm_runner.py"


def cpu_limit(folder):
    """The CPU numbers in folder's cpus.json, or None (no file, or not a list of numbers)."""
    try:
        got = json.loads((folder / LIMIT).read_text(encoding="utf-8")).get("cpus")
        return sorted({int(c) for c in got}) or None
    except (OSError, ValueError, TypeError, AttributeError):
        return None


def runners(procs):
    """The pids of the game steps running here: gm_runner.py supervisors whose parent is not one too."""
    import psutil
    mine = set()
    for pid, _pp, name, *_ in procs:
        if name.startswith("py"):
            try:
                if any(a.endswith(RUNNER) for a in psutil.Process(pid).cmdline()):
                    mine.add(pid)
            except Exception:  # noqa: BLE001  (gone, or access denied)
                continue
    parent = {p[0]: p[1] for p in procs}
    return {p for p in mine if parent.get(p) not in mine}


def tree(procs, roots):
    """roots and every descendant among procs ([(pid, ppid, ...)])."""
    kids = {}
    for pid, ppid, *_ in procs:
        kids.setdefault(ppid, []).append(pid)
    out, todo = set(), [r for r in roots]
    while todo:
        p = todo.pop()
        if p not in out:
            out.add(p)
            todo.extend(kids.get(p, ()))
    return out


def outside(d, procs, roots, now):
    """Cores used since the last call by processes outside the trees of roots (module docstring); None on the first
    call, without psutil, or when the last call is under a second old."""
    try:
        import psutil
    except ImportError:
        return None
    ours = tree(procs, set(roots) | {os.getpid()})
    cur = {}
    for p in psutil.process_iter(["pid", "cpu_times", "create_time"]):
        i = p.info
        if i["pid"] and i["pid"] not in ours and i["cpu_times"] is not None:  # pid 0: the idle process
            cur[str(i["pid"])] = [round(i["create_time"] or 0.0, 2), round(i["cpu_times"].user + i["cpu_times"].system, 2)]
    try:
        old = json.loads((d / OUTSIDE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        old = {}
    tmp = d / (OUTSIDE + ".%d.tmp" % os.getpid())
    tmp.write_text(json.dumps({"at": now, "cpu": cur}), encoding="utf-8")
    os.replace(tmp, d / OUTSIDE)
    dt = now - float(old.get("at") or 0)
    if not old.get("cpu") or dt < 1:
        return None
    used = 0.0
    for pid, (made, cpu) in cur.items():
        was = old["cpu"].get(pid)
        if was and abs(was[0] - made) < 1:
            used += max(0.0, cpu - was[1])
        elif made >= old["at"]:  # started since the last check: all it has used
            used += cpu
    return used / dt


def say(seen):
    """The status line's sentence about outside load ('' under SAY_CORES)."""
    o = seen.get("outside")
    return " Other programs on this machine are using about %.1f cores." % o if o is not None and o >= SAY_CORES else ""
