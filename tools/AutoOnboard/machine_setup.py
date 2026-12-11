"""One command to check or set up a Windows machine (reached by an ssh alias) so it can run the kit's raw C route.

  py -3.12 tools/AutoOnboard/machine_setup.py --host aws --check      read-only: one line per tool, then VERDICT {json}
  py -3.12 tools/AutoOnboard/machine_setup.py --host aws --install    install what is missing, then the same VERDICT line

The user, 2026-12-03: "Add the AWS support, then auto setup the machine for me". The tools are the ones the raw C route
(autoonboard stages disc..gaps on Dreamcast) needs, at the versions MAGNUS runs: Python 3.12 and the kit's packages (+ ninja,
cmake), Git, 7-Zip, JDK 21, Ghidra 12.1.2, Visual Studio 2022 Build Tools (MSVC 14.44 x64/x86) with Windows SDK 10.0.28000.0,
and the Xbox 360 stage (the PowerPC:BE:64:64-32addr language in that Ghidra, which ships stock: confirmed, nothing extra installed; the
judge compiles with the same MSVC x86 tools, and the retail key stays the user's, never installed here), vcpkg (the Dreamcast machine stage, onboard_dc_boot.Machine, stops without it: SDL3 for the kit build). Each download comes
from the vendor's own site over https and is checked against its published SHA-256 or its Authenticode signature before it
runs; installers are silent and machine-wide. The Windows side is machine_setup.ps1 (Windows PowerShell 5.1, sent over ssh stdin,
so the machine's default shell, PowerShell or cmd, does not matter). The install runs as a detached job on the machine that logs
to .work\\setup\\install.log and writes done.json; a dropped ssh session does not stop it, a second --install attaches to it, and
each invocation waits at most 45 minutes (bounded ssh polls), so run it again to keep waiting.

Layout on the machine (one folder per project): kit config <drive>:/Projects/DecompPipeline/config.local.json (the kit's own
machine config; the machine stage finds it from the checkout), tools in <drive>:/Projects/DecompPipeline/.work/tools, the kit
checkout for onboarding runs in <drive>:/Projects/DecompPipeline/.work/gm (the laptop2 convention: onboard_remote clones into it
from a bundle when it is absent and brings it to the local commit; it is the Game Monitor's kit folder of a machine added on its
Machines page, and --remote-dp or machines.local.json onboard_remote_dp for a command-line run), games
under <drive>:/Projects/Phangrade/Integrations/<Console>/<Game>, job temp in .work/tmp, downloads in .work/setup (deleted after).
A Linux machine (GM_REMOTE_OS names it: remote_os.py) gets machine_setup.sh instead, through machine_linux.py: the same modes and lines.

Nearest existing: tools/AutoOnboard/onboard_sat.py machine_settings (finds the same config.local.json keys on a machine, never
installs anything) and onboard_remote.py (runs the stages on a build box, assumes the tools are there).
"""
import argparse
import json
import pathlib
import re
import subprocess
import sys
import time

PS1 = pathlib.Path(__file__).with_name("machine_setup.ps1")
IDLE_PS1 = pathlib.Path(__file__).with_name("idle_stop.ps1")
FOUND_PS1 = pathlib.Path(__file__).with_name("machine_found.ps1")  # tools a machine already has, found as the machine stage finds them
WAIT_S = 43 * 60  # total wait per invocation: under 45 minutes (the conversation cache lasts an hour)
POLL_S = 30
CALL_S = 120  # every ssh call is bounded
REACH_S = 25  # after a call timed out: does ssh itself answer (`ssh HOST exit`)? Then the machine is on and only slow
AGAIN_S = 100  # that call once more: CALL_S + REACH_S + AGAIN_S stays under the Game Monitor's CHECK_S (270)
WARM = ("The machine is on and answering, but it is still warming up after its start (the first read of each tool is slow "
        "on a server that was just started). Wait a minute, then check again.")
AWS_CLI = []  # [True] when --aws-cli asks this run to cover the AWS command line too (machine_awscli.py): opt-in, for a machine that fetches discs from a bucket
RECORD = {}  # {"kit", "games"}: a Windows machine's own folders from its record (Game Monitor's Machines page); empty = machine_setup.ps1's layouts
TIMES = []  # (what, seconds) of each ssh call this run: printed as one TIMING line before the VERDICT
# tool: (what it is, GB on disk, minutes to install): the plain-English estimate
TOOLS = {"python": ("Python 3.12", 0.1, 2), "python-packages": ("Python packages", 0.4, 3), "git": ("Git", 0.4, 2),
         "7-zip": ("7-Zip", 0.01, 1), "jdk": ("Java 21", 0.5, 3), "ghidra": ("Ghidra", 1.5, 5), "ghidra-ppc": ("Ghidra PowerPC language (Xbox 360, GameCube)", 0, 0), "ghidra-x86": ("Ghidra x86 language (original Xbox, second key)", 0, 0), "libcrypto": ("OpenSSL libcrypto (opens Xbox 360 programs)", 0.01, 1),
         "ghidra-gamecube": ("Ghidra GameCubeLoader (DOL loader and Gekko language)", 0.01, 1),
         "msvc": ("Visual Studio C++ build tools", 3.5, 25), "windows-sdk": ("Windows SDK", 2.0, 10),
         "vcpkg": ("vcpkg", 1.5, 10), "build-tools": ("ninja and cmake", 0.1, 2), "config": ("the kit's settings", 0, 0), "aws-cli": ("AWS command line (discs from a bucket)", 0.2, 2)}
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))  # Game Monitor runs this with -I: no script folder on the path
from machine_call import UNREACHABLE, Unreachable  # noqa: E402,F401  (machine_spot.py reads Unreachable from here)
OPTIONAL = {"7-zip": "It has no 7-Zip: only a packed disc (.7z) fetched from a disc bucket needs it.",
            "build-tools": "It has no ninja and cmake: translator coverage does not need them, a boot test does.",
            "ghidra-x86": "Its Ghidra has no x86 language: only the original Xbox's second key needs it."}


def source(mode=""):
    text = PS1.read_text(encoding="utf-8").replace("#FOUND_HERE", FOUND_PS1.read_text(encoding="utf-8"))
    assert "#RECORD_HERE" in text  # the machine record's folders (--kit, --games): the check and the install use them, not a fixed layout
    text = text.replace("#RECORD_HERE", "$RecKit = '%s'; $RecGames = '%s'" % tuple(str(RECORD.get(k) or "").replace("/", "\\").rstrip("\\").replace("'", "''") for k in ("kit", "games")), 1)
    if mode == "idle-on":  # the idle script travels inside the setup script as a here-string: one stdin, no extra files
        idle = IDLE_PS1.read_text(encoding="utf-8")
        assert "\n'@" not in idle
        text = text.replace("#IDLE_SCRIPT_HERE", "$IdleScript = @'\n" + idle + "\n'@")
    text.encode("ascii")  # the script travels as plain ASCII: a stray character would reach the machine as mojibake
    return text


def answers(host):
    """True when ssh to the host connects and runs `exit` within REACH_S: the machine is on."""
    t0 = time.monotonic()
    try:
        r = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", *_opts(host), host, "exit"], capture_output=True,
                           timeout=REACH_S)
        ok = r.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        ok = False
    TIMES.append(("ssh-answers" if ok else "ssh-silent", round(time.monotonic() - t0, 1)))
    return ok


def _opts(host):
    """GM_SSH_OPTS for a rented server whose address changes at every start (onboard_remote.ssh_opts); nothing for other machines."""
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))  # Game Monitor runs this with -I: no script folder on the path
    import onboard_remote
    return onboard_remote.ssh_opts(host)


def ssh_ps(host, mode, log_from=0, seconds=CALL_S, minutes=0):
    try:
        return _ssh_ps(host, mode, log_from, seconds, minutes)
    except Unreachable as e:
        if e.kind != "timeout":
            raise
        if not answers(host):  # ssh itself does not answer: switched off or moved, as the first call said
            raise
    try:  # on and answering, only slow (a cold disk on a just-started server): once more
        return _ssh_ps(host, mode, log_from, min(seconds, AGAIN_S), minutes, first=0)  # PowerShell slow to start is waited for this time
    except Unreachable as e:
        if e.kind != "timeout":
            raise
        raise Unreachable("warming", WARM, f"ssh answers, but the {mode} gave no answer within {seconds} s and then "
                          f"{min(seconds, AGAIN_S)} s") from None


FIRST_S = 60  # no UP from PowerShell by then (machine_call.py): stuck before the script; cut, `ssh HOST exit`, and tried again at once


def _ssh_ps(host, mode, log_from, seconds, minutes, first=FIRST_S):
    """One bounded ssh call running machine_setup.ps1 in `mode`; its stdout lines. Unreachable when ssh cannot connect or the call is cut."""
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))  # run with -I by Game Monitor: no script folder on the path
    import machine_call
    cmd = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", *_opts(host), host,
           f'powershell -NoProfile -ExecutionPolicy Bypass -Command "Write-Output {machine_call.UP}; & ([ScriptBlock]::Create([Console]::In.ReadToEnd())) '
           f'-Mode {mode} -LogFrom {int(log_from)} -Minutes {int(minutes)}"']
    import machine_linux  # a Linux server: machine_setup.sh by bash, the same modes and output lines
    cmd[-1], text = (machine_linux.remote_cmd(mode, log_from, minutes), machine_linux.source()) if machine_linux.linux(host) else (cmd[-1], source(mode))
    t0 = time.monotonic()
    try:
        rc, out, err, up, cut = machine_call.call(cmd, text, seconds, first)
    except OSError as e:
        raise Unreachable("no ssh", "This computer has no ssh program to reach the machine with.", str(e)) from None
    TIMES.append((mode + ("-" + cut if cut else ""), round(time.monotonic() - t0, 1)))
    TIMES.append(("ps-up", up))
    if cut:
        raise Unreachable("timeout", "Can't reach this machine: it did not answer in time, its address may have changed.",
                          f"no answer within {round(time.monotonic() - t0)} s" + (" (PowerShell never started there)" if cut == "no-powershell" else ""))
    r = subprocess.CompletedProcess(cmd, rc, "\n".join(out), err)
    if r.returncode == 255 or (r.returncode and not r.stdout.strip()):
        err = r.stderr.strip()
        for needle, kind, plain in UNREACHABLE:
            if needle.lower() in err.lower():
                raise Unreachable(kind, plain.format(h=host), err[-300:])
        raise Unreachable("error", f"Could not run anything on this machine ({err[-120:] or 'ssh exit ' + str(r.returncode)}).", err[-300:])
    return r.stdout.splitlines()


def parse_check(lines):
    """(have {tool: version}, missing [tool], info): info["slow"] lists the tools whose probe gave no answer in time
    (a cold disk), so neither had nor missing; info["check_s"] the machine's own seconds for the check, info["probes"]
    each probe's seconds."""
    have, missing, info = {}, [], {"slow": [], "optional": []}
    for ln in lines:
        m = re.match(r"TOOL (ok|missing|slow|optional) (\S+)\s*(.*)", ln)
        if m:
            if m.group(1) == "ok":
                have[m.group(2)] = m.group(3).strip()
            elif m.group(1) in ("slow", "optional"):  # optional: absent, and only some routes need it (machine_found.ps1)
                info[m.group(1)].append(m.group(2))
            else:
                missing.append(m.group(2))
        elif ln.startswith("CHECK "):
            info["check_s"] = (re.search(r"seconds=(\d+)", ln) or [None, None])[1]
        elif ln.startswith("PROBES "):
            info["probes"] = {k: float(v) for k, v in (kv.split("=", 1) for kv in ln[7:].split() if "=" in kv)}
        elif ln.startswith("HOST "):
            info.update(kv.split("=", 1) for kv in ln[5:].split())
        elif ln.startswith("IDLE "):
            info["idle"] = ln[5:].strip()
        elif ln.startswith("SPOT "):
            info["spot"] = ln[5:].strip()
    return have, missing, info


def estimate(missing):
    gb = sum(TOOLS[t][1] for t in missing if t in TOOLS)
    mins = sum(TOOLS[t][2] for t in missing if t in TOOLS)
    return gb, mins


def plain_of(missing, info, running=False, failed=None):
    if failed:
        return f"The install stopped: {failed}. Run it again to retry; what finished is kept."
    if running:
        return "The install is still running on the machine. Run the same command again to keep waiting."
    if not missing:
        return "This machine is ready." + "".join(" " + OPTIONAL[t] for t in info.get("optional", []) if t in OPTIONAL)
    gb, mins = estimate(missing)
    n = len([t for t in missing if t != "config"])
    what = f"{n} tool{'s' if n != 1 else ''}" if n else "its settings written"
    return f"This machine needs {what} installed (about {max(round(gb), 1):g} GB, about {max(mins, 1)} minutes)."


def timing_line(info=None):
    """TIMING {json}: each ssh call's seconds this run, the machine's own seconds for the check and each probe's."""
    t = {"calls": [[w, s] for w, s in TIMES]}
    if info and info.get("check_s"):
        t["check_s"] = int(info["check_s"])
    if info and info.get("probes"):
        t["probes"] = info["probes"]
    print("TIMING " + json.dumps(t))


def verdict(missing, info, plain, **extra):
    timing_line(info)
    if info.get("slow"):  # a tool not yet read is neither there nor missing: not ready, and the sentence says why
        plain, extra = WARM, dict(extra, warming=info["slow"])
    v = {"ready": not missing and not info.get("slow"), "missing": missing, "free_gb": float(info["free_gb"]) if info.get("free_gb") else None,
         "cores": int(info["cores"]) if info.get("cores") else None,
         "ram_gb": float(info["ram_gb"]) if info.get("ram_gb") else None,
         "kit_dir": info.get("kit_dir"), "games_dir": info.get("games_dir"), "plain": plain, "optional": info.get("optional", []),
         "idle_stop_minutes": int(info["idle"]) if str(info.get("idle", "")).isdigit() else None,
         "spot_watch": info.get("spot") == "on"}
    v.update(extra)
    print("VERDICT " + json.dumps(v))
    return 0 if v["ready"] else 1


def unreachable_verdict(e):
    print(f"unreachable {e.kind}: {e.detail}" if e.detail else f"unreachable {e.kind}")
    timing_line()
    print("VERDICT " + json.dumps({"ready": False, "missing": [], "free_gb": None, "cores": None, "ram_gb": None,
                                   "kit_dir": None, "games_dir": None, "plain": e.plain, "unreachable": e.kind}))
    return 2


def show(have, missing, info):
    for t, v in have.items():
        print(f"ok {t} {v}")
    for t in missing:
        print(f"missing {t}")
    print(f"free disk {info.get('free_gb')} GB, cores {info.get('cores')}, RAM {info.get('ram_gb')} GB")
    idle = info.get("idle", "off")
    print(f"idle shutdown: {idle + ' min' if idle.isdigit() else 'off'}")
    print(f"take-back watcher: {info.get('spot', 'off')}")
    if info.get("slow"):
        print(f"no answer yet (still reading its disk): {' '.join(info['slow'])}")
    if info.get("check_s"):
        print(f"the check took {info['check_s']} s on the machine")


def aws_cli(host, mode):
    """(have, missing) of the opt-in AWS command line; mode install installs it first. Lines of the script are shown."""
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))  # run with -I: no script folder on the path
    import machine_awscli
    try:
        lines = machine_awscli.run(host, mode)
    except RuntimeError as e:
        raise Unreachable("error", "Could not run anything on this machine (%s)." % str(e)[-120:], str(e)) from None
    print(chr(10).join(ln for ln in lines if ln.startswith("INSTALL")))
    return parse_check(lines)[:2]


def check(host):
    have, missing, info = parse_check(ssh_ps(host, "check"))
    if float(info.get("grow_gb") or 0) >= 1:  # an AWS server's C: stays at the image's 64 GB on a bigger disk (2026-12-04: 15.7 GB free mid-batch)
        grown = [ln for ln in ssh_ps(host, "grow") if ln.startswith("GROWN ")]
        print(f"C: grown by {info['grow_gb']} GB to the whole disk" if grown else "C: could not be grown to the whole disk")
        info.update(kv.split("=", 1) for ln in grown for kv in ln[6:].split())
    if AWS_CLI:
        h2, m2 = aws_cli(host, "check")
        have.update(h2)
        missing += m2 + [t for t in info["optional"] if t == "7-zip"]  # a bucket machine unpacks packed discs
    show(have, missing, info)
    return have, missing, info


def poll(host, log_from):
    """(state, new log lines, next log offset, done dict or None); ssh trouble (sshd restarting at the job's end) is retried."""
    last = None
    for _ in range(6):
        try:
            lines = ssh_ps(host, "status", log_from)
            break
        except Unreachable as e:
            last = e
            time.sleep(10)
    else:
        raise last
    state, new, nxt, done = "none", [], log_from, None
    for ln in lines:
        if ln.startswith("STATE "):
            state = ln[6:].strip()
        elif ln.startswith("LOGEND "):
            nxt = int(ln[7:])
        elif ln.startswith("LOG "):
            new.append(ln[4:])
        elif ln.startswith("DONE "):
            done = json.loads(ln[5:])
    return state, new, nxt, done


def install(host):
    t0 = time.time()
    if AWS_CLI:
        aws_cli(host, "install")
    have, missing, info = check(host)
    missing = missing + [t for t in info["optional"] if t not in missing]  # asked to set it up: what only some routes need comes too
    if not missing or info.get("slow"):  # ready, or still warming up: nothing to install on a guess
        return verdict(missing, info, plain_of(missing, info))
    gb, mins = estimate(missing)
    if info.get("free_gb") and float(info["free_gb"]) < gb + 3:
        return verdict(missing, info, f"This machine has {info['free_gb']} GB free and needs about {gb + 3:.0f} GB: free some space first.")
    state, _, off, _ = poll(host, 0)
    if state == "running":
        print("an install is already running on the machine: attaching to it")
    else:
        started = [ln for ln in ssh_ps(host, "start") if ln.startswith("STATE ")]
        print(started[-1] if started else "STATE ?")
        if not started or "started" not in started[-1]:
            return verdict(missing, info, "The install could not be started on the machine.")
        off = 0
    done = None
    while time.time() - t0 < WAIT_S:
        state, new, off, done = poll(host, off)
        for ln in new:
            m = re.search(r"(step \d+ of \d+: .*)", ln)
            if m:
                print(m.group(1), flush=True)
            elif "FAILED" in ln or "mismatch" in ln or "installer exit" in ln:
                print("  " + ln, flush=True)
        if state == "done" or state == "died":
            break
        time.sleep(POLL_S)
    mins_taken = (time.time() - t0) / 60
    if state == "died":
        return verdict(missing, info, plain_of(missing, info, failed="the install job on the machine ended without finishing"))
    if state != "done":
        return verdict(missing, info, plain_of(missing, info, running=True), installing=True)
    time.sleep(8 if done and done.get("path_changed") else 0)  # the job restarts sshd last when it changed the PATH
    have, missing, info = check(host)
    extra = {"install_minutes": round(mins_taken, 1)}
    if done and done.get("reboot"):
        extra["reboot_needed"] = True
        print("a reboot is needed to finish an installer (not done: left to you)")
    if done and not done.get("ok"):
        return verdict(missing, info, plain_of(missing, info, failed=done.get("error")), **extra)
    print(f"install took {mins_taken:.1f} minutes")
    print(f"kit checkout for onboarding runs: {info.get('kit_dir')} (the Game Monitor's kit folder for a machine added there; "
          f"for autoonboard.py --host {host} without it: --remote-dp, or machines.local.json onboard_remote_dp)")
    return verdict(missing, info, plain_of(missing, info), **extra)


NL = chr(10)


def idle(a):
    """--idle-stop N|off and --idle-dry: the scheduled task on the machine (idle_stop.ps1, kept in .work/idle-stop beside the checkout)."""
    if a.idle_dry:
        _, _, info = parse_check(ssh_ps(a.host, "check"))
        if not str(info.get("idle", "")).isdigit():
            print("idle shutdown is off: nothing to run")
            return 1
        print(NL.join(ssh_ps(a.host, "idle-dry", minutes=int(info["idle"]), seconds=180)))
        return 0
    if a.idle_stop.lower() == "off":
        print(NL.join(ssh_ps(a.host, "idle-off")))
    elif a.idle_stop.isdigit() and int(a.idle_stop) >= 5:
        print(NL.join(ssh_ps(a.host, "idle-on", minutes=int(a.idle_stop))))
    else:
        print("--idle-stop takes a number of minutes (5 or more) or off")
        return 2
    _, missing, info = check(a.host)
    return verdict(missing, info, plain_of(missing, info))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0] + "\nA Linux machine (GM_REMOTE_OS) gets machine_setup.sh.",
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", required=True, help="ssh alias of the machine (Windows: PowerShell or cmd shell; Linux: bash, named in GM_REMOTE_OS)")
    ap.add_argument("--kit", help="the machine's kit folder as its record names it (Windows): tools are looked for and installed around it")
    ap.add_argument("--games", help="the machine's games folder as its record names it (Windows)")
    ap.add_argument("--aws-cli", action="store_true", help="also cover the AWS command line (a machine that fetches discs from an S3 bucket): --check reports it, --install installs it")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--check", action="store_true", help="read-only report and VERDICT line")
    g.add_argument("--install", action="store_true", help="install what is missing (safe to run twice), then VERDICT")
    g.add_argument("--idle-stop", metavar="MINUTES|off", help="opt-in idle shutdown for a rented server: a scheduled task (SYSTEM, every "
                   "5 min) that shuts the machine down after MINUTES with no kit job, install, ssh or RDP session and low CPU; "
                   "off removes it. Absent unless asked. --check reports it")
    g.add_argument("--idle-dry", action="store_true", help="run the installed idle check once, printing the decision, never shutting down")
    g.add_argument("--spot-watch", choices=("on", "off"), help="opt-in watcher for a rented Spot server (machine_spot.py): notes AWS's two-minute take-back notice for Game Monitor and asks kit jobs to stop")
    a = ap.parse_args()
    AWS_CLI[:] = [True] if a.aws_cli else []
    RECORD.update(kit=a.kit, games=a.games)
    try:
        if a.spot_watch:
            sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))  # Game Monitor runs this with -I: no script folder on the path
            sys.modules.setdefault("machine_setup", sys.modules[__name__])  # machine_spot imports this file: one copy, so its Unreachable is caught below
            import machine_spot
            machine_spot.set_watch(a.host, a.spot_watch == "on")
            _, missing, info = check(a.host)
            return verdict(missing, info, plain_of(missing, info))
        if a.idle_stop or a.idle_dry:
            return idle(a)
        if a.check:
            _, missing, info = check(a.host)
            return verdict(missing, info, plain_of(missing, info))
        return install(a.host)
    except Unreachable as e:
        return unreachable_verdict(e)


if __name__ == "__main__":
    sys.exit(main())
