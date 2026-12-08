"""Runs the user starts himself from Game Monitor on his laptop: autoonboard.py --user-started, which goes with --here.

The heavy stages then run on his laptop too, at below-normal priority, with a warning line instead of the refusal (his decision,
2026-11-26). Agents never pass it: their --here runs on his laptop stay refused. Without --here the switch is an argument error.
--dedicated (Game Monitor passes it for every run he starts, on any machine; --user-started implies it): the machine he
picked is the run's, so DP_DEDICATED=1 for this process and what it starts (tools/machine_size.plan keeps one core and
1 GB, not a quarter of the cores and a sixth of the RAM). The user, 2026-12-03: "if I choose to use the machine, it
should become dedicated". Agents never pass it.
Nearest existing: tools/AutoOnboard/autoonboard.py heavy_refusal - this was part of it, moved out to keep that file within its line cap.
"""
import os

STARTED = False  # this process is a run the user started (set by parse)


def parse(ap, argv):
    """ap.parse_args with --user-started added and checked; below-normal priority for this process and what it starts."""
    global STARTED
    ap.add_argument("--user-started", action="store_true")  # only Game Monitor passes it, for a run the user started
    ap.add_argument("--dedicated", action="store_true")  # only Game Monitor passes it: the machine he picked is the run's
    ap.add_argument("--helper", action="append", default=[])  # NAME=DIR: another machine takes a share of translate (onboard_share.py)
    a = ap.parse_args(argv)
    os.environ["PYTHONUTF8"] = "1"  # what this run starts (gap boot, share, prove) writes a non-ASCII disc path to its log as UTF-8
    import disc_sheet  # tools/ is on the path (autoonboard.py)
    disc_sheet.console_safe()  # and this process's own cp1252 console or log shows it as ? at worst, never stops
    if a.user_started or a.dedicated:
        os.environ["DP_DEDICATED"] = "1"  # read by machine_size.plan here, and sent on by onboard_remote.script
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
