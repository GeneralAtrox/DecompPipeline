"""Runs the user starts himself from Game Monitor on his laptop: autoonboard.py --user-started, which goes with --here.

The heavy stages then run on his laptop too, at below-normal priority, with a warning line instead of the refusal (his decision,
2026-11-26). Agents never pass it: their --here runs on his laptop stay refused. Without --here the switch is an argument error.
Nearest existing: tools/AutoOnboard/autoonboard.py heavy_refusal - this was part of it, moved out to keep that file within its line cap.
"""
import os

STARTED = False  # this process is a run the user started (set by parse)


def parse(ap, argv):
    """ap.parse_args with --user-started added and checked; below-normal priority for this process and what it starts."""
    global STARTED
    ap.add_argument("--user-started", action="store_true")  # only Game Monitor passes it, for a run the user started
    a = ap.parse_args(argv)
    if a.user_started and not a.here:
        ap.error("--user-started goes with --here (a run the user started on his own laptop)")
    if a.user_started and os.name == "nt":
        import ctypes
        ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x00004000)
    STARTED = bool(a.user_started)
    return a


def refuse(st, machine):
    """True: heavy work on the user's laptop stays refused. False: he started this run, so it goes on after a warning line."""
    if not STARTED:
        return True
    print(f"onboard: warning: {st.name} is heavy work on {machine}, the user's laptop; he started this run "
          "(--user-started), so it runs at below-normal priority", flush=True)
    return False
