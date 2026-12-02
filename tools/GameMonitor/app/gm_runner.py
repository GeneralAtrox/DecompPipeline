"""Game Monitor: the supervisor of one run. Starts the command, keeps a heartbeat, enforces the time limit, writes how it ended.

Nearest existing: tools/bounded.py - it bounds a command and kills its tree, but writes no heartbeat or end record, so the helper
could not tell after a restart whether a run is still alive. This file does only that; the kill is the same taskkill by PID.
usage: py -3.12 gm_runner.py STATE_JSON LOG LIMIT_SECONDS [NAME=VALUE ...] -- CMD [ARG ...]   (started by gm_runs.py, detached, no window;
on laptop2 and MAGNUS by gm_remote.py). NAME=VALUE: environment for the command (TEMP, TMP, ...).
CMD may be several commands joined by --and--: they run in turn under the one time limit, and the first that fails ends the run.
GM_STDIN=FILE in the environment: the command reads that file as its input (an agent's prompt, gm_agents.py); else it reads nothing.
"""
import json
import os
import subprocess
import sys
import threading
import time


AND = "--and--"  # between two commands of one run (the Black & White 1 check: configure, build, compare)


def kill_tree(pid):  # by PID and its tree, never by name
    subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=60)


def main():
    state_p, log_p, limit = sys.argv[1], sys.argv[2], int(sys.argv[3])
    cut = sys.argv.index("--")
    cmd = sys.argv[cut + 1:]
    env = dict(os.environ, **dict(a.split("=", 1) for a in sys.argv[4:cut] if "=" in a))
    stdin_p = env.pop("GM_STDIN", None)
    st = {"runner": os.getpid(), "child": None, "beat": time.time(), "ended": None, "rc": None, "timeout": False}

    def write():
        tmp = state_p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(st, f)
        os.replace(tmp, state_p)

    steps, cur = [[]], None  # "--and--" between commands: run them in turn, stop at the first that fails (one time limit for all)
    for a in cmd:
        if a == AND:
            steps.append([])
        else:
            steps[-1].append(a)
    t0, rc = time.time(), None

    def beat():
        while st["ended"] is None:
            st["beat"] = time.time()
            write()
            time.sleep(5)
    with open(log_p, "ab") as log:
        for k, step in enumerate(steps, 1):
            if len(steps) > 1:
                log.write(("[gm] step %d of %d: %s\n" % (k, len(steps), subprocess.list2cmdline(step))).encode("utf-8"))
                log.flush()
            src = open(stdin_p, "rb") if stdin_p else subprocess.DEVNULL
            p = subprocess.Popen(step, stdout=log, stderr=subprocess.STDOUT, stdin=src, env=env,
                                 creationflags=0x08000000 | 0x00004000)  # no window, below-normal priority
            if stdin_p:
                src.close()
            st["child"] = p.pid
            write()
            if cur is None:
                cur = threading.Thread(target=beat, daemon=True)
                cur.start()
            while p.poll() is None:
                if time.time() - t0 > limit:
                    st["timeout"] = True
                    kill_tree(p.pid)
                    break
                time.sleep(1)
            rc = p.wait()
            if len(steps) > 1:
                log.write(("[gm] step %d exit code %s\n" % (k, rc)).encode("utf-8"))
                log.flush()
            if rc != 0 or st["timeout"]:
                break
    st["rc"], st["ended"] = rc, time.time()
    write()


if __name__ == "__main__":
    main()
