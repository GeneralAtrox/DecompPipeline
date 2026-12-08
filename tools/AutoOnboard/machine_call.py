"""One ssh call of machine_setup.py's, streamed: it notes when PowerShell came up on the machine and cuts a call whose PowerShell never
started, so the caller can check `ssh HOST exit` and try again at once instead of waiting out the whole bound.

The AWS queue test (2026-12-04): a fresh server's first Check this machine spent 120 s in a timed-out call although `ssh HOST exit`
answered in 5 s (the test script waited for that before the check) and the machine's own work took 3 s; the retry then took about a
minute. Which part was slow (the session before PowerShell, PowerShell's first start on a cold disk, or the script) was not recorded, so
each call now prints UP from PowerShell before it reads the script, and the TIMING line carries "ps-up".

Nearest existing: machine_setup._ssh_ps (subprocess.run with one timeout: nothing seen until the end) - this replaces its run; it was
split out because machine_setup.py is at its 400-line limit.
"""
import subprocess
import threading
import time

UP = "PS-UP"  # the first line of every call, printed by PowerShell before it reads the script


def call(cmd, text, seconds, first):
    """(rc, stdout lines without UP, stderr, seconds until UP or None, cut) for cmd with text on stdin. cut is "" when it ended by itself,
    "no-powershell" when no UP came within `first` seconds (0: no such cut), "timeout" at `seconds`. Only this ssh client is ended."""
    t0 = time.monotonic()
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
    out, err, up = [], [], []

    def feed():
        try:
            p.stdin.write(text)
            p.stdin.close()
        except OSError:
            pass

    def read():
        for ln in p.stdout:
            if not up and ln.strip() == UP:
                up.append(round(time.monotonic() - t0, 1))
            else:
                out.append(ln.rstrip("\r\n"))
    ts = [threading.Thread(target=f, daemon=True) for f in (feed, read, lambda: err.append(p.stderr.read()))]
    for t in ts:
        t.start()
    cut = ""
    while p.poll() is None:
        el = time.monotonic() - t0
        if el > seconds or (not up and first and el > first):
            cut = "timeout" if up or el > seconds else "no-powershell"
            p.kill()  # our own child, by its handle
            p.wait(15)
            break
        time.sleep(0.2)
    for t in ts[1:]:
        t.join(15)
    return p.returncode, out, "".join(x for x in err if x), (up[0] if up else None), cut


UNREACHABLE = [("Could not resolve hostname", "unknown host", "Can't find a machine called '{h}': check the name."),
               ("Name or service not known", "unknown host", "Can't find a machine called '{h}': check the name."),
               ("Permission denied", "refused key", "This machine refused the sign-in key, so it can't be set up from here."),
               ("Connection refused", "refused", "Can't reach this machine: it is on but not accepting connections."),
               ("timed out", "timeout", "Can't reach this machine: its address may have changed, or it is switched off."),
               ("No route to host", "timeout", "Can't reach this machine: its address may have changed, or it is switched off.")]


class Unreachable(Exception):
    def __init__(self, kind, plain, detail=""):
        super().__init__(plain)
        self.kind, self.plain, self.detail = kind, plain, detail
