"""ghidra_query.py: compact, paged JSON queries against a warm TcServe Ghidra server (all consoles).

Gives agents zword-style read-only binary inspection (info, funcs, callers, callees, xrefs, strings, decompile)
over a single warm Ghidra JVM without paying a JVM startup per query:
  py -3.12 tools/ghidra_query.py --project WS info
  py -3.12 tools/ghidra_query.py --project WS callers 8c010000 0 50
  py -3.12 tools/ghidra_query.py --project WS decompile 8c010000 0 120
  py -3.12 tools/ghidra_query.py --project WS --batch   (reads one query per line from stdin on one warm JVM)

Nearest existing: core/ghidra_server.py - runs TcPrepare requests over TcServe; this sends read-only QUERY
commands (core/ghidra_serve/TcQuery.java) over the same warm server protocol.
"""
import argparse
import os
import pathlib
import queue
import subprocess
import sys
import threading
import time

TOOL = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOL))


def _start_server(cfg, project, scripts):
    from core import ghidra_env, ghidra_server
    env = ghidra_env.jvm_env(cfg, dict(os.environ))
    env, tmp = ghidra_env.tmp_env(env, cfg)
    proc = subprocess.Popen(
        ghidra_server.command(cfg, project, scripts),
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace", env=env,
        creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0,
    )
    lines = queue.Queue()

    def _pump():
        try:
            for ln in proc.stdout:
                lines.put(ln.rstrip("\r\n"))
        finally:
            lines.put(None)

    threading.Thread(target=_pump, daemon=True).start()
    deadline = time.monotonic() + 300
    seen = []
    while time.monotonic() < deadline:
        try:
            ln = lines.get(timeout=max(0.1, deadline - time.monotonic()))
        except queue.Empty:
            break
        if ln is None:
            raise RuntimeError("TcServe exited before ready:\n" + "\n".join(seen[-20:]))
        seen.append(ln)
        if "TcServe: ready" in ln:
            return proc, lines, tmp
    proc.terminate()
    raise TimeoutError("TcServe did not become ready in 300 s")


def _ask(proc, lines, req_id, args, timeout=120):
    proc.stdin.write("QUERY " + "\t".join([str(req_id), *args]) + "\n")
    proc.stdin.flush()
    prefix = f"TcQuery: {req_id} "
    done_ok = f"TcServe: done {req_id} ok "
    done_err = f"TcServe: done {req_id} error "
    payload = None
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        ln = lines.get(timeout=max(0.1, deadline - time.monotonic()))
        if ln is None:
            raise RuntimeError("TcServe exited during query")
        if ln.startswith(prefix):
            payload = ln[len(prefix):]
        elif ln.startswith(done_ok):
            return payload or "{}"
        elif ln.startswith(done_err):
            raise RuntimeError(ln[len(done_err):])
    raise TimeoutError(f"query {req_id} timed out after {timeout} s")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--project", required=True, help="game workspace containing project.json and ghidra/")
    ap.add_argument("--batch", action="store_true", help="read tab/space-separated queries from stdin on one warm JVM")
    ap.add_argument("--timeout", type=int, default=120, help="per-query timeout seconds (default 120)")
    ap.add_argument("query", nargs="*", help="op and arguments: info | funcs | callers | callees | xrefs | strings | decompile")
    a = ap.parse_args(argv)
    if not a.batch and not a.query:
        ap.error("pass a query op (e.g. info, callers <addr>) or --batch")
    os.environ["DECOMP_PROJECT"] = str(pathlib.Path(a.project).resolve())
    from core import ghidra_env, paths
    cfg = paths.config()
    gh_dir = paths.GHIDRA_DIR
    scripts = paths.SCRIPTS
    proc, lines, tmp = _start_server(cfg, gh_dir, scripts)
    try:
        if a.batch:
            for i, raw in enumerate(sys.stdin, 1):
                parts = raw.strip().split()
                if parts:
                    print(_ask(proc, lines, i, parts, a.timeout), flush=True)
        else:
            print(_ask(proc, lines, 1, a.query, a.timeout))
    finally:
        try:
            proc.stdin.write("QUIT\n")
            proc.stdin.flush()
            proc.wait(timeout=15)
        except Exception:
            proc.kill()
        ghidra_env.drop_tmp(tmp)
    return 0


if __name__ == "__main__":
    sys.exit(main())
