"""Run a command with a hard time limit; on expiry kill its whole process tree (taskkill /T /F on Windows).

usage: python tools/bounded.py SECONDS [--follow FILE ... --stall S [--cap C]] [--] CMD [ARG ...]
Exit code: the command's own, or 124 when it was killed. Git Bash `timeout` kills only the direct child, so a
Ghidra (java.exe) or python grandchild would keep running; use this wrapper instead.

--follow (the bound follows progress): past SECONDS the command is not killed while one of the FILEs (a pass's rows files)
has grown in the last S seconds; it is killed once none has grown for S seconds. So a pass that is still recording rows is
not cut, and a stalled one is: the stall rule is its bound. --cap C (optional, 0 or absent: none) also kills it at C
seconds whatever it does; onboard_translate gives none since Hydro Thunder's first pass on the Linux server, 2026-12-06, was
cut at its cap (3 bounds, 8,100 s) while still recording rows, its in-flight work lost. S comes from the caller's own longest per-function limit
(tools/AutoOnboard/onboard_translate: core/kill_limit's WALL_X limits of its late prepare limit, the longest one function
may take on a loaded machine), so a pass that recorded nothing in S has nothing in flight that could still finish. Linux
server, 2026-12-06: four games' passes all ended at their 45-minute wall limit together, each cut mid-chunk, so no pass
finished and no rate was learned.
"""
import os
import signal
import subprocess
import sys
import time

POLL_S = 5


def kill_tree(pid):
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=60)
    else:
        try:
            os.killpg(os.getpgid(pid), signal.SIGKILL)
        except ProcessLookupError:
            pass


def _sizes(files):
    out = []
    for f in files:
        try:
            out.append(os.path.getsize(f))
        except OSError:
            out.append(-1)
    return out


def parse(argv):
    """(seconds, follow files, stall s, cap s, cmd)."""
    seconds, rest, follow, stall, cap = float(argv[0]), list(argv[1:]), [], 0.0, 0.0
    while rest and rest[0] in ("--follow", "--stall", "--cap"):
        k, v = rest.pop(0), rest.pop(0)
        if k == "--follow":
            follow.append(v)
        elif k == "--stall":
            stall = float(v)
        else:
            cap = float(v)
    if rest and rest[0] == "--":
        rest = rest[1:]
    assert not follow or (stall > 0 and (cap == 0 or cap >= seconds)), "--follow needs --stall S; --cap C, if given, at least SECONDS"
    return seconds, follow, stall, cap, rest


def why_stop(t, seconds, follow, stall, cap, last_growth):
    """The reason to kill now (a plain phrase), or None."""
    if t <= seconds:
        return None
    if not follow:
        return f"after {seconds:g} s"
    if cap and t >= cap:
        return f"at its cap of {cap:g} s"
    if t - last_growth >= stall:
        return f"after {t:.0f} s: no new row for {stall:g} s"
    return None


def main(argv):
    if len(argv) < 2:
        sys.exit(__doc__)
    seconds, follow, stall, cap, cmd = parse(argv)
    p = subprocess.Popen(cmd, start_new_session=os.name != "nt")
    t0 = time.monotonic()
    seen, last = _sizes(follow), 0.0
    try:
        while True:
            try:
                return p.wait(timeout=POLL_S if follow else max(0.1, seconds - (time.monotonic() - t0)))  # plain: to the second
            except subprocess.TimeoutExpired:
                pass
            t = time.monotonic() - t0
            now = _sizes(follow)
            if now != seen:
                seen, last = now, t
            why = why_stop(t, seconds, follow, stall, cap, last)
            if why:
                kill_tree(p.pid)
                p.wait(timeout=60)
                print(f"bounded.py: killed the process tree {why}", file=sys.stderr, flush=True)
                return 124
    except KeyboardInterrupt:
        kill_tree(p.pid)
        return 130


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
