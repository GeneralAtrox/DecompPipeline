"""Soft time-out for a served Ghidra (config "serve_soft_timeout", default on in config.json since 2026-11-29, false turns it off; core/ghidra_serve/TcSoft.java).

Without it, a served request past its kill limit kills the whole server (core/ghidra_server.Server.request raises
"Ghidra timeout", _run stops the slot): the next request pays a new JVM's start and its warm-up. With it, the timed-out
request is cancelled instead: "CANCEL <id>" cancels the request's TaskMonitor and interrupts its thread; if the request's
done line comes within CANCEL_WAIT_S, "PING" asks whether the JVM is clean for the next request (no request running,
the cancel and the interrupt cleared, no decompiler process left beyond the request's start). Only "pong idle clean"
keeps the JVM; anything else (no done line, no answer, not clean) kills it exactly as without the switch. Either way
the request fails as before ("Ghidra timeout": the same refusal, the same limits, nothing of it kept: core/ghidra.py
deletes its prepare_new folder, which the request no longer writes once its done line is in).

Staged requests (ghidra_serve "staged") write in place: a cancelled one could leave a whole harness, so soft is not
used for a server keyed on a staging scripts folder; with "staged" off (config.json) no staging request is served.
Every time-out on a soft server appends one line to state/ghidra_serve_soft.log: kept or killed, and why.

Nearest existing: core/ghidra_server.py - the server itself, at 400 lines; this is its time-out path only.
"""
import pathlib
import time

from . import paths

CANCEL_WAIT_S = 3  # the cancelled request's done line
PING_S = 5  # TcSoft's answer (it waits up to 2 s itself for the request thread to finish its clean-up)


def _log(srv, rid, what):
    try:
        with open(pathlib.Path(paths.STATE) / "ghidra_serve_soft.log", "a", encoding="utf-8") as f:
            f.write("\t".join((time.strftime("%Y-%m-%d %H:%M:%S"), f"slot {srv.slot}", f"request {rid}", what)) + "\n")
    except (OSError, AttributeError, TypeError):  # no state folder (a bare call)
        pass


def _send(srv, line):
    srv.proc.stdin.write(line + "\n")
    srv.proc.stdin.flush()


def after_timeout(srv, rid, out):
    """Request rid on srv timed out: cancel it and keep srv (srv.kept set) only when it answers clean. Never raises."""
    from .ghidra_server import DONE
    try:
        if srv.settings.get("staged"):
            raise RuntimeError("staged requests are served (they write in place)")
        _send(srv, f"CANCEL {rid}")
        srv._until(lambda x: (m := DONE.search(x)) is not None and int(m[1]) == rid, CANCEL_WAIT_S, None, None, out)
        _send(srv, "PING")
        pong = srv._until(lambda x: "TcSoft: pong" in x, PING_S, None, None, out)
        state = pong.split("TcSoft: pong", 1)[1].strip()
        if not state.startswith("idle clean"):  # the built-in check: the next request starts from a clean state
            raise RuntimeError(f"not clean: {state[:120]}")
    except (RuntimeError, OSError, ValueError) as e:
        _log(srv, rid, "killed: " + ((str(e) or repr(e)).splitlines() or ["?"])[0][:160])
        return
    srv.kept = True
    srv.kept_n += 1
    srv.used = time.monotonic()
    _log(srv, rid, f"kept ({srv.kept_n} on this JVM): {state[:120]}")
