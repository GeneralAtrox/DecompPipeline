"""A kept translator child (core/translate_stage): one Python process per judge thread runs the target's
translate.py main() for function after function, instead of a new interpreter and the translator's imports per
function (109 of 119 ms a function on laptop2, .work/checklist-1129/judge-review.md option 5).

Nearest existing: core/paths.run_bounded - the per-function child this replaces when it applies; it stays the
fall-back and the off switch. targets/*/translator/tools/tx_keep.py keeps a translation's output; nothing kept the
process.

Applies to a filled translator command [sys.executable, SCRIPT.py, ARG ...] (every target.json today); anything else,
or the switch off, runs paths.run_bounded exactly as before. Switch: environment DP_TX_KEPT, else config
"translate_kept_child" (not in config.json, so the default does not move the judge stamp): 0 or false is off; N
(default 200) restarts each child after N functions, so memory a translator holds on to cannot grow without bound.

The child: sys.path[0] is the script's folder and sys.path is put back before each call, sys.argv is
[SCRIPT, ARG ...], stdin is empty, stdout and stderr both go to one buffer (the combined text run_bounded returns),
and an exit status comes from main()'s return or SystemExit as the interpreter would give it. A raised exception, a
broken reply, a dead child or a time-out is a fault: the child is killed (its tree) and that function is run again
in a fresh child by run_bounded with its full time-out, so a fault gives today's answer, never a different one. A
stop kills the child and returns "stopped", as run_bounded does.

usage (the child; started by run() only): python core/tx_child.py SCRIPT
"""
import atexit
import json
import os
import queue
import subprocess
import sys
import threading
import time

DEFAULT_RESTART = 200
_IDLE = {}  # (python, script) -> [Child]
_LOCK = threading.Lock()
_ALL = set()


def restart_every(cfg):
    """Functions per child before it is restarted; 0 when the kept child is off."""
    v = os.environ.get("DP_TX_KEPT")
    if v is None:
        v = (cfg or {}).get("translate_kept_child", DEFAULT_RESTART)
    if isinstance(v, str):
        v = v.strip().lower()
        v = 0 if v in ("", "0", "false", "off", "no") else (DEFAULT_RESTART if v in ("true", "on", "yes") else int(v))
    if v is True:
        return DEFAULT_RESTART
    return max(0, int(v or 0))


class Child:
    """One kept child process for one translator script."""

    def __init__(self, python, script):
        self.key = (python, script)
        self.served = 0
        flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
        self.proc = subprocess.Popen(
            [python, os.path.abspath(__file__), script], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace", creationflags=flags,
            start_new_session=os.name != "nt")
        self.replies = queue.Queue()
        threading.Thread(target=self._pump, daemon=True).start()
        _ALL.add(self)

    def _pump(self):
        try:
            for line in self.proc.stdout:
                self.replies.put(line)
        except (OSError, ValueError):
            pass
        self.replies.put(None)  # end of file: the child is gone

    def ask(self, args, timeout, stop_flag):
        """(reply dict, None), (None, "stopped"), or (None, fault)."""
        try:
            self.proc.stdin.write(json.dumps({"argv": args}) + "\n")
            self.proc.stdin.flush()
        except (OSError, ValueError) as e:
            return None, f"write: {e}"
        deadline = time.monotonic() + timeout
        while True:
            if stop_flag is not None and stop_flag.is_set():
                return None, "stopped"
            if time.monotonic() > deadline:
                return None, "timeout"
            try:
                line = self.replies.get(timeout=0.05)
            except queue.Empty:
                continue
            if line is None:
                return None, "child ended"
            try:
                rep = json.loads(line)
            except ValueError:
                return None, "broken reply"
            if "fault" in rep or not isinstance(rep.get("rc"), int) or not isinstance(rep.get("out"), str):
                return None, rep.get("fault") or "broken reply"
            self.served += 1
            return rep, None

    def close(self, kill=False):
        _ALL.discard(self)
        if not kill:
            try:
                self.proc.stdin.close()  # the child ends at end of input
                self.proc.wait(timeout=5)
            except (OSError, ValueError, subprocess.TimeoutExpired):
                kill = True
        if kill or self.proc.poll() is None:
            from . import paths
            paths.kill_tree(self.proc)
        for f in (self.proc.stdin, self.proc.stdout):
            try:
                f.close()
            except (OSError, ValueError):
                pass


def _take(key):
    with _LOCK:
        idle = _IDLE.get(key) or []
        if idle:
            return idle.pop()
    return Child(*key)


def _give(child, every):
    if child.served >= every or child.proc.poll() is not None:
        child.close()
        return
    with _LOCK:
        _IDLE.setdefault(child.key, []).append(child)


@atexit.register
def close_all():
    """End every kept child (at exit; also safe to call by hand)."""
    with _LOCK:
        _IDLE.clear()
    for c in list(_ALL):
        c.close()


def run(cfg, cmd, timeout, stop_flag=None):
    """paths.run_bounded(cmd, timeout, stop_flag=stop_flag)'s (rc, text, reason), by a kept child when it applies."""
    from . import paths
    every = restart_every(cfg)
    if (not every or len(cmd) < 2 or cmd[0] != sys.executable or not cmd[1].endswith(".py")
            or not os.path.isfile(cmd[1])):
        return paths.run_bounded(cmd, timeout, stop_flag=stop_flag)
    key = (cmd[0], os.path.abspath(cmd[1]))
    try:
        child = _take(key)
    except OSError:
        return paths.run_bounded(cmd, timeout, stop_flag=stop_flag)
    rep, fault = child.ask(cmd[2:], timeout, stop_flag)
    if rep is not None:
        _give(child, every)
        return rep["rc"], rep["out"], None
    child.close(kill=True)
    if fault == "stopped":
        return None, "", "stopped"
    return paths.run_bounded(cmd, timeout, stop_flag=stop_flag)  # a fault: today's fresh child gives the answer


def _exit_status(code, buf):
    """The status the interpreter gives a script that ended with SystemExit(code) or returned code from main."""
    if code is None:
        return 0
    if isinstance(code, int) and not isinstance(code, bool):
        return code & 0xFFFFFFFF if os.name == "nt" and code < 0 else code
    print(code, file=buf)
    return 1


def serve(script):
    """The child's loop: one JSON request per input line, one JSON reply per output line."""
    import importlib.util
    import io
    proto_in = open(os.dup(0), encoding="utf-8")
    proto_out = open(os.dup(1), "w", encoding="utf-8")
    null = os.open(os.devnull, os.O_RDWR)
    for fd in (0, 1, 2):
        os.dup2(null, fd)  # nothing the translator writes below Python's streams can reach the replies
    sys.path[0] = os.path.dirname(script)
    base = list(sys.path)
    spec = importlib.util.spec_from_file_location("dp_tx_script", script)
    mod = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(mod)
        main = mod.main
    except BaseException as e:  # noqa: BLE001 - reported; the parent runs a fresh child
        proto_out.write(json.dumps({"fault": f"load: {type(e).__name__}"}) + "\n")
        proto_out.flush()
        return 1
    for line in proto_in:
        args = json.loads(line)["argv"]
        buf = io.StringIO()
        sys.path[:] = base
        sys.argv = [script, *args]
        sys.stdin, sys.stdout, sys.stderr = io.StringIO(""), buf, buf
        try:
            try:
                rc = _exit_status(main(), buf)
            except SystemExit as e:
                rc = _exit_status(e.code, buf)
        except BaseException as e:  # noqa: BLE001 - a crash: the parent runs this function in a fresh child
            sys.stdout, sys.stderr = sys.__stdout__, sys.__stderr__
            proto_out.write(json.dumps({"fault": f"raised {type(e).__name__}"}) + "\n")
            proto_out.flush()
            return 1
        sys.stdout, sys.stderr = sys.__stdout__, sys.__stderr__
        proto_out.write(json.dumps({"rc": rc, "out": buf.getvalue()}) + "\n")
        proto_out.flush()
    return 0


if __name__ == "__main__":
    sys.exit(serve(os.path.abspath(sys.argv[1])))
