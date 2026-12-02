"""The junk-RAM pass in the normal pass's runner start (DP_RUNNER_ONESTART: on unless "0"; "0" starts the runner twice,
as before). The user's decision (2026-11-30): each pass keeps its own time limit, "Keep the two timers then".

check.run_check starts the runner once with the junk image and the junk pass's output as two more arguments
(targets/dreamcast_sh4/runtime/runner.c, nine arguments). The runner runs the vectors on the game image, writes
"TCRT PASS 1 DONE" and waits. first() returns that pass as check.run_runner would have: the time limit
(check_timeout_s) from the start, the output cap, the exit code and output of a run that ended. Only when the junk pass
is wanted (core/junk_ram.judge, after its oracle, which needs no runner) does second() send "go": the runner puts the
junk image in place (tc_onestart.h: as a fresh start) and runs the vectors again, with its own time limit from "go" and
the junk run's cap, returned as run_runner returns it. Otherwise wanted() ends the runner. junk_ram.c_run's reruns
after a hung vector start the runner as before. Saves one process start and runtime init per judged function.

A runner left waiting (an exception between the passes) is ended after IDLE_S.

Nearest existing: core/check.run_runner (one bounded runner run) - one pass per process, timed from its start; this
keeps the process across two passes with a timer each, under the same kill and cap rules.
"""
import os
import pathlib
import subprocess
import threading
import time

from . import paths

MARK = "TCRT PASS 1 DONE"
IDLE_S = 1800  # a runner waiting for "go" this long is ended (the oracle's build and runs are bounded well below it)
POLL_S = 0.02


def on():
    return os.environ.get("DP_RUNNER_ONESTART", "1") != "0"


def first(cfg, jmode, cmd, out, cap):
    """check.run_check's normal pass: (the Runner holding the junk pass, or None, run_runner's (rc, log, reason))."""
    from . import check, junk_ram
    env = paths.runner_env(cfg)
    if not jmode or not on():
        return None, check.run_runner(cmd, paths.fn_left(cfg["check_timeout_s"]), out, cap, env=env)
    two = Runner(cmd, paths.fn_left(cfg["check_timeout_s"]), out, cap, junk_ram.image_file(cfg),
                 pathlib.Path(out).with_name("actual_junk.txt"), env)
    return two, two.first()


def wanted(two, want):
    """want, after ending two's runner when the junk pass is not wanted."""
    if two and not want:
        two.close()
    return want


class Runner:
    def __init__(self, cmd, timeout, out, cap, image2, out2, env):
        self.cmd, self.timeout, self.out, self.cap, self.env = list(cmd), timeout, pathlib.Path(out), cap, env
        self.out2 = pathlib.Path(out2)
        self.jcmd = [cmd[0], str(image2), *cmd[2:-1], str(out2)]  # junk_ram.judge's jcmd: the fallback
        self.lines, self.split, self.mark = [], None, threading.Event()
        self.proc = self.pump = self.idle = None
        self.state, self.lock = "new", threading.Lock()

    def _pump(self):
        for line in self.proc.stdout:
            if self.split is None and line.rstrip("\r\n") == MARK:
                self.split = len(self.lines)
                self.mark.set()
            else:
                self.lines.append(line)

    def _wait(self, out, cap, until_mark):
        """None when the pass ended (the mark, or the process exited), else "timeout" or "over" (the tree killed)."""
        deadline = time.monotonic() + self.timeout
        while True:
            if until_mark and self.mark.is_set():
                return None
            if self.proc.poll() is not None:
                self.pump.join(timeout=10)  # the mark may be the last line read
                return None
            if time.monotonic() > deadline:
                paths.kill_tree(self.proc)
                return "timeout"
            try:
                if out.stat().st_size > cap:
                    paths.kill_tree(self.proc)
                    return "over"
            except OSError:
                pass
            if until_mark:
                self.mark.wait(POLL_S)
            else:
                try:
                    self.proc.wait(timeout=POLL_S)
                except subprocess.TimeoutExpired:
                    pass

    def _end(self, reason, out, cap, lines):
        """run_runner's (rc, log, reason) of a pass that ended the process."""
        self.state = "done"
        if self.idle:
            self.idle.cancel()
        self.pump.join(timeout=10)
        if not self.pump.is_alive():
            self.proc.stdout.close()
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        if reason == "over":
            for _ in range(50):  # the killed runner may hold the file a moment longer
                try:
                    out.write_text("", encoding="utf-8")
                    break
                except OSError:
                    time.sleep(0.1)
            reason = f"output over {cap >> 20} MB"
        rc = self.proc.poll() if reason is None else None
        return rc, "".join(lines()), reason

    def first(self):
        self.out.unlink(missing_ok=True)  # as run_runner: a stale result must not trip the cap (nor be compared)
        self.out2.unlink(missing_ok=True)
        flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
        self.proc = subprocess.Popen(
            [*self.cmd, str(self.jcmd[1]), str(self.out2)], env=self.env, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
            creationflags=flags, start_new_session=os.name != "nt")
        self.pump = threading.Thread(target=self._pump, daemon=True)
        self.pump.start()
        reason = self._wait(self.out, self.cap, True)
        if reason is None and self.mark.is_set():
            self.state = "waiting"
            self.idle = threading.Timer(IDLE_S, self.close)
            self.idle.daemon = True
            self.idle.start()
            return 0, "".join(self.lines[:self.split]), None
        return self._end(reason, self.out, self.cap, lambda: self.lines)

    def second(self, cap):
        """The junk pass (junk_ram.c_run's first run), as run_runner(jcmd, timeout, out2, cap) returns it."""
        from . import check
        with self.lock:
            go, self.state = self.state == "waiting", "second"
        if self.idle:
            self.idle.cancel()
        if go:
            self.out2.unlink(missing_ok=True)
            try:
                self.proc.stdin.write("go\n")
                self.proc.stdin.close()
            except OSError:
                go = False
        if not go:  # the runner is gone (ended while waiting): a start of its own, as before
            self.close()
            return check.run_runner(self.jcmd, self.timeout, self.out2, cap, env=self.env)
        reason = self._wait(self.out2, cap, False)
        return self._end(reason, self.out2, cap, lambda: self.lines[self.split:])

    def close(self):
        """End the runner if it still waits for "go" (EOF on stdin: it exits), bounded; idempotent."""
        with self.lock:
            if self.state == "done" or self.proc is None:
                return
            waiting, self.state = self.state == "waiting", "done"
        if self.idle:
            self.idle.cancel()
        if waiting and self.proc.poll() is None:
            try:
                self.proc.stdin.close()
            except OSError:
                pass
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                pass
        paths.kill_tree(self.proc)  # nothing when it exited
        self.pump.join(timeout=10)
        if not self.pump.is_alive():
            self.proc.stdout.close()
