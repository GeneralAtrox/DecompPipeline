"""Game Monitor: the supervisor of one run. Starts the command, keeps a heartbeat, enforces the time limit, writes how it ended.

Nearest existing: tools/bounded.py - it bounds a command and kills its tree, but writes no heartbeat or end record, so the helper
could not tell after a restart whether a run is still alive. This file does only that; the kill is the same taskkill by PID (gm_plat.py: /proc on Linux).
usage: py -3.12 gm_runner.py STATE_JSON LOG LIMIT_SECONDS [NAME=VALUE ...] -- CMD [ARG ...]   (started by gm_runs.py, detached, no window;
on laptop2 and MAGNUS by gm_remote.py). NAME=VALUE: environment for the command (TEMP, TMP, ...).
CMD may be several commands joined by --and--: they run in turn under the one time limit, and the first that fails ends the run.
GM_STDIN=FILE in the environment: the command reads that file as its input (an agent's prompt, gm_agents.py); else it reads nothing.
GM_FOLLOW=GLOB|GLOB... and GM_STALL=S (a Raw C press, gm_srvjob.py): past LIMIT_SECONDS the run is not killed while a file those
globs match (the pass's rows files) has grown in the last S seconds; it is killed once none has. The Linux server, 2026-12-06: a
pass still recording rows must not be cut by a wall limit of ours; only a stall, or the user's pause or stop, ends it.
Its own trace (start, child, every failed state write, how it ended) is STATE_JSON.trace (gm_runguard.py): a heartbeat that stops is
explained there. A state write that meets a sharing violation is retried, and the heartbeat thread never ends on an error.
"""
import glob
import os
import subprocess
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gm_plat  # noqa: E402
import gm_runguard as G  # noqa: E402

AND = "--and--"  # between two commands of one run (the Black & White 1 check: configure, build, compare)
BEAT = 5


kill_tree = gm_plat.kill_tree  # by PID and its tree, never by name (Windows: taskkill /T /F; Linux: /proc parent links)


def main():
    state_p, log_p, limit = sys.argv[1], sys.argv[2], int(sys.argv[3])
    cut = sys.argv.index("--")
    cmd = sys.argv[cut + 1:]
    env = dict(os.environ, **dict(a.split("=", 1) for a in sys.argv[4:cut] if "=" in a))
    stdin_p = env.pop("GM_STDIN", None)
    lock_p = env.pop("GM_LOCK", None)  # the game's workspace lock (gm_remote's START names it): no run starts without it
    watch = env.pop("GM_WATCHDOG", None) == "1"  # a remote job: it guards the machine's memory (gm_runguard.watchdog)
    follow, stall = [g for g in env.pop("GM_FOLLOW", "").split("|") if g], float(env.pop("GM_STALL", 0) or 0)
    assert not follow or stall > 0, "GM_FOLLOW needs GM_STALL: a followed run is still bounded by its stall time"
    grew = {"sig": None, "at": time.time()}

    def stalled():
        """True past the limit unless a followed file grew in the last `stall` seconds (no GM_FOLLOW: always True)."""
        if not follow:
            return True
        sig = sorted((f, os.path.getsize(f)) for g in follow for f in glob.glob(g) if os.path.isfile(f))
        if sig != grew["sig"]:
            grew.update(sig=sig, at=time.time())
        return time.time() - grew["at"] > stall
    env.setdefault("PYTHONUTF8", "1")  # a Python child writes a non-ASCII disc path to its log as UTF-8, not the ANSI page (not under -I)
    G.hooks(state_p)
    st = {"runner": os.getpid(), "child": None, "beat": time.time(), "ended": None, "rc": None, "timeout": False}
    write = lambda tries=40: G.write_json(state_p, dict(st), tries)  # noqa: E731
    if lock_p:
        held = G.take_lock(lock_p, os.path.basename(state_p).split(".state.json")[0])
        if held:  # never two runs on one workspace: this one ends at once, with the reason in its log and state
            with open(log_p, "ab") as log:
                log.write(("[gm] not started: %s\n" % held).encode("utf-8"))
            st.update(rc=3, ended=time.time(), refused=held)
            write(600)
            G.trace("refused: %s" % held)
            return

    steps, cur = [[]], None  # "--and--" between commands: run them in turn, stop at the first that fails (one time limit for all)
    for a in cmd:
        if a == AND:
            steps.append([])
        else:
            steps[-1].append(a)
    t0, rc = time.time(), None

    def beat():
        n = 0
        while st["ended"] is None:
            try:
                st["beat"] = time.time()
                write(8)
                G.lock_beat()
                if watch:
                    G.watchdog(st, kill_tree)
                n += 1
                if n % 60 == 1:  # one line every 5 minutes: when the trace's beats stop, the supervisor stopped
                    G.trace("beat %d, child %s" % (n, st["child"]))
            except Exception as e:  # noqa: BLE001 - the heartbeat never ends on an error; it says so
                G.trace("beat error: %r" % e)
            time.sleep(BEAT)
    with open(log_p, "ab") as log:
        for k, step in enumerate(steps, 1):
            if len(steps) > 1:
                log.write(("[gm] step %d of %d: %s\n" % (k, len(steps), subprocess.list2cmdline(step))).encode("utf-8"))
                log.flush()
            src = open(stdin_p, "rb") if stdin_p else subprocess.DEVNULL
            p = subprocess.Popen(step, stdout=log, stderr=subprocess.STDOUT, stdin=src, env=env,
                                 **gm_plat.child_flags())  # no window, below-normal priority
            if stdin_p:
                src.close()
            st["child"] = p.pid
            G.lock_child(p.pid)
            G.trace("child %d started: %s" % (p.pid, subprocess.list2cmdline(step)[:300]))
            write()
            if cur is None:
                cur = threading.Thread(target=beat, daemon=True, name="beat")
                cur.start()
            while p.poll() is None:
                if time.time() - t0 > limit and stalled():
                    st["timeout"] = True
                    G.trace("time limit %d s%s: killing child %d's tree" % (limit, ", no followed file grew for %d s" % stall if follow else "", p.pid))
                    kill_tree(p.pid)
                    break
                time.sleep(1)
            rc = p.wait()
            G.trace("child %d ended, exit code %s" % (p.pid, rc))
            if len(steps) > 1:
                log.write(("[gm] step %d exit code %s\n" % (k, rc)).encode("utf-8"))
                log.flush()
            if rc != 0 or st["timeout"]:
                break
    st["rc"], st["ended"] = rc, time.time()
    G.drop_lock()
    if not write(600):  # up to about 5 minutes of sharing violations: the end record is what the app waits for
        G.trace("end record could not be written")
    G.trace("ended rc %s timeout %s" % (rc, st["timeout"]))


if __name__ == "__main__":
    main()
